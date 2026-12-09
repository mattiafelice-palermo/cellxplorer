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
    paths = mcp_file_inspect.to_paths(db, items)
    # check_files is the step before import_cells, which reuses this result.
    previews, failures = mcp_file_inspect.inspect(db, paths, args.read_mode, keep_copies=True)
    rows = []
    for path in paths:
        if path in previews:
            rows.append(mcp_file_inspect.public_file(previews[path], args.read_mode))
        else:
            failure = failures.get(path, {"filename": path, "path": path, "error": "The file could not be inspected."})
            row: dict[str, Any] = {
                "filename": mcp_sources.failure_name(failure),
                "failed": True,
                "reason": mcp_sources.clean_text(str(failure.get("error")), "unreadable_file"),
            }
            if failure.get("source_error_kind"):
                row["reason_kind"] = failure["source_error_kind"]
            if mcp_access.current().share_paths:
                row["path"] = path
            rows.append(row)
    result = {
        "summary": f"Checked {len(paths)} file(s): {len(previews)} readable, {len(failures)} not.",
        "files": rows,
        "readable": len(previews),
        "failed": len(failures),
        "note": (
            "cycle_count is null when the file's header does not record it; the full cycle count exists after "
            "import. already_imported is an exact duplicate (same content; with no cell named it is in a cell the "
            "assistant cannot see); possible_update means the same name, channel or start as a cell's source."
        ),
    }
    online_only = [row for row in rows if row.get("reason_kind") == "online_only"]
    if online_only:
        # Spec 131 E: these were not read, because reading downloads them.
        result["online_only"] = len(online_only)
        result["online_only_note"] = (
            f"{len(online_only)} file(s) are stored online only and were not read: reading downloads them. "
            + mcp_file_inspect.ONLINE_ONLY_ADVICE
        )
    return result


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
        description="Codes of confirmation findings of a multi-file cell the scientist accepted; at most 50, split larger calls.",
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


def _client_part() -> str:
    from . import mcp_tasks

    return hashlib.sha256(("client:" + (mcp_tasks.CURRENT_CLIENT_ID.get() or "")).encode("utf-8")).hexdigest()[:12]


def _client_prefix() -> str:
    return f"mcp-{_client_part()}-"


def _request_prefix(request_id: str) -> str:
    """``mcp-<client>-<request_id>-`` : what every import of one client and request_id starts with."""
    return f"{_client_prefix()}{hashlib.sha256(request_id.encode('utf-8')).hexdigest()[:32]}-"


def _fingerprint(args: ImportCellsInput) -> str:
    return hashlib.sha256(args.model_dump_json(exclude={"request_id"}).encode("utf-8")).hexdigest()[:16]


def _token(args: ImportCellsInput) -> str:
    """``mcp-<12 hex of the client>-<32 hex of the request_id>-<16 hex of the arguments>``.

    Without a request_id the middle part is random. The arguments are part of the token, so the same
    client and request_id with other arguments is found (and refused) in ``import_submissions`` even
    after CellXplorer restarted.
    """
    if args.request_id:
        return _request_prefix(args.request_id) + _fingerprint(args)
    return f"{_client_prefix()}{uuid.uuid4().hex}-{_fingerprint(args)}"


DIFFERENT_IMPORT = "This request_id was already used for a different import; use a new request_id."


def _earlier_submissions(db: Session, args: ImportCellsInput) -> list[ImportSubmission]:
    """Imports this client already started with this request_id (any arguments)."""
    if not args.request_id:
        return []
    return (
        db.query(ImportSubmission)
        .filter(ImportSubmission.token.like(_request_prefix(args.request_id) + "%"))
        .order_by(ImportSubmission.id)
        .all()
    )


def _repeat_of(db: Session, args: ImportCellsInput) -> ImportSubmission | None:
    """The submission this exact call repeats; a request_id used with other arguments is refused."""
    earlier = _earlier_submissions(db, args)
    token = _token(args)
    if any(row.token != token for row in earlier):
        raise ToolInputError(DIFFERENT_IMPORT)
    return next((row for row in earlier if row.token == token), None)


def _shown(preview: dict, number: int) -> str:
    """A previewed file's name as the assistant may see it, remembered for cleaning later text."""
    access = mcp_access.current()
    real = str(preview.get("filename") or "file")
    shown = mcp_file_inspect.file_label(access, preview.get("source_path"), real, preview.get("ext")) or real
    mcp_file_inspect.note_name(real, shown)
    mcp_file_inspect.note_path(preview.get("source_path"), shown)
    return shown


def _plan(db: Session, args: ImportCellsInput, *, before_approval: bool = False, collect: list | None = None):
    """Validate the whole call and build the app's import request; raises ``ToolInputError`` for the first problem.

    Before the approval only arguments, the library and local-file existence are checked, and the
    content checks (duplicates by checksum, readability, the chain) run only when a check tool has
    already read every file; nothing is hashed or parsed here. ``(None, {})`` then means "not checked yet".
    ``collect`` receives the chain findings of the multi-file cells (the approval card shows the accepted ones).
    """
    from ..routers import files

    access = mcp_access.current()
    names = [entry.name.strip() for entry in args.cells]
    if any(not n for n in names):
        raise ToolInputError("Every cell needs a name with text in it.")
    duplicated = sorted({n for n in names if names.count(n) > 1})
    if duplicated:
        raise ToolInputError(f"The name {_quoted(duplicated[0])} is used by more than one cell of this call.")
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
        paths = mcp_file_inspect.to_paths(db, entry.files, before_approval=before_approval)
        for path in paths:
            key = path.casefold()
            if key in seen:
                raise ToolInputError(f"A file is listed twice: in {_quoted(seen[key])} and {_quoted(entry.name)}.")
            seen[key] = entry.name
        resolved.append(paths)
    # Spec 131 E: online-only files are refused before the scientist is asked, not after.
    mcp_file_inspect.refuse_online_only(db, [p for ps in resolved for p in ps], before_approval=before_approval)
    if before_approval and not all(
        mcp_file_inspect.memoised([p for e, ps in zip(args.cells, resolved) if e.read_mode == mode for p in ps], mode)
        for mode in {e.read_mode for e in args.cells}
    ):
        return None, {}

    previews: dict[tuple[str, str], dict] = {}
    for mode in sorted({e.read_mode for e in args.cells}):
        mode_paths = [p for entry, paths in zip(args.cells, resolved) if entry.read_mode == mode for p in paths]
        found, failures = mcp_file_inspect.inspect(
            db, mode_paths, mode, memo_only=before_approval, keep_copies=True,
        )
        if failures:
            first = next(iter(failures.values()))
            raise ToolInputError(
                f"{mcp_sources.failure_name(first)} cannot be imported: "
                f"{mcp_sources.clean_text(str(first['error']), 'unreadable_file')}"
                + (f" (and {len(failures) - 1} more unreadable)" if len(failures) > 1 else "")
            )
        previews.update({(mode, p): v for p, v in found.items()})

    hashes: dict[str, str] = {}
    number = 0
    for entry, paths in zip(args.cells, resolved):
        for path in paths:
            number += 1
            preview = previews[(entry.read_mode, path)]
            digest = preview["hash"]
            shown = _shown(preview, number)
            if digest in hashes:
                raise ToolInputError(f"{_quoted(shown)} has the same content as another file of this call.")
            hashes[digest] = shown
    if hashes:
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
            draft = _order_chain(db, draft, args.accept_findings, before_approval=before_approval, collect=collect)
        # Like the app's import dialog, the cell's notes start as the Remarks of its first file (as the call
        # lists it). Filled here on the server: the Remarks are never returned to the assistant.
        remarks = str(previews[(entry.read_mode, paths[0])].get("remarks") or "").strip()
        if remarks:
            draft = draft.model_copy(update={"description": remarks})
        drafts.append(draft)

    groups = []
    if args.replicate_group is not None:
        groups.append(
            files.ImportReplicateGroupDraft(
                name=args.replicate_group.name.strip(),
                staged_names=[files.import_cell_replicate_key(drafts[i]) for i in args.replicate_group.cells],
            )
        )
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
    """Refuse files already in the library; owners the assistant cannot reach are only counted."""
    access = mcp_access.current()
    rows = (
        db.query(SourceFile.hash, Cell.id, Cell.name, Cell.archived)
        .join(TestFile, TestFile.file_id == SourceFile.id)
        .join(Test, Test.id == TestFile.test_id)
        .join(Cell, Cell.id == Test.cell_id)
        .filter(SourceFile.hash.in_(list(hashes)))
        .all()
    )
    if rows:
        visible, hidden = [], 0
        for digest, cell_id, cell_name, archived in rows:
            if not access.cell_ok(cell_id):
                hidden += 1
                continue
            shown_cell = access.display("cell", cell_id, cell_name)
            # An archived owner would be removed by the app's import; the assistant never deletes a cell that way.
            where = (
                f"the archived cell {_quoted(shown_cell)}; restore or delete it in CellXplorer first"
                if archived
                else f"cell {_quoted(shown_cell)}"
            )
            visible.append(f"{_quoted(hashes[digest])} is already in the library, in {where}")
        parts = visible[:5]
        if len(visible) > 5:
            parts.append(f"{len(visible) - 5} more files are in other visible cells")
        if hidden:
            parts.append(f"{hidden} file{'s are' if hidden != 1 else ' is'} already in the library in cells the assistant cannot see")
        raise ToolInputError("; ".join(parts) + ".")
    stray = db.query(SourceFile.hash).filter(SourceFile.hash.in_(list(hashes))).first()
    if stray is not None:
        raise ToolInputError(f"{_quoted(hashes[stray[0]])} is already registered in the library.")


def _analyse_draft(db: Session, draft):
    """The draft's chain in the order the app suggests, with its analysis."""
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
    return draft, analysis


def _order_chain(db: Session, draft, accepted: list[str], *, before_approval: bool = False, collect: list | None = None):
    """Order a multi-file draft the way the app suggests and apply the chain findings.

    After the approval it waits (up to two minutes, cancellable) for the sources to be prepared.
    """
    if before_approval:
        draft, analysis = _analyse_draft(db, draft)
    else:
        draft, analysis = mcp_sources.await_ready(
            lambda: _analyse_draft(db, draft), lambda result: bool(result[1].get("inspection_complete")), db=db
        )
        mcp_sources.ensure_findings_were_shown(list(analysis.get("findings") or []))
    if collect is not None:
        collect.extend(analysis.get("findings") or [])
    view = mcp_sources.chain_view(analysis, mcp_access.current(), mcp_sources.staged_paths(draft.sources))
    reason = mcp_sources._refusal_for_findings(
        view, accepted, "nothing was imported; call import_cells again", before_approval=before_approval
    )
    if reason:
        raise ToolInputError(f"{_quoted(draft.cell_name)}: " + mcp_sources.clean_text(reason))
    return draft


def check_new_chain(db: Session, items: list[str], read_mode: str) -> dict:
    """check_continuation without a cell: the files as one new chain, ordered the way import_cells orders them.

    Like the app's import dialog it starts preparing the sources; until they are ready it answers ``ready false``.
    """
    from ..routers import files

    paths = mcp_file_inspect.to_paths(db, items)
    previews, failures = mcp_file_inspect.inspect(db, paths, read_mode, keep_copies=True)
    if failures:
        first = next(iter(failures.values()))
        raise ToolInputError(
            f"{mcp_sources.failure_name(first)} cannot be checked: "
            f"{mcp_sources.clean_text(str(first['error']), 'unreadable_file')}"
        )
    sources = [
        files.ImportSourceDraft(
            read_mode=read_mode,
            staged_name=f"mcp-0-{n}",
            source_path=path,
            filename=previews[path]["filename"],
            inspection=files.ImportIdentityReceipt(**{k: previews[path]["inspection"][k] for k in ("hash", "size", "mtime_ns")}),
        )
        for n, path in enumerate(paths)
    ]
    for number, path in enumerate(paths, start=1):
        _shown(previews[path], number)
    draft = files.ImportCellDraft(cell_name="the new cell", read_mode=read_mode, sources=sources)
    draft, analysis = _analyse_draft(db, draft)
    view = mcp_sources.chain_view(analysis, mcp_access.current(), mcp_sources.staged_paths(draft.sources))
    view["summary"] = (
        f"Checked {len(paths)} file(s) as one new cell: " + ("ready." if view["ready"] else "still being prepared.")
    )
    view["can_import"] = view["ready"] and not view["blocking"]
    return view


def _precheck_import(db: Session, args: ImportCellsInput) -> None:
    if args.request_id and _repeat_of(db, args) is not None:
        return  # a repeated call is answered with its job, not refused as a duplicate
    request, _previews = _plan(db, args, before_approval=True)
    if request is None and args.accept_findings:
        raise ToolInputError(mcp_sources.mcp_tools_no_findings())  # the scientist could not be shown the findings


def _import_findings(db: Session, args: ImportCellsInput) -> list[dict] | None:
    """The chain findings of the multi-file cells as the card shows them; ``None`` before the files were read."""
    if args.request_id and _repeat_of(db, args) is not None:
        return []  # a known request_id only reports its job: there is nothing to show
    found: list[dict] = []
    try:
        request, _previews = _plan(db, args, before_approval=True, collect=found)
    except ToolInputError:
        return None
    return None if request is None else found


def _import_cells(db: Session, args: ImportCellsInput) -> dict:
    from ..routers import files

    submission = _repeat_of(db, args) if args.request_id else None
    if submission is not None:
        # A known request_id answers with its job at once; nothing is planned or read again.
        token = submission.token
        # Job IDs start again after a restart: a live job counts only when it carries this submission's token.
        job = background_jobs.find_by_token(token)
        return {
            "summary": f"This import was already started ({submission.status}); get_import_job follows it.",
            "job_id": job["id"] if job else None,
            "status": job.get("status") if job else submission.status,
            "cells": [{"index": i, "name": entry.name.strip()} for i, entry in enumerate(args.cells)],
            "already_started": True,
        }
    request, _previews = _plan(db, args)
    mcp_sources.ensure_still_wanted(db)
    try:
        accepted = files._accept_imported_cells(request, db=db)
    except HTTPException as error:
        db.rollback()
        raise ToolInputError(mcp_sources.clean_text(_http_text(error))) from None
    log_ai(
        db,
        "ai_import_cells",
        f"An AI client started importing {len(request.cells)} cell(s) from {sum(len(files.normalize_import_cell_sources(c)) for c in request.cells)} file(s).",
        category="import",
        cells=len(request.cells),
    )
    access = mcp_access.current()
    return {
        "summary": (
            f"Importing {len(request.cells)} cell(s) from {accepted.get('submitted_sources')} file(s); "
            "get_import_job follows the registration. Preparing the data afterwards is CellXplorer's normal import work."
        ),
        "job_id": accepted.get("job_id"),
        "status": accepted.get("status"),
        "cells": [
            {
                "index": i,
                "name": draft.cell_name,
                "files": [
                    mcp_file_inspect.file_label(access, s.source_path, s.filename, None) or s.filename
                    for s in files.normalize_import_cell_sources(draft)
                ],
            }
            for i, draft in enumerate(request.cells)
        ],
        "already_started": False,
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


def _generic_reason(text: str) -> str:
    """A failure reason by its kind, without any name from the original text."""
    low = text.lower()
    if "missing" in low or "not found" in low or "does not exist" in low:
        return "the file was missing"
    if "already" in low:
        return "the file is already registered"
    if "changed" in low or "changing" in low or "unavailable" in low or "unreadable" in low:
        return "the file became unavailable"
    return "the file could not be registered"


def _get_import_job(db: Session, args: GetImportJobInput) -> dict:
    job = None
    submission = None
    prefix = _client_prefix()
    if args.job_id is not None:
        job = background_jobs.get_job(args.job_id)
        if job is not None and (job.get("kind") != "import_register" or not str(job.get("token") or "").startswith(prefix)):
            job = None  # only imports of the calling client are readable here
        if job is None:
            submission = (
                db.query(ImportSubmission)
                .filter(ImportSubmission.job_id == args.job_id, ImportSubmission.token.like(prefix + "%"))
                .order_by(ImportSubmission.id.desc())
                .first()
            )
    else:
        submission = (
            db.query(ImportSubmission)
            .filter(ImportSubmission.token.like(_request_prefix(args.request_id) + "%"))
            .order_by(ImportSubmission.id)
            .first()
        )
        if submission is not None:
            job = background_jobs.find_by_token(submission.token)  # by token: job IDs are reused after a restart
    if job is None and submission is None:
        raise ToolInputError("No such import job; it may have been forgotten after CellXplorer restarted.")
    access = mcp_access.current()
    hide = access.hide_names

    def reason(text: str) -> str:
        # While file names are hidden a reason is a generic sentence: the original text names the file.
        return _generic_reason(text) if hide and not access.share_paths else mcp_sources.clean_text(text)

    if job is None:
        return {
            "summary": f"The import is {submission.status}.",
            "status": submission.status,
            "phase": None,
            "files_done": None,
            "created_cell_ids": [],
            "failures": [{"reason": reason(submission.error)}] if submission.error else [],
            "note": "CellXplorer was restarted since the import ran; its live progress is no longer available.",
        }
    failures = [
        {
            # Under Hide real names a failed cell is named by its place in the import, not by name or file.
            "item": f"cell {number} of this import" if hide else item.get("label"),
            "reason": reason(str(item.get("error"))),
        }
        for number, item in enumerate(job.get("items") or [], start=1)
        if item.get("status") == "failed"
    ]
    if job.get("status") == "failed" and job.get("error"):
        failures.append({"reason": reason(str(job["error"]))})
    created = list(job.get("created_cell_ids") or [])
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
    names = ", ".join(_quoted(entry.name, 40) for entry in args.cells[:6])
    extra = f" and {len(args.cells) - 6} more" if len(args.cells) > 6 else ""
    files = sum(len(entry.files) for entry in args.cells)
    return f"Import {len(args.cells)} new cell(s) from {files} file(s): {names}{extra}. The source files stay where they are"


def _detail_import(db: Session, args: ImportCellsInput) -> list[str]:
    if args.request_id and any(row.token == _token(args) for row in _earlier_submissions(db, args)):
        return [
            "This call repeats an import that was already started with the same request_id.",
            "Nothing is imported again; the call only reports the import already started.",
        ]
    lines: list[str] = []
    for entry in args.cells:
        lines.append(f"New cell: {entry.name.strip()}")
        lines += [f"  from {mcp_sources._real_path(item)}" for item in entry.files]
    if args.replicate_group is not None:
        lines.append(f"Replicate group: {args.replicate_group.name.strip()} ({len(args.replicate_group.cells)} cells)")
    return lines


def _client_import(db: Session, args: ImportCellsInput) -> list[str]:
    """The import for the client's question (Spec 126.20): cell names and file names, no folder paths."""
    repeat = _detail_import(db, args)
    if repeat and repeat[0].startswith("This call repeats"):
        return repeat
    lines: list[str] = []
    for entry in args.cells:
        lines.append(f"New cell: {entry.name.strip()}")
        lines += [f"  from {mcp_sources.file_label(item)}" for item in entry.files]
    if args.replicate_group is not None:
        lines.append(f"Replicate group: {args.replicate_group.name.strip()} ({len(args.replicate_group.cells)} cells)")
    lines.append("The source files stay where they are.")
    return lines


IMPORT_TOOLS: list[dict[str, Any]] = [
    {
        "name": "check_files",
        "category": "work",
        "read_only": False,
        "describe": lambda args: f"Inspect {len(args.file_refs or []) + len(args.paths or [])} source file(s) without importing them",
        "details": lambda db, args: [f"Read: {mcp_sources._real_path(item)}" for item in [*(args.file_refs or []), *(args.paths or [])]],
        "description": (
            "Inspect source files before importing them, without importing: format, read mode, cycle count when the "
            "header records it, start time, active mass, nominal capacity, already_imported (exact duplicate and the "
            "cell holding it), possible_update (same name, channel or start as a cell's source) and the files that "
            "cannot be read, with the reason. file_refs (from search_indexed_files) or absolute paths, up to 200. "
            "It reads and hashes the files; nothing is changed. Files stored online only (OneDrive or SharePoint) "
            "are not read, because reading downloads them: they come back failed with reason_kind online_only and "
            "their size, unless the scientist turned on Download without asking; ask the scientist to download them "
            "or turn that setting on."
        ),
        "input_model": CheckFilesInput,
        "handler": _check_files,
    },
    {
        "name": "import_cells",
        "category": "create",
        "read_only": False,
        "describe": _describe_import,
        "details": _detail_import,
        "client_details": _client_import,
        "precheck": _precheck_import,
        "findings": _import_findings,
        "description": (
            "Import source files as NEW cells: up to 50 cells and 200 files per call; each entry has a name and "
            "files (file_ref or path). Several files in one entry make one continued cell, ordered by the app's "
            "suggested order and checked like the import dialog's chain (confirmation findings need accept_findings). "
            "Call check_files first (and check_continuation without cell_id for a cell of several files, which also "
            "prepares them): names, local files and, for files check_files already read, duplicates, "
            "unreadable files and blocking chain findings are refused before the scientist is asked; anything else "
            "is checked after the scientist agreed, where it waits up to two minutes for the files to be prepared. Returns a job_id at once; get_import_job "
            "follows it. A cell can be placed in a folder with folder_id (one folder per call); an optional "
            "replicate_group groups cells of this call. Pass request_id so a retry never imports twice. The source "
            "files are never moved or changed. Files stored online only (OneDrive or SharePoint) are refused before "
            "the scientist is asked, naming the size to download, unless Download without asking is on."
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
