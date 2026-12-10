"""Spec 130: measure network reads against the link's ceiling, in disposable data.

Read-only on the source folder. Uses a fresh temporary CELLXPLORER_DATA and
refuses to run inside a real CellXplorer data root. The report holds counts,
sizes and timings only: never a path, a folder or a file name.

Modes (run in the order given with ``--modes``):

``ceiling``
    Read every byte of every supported source with no hashing and no writes,
    for each thread count (``--threads``, default 1,4,8,16,32) and read size
    (``--chunks-mib``, default 1,4,8). On Windows each file is opened with
    FILE_FLAG_NO_BUFFERING so every configuration crosses the network instead
    of reading the SMB client cache a previous configuration filled; pass
    ``--cached-ceiling`` for ordinary reads.
``inspection``
    ``import_inspection.inspect_files(..., network_io=True, keep_copies=True)``
    on the same files: the sample file's time, the threaded phase, and per
    file the copy-and-hash time and the header-from-copy time.
``ndax-headers``
    Spec 130 B: each `.ndax` header read with the pre-130 buffered reader or
    the read-through reader, alternating per file. The timed read of round 1
    is each file's first (cold); the other reader then reads it again, untimed,
    to check the results match. Later rounds swap the readers (warm).
``workbooks``
    Spec 130 C: each `.xlsx` indexed the pre-130 way (``workbook_format`` then
    ``read_header_metadata(fast_excel_hint=True)``) or through
    ``parsing.index_workbook``, alternating per file, then swapped.
``file-costs``
    Per file, timed one after another: a path ``stat`` and the first open (in
    alternating order, stat first on even files and open first on odd ones),
    ``fstat`` of the open handle, closing it, and a second open. These are the
    per-file costs that bound small-file work on an SMB share. Every source's
    size is read with one ``stat`` before any mode runs, so run this mode on
    enough files that those stats are older than the SMB client's
    file-information cache (about 10 s) when this mode reaches them.
``copy-variants``
    Spec 132.1: the file check's copy-and-hash done three ways (path ``stat``
    before and after, as ``cache.copy_source_to_staging`` does; ``os.fstat`` of
    the ``open()`` handle; ``os.open`` with ``os.fstat`` and ``os.readinto``),
    mixed file by file in one pool of ``--copy-threads`` (default 16) and
    rotated over ``--rounds``. Reports per-step times and counts any file whose
    handle size and date differ from a path ``stat`` taken right after.
``copy-matrix``
    Spec 132.1: each ``--matrix`` item ``variant:threads`` copies every file
    with that copy method and pool size; items are ``--settle-seconds`` apart
    and run in reverse order on alternate rounds.
``phase-reads``
    Spec 132.1: one file at a time, the phase 1/2 header hint and the phase 2
    quick voltage preview, with the time spent in ``open()``, ``stat`` and
    ``fstat`` inside each.

These copy modes read every byte of every file: on a share, use
``--max-file-bytes`` and ``--limit`` to keep the transfer small (a few MB).

The SMB client cache keeps what a mode read, so a mode that runs after
another on the same files is warm. ``--select even|odd`` splits the folder so
the header modes and the inspection can each run cold on their own half.
``--paths-file`` takes one source path per line instead of a folder, for
sources spread over several folders; the list's order is kept.

    python scripts\\benchmark_network_reads.py \\\\server\\share\\folder --modes inspection,ceiling --select even
    python scripts\\benchmark_network_reads.py \\\\server\\share\\folder --modes ndax-headers,workbooks --select odd
"""
from __future__ import annotations

import argparse
import json
import logging
import warnings
import mmap
import os
import shutil
import statistics
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REAL_DATA_ROOTS = (".cellxplorer", ".cellxplorer-beta", ".cellxplorer-alpha")
SUPPORTED_SUFFIXES = (".ndax", ".nda", ".xlsx", ".mpr")
MODES = ("ceiling", "inspection", "ndax-headers", "workbooks", "file-costs", "copy-variants", "copy-matrix", "phase-reads")
MIB = 1 << 20


# ---------------------------------------------------------------------------
# Guards and corpus
# ---------------------------------------------------------------------------


def refuse_real_data_root(path: Path, what: str, *, resolve: bool = True) -> None:
    """Refuse ``path`` inside a real data root.

    ``resolve=False`` compares the absolute path as text: resolving opens the
    path on Windows, which for each source would open every file on the share
    before the cold runs. A share path never lies under the user's home.
    """
    home = Path.home().resolve()
    candidate = path.resolve() if resolve else Path(os.path.abspath(path))
    folded = os.path.normcase(str(candidate))
    for name in REAL_DATA_ROOTS:
        real = os.path.normcase(str(home / name))
        if folded == real or folded.startswith(real.rstrip("\\/") + os.sep):
            raise SystemExit(f"Refusing to use a real CellXplorer data root as the {what}.")


def refuse_report_beside_sources(report: Path, folder: Path | None, paths: list[Path]) -> None:
    """The source folder is read-only: never write the report into it."""
    target = os.path.normcase(os.path.abspath(report))
    roots = {os.path.normcase(os.path.abspath(path.parent)) for path in paths}
    if folder is not None:
        roots.add(os.path.normcase(os.path.abspath(folder)))
    for root in roots:
        if target.startswith(root.rstrip("\\/") + os.sep):
            raise SystemExit("Refusing to write the report into a source folder.")


def listed_corpus(paths_file: Path, select: str, limit: int | None) -> list[Path]:
    lines = paths_file.read_text(encoding="utf-8-sig").splitlines()
    found = [Path(line.strip()) for line in lines
             if line.strip() and Path(line.strip()).suffix.casefold() in SUPPORTED_SUFFIXES]
    return _selected(found, select, limit)


def _selected(found: list[Path], select: str, limit: int | None) -> list[Path]:
    if select == "even":
        found = found[0::2]
    elif select == "odd":
        found = found[1::2]
    return found[:limit] if limit else found


def corpus(folder: Path, select: str, limit: int | None, max_file_bytes: int | None = None) -> list[Path]:
    from backend.app.services.source_paths import source_io_path

    found: list[Path] = []
    stack = [folder]
    while stack:
        current = stack.pop()
        # Long folders need the extended spelling the app uses (source_io_path).
        with os.scandir(source_io_path(current)) as entries:
            for entry in entries:
                if entry.is_dir(follow_symlinks=False):
                    stack.append(Path(entry.path))
                elif entry.is_file(follow_symlinks=False) and Path(entry.name).suffix.casefold() in SUPPORTED_SUFFIXES:
                    # On Windows the listing already carries the size: no extra request.
                    if max_file_bytes is None or entry.stat(follow_symlinks=False).st_size <= max_file_bytes:
                        found.append(Path(entry.path))
    found.sort(key=lambda path: str(path).casefold())
    return _selected(found, select, limit)


def summary(values: list[float]) -> dict:
    if not values:
        return {"count": 0}
    ordered = sorted(values)
    return {
        "count": len(values),
        "total_s": round(sum(values), 3),
        "median_s": round(statistics.median(values), 4),
        "p90_s": round(ordered[min(len(ordered) - 1, int(len(ordered) * 0.9))], 4),
        "max_s": round(ordered[-1], 4),
    }


# ---------------------------------------------------------------------------
# Ceiling
# ---------------------------------------------------------------------------


class _UncachedReader:
    """Whole-file reads that bypass the client cache (Windows FILE_FLAG_NO_BUFFERING)."""

    def __init__(self, chunk: int):
        import ctypes
        from ctypes import wintypes

        self._ctypes = ctypes
        self._kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self._kernel32.CreateFileW.restype = wintypes.HANDLE
        self._kernel32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                                               wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
        self._kernel32.ReadFile.argtypes = [wintypes.HANDLE, wintypes.LPVOID, wintypes.DWORD,
                                            ctypes.POINTER(wintypes.DWORD), wintypes.LPVOID]
        self._kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        self._chunk = chunk
        self._local = threading.local()

    def _buffer(self):
        buffer = getattr(self._local, "buffer", None)
        if buffer is None:
            buffer = mmap.mmap(-1, self._chunk)  # page-aligned, as unbuffered reads require
            self._local.buffer = buffer
            self._local.address = self._ctypes.addressof(self._ctypes.c_char.from_buffer(buffer))
        return self._local.address

    def read(self, path: Path) -> int:
        from ctypes import wintypes

        generic_read, share_all, open_existing = 0x80000000, 0x7, 3
        no_buffering, sequential = 0x20000000, 0x08000000
        handle = self._kernel32.CreateFileW(str(path), generic_read, share_all, None, open_existing,
                                            no_buffering | sequential, None)
        if handle in (None, wintypes.HANDLE(-1).value):
            raise OSError(self._ctypes.get_last_error(), "CreateFileW failed")
        address = self._buffer()
        total = 0
        count = wintypes.DWORD(0)
        try:
            while True:
                if not self._kernel32.ReadFile(handle, address, self._chunk, self._ctypes.byref(count), None):
                    raise OSError(self._ctypes.get_last_error(), "ReadFile failed")
                if not count.value:
                    return total
                total += count.value
        finally:
            self._kernel32.CloseHandle(handle)


def _cached_read(path: Path, chunk: int) -> int:
    buffer = bytearray(chunk)
    total = 0
    with open(path, "rb", buffering=0) as stream:
        while count := stream.readinto(buffer):
            total += count
    return total


def run_ceiling(paths: list[Path], threads: list[int], chunks: list[int], cached: bool) -> list[dict]:
    results = []
    for chunk_mib in chunks:
        chunk = chunk_mib * MIB
        reader = None if cached or os.name != "nt" else _UncachedReader(chunk)
        for thread_count in threads:
            read = (lambda path: _cached_read(path, chunk)) if reader is None else reader.read
            started = time.perf_counter()
            with ThreadPoolExecutor(max_workers=thread_count) as pool:
                total_bytes = sum(pool.map(read, paths))
            seconds = time.perf_counter() - started
            row = {"threads": thread_count, "chunk_mib": chunk_mib, "files": len(paths),
                   "bytes": total_bytes, "seconds": round(seconds, 3),
                   "mb_per_s": round(total_bytes / 1e6 / seconds, 2) if seconds else None,
                   "uncached": reader is not None}
            print(f"  ceiling {thread_count:>2} threads, {chunk_mib} MiB reads: {seconds:8.2f} s, "
                  f"{row['mb_per_s']} MB/s", flush=True)
            results.append(row)
    return results


# ---------------------------------------------------------------------------
# Inspection
# ---------------------------------------------------------------------------


@contextmanager
def _timed(module, name: str, sink: list, label: str):
    original = getattr(module, name)

    def wrapper(*args, **kwargs):
        started = time.perf_counter()
        try:
            return original(*args, **kwargs)
        finally:
            sink.append((label, threading.get_ident(), time.perf_counter() - started))

    setattr(module, name, wrapper)
    try:
        yield
    finally:
        setattr(module, name, original)


def run_inspection(paths: list[Path], sizes: list[int], treat_as_network: Path | None,
                   threads: int | None = None, chunk_mib: int | None = None) -> dict:
    """``threads`` and ``chunk_mib`` override the app's constants for this run only (A2 trials)."""
    from unittest import mock

    from backend.app.services import cache, import_inspection, network_paths, parsing

    calls: list = []
    phases: list[tuple[float, dict]] = []
    with ExitStack() as stack:
        if treat_as_network is not None:
            stack.enter_context(network_paths.treat_as_network(treat_as_network))
        if threads is not None:
            stack.enter_context(mock.patch.object(import_inspection, "NETWORK_INSPECTION_MAX_THREADS", threads))
        if chunk_mib is not None:
            stack.enter_context(mock.patch.object(cache, "_STAGING_COPY_CHUNK_BYTES", chunk_mib * MIB))
        stack.enter_context(_timed(cache, "copy_source_to_staging", calls, "copy_and_hash"))
        stack.enter_context(_timed(parsing, "read_header_metadata", calls, "header_from_copy"))
        stack.enter_context(_timed(parsing, "capture_source_fingerprint", calls, "direct_hash"))
        started = time.perf_counter()
        outcomes = import_inspection.inspect_files(
            [str(path) for path in paths],
            network_io=True,
            keep_copies=True,
            on_phase=lambda values: phases.append((time.perf_counter(), dict(values))),
        )
        total = time.perf_counter() - started
    sample_end = next((at for at, values in phases
                       if values.get("phase") == "sampling" and values.get("phase_current") == 1), started)
    sample_seconds = next((values.get("sample_duration_seconds") for _at, values in phases
                           if values.get("sample_duration_seconds") is not None), None)
    failures = [outcome for outcome in outcomes if outcome.error]
    import_inspection.inspection_copies.discard_all()
    by_label: dict[str, list[float]] = {}
    for label, _thread, seconds in calls:
        by_label.setdefault(label, []).append(seconds)
    size = sum(sizes)  # measured before the run; never stat the share again here
    report = {
        "files": len(paths),
        "bytes": size,
        "failures": len(failures),
        "failure_kinds": sorted({str(outcome.error_kind) for outcome in failures}),
        "total_s": round(total, 3),
        "mb_per_s": round(size / 1e6 / total, 2) if total else None,
        "sample_s": round(sample_seconds, 3) if sample_seconds is not None else None,
        "threaded_phase_s": round(started + total - sample_end, 3),
        "worker_count": min(threads or import_inspection.NETWORK_INSPECTION_MAX_THREADS, len(paths)),
        "copy_chunk_mib": chunk_mib or cache._STAGING_COPY_CHUNK_BYTES // MIB,
        "over_single_read_limit": sum(1 for value in sizes
                                      if value > import_inspection.SINGLE_READ_HEADER_MAX_BYTES),
        "per_file": {label: summary(values) for label, values in sorted(by_label.items())},
    }
    print(f"  inspection ({report['worker_count']} threads, {report['copy_chunk_mib']} MiB): {total:.2f} s ({report['mb_per_s']} MB/s), sample {report['sample_s']} s, "
          f"threaded phase {report['threaded_phase_s']} s, {len(failures)} failures", flush=True)
    return report


# ---------------------------------------------------------------------------
# Header modes (Parts B and C)
# ---------------------------------------------------------------------------


def _alternating(paths: list[Path], first, second, rounds: int) -> dict:
    """Read each file with one of two readers, alternating; then swap."""
    timings: dict[str, list[list[float]]] = {"before": [[] for _ in range(rounds)],
                                             "after": [[] for _ in range(rounds)]}
    mismatches = 0
    errors = 0
    readers = {"before": first, "after": second}
    for round_index in range(rounds):
        for index, path in enumerate(paths):
            label = ("before", "after")[(index + round_index) % 2]
            started = time.perf_counter()
            try:
                result = readers[label](path)
            except Exception as exc:  # noqa: BLE001 - counted, never printed with a path
                result = ("error", type(exc).__name__, str(exc))
                errors += 1
            timings[label][round_index].append(time.perf_counter() - started)
            if round_index == 0:
                other = readers["after" if label == "before" else "before"]
                try:
                    if other(path) != result:
                        mismatches += 1
                except Exception as exc:  # noqa: BLE001
                    if result != ("error", type(exc).__name__, str(exc)):
                        mismatches += 1
    return {
        "files": len(paths),
        "rounds": [{"round": round_index + 1, "cold": round_index == 0,
                    "before": summary(timings["before"][round_index]),
                    "after": summary(timings["after"][round_index])} for round_index in range(rounds)],
        "result_mismatches": mismatches,
        "errors": errors,
    }


def run_ndax_headers(paths: list[Path], rounds: int) -> dict:
    import io
    import zipfile
    from unittest import mock

    from backend.app.services import parsing, range_reads

    ndax = [path for path in paths if path.suffix.casefold() == ".ndax"]

    class Buffered:
        def __init__(self, path):
            self._file = io.open(str(path), "rb")

        def prefetch(self, ranges):
            return None

        def __getattr__(self, name):
            return getattr(self._file, name)

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            self._file.close()

    def before(path):
        with mock.patch.object(parsing.range_reads, "open_read_through", Buffered), \
                mock.patch.object(parsing.range_reads, "zip_member_extents", lambda archive, names: []):
            return parsing._read_ndax_metadata_flat(path)

    def after(path):
        return parsing._read_ndax_metadata_flat(path)

    report = _alternating(ndax, before, after, rounds)
    requests = []
    request_errors = 0
    for path in ndax[: min(len(ndax), 20)]:
        try:
            with range_reads.open_read_through(path) as source, zipfile.ZipFile(source) as archive:
                source.prefetch(range_reads.zip_member_extents(
                    archive, [name for name in archive.namelist() if name.endswith(".xml")]))
                for name in archive.namelist():
                    if name.endswith(".xml"):
                        archive.read(name)
                requests.append(source.requests)
        except Exception:  # noqa: BLE001 - an unreadable file is counted, never printed
            request_errors += 1
    report["read_requests_after"] = summary([float(value) for value in requests])
    report["read_request_errors"] = request_errors
    print(f"  ndax headers: {report['files']} files, {report['result_mismatches']} mismatches", flush=True)
    return report


def run_workbooks(paths: list[Path], rounds: int) -> dict:
    from backend.app.services import neware_excel, parsing

    workbooks = [path for path in paths if path.suffix.casefold() == ".xlsx"]

    def before(path):
        try:
            kind = parsing.workbook_format(path)
        except neware_excel.UnsupportedNewareExcelError:
            return ("unsupported",)
        return kind, parsing.read_header_metadata(path, fast_excel_hint=True)

    def after(path):
        try:
            kind, header = parsing.index_workbook(path, metadata=True)
        except neware_excel.UnsupportedNewareExcelError:
            return ("unsupported",)
        return kind, header

    report = _alternating(workbooks, before, after, rounds)
    print(f"  workbooks: {report['files']} files, {report['result_mismatches']} mismatches", flush=True)
    return report


def run_file_costs(paths: list[Path]) -> dict:
    steps: dict[str, list[float]] = {"stat": [], "first_open": [], "fstat_open_handle": [],
                                     "close": [], "second_open": []}
    errors = 0
    for index, path in enumerate(paths):
        stream = None
        try:
            for step in (("stat", "first_open") if index % 2 == 0 else ("first_open", "stat")):
                started = time.perf_counter()
                if step == "stat":
                    os.stat(path)
                else:
                    stream = open(path, "rb", buffering=0)  # noqa: SIM115 - closed below, timed
                steps[step].append(time.perf_counter() - started)
            try:
                started = time.perf_counter()
                os.fstat(stream.fileno())
                steps["fstat_open_handle"].append(time.perf_counter() - started)
            finally:
                started = time.perf_counter()
                stream.close()
                steps["close"].append(time.perf_counter() - started)
            started = time.perf_counter()
            open(path, "rb", buffering=0).close()  # noqa: SIM115
            steps["second_open"].append(time.perf_counter() - started)
        except OSError:
            errors += 1
            if stream is not None and not stream.closed:
                stream.close()
    report = {"files": len(paths), "errors": errors,
              "per_file": {name: summary(values) for name, values in steps.items()}}
    medians = ", ".join(f"{name} {report['per_file'][name].get('median_s', 0) * 1000:.1f} ms" for name in steps)
    print(f"  file costs (median): {medians}; {errors} errors", flush=True)
    return report


# Spec 132.1: the file check's copy-and-hash, three ways, mixed in one pool.
COPY_VARIANTS = ("path-stats", "lean-open", "handle-stats", "lean-handle", "lean-info")
MATRIX_VARIANTS = COPY_VARIANTS + ("lean-info-exact", "win-minimal", "copyfile2")


def _copy_variant(variant: str, path: Path, staging: Path, chunk: int) -> tuple[dict, tuple]:
    """Copy and hash one file; return per-step seconds and (size, mtime_ns) before/after.

    ``path-stats`` repeats ``cache.copy_source_to_staging``: path ``stat``,
    ``open(..., buffering=0)``, ``readinto`` loop, path ``stat``.
    ``handle-stats`` opens the same way and takes both checks from the open
    handle with ``os.fstat``. ``lean-handle`` uses ``os.open`` (no implicit
    ``fstat``), ``os.fstat``, ``os.readinto`` and ``os.fstat`` again.
    ``lean-open`` keeps the path ``stat`` checks of ``path-stats`` but opens
    with ``os.open`` and reads with ``os.readinto``. ``lean-info`` opens the
    same way, takes the check before from ``GetFileInformationByHandleEx``
    (basic and standard information) and the check after from a path ``stat``.
    """
    import hashlib

    from backend.app.services.source_paths import source_io_path

    steps: dict[str, float] = {}
    clock = time.perf_counter
    digest = hashlib.sha256()
    buffer = bytearray(chunk)
    view = memoryview(buffer)
    io_path = source_io_path(path)
    path = io_path  # path stats use the same long-path spelling as the app
    with open(staging, "xb") as writer:
        if variant == "path-stats":
            t = clock(); before = path.stat(); steps["check_before"] = clock() - t
            t = clock(); reader = open(io_path, "rb", buffering=0); steps["open"] = clock() - t  # noqa: SIM115
            t = clock()
            with reader:
                while count := reader.readinto(buffer):
                    digest.update(view[:count])
                    writer.write(view[:count])
            steps["read"] = clock() - t
            t = clock(); after = path.stat(); steps["check_after"] = clock() - t
        elif variant == "lean-open":
            flags = os.O_RDONLY | getattr(os, "O_BINARY", 0)
            t = clock(); before = path.stat(); steps["check_before"] = clock() - t
            t = clock(); fd = os.open(io_path, flags); steps["open"] = clock() - t
            try:
                t = clock()
                while count := os.readinto(fd, buffer):
                    digest.update(view[:count])
                    writer.write(view[:count])
                steps["read"] = clock() - t
            finally:
                t = clock(); os.close(fd); steps["close"] = clock() - t
            t = clock(); after = path.stat(); steps["check_after"] = clock() - t
        elif variant == "lean-info":
            flags = os.O_RDONLY | getattr(os, "O_BINARY", 0)
            t = clock(); fd = os.open(io_path, flags); steps["open"] = clock() - t
            try:
                t = clock(); before = _handle_info(fd); steps["check_before"] = clock() - t
                t = clock()
                while count := os.readinto(fd, buffer):
                    digest.update(view[:count])
                    writer.write(view[:count])
                steps["read"] = clock() - t
            finally:
                t = clock(); os.close(fd); steps["close"] = clock() - t
            t = clock(); after = path.stat(); steps["check_after"] = clock() - t
        elif variant == "lean-info-exact":
            # As lean-info, but reads exactly the size the open returned, in
            # requests of up to 8 MiB, with no final empty read at the end.
            flags = os.O_RDONLY | getattr(os, "O_BINARY", 0)
            t = clock(); fd = os.open(io_path, flags); steps["open"] = clock() - t
            try:
                t = clock(); before = _handle_info(fd); steps["check_before"] = clock() - t
                t = clock()
                remaining = before.st_size
                big = memoryview(bytearray(max(1, min(remaining, 8 * MIB))))
                while remaining > 0:
                    count = os.readinto(fd, big[:min(remaining, len(big))])
                    if not count:
                        break
                    digest.update(big[:count])
                    writer.write(big[:count])
                    remaining -= count
                steps["read"] = clock() - t
            finally:
                t = clock(); os.close(fd); steps["close"] = clock() - t
            t = clock(); after = path.stat(); steps["check_after"] = clock() - t
        elif variant == "win-minimal":
            # CreateFileW asking only for read-data and read-attributes access,
            # sequential-scan hint, handle information, exact-size ReadFile.
            api = _win_read_api()
            t = clock()
            handle = api.CreateFileW(str(io_path), 0x0001 | 0x0080 | 0x00100000, 0x7, None, 3,
                                     0x08000000, None)
            if handle == api.INVALID:
                raise api.error()
            steps["open"] = clock() - t
            try:
                t = clock(); before = _handle_info_raw(handle); steps["check_before"] = clock() - t
                t = clock()
                remaining = before.st_size
                big = bytearray(max(1, min(remaining, 8 * MIB)))
                cbuf = (api.c_char * len(big)).from_buffer(big)
                got = api.DWORD()
                while remaining > 0:
                    want = min(remaining, len(big))
                    if not api.ReadFile(handle, cbuf, want, api.byref(got), None):
                        raise api.error()
                    if not got.value:
                        break
                    piece = memoryview(big)[:got.value]
                    digest.update(piece)
                    writer.write(piece)
                    remaining -= got.value
                del cbuf
                steps["read"] = clock() - t
            finally:
                t = clock(); api.CloseHandle(handle); steps["close"] = clock() - t
            t = clock(); after = path.stat(); steps["check_after"] = clock() - t
        elif variant == "copyfile2":
            import _winapi

            t = clock(); before = path.stat(); steps["check_before"] = clock() - t
            writer.close()
            os.unlink(staging)
            t = clock(); _winapi.CopyFile2(str(io_path), str(staging), 0); steps["open"] = clock() - t
            t = clock()
            with open(staging, "rb") as local:
                while count := local.readinto(buffer):
                    digest.update(view[:count])
            steps["read"] = clock() - t
            t = clock(); after = path.stat(); steps["check_after"] = clock() - t
        elif variant == "handle-stats":
            t = clock(); reader = open(io_path, "rb", buffering=0); steps["open"] = clock() - t  # noqa: SIM115
            with reader:
                t = clock(); before = os.fstat(reader.fileno()); steps["check_before"] = clock() - t
                t = clock()
                while count := reader.readinto(buffer):
                    digest.update(view[:count])
                    writer.write(view[:count])
                steps["read"] = clock() - t
                t = clock(); after = os.fstat(reader.fileno()); steps["check_after"] = clock() - t
                t = clock()
            steps["close"] = clock() - t
        else:
            flags = os.O_RDONLY | getattr(os, "O_BINARY", 0)
            t = clock(); fd = os.open(io_path, flags); steps["open"] = clock() - t
            try:
                t = clock(); before = os.fstat(fd); steps["check_before"] = clock() - t
                t = clock()
                while count := os.readinto(fd, buffer):
                    digest.update(view[:count])
                    writer.write(view[:count])
                steps["read"] = clock() - t
                t = clock(); after = os.fstat(fd); steps["check_after"] = clock() - t
            finally:
                t = clock(); os.close(fd); steps["close"] = clock() - t
    steps["total"] = sum(steps.values())
    return steps, ((before.st_size, before.st_mtime_ns), (after.st_size, after.st_mtime_ns))


@__import__("functools").cache
def _handle_info_api():
    import ctypes

    class Basic(ctypes.Structure):
        _fields_ = [("creation", ctypes.c_longlong), ("access", ctypes.c_longlong),
                    ("write", ctypes.c_longlong), ("change", ctypes.c_longlong),
                    ("attributes", ctypes.c_ulong)]

    class Standard(ctypes.Structure):
        _fields_ = [("allocation", ctypes.c_longlong), ("end_of_file", ctypes.c_longlong),
                    ("links", ctypes.c_ulong), ("delete_pending", ctypes.c_bool),
                    ("directory", ctypes.c_bool)]

    return ctypes.WinDLL("kernel32", use_last_error=True), Basic, Standard


def _handle_info(fd: int):
    """Size and last-write time of an open handle without ``os.fstat``.

    ``GetFileInformationByHandleEx`` FileBasicInfo and FileStandardInfo; the
    result mimics the two ``stat_result`` fields the file check compares.
    """
    import ctypes
    import msvcrt
    from types import SimpleNamespace

    kernel32, Basic, Standard = _handle_info_api()
    handle = ctypes.c_void_p(msvcrt.get_osfhandle(fd))
    basic, standard = Basic(), Standard()
    if not kernel32.GetFileInformationByHandleEx(handle, 0, ctypes.byref(basic), ctypes.sizeof(basic)):
        raise ctypes.WinError(ctypes.get_last_error())
    if not kernel32.GetFileInformationByHandleEx(handle, 1, ctypes.byref(standard), ctypes.sizeof(standard)):
        raise ctypes.WinError(ctypes.get_last_error())
    return SimpleNamespace(st_size=standard.end_of_file,
                           st_mtime_ns=(basic.write - 116444736000000000) * 100)


@__import__("functools").cache
def _win_read_api():
    import ctypes
    from ctypes import wintypes
    from types import SimpleNamespace

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateFileW.restype = wintypes.HANDLE
    kernel32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                                     wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    kernel32.ReadFile.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD,
                                  ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.GetFileInformationByHandleEx.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p,
                                                      wintypes.DWORD]
    return SimpleNamespace(
        CreateFileW=kernel32.CreateFileW, ReadFile=kernel32.ReadFile, CloseHandle=kernel32.CloseHandle,
        GetFileInformationByHandleEx=kernel32.GetFileInformationByHandleEx,
        INVALID=wintypes.HANDLE(-1).value, DWORD=wintypes.DWORD, byref=ctypes.byref, c_char=ctypes.c_char,
        error=lambda: ctypes.WinError(ctypes.get_last_error()),
    )


def _handle_info_raw(handle):
    import ctypes
    from types import SimpleNamespace

    api = _win_read_api()
    _kernel32, Basic, Standard = _handle_info_api()
    basic, standard = Basic(), Standard()
    if not api.GetFileInformationByHandleEx(handle, 0, ctypes.byref(basic), ctypes.sizeof(basic)):
        raise api.error()
    if not api.GetFileInformationByHandleEx(handle, 1, ctypes.byref(standard), ctypes.sizeof(standard)):
        raise api.error()
    return SimpleNamespace(st_size=standard.end_of_file,
                           st_mtime_ns=(basic.write - 116444736000000000) * 100)


class _OpenStatMeter:
    """Counts and times every ``open`` and ``stat`` made while active (one thread at a time)."""

    def __init__(self):
        self.calls: dict[str, list[float]] = {"open": [], "stat": [], "fstat": []}

    @contextmanager
    def active(self):
        import builtins
        import io

        real_open, real_stat, real_fstat = builtins.open, os.stat, os.fstat

        def timed(name, func):
            def wrapper(*args, **kwargs):
                started = time.perf_counter()
                try:
                    return func(*args, **kwargs)
                finally:
                    self.calls[name].append(time.perf_counter() - started)
            return wrapper

        builtins.open = io.open = timed("open", real_open)
        os.stat = timed("stat", real_stat)
        os.fstat = timed("fstat", real_fstat)
        try:
            yield self
        finally:
            builtins.open = io.open = real_open
            os.stat, os.fstat = real_stat, real_fstat


def run_phase_reads(paths: list[Path], settle: float) -> dict:
    """Phase 1/2 header hints and the phase 2 quick voltage preview, one file at a time.

    Per file: total time, and how many ``open``/``stat``/``fstat`` calls it
    made and how long they took (the rest is reads and computation).
    """
    from backend.app.routers import files as files_router
    from backend.app.services import import_file_hints

    def hint(path: Path):
        import_file_hints.inspect_header_hint(str(path))

    def preview(path: Path):
        files_router.quick_import_voltage_preview(files_router.ImportQuickVoltagePreviewRequest(
            source_path=str(path), voltage_x_axis="time"))

    report: dict = {}
    for name, action in (("header_hint", hint), ("quick_voltage_preview", preview)):
        time.sleep(settle)
        totals, counts, spent, errors = [], {"open": [], "stat": [], "fstat": []}, {"open": [], "stat": [], "fstat": []}, 0
        for path in paths:
            meter = _OpenStatMeter()
            started = time.perf_counter()
            try:
                with meter.active():
                    action(path)
            except Exception:  # noqa: BLE001 - a failed preview still counts its requests
                errors += 1
            totals.append(time.perf_counter() - started)
            for kind, values in meter.calls.items():
                counts[kind].append(len(values))
                spent[kind].append(sum(values))
        report[name] = {
            "files": len(paths), "errors": errors, "total": summary(totals),
            "calls_per_file": {k: statistics.median(v) if v else 0 for k, v in counts.items()},
            "time_in_calls": {k: summary(v) for k, v in spent.items()},
        }
        parts = ", ".join(f"{k} x{report[name]['calls_per_file'][k]:g} {report[name]['time_in_calls'][k].get('median_s', 0) * 1000:.0f} ms"
                          for k in counts)
        print(f"  {name}: median {report[name]['total']['median_s'] * 1000:.0f} ms per file; {parts}; "
              f"{errors} errors", flush=True)
    return report


def run_copy_matrix(paths: list[Path], configs: list[tuple[str, int]], rounds: int, settle: float) -> dict:
    """Each config (variant, threads) copies the whole slice; wall time per config.

    Configs run one after another, ``settle`` seconds apart so the SMB
    client's listing and file-information caches (about 10 s) have expired,
    and the order is reversed on alternate rounds to spread link drift.
    """
    staging_root = Path(tempfile.mkdtemp(prefix="cxr-matrix-"))
    results: dict = {"files": len(paths), "settle_s": settle, "runs": []}
    try:
        for round_index in range(rounds):
            order = configs if round_index % 2 == 0 else list(reversed(configs))
            for variant, threads in order:
                time.sleep(settle)
                steps_all: dict[str, list[float]] = {}
                errors: dict[str, int] = {}
                mismatches = 0
                lock = threading.Lock()

                def one(index: int) -> None:
                    nonlocal mismatches
                    staging = staging_root / f"{variant}-{threads}-{round_index}-{index}"
                    try:
                        steps, (before, after) = _copy_variant(variant, paths[index], staging, 1 << 20)
                    except OSError as exc:
                        with lock:
                            kind = _private_failure(exc)
                            errors[kind] = errors.get(kind, 0) + 1
                        return
                    finally:
                        try:
                            staging.unlink()
                        except OSError:
                            pass
                    with lock:
                        mismatches += 0 if before == after else 1
                        for name, value in steps.items():
                            steps_all.setdefault(name, []).append(value)

                started = time.perf_counter()
                with ThreadPoolExecutor(max_workers=threads) as pool:
                    list(pool.map(one, range(len(paths))))
                wall = time.perf_counter() - started
                run = {"round": round_index + 1, "variant": variant, "threads": threads,
                       "wall_s": round(wall, 3), "errors": errors, "changed_during_read": mismatches,
                       "per_file": {name: summary(values) for name, values in steps_all.items()}}
                results["runs"].append(run)
                medians = ", ".join(f"{n} {run['per_file'][n]['median_s'] * 1000:.0f}" for n in run["per_file"])
                print(f"  r{round_index + 1} {variant:16s} x{threads:<4d} wall {wall:6.2f} s; "
                      f"median ms: {medians}; errors {sum(errors.values())}", flush=True)
    finally:
        shutil.rmtree(staging_root, ignore_errors=True)
    return results


def run_copy_variants(paths: list[Path], threads: int, rounds: int, chunk: int) -> dict:
    """Each file is copied once per round by one variant, rotating across rounds.

    The variants share one thread pool and one link state, file by file, so
    round 1 times each variant on a quarter of the files read cold. After every
    copy the file's path ``stat`` is taken once more and compared with the
    variant's handle values: a handle check is only usable if it agrees.
    """
    staging_root = Path(tempfile.mkdtemp(prefix="cxr-copy-"))
    report: dict = {"threads": threads, "chunk_bytes": chunk, "rounds": []}
    try:
        for round_index in range(rounds):
            per_variant: dict[str, dict[str, list[float]]] = {v: {} for v in COPY_VARIANTS}
            mismatches = {v: 0 for v in COPY_VARIANTS}
            changed = {v: 0 for v in COPY_VARIANTS}
            errors = 0
            error_kinds: dict[str, int] = {}
            lock = threading.Lock()

            def one(index: int) -> None:
                nonlocal errors
                variant = COPY_VARIANTS[(index + round_index) % len(COPY_VARIANTS)]
                staging = staging_root / f"{round_index}-{index}"
                try:
                    steps, (before, after) = _copy_variant(variant, paths[index], staging, chunk)
                    from backend.app.services.source_paths import source_io_path

                    reference = source_io_path(paths[index]).stat()
                    agrees = (reference.st_size, reference.st_mtime_ns) == after
                except OSError as exc:
                    with lock:
                        errors += 1
                        kind = _private_failure(exc)
                        error_kinds[kind] = error_kinds.get(kind, 0) + 1
                    return
                finally:
                    try:
                        staging.unlink()
                    except OSError:
                        pass
                with lock:
                    for name, value in steps.items():
                        per_variant[variant].setdefault(name, []).append(value)
                    mismatches[variant] += 0 if agrees else 1
                    changed[variant] += 0 if before == after else 1

            started = time.perf_counter()
            with ThreadPoolExecutor(max_workers=threads) as pool:
                list(pool.map(one, range(len(paths))))
            wall = time.perf_counter() - started
            entry = {"round": round_index + 1, "wall_s": round(wall, 3), "errors": errors,
                     "error_kinds": error_kinds, "variants": {}}
            for variant in COPY_VARIANTS:
                steps = per_variant[variant]
                entry["variants"][variant] = {
                    "files": len(steps.get("total", [])),
                    "handle_vs_path_stat_mismatches": mismatches[variant],
                    "changed_during_read": changed[variant],
                    "per_file": {name: summary(values) for name, values in steps.items()},
                    "sum_total_s": round(sum(steps.get("total", [])), 3),
                }
            report["rounds"].append(entry)
            print(f"  round {round_index + 1}: wall {wall:.1f} s, {errors} errors", flush=True)
            for variant in COPY_VARIANTS:
                data = entry["variants"][variant]["per_file"]
                parts = ", ".join(f"{name} {data[name]['median_s'] * 1000:.0f}" for name in data if data[name])
                print(f"    {variant:13s} median ms: {parts}; mismatches "
                      f"{entry['variants'][variant]['handle_vs_path_stat_mismatches']}", flush=True)
    finally:
        shutil.rmtree(staging_root, ignore_errors=True)
    return report


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------


def _int_list(text: str) -> list[int]:
    return [int(part) for part in text.split(",") if part.strip()]


def main(argv: list[str] | None = None) -> dict:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("folder", type=Path, nargs="?")
    parser.add_argument("--paths-file", type=Path, help="one source path per line, instead of a folder")
    parser.add_argument("--modes", default="ceiling,inspection")
    parser.add_argument("--threads", type=_int_list, default=[1, 4, 8, 16, 32])
    parser.add_argument("--chunks-mib", type=_int_list, default=[1, 4, 8])
    parser.add_argument("--select", choices=("all", "even", "odd"), default="all")
    parser.add_argument("--limit", type=int)
    parser.add_argument("--rounds", type=int, default=2, help="header modes: cold round, then swapped rounds")
    parser.add_argument("--cached-ceiling", action="store_true")
    parser.add_argument("--inspection-threads", type=int, help="A2 trial: override NETWORK_INSPECTION_MAX_THREADS")
    parser.add_argument("--inspection-chunk-mib", type=int, help="A2 trial: override the staging copy read size")
    parser.add_argument("--copy-threads", type=int, default=16, help="copy-variants: pool size")
    parser.add_argument("--matrix", default="path-stats:16,lean-info:16,lean-info:64",
                        help="copy-matrix: variant:threads items, comma-separated")
    parser.add_argument("--skip", type=int, default=0, help="drop this many sources first (a fresh slice)")
    parser.add_argument("--settle-seconds", type=float, default=0.0,
                        help="wait after listing, so the SMB client's ~10 s listing cache has expired")
    parser.add_argument("--max-file-bytes", type=int,
                        help="only sources up to this size, to keep a real-share run's transfer small")
    parser.add_argument("--no-size-pass", action="store_true",
                        help="skip the up-front stat of every source, so the first mode meets them cold")
    parser.add_argument("--treat-as-network", action="store_true",
                        help="local testing: classify the folder as a network location")
    parser.add_argument("--json", type=Path, help="write the report here (counts and timings only)")
    args = parser.parse_args(argv)
    # Library warnings name the files they failed on, and zipfile's warnings
    # name members and local code paths; the report never does.
    logging.disable(logging.CRITICAL)
    warnings.simplefilter("ignore")

    modes = [mode.strip() for mode in args.modes.split(",") if mode.strip()]
    unknown = sorted(set(modes) - set(MODES))
    if unknown:
        raise SystemExit(f"Unknown mode(s): {', '.join(unknown)}")
    if (args.folder is None) == (args.paths_file is None):
        raise SystemExit("Give either a folder or --paths-file.")
    if args.treat_as_network and args.folder is None:
        raise SystemExit("--treat-as-network needs a folder.")
    folder = args.folder
    if os.environ.get("CELLXPLORER_DATA"):
        refuse_real_data_root(Path(os.environ["CELLXPLORER_DATA"]), "data folder")
    temporary = Path(tempfile.mkdtemp(prefix="cxr-"))
    data = temporary / "d"
    refuse_real_data_root(data, "data folder")
    os.environ["CELLXPLORER_DATA"] = str(data)
    sys.path.insert(0, str(ROOT))
    try:
        from backend.app import config

        if Path(config.APP_DATA_DIR).resolve() != data.resolve():
            raise SystemExit("CELLXPLORER_DATA was not honoured; refusing to continue")
        from backend.app.services.source_paths import source_io_path

        if folder is not None:
            refuse_real_data_root(folder, "source folder")
            paths = corpus(folder, args.select, args.limit, args.max_file_bytes)
        else:
            paths = listed_corpus(args.paths_file, args.select, args.limit)
        paths = paths[args.skip:]
        for path in paths:
            refuse_real_data_root(path, "source", resolve=False)
        if not paths:
            raise SystemExit("No supported sources in the folder.")
        if args.json:
            # Resolved: the report is written locally, so this warms no share,
            # and resolving catches short-name spellings of a data root.
            refuse_real_data_root(args.json, "report location")
            refuse_report_beside_sources(args.json, folder, paths)
        sizes = [0 if args.no_size_pass else os.stat(source_io_path(path)).st_size for path in paths]
        counts: dict[str, int] = {}
        for path in paths:
            counts[path.suffix.casefold()] = counts.get(path.suffix.casefold(), 0) + 1
        report: dict = {
            "started": datetime.now().isoformat(timespec="seconds"),
            "select": args.select,
            "corpus": {"files": len(paths), "bytes": sum(sizes), "by_suffix": counts,
                       "median_bytes": int(statistics.median(sizes)), "max_bytes": max(sizes)},
            "modes": {},
        }
        print(f"{len(paths)} files, {sum(sizes) / 1e6:.1f} MB", flush=True)
        if args.settle_seconds:
            time.sleep(args.settle_seconds)
        for mode in modes:
            mode_started = time.perf_counter()
            if mode == "ceiling":
                result = run_ceiling(paths, args.threads, args.chunks_mib, args.cached_ceiling)
            elif mode == "inspection":
                result = run_inspection(paths, sizes, folder if args.treat_as_network else None,
                                        args.inspection_threads, args.inspection_chunk_mib)
            elif mode == "ndax-headers":
                result = run_ndax_headers(paths, args.rounds)
            elif mode == "file-costs":
                result = run_file_costs(paths)
            elif mode == "phase-reads":
                result = run_phase_reads(paths, args.settle_seconds)
            elif mode == "copy-matrix":
                configs = []
                for item in args.matrix.split(","):
                    variant, _, threads = item.strip().partition(":")
                    if variant not in MATRIX_VARIANTS:
                        raise SystemExit(f"Unknown copy variant: {variant}")
                    configs.append((variant, int(threads or 16)))
                result = run_copy_matrix(paths, configs, args.rounds, args.settle_seconds)
            elif mode == "copy-variants":
                result = run_copy_variants(paths, args.copy_threads, args.rounds, 1 << 20)
            else:
                result = run_workbooks(paths, args.rounds)
            report["modes"][mode] = {"wall_s": round(time.perf_counter() - mode_started, 3), "result": result}
        if args.json:
            args.json.write_text(json.dumps(report, indent=2), encoding="utf-8")
        return report
    finally:
        shutil.rmtree(temporary, ignore_errors=True)


def _private_failure(exc: BaseException) -> str:
    """An error summary with no message: messages carry source paths."""
    codes = [f"{name} {value}" for name in ("errno", "winerror")
             if (value := getattr(exc, name, None)) is not None]
    return type(exc).__name__ + (f" ({', '.join(codes)})" if codes else "")


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except BaseException as failure:  # noqa: BLE001 - never print a traceback with a path
        print(f"Benchmark stopped: {_private_failure(failure)}", file=sys.stderr)
        raise SystemExit(2) from None
