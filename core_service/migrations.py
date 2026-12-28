"""Ordered, forward-only schema upgrades for local and hosted databases."""
from sqlalchemy import Column, Integer, MetaData, Table, func, inspect, select, text
from sqlalchemy.engine import Connection, Engine

from .models import Base, DispatchPolicy

versions = Table("schema_migrations", MetaData(), Column("version", Integer, primary_key=True))


def baseline(connection: Connection) -> None:
    # Existing installations already have the original application tables.
    tables = [table for table in Base.metadata.sorted_tables if table is not DispatchPolicy.__table__]
    Base.metadata.create_all(connection, tables=tables)


def add_dispatch_policy(connection: Connection) -> None:
    DispatchPolicy.__table__.create(connection, checkfirst=True)


def add_document_expiry(connection: Connection) -> None:
    have = {c["name"] for c in inspect(connection).get_columns("documents")}
    if "expires_on" not in have:
        connection.execute(text("ALTER TABLE documents ADD COLUMN expires_on DATE"))
    if "expiry_status" not in have:
        connection.execute(text("ALTER TABLE documents ADD COLUMN expiry_status VARCHAR(20)"))


def add_delivery_proof_needs_push(connection: Connection) -> None:
    from .models import PushSubscription

    stamp = "DATETIME" if connection.dialect.name == "sqlite" else "TIMESTAMP WITH TIME ZONE"
    wanted = {
        "ngo_profiles": {"meals_needed": "INTEGER", "meals_needed_on": "DATE"},
        "recipients": {"code_key": "VARCHAR(64)", "code_set_at": stamp, "code_last_step": "INTEGER",
                       "code_fails": "INTEGER NOT NULL DEFAULT 0", "code_locked_until": stamp},
        "handovers": {"confirmed_by_code": "BOOLEAN", "disputed_at": stamp},
    }
    for table, columns in wanted.items():
        have = {c["name"] for c in inspect(connection).get_columns(table)}
        for name, kind in columns.items():
            if name not in have:
                connection.execute(text(f"ALTER TABLE {table} ADD COLUMN {name} {kind}"))
    connection.execute(text("CREATE INDEX IF NOT EXISTS ix_recipients_code_key ON recipients (code_key)"))
    PushSubscription.__table__.create(connection, checkfirst=True)


def add_trust_history(connection: Connection) -> None:
    add_delivery_proof_needs_push(connection)  # the code below reads tables through today's models
    from sqlalchemy.orm import Session
    from .models import Account, TrustBalance, TrustOutcome, TrustChange, TrustReview
    from .trust import _ngo_history, _restaurant_history

    for model in (TrustBalance, TrustOutcome, TrustChange, TrustReview):
        model.__table__.create(connection, checkfirst=True)
    # Freeze the original estimate once, under the migration lock.
    with Session(bind=connection) as db:
        for account in db.scalars(select(Account).where(Account.role.in_(("ngo", "restaurant")))):
            history = _ngo_history if account.role == "ngo" else _restaurant_history
            score = history(db, account.id)["score"]
            db.add(TrustBalance(account_id=account.id, opening=score, score=score))
        db.flush()


def add_pickup_chat(connection: Connection) -> None:
    from .models import PickupMessage

    PickupMessage.__table__.create(connection, checkfirst=True)


def add_handover_proof(connection: Connection) -> None:
    from .handover_proof import new_number
    from .models import DeliveryPhoto

    stamp = "DATETIME" if connection.dialect.name == "sqlite" else "TIMESTAMP WITH TIME ZONE"
    wanted = {
        "restaurant_profiles": {"pickup_number": "VARCHAR(6)"},
        "assignments": {"arrived_at": stamp, "code_fails": "INTEGER NOT NULL DEFAULT 0", "code_locked_until": stamp},
    }
    for table, columns in wanted.items():
        have = {c["name"] for c in inspect(connection).get_columns(table)}
        for name, kind in columns.items():
            if name not in have:
                connection.execute(text(f"ALTER TABLE {table} ADD COLUMN {name} {kind}"))
                if name == "pickup_number":
                    connection.execute(text("CREATE UNIQUE INDEX ux_restaurant_pickup_number "
                                            "ON restaurant_profiles (pickup_number)"))
    DeliveryPhoto.__table__.create(connection, checkfirst=True)
    # every restaurant that already exists gets its permanent number now
    used = set(connection.scalars(text("SELECT pickup_number FROM restaurant_profiles WHERE pickup_number IS NOT NULL")))
    for account_id in list(connection.scalars(text("SELECT account_id FROM restaurant_profiles WHERE pickup_number IS NULL"))):
        number = new_number(used.__contains__)
        used.add(number)
        connection.execute(text("UPDATE restaurant_profiles SET pickup_number = :n WHERE account_id = :a"),
                           {"n": number, "a": account_id})


def add_document_edits(connection: Connection) -> None:
    from .models import DocumentEdit

    DocumentEdit.__table__.create(connection, checkfirst=True)


UPGRADES = (baseline, add_dispatch_policy, add_document_expiry, add_trust_history,
            add_delivery_proof_needs_push, add_pickup_chat, add_handover_proof, add_document_edits)


def migrate(engine: Engine) -> None:
    with engine.begin() as connection:
        if engine.dialect.name == "sqlite":
            connection.exec_driver_sql("BEGIN IMMEDIATE")
        else:
            connection.execute(text("SELECT pg_advisory_xact_lock(47209185)"))
        versions.create(connection, checkfirst=True)
        current = connection.scalar(select(func.max(versions.c.version))) or 0
        if current > len(UPGRADES):
            raise RuntimeError("Database schema is newer than this application")
        for version, upgrade in enumerate(UPGRADES, start=1):
            if version > current:
                upgrade(connection)
                connection.execute(versions.insert().values(version=version))
