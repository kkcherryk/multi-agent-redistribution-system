"""Uploaded file bytes. SQLite (local): files on disk. Hosted database: in the database, because free hosts such as
Render wipe the disk on every restart."""
from __future__ import annotations

import threading
from collections import OrderedDict
from pathlib import Path

from sqlalchemy import delete as sql_delete
from sqlalchemy.orm import Session

from .models import StoredFile


# The portals redraw their lists every 15-20 seconds. Without this, every photo on them left the hosted database again
# each time, which used up its monthly transfer allowance. A stored file never changes, so recent ones stay in memory.
CACHE_BYTES = 48 * 1024 * 1024
_recent: OrderedDict[tuple[int, str], bytes] = OrderedDict()  # (database, key) -> bytes, least recently used first
_lock = threading.Lock()


def _remember(where: tuple[int, str], data: bytes) -> None:
    with _lock:
        _recent.pop(where, None)
        _recent[where] = data
        while sum(map(len, _recent.values())) > CACHE_BYTES:
            _recent.popitem(last=False)


def _in_db(db: Session) -> bool:
    return db.get_bind().dialect.name != "sqlite"


def save(db: Session, folder: Path, key: str, data: bytes) -> None:
    if _in_db(db):
        db.add(StoredFile(key=key, data=data))
        db.flush()
    else:
        folder.mkdir(parents=True, exist_ok=True)
        (folder / key).write_bytes(data)


def load(db: Session, folder: Path, key: str) -> bytes | None:
    if _in_db(db):
        where = (id(db.get_bind()), key)
        with _lock:
            data = _recent.get(where)
            if data is not None:
                _recent.move_to_end(where)
                return data
        row = db.get(StoredFile, key)
        if row is None:
            return None
        _remember(where, row.data)
        return row.data
    path = folder / key
    return path.read_bytes() if path.exists() else None


def remove(db: Session, folder: Path, key: str) -> None:
    if _in_db(db):
        with _lock:
            _recent.pop((id(db.get_bind()), key), None)
        db.execute(sql_delete(StoredFile).where(StoredFile.key == key))
    else:
        (folder / key).unlink(missing_ok=True)
