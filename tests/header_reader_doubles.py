"""Header-reader doubles that the import-search tests run as real child processes (Spec 134 Part E).

A spawned child imports the module of the function it runs. These live apart from
the test modules, which import the catalog, the indexer and the app, so a child
starts in the time the interpreter takes rather than seconds under a busy machine.
Keep the imports here to the spool alone.
"""
from __future__ import annotations

import os
import queue
import threading
import time
from pathlib import Path

from backend.app.services.import_search_transport import BatchSpool

# import_search_catalog.METADATA_VERSION, checked by test_import_search_headers.
METADATA_VERSION = 2


def controlled_reader(incoming, outgoing, metadata_enabled):
    requests, results = BatchSpool(incoming), BatchSpool(outgoing)
    while True:
        try:
            fact = requests.get(timeout=0.1)["fact"]
        except queue.Empty:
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
        except queue.Empty:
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
        except queue.Empty:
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
        except queue.Empty:
            continue
