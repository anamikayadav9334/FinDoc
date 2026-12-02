"""In-process job worker reading the `jobs` table. No Redis; status survives restarts.

- A job's `step` is the next step to run. It advances in the same transaction that
  saves that step's results, so after a crash the job resumes from the last finished step.
- On startup, jobs left `running` by a crash go back to `queued`.
- Failures retry with backoff; after `job_max_attempts` the document is marked failed.
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import replace
from datetime import datetime, timedelta
from typing import Any, cast

from sqlalchemy import CursorResult, select, update
from sqlalchemy.orm import Session, sessionmaker

from backend.adapters import crypto
from backend.adapters.db.models import Document, Job, utcnow
from backend.worker.pipeline import (
    DONE,
    AiTemporarilyDown,
    DocStatus,
    StepContext,
    final_status,
    get_step,
    next_step,
)

log = logging.getLogger("findoc.worker")
HOUSEKEEPING_EVERY_S = 3600.0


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
        settings_fn: Any = None,
    ) -> None:
        self.sessions = sessions
        self.ctx = ctx
        self.settings_fn = settings_fn  # effective settings (Settings screen > .env)
        self._last_housekeeping = 0.0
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
            return int(cast("CursorResult[Any]", result).rowcount)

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
            if not crypto.ready():  # locked: encrypted data can't be read or written
                self._wake.wait(self.poll_interval)
                self._wake.clear()
                continue
            self.housekeeping()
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

    def housekeeping(self, force: bool = False) -> None:
        """Auto-delete old originals and take the daily backup, at most once an hour."""
        if not force and time.monotonic() - self._last_housekeeping < HOUSEKEEPING_EVERY_S:
            return
        self._last_housekeeping = time.monotonic()
        from backend.worker.housekeeping import daily_backup, purge_originals

        settings = self.settings_fn() if self.settings_fn else self.ctx.settings
        try:
            purge_originals(self.sessions, self.ctx.storage, settings)
            daily_backup(settings)
        except Exception:
            log.exception("housekeeping failed")

    def _context(self) -> StepContext:
        if self.settings_fn is None:
            return self.ctx
        return replace(self.ctx, settings=self.settings_fn())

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

            outcome = fn(self._context(), s, doc)

            if outcome.stop_status is not None:
                self._finish(s, job, doc, outcome.stop_status, outcome.reason)
                return False
            job.step = next_step(job.step)
            if job.step == DONE:
                self._finish(s, job, doc, final_status(), "")
                return False
            s.commit()
            return True

    def _wait_for_ai(self, s: Session, job: Job, doc: Document, exc: AiTemporarilyDown) -> None:
        """AI busy or offline: try again later; after the last try, pre-fill for manual entry."""
        from backend.worker.pipeline import ai_fallback, masked_text

        delays = self.ctx.settings.ai_retry_delays_s
        tries = job.attempts  # this run included
        job.last_error = "AI temporarily unavailable"
        if tries <= len(delays):
            wait = timedelta(seconds=delays[tries - 1])
            job.status = JobStatus.QUEUED
            job.run_after = utcnow() + wait
            doc.status = DocStatus.WAITING_FOR_AI
            at = (datetime.now().astimezone() + wait).strftime("%H:%M")
            doc.status_reason = (
                f"The AI service is busy or unreachable. FinDoc will try again at {at} "
                f"(try {tries} of {len(delays)})."
            )
            return
        outcome = ai_fallback(s, doc, masked_text(s, doc), exc.reasons)
        doc.status = outcome.stop_status or DocStatus.NEEDS_MANUAL
        doc.status_reason = outcome.reason
        job.step = DONE
        job.status = JobStatus.DONE
        job.last_error = ""

    @staticmethod
    def _finish(s: Session, job: Job, doc: Document, status: str, reason: str) -> None:
        doc.status = status
        doc.status_reason = reason
        job.step = DONE
        job.status = JobStatus.DONE
        job.last_error = ""
        s.commit()

    @property
    def running(self) -> bool:
        return bool(self._threads)

    def _handle_failure(self, job_id: int, exc: Exception) -> None:
        with self.sessions.begin() as s:
            job = s.get(Job, job_id)
            if job is None:
                return
            doc = s.get(Document, job.document_id)
            if not crypto.ready():
                # Locked mid-job (PIN auto-lock): not a failure. Wait for the unlock.
                job.status = JobStatus.QUEUED
                job.attempts = max(0, job.attempts - 1)
                job.last_error = ""
                if doc is not None:
                    doc.status = DocStatus.QUEUED
                    doc.status_reason = "Waiting for FinDoc to be unlocked."
                return
            if isinstance(exc, AiTemporarilyDown) and doc is not None:
                self._wait_for_ai(s, job, doc, exc)
                return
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
