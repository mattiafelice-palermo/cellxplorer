"""Merge a separately imported continuation cell into the cell it continues (Spec 126.17).

Cell B's sources move to the end of cell A's source chain. The ``SourceFile`` rows, their
checksums and their regenerable caches are kept as they are (nothing is parsed again); only the
internal ``TestFile`` links change owner. A's dependent analyses are invalidated the way an
ordinary continuation attach invalidates them. Cell B, now without sources, is removed in the same
transaction, and only when nothing else uses it: an analysis sample, a replicate group, a user
metadata entry, a tag, a folder-tracking rule or an open AI task would otherwise be lost silently.
A plain folder reference is not a use: it is removed with the cell and reported (``folders_of``).
B's notes are not a use either (Spec 126.17 Amendment 1, ``notes_outcome``): notes equal to the
Remarks of one of B's files stay on that file as after Add continuation, and any other notes are
appended to A's notes.

Exactly one internal Test row per Cell is preserved: B's links move onto A's one Test, and B's
own Test row is deleted with B. No second Test row is ever created.
"""

from __future__ import annotations

import logging
from typing import Any

from sqlalchemy import func, text
from sqlalchemy.orm import Session

from ..models import (
    Analysis,
    Cell,
    CellFolderWatch,
    CellTag,
    Folder,
    FolderCell,
    GroupCell,
    ProjectCell,
    ReplicateGroup,
    ReplicateGroupCell,
    TestFile,
)

logger = logging.getLogger(__name__)


class MergeError(Exception):
    """A merge that cannot go ahead; ``detail`` is shown to the scientist."""

    def __init__(self, status: int, message: str, **detail: Any):
        super().__init__(message)
        self.status = status
        self.message = message
        self.detail = detail


# Keys the import writes from a source file's header (the curated summary); any other key is a user's own
# entry (``override.*`` values are the user's too).
HEADER_SUMMARY_KEYS = frozenset(
    {
        "start_step_id", "part_number", "builder", "barcode", "channel", "device_info", "start_time",
        "active_material_mg", "nominal_capacity_mah", "charge_cutoff_v", "discharge_cutoff_v",
        "protection_voltage_upper_v", "protection_voltage_lower_v", "record_interval_s", "nda_version",
        "source_format", "technique", "software_version", "reference_electrode", "voltage_capabilities",
        "protocol_capabilities", "protocol_warnings", "cycling_support", "remarks",
    }
)
# The summary keys a source file keeps as its own columns: the cell's entry is the user's own when it
# differs from what its sources record. The other summary keys are only ever written by the import.
_SOURCE_COLUMN_FOR_KEY = {
    "barcode": "barcode", "channel": "channel", "device_info": "device_info", "start_time": "start_time",
    "remarks": "remarks", "active_material_mg": "active_mass_mg", "nominal_capacity_mah": "nominal_capacity_mah",
}


def _same_value(entry_value: object, recorded: object) -> bool:
    if recorded in (None, ""):
        return False
    if str(entry_value).strip() == str(recorded).strip():
        return True
    try:
        return float(str(entry_value)) == float(str(recorded))
    except ValueError:
        return False


def _user_metadata_keys(db: Session, cell: Cell) -> list[str]:
    """Metadata entries the user wrote or changed, not what the import wrote from the sources' headers.

    A key that is not part of the header summary is the user's. A summary key counts as the user's
    too when the sources record a different value for it, so a changed channel or mass is never lost.
    """
    from ..models import Test

    test = db.query(Test).filter(Test.cell_id == cell.id).first()
    sources = [link.file for link in test.file_links] if test is not None else []
    keys = []
    for entry in cell.metadata_entries:
        key = entry.key
        if key.startswith("raw."):
            continue
        if key not in HEADER_SUMMARY_KEYS:
            keys.append(key)
        elif key in _SOURCE_COLUMN_FOR_KEY and not any(
            _same_value(entry.value, getattr(source, _SOURCE_COLUMN_FOR_KEY[key], None)) for source in sources
        ):
            keys.append(key)
    return sorted(keys)


def entries_not_kept(cell: Cell, other: Cell) -> list[dict]:
    """The summary entries of ``other`` that the merged cell will not keep, because they differ from the cell's.

    Only keys without a column of their own on the source files are listed: for the others a changed
    value already counts as a user entry and blocks the merge. Raw header copies and overrides are not
    listed. This is information only.
    """
    mine = {e.key: e.value for e in cell.metadata_entries}
    rows = []
    for entry in sorted(other.metadata_entries, key=lambda e: e.key):
        key = entry.key
        if key not in HEADER_SUMMARY_KEYS or key in _SOURCE_COLUMN_FOR_KEY:
            continue
        if str(mine.get(key, "")).strip() != str(entry.value).strip():
            rows.append({"key": key, "value": entry.value, "kept_value": mine.get(key)})
    return rows


NOTES_PREVIEW_CHARS = 200


def notes_outcome(cell: Cell, other: Cell, other_sources: list) -> dict:
    """What a merge does with B's notes (Spec 126.17 Amendment 1).

    ``kind`` is ``none`` (no notes), ``remarks`` (the notes are the Remarks of one of B's files, which
    the import dialog copied into the notes; the text stays on that file) or ``appended`` (the
    scientist's own notes, added to A's notes). ``message`` names no note text and may go to the
    assistant; ``preview`` holds the start of the text for the scientist's own screens only.
    """
    notes = (other.description or "").strip()
    if not notes:
        return {"kind": "none", "message": None, "preview": None}
    remarks = {str(source.remarks or "").strip() for source in other_sources}
    if notes in remarks:
        return {
            "kind": "remarks",
            "message": f"The notes of cell '{other.name}' are its file's Remarks; they stay with the file, as after Add continuation.",
            "preview": None,
        }
    return {
        "kind": "appended",
        "message": f"The notes of cell '{other.name}' are added to the end of the notes of cell '{cell.name}'.",
        "preview": notes[:NOTES_PREVIEW_CHARS] + ("…" if len(notes) > NOTES_PREVIEW_CHARS else ""),
    }


def merged_notes(cell: Cell, other: Cell, when: str) -> str:
    """A's notes with B's own notes appended under a header naming B and the merge date."""
    text = (other.description or "").strip()
    block = f"Notes from cell '{other.name}' (merged {when}):" + "\n" + text
    mine = (cell.description or "").rstrip()
    return mine + "\n\n" + block if mine else block


def folders_of(db: Session, cell: Cell) -> list[dict]:
    """The folders that hold a plain reference to ``cell``. A reference is removed with the cell; it blocks nothing."""
    return [
        {"id": fid, "name": name}
        for fid, name in db.query(Folder.id, Folder.name)
        .join(FolderCell, FolderCell.folder_id == Folder.id)
        .filter(FolderCell.cell_id == cell.id)
        .order_by(Folder.name)
        .all()
    ]


def uses_of(db: Session, cell: Cell) -> list[dict]:
    """Everything that would be lost, or left dangling, if ``cell`` were removed (folder references are not: see ``folders_of``)."""
    from .cache_maintenance import _analysis_references_cell

    uses: list[dict] = []
    group_rows = (
        db.query(ReplicateGroup.id, ReplicateGroup.name)
        .join(ReplicateGroupCell, ReplicateGroupCell.group_id == ReplicateGroup.id)
        .filter(ReplicateGroupCell.cell_id == cell.id)
        .order_by(ReplicateGroup.name)
        .all()
    )
    group_ids = {gid for gid, _ in group_rows}
    for analysis in db.query(Analysis).order_by(Analysis.title).all():
        # Direct samples only; a sample that is a group the cell belongs to is listed as that group.
        if _analysis_references_cell(analysis, cell.id, set()):
            uses.append({"kind": "analysis", "id": analysis.id, "name": analysis.title})
        elif group_ids and _analysis_references_cell(analysis, cell.id, group_ids):
            uses.append({"kind": "analysis", "id": analysis.id, "name": analysis.title, "via": "replicate group"})
    uses += [{"kind": "replicate_group", "id": gid, "name": name} for gid, name in group_rows]
    keys = _user_metadata_keys(db, cell)
    if keys:
        uses.append({"kind": "user_metadata", "detail": f"{len(keys)} user metadata entr{'y' if len(keys) == 1 else 'ies'}"})
    from . import mcp_tasks

    for task in mcp_tasks.open_tasks_using(cell.id, group_ids):
        if task["owned"]:
            uses.append(
                {
                    "kind": "ai_task", "id": task["task_id"], "name": task["title"], "owned": True,
                    "samples": task["samples"], "detail": f"the open AI task '{task['title']}'",
                }
            )
        else:  # another client's task: neither its title nor its ID is passed on
            uses.append({"kind": "ai_task", "owned": False, "detail": "an open AI task of another client"})
    if db.query(CellTag).filter(CellTag.cell_id == cell.id).count():
        uses.append({"kind": "tags", "detail": "the cell has tags"})
    if db.query(CellFolderWatch).filter(CellFolderWatch.cell_id == cell.id).count():
        uses.append({"kind": "folder_tracking", "detail": "the cell tracks a folder for new files"})
    if db.query(ProjectCell).filter(ProjectCell.cell_id == cell.id).count() or db.query(GroupCell).filter(
        GroupCell.cell_id == cell.id
    ).count():
        uses.append({"kind": "legacy_grouping", "detail": "the cell is in a legacy project or group"})
    return uses


def describe_use(use: dict) -> str:
    kind = use["kind"]
    if kind == "analysis":
        suffix = " (through a replicate group)" if use.get("via") else ""
        return f"analysis '{use['name']}'{suffix}"
    if kind == "replicate_group":
        return f"replicate group '{use['name']}'"
    if kind == "folder":
        return f"folder '{use['name']}'"
    if kind == "ai_task" and use.get("owned", True) and use.get("name"):
        return f"the open AI task '{use['name']}'"
    return use.get("detail") or kind


def _links(test) -> list[TestFile]:
    return sorted(test.file_links, key=lambda link: link.position)


def preview(db: Session, cell_id: int, other_id: int) -> dict:
    """The continuation check of A's chain followed by B's, and what uses B. Changes nothing."""
    from ..routers import files
    from . import continuations

    if cell_id == other_id:
        raise MergeError(400, "A cell cannot be merged into itself.")
    cell, test = _single_test(db, cell_id)
    other, other_test = _single_test(db, other_id)
    reasons: list[str] = []
    if cell.archived:
        reasons.append(f"Cell '{cell.name}' is archived; restore it first.")
    if other.archived:
        reasons.append(f"Cell '{other.name}' is archived; restore it first.")
    links = _links(test) + _links(other_test)
    if not _links(other_test):
        raise MergeError(409, f"Cell '{other.name}' has no source files to move.")
    ordered = [
        files._continuation_existing_source(link, existing_test_id=link.test_id, input_order=index)
        for index, link in enumerate(links)
    ]
    analysis = continuations.analyze_existing_order_chain(ordered)
    uses = uses_of(db, other)
    removed_from_folders = folders_of(db, other)
    notes = notes_outcome(cell, other, [link.file for link in _links(other_test)])
    blocking = [f for f in analysis["findings"] if f["severity"] == "blocking"]
    confirmation = [f for f in analysis["findings"] if f["severity"] == "confirmation"]
    reasons += [f["message"] for f in blocking]
    if uses:
        reasons.append(
            f"Cell '{other.name}' is still used by: " + ", ".join(describe_use(u) for u in uses) + ". "
            "Remove it from these first, or keep the cells separate."
        )
    status_change = None
    if other.cycling_status != cell.cycling_status:
        # The file moved in last is the tail of the chain, so its cell's status is the merged cell's.
        status_change = (
            f"Cell '{cell.name}' becomes active: the last file moved in is still being recorded, so CellXplorer "
            "will keep checking it for new data."
            if other.cycling_status == "active"
            else f"Cell '{cell.name}' becomes {other.cycling_status}: the last file moved in belongs to a cell marked "
            f"{other.cycling_status}, so CellXplorer no longer re-checks it."
        )
    count_a = len(_links(test))
    last_a = analysis["sources"][count_a - 1] if count_a else None
    first_b = analysis["sources"][count_a] if len(analysis["sources"]) > count_a else None
    return {
        "cell": {"id": cell.id, "name": cell.name},
        "other": {"id": other.id, "name": other.name},
        "inspection": analysis,
        "inspection_complete": bool(analysis["inspection_complete"]),
        "findings": analysis["findings"],
        "blocking_findings": blocking,
        "confirmation_findings": confirmation,
        "suggested_order": analysis["suggested_order"],
        "moves_sources": [
            {"source_file_id": link.file_id, "filename": link.file.filename} for link in _links(other_test)
        ],
        "last_measurement_of_cell": last_a["last_measurement"] if last_a else None,
        "first_measurement_of_other": first_b["first_measurement"] if first_b else None,
        "status_change": status_change,
        "entries_not_kept": entries_not_kept(cell, other),
        "notes": notes,
        "uses": uses,
        "removed_from_folders": removed_from_folders,
        "reasons": reasons,
        "can_merge": bool(analysis["inspection_complete"]) and not reasons,
    }


def _single_test(db: Session, cell_id: int):
    from fastapi import HTTPException

    from ..routers import files

    try:
        return files._load_cell_single_test_or_404(db, cell_id)
    except HTTPException as error:
        detail = error.detail
        raise MergeError(
            error.status_code, detail.get("message") if isinstance(detail, dict) else str(detail)
        ) from None


def _accepted(finding: dict, accepted: set[str]) -> bool:
    return finding["id"] in accepted or finding["code"] in accepted


def merge(
    db: Session,
    cell_id: int,
    other_id: int,
    accept_findings: list[str] | None = None,
    actor: dict | None = None,
    confirmed_ids: list[str] | None = None,
) -> dict:
    """Move every source of ``other_id`` to the end of ``cell_id``'s chain, then remove the empty ``other_id``.

    ``confirmed_ids`` (the app's dialog) are the IDs of the confirmation findings the scientist was
    shown; a current confirmation finding that is not among them is refused (409), so a finding that
    appeared after the dialog was read is never accepted unseen.
    """
    from ..routers import files
    from . import continuations

    checked = preview(db, cell_id, other_id)
    if not checked["inspection_complete"]:
        raise MergeError(
            409,
            "The sources are still being prepared for the continuation check; try again in a moment.",
            code="inspection_incomplete",
        )
    if checked["reasons"]:
        raise MergeError(409, " ".join(checked["reasons"]), code="merge_not_allowed", uses=checked["uses"])
    if confirmed_ids is not None:
        unseen = [f for f in checked["confirmation_findings"] if f["id"] not in set(confirmed_ids)]
        if unseen:
            raise MergeError(
                409,
                "The findings changed since you looked at them. Check them again before merging.",
                code="findings_changed",
                findings=[{"id": f["id"], "code": f["code"], "message": f["message"]} for f in unseen],
            )
    accepted = set(accept_findings or [])
    missing = [f for f in checked["confirmation_findings"] if not _accepted(f, accepted)]
    if missing:
        raise MergeError(
            409,
            "These findings need the scientist's confirmation: " + " ".join(f["message"] for f in missing),
            code="findings_need_confirmation",
            findings=[{"id": f["id"], "code": f["code"], "message": f["message"]} for f in missing],
        )
    cell, test = _single_test(db, cell_id)
    other, other_test = _single_test(db, other_id)
    old_order = files._test_sources_payload(test)
    other_name, other_id_value = other.name, other.id
    moving = _links(other_test)
    moved_ids = [link.file_id for link in moving]
    try:
        # Take the write lock first, then read the next position, so no other writer can append in between.
        db.execute(text("UPDATE tests SET id = id WHERE id = :id"), {"id": test.id})
        base = (db.query(func.max(TestFile.position)).filter(TestFile.test_id == test.id).scalar())
        base = (base if base is not None else -1) + 1
        cell.cycling_status = other.cycling_status  # the new last source is the tail, and it follows its own cell
        if checked["notes"]["kind"] == "appended":
            from datetime import date

            cell.description = merged_notes(cell, other, date.today().isoformat())
        for offset, link in enumerate(moving):
            link.test_id = test.id
            link.position = base + offset
        db.flush()
        db.expire(test)
        db.expire(other_test)
        if other_test.file_links:  # defensive: nothing may be removed together with the cell
            raise MergeError(500, "The sources could not be moved; nothing was changed.")
        # Nothing else references B (checked above); remove its shell.
        db.query(FolderCell).filter(FolderCell.cell_id == other.id).delete(synchronize_session=False)
        db.query(ProjectCell).filter(ProjectCell.cell_id == other.id).delete(synchronize_session=False)
        db.query(GroupCell).filter(GroupCell.cell_id == other.id).delete(synchronize_session=False)
        db.delete(other_test)
        db.flush()
        db.delete(other)
        db.flush()
        files._record_source_lifecycle_activity(
            db,
            action="cell_merged",
            message=f"{'An AI client merged' if actor else 'Merged'} cell '{other_name}' into {cell.name}",
            cell=cell,
            test=test,
            details={
                "merged_cell_id": other_id_value,
                "merged_cell_name": other_name,
                "moved_source_ids": moved_ids,
                "removed_from_folder_ids": [f["id"] for f in checked["removed_from_folders"]],
                "notes": checked["notes"]["kind"],
                "moved_hash_prefixes": [
                    continuations.hash_prefix(link.file.hash) for link in moving
                ],
                "previous_source_order": old_order,
                **{f"actor_{k}": v for k, v in (actor or {}).items() if v},
            },
        )
        db.commit()
    except Exception:
        db.rollback()
        raise
    # The merge is committed. A failure while refreshing dependent caches does not undo it: the
    # caches are regenerable and refresh on their own.
    note = None
    invalidated: dict = {}
    try:
        invalidated = files._post_commit_source_invalidation(
            db,
            cell,
            reason="continuation_attached",
            source_id=moved_ids[-1] if moved_ids else None,
            source_ids=moved_ids,
            queue_warmup=False,
        )
    except Exception:
        logger.exception("Cell merge committed but refreshing dependent caches failed")
        db.rollback()
        note = "The sources were moved. Refreshing the dependent analyses did not finish; the caches will refresh."
    try:
        db.refresh(test)
    except Exception:
        db.rollback()
    return {
        "cell": {"id": cell.id, "name": cell.name},
        "removed_cell": {"id": other_id_value, "name": other_name},
        "moved_source_ids": moved_ids,
        "removed_from_folders": checked["removed_from_folders"],
        "sources": files._test_sources_payload(test),
        "invalidated_analysis_ids": invalidated.get("analysis_ids", []),
        "findings_accepted": [f["code"] for f in checked["confirmation_findings"]],
        "entries_not_kept": len(checked["entries_not_kept"]),
        "notes": {"kind": checked["notes"]["kind"], "message": checked["notes"]["message"]},
        **({"note": note} if note else {}),
    }
