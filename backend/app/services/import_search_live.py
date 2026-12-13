"""Bounded notification ownership, coalescing and fallback scheduling."""
from __future__ import annotations

import hashlib
import multiprocessing
import queue
import time
from datetime import datetime, timezone

from .import_search_watch import watch_root
from . import import_search_catalog as catalog
from .import_search_diagnostics import trace

MAX_WATCHERS = 8
MAX_EVENTS = 4096
# Changes are published once the folder has been quiet this long, or this long after the first
# unpublished change at most. Module constants so tests can shorten them (Spec 134 Part E).
QUIET_SECONDS = 0.4
BATCH_SECONDS = 2
SCAN_RETRY_DELAYS = (30, 120, 600)


def refresh_deadline(root: dict, config: dict, state: dict) -> float | None:
    hours = root.get("refresh_hours", config.get("refresh_hours", 24))
    if not hours:
        return None
    stamp = state.get("last_attempt") or state.get("last_success")
    if not stamp:
        return state.get("retry_after") or 0
    # Stable per-location jitter spreads multiple clients without shortening cadence.
    jitter = int(hashlib.sha256(root["id"].encode()).hexdigest()[:8], 16) % 1800
    return max(datetime.fromisoformat(stamp).timestamp() + hours * 3600 + jitter,
               state.get("retry_after") or 0)


def scan_policy(config):
    # Compatibility follows the discovery and header contracts, never the app version.
    formats = ",".join(sorted(config["formats"]))
    return f"{catalog.SCHEMA_VERSION}/{catalog.METADATA_VERSION}/{int(config['metadata_enabled'])}/{formats}"


def startup_success(config, state):
    if (state.get("status") not in ("ready", "needs_attention") or state.get("scan_failures")
            or state.get("retry_after") or state.get("scan_policy") != scan_policy(config)):
        return None
    try:
        stamp = datetime.fromisoformat(state["last_success"])
        if stamp.tzinfo and stamp.timestamp() <= time.time():
            return stamp.timestamp()
    except (KeyError, TypeError, ValueError, OSError, OverflowError):
        pass
    return None


def catch_up_at(root, item):
    since = item.get("deferred_since")
    return since + root.get("startup_reuse_hours", 0) * 3600 if since is not None else None


class LiveRoots:
    """Called under SearchIndexer's lock. All source I/O runs in disposable children."""
    def __init__(self, owner, worker=watch_root):
        self.owner = owner
        self.worker = worker
        self.items = {}
        self.context = multiprocessing.get_context("spawn")

    def _close(self, item):
        process = item.pop("process", None)
        if process:
            item["stop"].set()
            # Never join on the API thread; a hung network handle is forcibly stopped.
            if process.is_alive():
                process.terminate()
            process.join(0)
            item["queue"].cancel_join_thread()
            item["queue"].close()

    def stop(self):
        for item in self.items.values():
            self._close(item)
        self.items.clear()

    def reconcile(self, paused: bool, *, start_watchers=True):
        roots = {r["id"]: r for r in self.owner.config["roots"] if r["enabled"]}
        for key in list(self.items):
            item = self.items[key]
            if key not in roots or roots[key]["path"] != item["path"]:
                self._close(item)
                del self.items[key]
        saved = {}
        if roots.keys() - self.items.keys():
            saved = {(r["id"], r["path"]): r for r in self.owner.catalog.roots(counts=False)}
        for index, root in enumerate(roots.values()):
            key = root["id"]
            if key not in self.items:
                state = saved.get((key, root["path"]), {})
                delay = min(86400, max(0, (state.get("retry_after") or 0) - time.time()))
                self.items[key] = dict(path=root["path"], state="connecting", events={},
                    changed=0, retry=0, failures=0, recovery=True, message=None,
                    startup=startup_success(self.owner.config, state),
                    scan_failures=state.get("scan_failures", 0),
                    rescan_at=time.monotonic() + delay if delay else 0)
            item = self.items[key]
            if paused:
                item.pop("startup", None)
                item.pop("deferred_since", None)
                self._close(item)
                item.update(state="paused", recovery=True, force_scan=True)
                continue
            if index >= MAX_WATCHERS:
                if item["state"] == "reconnecting" and time.monotonic() < item["retry"]:
                    continue
                self._close(item)
                item.update(state="refresh_only", limit=True, message=f"Live monitoring is limited to {MAX_WATCHERS} locations. This location uses refresh-only mode.")
                if item["recovery"]:
                    self._connected(key, item)
                    item.update(recovery=False, force_scan=False)
                continue
            if item.pop("limit", False):
                item.update(state="connecting", retry=0, message=None)
            if item["state"] in ("paused",):
                item.update(state="connecting", retry=0)
            if start_watchers and not item.get("process") and item["state"] != "refresh_only" and time.monotonic() >= item["retry"]:
                messages = self.context.Queue(maxsize=128)
                stop, overflow = self.context.Event(), self.context.Event()
                process = self.context.Process(target=self.worker, args=(root["path"], messages, stop, overflow), daemon=True)
                process.start()
                item.update(process=process, queue=messages, stop=stop, overflow=overflow,
                            heartbeat=time.monotonic(), state="connecting", recovery=True)

    def _connected(self, key, item):
        # Only the very first connection may skip the walk. Keep the original
        # clock through deltas, policy edits and repeated launches.
        since = item.pop("startup", None)
        if since is not None and key not in self.owner.pending:
            root = next(r for r in self.owner.config["roots"] if r["id"] == key)
            if since + root.get("startup_reuse_hours", 0) * 3600 > time.time():
                item.update(deferred_since=since, recovery=False)
                return
        self._recover(key, item, "connected")

    def _recover(self, key, item, trigger="watcher_recovery"):
        item.pop("startup", None)
        item.pop("deferred_since", None)
        # A missed notification or a new watcher connection creates a new
        # coverage gap. Backoff only applies to repeating the same failed walk.
        if trigger in {"overflow", "connected", "startup_catch_up"}:
            item["rescan_at"] = 0
        elif self.cooling_down(key):
            return
        trace("monitor_recovery", root_id=key, trigger=trigger, state=item.get("state"),
              active_root=self.owner.active_root, pending=list(self.owner.pending))
        item["events"].clear()
        item["recovery"] = True
        if key not in self.owner.pending:
            self.owner.pending.append(key)
        self.owner.wake.set()

    def cooling_down(self, key):
        return self.items.get(key, {}).get("rescan_at", 0) > time.monotonic()

    def reset_scan_retry(self, key):
        self.items.get(key, {}).update(scan_failures=0, rescan_at=0, recovery_failures=0)

    def incomplete_scan(self, key, generation):
        # A failed directory listing does not mean the change subscription
        # disconnected. Keep receiving deltas for accessible subfolders.
        item = self.items[key]
        attempt = item.get("scan_failures", 0) + 1
        delay = SCAN_RETRY_DELAYS[attempt - 1] if attempt <= len(SCAN_RETRY_DELAYS) else 86400
        item.pop("deferred_since", None)
        item.update(scan_failures=attempt, rescan_at=time.monotonic() + delay)
        if key in self.owner.pending:
            self.owner.pending.remove(key)
        retry_after = time.time() + delay
        trace("scan_retry", root_id=key, generation=generation, attempt=attempt,
              retry_after=retry_after, reason="incomplete_traversal")
        return dict(scan_failures=attempt, retry_after=retry_after)

    def require_recovery(self, key, message):
        item = self.items.get(key)
        if not item:
            return
        item.pop("startup", None)
        item.pop("deferred_since", None)
        self.owner.catalog.root_state(key, scan_policy=None)
        self._close(item)
        attempts = item.get("recovery_failures", 0) + 1
        item.update(state="reconnecting", recovery=True, recovery_failures=attempts,
                    force_scan=True,
                    retry=time.monotonic() + min(3600, 30 * 2 ** min(attempts - 1, 7)), message=message)

    def tick(self, *, start_watchers=True):
        paused = self.owner.config["paused"] or self.owner._background_paused()
        self.reconcile(paused, start_watchers=start_watchers)
        if paused:
            return
        for key, item in self.items.items():
            process = item.get("process")
            if not process:
                continue
            failed = False
            for _ in range(128):
                try:
                    message = item["queue"].get_nowait()
                except queue.Empty:
                    break
                item["heartbeat"] = time.monotonic()
                kind = message["kind"]
                trace("monitor_message", root_id=key, message=message)
                if kind == "connected":
                    item.update(state="connected", failures=0, message=None)
                    if item["recovery"]:
                        self._connected(key, item)
                        item["recovery"] = False
                elif kind == "unsupported":
                    reason = message.get("message")
                    item.update(state="refresh_only", message=(reason + " " if reason else "") +
                        "Live monitoring is unavailable. This location uses refresh-only mode.")
                    if item["recovery"]:
                        self._connected(key, item)
                        item.update(recovery=False, force_scan=False)
                    failed = True
                elif kind == "failed":
                    failed = True
                elif kind == "changes":
                    if not item["events"]:
                        item["batch_started"] = time.monotonic()
                    for path in message["paths"]:
                        item["events"][path.casefold()] = path
                    item["changed"] = time.monotonic()
            if item["overflow"].is_set() or len(item["events"]) > MAX_EVENTS:
                item["overflow"].clear()
                item["events"].clear()
                self.owner.catalog.root_state(key, scan_policy=None)
                self._recover(key, item, "overflow")
                item["message"] = "Some change notifications were lost. Reconciling this location."
            if failed or not process.is_alive() or time.monotonic() - item["heartbeat"] > self.owner.timeout:
                self._close(item)
                if item["state"] != "refresh_only":
                    item.pop("startup", None)
                    item.pop("deferred_since", None)
                    item["failures"] += 1
                    item.update(state="reconnecting", recovery=True,
                        retry=time.monotonic() + min(3600, 30 * 2 ** min(item["failures"] - 1, 7)),
                        message="Monitoring disconnected. Last known results are retained; reconnecting automatically.")
                    self.owner.catalog.root_state(key, status="offline", message=None, scan_policy=None)
        states = {s["id"]: s for s in self.owner.catalog.roots(counts=False)}
        for root in self.owner.config["roots"]:
            item = self.items.get(root["id"])
            if item and item.get("rescan_at"):
                if self.cooling_down(root["id"]) or not self.can_scan(root["id"]):
                    continue
                item["rescan_at"] = 0
                self._recover(root["id"], item, "incomplete_retry")
                item["recovery"] = False
                continue
            if item and self.can_scan(root["id"]):
                deadline = catch_up_at(root, item)
                if deadline is not None and time.time() >= deadline:
                    # An in-flight full traversal can satisfy this deadline.
                    # A delta cannot. The pending queue coalesces manual/fallback work.
                    if states.get(root["id"], {}).get("status") != "scanning":
                        self._recover(root["id"], item, "startup_catch_up")
                        item["recovery"] = False
            if item and item["state"] == "refresh_only":
                deadline = refresh_deadline(root, self.owner.config, states.get(root["id"], {}))
                if deadline is not None and time.time() >= deadline:
                    self.owner.refresh(root["id"], due_only=True)

    def can_scan(self, key):
        item = self.items.get(key)
        return item and item["state"] in ("connected", "refresh_only") and not self.cooling_down(key)

    def take_changes(self, key):
        item = self.items.get(key)
        if not item or item["state"] != "connected":
            return []
        if time.monotonic() - item["changed"] < QUIET_SECONDS and time.monotonic() - item.get("batch_started", 0) < BATCH_SECONDS:
            return []
        changes = list(item["events"].values())
        item["events"].clear()
        return changes

    def snapshots(self, states):
        roots = {r["id"]: r for r in self.owner.config["roots"]}
        for state in states:
            root = roots.get(state["id"], {})
            item = self.items.get(state["id"], {})
            state["monitor_state"] = item.get("state", "connecting") if root.get("enabled") else "disabled"
            state["monitor_message"] = item.get("message")
            pending = catch_up_at(root, item)
            state["startup_catch_up"] = datetime.fromtimestamp(pending, timezone.utc).isoformat() if pending is not None else None
            deadline = refresh_deadline(root, self.owner.config, state) if state["monitor_state"] == "refresh_only" else None
            if state["monitor_state"] == "reconnecting":
                deadline = time.time() + max(0, item.get("retry", 0) - time.monotonic())
            elif item.get("rescan_at") and state["monitor_state"] != "paused":
                deadline = time.time() + max(0, item["rescan_at"] - time.monotonic())
            state["next_refresh"] = datetime.fromtimestamp(deadline, timezone.utc).isoformat() if deadline else None
        return states
