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


UPGRADES = (baseline, add_dispatch_policy, add_document_expiry)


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
