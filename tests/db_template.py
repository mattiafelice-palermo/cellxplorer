"""The app's database schema, built once per process and copied into each test's engine (Spec 134 Part C).

``Base.metadata.create_all`` issues every CREATE TABLE and CREATE INDEX for each
test (about 40 ms). ``copy_schema`` instead copies a schema built once in this
process with SQLite's backup API (a few ms). The result is the same empty
database ``create_all`` makes: the template is ``create_all`` itself.
"""

from __future__ import annotations

from pathlib import Path
import shutil
import sqlite3
import threading
from unittest.mock import patch

from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

_template: dict[object, sqlite3.Connection] = {}
_lock = threading.Lock()


def _template_for(metadata) -> sqlite3.Connection:
    key = metadata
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
    _restore(template, engine)


def _restore(template, engine):
    raw = engine.raw_connection()
    try:
        with _lock:
            template.backup(raw.driver_connection)
    finally:
        raw.close()


class PopulatedDatabase:
    """Snapshot committed rows once. Each test owns a new engine, session and identity map."""

    def __init__(self, metadata, populate):
        source = memory_engine(metadata)
        try:
            with Session(source, autoflush=False, expire_on_commit=False) as db:
                populate(db)
                db.commit()
            self._snapshot = sqlite3.connect(":memory:", check_same_thread=False)
            raw = source.raw_connection()
            try:
                raw.driver_connection.backup(self._snapshot)
            finally:
                raw.close()
        finally:
            source.dispose()

    def session(self, test):
        engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        test.addCleanup(engine.dispose)
        _restore(self._snapshot, engine)
        db = Session(engine, autoflush=False, expire_on_commit=False)
        test.addCleanup(db.close)
        return db

    def close(self):
        self._snapshot.close()


class ParsedLibrary(PopulatedDatabase):
    """Keep the original scanner's committed rows and Parquet files together.

    The seed belongs to one test class. The cache and all SQLite state in
    each session are writable copies, even for tests that reparse a source.
    """

    def __init__(self, metadata, populate, cache, directory: Path):
        self._cache = cache
        self._seed = directory / "seed"
        self._seed.mkdir()
        with patch.object(cache, "CACHE_DIR", self._seed):
            super().__init__(metadata, populate)

    def session(self, test):
        from backend.app.services.filesystem_cleanup import TemporaryDirectory

        target = Path(test.enterContext(TemporaryDirectory())) / "cache"
        shutil.copytree(self._seed, target)
        test.enterContext(patch.object(self._cache, "CACHE_DIR", target))
        return super().session(test)


def memory_engine(metadata=None, *, foreign_keys: bool = False):
    """A shared-connection in-memory engine with the app schema, as most test bases build."""
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    if foreign_keys:
        @event.listens_for(engine, "connect")
        def _on(connection, _record):  # pragma: no cover - SQLite pragma
            connection.execute("PRAGMA foreign_keys=ON")
    copy_schema(engine, metadata)
    return engine
