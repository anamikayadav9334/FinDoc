"""API keys must never be written to the log files."""

from __future__ import annotations

import logging
from pathlib import Path

from backend.logging_setup import configure_logging, redact_secrets

FAKE_KEY = "AQ.FakeKeyForTests0123456789abcdefXYZ"


def test_redacts_key_in_query_string() -> None:
    url = f"POST https://generativelanguage.googleapis.com/v1beta/models/x:generateContent?key={FAKE_KEY} 200"
    out = redact_secrets(url)
    assert FAKE_KEY not in out
    assert "key=[REDACTED]" in out


def test_redacts_bearer_and_prefixed_keys() -> None:
    text = "Authorization: Bearer abcdefghijklmnop12345 sk-ant-abcdefghijklmnop1234 AIzaSyA1234567890abcdefghijklmn"
    out = redact_secrets(text)
    assert "abcdefghijklmnop12345" not in out
    assert "sk-ant-abcdefghijklmnop1234" not in out
    assert "AIzaSyA1234567890abcdefghijklmn" not in out


def test_plain_text_untouched() -> None:
    assert redact_secrets("document 21: read 1 page(s)") == "document 21: read 1 page(s)"


def test_log_file_never_holds_key(tmp_path: Path) -> None:
    configure_logging(tmp_path)
    try:
        assert logging.getLogger("httpx").level == logging.WARNING
        logging.getLogger("httpx").warning("HTTP Request: POST https://x.test/m?key=%s", FAKE_KEY)
        logging.getLogger("findoc.test").info("retry with token=%s&x=1", FAKE_KEY)
        for h in logging.getLogger().handlers:
            h.flush()
        text = (tmp_path / "findoc.log").read_text()
        assert FAKE_KEY not in text
        assert "[REDACTED]" in text
    finally:
        root = logging.getLogger()
        for h in list(root.handlers):
            if getattr(h, "_findoc", False):
                root.removeHandler(h)
                h.close()
