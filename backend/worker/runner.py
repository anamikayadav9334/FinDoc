"""In-process job worker reading the `jobs` table. No Redis; status survives restarts.

- A job's `step` is the next step to run. It advances in the same transaction that
  saves that step's results, so after a crash the job resumes from the last finished step.
- On startup, jobs left `running` by a crash go back to `queued`.
- Failures retry with backoff; after `job_max_attempts` the document is marked failed.
"""

from __future__ import annotations

import logging
import threading
from datetime import timedelta

from sqlalchemy import select, update
from sqlalchemy.orm import Session, sessionmaker

from backend.adapters.db.models import Document, Job, utcnow
from backend.worker.pipeline import (
    DONE,
    DocStatus,
    StepContext,
    final_status,
    get_step,
    next_step,
)

log = logging.getLogger("findoc.worker")


class JobStatus:
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


def backoff_seconds(attempts: int) -> float:
    return float(min(2**attempts, 60))


class Worker:
    def __init__(
        self,
        sessions: sessionmaker[Session],
        ctx: StepContext,
        threads: int = 1,
        poll_interval: float = 0.5,
    ) -> None:
        self.sessions = sessions
        self.ctx = ctx
        self.threads = threads
        self.poll_interval = poll_interval
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._threads: list[threading.Thread] = []

    # ------------------------------------------------------------------ lifecycle

    def recover(self) -> int:
        """Put jobs interrupted by a crash or shutdown back in the queue."""
        with self.sessions.begin() as s:
            result = s.execute(
                update(Job)
                .where(Job.status == JobStatus.RUNNING)
                .values(status=JobStatus.QUEUED, updated_at=utcnow())
            )
            return int(result.rowcount)

    def start(self) -> None:
        self.recover()
        self._stop.clear()
        for i in range(self.threads):
            t = threading.Thread(target=self._loop, name=f"findoc-worker-{i}", daemon=True)
            t.start()
            self._threads.append(t)

    def stop(self, timeout: float = 10) -> None:
        self._stop.set()
        self._wake.set()
        for t in self._threads:
            t.join(timeout)
        self._threads.clear()

    def notify(self) -> None:
        """Wake idle threads now (called after new jobs are queued)."""
        self._wake.set()

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                job_id = self.claim()
            except Exception:
                log.exception("claiming a job failed")
                job_id = None
            if job_id is None:
                self._wake.wait(self.poll_interval)
                self._wake.clear()
                continue
            self.run_job(job_id)

    # ------------------------------------------------------------------ work

    def claim(self) -> int | None:
        """Atomically take the oldest runnable job (single UPDATE ... RETURNING)."""
        now = utcnow()
        oldest = (
            select(Job.id)
            .where(Job.status == JobStatus.QUEUED, Job.run_after <= now)
            .order_by(Job.id)
            .limit(1)
            .scalar_subquery()
        )
        with self.sessions.begin() as s:
            return s.execute(
                update(Job)
                .where(Job.id == oldest, Job.status == JobStatus.QUEUED)
                .values(status=JobStatus.RUNNING, attempts=Job.attempts + 1, updated_at=now)
                .returning(Job.id)
            ).scalar()

    def run_pending(self, max_jobs: int | None = None) -> int:
        """Process runnable jobs synchronously until none are left (tests, CLI)."""
        done = 0
        while max_jobs is None or done < max_jobs:
            job_id = self.claim()
            if job_id is None:
                break
            self.run_job(job_id)
            done += 1
        return done

    def run_job(self, job_id: int) -> None:
        try:
            while self._run_one_step(job_id):
                pass
        except Exception as exc:
            log.warning("job %s failed: %s", job_id, type(exc).__name__)
            self._handle_failure(job_id, exc)

    def _run_one_step(self, job_id: int) -> bool:
        """Run the job's current step. Returns True if another step follows."""
        with self.sessions() as s:
            job = s.get(Job, job_id)
            if job is None or job.status != JobStatus.RUNNING:
                return False  # deleted meanwhile
            doc = s.get(Document, job.document_id)
            if doc is None:
                return False
            if job.step == DONE:
                self._finish(s, job, doc, final_status(), "")
                return False
            fn, running_status = get_step(job.step)
            doc.status = running_status
            s.commit()

            outcome = fn(self.ctx, s, doc)

            if outcome.stop_status is not None:
                self._finish(s, job, doc, outcome.stop_status, outcome.reason)
                return False
            job.step = next_step(job.step)
            if job.step == DONE:
                self._finish(s, job, doc, final_status(), "")
                return False
            s.commit()
            return True

    @staticmethod
    def _finish(s: Session, job: Job, doc: Document, status: str, reason: str) -> None:
        doc.status = status
        doc.status_reason = reason
        job.step = DONE
        job.status = JobStatus.DONE
        job.last_error = ""
        s.commit()

    def _handle_failure(self, job_id: int, exc: Exception) -> None:
        with self.sessions.begin() as s:
            job = s.get(Job, job_id)
            if job is None:
                return
            doc = s.get(Document, job.document_id)
            # Error type only: messages may quote file contents.
            job.last_error = f"{type(exc).__name__} at step {job.step}"
            if job.attempts >= self.ctx.settings.job_max_attempts:
                job.status = JobStatus.FAILED
                if doc is not None:
                    doc.status = DocStatus.FAILED
                    doc.status_reason = (
                        "Something went wrong processing this file. Try again or delete it."
                    )
            else:
                job.status = JobStatus.QUEUED
                job.run_after = utcnow() + timedelta(seconds=backoff_seconds(job.attempts))
                if doc is not None:
                    doc.status_reason = "Hit a problem; retrying shortly."
