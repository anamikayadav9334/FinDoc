"""Entry point: `uv run findoc` (native) or the Docker CMD."""

from __future__ import annotations

import uvicorn

from backend.api.app import create_app
from backend.config import get_settings
from backend.logging_setup import configure_logging


def run() -> None:
    settings = get_settings()
    configure_logging(settings.findoc_data_dir / "logs")
    uvicorn.run(
        create_app(settings),
        host=settings.listen_host,
        port=settings.findoc_port,
        log_config=None,
    )


if __name__ == "__main__":
    run()
