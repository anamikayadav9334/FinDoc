"""Entry point: `uv run findoc` (native) or the Docker CMD."""

from __future__ import annotations

import uvicorn

from backend.api.app import create_app
from backend.config import get_settings


def run() -> None:
    settings = get_settings()
    uvicorn.run(create_app(settings), host=settings.listen_host, port=settings.findoc_port)


if __name__ == "__main__":
    run()
