"""One stitched, documented Parquet file per cell for the assistant's own code (Spec 126.16).

``get_raw_data_file`` returns the path of ``<data root>/mcp/data/cell-<id>-<signature12>.parquet``,
the cell's full stitched record at full resolution. The rows never pass through the conversation.

Load on the app (binding, owner requirement)

* Nothing runs unless a tool call asks: there is no sweeper, timer, watcher or prefetch. Cleanup
  happens inside a build; turning the connection off deletes the folder once.
* Reuse costs database rows and one ``stat``. The decision never opens the Parquet file or a source
  cache (``reuse_path``); the answer's details come from memory, or from a tiny sidecar the app
  wrote itself after a restart.
* A build runs in a separate spawned worker process at below-normal priority (a no-op outside
  Windows), at most one in the whole app, visible and cancellable in Activity Center -> Processing.
  It writes row group by row group (a group never exceeds twice ``ROW_GROUP_ROWS`` rows, even
  inside one long cycle).

Memory peak of the worker: the one stitched frame of the whole record (``stitch.stitch_raw``
returns it in one piece; there is no per-source streaming), three 8-byte-per-row arrays (the clock,
the source codes and the cycle numbers) and one row group's arrays. Nothing else copies the frame.

The stitched record is ``stitch.stitch_raw``'s (nothing re-stitches); the clock is
``mcp_step_table.test_clock_s``, so the file agrees with the step table.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from pydantic import Field
from sqlalchemy.orm import Session

from .. import config
from . import background_jobs, mcp_access, mcp_calls, mcp_step_table, mcp_tasks
from .mcp_cycles import ToolInputError, _Strict

logger = logging.getLogger(__name__)

JOB_KIND = "mcp_raw_data"
CONTRACT_VERSION = 1
FOLDER_BYTES = 4 * 1024**3
KEEP_DAYS = 14
# Rows per row group target; a group always ends at a cycle boundary (about 1 to 2 million rows).
ROW_GROUP_ROWS = 1_000_000
WAIT_SECONDS = 150.0
POLL_SECONDS = 0.25
KEEP_FINISHED_SECONDS = 30.0
# Tests set this to False to build in the calling thread instead of a spawned process.
RUN_IN_PROCESS = True

COLUMNS: list[tuple[str, str, str, str]] = [
    # (name, unit, meaning, arrow type)
    ("test_time_s", "s", "Seconds since the test began (the first step's start) on the cell's continuous clock, which continues across sources. The app's Time/Capacity 'from test start' axis starts at the first recorded row instead, so it reads this value minus the first row's step_time_s.", "float64"),
    ("source_position", "", "1-based place of the row's source in the cell's source chain.", "int64"),
    ("cycle", "", "Cycle number as the app numbers it across the whole chain; 0 or null for rows outside a cycle.", "int64"),
    ("step_index", "", "Protocol step number.", "int64"),
    ("step_occurrence", "", "Executed step occurrence (a looped step_index repeats with new occurrences).", "int64"),
    ("kind", "", "charge, discharge, rest or other, by the app's phase rule.", "string"),
    ("mode", "", "CC, CV, CCCV, CP, OCV or pulse where the source records it.", "string"),
    ("status", "", "The source's step status text.", "string"),
    ("record_index", "", "Record number within the source.", "int64"),
    ("step_time_s", "s", "Seconds since the current step began.", "float64"),
    ("source_total_time_s", "s", "Seconds since the source's acquisition began, where recorded.", "float64"),
    ("voltage_v", "V", "Cell voltage.", "float64"),
    ("current_ma", "mA", "Current; charge positive, discharge negative.", "float64"),
    ("charge_capacity_mah", "mAh", "Charge capacity counter as recorded.", "float64"),
    ("discharge_capacity_mah", "mAh", "Discharge capacity counter as recorded.", "float64"),
    ("charge_energy_mwh", "mWh", "Charge energy counter, where recorded.", "float64"),
    ("discharge_energy_mwh", "mWh", "Discharge energy counter, where recorded.", "float64"),
    ("working_potential_v", "V", "Working-electrode potential, where recorded.", "float64"),
    ("counter_potential_v", "V", "Counter-electrode potential, where recorded.", "float64"),
    ("timestamp", "", "Absolute timestamp as the source wrote it (no time zone), where the source has one. Values that carry a time zone are converted to UTC first; digits finer than a microsecond are dropped (floored).", "timestamp"),
]
# raw column -> file column for the plain copies
_COPY = {
    "record_index": "record_index",
    "cycle": "cycle",
    "step": "step_occurrence",
    "step_index": "step_index",
    "status": "status",
    "time_s": "step_time_s",
    "total_time_s": "source_total_time_s",
    "voltage_v": "voltage_v",
    "current_ma": "current_ma",
    "charge_capacity_mah": "charge_capacity_mah",
    "discharge_capacity_mah": "discharge_capacity_mah",
    "charge_energy_mwh": "charge_energy_mwh",
    "discharge_energy_mwh": "discharge_energy_mwh",
    "working_potential_v": "working_potential_v",
    "counter_potential_v": "counter_potential_v",
    "timestamp": "timestamp",
}


class BuildError(Exception):
    """A build failed in a way the model may be told. ``transient`` failures may succeed when repeated."""

    def __init__(self, message: str, transient: bool = False):
        super().__init__(message)
        self.transient = transient


OPEN_ELSEWHERE = (
    "The previous raw data file for this cell is still open in another program; close it and ask again."
)
FAILURE_MEMORY_SECONDS = 60.0


class StillPreparing(ToolInputError):
    """The file is still being prepared; the call can be repeated."""

    def __init__(self, cell_id: int, message: str, completed: float = 0.0, total: float = 0.0):
        super().__init__(
            message,
            {"state": "preparing", "cell_id": cell_id, "progress": {"completed": completed, "total": total}},
        )


# ------------------------------------------------------------------- places


def data_dir() -> Path:
    return Path(config.APP_DATA_DIR) / "mcp" / "data"


def file_path(cell_id: int, signature: str) -> Path:
    return data_dir() / f"cell-{cell_id}-{signature[:12]}.parquet"


def sidecar_path(path: Path) -> Path:
    return path.with_suffix(".json")


def signature_of(cell_id: int, refs: list) -> str:
    """Identity of what the file would contain: ordered source cache identities and the versions."""
    from . import parsing

    payload = {
        "cell": cell_id,
        "sources": [[ref.file_hash, ref.parser_version] for ref in refs],
        "parser": parsing.PARSER_VERSION,
        "calc": config.CALC_VERSION,
        "contract": CONTRACT_VERSION,
        "columns": [c[0] for c in COLUMNS],
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()


def human_size(size: float) -> str:
    return f"{size / 1024**3:.1f} GB" if size >= 1024**3 else f"{size / 1024**2:.1f} MB"


def column_docs(names: list[str] | None = None) -> list[dict]:
    return [
        {"name": name, "unit": unit or None, "meaning": meaning}
        for name, unit, meaning, _type in COLUMNS
        if names is None or name in names
    ]


# ---------------------------------------------------------------- the writer


def to_arrow(values: Any, kind: str) -> Any:
    """One column slice as an Arrow array of the file's type (missing values become nulls)."""
    import numpy as np
    import pandas as pd
    import pyarrow as pa
    import pyarrow.compute as pc

    if kind == "string":
        # A missing value (None, NaN or pandas NA: a Rest step has no mode) becomes a null.
        try:
            return pa.array(values, type=pa.string(), from_pandas=True)
        except (pa.ArrowInvalid, pa.ArrowTypeError, TypeError):
            return pa.array(pd.Series(values).astype("string"), type=pa.string(), from_pandas=True)
    if kind == "timestamp":
        # Every value is converted explicitly to naive UTC (a value without a zone is taken as written),
        # so a column mixing zone-aware, naive or differently zoned values keeps all of them.
        stamps = pd.to_datetime(pd.Series(values), errors="coerce", utc=True).dt.tz_localize(None)
        stamps = stamps.dt.floor("us")  # finer digits are dropped, never an error
        return pa.array(stamps.to_numpy(dtype="datetime64[us]"), type=pa.timestamp("us"), from_pandas=True)
    numbers = pd.to_numeric(pd.Series(values), errors="coerce").to_numpy(dtype="float64")
    if kind == "int64":
        # A fractional, infinite or out-of-range value is not a whole number: it becomes a null.
        with np.errstate(invalid="ignore"):
            bad = ~np.isfinite(numbers) | (numbers != np.trunc(numbers)) | (np.abs(numbers) >= 2.0**63)
        numbers = np.where(bad, np.nan, numbers)
        return pc.cast(pa.array(numbers, from_pandas=True), pa.int64())
    return pa.array(numbers, from_pandas=True)




def write_raw_file(
    refs: list,
    out_path: Path,
    meta: dict[str, str],
    row_group_rows: int,
    progress: Callable[[int, int], None] | None = None,
) -> dict:
    """Stitch the record and write it row group by row group to ``out_path``; returns the file's facts.

    Runs in the worker process (or a test thread). The stitched frame is the one copy of the record;
    every output row group is built from a slice and released before the next.
    """
    import numpy as np
    import pandas as pd
    import pyarrow as pa
    import pyarrow.parquet as pq

    from . import stitch

    raw, _segments, missing = stitch.stitch_raw(refs)
    if missing:
        raise BuildError(mcp_step_table.NOT_READY)
    total = len(raw)
    if total == 0:
        raise BuildError("This cell has no recorded rows.")
    clock = mcp_step_table.test_clock_s(raw)
    segments = mcp_step_table.segment_codes(raw)
    cycle_numbers = pd.to_numeric(raw["cycle"], errors="coerce").to_numpy(dtype="float64") if "cycle" in raw else np.zeros(total)

    present: list[tuple[str, str, str, str]] = []
    for name, unit, meaning, kind in COLUMNS:
        if name in ("test_time_s", "source_position", "kind", "mode"):
            present.append((name, unit, meaning, kind))
        elif any(raw_name in raw and file_name == name for raw_name, file_name in _COPY.items()):
            present.append((name, unit, meaning, kind))
    arrow_types = {"float64": pa.float64(), "int64": pa.int64(), "string": pa.string(), "timestamp": pa.timestamp("us")}
    units = {name: unit for name, unit, _m, _k in present if unit}
    schema = pa.schema(
        [pa.field(name, arrow_types[kind]) for name, _u, _m, kind in present],
        metadata={
            **{key.encode(): value.encode() for key, value in meta.items()},
            b"cellxplorer_units": json.dumps(units, sort_keys=True).encode(),
        },
    )
    reverse = {file_name: raw_name for raw_name, file_name in _COPY.items()}

    boundaries = np.flatnonzero(cycle_numbers[1:] != cycle_numbers[:-1]) + 1 if total > 1 else np.array([], dtype=int)
    cuts = [0]
    limit = max(1, row_group_rows)
    while cuts[-1] < total:
        target = cuts[-1] + limit
        if target >= total:
            cuts.append(total)
            break
        index = int(np.searchsorted(boundaries, target))
        cut = int(boundaries[index]) if index < len(boundaries) else total
        # Prefer a cycle boundary, but never let one group grow beyond twice the target.
        cuts.append(min(cut, cuts[-1] + 2 * limit))

    out_path.parent.mkdir(parents=True, exist_ok=True)
    cycles_seen: list[float] = []
    written = 0
    try:
        with pq.ParquetWriter(str(out_path), schema, compression="zstd") as writer:
            for begin, end in zip(cuts[:-1], cuts[1:]):
                part = raw.iloc[begin:end]
                arrays = []
                for name, _unit, _meaning, kind in present:
                    if name == "test_time_s":
                        arrays.append(to_arrow(clock[begin:end], kind))
                    elif name == "source_position":
                        arrays.append(to_arrow(segments[begin:end] + 1, kind))
                    elif name == "kind":
                        arrays.append(to_arrow(mcp_step_table.row_kinds(part), kind))
                    elif name == "mode":
                        arrays.append(
                            to_arrow(
                                mcp_step_table.row_modes(part["status"])
                                if "status" in part
                                else np.full(len(part), None, dtype=object),
                                kind,
                            )
                        )
                    else:
                        arrays.append(to_arrow(part[reverse[name]].to_numpy(), kind))
                writer.write_table(pa.Table.from_arrays(arrays, schema=schema), row_group_size=max(1, end - begin))
                written += end - begin
                if progress is not None:
                    progress(written, total)
    except BaseException:
        out_path.unlink(missing_ok=True)
        raise
    positive = cycle_numbers[np.isfinite(cycle_numbers) & (cycle_numbers > 0)]
    return {
        "rows": int(total),
        "first_cycle": int(positive.min()) if len(positive) else None,
        "last_cycle": int(positive.max()) if len(positive) else None,
        "columns": [name for name, _u, _m, _k in present],
        "row_groups": len(cuts) - 1,
    }


def _cache_root() -> Path:
    from . import cache

    return Path(cache.CACHE_DIR)


def _worker_main(
    conn, refs: list[tuple[str, str]], out_path: str, meta: dict, row_group_rows: int, cache_root: str | None = None
) -> None:
    """Entry point of the build process: low priority, dies with its parent, reports through ``conn``."""
    # Priority first: the heavy imports below (pandas, pyarrow) already run at the lowered priority.
    from . import process_priority

    process_priority.install_parent_death_watchdog()
    process_priority.apply_background_process_priority()
    from . import cache as cache_module, stitch

    if cache_root:
        cache_module.CACHE_DIR = Path(cache_root)  # the parent's cache, whatever the child's environment says
    try:
        facts = write_raw_file(
            [stitch.CachedSourceRef(h, v) for h, v in refs],
            Path(out_path),
            meta,
            row_group_rows,
            lambda done, total: conn.send(("progress", done, total)),
        )
        conn.send(("done", facts))
    except BuildError as error:
        conn.send(("error", str(error)))
    except MemoryError:
        conn.send(("error", "This cell's record is too large to prepare on this computer."))
    except Exception:
        logger.exception("MCP raw data build failed")
        conn.send(("error", "The file could not be prepared because of an internal error; the details are in the CellXplorer log."))
    finally:
        conn.close()


# --------------------------------------------------------------- build state


@dataclass
class Build:
    cell_id: int
    signature: str
    path: Path
    tmp: Path
    job_id: int
    token: str
    state: str = "running"  # running | done | failed | cancelled
    facts: dict | None = None
    error: str | None = None
    completed: float = 0.0
    total: float = 0.0
    waiters: int = 0
    finished_at: float | None = None
    process: Any = field(default=None, repr=False)
    cancel: threading.Event = field(default_factory=threading.Event, repr=False)


_cond = threading.Condition()
_builds: dict[int, Build] = {}
_known: dict[str, dict] = {}
# When each file was last returned (epoch seconds), so a reuse never rewrites the Parquet file.
_returned: dict[str, float] = {}
LEDGER_NAME = "returned.json"
LEDGER_SAVE_SECONDS = 3600.0
_ledger_loaded = False
# (cell, signature) -> (when, message) of a deterministic build failure, answered again without rebuilding.
_failures: dict[tuple[int, str], tuple[float, str]] = {}
PENDING_NAME = "purge-pending.json"
LOGGED_LIMIT = 2000
_logged: dict[tuple[str, int], None] = {}
_local = threading.local()
_clock: Callable[[], float] = time.monotonic


def reset_for_tests() -> None:
    global _clock, _ledger_loaded
    with _cond:
        _ledger_loaded = False
        for build in _builds.values():
            build.cancel.set()
        _builds.clear()
        _failures.clear()
        _known.clear()
        _returned.clear()
        _logged.clear()
        _cond.notify_all()
    _clock = time.monotonic
    _local.note = None


def _running() -> list[Build]:
    return [b for b in _builds.values() if b.state == "running"]


def _purge_locked() -> None:
    cutoff = _clock() - KEEP_FINISHED_SECONDS
    for key in [k for k, b in _builds.items() if b.state != "running" and (b.finished_at or 0) < cutoff]:
        del _builds[key]


# ------------------------------------------------------------------- cleanup


def _write_atomic(path: Path, text: str) -> None:
    tmp = path.with_name(f"{path.name}.tmp-{uuid.uuid4().hex[:8]}")
    try:
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def _save_ledger(directory: Path) -> None:
    if not directory.exists():
        return  # the folder was purged: a save must not bring it back
    try:
        with _cond:
            text = json.dumps(_returned)
        _write_atomic(directory / LEDGER_NAME, text)
    except OSError:
        logger.warning("Could not save the raw data ledger", exc_info=True)


def _load_ledger(directory: Path) -> None:
    try:
        stored = json.loads((directory / LEDGER_NAME).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    if isinstance(stored, dict):
        with _cond:
            for name, stamp in stored.items():
                # Only files that still exist: a deleted file's entry must not come back from disk.
                if not isinstance(name, str) or not (directory / name).exists():
                    continue
                if isinstance(stamp, (int, float)) and stamp > _returned.get(name, 0.0):
                    _returned[name] = float(stamp)


def mark_returned(path: Path) -> None:
    """Note that ``path`` was handed to the assistant now (memory; saved at most hourly and at builds)."""
    global _ledger_loaded
    if not _ledger_loaded:
        # After a restart the memory is empty: merge the saved ledger before the first save replaces it.
        _load_ledger(path.parent)
        _ledger_loaded = True
    now = time.time()
    with _cond:
        previous = _returned.get(path.name)
        _returned[path.name] = now
    if previous is None or now - previous > LEDGER_SAVE_SECONDS:
        _save_ledger(path.parent)


def last_returned(path: Path, mtime: float) -> float:
    with _cond:
        return max(mtime, _returned.get(path.name, 0.0))


def _entries(directory: Path) -> list[tuple[Path, float, int]]:
    out = []
    try:
        for entry in os.scandir(directory):
            if entry.is_file() and entry.name not in (LEDGER_NAME, PENDING_NAME):
                info = entry.stat()
                out.append((Path(entry.path), info.st_mtime, info.st_size))
    except OSError:
        pass
    return out


def _delete(path: Path) -> None:
    for target in (path, sidecar_path(path) if path.suffix == ".parquet" else None):
        if target is not None:
            try:
                target.unlink(missing_ok=True)
            except OSError:
                logger.warning("Could not remove %s", target, exc_info=True)
    with _cond:
        _known.pop(str(path), None)
        _returned.pop(path.name, None)


def cleanup_before_build(directory: Path, now: float | None = None) -> None:
    """Only called from a build: leftovers of an earlier purge, stale temporary files, files not returned for 14 days."""
    global _ledger_loaded
    now = time.time() if now is None else now
    retry_pending_purge(directory)
    _load_ledger(directory)
    _ledger_loaded = True
    entries = _entries(directory)
    parquet_names = {path.name for path, _m, _s in entries if path.suffix == ".parquet"}
    for path, mtime, _size in entries:
        if ".tmp-" in path.name:
            _delete(path)
        elif path.suffix == ".json" and path.with_suffix(".parquet").name not in parquet_names:
            _delete(path)  # a sidecar whose file never arrived
        elif path.suffix == ".parquet" and now - last_returned(path, mtime) > KEEP_DAYS * 86400:
            _delete(path)


def enforce_budget(directory: Path, keep: Path, budget: int | None = None) -> None:
    """Delete least-recently-returned files until the folder fits; never ``keep``."""
    budget = FOLDER_BYTES if budget is None else budget
    files = [(p, m, s) for p, m, s in _entries(directory) if p.suffix == ".parquet"]
    total = sum(s for _p, _m, s in files)
    for path, _mtime, size in sorted(files, key=lambda item: last_returned(item[0], item[1])):
        if total <= budget:
            break
        if path == keep:
            continue
        _delete(path)
        total -= size


def remove_other_versions(directory: Path, cell_id: int, keep: Path) -> None:
    prefix = f"cell-{cell_id}-"
    for path, _m, _s in _entries(directory):
        if path.suffix == ".parquet" and path.name.startswith(prefix) and path != keep:
            _delete(path)


def _write_pending(directory: Path, names: list[str]) -> None:
    try:
        if names:
            _write_atomic(directory / PENDING_NAME, json.dumps(sorted(names)))
        else:
            (directory / PENDING_NAME).unlink(missing_ok=True)
    except OSError:
        logger.warning("Could not record the raw data files still to delete", exc_info=True)


def _pending(directory: Path) -> list[str]:
    try:
        names = json.loads((directory / PENDING_NAME).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [n for n in names if isinstance(n, str)] if isinstance(names, list) else []


def _unpend(directory: Path, names: list[str]) -> None:
    """Take ``names`` off the purge-pending list (a file now in place is new and must stay)."""
    current = _pending(directory)
    if any(name in current for name in names):
        _write_pending(directory, [n for n in current if n not in names])


def _remove_files(directory: Path, names: list[str]) -> list[str]:
    """Delete ``names`` one by one; returns the names that could not be deleted (logged)."""
    left = []
    for name in names:
        try:
            (directory / name).unlink(missing_ok=True)
        except OSError:
            left.append(name)
            logger.warning("Could not delete the AI raw data file %s (in use?); it is retried later", name, exc_info=True)
    return left


def _finish_purge(directory: Path, names: list[str]) -> None:
    left = _remove_files(directory, names)
    _write_pending(directory, left)
    if not left:
        try:
            directory.rmdir()
        except OSError:
            pass


def retry_pending_purge(directory: Path | None = None) -> None:
    """Delete what an earlier connection-off could not (a file an assistant still had open).

    Called when the connection is turned on and at the start of a build; one small file read, and only
    when a purge left something behind.
    """
    directory = data_dir() if directory is None else directory
    try:
        names = json.loads((directory / PENDING_NAME).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    if isinstance(names, list):
        names = [n for n in names if isinstance(n, str) and "/" not in n and "\\" not in n]
        with _cond:
            for name in names:
                _known.pop(str(directory / name), None)
                _returned.pop(name, None)
        _finish_purge(directory, names)
    else:
        _write_pending(directory, [])


def purge_all() -> None:
    """The connection was turned off: stop a running build and delete the whole folder, once.

    Files are removed one by one, so one locked file does not stop the rest; whatever stays is logged
    and retried when the connection is turned on again and at the next build.
    """
    global _ledger_loaded
    with _cond:
        for build in _running():
            build.cancel.set()
        _cond.notify_all()
        _known.clear()
        _returned.clear()
        _logged.clear()
        _failures.clear()
        _ledger_loaded = False
    directory = data_dir()
    try:
        names = [entry.name for entry in os.scandir(directory) if entry.is_file()]
    except OSError:
        return
    names = [n for n in names if n != PENDING_NAME]
    _finish_purge(directory, names)


# --------------------------------------------------------------- supervising


def _job_progress(build: Build, done: float, total: float) -> None:
    safe_total = max(1, int(total))
    safe_done = max(0, min(int(done), safe_total))
    background_jobs.update_job(
        build.job_id, completed=safe_done, total=safe_total, description=f"Writing rows ({safe_done:,}/{safe_total:,})"
    )
    with _cond:
        build.completed, build.total = safe_done, safe_total
        _cond.notify_all()


def _run_process(build: Build, refs: list[tuple[str, str]], meta: dict) -> dict:
    import multiprocessing

    context = multiprocessing.get_context("spawn")
    parent, child = context.Pipe(duplex=False)
    process = context.Process(
        target=_worker_main, args=(child, refs, str(build.tmp), meta, ROW_GROUP_ROWS, str(_cache_root())), daemon=True, name="mcp-raw-data"
    )
    process.start()
    child.close()
    build.process = process
    result: dict | None = None
    error: str | None = None
    try:
        while True:
            if build.cancel.is_set() or background_jobs.is_cancelled(job_id=build.job_id):
                raise _Cancelled()
            try:
                ready = parent.poll(POLL_SECONDS)
            except (EOFError, OSError):
                break  # the worker's end of the pipe is closed: it has finished (or died)
            if ready:
                try:
                    message = parent.recv()
                except (EOFError, OSError):
                    break
                if message[0] == "progress":
                    _job_progress(build, message[1], message[2])
                elif message[0] == "done":
                    result = message[1]
                elif message[0] == "error":
                    error = message[1]
                continue
            if not process.is_alive():
                try:
                    if parent.poll(0):
                        continue
                except (EOFError, OSError):
                    pass
                break
    finally:
        if process.is_alive():
            process.terminate()
        process.join(10)
        parent.close()
    if error is not None:
        raise BuildError(error)
    if result is None:
        raise BuildError("The file could not be prepared (the build process stopped unexpectedly).", transient=True)
    return result


def _run_thread(build: Build, refs: list[tuple[str, str]], meta: dict) -> dict:
    from . import stitch

    def report(done: int, total: int) -> None:
        if build.cancel.is_set() or background_jobs.is_cancelled(job_id=build.job_id):
            raise _Cancelled()
        _job_progress(build, done, total)

    return write_raw_file(
        [stitch.CachedSourceRef(h, v) for h, v in refs], build.tmp, meta, ROW_GROUP_ROWS, report
    )


class _Cancelled(Exception):
    pass


def _finish(build: Build, state: str, *, facts: dict | None = None, error: str | None = None) -> None:
    with _cond:
        build.state, build.facts, build.error = state, facts, error
        build.finished_at = _clock()
        _cond.notify_all()
    status = {"done": "completed", "failed": "failed", "cancelled": "cancelled"}[state]
    values: dict[str, Any] = {"status": status}
    if state == "done":
        values.update(description="File ready", completed=build.total or 1, total=build.total or 1)
    elif state == "failed":
        values.update(error=error, description="Preparing the file failed")
    background_jobs.update_job(build.job_id, **values)


def _remember_failure(build: Build, message: str) -> None:
    with _cond:
        now = _clock()
        for key in [k for k, (when, _m) in _failures.items() if now - when > FAILURE_MEMORY_SECONDS]:
            del _failures[key]
        _failures[(build.cell_id, build.signature)] = (now, message)


def _check_not_cancelled(build: Build) -> None:
    if build.cancel.is_set() or background_jobs.is_cancelled(job_id=build.job_id):
        raise _Cancelled()


def _supervise(build: Build, refs: list[tuple[str, str]], meta: dict) -> None:
    directory = build.path.parent
    outcome: tuple = ("failed", {"error": "The file could not be prepared because of an internal error; the details are in the CellXplorer log."})
    try:
        directory.mkdir(parents=True, exist_ok=True)
        cleanup_before_build(directory)
        runner = _run_process if RUN_IN_PROCESS else _run_thread
        facts = runner(build, refs, meta)
        _check_not_cancelled(build)
        size = build.tmp.stat().st_size
        facts = {**facts, "size_bytes": size}
        if size > FOLDER_BYTES:
            raise BuildError(
                f"This cell's file would be {human_size(size)}, larger than the "
                f"{human_size(FOLDER_BYTES)} the raw data folder may hold."
            )
        # The sidecar first, then the rename: a file that exists always has its facts next to it.
        sidecar = sidecar_path(build.path)
        _write_atomic(sidecar, json.dumps(facts))
        try:
            _check_not_cancelled(build)  # the connection may have been turned off while the file was written
            os.replace(build.tmp, build.path)
        except PermissionError:
            sidecar.unlink(missing_ok=True)
            raise BuildError(OPEN_ELSEWHERE, transient=True) from None
        except BaseException:
            sidecar.unlink(missing_ok=True)
            raise
        # A file now in place is new: an earlier purge's pending entry for its name must not delete it.
        _unpend(directory, [build.path.name, sidecar.name])
        remove_other_versions(directory, build.cell_id, build.path)
        if not build.path.exists() or build.cancel.is_set():
            raise _Cancelled()  # the folder was purged around the rename: answer like a cancelled build
        mark_returned(build.path)
        enforce_budget(directory, build.path)
        with _cond:
            _known[str(build.path)] = facts
        outcome = ("done", {"facts": facts})
    except _Cancelled:
        outcome = ("cancelled", {})
    except BuildError as error:
        if not error.transient:
            _remember_failure(build, str(error))
        outcome = ("failed", {"error": str(error)})
    except Exception:
        logger.exception("MCP raw data build failed")
    finally:
        # The temporary file goes before the waiting calls are answered, so an answer never leaves it behind.
        try:
            build.tmp.unlink(missing_ok=True)
            # A purge that met the worker's open temp file listed it; it is gone now.
            _unpend(build.path.parent, [build.tmp.name])
        except OSError:
            pass
        _finish(build, outcome[0], **outcome[1])


def _cancel_for_call(build: Build) -> None:
    with _cond:
        alone = build.waiters <= 1
        _cond.notify_all()
    if alone:
        background_jobs.cancel_job_by_token(build.token)
        build.cancel.set()


# ----------------------------------------------------------------- the tool


class RawDataFileInput(_Strict):
    cell_id: int = Field(ge=1, description="The cell (ID from find_samples).")


def reuse_path(cell_id: int, signature: str) -> Path | None:
    """The existing file for this signature, decided by one ``stat`` and nothing else."""
    path = file_path(cell_id, signature)
    try:
        info = path.stat()
    except OSError:
        return None
    return path if info.st_size > 0 else None


def _facts_for(path: Path) -> dict | None:
    """The file's facts from memory or its sidecar; None when neither exists (the file is then rebuilt)."""
    with _cond:
        known = _known.get(str(path))
    if known is not None:
        return known
    try:
        facts = json.loads(sidecar_path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(facts, dict) or not facts.get("rows"):
        return None
    with _cond:
        _known[str(path)] = facts
    return facts


def _read_example(path: Path, facts: dict) -> str:
    cycle = facts.get("first_cycle") or 1
    return (
        "import pandas as pd\n"
        f"df = pd.read_parquet(r\"{path}\", columns=[\"test_time_s\", \"cycle\", \"voltage_v\", \"current_ma\"], "
        f"filters=[(\"cycle\", \">=\", {cycle}), (\"cycle\", \"<=\", {cycle + 9})])"
    )


def _answer(cell_id: int, path: Path, facts: dict, reused: bool, size: int | None = None) -> dict:
    names = facts.get("columns")
    rows = facts.get("rows")
    return {
        "summary": (
            f"{'Existing' if reused else 'New'} raw data file for cell {cell_id}"
            + (f": {rows:,} rows" if rows else "")
            + ". Read it with your own code; do not paste rows into the conversation."
        ),
        "cell_id": cell_id,
        "path": str(path),
        "reused": reused,
        "rows": rows,
        "first_cycle": facts.get("first_cycle"),
        "last_cycle": facts.get("last_cycle"),
        "size_bytes": size if size is not None else facts.get("size_bytes"),
        "columns": column_docs(names),
        "read_example": _read_example(path, facts),
        "note": (
            "The file holds every row of the cell's stitched record at full resolution, sorted by test_time_s, with "
            "row groups ending at cycle boundaries so cycle filters skip the rest. It is only readable by code "
            "running on this computer; the path contains the Windows user folder."
        ),
    }


def take_sent_note() -> str | None:
    """The sent-record text of the call just handled ('skip' for none); read once by ``mcp_tools``."""
    note = getattr(_local, "note", None)
    _local.note = None
    return note


def _log_first(db: Session, cell_id: int) -> bool:
    """One activity entry per cell per session (the scientist sees it in AI activity)."""
    session = mcp_tasks.CURRENT_SESSION.get() or ""
    with _cond:
        if (session, cell_id) in _logged:
            return False
        _logged[(session, cell_id)] = None
        while len(_logged) > LOGGED_LIMIT:
            del _logged[next(iter(_logged))]
    from .activity_log import record_activity

    record_activity(
        db,
        category="cells",
        action="raw_data_file_for_ai",
        message=f"A raw data file of cell {cell_id} was prepared for an AI client.",
        entity_type="cell",
        entity_id=cell_id,
        details={"client": mcp_tasks.CURRENT_CLIENT.get(), "session": session or None},
    )
    db.commit()
    return True


def _get_raw_data_file(db: Session, args: RawDataFileInput) -> dict:
    from ..models import Cell
    from . import analysis_engine as engine

    _local.note = None
    cell = db.get(Cell, args.cell_id)
    if cell is None:
        raise ToolInputError(f"No cell with ID {args.cell_id}.")
    files = [link.file for link in engine.ordered_cell_source_links(cell)]
    refs = engine.current_source_refs(files)
    if not refs:
        raise ToolInputError("This cell has no source files.")
    signature = signature_of(cell.id, refs)
    cell_id = cell.id

    existing = reuse_path(cell_id, signature)
    facts = _facts_for(existing) if existing is not None else None
    if existing is not None and facts is not None:
        mark_returned(existing)  # the 14-day and budget cleanups order by this, not by the file's mtime
        first = _log_first(db, cell_id)
        _local.note = f"raw data file for cell {cell_id}" if first else "skip"
        return _answer(cell_id, existing, facts, True)

    with _cond:
        failed = _failures.get((cell_id, signature))
        if failed is not None and _clock() - failed[0] <= FAILURE_MEMORY_SECONDS:
            raise ToolInputError(failed[1])  # the same data failed a moment ago: no new build
    pending = _pending(file_path(cell_id, signature).parent)
    target = file_path(cell_id, signature)
    if target.name in pending:
        # An earlier turn-off could not delete this name (it was open). Clear it now or say so.
        for victim in (target, sidecar_path(target)):
            try:
                victim.unlink(missing_ok=True)
            except OSError:
                raise ToolInputError(OPEN_ELSEWHERE) from None
        _unpend(target.parent, [target.name, sidecar_path(target).name])

    # Only a build looks at the caches (their size gives the early refusal).
    from . import cache

    estimate = 0
    for ref in refs:
        try:
            estimate += cache.raw_path(ref.file_hash, ref.parser_version).stat().st_size
        except OSError:
            raise ToolInputError(mcp_step_table.NOT_READY) from None
    if estimate > FOLDER_BYTES:
        raise ToolInputError(
            f"This cell's record is about {human_size(estimate)}, larger than the "
            f"{human_size(FOLDER_BYTES)} the raw data folder may hold."
        )
    pairs = [(ref.file_hash, ref.parser_version) for ref in refs]
    path = file_path(cell_id, signature)
    meta = {
        "cellxplorer_cell_id": str(cell_id),
        "cellxplorer_data_signature": signature,
        "cellxplorer_version": config.APP_VERSION,
        "cellxplorer_raw_data_version": str(CONTRACT_VERSION),
    }
    db.close()  # a wait can last minutes: no pooled connection is held through it
    with _cond:
        finished = _builds.get(cell_id)
        if finished is not None and finished.state != "running":
            del _builds[cell_id]  # whatever it built is gone or has no facts any more: build again
    build = _obtain_build(cell_id, signature, path, pairs, meta)
    with _cond:
        state, facts, error = build.state, build.facts, build.error
    if state == "done" and facts is not None:
        first = _log_first(db, cell_id)
        _local.note = f"raw data file for cell {cell_id}" if first else "skip"
        return _answer(cell_id, path, facts, False)
    if state == "cancelled":
        raise ToolInputError("Preparing the file was cancelled in CellXplorer (Activity Center -> Processing).")
    raise ToolInputError(error or "The file could not be prepared.")


def _obtain_build(cell_id: int, signature: str, path: Path, pairs: list, meta: dict) -> Build:
    """Join this cell's build, or start one when no other is running; waits within the call's budget."""
    from . import mcp_tasks

    mcp_tasks.flush_writes()  # Spec 138.4 M5: current before a wait
    call = mcp_calls.current()
    if call is not None:
        call.check()
    wait_limit = WAIT_SECONDS if call is None else min(WAIT_SECONDS, call.budget_left())
    deadline = _clock() + wait_limit
    build: Build | None = None
    joined = False
    hook_id = None
    try:
        with _cond:
            _purge_locked()
            while True:
                existing = _builds.get(cell_id)
                if existing is not None and existing.state == "running" and existing.signature == signature:
                    build = existing
                    break
                others = [b for b in _running() if b.cell_id != cell_id]
                if existing is not None and existing.state == "running":
                    others.append(existing)  # the cell changed under a running build: wait it out
                if not others:
                    if existing is not None and existing.state == "done" and existing.signature == signature and path.exists():
                        return existing
                    # Another call may have finished this very file since we looked: use it, do not build twice.
                    ready = _known.get(str(path)) if reuse_path(cell_id, signature) is not None else None
                    if ready is not None:
                        return Build(cell_id, signature, path, path, 0, "", state="done", facts=ready)
                    build = _start_build(cell_id, signature, path, pairs, meta)
                    break
                if call is not None and call.cancelled:
                    raise mcp_calls.CallCancelled()
                remaining = deadline - _clock()
                if remaining <= 0:
                    raise StillPreparing(
                        cell_id,
                        "Another raw data file is being prepared (only one at a time, to keep CellXplorer fast); "
                        "call get_raw_data_file again in a moment.",
                    )
                _cond.wait(min(remaining, POLL_SECONDS))
            build.waiters += 1
            joined = True
        hook_id = call.add_hook(lambda b=build: _cancel_for_call(b)) if call is not None else None
        last_sent = (-1.0, -1.0)
        with _cond:
            while build.state == "running":
                if call is not None and call.cancelled:
                    break
                if (build.completed, build.total) != last_sent and call is not None:
                    last_sent = (build.completed, build.total)
                    mcp_calls.progress(call, "Preparing the raw data file", build.completed, build.total)
                remaining = deadline - _clock()
                if remaining <= 0:
                    break
                _cond.wait(min(remaining, POLL_SECONDS))
    finally:
        if hook_id is not None and call is not None:
            call.remove_hook(hook_id)
        if build is not None and joined:
            with _cond:
                build.waiters -= 1
    if call is not None and call.cancelled:
        raise mcp_calls.CallCancelled()
    if build.state == "running":
        raise StillPreparing(
            cell_id,
            f"The raw data file is still being prepared (job {build.job_id}); call get_raw_data_file again later.",
            build.completed,
            build.total,
        )
    return build


def _start_build(cell_id: int, signature: str, path: Path, pairs: list, meta: dict) -> Build:
    token = f"mcp-raw-{cell_id}-{uuid.uuid4().hex[:8]}"
    job_id = background_jobs.create_job(
        kind=JOB_KIND,
        title=f"AI raw data file (cell {cell_id})",
        description="Preparing the full record of a cell for an AI client",
        total=1,
        token=token,
    )
    tmp = path.with_name(f"{path.name}.tmp-{uuid.uuid4().hex[:8]}")
    build = Build(cell_id=cell_id, signature=signature, path=path, tmp=tmp, job_id=job_id, token=token)
    _builds[cell_id] = build
    threading.Thread(
        target=_supervise, args=(build, pairs, meta), name="mcp-raw-data", daemon=True
    ).start()
    return build


def _describe(args: RawDataFileInput) -> str:
    return f"Prepare the full recorded data of cell {args.cell_id} as a file for the assistant to read"


RAW_TOOLS: list[dict[str, Any]] = [
    {
        "name": "get_raw_data_file",
        "category": "work",
        "read_only": False,
        "describe": _describe,
        "description": (
            "Return the path of one Parquet file with a cell's full stitched record at full resolution (every row; "
            "test_time_s, cycle, step_index, kind, mode, voltage_v, current_ma, capacities, energies, "
            "source_position; no names, notes or source paths), sorted by time with row groups ending at cycle "
            "boundaries. Read it with your own code on this computer, for example "
            "pandas.read_parquet(path, columns=[...], filters=[('cycle', '>=', 10), ('cycle', '<=', 20)]), and never "
            "paste its rows into the conversation. Only assistants that run code on the scientist's PC can open it "
            "(a cloud sandbox cannot). The first call for a cell prepares the file in the background (seconds to "
            "minutes, shown in Activity Center, one at a time); later calls return it at once with reused true "
            "while the cell's data is unchanged. Files not returned for 14 days are deleted, and all of them when "
            "the AI connection is turned off. The path contains the Windows user folder."
        ),
        "input_model": RawDataFileInput,
        "handler": _get_raw_data_file,
    }
]
