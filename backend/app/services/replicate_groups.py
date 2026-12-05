"""Replicate-group writes shared by the ``/api/replicate-groups`` routes and the MCP tools (Spec 126.11).

Rules are validated here once. A failure raises ``GroupRuleError`` carrying the HTTP status
the route answers with, so the route stays a thin wrapper and the tool reports the same text.
"""

from __future__ import annotations

from sqlalchemy.orm import Session

from ..models import (
    Cell,
    Folder,
    FolderCell,
    FolderReplicateGroup,
    ReplicateGroup,
    ReplicateGroupCell,
)


class GroupRuleError(Exception):
    def __init__(self, status: int, detail: str):
        super().__init__(detail)
        self.status = status
        self.detail = detail


def add_group_to_folders(db: Session, group_id: int, folder_ids: list[int]) -> None:
    existing = {
        row[0]
        for row in db.query(FolderReplicateGroup.folder_id)
        .filter(FolderReplicateGroup.group_id == group_id)
        .all()
    }
    for folder_id in folder_ids:
        if folder_id in existing:
            continue
        if db.get(Folder, folder_id) is None:
            raise GroupRuleError(404, "No such folder")
        position = max(
            (
                row[0]
                for row in db.query(FolderReplicateGroup.position)
                .filter(FolderReplicateGroup.folder_id == folder_id)
                .all()
            ),
            default=-1,
        )
        db.add(FolderReplicateGroup(folder_id=folder_id, group_id=group_id, position=position + 1))


def replace_group_cells(db: Session, group_id: int, cell_ids: list[int]) -> None:
    db.query(ReplicateGroupCell).filter(ReplicateGroupCell.group_id == group_id).delete()
    for position, cell_id in enumerate(dict.fromkeys(cell_ids)):
        if db.get(Cell, cell_id) is None:
            raise GroupRuleError(404, "No such cell")
        db.add(ReplicateGroupCell(group_id=group_id, cell_id=cell_id, position=position))


def create_group(
    db: Session,
    *,
    name: str,
    description: str | None,
    cell_ids: list[int],
    folder_ids: list[int],
    remove_folder_cells: list[tuple[int, int]] = (),
) -> ReplicateGroup:
    """Create a group exactly as ``POST /api/replicate-groups`` does; commits on success.

    ``remove_folder_cells`` is ``(folder_id, cell_id)`` pairs whose folder reference is removed
    once the cell is in the group (the app's "group in place" gesture; the MCP tool never sends it).
    """
    name = name.strip()
    cell_ids = list(dict.fromkeys(cell_ids))
    folder_ids = list(dict.fromkeys(folder_ids))
    if not name:
        raise GroupRuleError(400, "Replicate group needs a name")
    if len(cell_ids) < 2:
        raise GroupRuleError(400, "A replicate group needs at least two cells")
    if db.query(ReplicateGroup).filter(ReplicateGroup.name == name).first() is not None:
        raise GroupRuleError(409, "Replicate group already exists")
    if any(db.get(Cell, cell_id) is None for cell_id in cell_ids):
        raise GroupRuleError(404, "No such cell")
    if any(db.get(Folder, folder_id) is None for folder_id in folder_ids):
        raise GroupRuleError(404, "No such folder")
    selected_cells = set(cell_ids)
    for folder_id, cell_id in remove_folder_cells:
        if cell_id not in selected_cells:
            raise GroupRuleError(400, "Folder cell removal must belong to the new replicate group")
        if db.get(Folder, folder_id) is None:
            raise GroupRuleError(404, "No such folder")

    group = ReplicateGroup(name=name, description=(description or "").strip() or None)
    db.add(group)
    db.flush()
    replace_group_cells(db, group.id, cell_ids)
    add_group_to_folders(db, group.id, folder_ids)
    for folder_id, cell_id in remove_folder_cells:
        db.query(FolderCell).filter(
            FolderCell.folder_id == folder_id,
            FolderCell.cell_id == cell_id,
        ).delete(synchronize_session=False)
    db.commit()
    db.refresh(group)
    return group
