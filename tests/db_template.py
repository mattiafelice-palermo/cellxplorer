"""The app's database schema, built once per process and copied into each test's engine (Spec 134 Part C).

``Base.metadata.create_all`` issues every CREATE TABLE and CREATE INDEX for each
test (about 40 ms). ``copy_schema`` instead copies a schema built once in this
process with SQLite's backup API (a few ms). The result is the same empty
database ``create_all`` makes: the template is ``create_all`` itself.
"""

from __future__ import annotations

import sqlite3
import threading

from sqlalchemy import create_engine, event
from sqlalchemy.pool import StaticPool

_template: dict[int, sqlite3.Connection] = {}
_lock = threading.Lock()


def _template_for(metadata) -> sqlite3.Connection:
    key = id(metadata)
    with _lock:
        if key not in _template:
            engine = create_engine("sqlite://", poolclass=StaticPool)
            metadata.create_all(engine)
            memory = sqlite3.connect(":memory:", check_same_thread=False)
            raw = engine.raw_connection()
            try:
                raw.driver_connection.backup(memory)
            finally:
                raw.close()
                engine.dispose()
            _template[key] = memory
        return _template[key]


def copy_schema(engine, metadata=None) -> None:
    """Give ``engine`` (a fresh SQLite database) every table and index of ``metadata``."""
    if metadata is None:
        from backend.app.db import Base

        metadata = Base.metadata
    template = _template_for(metadata)
    raw = engine.raw_connection()
    try:
        with _lock:
            template.backup(raw.driver_connection)
    finally:
        raw.close()


def memory_engine(metadata=None, *, foreign_keys: bool = False):
    """A shared-connection in-memory engine with the app schema, as most test bases build."""
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    if foreign_keys:
        @event.listens_for(engine, "connect")
        def _on(connection, _record):  # pragma: no cover - SQLite pragma
            connection.execute("PRAGMA foreign_keys=ON")
    copy_schema(engine, metadata)
    return engine
