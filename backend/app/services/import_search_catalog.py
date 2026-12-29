"""Disposable, local source discovery catalog. Queries never touch source paths."""
from __future__ import annotations

import json
import ntpath
import os
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from ..config import APP_DATA_DIR
from .source_extensions import MACCOR_CHANNEL_FORMAT
from .source_paths import display_source_path

CATALOG_PATH = APP_DATA_DIR / "search-index" / "catalog.sqlite"
SCHEMA_VERSION = 9
METADATA_VERSION = 2

FORMATS = (".ndax", ".mpr", ".xlsx", ".txt", ".csv", MACCOR_CHANNEL_FORMAT)
METADATA_FIELDS = ("barcode", "remarks", "part_number", "start_time", "technique",
                   "active_mass_mg", "nominal_capacity_mah", "cycle_count", "duration_s", "device_info", "channel")


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def path_key(path: str) -> str:
    path = display_source_path(path)
    if ntpath.splitdrive(path)[0] or "\\" in path:
        return ntpath.normpath(path.replace("/", "\\")).casefold()
    return os.path.normpath(path).casefold()


def search_text(path: str, metadata: dict, canonical: str = "") -> str:
    # Spec 138.2 S4: the folded path, path key and canonical are usually the
    # same text; keep each distinct form once, in this order. A search term has
    # no line break, so dropping a repeated line never changes what matches.
    locations = dict.fromkeys(value.casefold() for value in (path, path_key(path), canonical))
    return "\n".join([*locations, "\n".join(str(value) for value in metadata.values()).casefold()])


def query_variants(term: str) -> list[str]:
    if "/" in term or "\\" in term:
        return list(dict.fromkeys((term, ntpath.normpath(term.replace("/", "\\")).casefold())))
    return [term]


def relative_location(item: dict, owner: dict) -> str:
    # Retained memberships may use an earlier mapped-drive identity after a
    # remap or failed refresh. Their display path still gives a useful location.
    for path, root in ((item["canonical"], owner["canonical_root"] or path_key(owner["path"])),
                       (item["path"], owner["path"])):
        try:
            relative = ntpath.relpath(path, root)
            if relative != ".." and not relative.startswith("..\\"):
                return relative
        except ValueError:
            continue
    return item["name"]


def recover_catalog(path: Path = CATALOG_PATH, *, pooled: bool = False):
    try:
        return Catalog(path, pooled=pooled)
    except (sqlite3.DatabaseError, ValueError):
        # Derived search files alone are replaceable. Preferences and scientific
        # data are in a different database and are never touched here.
        suffix = ".discarded-" + uuid.uuid4().hex
        for extension in ("", "-wal", "-shm"):
            candidate = Path(str(path) + extension)
            if candidate.exists():
                candidate.rename(Path(str(candidate) + suffix))
        return Catalog(path, pooled=pooled)


_POOL_SIZE = 4
_ENTRIES_UPDATE_TRIGGER = """
    CREATE TRIGGER IF NOT EXISTS entries_au AFTER UPDATE OF search_text ON entries
    WHEN old.search_text IS NOT new.search_text BEGIN
      INSERT INTO search_fts(search_fts,rowid,search_text) VALUES('delete',old.id,old.search_text);
      INSERT INTO search_fts(rowid,search_text) VALUES(new.id,new.search_text); END;
"""


class Catalog:
    def __init__(self, path: Path = CATALOG_PATH, *, pooled: bool = False):
        """``pooled`` keeps up to four idle connections for reuse (Spec 138.2 S4).

        Only the application's own indexer pools: an open connection stops
        Windows from renaming or deleting the file, so ``close()`` must run
        before that. Catalogs made elsewhere open one connection per use.
        """
        self.path = path
        self._pool: list[sqlite3.Connection] | None = [] if pooled else None
        self._pool_lock = threading.Lock()
        self._pool_identity = None
        self._cache: dict = {}
        path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.execute("PRAGMA journal_mode=WAL")
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if not 0 <= version <= SCHEMA_VERSION:
                raise ValueError("Search catalog version changed; rebuild the search index.")
            db.executescript("""
                CREATE TABLE IF NOT EXISTS roots (
                    id TEXT PRIMARY KEY, path TEXT NOT NULL, canonical_root TEXT,
                    status TEXT NOT NULL DEFAULT 'queued', last_attempt TEXT, last_success TEXT,
                    message TEXT, generation TEXT, discovered INTEGER NOT NULL DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS entries (
                    id INTEGER PRIMARY KEY, canonical TEXT UNIQUE NOT NULL, path TEXT NOT NULL,
                    name TEXT NOT NULL, name_fold TEXT NOT NULL, extension TEXT NOT NULL,
                    size INTEGER NOT NULL, mtime_ns INTEGER NOT NULL, modified_at TEXT NOT NULL,
                    recognition TEXT NOT NULL, metadata_state TEXT NOT NULL,
                    metadata_json TEXT NOT NULL DEFAULT '{}', metadata_version INTEGER NOT NULL DEFAULT 0,
                    supplier TEXT NOT NULL, technique TEXT, search_text TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS memberships (
                    root_id TEXT NOT NULL, canonical TEXT NOT NULL, generation TEXT NOT NULL,
                    PRIMARY KEY(root_id, canonical)
                );
                CREATE INDEX IF NOT EXISTS member_path ON memberships(canonical);
                CREATE INDEX IF NOT EXISTS entry_format ON entries(extension);
                CREATE INDEX IF NOT EXISTS entry_name ON entries(name_fold,canonical);
                CREATE INDEX IF NOT EXISTS entry_technique ON entries(technique);
            """)
            columns = {row[1] for row in db.execute("PRAGMA table_info(entries)")}
            # Additive scheduler state in the disposable catalog. Keep all
            # previously indexed rows on upgrade, including incomplete roots.
            root_columns = {row[1] for row in db.execute("PRAGMA table_info(roots)")}
            if "scan_policy" not in root_columns:
                db.execute("ALTER TABLE roots ADD COLUMN scan_policy TEXT")
            if "retry_after" not in root_columns:
                db.execute("ALTER TABLE roots ADD COLUMN retry_after REAL")
            if "scan_failures" not in root_columns:
                db.execute("ALTER TABLE roots ADD COLUMN scan_failures INTEGER NOT NULL DEFAULT 0")
            # Spec 131 D: failure_kind says why an unavailable header failed
            # (see import_search_worker.FAILURE_*); NULL is unknown and retryable.
            for column in ("file_created_at", "first_indexed_at", "folder_key", "failure_kind"):
                if column not in columns:
                    db.execute(f"ALTER TABLE entries ADD COLUMN {column} TEXT")
            # The state counts read only this covering index, never header JSON.
            state_index = db.execute("SELECT sql FROM sqlite_master WHERE name='entry_search_state'").fetchone()
            if state_index and "failure_kind" not in state_index[0]:
                db.execute("DROP INDEX entry_search_state")
            db.execute("CREATE INDEX IF NOT EXISTS entry_search_state ON entries(canonical,recognition,metadata_state,failure_kind)")
            db.execute("CREATE INDEX IF NOT EXISTS entry_folder ON entries(folder_key,recognition)")
            db.execute("CREATE INDEX IF NOT EXISTS entry_modified ON entries(modified_at,canonical)")
            try:
                existed = db.execute("SELECT 1 FROM sqlite_master WHERE name='search_fts'").fetchone()
                db.execute("CREATE VIRTUAL TABLE IF NOT EXISTS search_fts USING fts5(search_text, content='entries', content_rowid='id', tokenize='trigram')")
                db.executescript("""
                    CREATE TRIGGER IF NOT EXISTS entries_ai AFTER INSERT ON entries BEGIN
                      INSERT INTO search_fts(rowid, search_text) VALUES(new.id, new.search_text); END;
                    CREATE TRIGGER IF NOT EXISTS entries_ad AFTER DELETE ON entries BEGIN
                      INSERT INTO search_fts(search_fts,rowid,search_text) VALUES('delete',old.id,old.search_text); END;
                """)
                # Spec 138.2 S4: rewriting an unchanged search text leaves the index alone.
                trigger = db.execute("SELECT sql FROM sqlite_master WHERE type='trigger' AND name='entries_au'").fetchone()
                if trigger and "old.search_text IS NOT new.search_text" not in trigger[0]:
                    db.execute("DROP TRIGGER entries_au")
                db.executescript(_ENTRIES_UPDATE_TRIGGER)
                self.fts = True
                if not existed:
                    db.execute("INSERT INTO search_fts(search_fts) VALUES('rebuild')")
            except sqlite3.OperationalError:
                self.fts = False
            if version < 3:
                # The old reader rejected MB. Retry only negative MPR header
                # facts once; retain all recognized metadata and scientific
                # caches. This database is a disposable discovery catalog.
                db.execute("""UPDATE entries SET recognition='pending', metadata_state='pending',
                              metadata_version=0, metadata_json='{}', technique=NULL
                              WHERE extension='.mpr' AND recognition='unsupported'""")
            if version < 4:
                # Drop stale GCPL header facts so the next enrichment reads
                # the instrument units. Preserve all other indexed files.
                db.create_function("catalog_text", 3, lambda path, metadata, canonical:
                                   search_text(path, json.loads(metadata), canonical))
                db.execute("""UPDATE entries SET metadata_state='pending', metadata_version=0,
                              metadata_json=json_remove(metadata_json, '$.active_mass_mg'),
                              search_text=catalog_text(path, json_remove(metadata_json, '$.active_mass_mg'), canonical)
                              WHERE extension='.mpr' AND technique='GCPL'
                              AND json_extract(metadata_json, '$.active_mass_mg') IS NOT NULL""")
            if version < 5:
                # These formats gained new structural readers. Re-screen old
                # exclusions even when optional metadata enrichment is off.
                db.execute("""UPDATE entries SET recognition='pending', metadata_state='pending',
                              metadata_version=0 WHERE recognition='unsupported'
                              AND extension IN ('.NNN', '.txt', '.xlsx')""")
            if version < 6:
                # A previously recognized channel can contain only stop snapshots.
                db.execute("""UPDATE entries SET recognition='pending', metadata_state='pending',
                              metadata_version=0 WHERE extension='.NNN' AND recognition='recognized'""")
                db.execute("""UPDATE entries SET metadata_state='pending', metadata_version=0
                              WHERE supplier='Maccor' AND extension IN ('.txt', '.csv', '.xlsx')
                              AND recognition='recognized' AND metadata_state='ready'""")
            if version < 7:
                db.execute("""UPDATE entries SET metadata_state='pending', metadata_version=0
                              WHERE supplier='Maccor' AND recognition='recognized' AND metadata_state='ready'
                              AND json_extract(metadata_json, '$.active_mass_mg') IS NULL""")
            if 0 < version < 9:
                # Spec 138.2 S4: search text without repeated path forms. The
                # update trigger keeps the full-text index in step.
                db.create_function("catalog_text", 3, lambda path, metadata, canonical:
                                   search_text(path, json.loads(metadata), canonical))
                db.execute("UPDATE entries SET search_text=catalog_text(path, metadata_json, canonical)")
            db.execute(f"PRAGMA user_version={SCHEMA_VERSION}")

    def _open(self, *, shared: bool) -> sqlite3.Connection:
        db = sqlite3.connect(self.path, timeout=1, check_same_thread=not shared)
        db.row_factory = sqlite3.Row
        db.create_function("casefold", 1, lambda value: value.casefold() if value is not None else None, deterministic=True)
        try:
            # A disposable catalog (Spec 138.2 S4); the library database keeps its own settings.
            db.execute("PRAGMA synchronous=NORMAL")
            db.execute("PRAGMA temp_store=MEMORY")
            db.execute("PRAGMA cache_size=-32768")
        except BaseException:
            db.close()  # A damaged file must not stay open: recovery renames it.
            raise
        return db

    def _file_identity(self):
        try:
            info = os.stat(self.path)
        except OSError:
            return None
        return info.st_dev, info.st_ino

    @contextmanager
    def connect(self):
        """One connection for one caller at a time, in a transaction that commits on success."""
        pool = getattr(self, "_pool", None)
        db = None
        stale: list[sqlite3.Connection] = []
        if pool is not None:
            identity = self._file_identity()
            with self._pool_lock:
                if self._pool is not None:
                    if identity != self._pool_identity:
                        stale, self._pool[:] = list(self._pool), []
                        self._pool_identity = identity
                    if self._pool:
                        db = self._pool.pop()
            for old in stale:
                old.close()
        shared = pool is not None
        if db is None:
            db = self._open(shared=shared)
        try:
            with db:
                yield db
        finally:
            if not shared or not self._return(db):
                db.close()

    def _return(self, db: sqlite3.Connection) -> bool:
        try:
            if db.in_transaction:
                db.rollback()
            for (name,) in db.execute("SELECT name FROM temp.sqlite_master WHERE type='table'").fetchall():
                db.execute(f'DROP TABLE temp."{name}"')
        except sqlite3.Error:
            return False
        with self._pool_lock:
            if self._pool is None or len(self._pool) >= _POOL_SIZE:
                return False
            self._pool.append(db)
            return True

    def _file_state(self):
        """Changes with every committed write, from any connection or process."""
        state = []
        for path in (self.path, Path(str(self.path) + "-wal")):
            try:
                info = os.stat(path)
            except OSError:
                state.append(None)
            else:
                state.append((info.st_size, info.st_mtime_ns))
        return tuple(state)

    def _cached(self, key, compute, state=None):
        """Spec 138.2 S5: reuse a derived read until the catalog changes.

        The state is taken before reading, so a write that lands during the
        read leaves the stored value under a state that no longer matches.
        A caller that reads inside a transaction passes the state it took
        before the transaction began.
        """
        if state is None:
            state = self._file_state()
        cache = getattr(self, "_cache", None)
        if cache is None:
            return compute()
        hit = cache.get(key)
        if hit is not None and hit[0] == state:
            return hit[1]
        value = compute()
        if len(cache) >= 64:  # Many different searches between two writes.
            cache.clear()
        cache[key] = (state, value)
        return value

    def _changed(self):
        cache = getattr(self, "_cache", None)
        if cache is not None:
            cache.clear()

    def close(self):
        """Close the idle connections and stop pooling; connections in use close when returned."""
        with self._pool_lock:
            idle, self._pool = (self._pool or []), None
        for db in idle:
            db.close()

    def sync_roots(self, roots: list[dict]):
        ids = {root["id"] for root in roots}
        with self.connect() as db:
            for root in roots:
                old = db.execute("SELECT path FROM roots WHERE id=?", (root["id"],)).fetchone()
                if old and path_key(old[0]) != path_key(root["path"]):
                    db.execute("DELETE FROM memberships WHERE root_id=?", (root["id"],))
                    db.execute("DELETE FROM roots WHERE id=?", (root["id"],))
                db.execute("INSERT INTO roots(id,path) VALUES(?,?) ON CONFLICT(id) DO UPDATE SET path=excluded.path", (root["id"], root["path"]))
            for row in db.execute("SELECT id FROM roots").fetchall():
                if row["id"] not in ids:
                    db.execute("DELETE FROM memberships WHERE root_id=?", (row["id"],))
                    db.execute("DELETE FROM roots WHERE id=?", (row["id"],))
            self._prune(db)
        self._changed()

    @staticmethod
    def _prune(db):
        db.execute("DELETE FROM entries WHERE NOT EXISTS (SELECT 1 FROM memberships m WHERE m.canonical=entries.canonical)")

    def roots(self, *, counts=True) -> list[dict]:
        if not counts:
            # Spec 138.5 U4: the live monitor reads the root states twice a second.
            # Keep them until a write here or any change of the catalog files;
            # callers change the rows they get, so each gets its own copies.
            rows = self._cached(("roots",), self._root_rows)
            return [dict(row) for row in rows]
        with self.connect() as db:
            # A covering state index avoids reading every large header JSON twice
            # for each status poll (and for each search API response).
            return [dict(row) for row in db.execute("""SELECT r.*,
                coalesce(s.count,0) AS count, coalesce(s.pending,0) AS pending,
                coalesce(s.excluded,0) AS excluded, coalesce(s.metadata_ready,0) AS metadata_ready,
                coalesce(s.metadata_unavailable,0) AS metadata_unavailable,
                coalesce(s.online_only,0) AS online_only, coalesce(s.damaged,0) AS damaged
                FROM roots r LEFT JOIN (
                  SELECT m.root_id,
                    sum(e.recognition!='unsupported') AS count,
                    sum(e.recognition!='unsupported' AND e.metadata_state NOT IN ('unavailable','online_only') AND (e.recognition='pending' OR e.metadata_state='pending')) AS pending,
                    sum(e.recognition='unsupported') AS excluded,
                    sum(e.recognition!='unsupported' AND e.metadata_state='ready') AS metadata_ready,
                    sum(e.recognition!='unsupported' AND e.metadata_state='unavailable' AND e.failure_kind IS NOT 'format') AS metadata_unavailable,
                    sum(e.recognition!='unsupported' AND e.metadata_state='online_only') AS online_only,
                    sum(e.recognition!='unsupported' AND e.metadata_state='unavailable' AND e.failure_kind IS 'format') AS damaged
                  FROM memberships m JOIN entries e INDEXED BY entry_search_state ON e.canonical=m.canonical
                  GROUP BY m.root_id
                ) s ON s.root_id=r.id ORDER BY r.path""")]

    def _root_rows(self) -> tuple[dict, ...]:
        with self.connect() as db:
            return tuple(dict(row) for row in db.execute("SELECT * FROM roots ORDER BY path"))

    # Spec 129 F: why a file in a search location is not fully indexed. Each
    # file falls under at most one reason; the order is the display order.
    # Spec 131 D: a header that failed on the file's own bytes is "damaged",
    # apart from the retryable reasons; an unknown failure kind stays retryable.
    ATTENTION_REASONS = {
        "unreadable": "e.recognition='pending' AND e.metadata_state='unavailable' AND e.failure_kind IS NOT 'format'",
        "metadata_unavailable": "e.recognition='recognized' AND e.metadata_state='unavailable' "
                                "AND e.failure_kind IS NOT 'format'",
        "damaged": "e.recognition!='unsupported' AND e.metadata_state='unavailable' AND e.failure_kind IS 'format'",
        "excluded": "e.recognition='unsupported'",
        "pending": "e.recognition!='unsupported' AND e.metadata_state NOT IN ('unavailable','online_only') "
                   "AND (e.recognition='pending' OR e.metadata_state='pending')",
        # Spec 129 I: cloud-only placeholders are not read until they are local.
        "online_only": "e.recognition!='unsupported' AND e.metadata_state='online_only'",
    }

    def attention(self, root_id: str, reason: str | None = None, *, offset: int = 0, limit: int = 50) -> dict:
        """Per-reason totals for one search location, and one page of the files
        under ``reason``: paths, sizes and dates only, never file contents."""
        if reason is not None and reason not in self.ATTENTION_REASONS:
            raise ValueError("Unknown attention reason")
        totals_sql = ",".join(
            f"coalesce(sum({clause}),0) AS {name}" for name, clause in self.ATTENTION_REASONS.items()
        )
        with self.connect() as db:
            row = db.execute(
                f"""SELECT {totals_sql} FROM memberships m
                    JOIN entries e INDEXED BY entry_search_state ON e.canonical=m.canonical
                    WHERE m.root_id=?""",
                (root_id,),
            ).fetchone()
            totals = {name: int(row[name] or 0) for name in self.ATTENTION_REASONS}
            files: list[dict] = []
            if reason is not None:
                files = [dict(item) for item in db.execute(
                    f"""SELECT e.path, e.name, e.extension, e.size, e.modified_at FROM memberships m
                        JOIN entries e ON e.canonical=m.canonical
                        WHERE m.root_id=? AND {self.ATTENTION_REASONS[reason]}
                        ORDER BY e.name_fold, e.canonical LIMIT ? OFFSET ?""",
                    (root_id, limit, offset),
                )]
        return {"totals": totals, "reason": reason, "offset": offset, "limit": limit,
                "total": totals.get(reason, 0) if reason else 0, "files": files}

    def root_state(self, root_id: str, **values):
        allowed = {"status", "last_attempt", "last_success", "message", "generation", "canonical_root",
                   "discovered", "retry_after", "scan_failures", "scan_policy"}
        if not values or not set(values).issubset(allowed):
            raise ValueError("Invalid catalog root state")
        with self.connect() as db:
            db.execute(f"UPDATE roots SET {','.join(f'{key}=?' for key in values)} WHERE id=?", (*values.values(), root_id))
        self._changed()

    def remove_scope(self, root_id: str, generation: str, canonical: str, *, retain_current=False):
        """Remove this root's memberships only, after a worker confirmed accessible scope.

        SQL prefix equality avoids treating wildcard characters in filenames as patterns.
        Overlapping roots retain their independent memberships.
        """
        separator = "\\" if "\\" in canonical else os.sep
        prefix = canonical.rstrip(separator) + separator
        with self.connect() as db:
            row = db.execute("SELECT generation FROM roots WHERE id=?", (root_id,)).fetchone()
            if not row or row[0] != generation:
                return False
            db.execute("DELETE FROM memberships WHERE root_id=? AND (canonical=? OR substr(canonical,1,?)=?)"
                + (" AND generation!=?" if retain_current else ""),
                (root_id, canonical, len(prefix), prefix, *([generation] if retain_current else [])))
            self._prune(db)
        self._changed()
        return True

    def apply_batch(self, root_id: str, generation: str, facts: list[dict]):
        with self.connect() as db:
            row = db.execute("SELECT generation FROM roots WHERE id=?", (root_id,)).fetchone()
            if not row or row[0] != generation:
                return False
            indexed_at = now()
            for fact in facts:
                metadata = fact.get("metadata", {})
                folder = ntpath.dirname(fact["canonical"]) if "\\" in fact["canonical"] else os.path.dirname(fact["canonical"])
                failure = fact.get("failure_kind") if fact["metadata_state"] == "unavailable" else None
                values = (fact["canonical"], fact["path"], fact["name"], fact["name"].casefold(), fact["extension"],
                          fact["size"], fact["mtime_ns"], fact["modified_at"], fact["recognition"], fact["metadata_state"],
                          json.dumps(metadata, ensure_ascii=False), fact.get("metadata_version", 0), fact["supplier"],
                          metadata.get("technique"), search_text(fact["path"], metadata, fact["canonical"]),
                          fact.get("file_created_at"), indexed_at, folder, failure)
                # Spec 138.2 S4: one statement per entry, and the full-text
                # index changes only when the search text does.
                db.execute("""INSERT INTO entries(canonical,path,name,name_fold,extension,size,mtime_ns,modified_at,
                    recognition,metadata_state,metadata_json,metadata_version,supplier,technique,search_text,
                    file_created_at,first_indexed_at,folder_key,failure_kind)
                    VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(canonical) DO UPDATE SET
                    path=excluded.path,name=excluded.name,name_fold=excluded.name_fold,extension=excluded.extension,
                    size=excluded.size,mtime_ns=excluded.mtime_ns,modified_at=excluded.modified_at,
                    recognition=excluded.recognition,metadata_state=excluded.metadata_state,
                    metadata_json=excluded.metadata_json,metadata_version=excluded.metadata_version,
                    supplier=excluded.supplier,technique=excluded.technique,search_text=excluded.search_text,
                    file_created_at=excluded.file_created_at,
                    first_indexed_at=coalesce(entries.first_indexed_at,excluded.first_indexed_at),
                    folder_key=excluded.folder_key,failure_kind=excluded.failure_kind""", values)
                db.execute("INSERT INTO memberships VALUES(?,?,?) ON CONFLICT(root_id,canonical) DO UPDATE SET generation=excluded.generation", (root_id, fact["canonical"], generation))
        self._changed()
        return True

    def reconcile(self, root_id: str, generation: str):
        # Call only for a complete traversal. Partial/denied/timed-out scans
        # preserve unseen entries; an inaccessible subtree is never empty.
        with self.connect() as db:
            row = db.execute("SELECT generation FROM roots WHERE id=?", (root_id,)).fetchone()
            if row and row[0] == generation:
                db.execute("DELETE FROM memberships WHERE root_id=? AND generation!=?", (root_id, generation))
                self._prune(db)
        self._changed()

    def techniques(self, config: dict, root_id: str | None = None) -> list[str]:
        roots = [r["id"] for r in config["roots"] if r["enabled"] and (root_id is None or r["id"] == root_id)]
        if not config["metadata_enabled"] or not roots or not config["formats"]:
            return []
        return list(self._cached(("techniques", tuple(config["formats"]), tuple(roots)),
                                 lambda: self._techniques(config["formats"], roots)))

    def _techniques(self, formats, roots) -> list[str]:
        config = {"formats": formats}
        with self.connect() as db:
            rows = db.execute("""SELECT DISTINCT e.technique FROM entries e
                WHERE e.technique IS NOT NULL AND e.technique!='' AND e.recognition='recognized'
                AND e.extension IN (""" + ",".join("?" for _ in config["formats"]) + ") AND EXISTS "
                "(SELECT 1 FROM memberships m WHERE m.canonical=e.canonical AND m.root_id IN ("
                + ",".join("?" for _ in roots) + ")) ORDER BY casefold(e.technique)", (*config["formats"], *roots)).fetchall()
            return list(dict.fromkeys(row[0] for row in rows))

    def search(self, config: dict, *, query: str = "", root_id: str | None = None,
               extension: str | None = None, supplier: str | None = None, technique: str | None = None,
               offset: int = 0, limit: int = 100) -> dict:
        roots = [root for root in config["roots"] if root["enabled"] and (root_id is None or root["id"] == root_id)]
        if not roots or not config["formats"]:
            return {"items": [], "total": 0, "offset": offset, "limit": limit, "has_more": False, "engine": "trigram" if self.fts else "literal"}
        parameters: list = []
        clauses = ["e.recognition!='unsupported'", "e.extension IN (" + ",".join("?" for _ in config["formats"]) + ")"]
        parameters.extend(config["formats"])
        root_ids = [root["id"] for root in roots]
        root_clause = "m.root_id IN (" + ",".join("?" for _ in root_ids) + ")"
        clauses.append(f"EXISTS(SELECT 1 FROM memberships m WHERE m.canonical=e.canonical AND {root_clause})")
        parameters.extend(root_ids)
        for column, value in (("extension", extension), ("supplier", supplier), ("technique", technique)):
            if value:
                if column == "technique" and not config["metadata_enabled"]:
                    clauses.append("0")
                else:
                    clauses.append(f"casefold(e.{column})=?" if column == "technique" else f"e.{column}=?")
                    parameters.append(value.casefold() if column == "technique" else value)
        base_where = " AND ".join(clauses)
        base_parameters = tuple(parameters)
        text = query.strip().casefold()
        terms = text.split()[:8]
        long_terms = [term for term in terms if len(term) >= 3]
        if self.fts and long_terms:
            clauses.append("e.id IN (SELECT rowid FROM search_fts WHERE search_fts MATCH ?)")
            parameters.append(" AND ".join("(" + " OR ".join('"' + variant.replace('"', '""') + '"' for variant in query_variants(term)) + ")" for term in long_terms))
        for term in terms:
            variants = query_variants(term)
            columns = ["e.search_text"] if config["metadata_enabled"] else ["casefold(e.path)", "e.canonical"]
            clauses.append("(" + " OR ".join(f"instr({column},?)>0" for column in columns for _ in variants) + ")")
            parameters.extend(variant for _ in columns for variant in variants)
        where = " AND ".join(clauses)
        with self.connect() as db:
            db.execute("BEGIN")  # Results, ownership and count share a WAL read snapshot.
            total = db.execute("SELECT count(*) FROM entries e WHERE " + where, parameters).fetchone()[0]
            # Rank with bounded ordered probes rather than sorting every broad
            # match. Identifier fragments are literal; filename exact/prefix
            # matches still precede metadata-only results.
            if total <= 1000:
                rows = db.execute("SELECT e.* FROM entries e WHERE " + where + """ ORDER BY
                    CASE WHEN name_fold=? THEN 0 WHEN substr(name_fold,1,length(?))=? THEN 1
                    WHEN instr(name_fold,?)>0 THEN 2 ELSE 3 END, name_fold, canonical LIMIT ? OFFSET ?""",
                    (*parameters, text, text, text, text, limit, offset)).fetchall()
            else:
                rows = []
                remaining_offset = offset
                if not text:
                    tiers = [("1", ())]
                else:
                    upper = text + chr(0x10ffff)
                    tiers = [("name_fold=?", (text,)),
                             ("name_fold>=? AND name_fold<? AND name_fold!=?", (text, upper, text))]
                    has_name = db.execute("SELECT 1 FROM entries WHERE instr(name_fold,?)>0 LIMIT 1", (text,)).fetchone()
                    if has_name:
                        tiers.append(("instr(name_fold,?)>0 AND NOT(name_fold>=? AND name_fold<?)", (text, text, upper)))
                    tiers.append(("instr(name_fold,?)=0", (text,)))
                for condition, rank_params in tiers:
                    name_tier = bool(text) and condition != "instr(name_fold,?)=0"
                    tier_where = (base_where if name_tier else where) + " AND " + condition
                    params = (*(base_parameters if name_tier else parameters), *rank_params)
                    if remaining_offset:
                        tier_total = db.execute("SELECT count(*) FROM entries e WHERE " + tier_where, params).fetchone()[0]
                        if remaining_offset >= tier_total:
                            remaining_offset -= tier_total
                            continue
                    rows.extend(db.execute("SELECT e.* FROM entries e INDEXED BY entry_name WHERE " + tier_where
                        + " ORDER BY name_fold,canonical LIMIT ? OFFSET ?", (*params, limit - len(rows), remaining_offset)).fetchall())
                    remaining_offset = 0
                    if len(rows) >= limit:
                        break
            states = {row["id"]: dict(row) for row in db.execute("SELECT * FROM roots")}
            # Spec 138.2 S4: the page's owners in one query.
            owners_of: dict[str, list[str]] = {}
            page = list(dict.fromkeys(row["canonical"] for row in rows))
            for start in range(0, len(page), 500):
                keys = page[start:start + 500]
                for owner_row in db.execute(f"SELECT canonical, root_id FROM memberships m WHERE canonical IN "
                                            f"({','.join('?' * len(keys))}) AND {root_clause} ORDER BY rowid",
                                            (*keys, *root_ids)):
                    owners_of.setdefault(owner_row[0], []).append(owner_row[1])
            items = []
            for row in rows:
                item = dict(row)
                owner = max((states[root] for root in owners_of[row["canonical"]]), key=lambda root: len(root["path"]))
                item.update(root_id=owner["id"], root_path=owner["path"], root_status=owner["status"],
                            relative_path=relative_location(item, owner),
                            metadata=json.loads(item.pop("metadata_json")) if config["metadata_enabled"] else {})
                item.pop("search_text")
                item.pop("name_fold")
                item.pop("failure_kind", None)
                items.append(item)
            return {"items": items, "total": total, "offset": offset, "limit": limit,
                    "has_more": offset + len(items) < total, "engine": "trigram" if self.fts else "literal"}
