"""M10: modes and privacy. Done when: security tests pass; delete-all leaves nothing behind."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import update

from backend.adapters import crypto
from backend.adapters.db.backup import KEEP, list_backups, make_backup
from backend.adapters.db.models import Document, utcnow
from backend.adapters.keystore import KeyStore, WrongPin
from backend.api.app import create_app
from backend.tests.test_extract import LabelModel
from backend.tests.test_jobs import make_settings, worker
from backend.tests.test_read import MODELS, SAMPLES

pytestmark = pytest.mark.full_pipeline
PIN = "4826"


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def make(tmp_path: Path, **kw: Any) -> TestClient:
    base: dict[str, Any] = {"findoc_mode": "demo", "ocr_models_dir": MODELS, "gemini_api_key": "k"}
    return TestClient(
        create_app(make_settings(tmp_path, **(base | kw)), frontend_dist=tmp_path / "none")
    )


def process_samples(c: TestClient, n: int = 20) -> None:
    c.app.state.llm.transport = LabelModel()  # type: ignore[attr-defined]
    for s in c.get("/api/samples").json()[:n]:
        c.post(f"/api/samples/{s['id']}/process")
    worker(c).run_pending()


@pytest.fixture
def client(tmp_path: Path) -> Iterator[TestClient]:
    with make(tmp_path) as c:
        yield c


# ---------------------------------------------------------------- PIN lock


def test_pin_locks_the_api_and_unlocks_with_session(client: TestClient) -> None:
    assert client.post("/api/auth/pin", json={"new": PIN}).status_code == 200
    assert client.get("/api/bills").status_code == 200  # the setter stays unlocked
    client.cookies.clear()
    r = client.get("/api/bills")
    assert r.status_code == 401 and r.json()["detail"] == "locked"
    assert client.get("/api/status").json()["locked"] is True
    assert client.get("/api/health").status_code == 200  # still reachable
    assert client.post("/api/auth/unlock", json={"pin": "0000"}).status_code == 401
    assert client.post("/api/auth/unlock", json={"pin": PIN}).status_code == 200
    assert client.get("/api/bills").status_code == 200
    assert client.post("/api/auth/lock").status_code == 200
    assert client.get("/api/bills").status_code == 401


def test_wrong_pins_are_slowed_down(client: TestClient) -> None:
    client.post("/api/auth/pin", json={"new": PIN})
    client.cookies.clear()
    lock = client.app.state.lock  # type: ignore[attr-defined]
    lock.clock = clock = Clock()
    for _ in range(5):
        assert client.post("/api/auth/unlock", json={"pin": "9999"}).status_code == 401
    blocked = client.post("/api/auth/unlock", json={"pin": PIN})  # even the right PIN waits
    assert blocked.status_code == 429 and "Try again" in blocked.json()["detail"]
    clock.now += 61
    assert client.post("/api/auth/unlock", json={"pin": PIN}).status_code == 200


def test_auto_lock_after_idle_forgets_the_key(client: TestClient) -> None:
    client.post("/api/auth/pin", json={"new": PIN})
    lock = client.app.state.lock  # type: ignore[attr-defined]
    lock.clock = clock = Clock()
    lock.sessions = dict.fromkeys(lock.sessions, clock.now)
    assert client.get("/api/bills").status_code == 200
    clock.now += 14 * 60
    assert client.get("/api/bills").status_code == 200  # activity keeps it open
    clock.now += 16 * 60
    assert client.get("/api/bills").status_code == 401
    assert not crypto.ready()  # key wiped from memory: encrypted data unreadable


def test_worker_pauses_while_locked(tmp_path: Path) -> None:
    with make(tmp_path, worker_autostart=True) as c:
        c.post("/api/auth/pin", json={"new": PIN})
        c.post("/api/auth/lock")
        c.cookies.clear()
        c.post("/api/auth/unlock", json={"pin": PIN})
        c.app.state.llm.transport = LabelModel()  # type: ignore[attr-defined]
        sid = c.get("/api/samples").json()[0]["id"]
        doc_id = c.post(f"/api/samples/{sid}/process").json()["id"]
        c.post("/api/auth/lock")  # may land mid-job
        import time

        time.sleep(2)
        with c.app.state.sessions() as s:  # type: ignore[attr-defined]
            from sqlalchemy import select

            from backend.adapters.db.models import Job

            doc = s.get(Document, doc_id)
            job = s.scalar(select(Job).where(Job.document_id == doc_id))
            frozen = (doc.status, job.attempts)
        assert frozen[0] not in ("failed", "ready", "needs_review")  # paused, not failed
        time.sleep(1)
        with c.app.state.sessions() as s:  # type: ignore[attr-defined]
            assert s.get(Document, doc_id).status == frozen[0]  # nothing moves while locked
        c.post("/api/auth/unlock", json={"pin": PIN})
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            status = c.get(f"/api/documents/{doc_id}").json()["status"]
            if status in ("ready", "needs_review", "failed"):
                break
            time.sleep(0.3)
        assert status in ("ready", "needs_review")  # finished after unlock


def test_pin_protects_the_key_file(tmp_path: Path) -> None:
    store = KeyStore(tmp_path)
    key = store.load_plain()
    store.set_pin(PIN, key)
    assert not store.plain.exists() and store.wrapped.exists()
    assert key not in store.wrapped.read_bytes()
    assert store.unlock(PIN) == key
    with pytest.raises(WrongPin):
        store.unlock("1234")
    store.remove_pin(key)
    assert store.plain.read_bytes() == key and not store.wrapped.exists()


def test_app_starts_locked_when_a_pin_is_set(tmp_path: Path) -> None:
    with make(tmp_path) as c:
        c.post("/api/auth/pin", json={"new": PIN})
    with make(tmp_path) as c:  # restart
        assert c.get("/api/status").json()["locked"] is True
        assert not crypto.ready()
        assert c.get("/api/documents").status_code == 401
        c.post("/api/auth/unlock", json={"pin": PIN})
        assert c.get("/api/documents").status_code == 200


def test_lan_access_requires_a_pin(tmp_path: Path) -> None:
    with make(tmp_path, findoc_auth="on", findoc_bind="0.0.0.0") as c:
        assert c.get("/api/bills").json()["detail"] == "pin_required"
        assert c.get("/api/status").json()["pin_required"] is True
        assert c.post("/api/auth/pin", json={"new": PIN}).status_code == 200
        assert c.get("/api/bills").status_code == 200
        assert c.request("DELETE", "/api/auth/pin", json={"pin": PIN}).status_code == 409


def test_weak_pins_refused(client: TestClient) -> None:
    assert client.post("/api/auth/pin", json={"new": "12"}).status_code == 422
    assert client.post("/api/auth/pin", json={"new": "1111"}).status_code == 422


# ---------------------------------------------------------------- modes, setup, settings


def test_setup_check_and_complete(client: TestClient) -> None:
    check = client.get("/api/setup/check").json()
    assert check["recommended"] in ("demo", "private_real", "real_paid") and check["ram_gb"] > 0
    assert client.get("/api/status").json()["setup_done"] is False
    assert client.post("/api/setup/complete", json={"mode": "demo"}).status_code == 200
    assert client.get("/api/status").json()["setup_done"] is True


def test_paid_mode_needs_confirmation_and_is_audited(client: TestClient) -> None:
    r = client.put("/api/settings", json={"mode": "real_paid"})
    assert r.status_code == 422 and "paid, billed account" in r.json()["detail"]
    ok = client.put("/api/settings", json={"mode": "real_paid", "paid_confirmed": True}).json()
    assert ok["mode"] == "real_paid" and ok["paid_confirmed_at"]
    assert any(p["policy"] == "paid" for p in ok["providers"])
    with client.app.state.sessions() as s:  # type: ignore[attr-defined]
        from sqlalchemy import select

        from backend.adapters.db.models import AuditLog

        changes = [
            json.loads(a.details)
            for a in s.scalars(select(AuditLog).where(AuditLog.action == "mode_change"))
        ]
    assert changes[-1] == {"from": "demo", "to": "real_paid", "paid_confirmed": True}


def test_paid_mode_needs_a_key(tmp_path: Path) -> None:
    with make(tmp_path, gemini_api_key=None) as c:
        r = c.put("/api/settings", json={"mode": "real_paid", "paid_confirmed": True})
        assert r.status_code == 422 and "API key" in r.json()["detail"]


def test_settings_validation(client: TestClient) -> None:
    assert client.put("/api/settings", json={"home_state": "99"}).status_code == 422
    assert client.put("/api/settings", json={"retention_days": -1}).status_code == 422
    out = client.put(
        "/api/settings",
        json={"home_state": "27", "retention_days": 30, "monthly_spend_cap_inr": 500},
    ).json()
    assert (out["home_state"], out["retention_days"], out["monthly_spend_cap_inr"]) == (
        "27",
        30,
        500,
    )
    assert "key" not in json.dumps(out["providers"]).replace("api_key", "")  # never the key itself


# ---------------------------------------------------------------- retention, backups


def test_originals_auto_deleted_after_retention(tmp_path: Path) -> None:
    with make(tmp_path, retention_days=30) as c:
        process_samples(c, 3)
        root = c.app.state.storage.root  # type: ignore[attr-defined]
        before = len(list(root.iterdir()))
        assert before >= 6  # originals + page images
        sessions = c.app.state.sessions  # type: ignore[attr-defined]
        with sessions.begin() as s:
            s.execute(update(Document).values(created_at=utcnow() - timedelta(days=31)))
        w = worker(c)
        w.housekeeping(force=True)
        assert list(root.iterdir()) == []
        doc = c.get("/api/documents").json()[0]
        review = c.get(f"/api/documents/{doc['id']}/review").json()
        assert review["fields"] is not None  # extracted data is kept
        assert all(not p["has_image"] for p in review["pages"])


def test_retention_zero_deletes_right_after_confirm(tmp_path: Path) -> None:
    with make(tmp_path, retention_days=0) as c:
        process_samples(c, 1)
        doc = c.get("/api/documents").json()[0]
        c.post(f"/api/documents/{doc['id']}/confirm", json={})
        assert list(c.app.state.storage.root.iterdir()) == []  # type: ignore[attr-defined]


def test_backups_kept_and_restored(tmp_path: Path) -> None:
    from datetime import UTC, datetime

    settings = make_settings(tmp_path, findoc_mode="demo")
    with make(tmp_path) as c:
        process_samples(c, 2)
        for i in range(KEEP + 3):
            make_backup(
                settings.db_path,
                settings.findoc_data_dir,
                "daily",
                datetime(2026, 1, 1 + i, tzinfo=UTC),
            )
        assert len(list_backups(settings.findoc_data_dir)) == KEEP
        name = c.post("/api/backups").json()["name"]
        assert c.post("/api/backups/..%2F..%2Fetc%2Fpasswd/restore").status_code == 404
        assert c.post("/api/backups/not-a-backup.db/restore").status_code == 404
        before = len(c.get("/api/documents").json())
        sid = c.get("/api/samples").json()[5]["id"]
        c.post(f"/api/samples/{sid}/process")
        assert len(c.get("/api/documents").json()) == before + 1
        assert c.post(f"/api/backups/{name}/restore").json()["status"] == "scheduled"
    with make(tmp_path) as c:  # restart applies the restore
        assert len(c.get("/api/documents").json()) == before
        assert any("before-restore" in b["name"] for b in c.get("/api/backups").json())


# ---------------------------------------------------------------- delete everything


def test_delete_everything_leaves_nothing_behind(tmp_path: Path) -> None:
    settings = make_settings(tmp_path, findoc_mode="demo")
    data = settings.findoc_data_dir
    with make(tmp_path) as c:
        process_samples(c)
        for d in c.get("/api/bills").json():
            if d["status"] in ("ready", "needs_review"):
                c.post(f"/api/documents/{d['id']}/confirm", json={})
        c.post("/api/ask", json={"question": "How much did I spend?"})
        c.post("/api/backups")
        old_key = (data / "vault.key").read_bytes()
        pii = [
            v
            for f in (SAMPLES / "labels").glob("*.json")
            for v in json.loads(f.read_text())["pii"].values()
        ]
        vendors = [json.loads(f.read_text())["fields"].get("seller_name") or json.loads(f.read_text())["fields"]["restaurant_name"]
                   for f in (SAMPLES / "labels").glob("*.json")]  # fmt: skip

        assert c.post("/api/data/delete-all", json={"confirm": "nope"}).status_code == 422
        assert (
            c.post("/api/data/delete-all", json={"confirm": "DELETE"}).json()["status"] == "deleted"
        )

        con = sqlite3.connect(data / "findoc.db")
        con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        for table in ("documents", "jobs", "pages", "pii_vault", "extractions", "checks", "bills",
                      "bill_lines", "corrections", "cache", "llm_calls", "questions"):  # fmt: skip
            assert con.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0, table
        assert [a for (a,) in con.execute("SELECT action FROM audit_log")] == ["delete_all"]
        con.close()
        raw = (data / "findoc.db").read_bytes()
        wal = data / "findoc.db-wal"
        raw += wal.read_bytes() if wal.exists() else b""
        assert not [v for v in pii if v.encode() in raw]
        assert not [v for v in vendors if v.encode() in raw]  # even business data is gone
        for sub in ("files", "cache", "exports", "backups"):
            assert list((data / sub).iterdir()) == [], sub
        assert (data / "vault.key").read_bytes() != old_key  # new encryption key
        # The app keeps working afterwards.
        process_samples(c, 1)
        assert len(c.get("/api/documents").json()) == 1


def test_delete_everything_needs_the_pin_when_set(client: TestClient) -> None:
    client.post("/api/auth/pin", json={"new": PIN})
    assert client.post("/api/data/delete-all", json={"confirm": "DELETE"}).status_code == 422
    assert (
        client.post("/api/data/delete-all", json={"confirm": "DELETE", "pin": "0000"}).status_code
        == 401
    )
    assert (
        client.post("/api/data/delete-all", json={"confirm": "DELETE", "pin": PIN}).status_code
        == 200
    )
    assert client.get("/api/bills").status_code == 200  # still unlocked with the new key


def test_export_all_has_no_personal_details(client: TestClient) -> None:
    process_samples(client, 4)
    for d in client.get("/api/bills").json():
        if d["status"] in ("ready", "needs_review"):
            client.post(f"/api/documents/{d['id']}/confirm", json={})
    import io
    import zipfile

    z = zipfile.ZipFile(io.BytesIO(client.get("/api/data/export.zip").content))
    assert set(z.namelist()) == {"findoc-all.xlsx", "findoc-all.json"}
    blob = z.read("findoc-all.json").decode()
    pii = [
        v
        for f in (SAMPLES / "labels").glob("*.json")
        for v in json.loads(f.read_text())["pii"].values()
    ]
    assert json.loads(blob)["bills"] and not [v for v in pii if v in blob]
