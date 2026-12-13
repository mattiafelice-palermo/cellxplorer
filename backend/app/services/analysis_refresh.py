"""Batch readiness for analyses. A source commit is not a batch commit.

The monitor intentionally adopts one file at a time (including during a
checksum scan). Record the affected inputs *before* the first adoption.
An interrupted batch leaves a durable record of the revisions still owed.
No source or cache I/O belongs on this path.
"""
from __future__ import annotations

import hashlib
import json
import threading
from uuid import uuid4

from sqlalchemy.orm import Session, aliased

from ..models import AppSetting, ReplicateGroupCell, SourceFile, Test, TestFile

_PREFIX = "analysis-refresh/"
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
        else:
            query.delete(synchronize_session=False)
    if changed:
        db.commit()


def blocked_cells(db: Session) -> dict[int, str]:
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


def snapshot(db: Session, spec: dict) -> dict:
    """Read the actual ordered selection, bypassing cached ORM instances.

    Counts are for programmed navigation. The plot result still owns the
    measured/paired extent. Do not involve the entire library (or the disk).
    """
    # SQLite's legacy transaction mode does not start a transaction for
    # SELECT. A short savepoint gives the marker, membership and source rows
    # one snapshot, released before computation (including on cache hits).
    with db.no_autoflush, db.connection().begin_nested():
        cells, members = _selection(db, spec)
        blocked = status(blocked_cells(db), cells)
        sources = _source_rows(db, cells)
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
    return {"revision": revision, "maximum": max(counts.values(), default=0), "status": blocked}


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
    if not current["status"] and (expected is None or expected == current["revision"]):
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
    "continuation_source_missing", "cache_missing", "source_online_only", "missing_reference",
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
