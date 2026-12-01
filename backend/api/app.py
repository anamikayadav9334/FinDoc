"""FastAPI application factory. Serves the JSON API under /api and the built React UI."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse

from backend import __version__
from backend.adapters import crypto
from backend.adapters.db.engine import (
    make_engine,
    make_sessionmaker,
    read_setting_overrides,
    run_migrations,
    session_scope,
)
from backend.adapters.llm.router import LlmRouter
from backend.adapters.storage.local import LocalStorage
from backend.api.ask import router as ask_router
from backend.api.documents import router as documents_router
from backend.api.llm import router as llm_router
from backend.api.reports import router as reports_router
from backend.api.review import router as review_router
from backend.config import Mode, Settings, apply_overrides, get_settings
from backend.startup import check_bind, ensure_data_dirs, run_startup_checks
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


def create_app(settings: Settings | None = None, frontend_dist: Path | None = None) -> FastAPI:
    base_settings = settings or get_settings()
    dist = frontend_dist if frontend_dist is not None else DEFAULT_FRONTEND_DIST

    # Refuse to build an app that would listen on the network without auth.
    check_bind(base_settings)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        ensure_data_dirs(base_settings)
        crypto.configure(crypto.load_or_create_key(base_settings.key_file))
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
        )
        app.state.worker = worker
        if base_settings.worker_autostart:
            worker.start()
        else:
            worker.recover()
        try:
            yield
        finally:
            worker.stop()
            shutdown_sandbox()
            engine.dispose()

    app = FastAPI(title="FinDoc", version=__version__, lifespan=lifespan)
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
        return {
            "version": __version__,
            "mode": s.findoc_mode.value,
            **MODE_LABELS[s.findoc_mode],
            "data_dir": str(s.findoc_data_dir),
            "checks": [c.as_dict() for c in request.app.state.startup_checks],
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
