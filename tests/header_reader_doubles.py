"""Reader, watcher and scan doubles that the import-search tests run as real child processes (Spec 134 Part E).

A spawned child imports the module of the function it runs. Keep these functions
separate from the tests so the child can start without the indexer and the app.
"""
from __future__ import annotations

import os
import queue
import threading
import time
from pathlib import Path

# Windows imports this module in every spawned reader, including each
# isolation retry. Import scanner, watcher and mock code only where used.
from backend.app.services.import_search_transport import BatchSpool

# import_search_catalog.METADATA_VERSION, checked by test_import_search_headers.
METADATA_VERSION = 2


def fact(path="C:\\cycling\\abc.ndax", **values):
    from backend.app.services.import_search_catalog import path_key

    return dict(canonical=path_key(path), path=path, name=Path(path.replace("\\", "/")).name,
                extension=Path(path).suffix, size=1, mtime_ns=1, modified_at="2026-01-01T00:00:00Z",
                recognition="recognized", metadata_state="ready", metadata_version=1,
                supplier="Neware", metadata={"barcode": "CELL_2370", "remarks": "Äccent % literal"}, **values)


def blocked_worker(root, settings, catalog, directory):
    spool = BatchSpool(directory)
    spool.put(dict(kind="progress", discovered=1))
    while True:
        time.sleep(1)


def transfer_worker(root, settings, catalog, directory):
    spool = BatchSpool(directory)
    for index in range(1000):
        spool.put(dict(kind="batch", discovered=index + 1,
                       facts=[fact(f"C:\\cycling\\{index}.ndax") for _ in range(128)]))


def blocked_header_worker(root, settings, catalog, directory):
    spool = BatchSpool(directory)
    if "resume_after" not in root:
        facts = [fact(f"C:\\cycling\\{i:03d}.ndax") for i in range(150)]
        for item in facts:
            item["metadata_state"] = "pending"
        spool.put(dict(kind="batch", facts=facts, discovered=150))
        spool.put(dict(kind="traversed", complete=True, discovered=150))
        spool.put(dict(kind="header", fact=facts[0]))
        while True:
            time.sleep(1)
    else:
        spool.put(dict(kind="batch", facts=[fact(f"C:\\cycling\\{i:03d}.ndax") for i in range(1, 150)]))
        spool.put(dict(kind="done", warnings=0))


def crashed_header_worker(root, settings, catalog, directory):
    spool = BatchSpool(directory)
    if "resume_after" not in root:
        facts = [fact(f"C:\\cycling\\{i:03d}.ndax") for i in range(3)]
        for item in facts:
            item["metadata_state"] = "pending"
        spool.put(dict(kind="batch", facts=facts, discovered=3))
        spool.put(dict(kind="traversed", complete=True, discovered=3))
        spool.put(dict(kind="header", fact=facts[0]))
        os._exit(1)
    else:
        spool.put(dict(kind="batch", facts=[fact(f"C:\\cycling\\{i:03d}.ndax") for i in range(1, 3)]))
        spool.put(dict(kind="done", warnings=0))


def completed_worker(root, settings, catalog, directory):
    spool = BatchSpool(directory)
    spool.put(dict(kind="batch", facts=[fact(f"C:\\cycling\\{i:03d}.ndax") for i in range(150)], discovered=150))
    spool.put(dict(kind="traversed", complete=True, discovered=150))
    spool.put(dict(kind="done", warnings=0))


def controlled_reader(incoming, outgoing, metadata_enabled):
    requests, results = BatchSpool(incoming), BatchSpool(outgoing)
    while True:
        try:
            fact = requests.get(timeout=0.1)["fact"]
        # Match header_reader when Windows briefly locks a published request.
        except (queue.Empty, PermissionError):
            continue
        results.put(dict(kind="started", canonical=fact["canonical"]))
        if fact["canonical"] == "crash":
            os._exit(9)
        if fact["canonical"] == "stall":
            while True:
                time.sleep(1)
        time.sleep(0.025)
        results.put(dict(kind="result", fact=dict(fact, metadata_state="ready", metadata={"barcode": fact["canonical"]},
            metadata_version=METADATA_VERSION, reader_pid=os.getpid())))


def one_shot_reader(incoming, outgoing, metadata_enabled):
    requests, results = BatchSpool(incoming), BatchSpool(outgoing)
    while True:
        try:
            fact = requests.get(timeout=0.1)["fact"]
            break
        except (queue.Empty, PermissionError):
            continue
    results.put(dict(kind="started", canonical=fact["canonical"]))
    results.put(dict(kind="result", fact=dict(fact, metadata_state="ready", metadata={})))
    os._exit(0)


def startup_crash_reader(incoming, outgoing, metadata_enabled):
    os._exit(3)


def numbered_spawn_reader(incoming, outgoing, metadata_enabled):
    """Spawn 1 delivers one result and exits with the next request unread; spawn 2
    dies at startup; later spawns read normally. Spawns run one at a time."""
    spawns = Path(os.environ["CELLXPLORER_TEST_SPAWNS"])
    number = len(list(spawns.iterdir())) + 1
    (spawns / str(number)).touch(exist_ok=False)
    if number == 2:
        os._exit(3)
    requests, results = BatchSpool(incoming), BatchSpool(outgoing)
    while True:
        try:
            fact = requests.get(timeout=0.1)["fact"]
        except (queue.Empty, PermissionError):
            continue
        results.put(dict(kind="started", canonical=fact["canonical"]))
        results.put(dict(kind="result", fact=dict(fact, metadata_state="ready", metadata={})))
        if number == 1:
            time.sleep(0.5)  # The coordinator hands this process the next source meanwhile.
            os._exit(0)




def pool_reader(incoming, outgoing, metadata_enabled, threads=1):
    """Thread-pool reader: `crash` kills the whole process, `stall` blocks one thread."""
    requests, results = BatchSpool(incoming), BatchSpool(outgoing)
    lock, busy, work = threading.Lock(), [0], queue.Queue()

    def publish(message):
        with lock:
            results.put(message)

    def read():
        while True:
            fact = work.get()
            publish(dict(kind="started", canonical=fact["canonical"]))
            if fact["canonical"] == "crash":
                os._exit(9)
            if fact["canonical"] == "stall":
                while True:
                    time.sleep(1)
            with lock:
                busy[0] += 1
                peak = busy[0]
            time.sleep(0.15)
            with lock:
                busy[0] -= 1
            publish(dict(kind="result", fact=dict(fact, metadata_state="ready", metadata={},
                                                  reader_pid=os.getpid(), threads=threads, concurrent=peak)))

    for _ in range(threads):
        threading.Thread(target=read, daemon=True).start()
    while True:
        try:
            work.put(requests.get(timeout=0.1)["fact"])
        except (queue.Empty, PermissionError):
            continue


# --- live-search doubles (test_import_search_live) ---

def unsupported_watch(path, messages, stop, overflow):
    messages.put(dict(kind="unsupported"))
    stop.wait(10)


def blocked_watch(path, messages, stop, overflow):
    stop.wait(10)


def fast_identity_watch(path, messages, stop, overflow):
    from backend.app.services.import_search_watch import watch_root

    watch_root(path, messages, stop, overflow, root_check_seconds=0.25)


def sharing_locked_delta(root, config, catalog, directory):
    """One actual Windows deny-delete handle races the first atomic publication."""
    import ctypes
    from ctypes import wintypes as w
    from unittest.mock import patch

    from backend.app.services.import_search_worker import scan_changes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateFileW.argtypes = [w.LPCWSTR, w.DWORD, w.DWORD, ctypes.c_void_p, w.DWORD, w.DWORD, w.HANDLE]
    kernel.CreateFileW.restype = w.HANDLE
    kernel.CloseHandle.argtypes = [w.HANDLE]
    original = os.replace
    injected = False
    def replace(source, destination):
        nonlocal injected
        if not injected:
            injected = True
            handle = kernel.CreateFileW(str(source), 0x80000000, 1, None, 3, 0, None)
            if handle == ctypes.c_void_p(-1).value:
                raise ctypes.WinError(ctypes.get_last_error())
            try:
                try:
                    original(source, destination)
                except PermissionError as error:
                    if error.winerror != 32:
                        raise AssertionError("Fixture did not exercise a sharing violation") from error
                    raise
                raise AssertionError("Fixture lock did not prevent publication")
            finally:
                kernel.CloseHandle(handle)
        return original(source, destination)
    with patch.object(os, "replace", replace):
        scan_changes(root, config, catalog, directory)


def slow_initial_scan(root, config, catalog, directory, *, release):
    spool = BatchSpool(directory)
    spool.put(dict(kind="traversed", complete=True, discovered=0))
    if not release.wait(12):
        raise AssertionError("The live change was never queued during the scan")
    spool.put(dict(kind="done", warnings=0))
