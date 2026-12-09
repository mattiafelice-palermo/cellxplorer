"""Bounded header-only processes; the coordinator alone publishes catalog facts."""
from __future__ import annotations

from contextlib import ExitStack
from collections import deque
import multiprocessing
import logging
from pathlib import Path
import queue
import threading
import time

from .import_search_diagnostics import trace
from .index_admission import IDLE_READER_GRACE_SECONDS
from .import_search_transport import BatchSpool, scan_spool
from .import_search_worker import FAILURE_IO, FAILURE_TIMEOUT, inspect_fact

MAX_HEADER_READERS = 4
# Spec 127.1: headers in flight per reader process. The input spool backpressures at
# eight frames, so a hung process can never block the coordinator's request put.
MAX_HEADER_THREADS = 6
DEFAULT_HEADER_THREADS = 6
_slots = threading.BoundedSemaphore(MAX_HEADER_READERS)
_retiring = {}
_retiring_lock = threading.Lock()


def _close_lane(lane):
    lane["process"].join(0)
    lane["process"].close()  # Only after confirmed exit; close rejects a live child.
    try:
        lane["resources"].close()
    except OSError as error:
        trace("header_spool_cleanup_deferred", error=repr(error))
    finally:
        _slots.release()


def _reap_lane(lane):
    """Retain process, spool and capacity ownership through delayed Windows exit."""
    while True:
        try:
            if lane["process"].is_alive():
                lane["process"].kill()
                lane["process"].join(0.1)
                continue
            _close_lane(lane)
            with _retiring_lock:
                _retiring.pop(id(lane), None)
            return
        except (OSError, ValueError) as error:
            trace("header_reaper_retry", error=repr(error))
            time.sleep(0.1)


def _stop_lane(lane):
    if lane.get("retired"):
        return
    lane["retired"] = True
    process = lane["process"]
    try:
        if process.is_alive():
            process.terminate()
        process.join(0.1)
        if process.is_alive():
            process.kill()
            process.join(0.1)
        if not process.is_alive():
            _close_lane(lane)
            return
    except (OSError, ValueError) as error:
        trace("header_cleanup_deferred", error=repr(error))
    # Never close a live process or abandon sibling cleanup. A delayed child keeps
    # its global reader slot, so a replacement cannot exceed the four-process cap.
    with _retiring_lock:
        _retiring[id(lane)] = lane
    threading.Thread(target=_reap_lane, args=(lane,), name="source-header-reaper", daemon=True).start()


def header_reader(incoming: str, outgoing: str, metadata_enabled: bool, threads: int = 1):
    """Read requested headers; no catalog connection or nested children.

    With `threads` > 1 (Spec 127.1) up to that many headers are read at once on
    threads of this one disposable process, so the parent can still terminate a
    process whose thread is blocked in a network or native call.
    """
    from .process_priority import apply_background_process_priority, install_parent_death_watchdog
    install_parent_death_watchdog()  # never outlive a killed backend
    apply_background_process_priority()
    logging.disable(logging.CRITICAL)
    requests, results = BatchSpool(incoming), BatchSpool(outgoing)
    if threads == 1:
        while True:
            try:
                request = requests.get(timeout=0.1)
            except (queue.Empty, PermissionError):
                continue
            results.put(dict(kind="started", canonical=request["fact"]["canonical"]))
            results.put(dict(kind="result", fact=inspect_fact(request["fact"], metadata_enabled)))
    publishing = threading.Lock()  # BatchSpool sequences one writer at a time.
    work = queue.Queue()

    def publish(message):
        with publishing:
            results.put(message)

    def read():
        while True:
            fact = work.get()
            publish(dict(kind="started", canonical=fact["canonical"]))
            publish(dict(kind="result", fact=inspect_fact(fact, metadata_enabled)))

    for number in range(threads):
        threading.Thread(target=read, name=f"source-header-{number}", daemon=True).start()
    while True:
        try:
            work.put(requests.get(timeout=0.1)["fact"])
        except (queue.Empty, PermissionError):
            continue


def unavailable(fact, failure_kind=FAILURE_IO):
    # A reader that timed out or died proves nothing about the file: retryable.
    return dict(fact, metadata_state="unavailable", metadata={}, metadata_version=0, failure_kind=failure_kind)


def read_headers(facts, *, readers, metadata_enabled, timeout, cancelled, reader=header_reader, admitted=lambda: True,
                 idle_grace=IDLE_READER_GRACE_SECONDS, tick=lambda: None, threads=1):
    """Yield one outcome per fact from at most `readers` processes.

    Each process has at most `threads` headers in flight (Spec 127.1). Deadlines
    start at dispatch (including process startup). No heartbeat, sibling
    completion or spool-access retry can extend them. After observing worker exit,
    drain its final frames before classifying failure. Closing the generator kills
    every lane, including processes blocked in a network or native reader call.

    Blame stays per file. A single-flight process that times out or dies after
    announcing its source makes only that source unavailable; one that dies
    before announcing gets one replacement within the original deadline. A
    source whose request a process never read, after that process had already
    delivered a result, played no part in the exit: it is re-queued with a fresh
    deadline and keeps its replacement. When a
    multi-flight process times out or dies, it is terminated and every unfinished
    source it held is retried alone, in a single-flight process with its own
    fresh deadline, so only the source that fails alone is made unavailable.

    While admission is withheld, a process with nothing in flight is paused: it
    keeps its process, spool and reader slot but holds no source. It takes work
    when admission returns, or is stopped once admission has been withheld for
    `idle_grace` seconds (Spec 127 D2). An active source keeps its own deadline.
    `tick` runs on the consumer's thread once per scheduling round, so the caller
    can publish time-bounded batches while no result arrives.
    """
    if not 1 <= readers <= MAX_HEADER_READERS:
        raise ValueError("Use between one and four header readers")
    if not 1 <= threads <= MAX_HEADER_THREADS:
        raise ValueError(f"Use between one and {MAX_HEADER_THREADS} header threads per reader")
    context = multiprocessing.get_context("spawn")
    source = iter(facts)
    lanes = []
    pending = deque()  # Startup replacements: (fact, started, retries), original deadline.
    isolation = deque()  # Multi-flight survivors, each retried alone: (fact, None, 0).

    def start(capacity):
        with ExitStack() as owned:
            directory = Path(owned.enter_context(scan_spool("headers-")))
            incoming, outgoing = directory / "in", directory / "out"
            incoming.mkdir()
            outgoing.mkdir()
            arguments = (str(incoming), str(outgoing), metadata_enabled) + ((capacity,) if capacity > 1 else ())
            process = context.Process(target=reader, args=arguments, daemon=True)
            try:
                process.start()
            except BaseException:
                process.close()
                raise
            return dict(process=process, requests=BatchSpool(str(incoming)), results=BatchSpool(str(outgoing)),
                        resources=owned.pop_all(), capacity=capacity, inflight={}, delivered=0,
                        isolating=capacity == 1 and threads > 1)

    def assign(lane, item):
        fact, started, retries = item
        lane["inflight"][fact["canonical"]] = dict(fact=fact, started=time.monotonic() if started is None else started,
                                                   retries=retries, sent=False, announced=False)
        trace("header_dispatch", canonical=fact["canonical"], reader_pid=lane["process"].pid,
              isolated=lane["isolating"] or None)

    def take(lane):
        if lane["isolating"]:
            return isolation.popleft() if isolation else None
        if pending:
            return pending.popleft()
        if exhausted:
            return None
        item = (next(source, None), None, 0)
        return item if item[0] is not None else None

    def retire(lane):
        _stop_lane(lane)
        lanes.remove(lane)

    def work_remains():
        return bool(pending or isolation or not exhausted)

    def expired(entry):
        return time.monotonic() - entry["started"] >= timeout

    def isolate(lane, reason):
        """Terminate a failed multi-flight process; retry each unfinished source alone."""
        trace("header_reader_failed", reader_pid=lane["process"].pid, reason=reason,
              exitcode=lane["process"].exitcode, inflight=len(lane["inflight"]))
        retire(lane)
        for canonical, entry in sorted(lane["inflight"].items()):
            isolation.append((entry["fact"], None, 0))
        lane["inflight"].clear()

    def never_accepted(lane, entry):
        """A dead single-flight process left its request unread (checked before retire removes the spool)."""
        if not entry["sent"]:
            return True
        try:
            return lane["requests"].holds_frames()
        except OSError:
            return False  # Unknown: keep the bounded legacy rule.

    def fail_single(lane, entry, dead):
        """Legacy per-source blame for a single-flight process."""
        fact = entry["fact"]
        unread = dead and not entry["announced"] and lane["delivered"] > 0 and never_accepted(lane, entry)
        trace("header_reader_failed", canonical=fact["canonical"], reader_pid=lane["process"].pid,
              reason="exit" if dead else "timeout", exitcode=lane["process"].exitcode, unread=unread or None)
        retire(lane)
        lane["inflight"].clear()
        if not entry["announced"]:
            if unread:
                # A process that already delivered a result exited without ever
                # reading this request: the source played no part. Re-queue it
                # with a fresh deadline and without spending its one retry. Each
                # such re-queue needs a delivered result, so this cannot loop.
                (isolation if lane["isolating"] else pending).appendleft((fact, None, entry["retries"]))
                return None
            # A process may exit after its last result but before
            # accepting another request. Do not blame the next file.
            if dead and entry["retries"] == 0 and not expired(entry):
                (isolation if lane["isolating"] else pending).appendleft((fact, entry["started"], 1))
                return None
            raise RuntimeError("Header reader failed before starting its assigned source")
        return unavailable(fact, FAILURE_IO if dead else FAILURE_TIMEOUT)

    try:
        exhausted = False
        waiting_since = None
        blocked_since = None
        while not cancelled():
            tick()
            now_admitted = admitted()
            if now_admitted:
                blocked_since = None
            elif blocked_since is None:
                blocked_since = time.monotonic()
            for lane in list(lanes):
                if lane["inflight"] and not now_admitted:
                    continue  # Never dispatch new work during foreground use.
                if not lane["inflight"] and not lane["process"].is_alive():
                    retire(lane)
                    continue
                while now_admitted and len(lane["inflight"]) < lane["capacity"]:
                    item = take(lane)
                    if item is None:
                        if not lane["isolating"] and not pending:
                            exhausted = True
                        break
                    assign(lane, item)
                if not lane["inflight"]:
                    # Paused (no source held) or out of work for this kind of lane.
                    if now_admitted or not work_remains():
                        retire(lane)
                    elif time.monotonic() - blocked_since >= idle_grace:
                        trace("header_idle_reader_closed", reader_pid=lane["process"].pid)
                        retire(lane)
            # Start processes for remaining work; survivors of a failed
            # multi-flight process take the first free slot, alone.
            while now_admitted and (isolation or pending or not exhausted) and len(lanes) < readers:
                isolating = bool(isolation) and threads > 1
                if isolating or pending:
                    item = (isolation if isolating else pending).popleft()
                else:
                    item = (next(source, None), None, 0)
                    if item[0] is None:
                        exhausted = True
                        break
                if not _slots.acquire(blocking=False):
                    (isolation if isolating else pending).appendleft(item)
                    break
                item = (item[0], time.monotonic() if item[1] is None else item[1], item[2])
                try:
                    lane = start(1 if isolating else threads)
                except BaseException:
                    _slots.release()
                    raise
                lanes.append(lane)
                assign(lane, item)
            if not lanes:
                if not admitted():
                    waiting_since = None
                    time.sleep(0.05)
                    continue
                if exhausted and not pending and not isolation:
                    return
                waiting_since = time.monotonic() if waiting_since is None else waiting_since
                retry_expired = pending and pending[0][1] is not None and time.monotonic() - pending[0][1] >= timeout
                if time.monotonic() - waiting_since >= timeout or retry_expired:
                    raise RuntimeError("Previous header readers are still stopping")
                time.sleep(0.01)
                continue
            waiting_since = None
            progressed = False
            for lane in list(lanes):
                if cancelled():
                    return
                if not lane["inflight"]:
                    continue  # Paused: no request outstanding, no deadline running.
                process = lane["process"]
                for entry in lane["inflight"].values():
                    if not entry["sent"]:
                        try:
                            # Local locks yield back to cancellation and sibling deadlines.
                            lane["requests"].put(dict(fact=entry["fact"]), retry_seconds=0)
                            entry["sent"] = True
                        except PermissionError:
                            pass
                failed = False
                for _ in range(2 * lane["capacity"] + 2):
                    try:
                        message = lane["results"].get(timeout=0)
                    except (queue.Empty, PermissionError) as first_error:
                        # Death and an empty poll are independent observations.
                        if process.is_alive():
                            late = [entry for entry in lane["inflight"].values() if expired(entry)]
                            if late:
                                failed = True
                                if lane["capacity"] > 1:
                                    isolate(lane, "timeout")
                                else:
                                    outcome = fail_single(lane, late[0], dead=False)
                                    if outcome is not None:
                                        yield outcome
                                progressed = True
                            break
                        try:
                            message = lane["results"].get(timeout=0)
                        except (queue.Empty, PermissionError) as final_error:
                            if isinstance(first_error, PermissionError) or isinstance(final_error, PermissionError):
                                if any(not expired(entry) for entry in lane["inflight"].values()):
                                    break
                            failed = True
                            if lane["capacity"] > 1:
                                isolate(lane, "exit")
                            else:
                                outcome = fail_single(lane, next(iter(lane["inflight"].values())), dead=True)
                                if outcome is not None:
                                    yield outcome
                            progressed = True
                            break
                    canonical = message.get("canonical") if message["kind"] == "started" else message["fact"]["canonical"]
                    entry = lane["inflight"].get(canonical)
                    if message["kind"] == "started":
                        if entry is None:
                            raise ValueError("Header reader started a different source")
                        entry["announced"] = True
                        progressed = True
                        continue
                    if message["kind"] != "result" or entry is None:
                        raise ValueError("Header reader returned a different source")
                    if expired(entry):
                        failed = True
                        if lane["capacity"] > 1:
                            isolate(lane, "timeout")
                        else:
                            trace("header_reader_failed", canonical=canonical, reader_pid=process.pid,
                                  reason="timeout", exitcode=process.exitcode)
                            retire(lane)
                            lane["inflight"].clear()
                            yield unavailable(entry["fact"], FAILURE_TIMEOUT)
                        progressed = True
                        break
                    del lane["inflight"][canonical]
                    lane["delivered"] += 1
                    yield message["fact"]
                    progressed = True
                    if lane not in lanes or not lane["inflight"]:
                        break  # Nothing left in flight: do not poll an idle spool.
                if failed or lane not in lanes:
                    continue
                if not lane["inflight"]:
                    if not process.is_alive():
                        retire(lane)
                        continue
                    if not admitted():
                        continue  # Foreground work: keep the warm reader, but give it no source.
                    while len(lane["inflight"]) < lane["capacity"]:
                        item = take(lane)
                        if item is None:
                            if not lane["isolating"] and not pending:
                                exhausted = True
                            break
                        assign(lane, item)
                    if not lane["inflight"]:
                        retire(lane)
            if not progressed:
                time.sleep(0.01)
    finally:
        for lane in lanes:
            _stop_lane(lane)
