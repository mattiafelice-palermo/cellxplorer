"""Check files and import them as new cells through the MCP bridge (Spec 126.17).

``check_files`` reads and hashes files through the app's import inspection and changes nothing.
``import_cells`` plans the whole call first (names, readability, exact duplicates, continuation
chains) and refuses *before* asking the scientist when anything is wrong, then asks once and hands
the batch to the app's own registration job (``files._accept_imported_cells``), the same one the
import dialog uses. ``get_import_job`` follows that job. Importing never moves or changes the
source files.
"""

from __future__ import annotations

import hashlib
import uuid
from typing import Any, Literal

from fastapi import HTTPException
from pydantic import Field, model_validator
from sqlalchemy.orm import Session

from ..models import Cell, ImportSubmission, SourceFile, Test, TestFile
from . import background_jobs, mcp_access, mcp_file_inspect, mcp_sources
from .mcp_cycles import ToolInputError, _Strict
from .mcp_library_tools import _http_text, _quoted, log_ai

MAX_CHECK_FILES = 200
MAX_IMPORT_CELLS = 50
MAX_IMPORT_FILES = 200


# ----------------------------------------------------------------- check_files


class CheckFilesInput(_Strict):
    file_refs: list[str] | None = Field(None, max_length=MAX_CHECK_FILES, description="Files from search_indexed_files.")
    paths: list[str] | None = Field(None, max_length=MAX_CHECK_FILES, description="Absolute paths of source files.")
    read_mode: Literal["safe", "permissive"] = "safe"

    @model_validator(mode="after")
    def _some_files(self):
        total = len(self.file_refs or []) + len(self.paths or [])
        if total == 0 or total > MAX_CHECK_FILES:
            raise ValueError(f"Give between 1 and {MAX_CHECK_FILES} files in file_refs and paths together.")
        return self


def _check_files(db: Session, args: CheckFilesInput) -> dict:
    items = [*(args.file_refs or []), *(args.paths or [])]
    paths = mcp_file_inspect.to_paths(items)
    previews, failures = mcp_file_inspect.inspect(db, paths, args.read_mode)
    rows = []
    for path in paths:
        if path in previews:
            rows.append(mcp_file_inspect.public_file(previews[path], args.read_mode))
        else:
            failure = failures.get(path, {"filename": path, "error": "The file could not be inspected."})
            row: dict[str, Any] = {
                "filename": failure.get("filename"),
                "failed": True,
                "reason": mcp_sources.clean_text(str(failure.get("error"))),
            }
            if failure.get("source_error_kind"):
                row["reason_kind"] = failure["source_error_kind"]
            if mcp_access.current().share_paths:
                row["path"] = path
            rows.append(row)
    return {
        "summary": f"Checked {len(paths)} file(s): {len(previews)} readable, {len(failures)} not.",
        "files": rows,
        "readable": len(previews),
        "failed": len(failures),
        "note": (
            "cycle_count is null when the file's header does not record it; the full cycle count exists after "
            "import. already_imported is an exact duplicate (same content); possible_update means the same "
            "name, channel or start as a cell's source."
        ),
    }


# ----------------------------------------------------------------- import_cells


class ImportCellEntry(_Strict):
    name: str = Field(min_length=1, max_length=200, description="The new cell's unique name.")
    files: list[str] = Field(
        min_length=1,
        max_length=50,
        description="file_ref values or absolute paths. Several files make one continued cell, in the app's suggested order.",
    )
    read_mode: Literal["safe", "permissive"] = "safe"
    folder_id: int | None = Field(None, ge=1, description="Folder to place the new cell in (IDs from browse_folders).")


class ImportGroupInput(_Strict):
    name: str = Field(min_length=1, max_length=200)
    cells: list[int] = Field(min_length=2, max_length=50, description="Indexes (0-based) of entries of this call's cells.")


class ImportCellsInput(_Strict):
    cells: list[ImportCellEntry] = Field(min_length=1, max_length=MAX_IMPORT_CELLS)
    replicate_group: ImportGroupInput | None = None
    accept_findings: list[str] = Field(
        default_factory=list,
        max_length=50,
        description="Codes of confirmation findings of a multi-file cell the scientist accepted.",
    )
    request_id: str | None = Field(None, min_length=4, max_length=60, description="Repeating a call with the same request_id and arguments never imports twice.")

    @model_validator(mode="after")
    def _bounds(self):
        if sum(len(c.files) for c in self.cells) > MAX_IMPORT_FILES:
            raise ValueError(f"Import at most {MAX_IMPORT_FILES} files per call.")
        group = self.replicate_group
        if group is not None:
            if any(i < 0 or i >= len(self.cells) for i in group.cells) or len(set(group.cells)) != len(group.cells):
                raise ValueError("replicate_group.cells must be distinct indexes of the cells of this call.")
        return self


def _token(args: ImportCellsInput) -> str:
    if args.request_id:
        return "mcp-" + hashlib.sha256(args.request_id.encode("utf-8")).hexdigest()[:40]
    return "mcp-" + uuid.uuid4().hex


def _plan(db: Session, args: ImportCellsInput, *, skip_library_checks: bool = False):
    """Validate the whole call and build the app's import request; raises ``ToolInputError`` for the first problem."""
    from ..routers import files

    access = mcp_access.current()
    names = [entry.name.strip() for entry in args.cells]
    if any(not n for n in names):
        raise ToolInputError("Every cell needs a name with text in it.")
    duplicated = sorted({n for n in names if names.count(n) > 1})
    if duplicated:
        raise ToolInputError(f"The name {_quoted(duplicated[0])} is used by more than one cell of this call.")
    if not skip_library_checks:
        taken = [n for (n,) in db.query(Cell.name).filter(Cell.name.in_(names)).all()]
        if taken:
            raise ToolInputError(f"A cell named {_quoted(taken[0])} already exists; choose another name.")
    folder_ids = {entry.folder_id for entry in args.cells}
    if len(folder_ids) > 1:
        raise ToolInputError("All cells of one import go to the same folder; call again for the cells of another folder.")
    folder_id = next(iter(folder_ids))
    if folder_id is None and access.default_folder_id is not None:
        folder_id = access.default_folder_id
    if folder_id is not None:
        from ..models import Folder

        if db.get(Folder, folder_id) is None or not access.folder_ok(folder_id):
            raise ToolInputError(f"No folder with ID {folder_id}.")

    resolved: list[list[str]] = []
    seen: dict[str, str] = {}
    for entry in args.cells:
        paths = mcp_file_inspect.to_paths(entry.files)
        for path in paths:
            key = path.casefold()
            if key in seen:
                raise ToolInputError(f"A file is listed twice: in {_quoted(seen[key])} and {_quoted(entry.name)}.")
            seen[key] = entry.name
        resolved.append(paths)

    previews: dict[tuple[str, str], dict] = {}
    for mode in sorted({e.read_mode for e in args.cells}):
        mode_paths = [p for entry, paths in zip(args.cells, resolved) if entry.read_mode == mode for p in paths]
        found, failures = mcp_file_inspect.inspect(db, mode_paths, mode)
        if failures:
            first = next(iter(failures.values()))
            raise ToolInputError(
                f"{first['filename']} cannot be imported: {mcp_sources.clean_text(str(first['error']))}"
                + (f" (and {len(failures) - 1} more unreadable)" if len(failures) > 1 else "")
            )
        previews.update({(mode, p): v for p, v in found.items()})

    hashes: dict[str, str] = {}
    for entry, paths in zip(args.cells, resolved):
        for path in paths:
            preview = previews[(entry.read_mode, path)]
            digest = preview["hash"]
            if digest in hashes:
                raise ToolInputError(f"{_quoted(preview['filename'])} has the same content as another file of this call.")
            hashes[digest] = preview["filename"]
    if not skip_library_checks and hashes:
        _refuse_library_duplicates(db, hashes)

    drafts = []
    for index, (entry, paths) in enumerate(zip(args.cells, resolved)):
        sources = [
            files.ImportSourceDraft(
                read_mode=entry.read_mode,
                staged_name=f"mcp-{index}-{n}",
                source_path=path,
                filename=previews[(entry.read_mode, path)]["filename"],
                inspection=files.ImportIdentityReceipt(**{k: previews[(entry.read_mode, path)]["inspection"][k] for k in ("hash", "size", "mtime_ns")}),
            )
            for n, path in enumerate(paths)
        ]
        if len(sources) == 1:
            only = sources[0]
            draft = files.ImportCellDraft(
                cell_name=names[index],
                read_mode=only.read_mode,
                staged_name=only.staged_name,
                source_path=only.source_path,
                filename=only.filename,
                inspection=only.inspection,
            )
        else:
            draft = files.ImportCellDraft(cell_name=names[index], read_mode=entry.read_mode, sources=sources)
            draft = _order_chain(db, draft, args.accept_findings, skip_library_checks)
        drafts.append(draft)

    groups = []
    if args.replicate_group is not None:
        groups.append(
            files.ImportReplicateGroupDraft(
                name=args.replicate_group.name.strip(),
                staged_names=[files.import_cell_replicate_key(drafts[i]) for i in args.replicate_group.cells],
            )
        )
        if not skip_library_checks:
            from ..models import ReplicateGroup

            if db.query(ReplicateGroup.id).filter(ReplicateGroup.name == groups[0].name).first():
                raise ToolInputError(f"A replicate group named {_quoted(groups[0].name)} already exists.")
    return files.ImportCellsRequest(
        cells=drafts,
        job_token=_token(args),
        folder_id=folder_id,
        replicate_groups=groups,
    ), previews


def _refuse_library_duplicates(db: Session, hashes: dict[str, str]) -> None:
    rows = (
        db.query(SourceFile.hash, Cell.name, Cell.archived)
        .join(TestFile, TestFile.file_id == SourceFile.id)
        .join(Test, Test.id == TestFile.test_id)
        .join(Cell, Cell.id == Test.cell_id)
        .filter(SourceFile.hash.in_(list(hashes)))
        .all()
    )
    for digest, cell_name, archived in rows:
        # An archived owner would be removed by the app's import; the assistant never deletes a cell that way.
        where = f"the archived cell {_quoted(cell_name)}; restore or delete it in CellXplorer first" if archived else f"cell {_quoted(cell_name)}"
        raise ToolInputError(f"{_quoted(hashes[digest])} is already in the library, in {where}.")
    stray = db.query(SourceFile.hash).filter(SourceFile.hash.in_(list(hashes))).first()
    if stray is not None:
        raise ToolInputError(f"{_quoted(hashes[stray[0]])} is already registered in the library.")


def _order_chain(db: Session, draft, accepted: list[str], skip: bool):
    """Order a multi-file draft the way the app suggests and apply the chain findings."""
    from ..routers import files

    try:
        analysis = files._inspect_cell_draft_chain(draft, db)
        suggested = list(analysis.get("suggested_order") or [])
        by_key = {s.staged_name: s for s in draft.sources}
        if analysis.get("inspection_complete") and len(suggested) == len(by_key) and set(suggested) == set(by_key):
            if suggested != [s.staged_name for s in draft.sources]:
                draft = draft.model_copy(update={"sources": [by_key[k] for k in suggested]})
                analysis = files._inspect_cell_draft_chain(draft, db)
    except HTTPException as error:
        raise ToolInputError(mcp_sources.clean_text(_http_text(error))) from None
    view = mcp_sources.chain_view(analysis, mcp_access.current())
    reason = mcp_sources._refusal_for_findings(view, accepted)
    if reason:
        raise ToolInputError(f"{_quoted(draft.cell_name)}: " + mcp_sources.clean_text(reason))
    return draft


def _precheck_import(db: Session, args: ImportCellsInput) -> None:
    if args.request_id and _existing_submission(db, args) is not None:
        return  # a repeated call is answered by the app's own idempotency, not refused as a duplicate
    _plan(db, args)


def _existing_submission(db: Session, args: ImportCellsInput) -> ImportSubmission | None:
    return db.query(ImportSubmission).filter(ImportSubmission.token == _token(args)).first()


def _import_cells(db: Session, args: ImportCellsInput) -> dict:
    from ..routers import files

    repeated = bool(args.request_id) and _existing_submission(db, args) is not None
    request, _previews = _plan(db, args, skip_library_checks=repeated)
    try:
        accepted = files._accept_imported_cells(request, db=db)
    except HTTPException as error:
        db.rollback()
        raise ToolInputError(mcp_sources.clean_text(_http_text(error))) from None
    if not repeated:
        log_ai(
            db,
            "ai_import_cells",
            f"An AI client started importing {len(request.cells)} cell(s) from {sum(len(files.normalize_import_cell_sources(c)) for c in request.cells)} file(s).",
            category="import",
            cells=len(request.cells),
        )
    return {
        "summary": (
            f"{'This import was already started; ' if repeated else ''}"
            f"Importing {len(request.cells)} cell(s) from {accepted.get('submitted_sources')} file(s); "
            "get_import_job follows the registration. Preparing the data afterwards is CellXplorer's normal import work."
        ),
        "job_id": accepted.get("job_id"),
        "status": accepted.get("status"),
        "cells": [
            {
                "index": i,
                "name": draft.cell_name,
                "files": [s.filename for s in files.normalize_import_cell_sources(draft)],
            }
            for i, draft in enumerate(request.cells)
        ],
        "already_started": repeated,
    }


# ----------------------------------------------------------------- get_import_job


class GetImportJobInput(_Strict):
    job_id: int | None = Field(None, ge=1, description="The job_id import_cells returned.")
    request_id: str | None = Field(None, min_length=4, max_length=60, description="Or the request_id the import was started with.")

    @model_validator(mode="after")
    def _one(self):
        if (self.job_id is None) == (self.request_id is None):
            raise ValueError("Give either job_id or request_id.")
        return self


def _get_import_job(db: Session, args: GetImportJobInput) -> dict:
    job = None
    submission = None
    if args.job_id is not None:
        job = background_jobs.get_job(args.job_id)
        if job is not None and job.get("kind") != "import_register":
            job = None
        if job is None:
            submission = db.query(ImportSubmission).filter(ImportSubmission.job_id == args.job_id).first()
    else:
        token = "mcp-" + hashlib.sha256(args.request_id.encode("utf-8")).hexdigest()[:40]
        job = background_jobs.find_by_token(token)
        submission = db.query(ImportSubmission).filter(ImportSubmission.token == token).first()
        if job is None and submission is not None and submission.job_id is not None:
            job = background_jobs.get_job(submission.job_id)
    if job is None and submission is None:
        raise ToolInputError("No such import job; it may have been forgotten after CellXplorer restarted.")
    if job is None:
        return {
            "summary": f"The import is {submission.status}.",
            "status": submission.status,
            "phase": None,
            "files_done": None,
            "created_cell_ids": [],
            "failures": [{"reason": mcp_sources.clean_text(submission.error)}] if submission.error else [],
            "note": "CellXplorer was restarted since the import ran; its live progress is no longer available.",
        }
    created = list(job.get("created_cell_ids") or [])
    failures = [
        {"item": item.get("label"), "reason": mcp_sources.clean_text(str(item.get("error")))}
        for item in job.get("items") or []
        if item.get("status") == "failed"
    ]
    if job.get("status") == "failed" and job.get("error"):
        failures.append({"reason": mcp_sources.clean_text(str(job["error"]))})
    return {
        "summary": f"The import is {job.get('status')}; {len(created)} cell(s) created.",
        "job_id": job["id"],
        "status": job.get("status"),
        "phase": job.get("phase") or job.get("stage"),
        "files_done": job.get("completed"),
        "total": job.get("total"),
        "registration_committed": bool(job.get("registration_committed")),
        "created_cell_ids": created,
        "failures": failures,
        "error_code": job.get("error_code"),
    }


# ------------------------------------------------------------------ registry


def _describe_import(args: ImportCellsInput) -> str:
    from pathlib import Path

    parts = []
    for entry in args.cells[:6]:
        names = []
        for item in entry.files[:3]:
            if mcp_file_inspect.REF_PATTERN.match(item):
                try:
                    names.append(Path(mcp_file_inspect.resolve_ref(item)).name)
                except ToolInputError:
                    names.append("a file")
            else:
                names.append(Path(item).name or item)
        more = f" +{len(entry.files) - 3}" if len(entry.files) > 3 else ""
        parts.append(f"{_quoted(entry.name, 40)} ← {', '.join(names)}{more}")
    extra = f" and {len(args.cells) - 6} more cells" if len(args.cells) > 6 else ""
    return f"Import {len(args.cells)} new cell(s): " + "; ".join(parts) + extra + ". The source files stay where they are"


IMPORT_TOOLS: list[dict[str, Any]] = [
    {
        "name": "check_files",
        "category": "work",
        "read_only": False,
        "describe": lambda args: f"Inspect {len(args.file_refs or []) + len(args.paths or [])} source file(s) without importing them",
        "description": (
            "Inspect source files before importing them, without importing: format, read mode, cycle count when the "
            "header records it, start time, active mass, nominal capacity, already_imported (exact duplicate and the "
            "cell holding it), possible_update (same name, channel or start as a cell's source) and the files that "
            "cannot be read, with the reason. file_refs (from search_indexed_files) or absolute paths, up to 200. "
            "It reads and hashes the files; nothing is changed."
        ),
        "input_model": CheckFilesInput,
        "handler": _check_files,
    },
    {
        "name": "import_cells",
        "category": "create",
        "read_only": False,
        "describe": _describe_import,
        "precheck": _precheck_import,
        "description": (
            "Import source files as NEW cells: up to 50 cells and 200 files per call; each entry has a name and "
            "files (file_ref or path). Several files in one entry make one continued cell, ordered by the app's "
            "suggested order and checked like the import dialog's chain (confirmation findings need accept_findings). "
            "Everything is checked before the scientist is asked: duplicate names, an exact duplicate already in "
            "the library, an unreadable file, a blocking chain finding. Returns a job_id at once; get_import_job "
            "follows it. A cell can be placed in a folder with folder_id (one folder per call); an optional "
            "replicate_group groups cells of this call. Pass request_id so a retry never imports twice. The source "
            "files are never moved or changed."
        ),
        "input_model": ImportCellsInput,
        "handler": _import_cells,
    },
    {
        "name": "get_import_job",
        "category": "read",
        "read_only": True,
        "description": "Progress of an import started by import_cells: status, phase, files done, the created cell ids and failures.",
        "input_model": GetImportJobInput,
        "handler": _get_import_job,
    },
]
