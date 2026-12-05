"""Merge a separately imported continuation cell into the cell it continues (Spec 126.17).

Cell B's sources move to the end of cell A's source chain. The ``SourceFile`` rows, their
checksums and their regenerable caches are kept as they are (nothing is parsed again); only the
internal ``TestFile`` links change owner. A's dependent analyses are invalidated the way an
ordinary continuation attach invalidates them. Cell B, now without sources, is removed in the same
transaction, and only when nothing else uses it: an analysis sample, a replicate group, a folder,
a note, a user metadata entry, a tag or a folder-tracking rule would otherwise be lost silently.

Exactly one internal Test row per Cell is preserved: B's links move onto A's one Test, and B's
own Test row is deleted with B. No second Test row is ever created.
"""

from __future__ import annotations

from typing import Any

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

# Keys the import writes from a source file's header; any other key is a user's own entry
# (``override.*`` values are the user's too).
HEADER_SUMMARY_KEYS = frozenset(
    {
        "start_step_id", "part_number", "builder", "barcode", "channel", "device_info", "start_time",
        "active_material_mg", "nominal_capacity_mah", "charge_cutoff_v", "discharge_cutoff_v",
        "protection_voltage_upper_v", "protection_voltage_lower_v", "record_interval_s", "nda_version",
        "source_format", "technique", "software_version", "reference_electrode", "voltage_capabilities",
        "protocol_capabilities", "protocol_warnings", "cycling_support", "remarks",
    }
)


class MergeError(Exception):
    """A merge that cannot go ahead; ``detail`` is shown to the scientist."""

    def __init__(self, status: int, message: str, **detail: Any):
        super().__init__(message)
        self.status = status
        self.message = message
        self.detail = detail


def _user_metadata_keys(cell: Cell) -> list[str]:
    return sorted(
        entry.key
        for entry in cell.metadata_entries
        if not entry.key.startswith("raw.") and entry.key not in HEADER_SUMMARY_KEYS
    )


def uses_of(db: Session, cell: Cell) -> list[dict]:
    """Everything that would be lost, or left dangling, if ``cell`` were removed."""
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
    uses += [
        {"kind": "folder", "id": fid, "name": name}
        for fid, name in db.query(Folder.id, Folder.name)
        .join(FolderCell, FolderCell.folder_id == Folder.id)
        .filter(FolderCell.cell_id == cell.id)
        .order_by(Folder.name)
        .all()
    ]
    if (cell.description or "").strip():
        uses.append({"kind": "notes", "detail": "the cell has notes"})
    keys = _user_metadata_keys(cell)
    if keys:
        uses.append({"kind": "user_metadata", "detail": f"{len(keys)} user metadata entr{'y' if len(keys) == 1 else 'ies'}"})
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
    blocking = [f for f in analysis["findings"] if f["severity"] == "blocking"]
    confirmation = [f for f in analysis["findings"] if f["severity"] == "confirmation"]
    reasons += [f["message"] for f in blocking]
    if uses:
        reasons.append(
            f"Cell '{other.name}' is still used by: " + ", ".join(describe_use(u) for u in uses) + ". "
            "Remove it from these first, or keep the cells separate."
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
        "uses": uses,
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
    db: Session, cell_id: int, other_id: int, accept_findings: list[str] | None = None, actor: dict | None = None
) -> dict:
    """Move every source of ``other_id`` to the end of ``cell_id``'s chain, then remove the empty ``other_id``."""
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
    base = max((link.position for link in test.file_links), default=-1) + 1
    try:
        for offset, link in enumerate(moving):
            link.test_id = test.id
            link.position = base + offset
        db.flush()
        db.expire(test)
        db.expire(other_test)
        if other_test.file_links:  # defensive: nothing may be removed together with the cell
            raise MergeError(500, "The sources could not be moved; nothing was changed.")
        # Nothing else references B (checked above); remove its shell.
        db.query(ProjectCell).filter(ProjectCell.cell_id == other.id).delete(synchronize_session=False)
        db.query(GroupCell).filter(GroupCell.cell_id == other.id).delete(synchronize_session=False)
        db.delete(other_test)
        db.flush()
        db.delete(other)
        db.flush()
        files._record_source_lifecycle_activity(
            db,
            action="cell_merged",
            message=f"Merged cell '{other_name}' into {cell.name}",
            cell=cell,
            test=test,
            details={
                "merged_cell_id": other_id_value,
                "merged_cell_name": other_name,
                "moved_source_ids": moved_ids,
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
    invalidated = files._post_commit_source_invalidation(
        db,
        cell,
        reason="continuation_attached",
        source_id=moved_ids[-1] if moved_ids else None,
        source_ids=moved_ids,
        queue_warmup=False,
    )
    db.refresh(test)
    return {
        "cell": {"id": cell.id, "name": cell.name},
        "removed_cell": {"id": other_id_value, "name": other_name},
        "moved_source_ids": moved_ids,
        "sources": files._test_sources_payload(test),
        "invalidated_analysis_ids": invalidated.get("analysis_ids", []),
        "findings_accepted": [f["code"] for f in checked["confirmation_findings"]],
    }
