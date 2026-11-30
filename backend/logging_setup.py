"""Logging: daily files in findoc-data/logs (kept 14 days), personal data scrubbed.

Logs should only ever hold document ids and masked text; the redaction filter is the
safety net for anything that slips through (including exception messages).
"""

from __future__ import annotations

import logging
import logging.handlers
from pathlib import Path

from backend.core.pipeline.pii_patterns import redact

FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"


class RedactingFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = redact(record.getMessage())
        record.args = None
        if record.exc_info:
            record.exc_text = redact(logging.Formatter().formatException(record.exc_info))
            record.exc_info = None
        if record.stack_info:
            record.stack_info = redact(record.stack_info)
        return True


def configure_logging(logs_dir: Path, level: int = logging.INFO) -> None:
    logs_dir.mkdir(parents=True, exist_ok=True)
    root = logging.getLogger()
    for h in list(root.handlers):
        if getattr(h, "_findoc", False):
            root.removeHandler(h)
    redactor = RedactingFilter()
    file_handler = logging.handlers.TimedRotatingFileHandler(
        logs_dir / "findoc.log", when="midnight", backupCount=14, encoding="utf-8"
    )
    stream_handler = logging.StreamHandler()
    for h in (file_handler, stream_handler):
        h.setFormatter(logging.Formatter(FORMAT))
        h.addFilter(redactor)
        setattr(h, "_findoc", True)  # noqa: B010 - marks our handlers for reconfiguring
        root.addHandler(h)
    root.setLevel(level)
    # Let uvicorn's loggers flow through the same (redacting) handlers.
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        lg = logging.getLogger(name)
        lg.handlers.clear()
        lg.propagate = True
