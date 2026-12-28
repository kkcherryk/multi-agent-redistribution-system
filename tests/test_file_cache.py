"""Photos in the hosted database are read from it once, not at every redraw of a list."""
import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session

from core_service import files
from core_service.models import Base


@pytest.fixture
def hosted(monkeypatch):
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    monkeypatch.setattr(files, "_in_db", lambda db: True)  # act like the hosted database
    files._recent.clear()
    reads = []
    event.listen(engine, "before_cursor_execute",
                 lambda c, cur, sql, *a: reads.append(sql) if sql.startswith("SELECT") and "stored_files" in sql else None)
    yield engine, reads
    files._recent.clear()


def test_a_photo_leaves_the_database_once(hosted, tmp_path):
    engine, reads = hosted
    with Session(engine) as db:
        files.save(db, tmp_path, "a", b"photo")
        db.commit()
    for _ in range(5):
        with Session(engine) as db:
            assert files.load(db, tmp_path, "a") == b"photo"
    assert len(reads) == 1


def test_a_removed_photo_is_gone(hosted, tmp_path):
    engine, _ = hosted
    with Session(engine) as db:
        files.save(db, tmp_path, "a", b"photo")
        db.commit()
        files.load(db, tmp_path, "a")
        files.remove(db, tmp_path, "a")
        db.commit()
    with Session(engine) as db:
        assert files.load(db, tmp_path, "a") is None


def test_memory_stays_bounded(hosted, tmp_path, monkeypatch):
    engine, _ = hosted
    monkeypatch.setattr(files, "CACHE_BYTES", 10)
    with Session(engine) as db:
        for k in "abc":
            files.save(db, tmp_path, k, b"12345")
        db.commit()
        for k in "abc":
            files.load(db, tmp_path, k)
    assert [key for _, key in files._recent] == ["b", "c"]
