"""Uploaded file bytes. SQLite (local): files on disk. Hosted database: in the database, because free hosts such as
Render wipe the disk on every restart."""
from __future__ import annotations

from pathlib import Path

from sqlalchemy import delete as sql_delete
from sqlalchemy.orm import Session

from .models import StoredFile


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
        row = db.get(StoredFile, key)
        return row.data if row else None
    path = folder / key
    return path.read_bytes() if path.exists() else None


def remove(db: Session, folder: Path, key: str) -> None:
    if _in_db(db):
        db.execute(sql_delete(StoredFile).where(StoredFile.key == key))
    else:
        (folder / key).unlink(missing_ok=True)
