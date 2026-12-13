"""Batch readiness for analyses. A source commit is not a batch commit.

The monitor intentionally adopts one file at a time (including during a
checksum scan). Record the affected inputs *before* the first adoption.
An interrupted batch leaves a durable record of the revisions still owed.
Snapshot reads never open source or cache files. Retire old cache keys only
after the last batch referencing them has settled.
"""
from __future__ import annotations

from datetime import datetime
import hashlib
import json
import threading
from uuid import uuid4

from sqlalchemy.orm import Session, aliased

from ..models import AppSetting, Cell, ReplicateGroupCell, SourceFile, Test, TestFile

_PREFIX = "analysis-refresh/"
_BEFORE = "analysis-before/"
_active: set[str] = set()
_lock = threading.RLock()


class RefreshBatch:
    def __init__(self):
        self.key = _PREFIX + uuid4().hex
        self.inputs: list[tuple[int, int, str]] = []

    def begin(self, db: Session, jobs: list[dict]) -> None:
        if self.inputs:
            return
        self.inputs = [
            (job["cell_id"], job["id"], job["hash"]) for job in jobs
            if job.get("cell_id") and not job.get("recheck_only")
        ]
        if not self.inputs:
            return
        with _lock:
            _active.add(self.key)
        try:
            db.add(AppSetting(key=self.key, value=json.dumps(self.inputs)))
            # The outstanding list shrinks on partial success. Retain the original
            # cohort so a later cold open can reconstruct the last whole selection.
            db.add(AppSetting(key=_before_key(self.key), value=json.dumps(self.inputs)))
            db.commit()
        except Exception:
            with _lock:
                _active.discard(self.key)
            self.inputs = []
            raise

    def finish(self, db: Session, resolved: set[int], *, confirmed: set[int] | None = None) -> None:
        if not self.inputs:
            return
        try:
            # Keep failures across restarts. A later successful check of the
            # same file also clears an interrupted attempt, never a live peer.
            settle(db, resolved, self.key, confirmed=confirmed)
        finally:
            with _lock:
                _active.discard(self.key)
            self.inputs = []


def _markers(db):
    return db.query(AppSetting.key, AppSetting.value).filter(
        AppSetting.key.startswith(_PREFIX)
    ).all()


def settle(db: Session, resolved: set[int], owner: str | None = None, *,
           confirmed: set[int] | None = None) -> None:
    changed = False
    released = set()
    for key, value in _markers(db):
        with _lock:
            if key != owner and key in _active:
                continue
        inputs = json.loads(value)
        # An outstanding checksum was only a possible participant. Offline,
        # failed or cancelled checks do not prove a change, nor can they
        # discharge an earlier batch's proven failure. On a crash (no
        # finish snapshot) keep the conservative durable marker.
        remaining = [row for row in inputs if row[1] not in resolved
                     and (key != owner or confirmed is None or row[1] in confirmed)]
        if len(remaining) == len(inputs):
            continue
        # A concurrent retry may have settled this entry already.
        changed = True
        query = db.query(AppSetting).filter_by(key=key, value=value)
        if remaining:
            query.update({"value": json.dumps(remaining)}, synchronize_session=False)
        elif query.delete(synchronize_session=False):
            prefix = _before_key(key)
            released.update(json.loads(payload)["hash"] for (payload,) in db.query(AppSetting.value)
                            .filter(AppSetting.key.startswith(prefix + "/")))
            db.query(AppSetting).filter(AppSetting.key.startswith(prefix)).delete(synchronize_session=False)
    if changed:
        db.commit()
        if released:
            from .scanner import _remove_replaced_cache

            for digest in released - retained_hashes(db):
                _remove_replaced_cache(db, digest, "")


def _before_key(key: str) -> str:
    return _BEFORE + key[len(_PREFIX):]


def retained_hashes(db: Session) -> set[str]:
    return {row[2] for (value,) in db.query(AppSetting.value).filter(
        AppSetting.key.startswith(_BEFORE), ~AppSetting.key.like(_BEFORE + "%/%")
    ) for row in json.loads(value)}


def retain_before_replacement(db: Session, source: SourceFile) -> None:
    """Commit old parser metadata with the replacement, never copy measurement rows."""
    for key, value in _markers(db):
        if not any(file == source.id and digest == source.hash for _, file, digest in json.loads(value)):
            continue
        prefix = _before_key(key)
        name = f"{prefix}/{source.id}"
        if db.get(AppSetting, prefix) and not db.get(AppSetting, name):
            fields = {column.name: getattr(source, column.name) for column in SourceFile.__table__.columns
                      if column.name != "path"}
            db.add(AppSetting(key=name, value=json.dumps(fields, default=datetime.isoformat)))


def _previous_sources(db: Session, cells: set[int], sources: list[tuple]) -> tuple[list[tuple], dict[int, SourceFile]] | None:
    """Project one whole pre-update selection or refuse an unprovable historical view."""
    original = {}
    for key, value in _markers(db):
        if not any(cell in cells for cell, _, _ in json.loads(value)):
            continue
        prefix = _before_key(key)
        cohort = db.get(AppSetting, prefix)
        if not cohort:  # Older interrupted batches have no complete prior manifest.
            return None
        for cell, file, digest in json.loads(cohort.value):
            if cell not in cells:
                continue
            if file in original and original[file][1] != digest:
                return None
            original[file] = (cell, digest, prefix)
    if not original:
        return None
    # Fetch only displaced headers, in one query even for a large analysis.
    names = {f"{original[row[2]][2]}/{row[2]}" for row in sources
             if row[2] in original and original[row[2]][1] != row[3]}
    saved = dict(db.query(AppSetting.key, AppSetting.value).filter(AppSetting.key.in_(names)).all()) if names else {}
    projected = []
    previous = {}
    for row in sources:
        cell, position, file, digest = row[:4]
        entry = original.pop(file, None)
        if entry:
            owner, old_hash, prefix = entry
            if owner != cell:
                return None
            if old_hash != digest:
                payload = saved.get(f"{prefix}/{file}")
                if not payload:
                    return None
                fields = json.loads(payload)
                for name in ("created_at", "last_source_check_at"):
                    if fields.get(name):
                        fields[name] = datetime.fromisoformat(fields[name])
                source = SourceFile(**fields)
                # Its original path can now contain different bytes. Never
                # reconstruct a previous checksum by reading the current file.
                source.path = ""
                if source.hash != old_hash or source.id != file:
                    return None
                previous[file] = source
                row = (cell, position, file, old_hash, source.parser_version, source.parse_status, source.cycle_count)
        if row[5] != "parsed":
            return None
        projected.append(row)
    if original:
        return None
    return projected, previous


def _refresh_inputs(db: Session) -> tuple[set[int], set[tuple[int, int, str]]]:
    pending: set[int] = set()
    failed: set[tuple[int, int, str]] = set()
    for key, value in _markers(db):
        with _lock:
            running = key in _active
        for cell, file, digest in json.loads(value):
            if running:
                pending.add(cell)
            else:
                failed.add((cell, file, digest))
    return pending, failed


def failed_inputs(db: Session) -> set[tuple[int, int, str]]:
    """Only these registered revisions need proof beyond an unchanged stat."""
    return _refresh_inputs(db)[1]


def blocked_cells(db: Session) -> dict[int, str]:
    pending, failed = _refresh_inputs(db)
    result = {}
    if failed:
        # Detached or successfully replaced inputs no longer block a Cell.
        for row in (db.query(Test.cell_id, SourceFile.id, SourceFile.hash)
                    .join(TestFile, TestFile.test_id == Test.id)
                    .join(SourceFile, SourceFile.id == TestFile.file_id)
                    .filter(SourceFile.id.in_({file for _, file, _ in failed}))):
            if tuple(row) in failed:
                result[row[0]] = "needs_attention"
    result.update(dict.fromkeys(pending, "preparing_data"))
    return result


def _selection(db: Session, spec: dict) -> tuple[set[int], list[tuple]]:
    entries = ((spec or {}).get("selection") or {}).get("entries") or []
    cells = {e["ref_id"] for e in entries if e.get("kind") == "cell"}
    groups = {e["ref_id"] for e in entries if e.get("kind") == "replicate_group"}
    members = []
    if groups:
        links = ReplicateGroupCell
        members = [tuple(row) for row in db.query(links.group_id, links.position, links.cell_id)
                   .filter(links.group_id.in_(groups)).order_by(links.group_id, links.position, links.cell_id)]
        cells.update(row[2] for row in members)
    return cells, members


def status(blocked: dict[int, str], cells: set[int]) -> str | None:
    if any(blocked.get(cell) == "preparing_data" for cell in cells):
        return "preparing_data"
    return "needs_attention" if not cells.isdisjoint(blocked) else None


def snapshot(db: Session, spec: dict, *, explain: bool = False) -> dict:
    """Read the actual ordered selection, bypassing cached ORM instances.

    Counts are for programmed navigation. The plot result still owns the
    measured/paired extent. Do not involve the entire library (or the disk).
    """
    # SQLite's legacy transaction mode does not start a transaction for
    # SELECT. A short savepoint gives the marker, membership and source rows
    # one snapshot, released before computation (including on cache hits).
    with db.no_autoflush, db.connection().begin_nested():
        cells, members = _selection(db, spec)
        states = blocked_cells(db)
        blocked = status(states, cells)
        sources = _source_rows(db, cells)
        previous = None
        if blocked and (explain or db.info.get("editor_read")):
            previous = _previous_sources(db, cells, sources)
            if previous is not None:
                sources, replacements = previous
                if db.info.get("editor_read"):
                    db.info["previous_sources"] = replacements
        if db.info.get("editor_read"):
            db.info.setdefault("editor_hashes", {row[2]: row[3] for row in sources})
        issues = []
        if explain:
            # Only the editor needs names. Never include a path or a parser exception.
            failed = {cell for cell in cells if states.get(cell) == "needs_attention"}
            errors = {row[0] for row in sources if row[5] == "error"}
            if failed or errors:
                issues = [
                    {"cell_id": cell, "name": name,
                     "reason": "read_error" if cell in errors else "unfinished_update"}
                    for cell, name in db.query(Cell.id, Cell.name)
                    .filter(Cell.id.in_(failed | errors)).order_by(Cell.id)
                ]
    counts: dict[int, int] = {}
    unparsed = False
    for cell, _, _, _, _, state, cycles in sources:
        if state == "parsed":
            counts[cell] = counts.get(cell, 0) + (cycles or 0)
        elif state in {"parsing", "pending"} and not blocked:
            blocked = "preparing_data"
        elif state == "error":
            blocked = "needs_attention"
        elif state == "unparsed":
            unparsed = True
    # Never derive a partial extent from just the parsed part of a chain.
    # Entirely unparsed selections still pass through the capability check.
    if counts and unparsed and not blocked:
        blocked = "preparing_data"
    revision = hashlib.sha256(json.dumps([sorted(cells), members, sources]).encode()).hexdigest()
    result = {"revision": revision, "maximum": max(counts.values(), default=0), "status": blocked}
    if previous is not None:
        result["previous"] = True
    if issues:
        result["issues"] = issues
    return result


# Keep state and parser fields on their respective Spec 128 covering
# indexes. One combined SourceFile row would walk the large header JSON.
_state = aliased(SourceFile)
_parser = aliased(SourceFile)


def _source_rows(db: Session, cells: set[int]) -> list[tuple]:
    rows = (db.query(Test.cell_id, TestFile.position, SourceFile.id, SourceFile.hash,
                     _parser.parser_version, _state.parse_status, _state.cycle_count)
            .join(TestFile, TestFile.test_id == Test.id)
            .join(SourceFile, SourceFile.id == TestFile.file_id)
            .join(_state, _state.id == TestFile.file_id)
            .join(_parser, _parser.id == TestFile.file_id)
            .filter(Test.cell_id.in_(cells)).order_by(Test.cell_id, TestFile.position))
    return [tuple(row) for row in rows] if cells else []


def require_current(db: Session, spec: dict, expected: str | None = None) -> str:
    """Compare immediately before publishing a result, including a cache hit."""
    current = snapshot(db, spec)
    if (not current["status"] or (current.get("previous") and db.info.get("editor_read"))) and (
        expected is None or expected == current["revision"]
    ):
        return current["revision"]
    from .analysis_engine import CanonicalCyclingUnavailable

    if current["status"] == "needs_attention":
        raise CanonicalCyclingUnavailable({
            "code": "source_update_failed",
            "message": "A source update did not finish. Check and update the affected files, then retry.",
        })
    raise CanonicalCyclingUnavailable({
        "code": "source_update_pending",
        "message": "Source data changed. Wait for the analysis to refresh, then retry.",
    })


# A parsed registration does not guarantee that the worker could actually
# read its data. A disconnected source with a complete cache is still usable.
_WITHHELD = {
    "continuation_source_missing", "cache_missing", "source_online_only", "missing_reference", "sample_unavailable",
    "protocol_mapping_cache_missing", "protocol_mapping_unavailable",
}


def withheld_input(badges) -> dict | None:
    return next((badge for badge in badges or () if badge.get("kind") in _WITHHELD), None)


def require_complete(result: dict) -> None:
    badge = withheld_input(result.get("badges"))
    if badge:
        from .analysis_engine import CanonicalCyclingUnavailable

        raise CanonicalCyclingUnavailable({
            "code": "source_data_incomplete",
            "message": badge.get("detail") or "Some source data is missing. Check the selected Cells and retry.",
        })
