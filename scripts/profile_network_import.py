"""Spec 128 P0/P5: profile a whole import of a synthetic corpus, in disposable data.

The corpus is built from the committed golden NDAX fixtures plus a few small
Neware Excel and BioLogic MPR sources. Every file gets its own content hash
(NDAX/XLSX: a ZIP archive comment; MPR: an unused padding byte), and a parity
check proves that the variation changes neither the parsed frame nor the header.

The primary metric is deterministic I/O accounting on the source paths, per
source and per phase: stat calls, opens, path resolutions, full hashes, bytes
read, raw read calls, repositioning seeks and the largest seek distance. An
optional latency model injects a delay per stat/open/seek and a bandwidth cap
on source reads, so a local disk behaves roughly like the owner's SMB share.

Phases: inspection, registration (Stage A, final fingerprint pass, commit
guard, relational write and commit), cache build (per file: hash, parse,
write), apply_import_cache_results, and GET /api/cells (cold and warm
connection, with process read bytes from GetProcessIoCounters).

The script only ever uses a fresh temporary CELLXPLORER_DATA and refuses to
run against a real CellXplorer data root.

    python scripts\\profile_network_import.py --files 300
    python scripts\\profile_network_import.py --files 50 --latency
    python scripts\\profile_network_import.py --source-dir \\\\server\\share\\cells --local
"""
from __future__ import annotations

import argparse
import builtins
import io
import json
import ntpath
import os
import shutil
import statistics
import struct
import sys
import tempfile
import threading
import time
import zipfile
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
SUPPORTED = (".ndax", ".nda", ".xlsx", ".mpr")
FIELDS = ("stat", "open", "resolve", "full_hash", "bytes_read", "read_calls", "seeks", "max_seek", "mmap", "native_reads")


# ---------------------------------------------------------------------------
# I/O accounting and latency model
# ---------------------------------------------------------------------------


class IOAccount:
    """Counts filesystem operations that touch a tracked source path."""

    def __init__(self, latency: dict | None):
        self.tracked: set[str] = set()
        self.latency = latency
        self.lock = threading.Lock()
        self.phase = "setup"
        self.local = threading.local()
        self.records: dict[str, dict[str, dict[str, int]]] = defaultdict(
            lambda: defaultdict(lambda: dict.fromkeys(FIELDS, 0))
        )
        self.fd_keys: dict[int, str] = {}
        self.fd_pos: dict[int, int] = {}
        self.spans: dict[str, dict] = {}

    # Path identity -------------------------------------------------------
    @staticmethod
    def normalize(value) -> str | None:
        try:
            text = os.fspath(value)
        except TypeError:
            return None
        if isinstance(text, bytes):
            text = os.fsdecode(text)
        if text[:8].upper() == "\\\\?\\UNC\\":
            text = "\\\\" + text[8:]
        elif text.startswith("\\\\?\\"):
            text = text[4:]
        return os.path.normcase(os.path.abspath(text))

    def track(self, paths) -> None:
        for path in paths:
            self.tracked.add(self.normalize(path))
            try:
                self.tracked.add(self.normalize(os.path.realpath(path)))
            except OSError:
                pass

    def key(self, value) -> str | None:
        if self.suppressed():
            return None
        normalized = self.normalize(value)
        return normalized if normalized in self.tracked else None

    # Phase and reentrancy --------------------------------------------------
    def current_phase(self) -> str:
        return getattr(self.local, "phase", None) or self.phase

    def suppressed(self) -> bool:
        return getattr(self.local, "depth", 0) > 0

    @contextmanager
    def quiet(self):
        self.local.depth = getattr(self.local, "depth", 0) + 1
        try:
            yield
        finally:
            self.local.depth -= 1

    @contextmanager
    def span(self, name: str):
        previous = getattr(self.local, "phase", None)
        self.local.phase = name
        started = time.perf_counter()
        try:
            yield
        finally:
            ended = time.perf_counter()
            self.local.phase = previous
            with self.lock:
                span = self.spans.setdefault(name, {"calls": 0, "sum_s": 0.0, "start": started, "end": ended})
                span["calls"] += 1
                span["sum_s"] += ended - started
                span["start"] = min(span["start"], started)
                span["end"] = max(span["end"], ended)

    # Recording -------------------------------------------------------------
    def add(self, key: str, field: str, amount: int = 1) -> None:
        with self.lock:
            record = self.records[self.current_phase()][key]
            if field == "max_seek":
                record[field] = max(record[field], amount)
            else:
                record[field] += amount

    def delay(self, kind: str, amount: float = 1.0) -> None:
        if not self.latency:
            return
        scale = self.latency["scale"]
        if kind == "bytes":
            seconds = amount / (self.latency["bandwidth_mb_s"] * 1024 * 1024)
        else:
            seconds = self.latency[f"{kind}_ms"] / 1000.0
        if seconds > 0:
            time.sleep(seconds * scale)

    def stat(self, key: str) -> None:
        self.add(key, "stat")
        self.delay("stat")

    def opened(self, key: str) -> None:
        self.add(key, "open")
        self.delay("open")

    def read(self, key: str, count: int) -> None:
        self.add(key, "read_calls")
        if count > 0:
            self.add(key, "bytes_read", count)
            self.delay("bytes", count)

    def seek(self, key: str, distance: int) -> None:
        if distance:
            self.add(key, "seeks")
            self.add(key, "max_seek", distance)
            self.delay("seek")


class CountingRaw(io.RawIOBase):
    """A raw file whose reads and repositioning seeks are recorded."""

    def __init__(self, raw: io.FileIO, key: str, account: IOAccount):
        super().__init__()
        self._raw, self._key, self._account = raw, key, account
        self._pos = 0

    name = property(lambda self: self._raw.name)
    mode = property(lambda self: self._raw.mode)

    def fileno(self):
        return self._raw.fileno()

    def readable(self):
        return True

    def seekable(self):
        return self._raw.seekable()

    def readinto(self, buffer):
        count = self._raw.readinto(buffer)
        self._account.read(self._key, count or 0)
        self._pos += count or 0
        return count

    def seek(self, offset, whence=0):
        position = self._raw.seek(offset, whence)
        self._account.seek(self._key, abs(position - self._pos))
        self._pos = position
        return position

    def tell(self):
        return self._pos

    def close(self):
        if not self.closed:
            try:
                self._account.fd_keys.pop(self._raw.fileno(), None)
                self._raw.close()
            finally:
                super().close()


def install_accounting(account: IOAccount) -> None:
    """Wrap the stdlib entry points every source reader goes through."""
    real_open = io.open
    real_stat, real_lstat, real_fstat = os.stat, os.lstat, os.fstat
    real_os_open, real_read, real_lseek, real_close = os.open, os.read, os.lseek, os.close
    real_realpath = ntpath.realpath if os.name == "nt" else os.path.realpath

    def counting_open(file, mode="r", buffering=-1, *args, **kwargs):
        key = account.fd_keys.get(file) if isinstance(file, int) else account.key(file)
        if key is None:
            return real_open(file, mode, buffering, *args, **kwargs)
        account.opened(key)
        plain_read = set(mode) <= {"r", "b"} and "b" in mode and not args and not kwargs
        if not plain_read or isinstance(file, int):
            return real_open(file, mode, buffering, *args, **kwargs)
        with account.quiet():
            raw = real_open(file, "rb", buffering=0)
        counting = CountingRaw(raw, key, account)
        account.fd_keys[raw.fileno()] = key
        if buffering == 0:
            return counting
        if buffering < 0:
            buffering = max(min(getattr(raw, "_blksize", 0), 8192 * 1024), io.DEFAULT_BUFFER_SIZE)
        return io.BufferedReader(counting, buffering)

    def counting_stat(path, *args, **kwargs):
        if isinstance(path, int):
            key = None if account.suppressed() else account.fd_keys.get(path)
        else:
            key = account.key(path)
        if key is not None:
            account.stat(key)
        return real_stat(path, *args, **kwargs)

    def counting_lstat(path, *args, **kwargs):
        key = account.key(path)
        if key is not None:
            account.stat(key)
        return real_lstat(path, *args, **kwargs)

    def counting_fstat(fd):
        key = None if account.suppressed() else account.fd_keys.get(fd)
        if key is not None:
            account.stat(key)
        return real_fstat(fd)

    def counting_os_open(path, flags, *args, **kwargs):
        key = account.key(path)
        fd = real_os_open(path, flags, *args, **kwargs)
        if key is not None:
            account.opened(key)
            account.fd_keys[fd] = key
            account.fd_pos[fd] = 0
        return fd

    def counting_read(fd, count):
        data = real_read(fd, count)
        key = account.fd_keys.get(fd)
        if key is not None:
            account.read(key, len(data))
            account.fd_pos[fd] = account.fd_pos.get(fd, 0) + len(data)
        return data

    real_readinto = getattr(os, "readinto", None)

    def counting_readinto(fd, buffer):
        # Spec 132.1's lean reads (``lean_reads.LeanSourceFile``) use os.readinto.
        count = real_readinto(fd, buffer)
        key = account.fd_keys.get(fd)
        if key is not None:
            account.read(key, count)
            account.fd_pos[fd] = account.fd_pos.get(fd, 0) + count
        return count

    def counting_lseek(fd, offset, whence):
        position = real_lseek(fd, offset, whence)
        key = account.fd_keys.get(fd)
        if key is not None:
            account.seek(key, abs(position - account.fd_pos.get(fd, 0)))
            account.fd_pos[fd] = position
        return position

    def counting_close(fd):
        account.fd_keys.pop(fd, None)
        account.fd_pos.pop(fd, None)
        return real_close(fd)

    def counting_realpath(path, *args, **kwargs):
        key = account.key(path)
        if key is not None:
            account.add(key, "resolve")
            account.delay("stat")
        with account.quiet():
            return real_realpath(path, *args, **kwargs)

    io.open = counting_open
    builtins.open = counting_open
    os.stat, os.lstat, os.fstat = counting_stat, counting_lstat, counting_fstat
    os.open, os.read, os.lseek, os.close = counting_os_open, counting_read, counting_lseek, counting_close
    if real_readinto is not None:
        os.readinto = counting_readinto
    if os.name == "nt":
        ntpath.realpath = counting_realpath
    os.path.realpath = counting_realpath


def install_module_accounting(account: IOAccount) -> None:
    """Native readers that bypass the stdlib file objects."""
    from app.services import biologic_mpr, header_io, neware_excel, parsing

    real_compute_hash = parsing.compute_hash

    def counting_hash(path, *args, **kwargs):
        key = account.key(path)
        if key is not None:
            account.add(key, "full_hash")
        return real_compute_hash(path, *args, **kwargs)

    parsing.compute_hash = counting_hash

    from app.services import cache

    real_copy = getattr(cache, "copy_source_to_staging", None)
    if real_copy is not None:
        # Spec 128 staging copy: one sequential read that also computes the digest.
        def counting_copy(source_path, *args, **kwargs):
            result = real_copy(source_path, *args, **kwargs)
            key = account.key(source_path)
            # A source over the copy cap returns None after one stat: no digest.
            if key is not None and result is not None:
                account.add(key, "full_hash")
            return result

        cache.copy_source_to_staging = counting_copy

    for name in ("path_fingerprint",):
        real = getattr(header_io, name)

        def native_stat(path, _real=real):
            key = account.key(path)
            if key is not None:
                account.stat(key)
            with account.quiet():
                return _real(path)

        setattr(header_io, name, native_stat)
    real_handle = header_io.handle_fingerprint

    def native_handle(fd):
        key = account.fd_keys.get(fd)
        if key is not None and not account.suppressed():
            account.stat(key)
        with account.quiet():
            return real_handle(fd)

    header_io.handle_fingerprint = native_handle

    real_mmap_module = biologic_mpr.mmap

    def counting_mmap(fileno, *args, **kwargs):
        key = account.fd_keys.get(fileno)
        mapping = real_mmap_module.mmap(fileno, *args, **kwargs)
        if key is not None:
            account.add(key, "mmap")
        return mapping

    biologic_mpr.mmap = SimpleNamespace(
        mmap=counting_mmap,
        ACCESS_READ=real_mmap_module.ACCESS_READ,
    )

    fast = getattr(neware_excel, "_fastexcel", None)
    if fast is not None:
        real_read_excel = fast.read_excel

        def counting_read_excel(source, *args, **kwargs):
            key = account.key(source) if isinstance(source, (str, os.PathLike)) else None
            if key is not None:
                account.opened(key)
                account.add(key, "native_reads")
                try:
                    size = Path(source).stat().st_size
                except OSError:
                    size = 0
                account.read(key, size)
            with account.quiet():
                return real_read_excel(source, *args, **kwargs)

        fast.read_excel = counting_read_excel


# ---------------------------------------------------------------------------
# Synthetic corpus
# ---------------------------------------------------------------------------

_XLSX_HEADERS = [
    "DataPoint", "Cycle Index", "Step Index", "Step Type", "Time(min)", "Total Time(min)",
    "Current(mA)", "Voltage(V)", "Capacity(mAh)", "Chg. Cap.(mAh)", "DChg. Cap.(mAh)", "Date", "Power(W)",
]
_XLSX_SEGMENTS = [
    (1, 1, "Rest", [0.0, 1.0], [3.50, 3.50], [0.0, 0.0]),
    (1, 2, "CC Chg", [0.0, 1.0, 2.0], [3.50, 3.60, 3.70], [0.0, 1.0, 2.0]),
    (1, 3, "CC DChg", [0.0, 1.0, 2.0], [3.70, 3.40, 3.10], [0.0, 0.9, 1.8]),
    (2, 1, "Rest", [0.0, 1.0], [3.10, 3.10], [0.0, 0.0]),
    (2, 2, "CC Chg", [0.0, 1.0, 2.0], [3.10, 3.50, 3.75], [0.0, 1.0, 2.0]),
    (2, 3, "CC DChg", [0.0, 1.0, 2.0], [3.75, 3.45, 3.15], [0.0, 0.9, 1.8]),
]


def _write_xlsx(path: Path) -> None:
    from openpyxl import Workbook

    base = datetime(2026, 2, 1, 8, 0, 0)
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "record"
    sheet.append(_XLSX_HEADERS)
    total, point = 0.0, 1
    for cycle, step, step_type, times, voltages, capacities in _XLSX_SEGMENTS:
        phase = "charge" if "Chg" in step_type and "DChg" not in step_type else "discharge" if "DChg" in step_type else "rest"
        current = 1.0 if phase == "charge" else -1.0 if phase == "discharge" else 0.0
        for offset, voltage, capacity in zip(times, voltages, capacities):
            sheet.append([
                point, cycle, step, step_type, offset, total + offset, current, voltage, capacity,
                capacity if phase == "charge" else 0.0, capacity if phase == "discharge" else 0.0,
                base + timedelta(minutes=total + offset), abs(current) * voltage / 1000.0,
            ])
            point += 1
        total += times[-1]
    workbook.save(path)


def _write_mpr(path: Path) -> None:
    import tests.biologic_mpr_fixture as fixture

    rows = [
        {"total_time_s": 0.0, "ns": 0, "half_cycle": 0, "mode": 1, "control": 10.0, "q_mAh": 0.0,
         "ewe_v": 3.6, "ece_v": 0.1, "ns_changed": True},
        {"total_time_s": 360.0, "ns": 0, "half_cycle": 0, "mode": 1, "control": 10.0, "q_mAh": 1.0,
         "raw_dq_mAh": 1.0, "ewe_v": 3.8, "ece_v": 0.1},
        {"total_time_s": 360.0, "ns": 1, "half_cycle": 0, "mode": 3, "control": 0.0, "q_mAh": 1.0,
         "ewe_v": 3.8, "ece_v": 0.1, "ns_changed": True},
        {"total_time_s": 420.0, "ns": 1, "half_cycle": 0, "mode": 3, "control": 0.0, "q_mAh": 1.0,
         "ewe_v": 3.7, "ece_v": 0.1},
    ]
    settings = fixture.encode_gcpl_settings(
        [
            {"set_i_c": 0, "current": 10.0, "t1_s": 360.0, "voltage_limit_v": 4.2},
            {"set_i_c": 0, "current": 0.0, "t1_s": 60.0, "rest_duration_s": 60.0},
        ],
        active_mass_mg=1.0, reference_electrode="Ag/AgCl", battery_capacity=1.0, battery_capacity_unit=1,
    )
    fixture.write_gcpl_mpr(path, rows, settings_payload=settings,
                           log_payload=fixture.encode_gcpl_log(ole_timestamp=45000.0), include_log=True)


def _vary_zip(path: Path, index: int) -> None:
    with zipfile.ZipFile(path, "a") as archive:
        archive.comment = f"cellxplorer-profile-{index:06d}".encode("ascii")


def _vary_mpr(path: Path, index: int) -> None:
    """Write the index into unused zero padding of the VMP data header."""
    from app.services.biologic_mpr import MPR_MODULE_HEADER_SIZE, VMP_DATA_RECORD_OFFSET

    data = bytearray(path.read_bytes())
    marker = data.find(b"MODULEVMP data")
    if marker < 0:
        raise RuntimeError("synthetic MPR has no VMP data module")
    payload = marker + MPR_MODULE_HEADER_SIZE
    slot = payload + VMP_DATA_RECORD_OFFSET - 4
    if any(data[slot:slot + 4]):
        raise RuntimeError("synthetic MPR padding is not free")
    data[slot:slot + 4] = struct.pack("<I", index + 1)
    path.write_bytes(bytes(data))


def build_corpus(directory: Path, files: int) -> list[Path]:
    golden = sorted((ROOT / "tests" / "fixtures" / "golden_analysis" / "sources").glob("*.ndax"))
    bases_dir = directory.parent / "bases"
    bases_dir.mkdir(parents=True, exist_ok=True)
    xlsx_base = bases_dir / "neware_export.xlsx"
    mpr_base = bases_dir / "gcpl_channel.mpr"
    _write_xlsx(xlsx_base)
    _write_mpr(mpr_base)
    paths: list[Path] = []
    for index in range(files):
        if index % 25 == 12:
            base, vary = xlsx_base, _vary_zip
        elif index % 25 == 24:
            base, vary = mpr_base, _vary_mpr
        else:
            base, vary = golden[index % len(golden)], _vary_zip
        folder = directory / f"channel-group-{index % 12:02d}"
        folder.mkdir(parents=True, exist_ok=True)
        target = folder / f"cell_{index:05d}_{base.stem}{base.suffix}"
        shutil.copyfile(base, target)
        vary(target, index)
        paths.append(target)
    return paths


def parity_check(paths: list[Path]) -> dict:
    """Prove the hash variation leaves parsed output and header unchanged."""
    import pandas as pd
    from app.services import parsing

    golden_dir = ROOT / "tests" / "fixtures" / "golden_analysis" / "sources"
    bases = {p.name: p for p in golden_dir.glob("*.ndax")}
    bases_dir = paths[0].parents[2] / "bases"
    bases["neware_export.xlsx"] = bases_dir / "neware_export.xlsx"
    bases["gcpl_channel.mpr"] = bases_dir / "gcpl_channel.mpr"
    checked: dict[str, dict] = {}
    hashes = {parsing.compute_hash(path) for path in paths}
    for path in paths:
        base_name = path.name.split("_", 2)[2]
        if base_name in checked or base_name not in bases:
            continue
        base = bases[base_name]
        frame_base = parsing.parse_timeseries(base)
        frame_variant = parsing.parse_timeseries(path)
        frames_equal = frame_base.equals(frame_variant) and frame_base.attrs == frame_variant.attrs
        header_base = parsing.read_header_metadata(base)
        header_variant = parsing.read_header_metadata(path)
        checked[base_name] = {
            "frame_equal": bool(frames_equal),
            "rows": int(len(frame_variant)),
            "header_equal": header_base == header_variant,
            "parser_identity_equal": parsing.parser_identity(base) == parsing.parser_identity(path),
        }
        pd.testing.assert_frame_equal(frame_base, frame_variant)
    ok = all(all(v for k, v in item.items() if k != "rows") for item in checked.values())
    return {"distinct_hashes": len(hashes), "files": len(paths), "bases": checked, "ok": ok and len(hashes) == len(paths)}


# ---------------------------------------------------------------------------
# Measurements
# ---------------------------------------------------------------------------


def process_read_bytes() -> int | None:
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        class IoCounters(ctypes.Structure):
            _fields_ = [(name, ctypes.c_ulonglong) for name in (
                "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
                "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]

        counters = IoCounters()
        kernel32 = ctypes.WinDLL("kernel32")
        kernel32.GetCurrentProcess.restype = wintypes.HANDLE
        kernel32.GetCurrentProcess.argtypes = []
        kernel32.GetProcessIoCounters.argtypes = [wintypes.HANDLE, ctypes.POINTER(IoCounters)]
        kernel32.GetProcessIoCounters.restype = wintypes.BOOL
        if kernel32.GetProcessIoCounters(kernel32.GetCurrentProcess(), ctypes.byref(counters)):
            return int(counters.ReadTransferCount)
        return None
    try:
        import psutil  # type: ignore

        return int(psutil.Process().io_counters().read_bytes)
    except Exception:
        return None


def database_facts() -> dict:
    from app.db import engine

    with engine.connect() as connection:
        def pragma(name):
            return connection.exec_driver_sql(f"PRAGMA {name}").scalar()

        header = connection.exec_driver_sql(
            "SELECT count(*), avg(length(header_meta)), sum(length(header_meta)) FROM source_files"
        ).one()
        return {
            "page_size": pragma("page_size"),
            "page_count": pragma("page_count"),
            "freelist_count": pragma("freelist_count"),
            "auto_vacuum": pragma("auto_vacuum"),
            "cache_size": pragma("cache_size"),
            "temp_store": pragma("temp_store"),
            "mmap_size": pragma("mmap_size"),
            "source_rows": header[0],
            "header_meta_avg_bytes": round(header[1] or 0),
            "header_meta_total_bytes": header[2] or 0,
        }


def add_freelist_bloat(target_ratio: float, header_bytes: int) -> dict:
    """Insert and delete large SourceFile rows so the file carries a freelist."""
    from sqlalchemy import text

    from app.db import engine

    facts = database_facts()
    live_pages = facts["page_count"] - facts["freelist_count"]
    wanted = int(live_pages * target_ratio / max(1e-6, 1 - target_ratio))
    blob = json.dumps({"bloat": "x" * header_bytes})
    rows = max(1, int(wanted * facts["page_size"] / max(1, len(blob))))
    with engine.begin() as connection:
        for index in range(rows):
            connection.execute(
                text(
                    "INSERT INTO source_files (hash, path, filename, size, ext, header_meta, location_status, "
                    "parse_status, capacity_summary_status, created_at) VALUES (:hash, :path, :name, 1, 'ndax', "
                    ":meta, 'online', 'parsed', 'ready', CURRENT_TIMESTAMP)"
                ),
                {"hash": f"bloat{index:059d}", "path": f"C:/bloat/{index}.ndax", "name": f"{index}.ndax", "meta": blob},
            )
    with engine.begin() as connection:
        connection.execute(text("DELETE FROM source_files WHERE hash LIKE 'bloat%'"))
    return {"rows_inserted_then_deleted": rows, **database_facts()}


def measure_list_cells(rounds: int = 3, *, mmap_size: int = 0, picker: bool = False) -> list[dict]:
    """GET /api/cells on a cold and then warm connection; optionally with mmap I/O.

    ``picker`` measures the analysis editor's variant
    (``include_archived=true&include_picker_metadata=true``).
    """
    from sqlalchemy import event

    from app.db import SessionLocal, engine
    from app.routers import library

    engine.dispose()

    def set_mmap(dbapi_connection, _record):
        dbapi_connection.execute(f"PRAGMA mmap_size={int(mmap_size)}")

    if mmap_size:
        event.listen(engine, "connect", set_mmap)
    try:
        return _measure_list_cells(rounds, SessionLocal, library, picker=picker)
    finally:
        if mmap_size:
            event.remove(engine, "connect", set_mmap)
            engine.dispose()


def _measure_list_cells(rounds, SessionLocal, library, *, picker: bool = False) -> list[dict]:
    results = []
    for index in range(rounds):
        before = process_read_bytes()
        started = time.perf_counter()
        session = SessionLocal()
        try:
            rows = (
                library.list_cells(include_archived=True, include_picker_metadata=True, db=session)
                if picker else library.list_cells(db=session)
            )
        finally:
            session.close()
        elapsed = time.perf_counter() - started
        after = process_read_bytes()
        results.append({
            "connection": "cold" if index == 0 else "warm",
            "ms": round(elapsed * 1000, 1),
            "read_mb": round((after - before) / 1024 / 1024, 2) if before is not None and after is not None else None,
            "cells": len(rows),
        })
    return results


def _mean_or_none(values) -> float | None:
    values = list(values)
    return round(statistics.fmean(values), 4) if values else None


def smb_seconds(record: dict, model: dict) -> float:
    """Serial SMB wait implied by one source's I/O counts under the latency model.

    No sleeping is needed: the counts are deterministic, so this estimate is
    exact for the model and instant to compute.
    """
    return (
        (record["stat"] + record["resolve"]) * model["stat_ms"] / 1000.0
        + record["open"] * model["open_ms"] / 1000.0
        + record["seeks"] * model["seek_ms"] / 1000.0
        + record["bytes_read"] / (model["bandwidth_mb_s"] * 1024 * 1024)
    )


def summarize_io(account: IOAccount, paths: list[Path], model: dict) -> dict:
    ext_by_key = {account.normalize(p): p.suffix.lower().lstrip(".") for p in paths}
    summary: dict[str, dict] = {}
    for phase, by_key in account.records.items():
        totals = dict.fromkeys(FIELDS, 0)
        per_ext: dict[str, list[dict]] = defaultdict(list)
        for key, record in by_key.items():
            for field in FIELDS:
                totals[field] = max(totals[field], record[field]) if field == "max_seek" else totals[field] + record[field]
            per_ext[ext_by_key.get(key, "other")].append(record)
        per_source = {}
        for ext, records in sorted(per_ext.items()):
            per_source[ext] = {
                "sources": len(records),
                **{
                    f"{field}_mean": round(statistics.fmean(r[field] for r in records), 2)
                    for field in FIELDS
                },
                **{f"{field}_max": max(r[field] for r in records) for field in FIELDS},
                "smb_s_mean": round(statistics.fmean(smb_seconds(r, model) for r in records), 3),
            }
        summary[phase] = {
            "sources_touched": len(by_key),
            "totals": totals,
            "smb_s_serial": round(sum(smb_seconds(r, model) for r in by_key.values()), 2),
            "per_source": per_source,
        }
    return summary


# ---------------------------------------------------------------------------
# Network classification seam (Spec 128 decision 3)
# ---------------------------------------------------------------------------


@contextmanager
def classify_as_network(root: Path, enabled: bool):
    """Make the production network classifier treat ``root`` as a network location."""
    if not enabled:
        yield False
        return
    try:
        from app.services import network_paths  # Spec 128 seam; absent before P1
    except ImportError:
        network_paths = None
    if network_paths is not None:
        with network_paths.treat_as_network(root):
            yield True
        return
    from app.routers import files

    original = files._is_likely_network_path
    prefix = IOAccount.normalize(root)

    def classifier(path):
        normalized = IOAccount.normalize(path)
        return bool(normalized and normalized.startswith(prefix)) or original(path)

    files._is_likely_network_path = classifier
    try:
        yield True
    finally:
        files._is_likely_network_path = original


# ---------------------------------------------------------------------------
# Run
# ---------------------------------------------------------------------------


def _guard_data_root(data: Path) -> None:
    home = Path.home().resolve()
    resolved = data.resolve()
    for name in (".cellxplorer", ".cellxplorer-beta", ".cellxplorer-alpha"):
        real = home / name
        if resolved == real or real in resolved.parents:
            raise SystemExit(f"Refusing to profile inside a real CellXplorer data root: {real}")


def run(args) -> dict:
    temporary = Path(tempfile.mkdtemp(prefix="cxnet-"))
    data = temporary / "data"
    _guard_data_root(data)
    os.environ["CELLXPLORER_DATA"] = str(data)
    sys.path.insert(0, str(ROOT / "backend"))
    sys.path.insert(0, str(ROOT))
    import app  # noqa: F401  (alias so tests.biologic_mpr_fixture reuses this copy)
    import app.services
    import app.services.biologic_mpr

    sys.modules.setdefault("backend.app", sys.modules["app"])
    sys.modules.setdefault("backend.app.services", sys.modules["app.services"])
    sys.modules.setdefault("backend.app.services.biologic_mpr", sys.modules["app.services.biologic_mpr"])

    from app import config

    if Path(config.APP_DATA_DIR).resolve() != data.resolve():
        raise SystemExit("CELLXPLORER_DATA was not honoured; refusing to continue")

    report: dict = {"args": vars(args), "data_root": "disposable", "started": datetime.now().isoformat(timespec="seconds")}
    try:
        if args.source_dir:
            source_root = Path(args.source_dir)
            paths = sorted(p for p in source_root.rglob("*") if p.suffix.lower() in SUPPORTED and p.is_file())
            if args.files:
                paths = paths[: args.files]
            report["corpus"] = {"kind": "real", "files": len(paths)}
        else:
            source_root = temporary / "share" / "lab-cycler-exports"
            started = time.perf_counter()
            paths = build_corpus(source_root, args.files)
            report["corpus"] = {
                "kind": "synthetic",
                "files": len(paths),
                "bytes": sum(p.stat().st_size for p in paths),
                "by_ext": {ext: sum(1 for p in paths if p.suffix == ext) for ext in SUPPORTED if any(p.suffix == ext for p in paths)},
                "build_s": round(time.perf_counter() - started, 2),
            }
            if not args.skip_parity:
                report["parity"] = parity_check(paths)
                if not report["parity"]["ok"]:
                    raise SystemExit(f"Corpus parity failed: {report['parity']}")

        from app.db import SessionLocal, initialize_database
        from app.routers import files
        from app.services import import_inspection

        status = initialize_database()
        if not status.compatible:
            raise SystemExit("disposable database did not initialize")

        latency = None
        if args.latency:
            latency = {
                "stat_ms": args.stat_ms, "open_ms": args.open_ms, "seek_ms": args.seek_ms,
                "bandwidth_mb_s": args.bandwidth_mb_s, "scale": args.latency_scale,
            }
        report["latency_model"] = latency
        account = IOAccount(latency)
        account.track(paths)
        install_accounting(account)
        install_module_accounting(account)

        timings: dict[str, float] = {}
        network = not args.local
        with classify_as_network(source_root, network) as classified:
            report["network_classified"] = classified
            # Phase: inspection --------------------------------------------------
            account.phase = "inspection"
            started = time.perf_counter()
            outcomes = import_inspection.inspect_files([str(p) for p in paths], network_io=network)
            timings["inspection"] = time.perf_counter() - started
            failures = [o for o in outcomes if o.inspection is None]
            if failures:
                raise SystemExit(f"{len(failures)} sources failed inspection, first: {failures[0].error}")

            # Phase: registration ----------------------------------------------
            account.phase = "registration_other"
            spans = {
                "_prepare_import_source_file": "stage_a",
                "resolve_import_source_path": "stage_a_resolve",
                "_validate_prepared_source_fingerprints": "final_fingerprint",
                "_stat_guard_prepared_sources": "commit_guard",
                "_prepare_import_source_filesystem": "stage_a",
                "_validate_prepared_source_fingerprint": "final_fingerprint",
                "_stat_guard_prepared_source": "commit_guard",
            }
            originals = {}
            for name, label in spans.items():
                function = getattr(files, name, None)
                if function is None:
                    continue
                originals[name] = function

                def wrapped(*a, _function=function, _label=label, **k):
                    with account.span(_label):
                        return _function(*a, **k)

                setattr(files, name, wrapped)
            captured: dict = {}

            def capture_cache_jobs(ids, jobs):
                captured["ids"], captured["jobs"] = dict(ids), list(jobs)
                return {"queued": bool(jobs), "count": len(jobs), "job_id": None, "status": "queued"}

            originals["start_import_cache_jobs"] = files.start_import_cache_jobs
            files.start_import_cache_jobs = capture_cache_jobs
            request = files.ImportCellsRequest(cells=[
                files.ImportCellDraft(
                    staged_name=f"{index:05d}-{outcome.inspection.filename}",
                    source_path=outcome.path,
                    filename=outcome.inspection.filename,
                    inspection={
                        "hash": outcome.inspection.hash,
                        "size": outcome.inspection.size,
                        "mtime_ns": outcome.inspection.mtime_ns,
                    },
                    cell_name=f"Profile cell {index:05d}",
                )
                for index, outcome in enumerate(outcomes)
            ])
            session = SessionLocal()
            started = time.perf_counter()
            try:
                result = files._create_imported_cells_impl(request, session)
            finally:
                session.close()
                for name, function in originals.items():
                    setattr(files, name, function)
            timings["registration"] = time.perf_counter() - started
            report["registered_cells"] = len(result["created"])
            for label in ("stage_a", "final_fingerprint", "commit_guard"):
                span = account.spans.get(label)
                timings[label] = (span["end"] - span["start"]) if span else 0.0
            timings["relational_write_and_commit"] = max(
                0.0, timings["registration"] - timings["stage_a"] - timings["final_fingerprint"] - timings["commit_guard"]
            )

            # Phase: cache build -----------------------------------------------
            if not args.skip_cache_build:
                from app.services import cache, parsing

                account.phase = "cache_build"
                per_file: dict[str, dict] = defaultdict(lambda: {"hash_s": 0.0, "parse_s": 0.0, "write_s": 0.0})
                patched = []

                def timed(module, name, field, path_arg):
                    real = getattr(module, name)

                    def wrapper(*a, **k):
                        started_inner = time.perf_counter()
                        try:
                            return real(*a, **k)
                        finally:
                            # A staged parse reads the copy; book it on the original.
                            source = k["staged_from"][0] if k.get("staged_from") else (a[path_arg] if len(a) > path_arg else None)
                            key = account.normalize(source) if source is not None else "?"
                            with account.lock:
                                per_file[key if field != "write_s" else threading.current_thread().name][field] += (
                                    time.perf_counter() - started_inner
                                )

                    setattr(module, name, wrapper)
                    patched.append((module, name, real))

                timed(parsing, "compute_hash", "hash_s", 0)
                if hasattr(cache, "copy_source_to_staging"):
                    timed(cache, "copy_source_to_staging", "hash_s", 0)
                timed(parsing, "parse_timeseries", "parse_s", 0)
                timed(cache, "_publish_optimized_raw", "write_s", 1)
                timed(cache, "_write_atomic", "write_s", 1)
                apply_seconds = [0.0]
                session = SessionLocal()

                def apply(job, result_item):
                    result_item = dict(result_item)
                    result_item.setdefault("source_path", job.get("path"))
                    result_item.setdefault("source_hash", job.get("hash"))
                    result_item.setdefault("source_fingerprint", job.get("source_fingerprint"))
                    # The builders keep running on other threads: the phase is
                    # thread-local so their I/O stays attributed to cache_build.
                    started_apply = time.perf_counter()
                    try:
                        with account.span("apply_cache_results"):
                            files.apply_import_cache_results(
                                session,
                                {job["staged_name"]: captured["ids"][job["staged_name"]]},
                                {job["staged_name"]: result_item},
                            )
                    finally:
                        apply_seconds[0] += time.perf_counter() - started_apply

                started = time.perf_counter()
                try:
                    results = files.build_import_caches_parallel(
                        captured.get("jobs", []), executor_cls=ThreadPoolExecutor, progress_callback=apply,
                    )
                finally:
                    session.close()
                    for module, name, real in patched:
                        setattr(module, name, real)
                timings["cache_build_and_apply"] = time.perf_counter() - started
                timings["apply_cache_results"] = apply_seconds[0]
                timings["cache_build"] = timings["cache_build_and_apply"] - apply_seconds[0]
                failures = [r for r in results.values() if not r.get("ok")]
                report["cache_build"] = {
                    "jobs": len(captured.get("jobs", [])),
                    "workers": files.import_cache_worker_count(len(captured.get("jobs", []))),
                    "executor": "threads (in-process, so I/O is counted)",
                    "failures": len(failures),
                    "first_failure": failures[0].get("error") if failures else None,
                    "per_file_hash_s_mean": _mean_or_none(v["hash_s"] for k, v in per_file.items() if k in account.tracked),
                    "per_file_parse_s_mean": _mean_or_none(v["parse_s"] for k, v in per_file.items() if k in account.tracked),
                    "write_s_total": round(sum(v["write_s"] for k, v in per_file.items() if k not in account.tracked), 3),
                    "staging": getattr(cache, "staging_statistics", lambda: None)(),
                }
        account.phase = "library"
        report["timings_s"] = {key: round(value, 3) for key, value in timings.items()}
        model = {
            "stat_ms": args.stat_ms, "open_ms": args.open_ms, "seek_ms": args.seek_ms,
            "bandwidth_mb_s": args.bandwidth_mb_s,
        }
        report["smb_model"] = model
        report["io"] = summarize_io(account, paths, model)
        report["database_after_import"] = database_facts()
        report["list_cells_before_bloat"] = measure_list_cells()
        if args.freelist_ratio > 0:
            report["bloat"] = add_freelist_bloat(args.freelist_ratio, args.bloat_header_bytes)
            if args.startup_maintenance:
                # What the next app start does: statistics, then VACUUM if due.
                from app.config import DB_PATH
                from app.db import engine
                from app.services import database_maintenance

                report["startup_maintenance"] = database_maintenance.run_startup_maintenance(engine, DB_PATH).as_dict()
            report["list_cells"] = measure_list_cells()
            # The picker stats each Cell's tail source; keep the corpus a
            # network location here too, as it is in the app.
            with classify_as_network(source_root, network):
                report["list_cells_picker"] = measure_list_cells(picker=True)
            if args.mmap_size:
                report["list_cells_mmap"] = measure_list_cells(mmap_size=args.mmap_size)
        report["database_final"] = database_facts()
        return report
    finally:
        if not args.keep:
            try:
                from app.db import engine

                engine.dispose()
            except Exception:
                pass
            shutil.rmtree(temporary, ignore_errors=True)
        else:
            report["temporary"] = str(temporary)


def print_summary(report: dict) -> None:
    print(f"\ncorpus: {report.get('corpus')}")
    if "parity" in report:
        print(f"parity ok: {report['parity']['ok']} ({report['parity']['distinct_hashes']} distinct hashes)")
    print(f"latency model: {report.get('latency_model')}")
    print("\nphase wall times (s):")
    for key, value in report.get("timings_s", {}).items():
        print(f"  {key:30s} {value:10.3f}")
    print("\nI/O per source (mean) by phase:")
    for phase, data in report.get("io", {}).items():
        for ext, values in data["per_source"].items():
            cells = ", ".join(
                f"{field}={values[f'{field}_mean']}" for field in FIELDS
                if values[f"{field}_mean"] or values[f"{field}_max"]
            )
            print(f"  {phase:22s} {ext:5s} n={values['sources']:4d}  smb_s={values['smb_s_mean']}  {cells}")
        print(f"  {phase:22s} serial SMB-model seconds for the phase: {data['smb_s_serial']}")
    for label in ("list_cells_before_bloat", "list_cells", "list_cells_picker"):
        if label in report:
            print(f"\n{label}: {report[label]}")
    print(f"\ndatabase: {report.get('database_final')}")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--files", type=int, default=300, help="number of sources (default 300; 50 for a quick run)")
    parser.add_argument("--source-dir", help="read an existing folder (for example a share) instead of a synthetic corpus")
    parser.add_argument("--local", action="store_true", help="do not classify the corpus as a network location")
    parser.add_argument("--latency", action="store_true", help="inject the SMB latency model on source I/O")
    parser.add_argument("--stat-ms", type=float, default=167.0)
    parser.add_argument("--open-ms", type=float, default=30.0)
    parser.add_argument("--seek-ms", type=float, default=15.0)
    parser.add_argument("--bandwidth-mb-s", type=float, default=5.0)
    parser.add_argument("--latency-scale", type=float, default=1.0, help="multiply every injected delay")
    parser.add_argument("--freelist-ratio", type=float, default=0.73, help="freelist share to create before GET /api/cells")
    parser.add_argument("--bloat-header-bytes", type=int, default=77_000)
    parser.add_argument("--startup-maintenance", action="store_true", help="run the Spec 128 startup maintenance after bloating")
    parser.add_argument("--mmap-size", type=int, default=0, help="also measure GET /api/cells with PRAGMA mmap_size")
    parser.add_argument("--skip-parity", action="store_true")
    parser.add_argument("--skip-cache-build", action="store_true")
    parser.add_argument("--keep", action="store_true", help="keep the temporary corpus and data root")
    parser.add_argument("--output", help="write the JSON report here")
    args = parser.parse_args(argv)
    report = run(args)
    print_summary(report)
    if args.output:
        Path(args.output).parent.mkdir(parents=True, exist_ok=True)
        Path(args.output).write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
        print(f"\nreport: {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
