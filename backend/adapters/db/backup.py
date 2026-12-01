"""Database backups: consistent snapshots with SQLite's online backup API.

Kept in findoc-data/backups/ (last KEEP). A backup is taken before migrations and once a
day. Restoring is done at the next start (never under a running app): Settings schedules
it, startup applies it after saving the current database as a safety copy.
"""

from __future__ import annotations

import re
import shutil
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

KEEP = 7
NAME = re.compile(r"^findoc-\d{8}-\d{6}-[a-z-]+\.db$")
PENDING = "restore-pending"


def backups_dir(data_dir: Path) -> Path:
    return data_dir / "backups"


def make_backup(
    db_path: Path, data_dir: Path, reason: str, now: datetime | None = None
) -> Path | None:
    if not db_path.exists():
        return None
    target_dir = backups_dir(data_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    stamp = (now or datetime.now(UTC)).strftime("%Y%m%d-%H%M%S")
    target = target_dir / f"findoc-{stamp}-{re.sub(r'[^a-z-]', '', reason.lower()) or 'manual'}.db"
    src = sqlite3.connect(db_path)
    dst = sqlite3.connect(target)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    target.chmod(0o600)
    prune(data_dir)
    return target


def list_backups(data_dir: Path) -> list[Path]:
    d = backups_dir(data_dir)
    if not d.is_dir():
        return []
    return sorted(
        (p for p in d.iterdir() if NAME.match(p.name)), key=lambda p: p.name, reverse=True
    )


def prune(data_dir: Path, keep: int = KEEP) -> None:
    for old in list_backups(data_dir)[keep:]:
        old.unlink(missing_ok=True)


def latest_age_hours(data_dir: Path, now: datetime | None = None) -> float | None:
    found = list_backups(data_dir)
    if not found:
        return None
    stamp = datetime.strptime(found[0].name[7:22], "%Y%m%d-%H%M%S").replace(tzinfo=UTC)
    return ((now or datetime.now(UTC)) - stamp).total_seconds() / 3600


def schedule_restore(data_dir: Path, name: str) -> Path:
    if not NAME.match(name):
        raise ValueError("not a FinDoc backup name")
    path = backups_dir(data_dir) / name
    if not path.is_file():
        raise FileNotFoundError(name)
    (data_dir / PENDING).write_text(name)
    return path


def apply_pending_restore(db_path: Path, data_dir: Path) -> str | None:
    """At startup, before migrations: swap in a scheduled backup."""
    marker = data_dir / PENDING
    if not marker.exists():
        return None
    name = marker.read_text().strip()
    marker.unlink()
    if not NAME.match(name) or not (backups_dir(data_dir) / name).is_file():
        return None
    make_backup(db_path, data_dir, "before-restore")
    for suffix in ("-wal", "-shm"):
        Path(f"{db_path}{suffix}").unlink(missing_ok=True)
    shutil.copyfile(backups_dir(data_dir) / name, db_path)
    db_path.chmod(0o600)
    return name
