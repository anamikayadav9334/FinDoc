"""M2: upload, intake, jobs, worker, live status, restart resume."""

from __future__ import annotations

import io
import time
from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import select, update

from backend.adapters.db.models import AuditLog, Document, Job, utcnow
from backend.api.app import create_app
from backend.config import Settings
from backend.tests.test_intake import make_pdf
from backend.worker import pipeline
from backend.worker.runner import JobStatus, Worker

REPO = Path(__file__).resolve().parents[2]
SAMPLE_FILES = sorted((REPO / "samples" / "files").iterdir())


def make_settings(tmp_path: Path, **kw: Any) -> Settings:
    base: dict[str, Any] = {
        "findoc_data_dir": tmp_path / "data",
        "findoc_mode": "private_real",
        "samples_dir": REPO / "samples",
        "worker_autostart": False,
    }
    return Settings(_env_file=None, **(base | kw))  # type: ignore[call-arg]


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return make_settings(tmp_path)


@pytest.fixture
def client(settings: Settings, tmp_path: Path) -> Iterator[TestClient]:
    with TestClient(create_app(settings, frontend_dist=tmp_path / "none")) as c:
        yield c


def worker(c: TestClient) -> Worker:
    w: Worker = c.app.state.worker  # type: ignore[attr-defined]
    return w


def upload(c: TestClient, files: list[tuple[str, bytes]]) -> dict[str, Any]:
    r = c.post("/api/documents", files=[("files", (n, d)) for n, d in files])
    assert r.status_code == 200, r.text
    body: dict[str, Any] = r.json()
    return body


def statuses(c: TestClient) -> dict[int, str]:
    return {d["id"]: d["status"] for d in c.get("/api/documents").json()}


def png(size: tuple[int, int]) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, "white").save(buf, "PNG")
    return buf.getvalue()


# ---------------------------------------------------------------- done-when


def test_upload_ten_files_and_statuses_update(client: TestClient) -> None:
    files = [(p.name, p.read_bytes()) for p in SAMPLE_FILES[:10]]
    body = upload(client, files)
    assert len(body["accepted"]) == 10 and body["rejected"] == []
    assert set(statuses(client).values()) == {"queued"}

    assert worker(client).run_pending() == 10
    docs = client.get("/api/documents").json()
    assert {d["status"] for d in docs} == {"received"}
    assert all(d["pages"] == 1 and d["step"] == "done" for d in docs)
    assert all(d["is_synthetic"] is False for d in docs)  # uploads are never synthetic


def test_restart_resumes_interrupted_jobs(settings: Settings, tmp_path: Path) -> None:
    app1 = create_app(settings, frontend_dist=tmp_path / "none")
    with TestClient(app1) as c:
        upload(c, [(p.name, p.read_bytes()) for p in SAMPLE_FILES[:3]])
        w = worker(c)
        w.run_pending(max_jobs=1)  # one finishes
        crashed = w.claim()  # one is mid-flight when the app "crashes"
        assert crashed is not None
    # New process, same data folder.
    app2 = create_app(settings, frontend_dist=tmp_path / "none")
    with TestClient(app2) as c:
        with c.app.state.sessions() as s:  # type: ignore[attr-defined]
            assert s.get(Job, crashed).status == JobStatus.QUEUED  # recovered on startup
        assert worker(c).run_pending() == 2
        assert set(statuses(c).values()) == {"received"}


def test_resume_continues_from_last_finished_step(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    upload(client, [("a.pdf", make_pdf(1))])
    calls: list[str] = []

    def second(ctx: Any, s: Any, doc: Any) -> pipeline.StepOutcome:
        calls.append("second")
        return pipeline.StepOutcome()

    monkeypatch.setattr(pipeline, "STEPS", [*pipeline.STEPS, ("second", second, "reading")])
    sessions = client.app.state.sessions  # type: ignore[attr-defined]
    with sessions.begin() as s:  # intake already finished before a crash
        s.execute(update(Job).values(step="second"))
    with monkeypatch.context() as m:
        m.setattr(pipeline, "step_intake", lambda *a: pytest.fail("intake re-ran"))
        worker(client).run_pending()
    assert calls == ["second"]
    assert set(statuses(client).values()) == {"received"}


def test_live_worker_thread_updates_status(tmp_path: Path) -> None:
    settings = make_settings(tmp_path, worker_autostart=True)
    with TestClient(create_app(settings, frontend_dist=tmp_path / "none")) as c:
        upload(c, [("bill.pdf", make_pdf(2))])
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline and set(statuses(c).values()) != {"received"}:
            time.sleep(0.1)
        assert set(statuses(c).values()) == {"received"}
        assert c.get("/api/documents").json()[0]["pages"] == 2


# ---------------------------------------------------------------- safety locks


def test_demo_mode_blocks_uploads_but_runs_samples(tmp_path: Path) -> None:
    settings = make_settings(tmp_path, findoc_mode="demo")
    with TestClient(create_app(settings, frontend_dist=tmp_path / "none")) as c:
        r = c.post("/api/documents", files=[("files", ("a.pdf", make_pdf(1)))])
        assert r.status_code == 403
        samples = c.get("/api/samples").json()
        assert len(samples) == 20
        r = c.post(f"/api/samples/{samples[0]['id']}/process")
        assert r.status_code == 200
        assert r.json()["is_synthetic"] is True and r.json()["source"] == "sample"
        worker(c).run_pending()
        assert set(statuses(c).values()) == {"received"}
        assert c.post("/api/samples/../../etc/process").status_code == 404
        assert c.post("/api/samples/nope/process").status_code == 404


def test_api_rejects_bad_type_size_and_batch(tmp_path: Path) -> None:
    settings = make_settings(tmp_path, max_file_mb=1, max_batch_files=3)
    with TestClient(create_app(settings, frontend_dist=tmp_path / "none")) as c:
        body = upload(c, [
            ("evil.pdf", b"MZ\x90\x00 windows exe renamed"),
            ("big.pdf", b"%PDF-1.7\n" + b"0" * (2 * 1_048_576)),
            ("empty.png", b""),
        ])  # fmt: skip
        reasons = {r["filename"]: r["reason"] for r in body["rejected"]}
        assert "Not a PDF" in reasons["evil.pdf"]
        assert "Larger than 1 MB" in reasons["big.pdf"]
        assert "empty" in reasons["empty.png"]
        assert body["accepted"] == []
        too_many = [("files", (f"{i}.pdf", make_pdf(1))) for i in range(4)]
        assert c.post("/api/documents", files=too_many).status_code == 413
        assert list(settings.files_dir.iterdir()) == []


def test_intake_rejects_page_and_pixel_limits(tmp_path: Path) -> None:
    settings = make_settings(tmp_path, max_pages=2, max_megapixels=1)
    with TestClient(create_app(settings, frontend_dist=tmp_path / "none")) as c:
        upload(
            c,
            [
                ("long.pdf", make_pdf(3)),
                ("huge.png", png((1200, 1000))),
                ("ok.png", png((100, 100))),
            ],
        )
        worker(c).run_pending()
        docs = {d["filename"]: d for d in c.get("/api/documents").json()}
        assert docs["long.pdf"]["status"] == "rejected"
        assert "3 pages" in docs["long.pdf"]["status_reason"]
        assert docs["huge.png"]["status"] == "rejected"
        assert docs["ok.png"]["status"] == "received"


def test_disk_guard_pauses_uploads(tmp_path: Path) -> None:
    settings = make_settings(tmp_path, min_free_disk_mb=10**12)
    with TestClient(create_app(settings, frontend_dist=tmp_path / "none")) as c:
        r = c.post("/api/documents", files=[("files", ("a.pdf", make_pdf(1)))])
        assert r.status_code == 507


# ---------------------------------------------------------------- duplicates, retries, delete


def test_exact_repeat_is_duplicate_file(client: TestClient) -> None:
    data = make_pdf(1)
    upload(client, [("first.pdf", data)])
    upload(client, [("again.pdf", data)])
    worker(client).run_pending()
    docs = {d["filename"]: d for d in client.get("/api/documents").json()}
    assert docs["first.pdf"]["status"] == "received"
    assert docs["again.pdf"]["status"] == "duplicate_file"
    assert docs["again.pdf"]["duplicate_of"] == docs["first.pdf"]["id"]
    root = client.app.state.storage.root  # type: ignore[attr-defined]
    assert len(list(root.glob("*.pdf"))) == 1  # stored once


def test_failures_retry_with_backoff_then_fail(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = make_settings(tmp_path, job_max_attempts=2)
    attempts: list[int] = []

    def flaky(ctx: Any, s: Any, doc: Any) -> pipeline.StepOutcome:
        attempts.append(doc.id)
        raise RuntimeError("model timeout with secret text +91 98765 43210")

    monkeypatch.setattr(pipeline, "STEPS", [("intake", flaky, "checking_file")])
    with TestClient(create_app(settings, frontend_dist=tmp_path / "none")) as c:
        upload(c, [("a.pdf", make_pdf(1))])
        w = worker(c)
        w.run_pending()
        sessions = c.app.state.sessions  # type: ignore[attr-defined]
        with sessions() as s:
            job = s.scalars(select(Job)).one()
            assert job.status == JobStatus.QUEUED and job.run_after > utcnow()
            assert "98765" not in job.last_error  # no file contents in errors
        assert w.run_pending() == 0  # still backing off
        with sessions.begin() as s:
            s.execute(update(Job).values(run_after=utcnow() - timedelta(seconds=1)))
        w.run_pending()
        doc = c.get("/api/documents").json()[0]
        assert doc["status"] == "failed"
        assert len(attempts) == 2


def test_delete_removes_rows_and_unshared_file(client: TestClient) -> None:
    data = make_pdf(1)
    a = upload(client, [("a.pdf", data)])["accepted"][0]["id"]
    b = upload(client, [("b.pdf", data)])["accepted"][0]["id"]
    storage_root = client.app.state.storage.root  # type: ignore[attr-defined]
    assert client.delete(f"/api/documents/{a}").status_code == 204
    assert len(list(storage_root.iterdir())) == 1  # still used by b
    assert client.delete(f"/api/documents/{b}").status_code == 204
    assert list(storage_root.iterdir()) == []
    assert client.get(f"/api/documents/{b}").status_code == 404
    with client.app.state.sessions() as s:  # type: ignore[attr-defined]
        assert s.scalars(select(Job)).all() == []
        assert s.scalars(select(Document)).all() == []
        actions = [r.action for r in s.scalars(select(AuditLog))]
        assert actions.count("upload") == 2 and actions.count("delete") == 2
