"""Housekeeping run by the worker: auto-delete original files, daily backup."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta

from sqlalchemy import select, update
from sqlalchemy.orm import Session, sessionmaker

from backend.adapters.db.backup import latest_age_hours, make_backup
from backend.adapters.db.models import Document, Page, utcnow
from backend.adapters.storage.local import FileStorage
from backend.config import Settings
from backend.worker.pipeline import DocStatus, document_file_key

log = logging.getLogger("findoc.housekeeping")


def delete_original(s: Session, storage: FileStorage, doc: Document, now: datetime) -> bool:
    """Remove a bill's original file and page images (extracted data is kept). A file
    shared with another bill (same content) is removed only once none still need it."""
    if doc.original_deleted_at is not None:
        return False
    doc.original_deleted_at = now
    # Column-only reads: page text is encrypted and may not be readable (app locked).
    keys = [k for (k,) in s.execute(select(Page.image_key).where(Page.document_id == doc.id)) if k]
    s.execute(update(Page).where(Page.document_id == doc.id).values(image_key=""))
    # Page images are named after the file's content, so another bill from the same
    # file can point at the same images: keep any image another page still uses.
    shared = set(
        s.scalars(
            select(Page.image_key).where(Page.image_key.in_(keys), Page.document_id != doc.id)
        )
    )
    for key in keys:
        if key not in shared:
            storage.delete(key)
    still_needed = s.scalar(
        select(Document.id).where(
            Document.sha256 == doc.sha256,
            Document.id != doc.id,
            Document.original_deleted_at.is_(None),
        )
    )
    if still_needed is None:
        storage.delete(document_file_key(doc))
    return True


def purge_originals(sessions: sessionmaker[Session], storage: FileStorage, settings: Settings,
                    now: datetime | None = None) -> int:  # fmt: skip
    """Delete originals older than RETENTION_DAYS; with 0, every confirmed bill's original."""
    now = now or utcnow()
    days = settings.retention_days
    done = 0
    with sessions() as s:
        q = select(Document).where(Document.original_deleted_at.is_(None))
        if days > 0:
            q = q.where(Document.created_at < now - timedelta(days=days))
        else:
            q = q.where(Document.status == DocStatus.CONFIRMED)
        for doc in s.scalars(q):
            done += delete_original(s, storage, doc, now)
        s.commit()
    if done:
        log.info("auto-deleted %s original file(s)", done)
    return done


def daily_backup(settings: Settings, now: datetime | None = None) -> bool:
    age = latest_age_hours(settings.findoc_data_dir, now)
    if age is None or age >= 24:
        return make_backup(settings.db_path, settings.findoc_data_dir, "daily", now) is not None
    return False
