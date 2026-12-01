"""Settings, first-run setup, your data (export all / delete everything) and backups."""

from __future__ import annotations

import io
import json
import os
import shutil
import zipfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from backend.adapters import crypto
from backend.adapters.db.backup import list_backups, make_backup, schedule_restore
from backend.adapters.db.models import (
    AuditLog,
    Bill,
    Check,
    Correction,
    LlmCall,
    Question,
    Setting,
)
from backend.adapters.llm.providers import LOCAL_PREFIXES, tiers
from backend.adapters.llm.router import _ollama_reachable
from backend.adapters.rules_files import load_all
from backend.api.security import LockState
from backend.config import Mode, Settings
from backend.core.gstin import STATE_CODES

router = APIRouter(prefix="/api")

USER_TABLES = [  # children first
    "bill_lines", "bills", "corrections", "checks", "extractions", "pii_vault", "pages",
    "cache", "llm_calls", "questions", "jobs", "documents", "audit_log",
]  # fmt: skip
MODE_TEXT = {
    Mode.DEMO: "Demo",
    Mode.PRIVATE_REAL: "Private real",
    Mode.REAL_PAID: "Real + paid API",
}


def _settings(request: Request) -> Settings:
    s: Settings = request.app.state.effective_settings()
    return s


def _set(request: Request, values: dict[str, str]) -> None:
    with request.app.state.sessions() as s:
        for key, value in values.items():
            row = s.get(Setting, key)
            if row is None:
                s.add(Setting(key=key, value=value))
            else:
                row.value = value
        s.commit()


def _get(request: Request, key: str) -> str | None:
    with request.app.state.sessions() as s:
        row = s.get(Setting, key)
        return row.value if row else None


def _audit(request: Request, action: str, details: dict[str, Any]) -> None:
    with request.app.state.sessions() as s:
        s.add(AuditLog(action=action, target="settings", details=json.dumps(details)))
        s.commit()


def ram_gb() -> float:
    try:
        return round(os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 1024**3, 1)
    except (ValueError, OSError, AttributeError):
        return 0.0


def _hosted_key_prefix(settings: Settings) -> str | None:
    if settings.gemini_api_key:
        return "gemini"
    if settings.openai_api_key:
        return "openai"
    return None


def _dir_size(path: Path) -> int:
    return sum(f.stat().st_size for f in path.rglob("*") if f.is_file()) if path.exists() else 0


# ------------------------------------------------------------------ setup


@router.get("/setup/check")
def setup_check(request: Request) -> dict[str, Any]:
    """What this computer can do, and the mode we recommend."""
    settings = _settings(request)
    ram = ram_gb()
    ollama = _ollama_reachable(settings.ollama_url)
    key = _hosted_key_prefix(settings)
    if ram >= 16 and ollama:
        recommended, why = (
            Mode.PRIVATE_REAL,
            "Private real will work well here: enough memory and Ollama is running.",
        )
    elif key:
        recommended, why = (
            Mode.REAL_PAID,
            "For real bills, use Real + paid API: under 16 GB RAM or no Ollama for local AI.",
        )
    else:
        recommended, why = (
            Mode.DEMO,
            "Start with Demo to explore. For real bills, run Ollama (16 GB RAM) or add a paid API key.",
        )
    return {
        "ram_gb": ram, "ollama": ollama, "api_key": key, "recommended": recommended.value,
        "why": why, "setup_done": _get(request, "setup_done") == "1",
        "pin_set": request.app.state.lock.pin_set, "data_dir": str(settings.findoc_data_dir),
    }  # fmt: skip


class SetupIn(BaseModel):
    mode: Mode
    paid_confirmed: bool = False


def _apply_mode(request: Request, mode: Mode, paid_confirmed: bool) -> None:
    settings = _settings(request)
    values = {"findoc_mode": mode.value}
    if mode is Mode.REAL_PAID:
        prefix = _hosted_key_prefix(settings)
        if not prefix:
            raise HTTPException(
                422, "Add your paid API key to .env first (GEMINI_API_KEY or OPENAI_API_KEY)."
            )
        if not paid_confirmed and not settings.paid_api_confirmed_at:
            raise HTTPException(422, "Confirm that this API key belongs to a paid, billed account.")
        if paid_confirmed:
            values["paid_api_confirmed_at"] = datetime.now(UTC).isoformat(timespec="seconds")
        values["llm_provider_policy"] = f"{prefix}=paid,ollama=local"
    previous = settings.findoc_mode
    _set(request, values)
    if previous is not mode or paid_confirmed:
        _audit(
            request,
            "mode_change",
            {"from": previous.value, "to": mode.value, "paid_confirmed": paid_confirmed},
        )


@router.post("/setup/complete")
def setup_complete(request: Request, body: SetupIn) -> dict[str, Any]:
    _apply_mode(request, body.mode, body.paid_confirmed)
    _set(request, {"setup_done": "1"})
    return {"status": "done", "mode": body.mode.value}


# ------------------------------------------------------------------ settings


class SettingsIn(BaseModel):
    mode: Mode | None = None
    paid_confirmed: bool = False
    monthly_spend_cap_inr: int | None = Field(default=None, ge=0, le=1_000_000)
    retention_days: int | None = Field(default=None, ge=0, le=3650)
    home_state: str | None = None
    review_confidence: float | None = Field(default=None, ge=0.5, le=0.99)


@router.get("/settings")
def get_settings_view(request: Request) -> dict[str, Any]:
    settings = _settings(request)
    lock: LockState = request.app.state.lock
    providers = []
    for p in tiers(settings).values():
        local = p.prefix in LOCAL_PREFIXES
        providers.append({
            "tier": p.tier, "model": p.model, "policy": p.policy.value, "local": local,
            "ready": _ollama_reachable(settings.ollama_url) if local else bool(p.api_key),
        })  # fmt: skip
    with request.app.state.sessions() as s:
        start = datetime.now(UTC).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        paid = s.scalar(
            select(func.coalesce(func.sum(LlmCall.cost_paise), 0)).where(
                LlmCall.created_at >= start, LlmCall.policy == "paid"
            )
        )
        local_calls = s.scalar(
            select(func.count())
            .select_from(LlmCall)
            .where(LlmCall.created_at >= start, LlmCall.policy == "local", LlmCall.status == "ok")
        )
        cache_hits = s.scalar(
            select(func.count())
            .select_from(LlmCall)
            .where(LlmCall.created_at >= start, LlmCall.status == "cache_hit")
        )
    try:
        rules = {k: v.file_version for k, v in load_all(settings.rules_dir).items()}
    except Exception:
        rules = {}
    return {
        "mode": settings.findoc_mode.value,
        "paid_confirmed_at": settings.paid_api_confirmed_at or None,
        "api_key": _hosted_key_prefix(settings),
        "providers": providers,
        "monthly_spend_cap_inr": settings.monthly_spend_cap_inr,
        "retention_days": settings.retention_days,
        "home_state": settings.home_state,
        "states": [{"code": c, "name": n} for c, n in sorted(STATE_CODES.items())],
        "review_confidence": settings.review_confidence,
        "pin_set": lock.pin_set,
        "idle_lock_minutes": int(lock.idle_s // 60),
        "auth": settings.findoc_auth.value,
        "bind": settings.findoc_bind,
        "data_dir": str(settings.findoc_data_dir),
        "data_size_bytes": _dir_size(settings.findoc_data_dir),
        "usage": {
            "paid_spend_paise": int(paid or 0),
            "local_calls": int(local_calls or 0),
            "cache_hits": int(cache_hits or 0),
        },
        "rules": rules,
        "backups": [
            {"name": b.name, "size": b.stat().st_size}
            for b in list_backups(settings.findoc_data_dir)
        ],
    }


@router.put("/settings")
def put_settings(request: Request, body: SettingsIn) -> dict[str, Any]:
    if body.mode is not None:
        _apply_mode(request, body.mode, body.paid_confirmed)
    values: dict[str, str] = {}
    if body.monthly_spend_cap_inr is not None:
        values["monthly_spend_cap_inr"] = str(body.monthly_spend_cap_inr)
    if body.retention_days is not None:
        values["retention_days"] = str(body.retention_days)
    if body.home_state is not None:
        if body.home_state not in STATE_CODES:
            raise HTTPException(422, "Choose a valid GST state.")
        values["home_state"] = body.home_state
    if body.review_confidence is not None:
        values["review_confidence"] = str(body.review_confidence)
    if values:
        _set(request, values)
        _audit(request, "settings_change", {k: v for k, v in values.items()})
    return get_settings_view(request)


# ------------------------------------------------------------------ your data


@router.get("/data/export.zip")
def export_all(request: Request) -> Response:
    """Everything you confirmed, as Excel + JSON. Personal details stay in the vault."""
    from backend.api.reports import _data
    from backend.core.reports.build import excel

    report = _data(request, "", "", "")
    with request.app.state.sessions() as s:
        bills = [
            {"bill_id": b.id, "doc_type": b.doc_type, "vendor": b.vendor, "bill_date": b.bill_date.isoformat(),
             "total_paise": b.total, "fields": json.loads(b.fields_json),
             "checks": [{"rule": c.rule_id, "result": c.result, "message": c.message, "dismissed": c.dismissed}
                        for c in s.scalars(select(Check).where(Check.document_id == b.document_id))]}
            for b in s.scalars(select(Bill).order_by(Bill.bill_date))
        ]  # fmt: skip
        corrections = [
            {"field": c.field, "model": c.model_value, "user": c.user_value}
            for c in s.scalars(select(Correction))
        ]
        questions = [
            {"question": q.question, "sql": q.sql, "answer": q.answer, "feedback": q.feedback}
            for q in s.scalars(select(Question))
        ]
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("findoc-all.xlsx", excel(report))
        z.writestr("findoc-all.json", json.dumps({
            "exported_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "bills": bills, "corrections": corrections, "questions": questions,
        }, indent=2, default=str))  # fmt: skip
    _audit(request, "export_all", {"bills": len(bills)})
    return Response(buf.getvalue(), media_type="application/zip",
                    headers={"Content-Disposition": 'attachment; filename="findoc-export.zip"'})  # fmt: skip


class DeleteAllIn(BaseModel):
    confirm: Literal["DELETE"]
    pin: str | None = None


@router.post("/data/delete-all")
def delete_everything(request: Request, body: DeleteAllIn) -> dict[str, Any]:
    """Remove every bill, file, vault value, cache entry, log and backup; then compact the
    database and switch to a new encryption key, so nothing is left to recover."""
    settings = _settings(request)
    lock: LockState = request.app.state.lock
    if lock.pin_set:
        if not body.pin:
            raise HTTPException(422, "Enter your PIN to delete everything.")
        lock.check_pin(body.pin)
    worker = request.app.state.worker
    was_running = worker.running
    worker.stop()
    try:
        raw = request.app.state.engine.raw_connection()
        try:
            conn = raw.driver_connection
            assert conn is not None
            conn.isolation_level = None
            conn.execute("PRAGMA secure_delete = ON")
            for table in USER_TABLES:
                conn.execute(f"DELETE FROM {table}")  # noqa: S608 - fixed table names
            conn.execute("VACUUM")
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        finally:
            raw.close()
        data = settings.findoc_data_dir
        for sub in ("files", "cache", "exports", "backups"):
            target = data / sub
            if target.exists():
                shutil.rmtree(target)
            target.mkdir(parents=True, exist_ok=True)
        (data / "restore-pending").unlink(missing_ok=True)
        logs = data / "logs"
        if logs.exists():
            for f in logs.iterdir():
                if f.name == "findoc.log":
                    f.write_text("")
                else:
                    f.unlink(missing_ok=True)
        crypto.configure(lock.keystore.rotate(body.pin if lock.pin_set else None))
        with request.app.state.sessions() as s:
            s.add(AuditLog(action="delete_all", target="app", details=""))
            s.commit()
    finally:
        worker._last_housekeeping = __import__("time").monotonic()  # no instant re-backup
        if was_running:
            worker.start()
    return {"status": "deleted"}


# ------------------------------------------------------------------ backups


@router.get("/backups")
def backups(request: Request) -> list[dict[str, Any]]:
    settings = _settings(request)
    return [
        {"name": b.name, "size": b.stat().st_size} for b in list_backups(settings.findoc_data_dir)
    ]


@router.post("/backups")
def backup_now(request: Request) -> dict[str, str]:
    settings = _settings(request)
    path = make_backup(settings.db_path, settings.findoc_data_dir, "manual")
    return {"name": path.name if path else ""}


@router.post("/backups/{name}/restore")
def restore(request: Request, name: str) -> dict[str, str]:
    settings = _settings(request)
    try:
        schedule_restore(settings.findoc_data_dir, name)
    except (ValueError, FileNotFoundError) as exc:
        raise HTTPException(404, "Backup not found.") from exc
    _audit(request, "restore_scheduled", {"name": name})
    return {
        "status": "scheduled",
        "message": "Restart FinDoc to finish restoring. The current data is saved as a backup first.",
    }
