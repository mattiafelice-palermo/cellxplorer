"""Config and bounded coordinator for the disposable source search catalog."""
from __future__ import annotations

import json
import multiprocessing
import ntpath
import os
import queue
import threading
import time
import uuid
import traceback
from pathlib import Path

from .import_search_transport import BatchSpool, receive, scan_spool
from .import_search_diagnostics import trace
from datetime import datetime, timezone

from ..db import SessionLocal
from ..models import AppSetting
from . import automation, background_jobs
from .import_search_catalog import Catalog, FORMATS, METADATA_VERSION, now, path_key, recover_catalog
from .import_search_headers import DEFAULT_HEADER_THREADS, MAX_HEADER_READERS, MAX_HEADER_THREADS, read_headers
from .import_search_worker import FAILURE_IO, FAILURE_TIMEOUT, counts_as_warning, scan_root
from .import_search_worker import scan_changes
from .import_search_live import LiveRoots, refresh_deadline, scan_policy

SETTING_KEY = "import_search"
# Spec 127 D3: bounded candidate-row loading and batched header publication.
HEADER_CHUNK_SIZE = 256
HEADER_FLUSH_SIZE = 32
HEADER_FLUSH_SECONDS = 0.5
DEFAULT_CONFIG = dict(roots=[], formats=list(FORMATS), metadata_enabled=True, refresh_hours=24, paused=False)


def load_config(db) -> dict:
    row = db.get(AppSetting, SETTING_KEY)
    try:
        value = json.loads(row.value) if row else {}
    except (ValueError, TypeError):
        value = {}
    for root in value.get("roots", []):
        root.setdefault("startup_reuse_hours", 0)
    return {**DEFAULT_CONFIG, **value}


def validate_config(value: dict) -> dict:
    roots = []
    keys = set()
    for root in value.get("roots", []):
        path = str(root.get("path", "")).strip()
        if not (ntpath.isabs(path) and (ntpath.splitdrive(path)[0] or os.name != "nt")):
            raise ValueError("Choose an absolute folder path, mapped drive, or UNC location.")
        key = path_key(path)
        if key in keys:
            raise ValueError("This search location is already configured.")
        keys.add(key)
        hours = int(root.get("refresh_hours", value.get("refresh_hours", 24)))
        reuse = root.get("startup_reuse_hours", 0)
        if type(reuse) is not int or reuse not in (0, 24, 72, 168):
            raise ValueError("Choose every launch or reuse a scan for 1, 3 or 7 days.")
        acknowledged = root.get("network_load_acknowledged") is True
        if hours not in (0, 1, 4, 12, 24, 72, 168):
            raise ValueError("Choose a supported refresh interval.")
        if 0 < hours < 24 and not acknowledged:
            raise ValueError("Acknowledge the network-load warning before choosing refresh more often than daily.")
        roots.append(dict(id=str(root.get("id") or uuid.uuid4()), path=path,
            enabled=bool(root.get("enabled", True)), startup_reuse_hours=reuse,
            refresh_hours=hours, network_load_acknowledged=acknowledged))
    if len(roots) > 32 or len({r["id"] for r in roots}) != len(roots):
        raise ValueError("Use at most 32 distinct search locations.")
    formats = [item for item in FORMATS if item in value.get("formats", FORMATS)]
    hours = int(value.get("refresh_hours", 24))
    if hours not in (0, 24, 72, 168):
        raise ValueError("Choose manual, daily, every three days, or weekly refresh.")
    return dict(roots=roots, formats=formats, metadata_enabled=bool(value.get("metadata_enabled", True)),
                refresh_hours=hours, paused=bool(value.get("paused", False)))


def save_config(db, value: dict) -> dict:
    # Older clients omit the field even when changing unrelated settings.
    saved = {r["id"]: r["startup_reuse_hours"] for r in load_config(db)["roots"]}
    roots = [{"startup_reuse_hours": saved.get(r.get("id"), 0), **r} for r in value.get("roots", [])]
    config = validate_config({**value, "roots": roots})
    row = db.get(AppSetting, SETTING_KEY)
    if row is None:
        db.add(AppSetting(key=SETTING_KEY, value=json.dumps(config)))
    else:
        row.value = json.dumps(config)
    db.commit()
    return config


class SearchIndexer:
    def __init__(self, catalog: Catalog, *, timeout=45.0, worker=scan_root, pause_provider=None, monitoring=True,
                 header_readers=4, admission=None, header_threads=DEFAULT_HEADER_THREADS):
        self.admission = admission or (lambda: True)
        self.catalog = catalog
        self.timeout = timeout
        self.worker = worker
        if not 0 <= header_readers <= MAX_HEADER_READERS:
            raise ValueError("Use zero (legacy serial) through four header readers")
        self.header_readers = header_readers
        if not 1 <= header_threads <= MAX_HEADER_THREADS:
            raise ValueError(f"Use one through {MAX_HEADER_THREADS} headers in flight per reader")
        self.header_threads = header_threads
        self.header_flush_size = HEADER_FLUSH_SIZE
        self.header_flush_seconds = HEADER_FLUSH_SECONDS
        self.pause_provider = pause_provider
        self.lock = threading.RLock()
        self.config = dict(DEFAULT_CONFIG)
        self.pending: list[str] = []
        self.epoch = 0
        self.stop_event = threading.Event()
        self.wake = threading.Event()
        self.thread = None
        self.process = None
        self.active_root = None
        self.pause_checked = 0.0
        self.automation_paused = False
        self.live = LiveRoots(self) if monitoring else None
        self.monitor_thread = None
        self.revision = 0
        self.last_delta_root = None
        self.last_failure = None
        self.progress = {}

    def root_snapshots(self, *, counts=True):
        with self.lock:
            states = self.catalog.roots(counts=counts)
            for state in states:
                state.pop("scan_policy", None)
                state.update(self.progress.get(state["id"], {}))
            return self.live.snapshots(states) if self.live else states

    def _monitor(self):
        from .process_priority import apply_background_thread_priority
        apply_background_thread_priority()
        while not self.stop_event.wait(0.5):
            try:
                can_start_watchers = self.admission()
                with self.lock:
                    if self.stop_event.is_set():
                        return
                    self.live.tick(start_watchers=can_start_watchers)
            except Exception:
                # Keep search usable if a native subscription cannot start.
                # Recovery is retried on the next tick; no source data is touched.
                import logging
                logging.getLogger(__name__).warning("Search monitoring retry scheduled")

    def pause_changed(self):
        """A pause or resume was written: take it into account at once (Spec 138.5 U4)."""
        self.pause_checked = 0.0
        self.wake.set()

    def _background_paused(self):
        # Poll the existing local automation gate, never the source filesystem.
        if self.pause_provider is None:
            return False
        if time.monotonic() - self.pause_checked >= 0.5:
            self.automation_paused = self.pause_provider()
            self.pause_checked = time.monotonic()
        return self.automation_paused

    def configure(self, config: dict):
        with self.lock:
            previous = self.config
            old_roots = {r["id"]: r for r in previous["roots"]}
            new_roots = {r["id"]: r for r in config["roots"]}
            content_changed = (set(config["formats"]) - set(previous["formats"])) or (
                config["metadata_enabled"] and not previous["metadata_enabled"])
            scan_policy_changed = set(config["formats"]) != set(previous["formats"]) or config["metadata_enabled"] != previous["metadata_enabled"]
            affected = {key for key, root in new_roots.items() if root["enabled"] and (
                content_changed or key not in old_roots or not old_roots[key]["enabled"] or
                path_key(root["path"]) != path_key(old_roots[key]["path"]))}
            cancel_active = self.active_root and (config["paused"] or scan_policy_changed or self.active_root in affected or
                self.active_root not in new_roots or not new_roots[self.active_root]["enabled"])
            if cancel_active:
                # Unrelated roots/settings must not discard an in-flight scan.
                self.epoch += 1
                if self.process:
                    self.process.terminate()
            self.config = config
            # Preserve immediate pause/removal state without spawning children
            # on the API thread. The admitted monitor starts new watchers.
            if self.live:
                self.live.reconcile(config["paused"] or self._background_paused(), start_watchers=False)
            self.catalog.sync_roots(config["roots"])
            enabled = {r["id"] for r in config["roots"] if r["enabled"]}
            self.pending = [r for r in self.pending if r in enabled]
            for key in affected:
                if self.live:
                    self.live.reset_scan_retry(key)
                self.catalog.root_state(key, retry_after=None, scan_failures=0)
            if cancel_active and self.active_root in enabled:
                affected.add(self.active_root)
            if previous["paused"] and not config["paused"]:
                affected.update(r["id"] for r in self.catalog.roots() if r["status"] == "paused" and r["id"] in enabled)
            for root in config["roots"]:
                if root["id"] in affected or root["id"] in self.pending:
                    self.catalog.root_state(root["id"], generation=str(uuid.uuid4()),
                                            status="paused" if config["paused"] else "queued")
                if root["id"] in affected and root["id"] not in self.pending:
                    self.pending.append(root["id"])
            self.wake.set()

    def start(self, config: dict):
        with self.lock:
            if self.thread and self.thread.is_alive():
                return
            self.stop_event.clear()
            self.config = config
            self.catalog.sync_roots(config["roots"])
            enabled = {root["id"] for root in config["roots"] if root["enabled"]}
            self.pending = list(dict.fromkeys(root_id for root_id in self.pending if root_id in enabled))
            for state in self.catalog.roots():
                if (state["id"] in enabled and state["id"] not in self.pending
                        and state["status"] in ("queued", "scanning", "paused")):
                    self.pending.append(state["id"])
            if self.live:
                self.monitor_thread = threading.Thread(target=self._monitor, name="source-search-monitor", daemon=True)
                self.monitor_thread.start()
            self.thread = threading.Thread(target=self._run, name="source-search-index", daemon=True)
            self.thread.start()
            self.wake.set()

    def refresh(self, root_id=None, *, due_only=False):
        with self.lock:
            states = {r["id"]: r for r in self.catalog.roots(counts=False)}
            for root in self.config["roots"]:
                if not root["enabled"] or root_id and root["id"] != root_id:
                    continue
                state = states.get(root["id"], {})
                if state.get("status") == "scanning":
                    continue
                if due_only:
                    if root["id"] in self.pending:
                        continue
                    if self.live and self.live.items.get(root["id"], {}).get("state") != "refresh_only":
                        continue
                    deadline = refresh_deadline(root, self.config, state)
                    if deadline is None or time.time() < deadline:
                        continue
                elif self.live:
                    self.live.reset_scan_retry(root["id"])
                    self.live.items.get(root["id"], {}).update(retry=0)
                if root["id"] not in self.pending:
                    self.pending.append(root["id"])
                    trace("scan_queued", root_id=root["id"], trigger="scheduled" if due_only else "manual")
                self.catalog.root_state(root["id"], status="paused" if self.config["paused"] else "queued",
                                        retry_after=None, scan_failures=0)
            self.wake.set()

    def rebuild(self):
        # Keep the schema/config, invalidate generation and clear derived rows only.
        with self.lock:
            self.epoch += 1
            if self.process:
                self.process.terminate()
            self.pending = [r["id"] for r in self.config["roots"] if r["enabled"]]
            self.revision += 1
            with self.catalog.connect() as db:
                db.execute("DELETE FROM memberships")
                db.execute("DELETE FROM entries")
                db.execute("UPDATE roots SET last_attempt=NULL,last_success=NULL,scan_policy=NULL,discovered=0")
            changed = getattr(self.catalog, "_changed", None)
            if callable(changed):
                changed()  # Spec 138.5 U4: the kept root states are stale.
            for root_id in self.pending:
                if self.live:
                    self.live.reset_scan_retry(root_id)
                self.catalog.root_state(root_id, generation=str(uuid.uuid4()), status="paused" if self.config["paused"] else "queued",
                                        message=None, retry_after=None, scan_failures=0)
            self.wake.set()

    def stop(self):
        self.stop_event.set()
        self.wake.set()
        with self.lock:
            self.epoch += 1
            if self.process:
                self.process.terminate()
            if self.live:
                self.live.stop()
        if self.thread:
            self.thread.join(2)
        if self.monitor_thread:
            self.monitor_thread.join(2)
        close = getattr(self.catalog, "close", None)
        if callable(close):
            close()  # Spec 138.2 S4: no pooled handle outlives the indexer.

    def _run(self):
        from .process_priority import apply_background_thread_priority
        apply_background_thread_priority()
        while not self.stop_event.is_set():
            if not self.admission():
                self.stop_event.wait(0.1)
                continue
            if self._background_paused():
                message = "Background automation is paused. Resume it from the power menu."
                with self.lock:
                    # Spec 138.5 U4: write the paused state once, not twice a second.
                    states = {row["id"]: row for row in self.catalog.roots(counts=False)} if self.pending else {}
                    for root_id in self.pending:
                        state = states.get(root_id) or {}
                        if state.get("status") != "paused" or state.get("message") != message:
                            self.catalog.root_state(root_id, status="paused", message=message)
                self.wake.wait(0.5)
                self.wake.clear()
                continue
            with self.lock:
                if self.stop_event.is_set():
                    return
                root_id = next((key for key in self.pending if not self.live or self.live.can_scan(key)), None) if not self.config["paused"] else None
                if root_id:
                    self.pending.remove(root_id)
                changes = []
                if not root_id and not self.config["paused"] and self.live:
                    roots = self.config["roots"]
                    previous = next((i for i, r in enumerate(roots) if r["id"] == self.last_delta_root), -1)
                    for candidate in roots[previous + 1:] + roots[:previous + 1]:
                        changes = self.live.take_changes(candidate["id"])
                        if changes:
                            root_id = candidate["id"]
                            self.last_delta_root = root_id
                            break
                root = next((r for r in self.config["roots"] if r["id"] == root_id and r["enabled"]), None)
                config, epoch = self.config, self.epoch
                self.active_root = root_id if root else None
            if root:
                try:
                    if changes:
                        self._delta(root, config, epoch, changes)
                    else:
                        self._scan(root, config, epoch)
                except Exception as error:
                    trace("coordinator_exception", root_id=root["id"], error=repr(error), traceback=traceback.format_exc())
                    with self.lock:
                        if epoch == self.epoch:
                            # Keep bounded, path-free diagnostics. Exception text
                            # and traceback filenames may contain private paths.
                            self.last_failure = dict(
                                type=type(error).__name__, errno=getattr(error, "errno", None),
                                winerror=getattr(error, "winerror", None),
                                frames=[(frame.name, frame.lineno) for frame in
                                        traceback.extract_tb(error.__traceback__)[-8:]])
                            if self.live and self.live.items.get(root["id"], {}).get("state") != "reconnecting":
                                self.live.require_recovery(root["id"], "Indexing stopped unexpectedly. Previous results are retained; retrying.")
                            try:
                                self.catalog.root_state(root["id"], status="needs_attention", message="Indexing stopped. Previous results are retained; retrying.")
                            except Exception:
                                pass  # Catalog failure must not kill the recovery coordinator.
                finally:
                    with self.lock:
                        self.active_root = None
            else:
                self.wake.wait(0.5)
                self.wake.clear()

    def _delta(self, root, config, epoch, changes):
        generation = str(uuid.uuid4())
        with self.lock:
            if epoch != self.epoch or self.stop_event.is_set():
                return
            self.catalog.root_state(root["id"], generation=generation)
        finished = False
        recovery = True
        with scan_spool("changes-") as directory:
            messages = BatchSpool(directory)
            process = multiprocessing.get_context("spawn").Process(target=scan_changes,
                args=({**root, "generation": generation, "changes": changes}, config, str(self.catalog.path), directory), daemon=True)
            with self.lock:
                if epoch != self.epoch or self.stop_event.is_set():
                    return
                self.process = process
                try:
                    process.start()
                except Exception:
                    self.process = None
                    raise
            last_message = time.monotonic()
            try:
                while not self.stop_event.is_set():
                    with self.lock:
                        if epoch != self.epoch or self.config["paused"] or self._background_paused():
                            break
                    try:
                        message = receive(messages, last_message=last_message, silence_timeout=self.timeout)
                    except queue.Empty as empty:
                        if isinstance(empty.__cause__, PermissionError):
                            continue
                        if not process.is_alive():
                            # Exit can race the preceding empty directory poll.
                            # The exited producer can no longer publish, so drain
                            # any final atomic frame before declaring failure.
                            try:
                                message = receive(messages, last_message=last_message, silence_timeout=self.timeout, timeout=0)
                            except queue.Empty as empty:
                                if isinstance(empty.__cause__, PermissionError):
                                    continue
                                break
                        elif time.monotonic() - last_message > self.timeout:
                            break
                        else:
                            continue
                    last_message = time.monotonic()
                    with self.lock:
                        if epoch != self.epoch:
                            break
                        kind = message["kind"]
                        if kind == "batch":
                            self.catalog.apply_batch(root["id"], generation, message["facts"])
                            self.revision += 1
                        elif kind in ("remove", "subtree"):
                            self.catalog.remove_scope(root["id"], generation, message["canonical"], retain_current=kind == "subtree")
                            self.revision += 1
                        elif kind == "done":
                            finished, recovery = True, message["recovery"]
                            break
            finally:
                if process.is_alive():
                    process.terminate()
                process.join(1)
                with self.lock:
                    self.process = None
        with self.lock:
            if epoch == self.epoch and (not finished or recovery):
                # Bound retries for unstable/unreadable sources. A later successful
                # notification/reconnection or explicit rescan can retry sooner.
                self.live.require_recovery(root["id"], "A change could not be read. Previous results are retained; retrying.")
            elif epoch == self.epoch and self.live:
                self.live.items.get(root["id"], {}).update(recovery_failures=0)

    def _enrich_headers(self, root, config, epoch, job, progress):
        def cancelled():
            if self._background_paused():
                with self.lock:
                    if epoch == self.epoch:
                        self.epoch += 1
                        if root["id"] not in self.pending:
                            self.pending.insert(0, root["id"])
                        self.catalog.root_state(root["id"], status="paused",
                            message="Background automation is paused. Resume it from the power menu.")
            return self.stop_event.is_set() or epoch != self.epoch

        statement = """SELECT e.canonical FROM entries e JOIN memberships m ON m.canonical=e.canonical
            WHERE m.root_id=? AND m.generation=? AND e.recognition!='unsupported'
            AND (e.recognition='pending' OR (? AND (e.metadata_state!='ready' OR e.metadata_version!=?)))
            ORDER BY e.canonical"""
        parameters = (root["id"], root["generation"], config["metadata_enabled"], METADATA_VERSION)
        warnings = 0
        # Spec 127 D3: a short read transaction fixes the ordered candidate keys,
        # then closes, so no snapshot holds WAL checkpoints back while headers are read.
        with self.catalog.connect() as db:
            db.execute("BEGIN")
            candidates = [row[0] for row in db.execute(statement, parameters)]
        total = len(candidates)
        skipped = 0

        def facts():
            nonlocal skipped
            # Full rows load in bounded chunks; only canonical strings are held for the pass.
            for offset in range(0, total, HEADER_CHUNK_SIZE):
                chunk = candidates[offset:offset + HEADER_CHUNK_SIZE]
                with self.catalog.connect() as db:
                    rows = {row["canonical"]: row for row in db.execute(
                        "SELECT e.* FROM entries e JOIN memberships m ON m.canonical=e.canonical "
                        "WHERE m.root_id=? AND m.generation=? AND e.canonical IN (" + ",".join("?" for _ in chunk) + ")",
                        (root["id"], root["generation"], *chunk))}
                for canonical in chunk:
                    row = rows.get(canonical)
                    if row is None:
                        # Membership or generation no longer matches: apply_batch would reject it.
                        skipped += 1
                        continue
                    fact = dict(row)
                    fact["metadata"] = json.loads(fact.pop("metadata_json"))
                    yield fact

        with self.lock:
            if cancelled():
                return False, 0
            progress.update(scan_phase="metadata", headers_completed=0, headers_total=total)
            background_jobs.update_job(job, total=total, completed=0, phase="metadata",
                phase_detail=f"Checking source headers ({total} remaining)")
        trace("parallel_enrichment", root_id=root["id"], total=total, readers=self.header_readers, threads=self.header_threads)
        buffered = []
        first_buffered = None

        def flush():
            # One transaction and one revision/progress update per batch (Spec 127 D3).
            nonlocal buffered, first_buffered, skipped
            if not buffered and not skipped:
                return
            batch, counted = buffered, len(buffered) + skipped
            buffered, first_buffered, skipped = [], None, 0
            if batch and self.catalog.apply_batch(root["id"], root["generation"], batch):
                self.revision += 1
            progress["headers_completed"] += counted
            background_jobs.update_job(job, completed=progress["headers_completed"],
                phase_detail=f"Checked {progress['headers_completed']} / {total} source headers")

        def due():
            return len(buffered) >= self.header_flush_size or (
                first_buffered is not None and time.monotonic() - first_buffered >= self.header_flush_seconds)

        def tick():
            with self.lock:
                if due() and not cancelled():
                    flush()

        results = read_headers(facts(), readers=self.header_readers, metadata_enabled=config["metadata_enabled"],
            timeout=self.timeout, cancelled=cancelled, admitted=self.admission, tick=tick, threads=self.header_threads)
        try:
            for fact in results:
                with self.lock:
                    if cancelled():
                        # Results received before cancellation was observed are
                        # published (they were applied one by one before Spec 127).
                        flush()
                        return False, warnings
                    buffered.append(fact)
                    first_buffered = time.monotonic() if first_buffered is None else first_buffered
                    warnings += counts_as_warning(fact)
                    if due():
                        flush()
            with self.lock:
                flush()
        finally:
            results.close()
            with self.lock:
                flush()
        return not cancelled(), warnings

    def _scan(self, root: dict, config: dict, epoch: int):
        context = multiprocessing.get_context("spawn")
        generation = str(uuid.uuid4())
        trace("scan_start", root_id=root["id"], generation=generation, epoch=epoch)
        root = {**root, "generation": generation}
        parallel = self.worker is scan_root and self.header_readers > 0
        worker_config = dict(config, _discovery_only=True) if parallel else config
        job = background_jobs.create_job(kind="source_search_index", title="Indexing search location", description=root["path"], total=0)
        complete = False
        finished = False
        warnings = 0
        root_error = None
        with self.lock:
            if epoch != self.epoch or self.stop_event.is_set():
                background_jobs.update_job(job, status="completed", description="Indexing superseded")
                return
            progress = dict(scan_phase="discovering", headers_completed=0, headers_total=0)
            self.progress[root["id"]] = progress
            self.catalog.root_state(root["id"], generation=generation, status="scanning", last_attempt=now(), message=None, discovered=0)
        try:
            while not finished:
                last_header = None
                resolved_root = None
                restart = False
                with scan_spool("scan-") as directory:
                    messages = BatchSpool(directory)
                    process = context.Process(target=self.worker, args=(root, worker_config, str(self.catalog.path), directory), daemon=True)
                    with self.lock:
                        if epoch != self.epoch or self.stop_event.is_set():
                            break
                        self.process = process
                        try:
                            process.start()
                        except Exception:
                            self.process = None
                            raise
                    last_message = time.monotonic()
                    try:
                        while not self.stop_event.is_set():
                            if self._background_paused():
                                with self.lock:
                                    if epoch == self.epoch:
                                        self.epoch += 1
                                        if root["id"] not in self.pending:
                                            self.pending.insert(0, root["id"])
                                        self.catalog.root_state(root["id"], status="paused", message="Background automation is paused. Resume it from the power menu.")
                                break
                            with self.lock:
                                if epoch != self.epoch:
                                    break
                            try:
                                message = receive(messages, last_message=last_message, silence_timeout=self.timeout)
                            except queue.Empty as empty:
                                if isinstance(empty.__cause__, PermissionError):
                                    continue
                                if not process.is_alive():
                                    # Observe death before the final nonwaiting
                                    # spool read, not after an earlier empty poll.
                                    try:
                                        message = receive(messages, last_message=last_message, silence_timeout=self.timeout, timeout=0)
                                    except queue.Empty as empty:
                                        if isinstance(empty.__cause__, PermissionError):
                                            continue
                                        if last_header:
                                            # The worker may die while reading a single
                                            # header (for example on an inaccessible
                                            # network source). Preserve its retryable
                                            # state and continue with later files.
                                            last_header.update(metadata_state="unavailable", metadata={}, metadata_version=0,
                                                               failure_kind=FAILURE_IO)
                                            with self.lock:
                                                if epoch == self.epoch:
                                                    self.catalog.apply_batch(root["id"], generation, [last_header])
                                                    self.revision += 1
                                            root["resume_after"] = last_header["canonical"]
                                            warnings += 1
                                            progress["headers_completed"] += 1
                                            restart = True
                                        break
                                elif time.monotonic() - last_message > self.timeout:
                                    trace("worker_timeout", root_id=root["id"], generation=generation, idle_seconds=time.monotonic()-last_message, header_path=last_header.get("path") if last_header else None)
                                    if last_header and process.is_alive():
                                        # Skip a stalled header, not the rest of the root.
                                        last_header.update(metadata_state="unavailable", metadata={}, metadata_version=0,
                                                           failure_kind=FAILURE_TIMEOUT)
                                        with self.lock:
                                            if epoch == self.epoch:
                                                self.catalog.apply_batch(root["id"], generation, [last_header])
                                                self.revision += 1
                                        root["resume_after"] = last_header["canonical"]
                                        warnings += 1
                                        progress["headers_completed"] += 1
                                        restart = True
                                    break
                                else:
                                    continue
                            last_message = time.monotonic()
                            with self.lock:
                                if epoch != self.epoch:
                                    break
                                kind = message["kind"]
                                if kind == "batch":
                                    self.catalog.apply_batch(root["id"], generation, message["facts"])
                                    self.revision += 1
                                    if last_header is not None:
                                        progress["headers_completed"] += 1
                                        background_jobs.update_job(job, completed=progress["headers_completed"],
                                            phase_detail=f"Checked {progress['headers_completed']} / {progress['headers_total']} source headers")
                                    last_header = None
                                if kind == "enrichment":
                                    progress.update(scan_phase="metadata", headers_total=progress["headers_completed"] + message["total"])
                                    background_jobs.update_job(job, total=progress["headers_total"], completed=progress["headers_completed"], phase="metadata",
                                        phase_detail=f"Checking source headers ({message['total']} remaining)")
                                if "discovered" in message:
                                    count = message["discovered"]
                                    self.catalog.root_state(root["id"], discovered=count)
                                    background_jobs.update_job(job, completed=0, total=0, phase="discovering", discovered_files=count, phase_detail=f"Discovered {count} files; scanning folders")
                                if kind == "root":
                                    resolved_root = message["canonical_root"]
                                if kind == "header":
                                    last_header = message["fact"]
                                if kind == "traversed":
                                    complete = message["complete"]
                                    root_error = message.get("root_error")
                                    if complete:
                                        self.catalog.reconcile(root["id"], generation)
                                        self.revision += 1
                                        if resolved_root:
                                            self.catalog.root_state(root["id"], canonical_root=resolved_root)
                                    (Path(directory) / "traversal.ack").touch()
                                if kind == "done":
                                    warnings += message["warnings"]
                                    finished = True
                                    break
                    finally:
                        if process.is_alive():
                            process.terminate()
                        process.join(1)
                        with self.lock:
                            self.process = None
                trace("worker_exit", root_id=root["id"], generation=generation, exitcode=process.exitcode, restart=restart, resume_after=root.get("resume_after"), finished=finished)
                if not restart:
                    break
            if parallel and finished and epoch == self.epoch and not self.stop_event.is_set():
                finished = False
                finished, header_warnings = self._enrich_headers(root, config, epoch, job, progress)
                warnings += header_warnings
        finally:
            with self.lock:
                current = epoch == self.epoch and not self.stop_event.is_set()
                if current:
                    progress["scan_phase"] = "complete" if complete and finished else "interrupted"
                    status = "ready" if complete and finished and not warnings else "needs_attention" if finished else "offline"
                    if root_error:
                        status = "offline"
                    message = root_error or (None if status == "ready" else
                        "Some source headers could not be read. File results remain searchable; refresh to retry." if complete and finished else
                        "Some folders could not be scanned. Results may be incomplete; check access and refresh.")
                    values = dict(status=status, message=message, scan_policy=None)
                    if complete and finished:
                        values.update(last_success=now(), retry_after=None, scan_failures=0,
                                      scan_policy=scan_policy(config))
                        if self.live:
                            self.live.reset_scan_retry(root["id"])
                            self.live.items.get(root["id"], {}).pop("deferred_since", None)
                    elif self.live and root["id"] in self.live.items:
                        values.update(self.live.incomplete_scan(root["id"], generation))
                    trace("scan_end", root_id=root["id"], generation=generation, complete=complete,
                          finished=finished, warnings=warnings, **values)
                    self.catalog.root_state(root["id"], **values)
                description = (
                    "Indexing superseded" if not current else
                    "Search incomplete. Previous results retained. Check folder access and refresh." if not (finished and complete) else
                    "Searchable files updated. Some headers could not be read." if warnings else
                    "Search index refreshed"
                )
                background_jobs.update_job(job, status="completed" if finished or not current else "failed",
                                           description=description)


_indexer: SearchIndexer | None = None
_service_lock = threading.Lock()


def _automation_pause():
    # Spec 138.5 U4: no database read while the library is unchanged; a pause
    # write also wakes the coordinator (see get_indexer).
    return automation.is_paused_cached()


def get_indexer() -> SearchIndexer:
    global _indexer
    with _service_lock:
        if _indexer is None:
            from .index_admission import allowed
            _indexer = SearchIndexer(recover_catalog(pooled=True), pause_provider=_automation_pause, admission=allowed)
            automation.add_pause_listener(_indexer.pause_changed)
            with SessionLocal() as db:
                _indexer.start(load_config(db))
        return _indexer


def start_search_index():
    # Initialization is local and small; scans happen in an independent process.
    try:
        get_indexer()
    except Exception:
        import logging
        logging.getLogger(__name__).warning("File search unavailable; other application features remain available")


def stop_search_index():
    global _indexer
    if _indexer:
        automation.remove_pause_listener(_indexer.pause_changed)
        _indexer.stop()
        _indexer = None
