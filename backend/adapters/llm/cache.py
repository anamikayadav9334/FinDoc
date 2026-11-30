"""Response cache in the SQLite `cache` table.

Key = task + model + prompt version + schema version + hash of the masked input, so a new
prompt or model means a fresh cache. Only outputs that passed validation are stored.
The cache fails open: if it breaks, the model is simply called.
"""

from __future__ import annotations

import hashlib
import json
import logging
from datetime import timedelta
from typing import Any

from sqlalchemy import delete
from sqlalchemy.orm import Session, sessionmaker

from backend.adapters.db.models import CacheEntry, utcnow

log = logging.getLogger("findoc.llm.cache")


def cache_key(
    task: str, model: str, prompt_version: str, schema_version: str, masked_input: str
) -> str:
    input_hash = hashlib.sha256(masked_input.encode("utf-8")).hexdigest()
    raw = "\x1f".join([task, model, prompt_version, schema_version, input_hash])
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


class ResponseCache:
    def __init__(self, sessions: sessionmaker[Session], days: int) -> None:
        self.sessions = sessions
        self.days = days

    def get(self, key: str) -> dict[str, Any] | None:
        try:
            with self.sessions() as s:
                entry = s.get(CacheEntry, key)
                if entry is None:
                    return None
                if entry.expires_at <= utcnow():
                    s.delete(entry)
                    s.commit()
                    return None
                value: dict[str, Any] = json.loads(entry.value_json)
                return value
        except Exception:
            log.warning("cache read failed; calling the model instead", exc_info=True)
            return None

    def put(self, key: str, kind: str, value: dict[str, Any], document_id: int | None) -> None:
        if self.days <= 0:
            return
        try:
            with self.sessions.begin() as s:
                s.merge(
                    CacheEntry(
                        key=key,
                        kind=kind,
                        document_id=document_id,
                        value_json=json.dumps(value),
                        expires_at=utcnow() + timedelta(days=self.days),
                    )
                )
        except Exception:
            log.warning("cache write failed", exc_info=True)

    def delete_for_document(self, document_id: int) -> None:
        with self.sessions.begin() as s:
            s.execute(delete(CacheEntry).where(CacheEntry.document_id == document_id))
