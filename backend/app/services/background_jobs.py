from __future__ import annotations

import threading
import time
from copy import deepcopy
from datetime import datetime, timezone

_lock = threading.Lock()
_jobs: dict[int, dict] = {}
_next_id = 1
_cancelled_tokens: set[str] = set()
_cancelled_job_ids: set[int] = set()
# Spec 138.5 U4: each job's items by id (the first item with that id, as the
# linear scans found), so per-item progress does not walk every item.
_item_index: dict[int, dict[str, dict]] = {}


def _index_items(job_id: int, items: list[dict]) -> None:
    index = _item_index.setdefault(job_id, {})
    for item in items:
        index.setdefault(item["id"], item)

# Large imports start CPU-heavy cache workers only after the committed Cell rows
# have had time to reach the detached frontend. The registration job is already
# durable before the import_cache job is created, so this is a UI handoff gate,
# not part of the database transaction or scientific calculation.
LARGE_IMPORT_CACHE_THRESHOLD = 25
LARGE_IMPORT_CACHE_HANDOFF_SECONDS = 3.0


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _create_job_locked(
    *,
    kind: str,
    title: str,
    description: str,
    total: int,
    items: list[dict] | None = None,
    token: str | None = None,
    fingerprint: str | None = None,
) -> int:
    global _next_id
    job_id = _next_id
    _next_id += 1
    pre_cancelled = bool(token and token in _cancelled_tokens)
    _jobs[job_id] = {
        "id": job_id,
        "kind": kind,
        "token": token,
        "payload_fingerprint": fingerprint,
        "title": title,
        "description": description,
        "status": "cancelled" if pre_cancelled else "running",
        # Import registration and cache preparation are separate lifecycles.
        # Keep an explicit commit marker so the UI can detach as soon as the
        # relational transaction is durable, even while status/progress for a
        # longer handoff is still being observed.
        "registration_committed": False,
        "cache_handoff_complete": False if kind == "import_register" else None,
        "cache_job_id": None,
        "total": max(0, int(total)),
        "completed": 0,
        "counters": {},
        "items": [
            {
                "id": str(item["id"]),
                "label": str(item["label"]),
                "status": item.get("status", "queued"),
                "detail": item.get("detail"),
                "error": item.get("error"),
            }
            for item in (items or [])
        ],
        "error": None,
        "started_at": _now(),
        "completed_at": _now() if pre_cancelled else None,
    }
    _item_index.pop(job_id, None)
    _index_items(job_id, _jobs[job_id]["items"])
    if pre_cancelled:
        _cancelled_job_ids.add(job_id)
    for old_id in sorted(_jobs)[:-30]:
        _jobs.pop(old_id, None)
        _item_index.pop(old_id, None)
        _cancelled_job_ids.discard(old_id)
    return job_id


def create_job(
    *,
    kind: str,
    title: str,
    description: str,
    total: int,
    items: list[dict] | None = None,
    token: str | None = None,
    fingerprint: str | None = None,
) -> int:
    job_id, created = create_or_get_job(
        kind=kind,
        title=title,
        description=description,
        total=total,
        items=items,
        token=token,
        fingerprint=fingerprint,
    )
    if created and kind == "import_cache" and total > LARGE_IMPORT_CACHE_THRESHOLD:
        update_job(
            job_id,
            phase="queued",
            phase_current=0,
            phase_total=max(0, int(total)),
            phase_detail="Committed Cells are becoming visible before scientific preparation starts",
            description="Queued after Cell registration",
        )
        time.sleep(LARGE_IMPORT_CACHE_HANDOFF_SECONDS)
    return job_id


def create_or_get_job(
    *,
    kind: str,
    title: str,
    description: str,
    total: int,
    items: list[dict] | None = None,
    token: str | None = None,
    fingerprint: str | None = None,
) -> tuple[int, bool]:
    """Atomically claim a client token, returning ``(job_id, created)``."""
    with _lock:
        if token:
            for existing in reversed(_jobs.values()):
                if existing.get("token") == token:
                    return int(existing["id"]), False
        return _create_job_locked(
            kind=kind,
            title=title,
            description=description,
            total=total,
            items=items,
            token=token,
            fingerprint=fingerprint,
        ), True


def find_by_token(token: str) -> dict | None:
    """Look up a job a client asked for before the server had created it.

    Compute endpoints only open a job when the cache misses, so the client
    cannot be handed an id up front. It generates a token instead and polls
    for it; until real work starts there is simply nothing to show.
    """
    if not token:
        # Untokenized jobs carry token=None; an empty query must not match them.
        return None
    with _lock:
        for job in reversed(_jobs.values()):
            if job.get("token") == token:
                return dict(job)
    return None


def cancel_job_by_token(token: str) -> dict | None:
    """Mark a running or queued token-scoped background job as cancelled."""
    clean = str(token or "").strip()
    if not clean:
        return None
    with _lock:
        _cancelled_tokens.add(clean)
        target = None
        for job in reversed(_jobs.values()):
            if job.get("token") == clean:
                target = job
                break
        if target is None:
            return None
        _cancelled_job_ids.add(int(target["id"]))
        if target.get("status") not in {"completed", "failed", "cancelled"}:
            target["status"] = "cancelled"
            if not target.get("completed_at"):
                target["completed_at"] = _now()
            target["current_item_id"] = None
            target["current_item_label"] = None
        return deepcopy(target)


def is_cancelled(*, job_id: int | None = None, token: str | None = None) -> bool:
    with _lock:
        if job_id is not None and int(job_id) in _cancelled_job_ids:
            return True
        if token and token in _cancelled_tokens:
            return True
        return False


def update_job(job_id: int, **values) -> None:
    with _lock:
        job = _jobs.get(job_id)
        if job is None:
            return
        if job.get("status") == "cancelled":
            allowed = {
                key: value
                for key, value in values.items()
                if key not in {"status", "current_item_id", "current_item_label", "phase"}
            }
            job.update(allowed)
            if "items" in allowed:
                _item_index.pop(job_id, None)
                _index_items(job_id, job["items"])
            return
        job.update(values)
        if "items" in values:
            _item_index.pop(job_id, None)
            _index_items(job_id, job["items"])
        if values.get("status") == "cancelled":
            _cancelled_job_ids.add(int(job_id))
            if job.get("token"):
                _cancelled_tokens.add(str(job["token"]))
        if values.get("status") in {"completed", "failed", "cancelled"} and not job.get("completed_at"):
            job["completed_at"] = _now()
        if values.get("status") in {"completed", "failed", "cancelled"}:
            job["current_item_id"] = None
            job["current_item_label"] = None


def update_item(job_id: int, item_id: str | int, **values) -> None:
    with _lock:
        job = _jobs.get(job_id)
        if job is None:
            return
        if (
            job.get("kind") == "import_cache"
            and job.get("phase") == "queued"
            and values.get("status") == "processing"
        ):
            job.update(
                phase="processing",
                phase_detail="Preparing cycling caches",
                description=f"Building cycling caches for {job['total']} files",
            )
        item = _item_index.get(job_id, {}).get(str(item_id))
        if item is not None:
            item.update(values)


def append_items(
    job_id: int,
    items: list[dict],
    *,
    total_increment: int | None = None,
) -> None:
    """Append work to a live job without resetting completed progress."""
    if not items:
        return
    with _lock:
        job = _jobs.get(job_id)
        if job is None:
            return
        added = [
            {
                "id": str(item["id"]),
                "label": str(item["label"]),
                "status": item.get("status", "queued"),
                "detail": item.get("detail"),
                "error": item.get("error"),
            }
            for item in items
        ]
        job["items"].extend(added)
        _index_items(job_id, added)
        job["total"] += len(items) if total_increment is None else max(0, int(total_increment))


def record_result(
    job_id: int,
    item_id: str | int,
    *,
    status: str,
    detail: str | None = None,
    error: str | None = None,
    counter: str | None = None,
) -> None:
    with _lock:
        job = _jobs.get(job_id)
        if job is None:
            return
        job["completed"] = min(job["total"], job["completed"] + 1)
        if counter:
            job["counters"][counter] = job["counters"].get(counter, 0) + 1
        item = _item_index.get(job_id, {}).get(str(item_id))
        if item is not None:
            item.update(status=status, detail=detail, error=error)


def list_jobs(limit: int = 20) -> list[dict]:
    with _lock:
        rows = [deepcopy(job) for job in _jobs.values()]
    rows.sort(key=lambda job: (job["status"] != "running", -job["id"]))
    return rows[: max(1, min(int(limit), 30))]


def has_running_job() -> bool:
    """Whether any job runs, without copying the jobs (Spec 138.5 U4)."""
    with _lock:
        return any(job.get("status") == "running" for job in _jobs.values())


def get_job(job_id: int) -> dict | None:
    with _lock:
        job = _jobs.get(int(job_id))
        return deepcopy(job) if job is not None else None


def clear_jobs() -> None:
    """Test helper: live jobs are intentionally session-only."""
    global _next_id
    with _lock:
        _jobs.clear()
        _item_index.clear()
        _cancelled_tokens.clear()
        _cancelled_job_ids.clear()
        _next_id = 1


def discard_job(job_id: int) -> None:
    """Remove an in-memory claim when durable submission claiming loses a race."""
    with _lock:
        _jobs.pop(int(job_id), None)
        _item_index.pop(int(job_id), None)
