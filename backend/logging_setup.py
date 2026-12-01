"""Logging: daily files in findoc-data/logs (kept 14 days), personal data scrubbed.

Logs should only ever hold document ids and masked text; the redaction filter is the
safety net for anything that slips through (including exception messages).
"""

from __future__ import annotations

import logging
import logging.handlers
import re
from pathlib import Path

from backend.core.pipeline.pii_patterns import redact

FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"
# API keys must never reach a log: `?key=...` in Gemini URLs, bearer tokens, sk-... keys.
SECRET_PATTERNS = [
    (re.compile(r"(?i)(\b(?:key|api_key|apikey|access_token|token)=)[^&\s\"']+"), r"\1[REDACTED]"),
    (re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._~+/=-]{8,}"), r"\1[REDACTED]"),
    (re.compile(r"\b(sk|sk-ant|gsk|xai)-[A-Za-z0-9_-]{12,}"), "[REDACTED]"),
    (re.compile(r"\bAIza[0-9A-Za-z_-]{20,}"), "[REDACTED]"),
]
# Libraries that log full request URLs (with keys) at INFO.
NOISY_LOGGERS = ("httpx", "httpcore", "LiteLLM", "litellm")


def redact_secrets(text: str) -> str:
    for pattern, repl in SECRET_PATTERNS:
        text = pattern.sub(repl, text)
    return text


class RedactingFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = redact_secrets(redact(record.getMessage()))
        record.args = None
        if record.exc_info:
            text = logging.Formatter().formatException(record.exc_info)
            record.exc_text = redact_secrets(redact(text))
            record.exc_info = None
        if record.stack_info:
            record.stack_info = redact_secrets(redact(record.stack_info))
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
    for name in NOISY_LOGGERS:
        logging.getLogger(name).setLevel(logging.WARNING)
