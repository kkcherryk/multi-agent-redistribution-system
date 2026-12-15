"""Shared policy storage for host training, simulation and live dispatch."""
from pathlib import Path

from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from .models import DispatchPolicy


def save_policy(db: Session, policy: dict, *, replace: bool = True) -> None:
    insert = sqlite_insert if db.get_bind().dialect.name == "sqlite" else pg_insert
    statement = insert(DispatchPolicy).values(id=1, policy=policy)
    if replace:
        statement = statement.on_conflict_do_update(index_elements=["id"], set_={"policy": statement.excluded.policy})
    else:
        statement = statement.on_conflict_do_nothing(index_elements=["id"])
    db.execute(statement)


def read_policy(db: Session, path: Path | None) -> dict | None:
    from simulation.learning import load_policy, validate_policy

    saved = db.get(DispatchPolicy, 1, populate_existing=True)
    if saved is not None:
        return validate_policy(saved.policy)
    return load_policy(path)
