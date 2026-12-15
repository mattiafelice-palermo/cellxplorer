"""Source files of cells and continuation work for the MCP bridge (Spec 126.17).

Reads the sources of many cells at once (with paths and checksums only when the scientist ticked
*File paths and checksums*), checks whether files or another cell continue a cell, and with the
scientist's approval attaches continuations, merges a separately imported continuation cell and
reorders a cell's sources. Every action goes through the app's own route functions or the
``cell_merge`` service, so the validation, activity entry and cache invalidation are the app's.
"""

from __future__ import annotations

import contextvars
import hashlib
import ntpath
import re
import time
from datetime import datetime, timezone
from typing import Any, Literal

from fastapi import HTTPException
from pydantic import Field, model_validator
from sqlalchemy import func, select
from sqlalchemy.orm import Session, defer

from ..models import Cell, SourceFile, Test, TestFile
from . import cell_merge, mcp_access, mcp_calls, mcp_file_inspect
from .mcp_cycles import ToolInputError, _Strict
from .mcp_library_tools import _http_text, _quoted, log_ai

RETRY_AFTER_S = 5
# After the scientist agreed, a handler waits this long for the sources to be prepared (cancellable, with progress).
PREPARE_WAIT_S = 120.0
PREPARE_POLL_S = 2.0

# The IDs of the confirmation findings the approval card showed; set by the gate for the handler that follows.
SHOWN_FINDING_IDS: contextvars.ContextVar[list[str] | None] = contextvars.ContextVar("mcp_shown_finding_ids", default=None)
MAX_LIST_ROWS = 500
MAX_ATTACH_FILES = 50

MONITORING_MEANINGS = {
    "active": (
        "Expected to keep growing: CellXplorer re-checks the cell's last source file for new data. "
        "It does not mean the cycler is running."
    ),
    "complete": "Marked complete: CellXplorer no longer re-checks the cell's last source file.",
}


# ------------------------------------------------------------------- helpers


def _iso_ns(mtime_ns: int | None) -> str | None:
    if not mtime_ns:
        return None
    return datetime.fromtimestamp(mtime_ns / 1e9, tz=timezone.utc).isoformat()


def source_timing(source: SourceFile) -> dict:
    """First and last point times from the raw layout index; nothing is built and no Parquet is opened."""
    from . import cache, reader_identity

    # Review round 8 (L2): the same identity a continuation inspection reads
    # (decision 62), so a source registered by the science-equivalent earlier
    # reader keeps its times until its current-identity cache exists.
    identity = reader_identity.inspection_parser_identity(source)
    index = cache.try_load_raw_layout_index(source.hash, identity) if identity else None
    if not index:
        return {"first_point_at": None, "last_point_at": None, "times": "not prepared"}
    return {
        "first_point_at": index.get("timestamp_start"),
        "last_point_at": index.get("timestamp_end"),
        "times": "ready",
    }


def source_fields(source: SourceFile, position: int, access: "mcp_access.Access | None" = None) -> dict:
    """The fields every source row carries (list_sources and inspect_sample)."""
    access = access or mcp_access.current()
    row = {
        "position": position,
        "source_id": source.id,
        "filename": access.source_name(position, source.filename, source.ext),
        "format": str(source.ext or "").lower().lstrip("."),
        "size": source.size,
        "modified": _iso_ns(source.observed_mtime_ns),
        **source_timing(source),
        "cycle_count": source.cycle_count,
    }
    if access.share_paths:
        row["path"] = source.path
        row["checksum"] = source.hash
    return row


def monitoring_of(db: Session, cell: Cell) -> dict:
    from ..models import CellFolderWatch
    from . import automation, cell_folder_watch, source_monitor

    status = cell.cycling_status if cell.cycling_status in MONITORING_MEANINGS else "active"
    result: dict[str, Any] = {"status": status, "meaning": MONITORING_MEANINGS[status]}
    watch = db.query(CellFolderWatch).filter(CellFolderWatch.cell_id == cell.id).one_or_none()
    if watch is not None:
        payload = cell_folder_watch.watch_payload(
            watch,
            global_monitor_enabled=bool(source_monitor.monitoring_state(db)["enabled"]),
            automation_paused=automation.is_paused(db),
        )
        folder = {
            "status": payload["status"],
            "last_scan_at": payload["last_scan_at"],
            "last_status": payload["last_status"],
        }
        if mcp_access.current().share_paths:
            folder["folder"] = payload["folder_path"]
        result["folder_tracking"] = folder
    return result


def cells_with_path(db: Session, text: str) -> set[int]:
    """Cells that have a source whose path contains ``text`` (case-insensitive)."""
    needle = text.casefold()
    found: set[int] = set()
    for cell_id, path in db.execute(
        select(Test.cell_id, SourceFile.path)
        .join(TestFile, TestFile.test_id == Test.id)
        .join(SourceFile, SourceFile.id == TestFile.file_id)
    ):
        if needle in str(path or "").casefold():
            found.add(int(cell_id))
    return found


def clean_text(text: str, code: str | None = None) -> str:
    """Message text for the assistant; see ``mcp_file_inspect.clean_text``."""
    return mcp_file_inspect.clean_text(text, code)


# ---------------------------------------------------------------- list_sources


class ListSourcesInput(_Strict):
    cell_ids: list[int] | None = Field(None, min_length=1, max_length=500, description="Cells to list (IDs from find_samples).")
    all: bool = Field(False, description="List the sources of every cell instead (paged).")
    include_archived: bool = False
    limit: int = Field(200, ge=1, le=MAX_LIST_ROWS)
    offset: int = Field(0, ge=0)

    @model_validator(mode="after")
    def _one_selection(self):
        if (self.cell_ids is None) == (not self.all):
            raise ValueError("Give either cell_ids or all true, not both and not neither.")
        return self


def _list_sources(db: Session, args: ListSourcesInput) -> dict:
    access = mcp_access.current()
    # One row per source with its 1-based position in the cell's chain; paged in SQL so a whole library
    # is never loaded for one page.
    statement = (
        select(
            Cell.id.label("cell_id"),
            Cell.name.label("cell_name"),
            TestFile.file_id.label("file_id"),
            func.row_number().over(partition_by=Cell.id, order_by=TestFile.position).label("number"),
        )
        .join(Test, Test.cell_id == Cell.id)
        .join(TestFile, TestFile.test_id == Test.id)
    )
    if args.cell_ids is not None:
        ids = list(dict.fromkeys(args.cell_ids))
        known = {cid for (cid,) in db.execute(select(Cell.id).where(Cell.id.in_(ids)))}
        missing = [i for i in ids if i not in known]
        if missing:
            raise ToolInputError(f"No cell with ID {missing[0]}.")
        statement = statement.where(Cell.id.in_(ids))
    else:
        if not args.include_archived:
            statement = statement.where(Cell.archived.is_(False))
        if access.restricted:
            statement = statement.where(Cell.id.in_(access.cells or [0]))
    numbered = statement.subquery()
    total = int(db.scalar(select(func.count()).select_from(numbered)) or 0)
    page = db.execute(
        select(numbered).order_by(numbered.c.cell_id, numbered.c.number).offset(args.offset).limit(args.limit)
    ).all()
    by_id = {
        source.id: source
        for source in db.query(SourceFile)
        .options(defer(SourceFile.header_meta))
        .filter(SourceFile.id.in_([row.file_id for row in page]))
    }
    sources = [
        {"cell_id": row.cell_id, "cell_name": row.cell_name, **source_fields(by_id[row.file_id], row.number, access)}
        for row in page
        if row.file_id in by_id
    ]
    end = args.offset + len(page)
    return {
        "summary": f"{total} source file(s); showing {len(sources)}.",
        "total": total,
        "offset": args.offset,
        "has_more": end < total,
        "next_offset": end if end < total else None,
        "paths_shared": access.share_paths,
        "sources": sources,
        **(
            {}
            if access.share_paths
            else {"note": "Paths and checksums are not shared; the scientist can allow them in Settings → AI connection."}
        ),
    }


# --------------------------------------------------------- chain view helpers


def _finding_view(finding: dict) -> dict:
    return {
        "id": finding["id"],
        "code": finding["code"],
        "severity": finding["severity"],
        "title": clean_text(str(finding.get("title") or ""), finding.get("code")) or None,
        "message": clean_text(str(finding.get("message") or ""), finding.get("code")),
    }


def staged_paths(items) -> dict[str, str]:
    """Staged key -> real path, for requests or draft sources (the analysis itself carries no path of staged files)."""
    return {item.staged_name: item.source_path for item in items if getattr(item, "source_path", None)}


def chain_view(analysis: dict, access: "mcp_access.Access", paths: dict[str, str] | None = None) -> dict:
    """The continuation analysis as the assistant sees it: order, first and last points, gaps, findings.

    ``paths`` maps the staged keys of new files to their real paths, so a file keeps one label in every tool.
    """
    paths = paths or {}
    sources = []
    for index, source in enumerate(analysis.get("sources") or [], start=1):
        existing = source.get("kind") == "existing"
        shown = (
            access.source_name(index, source.get("filename"), None)
            if existing
            else mcp_file_inspect.file_label(access, source.get("source_path") or paths.get(source.get("key")), source.get("filename"))
        )
        mcp_file_inspect.note_name(source.get("filename"), shown)
        mcp_file_inspect.note_path(source.get("source_path") or paths.get(source.get("key")), shown)
    for index, source in enumerate(analysis.get("sources") or [], start=1):
        existing = source.get("kind") == "existing"
        row = {
            "order": index,
            "kind": "in the cell" if existing else "new file",
            "filename": access.source_name(index, source.get("filename"), None)
            if existing
            else mcp_file_inspect.file_label(access, source.get("source_path") or paths.get(source.get("key")), source.get("filename")),
            "first_point_at": source.get("first_measurement"),
            "last_point_at": source.get("last_measurement"),
            "cycle_count": source.get("local_cycle_count"),
            "status": source.get("inspection_status"),
        }
        if not existing:
            row["key"] = source.get("key")
        if access.share_paths:
            row["path"] = source.get("source_path")
            row["checksum"] = source.get("hash")
        if source.get("inspection_error"):
            row["error"] = clean_text(str(source["inspection_error"]), "inspection_error")
        sources.append(row)
    gaps = []
    for left, right in zip(sources, sources[1:]):
        gap = _gap_seconds(left["last_point_at"], right["first_point_at"])
        gaps.append({"between": [left["order"], right["order"]], "gap_s": gap})
    findings = [_finding_view(f) for f in analysis.get("findings") or []]
    ready = bool(analysis.get("inspection_complete"))
    view: dict[str, Any] = {
        "ready": ready,
        "sources": sources,
        "gaps": gaps,
        "findings": findings,
        "blocking": [f for f in findings if f["severity"] == "blocking"],
        "needs_confirmation": [f for f in findings if f["severity"] == "confirmation"],
        "suggested_order": list(analysis.get("suggested_order") or []),
    }
    if not ready:
        view["retry_after_s"] = RETRY_AFTER_S
        view["note"] = (
            "Some sources are still being prepared by CellXplorer's own inspection; call again after "
            f"{RETRY_AFTER_S} seconds."
        )
    return view


def _gap_seconds(left: str | None, right: str | None) -> float | None:
    try:
        a = datetime.fromisoformat(str(left).replace("Z", "+00:00"))
        b = datetime.fromisoformat(str(right).replace("Z", "+00:00"))
        if a.tzinfo is None:
            a = a.replace(tzinfo=timezone.utc)
        if b.tzinfo is None:
            b = b.replace(tzinfo=timezone.utc)
        return round((b - a).total_seconds(), 1)
    except (TypeError, ValueError):
        return None


def _refusal_for_findings(
    view: dict, accepted: list[str], retry: str = "call check_continuation and retry", *, before_approval: bool = False
) -> str | None:
    """A plain reason when the chain may not go ahead with the findings accepted so far.

    Before an approval a chain that is not prepared yet is not a reason: nothing is prepared before the
    scientist agreed, so the handler decides afterwards.
    """
    if not view["ready"]:
        if before_approval:
            return None
        return f"Some sources are still being prepared; {retry} in {RETRY_AFTER_S} seconds."
    if view["blocking"]:
        return "The chain cannot be used: " + " ".join(f["message"] for f in view["blocking"])
    accepted_set = set(accepted)
    open_findings = [f for f in view["needs_confirmation"] if f["id"] not in accepted_set and f["code"] not in accepted_set]
    if open_findings:
        return (
            "These findings need the scientist's judgement; repeat the call with their codes in "
            "accept_findings once the scientist has seen them: "
            + " | ".join(f"{f['code']}: {f['message']}" for f in open_findings)
        )
    return None


def finding_token(finding: dict) -> str:
    """A finding as the card shows it: its ID together with a hash of its message."""
    digest = hashlib.sha256(str(finding.get("message") or "").encode("utf-8", "replace")).hexdigest()[:16]
    return f"{finding['id']}:{digest}"


def ensure_findings_were_shown(findings: list[dict]) -> None:
    """Refuse when a confirmation finding was not on the card the scientist answered (it appeared or changed since)."""
    shown = SHOWN_FINDING_IDS.get()
    if shown is None:
        return
    if any(f.get("severity") == "confirmation" and finding_token(f) not in shown for f in findings):
        raise ToolInputError(
            "The findings changed after the scientist saw them; check again with check_continuation and repeat the call."
        )


def await_ready(compute, is_ready, what: str = "the source files", db: Session | None = None):
    from . import mcp_tasks

    mcp_tasks.flush_writes()  # Spec 138.4 M5: current before a wait
    """``compute()`` until ``is_ready(result)``, up to ``PREPARE_WAIT_S``; for a handler, after the approval.

    Bounded too by the call's one deadline, which the approval wait shares. Cancelled with its call;
    reports progress when the client sent a progress token. The session is refreshed before every poll
    and at the end, so what the handler then decides on is not state read before the wait. A result that
    is still not ready is returned, and the caller refuses with "still being prepared".
    """
    call = mcp_calls.current()
    limit = PREPARE_WAIT_S if call is None else min(PREPARE_WAIT_S, call.deadline_left())
    deadline = time.monotonic() + limit
    while True:
        if db is not None:
            db.expire_all()
        result = compute()
        if is_ready(result) or time.monotonic() >= deadline:
            if db is not None:
                db.expire_all()
            return result
        if call is not None and call.cancelled:
            raise mcp_calls.CallCancelled()
        mcp_calls.progress(call, f"Preparing {what}")
        time.sleep(min(PREPARE_POLL_S, max(0.0, deadline - time.monotonic())))


def ensure_call_still_wanted() -> None:
    """Check only: a cancelled call or one past its deadline changes nothing. Touches no session state."""
    call = mcp_calls.current()
    if call is not None:
        call.check()
        if call.deadline_left() <= 0:
            raise ToolInputError(
                "This call ran past its time limit while it waited; nothing was changed. Check again and repeat the call."
            )


def ensure_still_wanted(db: Session) -> None:
    """Immediately before a change: the check above, and the session is refreshed."""
    ensure_call_still_wanted()
    db.expire_all()


# --------------------------------------------------- staged files in a chain


def failure_name(failure: dict) -> str:
    """A file that could not be read, named the way the assistant may see it."""
    access = mcp_access.current()
    real = str(failure.get("filename") or "file")
    shown = mcp_file_inspect.file_label(access, failure.get("path"), real) or real
    mcp_file_inspect.note_name(real, shown)
    mcp_file_inspect.note_path(failure.get("path"), shown)
    return shown


def _inspect_files(
    db: Session, items: list[str], read_mode: str, *, before_approval: bool = False
) -> tuple[list[str], dict[str, dict]]:
    paths = mcp_file_inspect.to_paths(db, items, before_approval=before_approval)
    # Spec 131 E: never download an online-only file without the scientist's say.
    mcp_file_inspect.refuse_online_only(db, paths, before_approval=before_approval, action="reading")
    previews, failures = mcp_file_inspect.inspect(db, paths, read_mode, memo_only=before_approval)
    if failures:
        first = next(iter(failures.values()))
        name = failure_name(first)
        raise ToolInputError(
            f"{name} could not be read: {clean_text(str(first['error']))}"
            + (f" (and {len(failures) - 1} more)" if len(failures) > 1 else "")
        )
    for path in paths:
        preview = previews.get(path)
        if preview is not None:
            mcp_file_inspect.note_name(
                preview.get("filename"),
                mcp_file_inspect.file_label(mcp_access.current(), path, preview.get("filename"), preview.get("ext")),
            )
    return paths, previews


def _staged_requests(paths: list[str], previews: dict[str, dict], read_mode: str) -> list:
    from ..routers import files

    requests = []
    for index, path in enumerate(paths, start=1):
        inspection = previews[path]["inspection"]
        requests.append(
            files.ContinuationInspectSourceRequest(
                staged_name=f"mcp-{index}",
                source_path=path,
                read_mode=read_mode,
                inspection=files.ImportIdentityReceipt(
                    hash=inspection["hash"], size=inspection["size"], mtime_ns=inspection["mtime_ns"]
                ),
            )
        )
    return requests


def _analyse_staged(db: Session, cell_id: int, requests: list) -> dict:
    from ..routers import files

    try:
        return files.inspect_cell_continuation_sources(cell_id, files.ContinuationInspectRequest(sources=requests), db)
    except HTTPException as error:
        raise ToolInputError(clean_text(_http_text(error))) from None


def analyse_files_in_suggested_order(
    db: Session, cell_id: int, items: list[str], read_mode: str, *, before_approval: bool = False
) -> tuple[dict, list]:
    """The chain of the cell plus the files in the order the app suggests, and the requests in that order."""
    paths, previews = _inspect_files(db, items, read_mode, before_approval=before_approval)
    requests = _staged_requests(paths, previews, read_mode)
    analysis = _analyse_staged(db, cell_id, requests)
    suggested = [key for key in analysis.get("suggested_order") or [] if key.startswith("mcp-")]
    by_key = {r.staged_name: r for r in requests}
    if analysis.get("inspection_complete") and suggested and suggested != [r.staged_name for r in requests] and len(
        suggested
    ) == len(requests):
        requests = [by_key[key] for key in suggested]
        analysis = _analyse_staged(db, cell_id, requests)
    return analysis, requests


# -------------------------------------------------------- check_continuation


class CheckContinuationInput(_Strict):
    cell_id: int | None = Field(
        None, ge=1,
        description="The cell the files or the other cell would continue. Leave it out to check files as a new chain, ordered as import_cells would.",
    )
    file_refs: list[str] | None = Field(None, max_length=200, description="Files from search_indexed_files.")
    paths: list[str] | None = Field(None, max_length=200, description="Absolute paths of source files.")
    from_cell_id: int | None = Field(None, ge=1, description="Another cell whose sources would move to the end of this cell.")
    read_mode: Literal["safe", "permissive"] = "safe"

    @model_validator(mode="after")
    def _one_kind(self):
        given = [bool(self.file_refs or self.paths), self.from_cell_id is not None]
        if sum(given) != 1:
            raise ValueError("Give either file_refs/paths or from_cell_id, not both and not neither.")
        if self.cell_id is None and self.from_cell_id is not None:
            raise ValueError("from_cell_id needs the cell_id it would continue.")
        return self


def _check_continuation(db: Session, args: CheckContinuationInput) -> dict:
    access = mcp_access.current()
    if args.cell_id is None:
        from . import mcp_import_tools

        return mcp_import_tools.check_new_chain(db, [*(args.file_refs or []), *(args.paths or [])], args.read_mode)
    cell = db.get(Cell, args.cell_id)
    if cell is None:
        raise ToolInputError(f"No cell with ID {args.cell_id}.")
    if args.from_cell_id is not None:
        try:
            checked = cell_merge.preview(db, args.cell_id, args.from_cell_id)
        except cell_merge.MergeError as error:
            raise ToolInputError(clean_text(error.message)) from None
        view = chain_view(checked["inspection"], access)
        shown, hidden = visible_uses(checked["uses"], access)
        view.update(
            summary=f"Checked cell {args.from_cell_id} as a continuation of cell {args.cell_id}.",
            used_by=shown,
            other_uses_not_visible=hidden,
            can_merge=checked["can_merge"],
            merge_blockers=_merge_blockers(checked, shown, hidden),
        )
        view.update(folder_removal(checked["removed_from_folders"], access))
        if NOTES_SENTENCES.get((checked.get("notes") or {}).get("kind")):
            view["notes_note"] = NOTES_SENTENCES[checked["notes"]["kind"]]
        if checked.get("status_change"):
            view["status_change"] = checked["status_change"]
        if checked.get("entries_not_kept"):
            view["entries_not_kept"] = len(checked["entries_not_kept"])
            view["entries_note"] = (
                f"{len(checked['entries_not_kept'])} metadata entr"
                + ("y" if len(checked["entries_not_kept"]) == 1 else "ies")
                + " of the cell to merge differ from this cell's and are not kept after a merge (information only)."
            )
        return view
    analysis, _requests = analyse_files_in_suggested_order(
        db, args.cell_id, [*(args.file_refs or []), *(args.paths or [])], args.read_mode
    )
    view = chain_view(analysis, access, staged_paths(_requests))
    view["summary"] = (
        f"Checked {len(_requests)} file(s) as a continuation of cell {args.cell_id}: "
        + ("ready." if view["ready"] else "still being prepared.")
    )
    view["can_attach"] = view["ready"] and not view["blocking"]
    return view


# -------------------------------------------------------- attach_continuation


class AttachContinuationInput(_Strict):
    cell_id: int = Field(ge=1)
    files: list[str] = Field(min_length=1, max_length=MAX_ATTACH_FILES, description="file_ref values or absolute paths.")
    read_mode: Literal["safe", "permissive"] = "safe"
    accept_findings: list[str] = Field(
        default_factory=list, max_length=50, description="Codes (or ids) of confirmation findings the scientist accepted; at most 50, split larger calls."
    )


def _precheck_attach(db: Session, args: AttachContinuationInput) -> None:
    """Before approval: arguments, local-file existence and, when check_continuation already read the
    files, the chain findings. Nothing is hashed, parsed or prepared here."""
    if db.get(Cell, args.cell_id) is None:
        raise ToolInputError(f"No cell with ID {args.cell_id}.")
    paths = mcp_file_inspect.to_paths(db, args.files, before_approval=True)
    if not mcp_file_inspect.memoised(paths, args.read_mode):
        if args.accept_findings:  # the scientist could not be shown what is being accepted
            raise ToolInputError(mcp_tools_no_findings())
        return  # the handler reads them after the scientist agreed; check_continuation first avoids this
    analysis, _requests = analyse_files_in_suggested_order(db, args.cell_id, args.files, args.read_mode, before_approval=True)
    reason = _refusal_for_findings(
        chain_view(analysis, mcp_access.current(), staged_paths(_requests)), args.accept_findings, before_approval=True
    )
    if reason:
        raise ToolInputError(reason)


def mcp_tools_no_findings() -> str:
    from .mcp_tools import NO_FINDINGS_TO_SHOW

    return NO_FINDINGS_TO_SHOW


def _attach_findings(db: Session, args: AttachContinuationInput) -> list[dict] | None:
    """The chain findings as the card shows them; ``None`` when the files have not been read yet."""
    try:
        paths = mcp_file_inspect.to_paths(db, args.files, before_approval=True)
        if not mcp_file_inspect.memoised(paths, args.read_mode):
            return None
        analysis, _ = analyse_files_in_suggested_order(db, args.cell_id, args.files, args.read_mode, before_approval=True)
    except ToolInputError:
        return None
    return list(analysis.get("findings") or [])


def _attach_continuation(db: Session, args: AttachContinuationInput) -> dict:
    from ..routers import files

    cell = db.get(Cell, args.cell_id)
    if cell is None:
        raise ToolInputError(f"No cell with ID {args.cell_id}.")
    analysis, requests = await_ready(
        lambda: analyse_files_in_suggested_order(db, args.cell_id, args.files, args.read_mode),
        lambda result: bool(result[0].get("inspection_complete")),
        db=db,
    )
    ensure_findings_were_shown(list(analysis.get("findings") or []))
    reason = _refusal_for_findings(chain_view(analysis, mcp_access.current(), staged_paths(requests)), args.accept_findings)
    if reason:
        raise ToolInputError(reason)
    ensure_still_wanted(db)
    name = cell.name
    # The app's attach re-reads and hashes the files before it commits: stop there for a call that is late.
    token = files.ATTACH_BEFORE_COMMIT.set(ensure_call_still_wanted)  # check only: the attach transaction has unflushed writes
    try:
        result = files.attach_cell_continuations(args.cell_id, files.AttachContinuationsRequest(sources=requests), db)
    except HTTPException as error:
        db.rollback()
        raise ToolInputError(clean_text(_http_text(error))) from None
    finally:
        files.ATTACH_BEFORE_COMMIT.reset(token)
    log_ai(
        db,
        "ai_attach_continuation",
        f"An AI client attached {len(requests)} file(s) to cell '{name}'.",
        category="source",
        entity_type="cell",
        entity_id=args.cell_id,
        files=len(requests),
    )
    access = mcp_access.current()
    return {
        "summary": f"Attached {len(requests)} file(s) to cell '{name}'; CellXplorer is preparing their data.",
        "cell_id": args.cell_id,
        "cell_name": name,
        "attached": len(requests),
        "sources": [
            {"position": i, "source_id": s.get("file_id"), "filename": access.source_name(i, s.get("filename"), None)}
            for i, s in enumerate(result.get("sources") or [], start=1)
        ],
        "accepted_findings": list(args.accept_findings),
        "invalidated_analyses": len(result.get("invalidated_analysis_ids") or []),
    }


# --------------------------------------------------- merge_continuation_cell


class MergeContinuationInput(_Strict):
    cell_id: int = Field(ge=1, description="The cell that keeps its identity and gets the sources.")
    from_cell_id: int = Field(ge=1, description="The cell whose sources move to the end; it is removed afterwards.")
    accept_findings: list[str] = Field(default_factory=list, max_length=50)

    @model_validator(mode="after")
    def _distinct(self):
        if self.cell_id == self.from_cell_id:
            raise ValueError("A cell cannot be merged into itself.")
        return self


def visible_uses(uses: list[dict], access: "mcp_access.Access") -> tuple[list[dict], int]:
    """The uses the assistant may name, and how many others it cannot see (out of its reach)."""
    shown: list[dict] = []
    hidden = 0
    for use in uses:
        kind = use["kind"]
        reachable = (
            access.analysis_ok(use["id"]) if kind == "analysis"
            else access.group_ok(use["id"]) if kind == "replicate_group"
            else access.folder_ok(use["id"]) if kind == "folder"
            # Only the calling client's own task, and only when its samples are within reach.
            else bool(use.get("owned")) and all(access.sample_ok(s["kind"], s["id"]) for s in use.get("samples") or [])
            if kind == "ai_task"
            else True
        )
        if not reachable:
            hidden += 1
            continue
        item = {k: v for k, v in use.items() if k not in ("detail", "name", "samples", "owned")}
        if "name" in use:
            if kind == "folder":
                item["name"] = use["name"]  # folders keep their names, as in every other folder tool
            elif kind == "ai_task":
                item["name"] = use["name"]  # the client's own task
            else:
                item["name"] = access.display("analysis" if kind == "analysis" else "group", use["id"], use["name"])
        item["text"] = cell_merge.describe_use({**use, "name": item.get("name", use.get("name"))})
        shown.append(item)
    return shown, hidden


def folder_removal(folders: list[dict], access: "mcp_access.Access") -> dict:
    """The folders the merged-in cell would be removed from: those in reach by name, the others only counted."""
    named = [clean_text(f["name"]) for f in folders if access.folder_ok(f["id"])]
    hidden = len(folders) - len(named)
    if not named and not hidden:
        return {}
    text = ", ".join(named) + (f"{' and ' if named else ''}{hidden} folder{'s' if hidden != 1 else ''} the assistant cannot see" if hidden else "")
    return {"removed_from_folders": named, "other_folders_not_visible": hidden, "folders_note": f"The merged-in cell is removed from folders: {text}."}


def _uses_sentence(shown: list[dict], hidden: int) -> str:
    parts = [u["text"] for u in shown]
    if hidden:
        parts.append(f"{hidden} other use{'s' if hidden != 1 else ''} the assistant cannot see")
    return ", ".join(parts)


def _merge_blockers(checked: dict, shown: list[dict], hidden: int) -> list[str]:
    reasons = [
        clean_text(r)
        for r in checked["reasons"]
        if not r.startswith(f"Cell '{checked['other']['name']}' is still used by")
    ]
    if shown or hidden:
        reasons.append(f"The cell to merge is still used by: {_uses_sentence(shown, hidden)}.")
    return reasons


def _merge_refusal(db: Session, args: MergeContinuationInput, *, before_approval: bool = False) -> dict:
    access = mcp_access.current()
    try:
        if before_approval:
            checked = cell_merge.preview(db, args.cell_id, args.from_cell_id)
        else:
            checked = await_ready(
                lambda: cell_merge.preview(db, args.cell_id, args.from_cell_id),
                lambda result: bool(result["inspection_complete"]),
                db=db,
            )
    except cell_merge.MergeError as error:
        raise ToolInputError(clean_text(error.message)) from None
    if checked["uses"]:
        shown, hidden = visible_uses(checked["uses"], access)
        raise ToolInputError(
            clean_text(
                f"Cell '{access.display('cell', args.from_cell_id, checked['other']['name'])}' cannot be merged because it "
                f"is still used by: {_uses_sentence(shown, hidden)}. The scientist can remove it from these in CellXplorer first."
            ),
            {"used_by": shown, "other_uses_not_visible": hidden},
        )
    if any(r for r in checked["reasons"] if "archived" in r):
        raise ToolInputError(clean_text(" ".join(checked["reasons"])))
    reason = _refusal_for_findings(
        chain_view(checked["inspection"], access), args.accept_findings, before_approval=before_approval
    )
    if reason:
        raise ToolInputError(clean_text(reason))
    return checked


def _precheck_merge(db: Session, args: MergeContinuationInput) -> None:
    _merge_refusal(db, args, before_approval=True)


def _merge_findings(db: Session, args: MergeContinuationInput) -> list[dict] | None:
    try:
        return list(cell_merge.preview(db, args.cell_id, args.from_cell_id)["confirmation_findings"])
    except cell_merge.MergeError:
        return None


def _merge_continuation_cell(db: Session, args: MergeContinuationInput) -> dict:
    from . import mcp_tasks

    checked = _merge_refusal(db, args)
    ensure_findings_were_shown(list(checked["confirmation_findings"]))
    ensure_still_wanted(db)
    try:
        result = cell_merge.merge(
            db,
            args.cell_id,
            args.from_cell_id,
            args.accept_findings,
            actor={"client": mcp_tasks.CURRENT_CLIENT.get(), "session": mcp_tasks.CURRENT_SESSION.get(), "via": "ai"},
        )
    except cell_merge.MergeError as error:
        db.rollback()
        # Something changed since the check above: say it the way the check does (labels, counted uses).
        _merge_refusal(db, args)
        raise ToolInputError("The merge could not go ahead because something changed meanwhile; check again.") from None
    access = mcp_access.current()
    return {
        "summary": (
            f"Moved {len(result['moved_source_ids'])} source file(s) of cell '{result['removed_cell']['name']}' to the end "
            f"of cell '{result['cell']['name']}' and removed the now empty cell. Parsed data was kept."
        ),
        "cell_id": result["cell"]["id"],
        "cell_name": result["cell"]["name"],
        "removed_cell": result["removed_cell"],
        "moved_source_ids": result["moved_source_ids"],
        "entries_not_kept": result.get("entries_not_kept", 0),
        **folder_removal(result.get("removed_from_folders") or [], access),
        **(
            {"notes_note": NOTES_SENTENCES[(result.get("notes") or {}).get("kind")]}
            if NOTES_SENTENCES.get((result.get("notes") or {}).get("kind"))
            else {}
        ),
        **({"note": result["note"]} if result.get("note") else {}),
        "sources": [
            {"position": i, "source_id": s["file_id"], "filename": access.source_name(i, s.get("filename"), None)}
            for i, s in enumerate(result["sources"], start=1)
        ],
        "accepted_findings": list(args.accept_findings),
    }


# ------------------------------------------------------------ reorder_sources


class ReorderSourcesInput(_Strict):
    cell_id: int = Field(ge=1)
    source_ids: list[int] = Field(min_length=2, max_length=500, description="Every source_id of the cell exactly once, in the new order.")
    accept_findings: list[str] = Field(default_factory=list, max_length=50)


def _precheck_reorder(db: Session, args: ReorderSourcesInput) -> None:
    _reorder_check(db, args, before_approval=True)


def _reorder_check(db: Session, args: ReorderSourcesInput, *, before_approval: bool = False) -> list[dict]:
    """Refuse an order that cannot go ahead; returns the chain's findings (for what the card shows)."""
    from ..routers import files
    from . import analysis_usage, continuations

    cell, test = _load(db, args.cell_id)
    current = analysis_usage.ordered_test_file_ids(test)
    try:
        continuations.validate_exact_file_id_permutation(current, args.source_ids)
    except continuations.ContinuationValidationError as error:
        raise ToolInputError(
            str(error.payload.get("message") or "Give every source_id of the cell exactly once.")
            + f" The cell's source_ids in their current order are {current}."
        ) from None
    if list(args.source_ids) == current:
        return []
    if before_approval:
        analysis = files._inspect_existing_order(db, test, list(args.source_ids))
    else:
        analysis = await_ready(
            lambda: files._inspect_existing_order(db, test, list(args.source_ids)),
            lambda result: bool(result.get("inspection_complete")),
            db=db,
        )
    reason = _refusal_for_findings(chain_view(analysis, mcp_access.current()), args.accept_findings, before_approval=before_approval)
    if reason:
        raise ToolInputError(clean_text(reason))
    return list(analysis.get("findings") or [])


def _reorder_findings(db: Session, args: ReorderSourcesInput) -> list[dict] | None:
    from ..routers import files

    try:
        _cell, test = _load(db, args.cell_id)
        return list(files._inspect_existing_order(db, test, list(args.source_ids)).get("findings") or [])
    except Exception:
        return None


def _load(db: Session, cell_id: int):
    from ..routers import files

    try:
        return files._load_cell_single_test_or_404(db, cell_id)
    except HTTPException as error:
        raise ToolInputError(_http_text(error)) from None


def _reorder_sources(db: Session, args: ReorderSourcesInput) -> dict:
    from ..routers import files

    ensure_findings_were_shown(_reorder_check(db, args))
    ensure_still_wanted(db)
    cell, test = _load(db, args.cell_id)
    name = cell.name
    try:
        result = files.reorder_cell_sources(args.cell_id, files.ReorderRequest(file_ids=list(args.source_ids)), db)
    except HTTPException as error:
        db.rollback()
        raise ToolInputError(clean_text(_http_text(error))) from None
    log_ai(
        db,
        "ai_reorder_sources",
        f"An AI client reordered the sources of cell '{name}'.",
        category="source",
        entity_type="cell",
        entity_id=args.cell_id,
        source_ids=list(args.source_ids),
    )
    access = mcp_access.current()
    return {
        "summary": f"Reordered the sources of cell '{name}'.",
        "cell_id": args.cell_id,
        "cell_name": name,
        "sources": [
            {"position": i, "source_id": s["file_id"], "filename": access.source_name(i, s.get("filename"), None)}
            for i, s in enumerate(result.get("sources") or [], start=1)
        ],
    }


# ------------------------------------------------------------------ registry


def _real_path(item: str) -> str:
    """The real path of a file_ref or path argument, for the scientist's approval card only."""
    text = str(item).strip()
    try:
        return str(mcp_file_inspect.resolve_ref(text)) if mcp_file_inspect.REF_PATTERN.match(text) else text
    except ToolInputError:
        return "(a file the assistant named by an expired reference)"


def file_label(item: str) -> str:
    """A file's name for the AI client's question (Spec 126.20): the base name the assistant already
    sees as the file's label, never the folder path."""
    path = _real_path(item)
    if path.startswith("("):
        return path
    return ntpath.basename(path.replace("/", "\\")) or "file"


def _describe_attach(args: AttachContinuationInput) -> str:
    return (
        f"Attach {len(args.files)} file(s) as continuation of cell {args.cell_id}; "
        f"findings accepted: {', '.join(args.accept_findings) or 'none'}"
    )


def accepted_lines(findings: list[dict] | None, accepted: list[str]) -> list[str]:
    """The card lines for findings the assistant says the scientist accepted: each one's real message.

    ``findings`` are the current confirmation findings (``None`` when they could not be worked out
    without reading files); an accepted code without a current finding is listed as it is.
    """
    if not accepted:
        return []
    lines = ["Findings the assistant accepts on your behalf:"]
    covered: set[str] = set()
    for finding in findings or []:
        if finding.get("severity", "confirmation") != "confirmation":
            continue
        if finding["id"] in accepted or finding["code"] in accepted:
            covered.update({finding["id"], finding["code"]})
            lines.append(f"  - {finding['message']}")
    for item in accepted:
        if item not in covered:
            lines.append(
                f"  - {item} (no current finding with this code)" if findings is not None
                else f"  - {item} (the files have not been read yet, so the finding's text is not known)"
            )
    return lines


def _detail_attach(db: Session, args: AttachContinuationInput) -> list[str]:
    cell = db.get(Cell, args.cell_id)
    lines = [f"Cell: {cell.name if cell else '?'} (ID {args.cell_id})"]
    lines += [f"Attach: {_real_path(item)}" for item in args.files]
    return lines


def _client_attach(db: Session, args: AttachContinuationInput) -> list[str]:
    cell = db.get(Cell, args.cell_id)
    lines = [f"Cell: {cell.name if cell else '?'} (ID {args.cell_id})"]
    lines += [f"Attach: {file_label(item)}" for item in args.files]
    lines.append("The source files stay where they are.")
    return lines


def _describe_check(args: CheckContinuationInput) -> str:
    return f"Check whether files or another cell continue cell {args.cell_id}; nothing is changed"


def _describe_merge(args: MergeContinuationInput) -> str:
    return (
        f"Move all source files of cell {args.from_cell_id} to the end of cell {args.cell_id}, then remove cell "
        f"{args.from_cell_id}, which will be empty (nothing that holds data uses it; any plain folder reference to it is removed with it; its name stays in the activity log). Parsed data is kept"
    )


# What the assistant is told about the merged-in cell's notes (Spec 126.17 Amendment 1): never the
# text, whatever the notes tick says, and no cell names.
NOTES_SENTENCES = {
    "remarks": "The merged-in cell's notes are its file's Remarks; they stay with the file, as after a continuation attach.",
    "appended": "The merged-in cell has notes of the scientist's own; they are added to the end of the kept cell's notes.",
}


def _detail_merge(db: Session, args: MergeContinuationInput) -> list[str]:
    cell, other = db.get(Cell, args.cell_id), db.get(Cell, args.from_cell_id)
    lines = [
        f"Keeps its identity: {cell.name if cell else '?'} (ID {args.cell_id})",
        f"Removed afterwards (empty): {other.name if other else '?'} (ID {args.from_cell_id})",
    ]
    if other is not None:
        test = db.query(Test).filter(Test.cell_id == other.id).first()
        if test is not None:
            for link in sorted(test.file_links, key=lambda link: link.position):
                lines.append(f"Moves: {link.file.path}")
        folders = cell_merge.folders_of(db, other)
        if folders:
            lines.append("Removed from folders: " + ", ".join(f["name"] for f in folders))
        if cell is not None and test is not None:
            notes = cell_merge.notes_outcome(cell, other, [link.file for link in test.file_links])
            if notes["kind"] == "remarks":
                lines.append("Notes: they are the file's Remarks and stay with the file")
            elif notes["kind"] == "appended":
                lines.append(f"Notes added to the kept cell's notes: {notes['preview']}")
    return lines


def _client_merge(db: Session, args: MergeContinuationInput) -> list[str]:
    """The merge for the client's question: cells and file names, never folder names or note text."""
    cell, other = db.get(Cell, args.cell_id), db.get(Cell, args.from_cell_id)
    lines = [
        f"Keeps its identity: {cell.name if cell else '?'} (ID {args.cell_id})",
        f"Removed afterwards (empty): {other.name if other else '?'} (ID {args.from_cell_id})",
    ]
    if other is not None:
        test = db.query(Test).filter(Test.cell_id == other.id).first()
        if test is not None:
            for link in sorted(test.file_links, key=lambda link: link.position):
                lines.append(f"Moves: {file_label(link.file.path)}")
        folders = cell_merge.folders_of(db, other)
        if folders:
            lines.append(f"Its reference in {len(folders)} folder(s) is removed with it")
        if cell is not None and test is not None:
            notes = cell_merge.notes_outcome(cell, other, [link.file for link in test.file_links])
            if notes["kind"] == "remarks":
                lines.append("Notes: they are the file's Remarks and stay with the file")
            elif notes["kind"] == "appended":
                lines.append("Notes: its own notes are added to the end of the kept cell's notes")
    return lines


def _describe_reorder(args: ReorderSourcesInput) -> str:
    return f"Reorder the {len(args.source_ids)} source files of cell {args.cell_id}"


def _detail_reorder(db: Session, args: ReorderSourcesInput) -> list[str]:
    cell = db.get(Cell, args.cell_id)
    lines = [f"Cell: {cell.name if cell else '?'} (ID {args.cell_id})", "New order:"]
    for number, source_id in enumerate(args.source_ids, start=1):
        source = db.get(SourceFile, source_id)
        lines.append(f"{number}. {source.path if source else f'source {source_id}'}")
    return lines


def _client_reorder(db: Session, args: ReorderSourcesInput) -> list[str]:
    cell = db.get(Cell, args.cell_id)
    lines = [f"Cell: {cell.name if cell else '?'} (ID {args.cell_id})", "New order:"]
    for number, source_id in enumerate(args.source_ids, start=1):
        source = db.get(SourceFile, source_id)
        lines.append(f"{number}. {file_label(source.path) if source else f'source {source_id}'}")
    return lines


SOURCE_TOOLS: list[dict[str, Any]] = [
    {
        "name": "list_sources",
        "category": "read",
        "read_only": True,
        "description": (
            "List the source files of many cells at once (cell_ids up to 500, or all true, paged up to 500 rows): "
            "position, source_id, file name, format, size, modified time, first and last point times (from the "
            "prepared raw data; null with times 'not prepared' when it has not been built and nothing is built "
            "here) and cycle count. File paths and sha256 checksums are included only when the scientist ticked "
            "'File paths and checksums' in Settings → AI connection."
        ),
        "input_model": ListSourcesInput,
        "handler": _list_sources,
    },
    {
        "name": "check_continuation",
        "category": "work",
        "read_only": False,
        "describe": _describe_check,
        "description": (
            "Check whether files (file_refs from search_indexed_files, or absolute paths) or another cell "
            "(from_cell_id) continue a cell (cell_id): suggested order, first and last point of each source, the gap "
            "between them and findings with severity blocking or confirmation. Without cell_id the files are checked "
            "as one new chain, ordered as import_cells would order them: call that before importing several files as "
            "one cell. Changes no cell; it starts preparing the sources the way the import dialog does. If a source "
            "still needs preparing it answers ready false with retry_after_s instead of waiting: call again."
        ),
        "input_model": CheckContinuationInput,
        "handler": _check_continuation,
    },
    {
        "name": "attach_continuation",
        "category": "change",
        "read_only": False,
        "describe": _describe_attach,
        "details": _detail_attach,
        "client_details": _client_attach,
        "precheck": _precheck_attach,
        "findings": _attach_findings,
        "description": (
            "Append source files that are in no cell yet to a cell, after the continuation check (the same one as "
            "check_continuation: call that first, so refusals come before the scientist is asked). Blocking findings refuse; confirmation findings need their codes in accept_findings "
            "once the scientist has seen them. The source files stay where they are."
        ),
        "input_model": AttachContinuationInput,
        "handler": _attach_continuation,
    },
    {
        "name": "merge_continuation_cell",
        "category": "change",
        "read_only": False,
        "describe": _describe_merge,
        "details": _detail_merge,
        "client_details": _client_merge,
        "precheck": _precheck_merge,
        "findings": _merge_findings,
        "destructive": True,
        "description": (
            "Move every source file of cell from_cell_id to the end of cell cell_id's chain (parsed data and checksums "
            "are kept, nothing is parsed again), then remove the now empty from_cell_id: for a continuation that was "
            "imported as its own cell. Refused, with a list of what uses it, when from_cell_id is in an analysis, a "
            "replicate group, tracks a folder or has tags or user metadata (a plain folder reference does not block: "
            "it is removed with the cell and the result names those folders; its notes do not block either: notes_note "
            "says whether they are its file's Remarks or are added to the kept cell's notes). Blocking findings refuse; confirmation "
            "findings need accept_findings. This is the one removal the assistant can cause: an empty cell shell."
        ),
        "input_model": MergeContinuationInput,
        "handler": _merge_continuation_cell,
    },
    {
        "name": "reorder_sources",
        "category": "change",
        "read_only": False,
        "describe": _describe_reorder,
        "details": _detail_reorder,
        "client_details": _client_reorder,
        "precheck": _precheck_reorder,
        "findings": _reorder_findings,
        "description": (
            "Reorder a cell's source files: source_ids is every source_id of the cell exactly once (from "
            "list_sources or inspect_sample) in the new order. The continuation check runs on the new order."
        ),
        "input_model": ReorderSourcesInput,
        "handler": _reorder_sources,
    },
]
