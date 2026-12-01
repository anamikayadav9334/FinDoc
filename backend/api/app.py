"""FastAPI application factory. Serves the JSON API under /api and the built React UI."""

from __future__ import annotations

import asyncio
import contextlib
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse

from backend import __version__
from backend.adapters import crypto
from backend.adapters.db.backup import apply_pending_restore, make_backup
from backend.adapters.db.engine import (
    make_engine,
    make_sessionmaker,
    migrations_current,
    read_setting_overrides,
    run_migrations,
    session_scope,
)
from backend.adapters.db.models import Setting
from backend.adapters.keystore import KeyStore
from backend.adapters.llm.providers import main_model
from backend.adapters.llm.router import LlmRouter
from backend.adapters.storage.local import LocalStorage
from backend.api.ask import router as ask_router
from backend.api.documents import router as documents_router
from backend.api.llm import router as llm_router
from backend.api.reports import router as reports_router
from backend.api.review import router as review_router
from backend.api.security import COOKIE, LockState, install_lock_middleware
from backend.api.security import router as auth_router
from backend.api.settings_api import router as settings_router
from backend.config import Mode, Settings, apply_overrides, get_settings
from backend.startup import CheckResult, check_ai, check_bind, ensure_data_dirs, run_startup_checks
from backend.worker.pipeline import StepContext
from backend.worker.runner import Worker
from backend.worker.sandbox import shutdown as shutdown_sandbox

DEFAULT_FRONTEND_DIST = Path(__file__).resolve().parents[2] / "frontend" / "dist"

MODE_LABELS: dict[Mode, dict[str, str]] = {
    Mode.DEMO: {"banner": "DEMO MODE", "data_goes": "Sample bills only. Fake data only."},
    Mode.PRIVATE_REAL: {
        "banner": "REAL DATA MODE",
        "data_goes": "Private: nothing leaves this computer.",
    },
    Mode.REAL_PAID: {
        "banner": "REAL DATA MODE",
        "data_goes": "Masked text goes to your paid AI provider.",
    },
}


AI_CHECK_TTL_S = 15.0


def live_checks(request: Request, settings: Settings) -> list[CheckResult]:
    """Startup checks, with the AI check re-run for the current mode (cached briefly):
    the mode can change in Settings, and Ollama can be started or stopped at any time."""
    state = request.app.state
    now = time.monotonic()
    cached = getattr(state, "ai_check", None)
    key = (settings.findoc_mode, main_model(settings), settings.ollama_url)
    if cached is None or cached[0] != key or now - cached[1] > AI_CHECK_TTL_S:
        cached = (key, now, check_ai(settings))
        state.ai_check = cached
    return [cached[2] if c.name == "ai" else c for c in state.startup_checks]


def create_app(settings: Settings | None = None, frontend_dist: Path | None = None) -> FastAPI:
    base_settings = settings or get_settings()
    dist = frontend_dist if frontend_dist is not None else DEFAULT_FRONTEND_DIST

    # Refuse to build an app that would listen on the network without auth.
    check_bind(base_settings)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        ensure_data_dirs(base_settings)
        data_dir, db_path = base_settings.findoc_data_dir, base_settings.db_path
        apply_pending_restore(db_path, data_dir)  # a restore chosen in Settings
        if db_path.exists():
            probe = make_engine(base_settings.db_url)
            try:
                if not migrations_current(probe, base_settings.db_url):
                    make_backup(db_path, data_dir, "before-update")  # backed up before migrating
            finally:
                probe.dispose()
        keystore = KeyStore(data_dir)
        if keystore.has_pin():
            crypto.clear()  # starts locked: the PIN unlocks the data key
        else:
            crypto.configure(keystore.load_plain())
        app.state.lock = LockState(keystore, base_settings.idle_lock_minutes)
        app.state.base_settings = base_settings
        run_migrations(base_settings.db_url)
        engine = make_engine(base_settings.db_url)
        sessions = make_sessionmaker(engine)
        app.state.engine = engine
        app.state.sessions = sessions
        app.state.startup_checks = run_startup_checks(engine, base_settings)
        app.state.storage = LocalStorage(base_settings.files_dir)

        def effective() -> Settings:
            with session_scope(sessions) as session:
                return apply_overrides(base_settings, read_setting_overrides(session))

        app.state.effective_settings = effective
        app.state.llm = LlmRouter(sessions, effective)
        worker = Worker(
            sessions,
            StepContext(settings=base_settings, storage=app.state.storage, llm=app.state.llm),
            threads=base_settings.worker_threads,
            settings_fn=effective,
        )
        app.state.worker = worker
        if base_settings.worker_autostart:
            worker.start()
        else:
            worker.recover()

        async def auto_lock() -> None:
            while True:
                await asyncio.sleep(30)
                app.state.lock.expire_idle()

        locker = asyncio.create_task(auto_lock())
        try:
            yield
        finally:
            locker.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await locker
            worker.stop()
            shutdown_sandbox()
            engine.dispose()

    app = FastAPI(title="FinDoc", version=__version__, lifespan=lifespan)
    install_lock_middleware(app)
    app.include_router(auth_router)
    app.include_router(settings_router)
    app.include_router(review_router)  # before /documents/{id} routes (bulk-* paths)
    app.include_router(documents_router)
    app.include_router(llm_router)
    app.include_router(reports_router)
    app.include_router(ask_router)

    def effective_settings(request: Request) -> Settings:
        settings: Settings = request.app.state.effective_settings()
        return settings

    @app.get("/api/health")
    def health() -> dict[str, str]:
        return {"status": "ok", "version": __version__}

    @app.get("/api/status")
    def status(request: Request) -> dict[str, Any]:
        s = effective_settings(request)
        lock: LockState = request.app.state.lock
        with request.app.state.sessions() as session:
            row = session.get(Setting, "setup_done")
        return {
            "version": __version__,
            "mode": s.findoc_mode.value,
            **MODE_LABELS[s.findoc_mode],
            "data_dir": str(s.findoc_data_dir),
            "checks": [c.as_dict() for c in live_checks(request, s)],
            "setup_done": bool(row and row.value == "1"),
            "pin_set": lock.pin_set,
            "locked": lock.pin_set and not lock.valid(request.cookies.get(COOKIE)),
            "pin_required": s.findoc_auth.value == "on" and not lock.pin_set,
        }

    if dist.is_dir():
        index = dist / "index.html"

        @app.get("/{path:path}", include_in_schema=False)
        def spa(path: str) -> FileResponse:
            if path.startswith("api/"):
                raise HTTPException(status_code=404)
            candidate = (dist / path).resolve()
            if path and candidate.is_file() and candidate.is_relative_to(dist.resolve()):
                return FileResponse(candidate)
            return FileResponse(index)

    return app
