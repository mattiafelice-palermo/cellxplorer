#!/usr/bin/env python3
"""Decide whether a push to ``main`` changed only documentation since the last green preflight.

Spec 134 Part I. A push whose changes since the newest green canonical preflight
on an ancestor are documentation only records a quick pass instead of running
the suite again. The release reuse resolver (``resolve_preflight_reuse.py``)
accepts the same distance between a green run and the tag.

Documentation is any Markdown file, and images under ``docs/``, except the
files a test or a tested script reads (``TEST_READ_DOCS``). Everything else,
code under ``docs/`` included, needs a full run. When anything is uncertain —
no green run, a base that is not an ancestor, a comparison GitHub truncated,
an API error — the answer is "run the suite".
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Callable, Iterable, Mapping
from pathlib import Path, PurePosixPath
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

from resolve_preflight_reuse import (  # noqa: E402
    DEFAULT_JOB_NAME,
    DEFAULT_WORKFLOW_NAME,
    DEFAULT_WORKFLOW_PATH,
    PreflightResolutionError,
    classify_completed_run,
    github_api,
    write_outputs,
)

ApiCall = Callable[[str], Any]

DOCS_IMAGE_SUFFIXES = frozenset({".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp"})
# Markdown that a test or a script under test reads. A change to one of these
# can fail the suite, so it is not "documentation only". test_docs_only_changes
# keeps this list complete.
TEST_READ_DOCS = frozenset(
    {
        "docs/mcp-question-set.md",
        "docs/specs/assets/051-biologic-mpr-column-registry.md",
    }
)
# GitHub's compare endpoint lists at most this many files; a full page may be truncated.
COMPARE_FILE_LIMIT = 300


def is_docs_path(path: str) -> bool:
    """True when changing ``path`` cannot change what the suite tests."""
    posix = str(path).replace("\\", "/").lstrip("./")
    if posix in TEST_READ_DOCS:
        return False
    suffix = PurePosixPath(posix).suffix.lower()
    if suffix == ".md":
        return True
    return posix.startswith("docs/") and suffix in DOCS_IMAGE_SUFFIXES


def docs_only(paths: Iterable[str]) -> bool:
    """True for a non-empty change made only of documentation."""
    paths = list(paths)
    return bool(paths) and all(is_docs_path(path) for path in paths)


def compare(api_call: ApiCall, repository: str, base: str, head: str) -> tuple[str, list[str] | None]:
    """GitHub's comparison of two commits: its status and changed paths (None if truncated)."""
    payload = api_call(f"repos/{repository}/compare/{base}...{head}")
    if not isinstance(payload, Mapping):
        raise PreflightResolutionError("GitHub returned an invalid comparison payload.")
    status = str(payload.get("status") or "")
    files = payload.get("files")
    if not isinstance(files, list) or len(files) >= COMPARE_FILE_LIMIT:
        return status, None
    paths: list[str] = []
    for item in files:
        if not isinstance(item, Mapping) or not item.get("filename"):
            return status, None
        paths.append(str(item["filename"]))
        if item.get("previous_filename"):
            paths.append(str(item["previous_filename"]))
    return status, paths


def green_main_runs(
    api_call: ApiCall,
    repository: str,
    *,
    workflow_path: str = DEFAULT_WORKFLOW_PATH,
    workflow_name: str = DEFAULT_WORKFLOW_NAME,
    exclude_run: int | None = None,
    limit: int = 30,
) -> list[Mapping[str, Any]]:
    """Completed main-push preflight runs, newest first (not yet checked for a green job)."""
    workflow_file = workflow_path.rsplit("/", 1)[-1]
    payload = api_call(
        f"repos/{repository}/actions/workflows/{workflow_file}/runs"
        f"?branch=main&event=push&status=completed&per_page={limit}"
    )
    rows = payload.get("workflow_runs") if isinstance(payload, Mapping) else None
    if not isinstance(rows, list):
        raise PreflightResolutionError("GitHub workflow-runs payload has no run list.")
    runs = [
        row
        for row in rows
        if isinstance(row, Mapping)
        and row.get("path") == workflow_path
        and row.get("name") == workflow_name
        and row.get("event") == "push"
        and row.get("head_branch") == "main"
        and row.get("id") != exclude_run
        and isinstance(row.get("head_sha"), str)
    ]
    return sorted(runs, key=lambda row: (str(row.get("created_at", "")), int(row.get("id") or 0)), reverse=True)


def docs_only_since_green(
    *,
    repository: str,
    sha: str,
    api_call: ApiCall,
    job_name: str = DEFAULT_JOB_NAME,
    exclude_run: int | None = None,
    max_candidates: int = 10,
) -> tuple[bool, str, int | None]:
    """Whether ``sha`` differs from the newest green ancestor run only in documentation.

    Returns ``(docs_only, reason, green run id)``. Only the newest green run on
    an ancestor is considered: an older one would hide a later failure.
    """
    checked = 0
    for run in green_main_runs(api_call, repository, exclude_run=exclude_run):
        if checked >= max_candidates:
            break
        checked += 1
        run_id = int(run["id"])
        jobs = api_call(f"repos/{repository}/actions/runs/{run_id}/jobs?per_page=100")
        outcome, _reason = classify_completed_run(run, jobs, job_name=job_name)
        if outcome != "success":
            if outcome == "failure":
                status, _paths = compare(api_call, repository, str(run["head_sha"]), sha)
                if status in {"ahead", "identical"}:
                    return False, f"run {run_id} on an ancestor failed", None
            continue
        base = str(run["head_sha"])
        status, paths = compare(api_call, repository, base, sha)
        if status not in {"ahead", "identical"}:
            continue  # not an ancestor of this commit (another branch line)
        if paths is None:
            return False, f"the comparison with run {run_id} is too large to check", None
        if status == "identical" or not paths:
            return True, f"run {run_id} tested this exact tree", run_id
        if docs_only(paths):
            return True, f"only documentation changed since run {run_id} ({len(paths)} files)", run_id
        return False, f"code changed since run {run_id}", None
    return False, "no green preflight on an ancestor was found", None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repository", required=True)
    parser.add_argument("--sha", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--run-id", type=int, default=None, help="This run, never its own base.")
    parser.add_argument("--job-name", default=DEFAULT_JOB_NAME)
    args = parser.parse_args(argv)
    try:
        result, reason, run_id = docs_only_since_green(
            repository=args.repository,
            sha=args.sha,
            api_call=lambda endpoint: github_api(args.repository, endpoint),
            job_name=args.job_name,
            exclude_run=args.run_id,
        )
    except (PreflightResolutionError, ValueError, KeyError, TypeError) as error:
        result, reason, run_id = False, f"could not check ({error})", None
    write_outputs(
        args.output,
        {"docs_only": "true" if result else "false", "green_run_id": str(run_id or ""), "reason": reason},
    )
    print(f"Docs-only since the last green preflight: {result} ({reason})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
