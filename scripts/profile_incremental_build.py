"""Spec 132.4 investigation: what an append-only cache build of a grown source could save.

For every distinct golden Neware ``.ndax`` source it writes two files into a
disposable folder: a "before" file holding the first part of the records and an
"after" file holding all of them (optionally tiled ``--tile`` times to model a
longer test). Both are rewritten the same way, so the "before" records are the
same bytes in both, as when a running test's file grows by new records only.

It then:

1. builds the cache of "before" (the previous cache the update would find);
2. builds the cache of "after" from scratch with ``cache.build``, timing each
   stage of the real build (parse, checks, per-cycle, raw Parquet publish,
   Time/Capacity preparation, writes), plus the header read done beside it;
3. builds the grown file for real at the same path as its previous versions,
   with and without reading only the new records (Spec 132.4's implementation),
   and checks every cache file equals the full build's;
4. prototypes each piece of an incremental build against the "before" cache
   and checks it gives exactly what the full build gave: the per-cycle table
   from the last old cycle on, the Time/Capacity phase capacity from the start
   of the last old (cycle, phase) run, the raw Parquet written from the old
   Arrow table plus the new rows, a record-bytes digest proving the old records
   unchanged, and the decode of the new records alone.

Timings, counts and booleans only: no paths or names. Everything lives in a
temporary folder that is removed unless ``--keep`` is given.

    python scripts\\profile_incremental_build.py --output %TEMP%\\cx-incremental.json
    python scripts\\profile_incremental_build.py --tile 1,8 --fractions 0.5,0.9,0.99
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import shutil
import statistics
import sys
import tempfile
import time
import zipfile
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GOLDEN = ROOT / "tests" / "fixtures" / "golden_analysis" / "sources"
sys.path.insert(0, str(ROOT / "scripts"))

import profile_check_and_update as pcu  # noqa: E402  (read-only reuse: guard, setup, timers)

PAGE, PAGE_LO, PAGE_HI, REC = 4096, 125, 4096 - 56, 87
SLOTS = (PAGE_HI - PAGE_LO) // REC  # 45 records per page


# --------------------------------------------------------------------------- corpus

def _members(path: Path) -> list[tuple[zipfile.ZipInfo, bytes]]:
    with zipfile.ZipFile(path) as archive:
        return [(info, archive.read(info.filename)) for info in archive.infolist()]


def _slots(member: bytes):
    import numpy as np

    pages = (len(member) - PAGE) // PAGE
    view = np.frombuffer(member, dtype=np.uint8, count=pages * PAGE, offset=PAGE)
    return view.reshape(pages, PAGE)[:, PAGE_LO:PAGE_HI].reshape(pages, SLOTS, REC)


def _valid_records(member: bytes):
    slots = _slots(member).reshape(-1, REC)
    return slots[slots[:, 7] == 0x55]


def _tiled_member(member: bytes, tile: int) -> bytes:
    """The valid records repeated ``tile`` times, record numbers continuing, packed into full pages."""
    import numpy as np

    records = _valid_records(member).copy()
    if tile > 1:
        last_index = int(records[-1, 8:12].copy().view("<u4")[0])
        copies = []
        for copy in range(tile):
            block = records.copy()
            index = block[:, 8:12].copy().view("<u4")[:, 0] + np.uint32(copy * last_index)
            block[:, 8:12] = index[:, None].view(np.uint8)
            copies.append(block)
        records = np.concatenate(copies)
    pages = -(-len(records) // SLOTS)
    frame = np.frombuffer(member, dtype=np.uint8, count=PAGE, offset=PAGE)  # first page's own header/trailer
    body = np.tile(frame, (pages, 1))
    slots = np.zeros((pages * SLOTS, REC), dtype=np.uint8)
    slots[: len(records)] = records
    body[:, PAGE_LO:PAGE_HI] = slots.reshape(pages, -1)
    return member[:PAGE] + body.tobytes()


def _truncated_member(member: bytes, keep: int) -> bytes:
    """The member as the writer had it after ``keep`` records: later slots zeroed."""
    import numpy as np

    pages = -(-keep // SLOTS)
    data = np.frombuffer(member, dtype=np.uint8, count=PAGE * (pages + 1)).copy()
    body = data[PAGE:].reshape(pages, PAGE)
    slots = body[:, PAGE_LO:PAGE_HI].reshape(-1, REC)
    if not (slots[:keep, 7] == 0x55).all():
        raise RuntimeError("records are not a valid prefix; truncation would not be a growth")
    slots[keep:] = 0
    body[:, PAGE_LO:PAGE_HI] = slots.reshape(pages, -1)
    return data.tobytes()


def _write_ndax(target: Path, members, data: bytes, label: str) -> None:
    with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        # A per-case comment keeps every case's files distinct, so no build is a cache hit.
        archive.comment = label.encode("ascii")
        for info, payload in members:
            archive.writestr(info.filename, data if info.filename == "data.ndc" else payload)


# --------------------------------------------------------------------------- helpers

def _time(fn, *args, repeat: int = 1, **kwargs):
    best, value = None, None
    for _ in range(repeat):
        started = time.perf_counter()
        value = fn(*args, **kwargs)
        elapsed = time.perf_counter() - started
        best = elapsed if best is None else min(best, elapsed)
    return round(best, 4), value


def _frames_equal(left, right) -> bool:
    import pandas as pd

    try:
        pd.testing.assert_frame_equal(
            left.reset_index(drop=True), right.reset_index(drop=True), check_exact=True,
        )
        return True
    except AssertionError:
        return False


def _build(path: Path) -> str:
    from app.services import cache, parsing

    file_hash = parsing.compute_hash(path)
    cache.build(file_hash, path)
    return file_hash


STAGES = [
    ("parsing", "parse_timeseries", "parse"),
    ("canonical_cycling", "validate_raw_timeseries", "validate"),
    ("calc", "per_cycle", "per_cycle"),
    ("cache", "_write_parser_diagnostics", "diagnostics"),
    ("cache", "_publish_optimized_raw", "raw_publish"),
    ("cache", "_write_raw_parquet", "raw_parquet_write"),
    ("cache", "_build_raw_layout_index", "raw_layout_index"),
    ("cache", "_write_atomic", "write_atomic_all"),
    ("cache", "prepare_time_capacity_derived", "tc_prepare"),
    ("time_capacity_derived", "phase_from_raw", "tc_phase_from_raw"),
    ("time_capacity_derived", "phase_capacity", "tc_phase_capacity"),
    ("NewareNDAx", "read_ndax", "neware_read_ndax"),
    ("NewareNDAx", "read_ndc", "neware_read_ndc"),
]


def _timed_full_build(path: Path) -> tuple[str, dict]:
    import importlib

    import NewareNDA.NewareNDAx as ndax_module

    timers = pcu.Timers()
    for module_name, name, label in STAGES:
        module = ndax_module if module_name == "NewareNDAx" else importlib.import_module(f"app.services.{module_name}")
        timers.wrap(module, name, label)
    try:
        started = time.perf_counter()
        file_hash = _build(path)
        total = time.perf_counter() - started
    finally:
        timers.unwrap()
    stages = {label: value["total_s"] for label, value in timers.snapshot().items()}
    stages["build_total"] = round(total, 4)
    return file_hash, stages


def _decode_from(inflated: bytes, joint: int, old_raw):
    """Prototype of reading only the records from ``joint`` on (simple v5 layout).

    The cycle counter and the step counter restart in the window; both are
    offset by their values at ``joint`` in the previous cache, which is exact
    because ``joint`` is the first row of a cycle (see the spec).
    """
    import numpy as np
    import pandas as pd
    from NewareNDA.dicts import dtype_dict, rec_columns

    from app.services import fast_neware, parsing

    first_page = joint // SLOTS
    window = bytearray(inflated[:PAGE] + inflated[PAGE * (first_page + 1):])
    lead = joint - first_page * SLOTS
    if lead:
        page = np.frombuffer(window, dtype=np.uint8, count=PAGE, offset=PAGE)
        slots = page[PAGE_LO:PAGE_HI].reshape(SLOTS, REC)
        slots[:lead, 7] = 0  # earlier records of the joint page are not part of the window
    df = fast_neware._fast_read_ndc_5_filetype_1(memoryview(bytes(window)))
    df = df.reindex(columns=rec_columns)
    df["Cycle"] = fast_neware._fast_generate_cycle_number(df) + (int(old_raw["cycle"].iat[joint]) - 1)
    df["Step"] = df["Step"] + (int(old_raw["step"].iat[joint]) - 1)
    df = df.astype(dtype=dtype_dict)
    keep = {src: dst for src, dst in parsing.RAW_COLUMNS.items() if src in df.columns}
    df = df.rename(columns=keep)
    if "timestamp" in df.columns:
        df["timestamp"] = pd.to_datetime(df["timestamp"], errors="coerce")
    if "status" in df.columns:
        df["status"] = df["status"].astype(str)
    return df


def _incremental_prototype(level: str, after: Path, old_hash: str, keep: int, identity: str, scratch: Path):
    """One incremental update in memory, written to ``scratch``; wall time and outputs."""
    import numpy as np
    import pandas as pd
    import pyarrow as pa
    import pyarrow.parquet as pq

    from app.services import cache, calc, canonical_cycling, parsing, time_capacity_derived

    started = time.perf_counter()
    marks = {}

    def mark(name):
        marks[name] = round(time.perf_counter() - started - sum(marks.values()), 4)

    old_raw = pd.read_parquet(cache.raw_path(old_hash, identity))
    old_cycles = pd.read_parquet(cache.cycles_path(old_hash, identity, cache.CALC_VERSION))
    old_derived = pd.read_parquet(cache.time_capacity_derived_path(old_hash, identity))
    mark("read_previous_cache")
    last_cycle = int(old_raw["cycle"].iat[-1])
    joint = int(np.searchsorted(old_raw["cycle"].to_numpy(), last_cycle, side="left"))
    if level == "A":
        raw = parsing.parse_timeseries(after)
        mark("parse_all")
        ok = _frames_equal(old_raw, raw.iloc[: len(old_raw)])
        mark("compare_old_rows")
    else:
        inflated = zipfile.ZipFile(after).read("data.ndc")
        records = _valid_records(inflated)
        digest = hashlib.sha256(records[:keep].tobytes()).hexdigest()
        mark("inflate_and_digest")
        tail = _decode_from(inflated, joint, old_raw)
        ok = _frames_equal(tail.iloc[: len(old_raw) - joint], old_raw.iloc[joint:])
        raw = pd.concat([old_raw.iloc[:joint], tail], ignore_index=True)
        mark("decode_new_records_and_join")
        del digest
    canonical_cycling.validate_raw_timeseries(raw)
    mark("validate")
    cycles = pd.concat(
        [old_cycles[old_cycles["cycle"] < last_cycle], calc.per_cycle(raw.iloc[joint:])], ignore_index=True,
    )
    mark("per_cycle_from_joint")
    raw_target = scratch / f"raw-{level}.parquet"
    cache._write_raw_parquet(raw, raw_target)
    mark("raw_parquet_write")
    cache._build_raw_layout_index(raw, raw_target, identity)
    mark("raw_layout_index_full")
    cycles.to_parquet(scratch / f"cycles-{level}.parquet", index=False)
    mark("cycles_write")
    cycle_values = raw["cycle"].to_numpy()
    phases = time_capacity_derived.phase_from_raw(raw.iloc[len(old_raw) - 1:len(old_raw)])
    # Start of the last old (cycle, phase) run, found in the previous derived codes.
    codes = old_derived["phase_code"].to_numpy()
    tc_joint = len(old_raw) - 1
    while tc_joint > 0 and cycle_values[tc_joint - 1] == cycle_values[tc_joint] and codes[tc_joint - 1] == codes[tc_joint]:
        tc_joint -= 1
    tail_frame = raw.iloc[tc_joint:]
    tail_phases = time_capacity_derived.phase_from_raw(tail_frame)
    capacity = time_capacity_derived.phase_capacity(tail_frame, tail_phases)
    prepared = pd.DataFrame({
        "record_index": raw["record_index"].to_numpy(),
        "cycle": raw["cycle"].to_numpy(),
        "phase_code": np.concatenate([codes[:tc_joint], time_capacity_derived.encode_phases(tail_phases)]).astype("int8"),
        "phase_capacity_mah": np.concatenate(
            [old_derived["phase_capacity_mah"].to_numpy()[:tc_joint], np.asarray(capacity, dtype="float64")]),
    })
    mark("time_capacity_from_joint")
    pq.write_table(pa.Table.from_pandas(prepared, preserve_index=False), scratch / f"derived-{level}.parquet",
                   compression="snappy", row_group_size=cache.RAW_CACHE_ROW_GROUP_SIZE)
    mark("time_capacity_write")
    del phases
    return round(time.perf_counter() - started, 4), marks, ok


def _implementation(work: Path, members, member: bytes, keep: int, total: int, full_hash: str,
                    repeat: int) -> dict:
    """The real ``cache.build`` of the grown file at the same path as its previous version.

    B: the previous version was itself an incremental build, so it kept the
    records digest (a chain of three versions). A: record reads switched off.
    Outputs are compared byte for byte with the full build of the same content.
    """
    from unittest.mock import patch

    from app.services import cache, incremental_build, parsing

    results: dict = {}
    full_dir = cache._dir(full_hash)
    for level in ("A", "B"):
        times = []
        for run in range(repeat):
            live = work / f"live-{level}-{run}" / "running-test.ndax"
            live.parent.mkdir(parents=True, exist_ok=True)
            chain = [max(1, keep // 2), keep, total]
            with patch.object(incremental_build, "RECORD_READS_ENABLED", level == "B"):
                for step, count in enumerate(chain):
                    _write_ndax(live, members, _truncated_member(member, count), f"{level}-{run}-{step}-{work.name}")
                    file_hash = parsing.compute_hash(live)
                    incremental_build.reset_statistics()
                    started = time.perf_counter()
                    cache.build(file_hash, live)
                    elapsed = time.perf_counter() - started
            times.append(elapsed)
            outcome = incremental_build.statistics()
            built = cache._dir(file_hash)
            names = sorted(path.name for path in built.iterdir())
            same = names == sorted(path.name for path in full_dir.iterdir()) and all(
                (built / name).read_bytes() == (full_dir / name).read_bytes() for name in names
            )
        results[level] = {"build_s": round(min(times), 4), "outcome": outcome, "bytes_equal_full_build": same}
    return results


def _run_start(cycles, phases, joint: int) -> int:
    """First row of the (cycle, phase) run that holds row ``joint``."""
    start = joint
    while start > 0 and cycles[start - 1] == cycles[joint] and phases[start - 1] == phases[joint]:
        start -= 1
    return start


# --------------------------------------------------------------------------- one case

def _case(work: Path, base: Path, tile: int, fraction: float, repeat: int) -> dict:
    import numpy as np
    import pandas as pd
    import pyarrow as pa
    import pyarrow.parquet as pq

    from app.services import cache, calc, fast_neware, parsing, time_capacity_derived

    members = _members(base)
    member = _tiled_member(dict((i.filename, p) for i, p in members)["data.ndc"], tile)
    total_records = len(_valid_records(member))
    keep = max(1, int(total_records * fraction))
    work.mkdir(parents=True, exist_ok=True)
    before, after = work / "before.ndax", work / "after.ndax"
    full_member = _truncated_member(member, total_records)
    old_member = _truncated_member(member, keep)
    _write_ndax(before, members, old_member, f"before-{work.name}")
    _write_ndax(after, members, full_member, f"after-{work.name}")

    old_hash = _build(before)
    new_hash, stages = _timed_full_build(after)
    header_s, _ = _time(parsing.read_header_metadata, after, repeat=repeat)
    stages["header_read"] = header_s
    identity = parsing.parser_identity(after)

    old_raw_path = cache.raw_path(old_hash, identity)
    new_raw_path = cache.raw_path(new_hash, identity)
    t_read_old_raw, old_raw = _time(pd.read_parquet, old_raw_path, repeat=repeat)
    new_raw = pd.read_parquet(new_raw_path)
    old_cycles = pd.read_parquet(cache.cycles_path(old_hash, identity, cache.CALC_VERSION))
    new_cycles = pd.read_parquet(cache.cycles_path(new_hash, identity, cache.CALC_VERSION))

    # Prefix proof by values: the new parse's first rows equal the old cache.
    t_prefix, prefix_equal = _time(
        lambda: _frames_equal(old_raw, new_raw.iloc[: len(old_raw)]), repeat=repeat,
    )
    # Prefix proof by bytes: a digest of the old records, kept at the last build.
    with zipfile.ZipFile(after) as archive:
        compressed_info = archive.getinfo("data.ndc")
    t_inflate, inflated = _time(lambda: zipfile.ZipFile(after).read("data.ndc"), repeat=repeat)
    old_digest = hashlib.sha256(_valid_records(old_member).tobytes()).hexdigest()
    t_digest, new_digest = _time(
        lambda: hashlib.sha256(_valid_records(inflated)[:keep].tobytes()).hexdigest(), repeat=repeat,
    )

    # Decode only the new records: the pages from the one holding the joint on.
    first_page = keep // SLOTS
    tail_member = inflated[:PAGE] + inflated[PAGE * (first_page + 1):]
    t_decode_full, _ = _time(fast_neware._fast_read_ndc_5_filetype_1, memoryview(inflated), repeat=repeat)
    t_decode_tail, _ = _time(fast_neware._fast_read_ndc_5_filetype_1, memoryview(tail_member), repeat=repeat)

    # Per-cycle from the first row of the last old cycle.
    last_old_cycle = int(old_raw["cycle"].iloc[-1])
    cycle_values = new_raw["cycle"].to_numpy()
    cycles_monotonic = bool(np.all(np.diff(cycle_values) >= 0))
    joint_cycle_row = int(np.searchsorted(cycle_values[: len(old_raw)], last_old_cycle, side="left"))
    tail = new_raw.iloc[joint_cycle_row:]
    t_per_cycle_full, full_cycles = _time(calc.per_cycle, new_raw, repeat=repeat)
    t_per_cycle_tail, tail_cycles = _time(calc.per_cycle, tail, repeat=repeat)
    joined_cycles = pd.concat(
        [old_cycles[old_cycles["cycle"] < last_old_cycle], tail_cycles], ignore_index=True,
    )
    per_cycle_equal = _frames_equal(joined_cycles, new_cycles) and _frames_equal(full_cycles, new_cycles)

    # Time/Capacity phase capacity from the start of the last old (cycle, phase) run.
    phases_new = time_capacity_derived.phase_from_raw(new_raw)
    record_monotonic = bool(new_raw["record_index"].is_monotonic_increasing)
    tc_joint = _run_start(cycle_values, phases_new, len(old_raw) - 1)
    t_tc_full, full_capacity = _time(time_capacity_derived.phase_capacity, new_raw, phases_new, repeat=repeat)
    tail_frame = new_raw.iloc[tc_joint:]
    t_tc_tail_phase, tail_phases = _time(time_capacity_derived.phase_from_raw, tail_frame, repeat=repeat)
    t_tc_tail, tail_capacity = _time(time_capacity_derived.phase_capacity, tail_frame, tail_phases, repeat=repeat)
    old_derived = pd.read_parquet(cache.time_capacity_derived_path(old_hash, identity))
    new_derived = pd.read_parquet(cache.time_capacity_derived_path(new_hash, identity))
    joined_capacity = np.concatenate([old_derived["phase_capacity_mah"].to_numpy()[:tc_joint], tail_capacity])
    tc_equal = bool(
        np.array_equal(joined_capacity, new_derived["phase_capacity_mah"].to_numpy(), equal_nan=True)
        and np.array_equal(full_capacity, new_derived["phase_capacity_mah"].to_numpy(), equal_nan=True)
    )

    # Raw Parquet: written from pandas (today) or from the old Arrow table plus new rows.
    scratch = work / "scratch"
    scratch.mkdir(exist_ok=True)
    t_write_pandas, _ = _time(cache._write_raw_parquet, new_raw, scratch / "pandas.parquet", repeat=repeat)
    t_read_old_table, old_table = _time(pq.read_table, old_raw_path, repeat=repeat)

    def arrow_write():
        tail_table = pa.Table.from_pandas(new_raw.iloc[len(old_raw):], preserve_index=False)
        table = pa.concat_tables([old_table, tail_table.cast(old_table.schema)])
        pq.write_table(table, scratch / "arrow.parquet", compression="snappy",
                       row_group_size=cache.RAW_CACHE_ROW_GROUP_SIZE)

    t_write_arrow, _ = _time(arrow_write, repeat=repeat)
    raw_bytes_equal_pandas = (scratch / "pandas.parquet").read_bytes() == new_raw_path.read_bytes()
    raw_bytes_equal_arrow = (scratch / "arrow.parquet").read_bytes() == new_raw_path.read_bytes()

    def encode_only():
        sink = pa.BufferOutputStream()
        pq.write_table(pa.Table.from_pandas(new_raw, preserve_index=False), sink,
                       compression="snappy", row_group_size=cache.RAW_CACHE_ROW_GROUP_SIZE)

    t_from_pandas, _ = _time(pa.Table.from_pandas, new_raw, preserve_index=False, repeat=repeat)
    t_encode, _ = _time(encode_only, repeat=repeat)
    t_layout_index, _ = _time(cache._build_raw_layout_index, new_raw, new_raw_path, identity, repeat=repeat)
    t_consecutive, _ = _time(cache._consecutive_time_metadata, new_raw, repeat=repeat)
    t_encode_phases, _ = _time(time_capacity_derived.encode_phases, phases_new, repeat=repeat)

    implementation = _implementation(work, members, member, keep, total_records, new_hash, repeat)

    # End-to-end prototypes: A parses everything, B reads only the new records.
    prototypes = {}
    for level in ("A", "B"):
        runs = [_incremental_prototype(level, after, old_hash, keep, identity, scratch) for _ in range(repeat)]
        wall, marks, joint_ok = min(runs, key=lambda run: run[0])
        derived_target = cache.time_capacity_derived_path(new_hash, identity)
        prototypes[level] = {
            "wall_s": wall,
            "steps_s": marks,
            "joint_rows_equal_previous_cache": joint_ok,
            "raw_parquet_bytes_equal_full_build": (scratch / f"raw-{level}.parquet").read_bytes() == new_raw_path.read_bytes(),
            "cycles_parquet_bytes_equal_full_build": (scratch / f"cycles-{level}.parquet").read_bytes()
            == cache.cycles_path(new_hash, identity, cache.CALC_VERSION).read_bytes(),
            "time_capacity_parquet_bytes_equal_full_build": (scratch / f"derived-{level}.parquet").read_bytes()
            == derived_target.read_bytes(),
        }

    shutil.rmtree(scratch, ignore_errors=True)
    for path in (before, after):
        path.unlink(missing_ok=True)

    return {
        "tile": tile,
        "fraction": fraction,
        "records_before": keep,
        "records_after": total_records,
        "new_records": total_records - keep,
        "cycles_after": int(len(new_cycles)),
        "file_bytes_after": compressed_info.compress_size,
        "member_bytes_after": compressed_info.file_size,
        "full_build_s": stages,
        "checks": {
            "prefix_rows_equal": prefix_equal,
            "record_digest_equal": old_digest == new_digest,
            "cycles_monotonic": cycles_monotonic,
            "record_index_monotonic": record_monotonic,
            "per_cycle_joint_equal": per_cycle_equal,
            "phase_capacity_joint_equal": tc_equal,
            "raw_parquet_bytes_equal_rewrite_from_pandas": raw_bytes_equal_pandas,
            "raw_parquet_bytes_equal_from_old_arrow_plus_new": raw_bytes_equal_arrow,
        },
        "joint": {
            "per_cycle_rows_recomputed": int(len(tail)),
            "phase_capacity_rows_recomputed": int(len(tail_frame)),
        },
        "pieces_s": {
            "inflate_data_member": t_inflate,
            "record_digest_old_part": t_digest,
            "decode_all_records": t_decode_full,
            "decode_new_records_only": t_decode_tail,
            "read_old_raw_parquet_pandas": t_read_old_raw,
            "read_old_raw_parquet_arrow": t_read_old_table,
            "compare_old_rows_by_value": t_prefix,
            "per_cycle_full": t_per_cycle_full,
            "per_cycle_from_joint": t_per_cycle_tail,
            "phase_capacity_full": t_tc_full,
            "phase_from_raw_from_joint": t_tc_tail_phase,
            "phase_capacity_from_joint": t_tc_tail,
            "raw_parquet_write_from_pandas": t_write_pandas,
            "raw_parquet_pandas_to_arrow": t_from_pandas,
            "raw_parquet_encode_in_memory": t_encode,
            "raw_parquet_write_old_arrow_plus_new": t_write_arrow,
            "raw_layout_index_full": t_layout_index,
            "raw_layout_consecutive_time_loop": t_consecutive,
            "encode_phases_full": t_encode_phases,
        },
        "incremental_prototype": prototypes,
        "implementation": implementation,
    }


def run(args) -> dict:
    temporary = Path(tempfile.mkdtemp(prefix="cx-incremental-"))
    report: dict = {"started": time.strftime("%Y-%m-%d %H:%M:%S"), "cases": []}
    try:
        pcu._setup(temporary)
        import NewareNDA
        import pandas
        import pyarrow

        report["versions"] = {"python": sys.version.split()[0], "pandas": pandas.__version__,
                              "pyarrow": pyarrow.__version__,
                              "NewareNDA": getattr(NewareNDA, "__version__", "?")}
        seen: set[str] = set()
        bases = []
        for path in sorted(GOLDEN.glob("*.ndax")):
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            if digest not in seen:
                seen.add(digest)
                bases.append(path)
        report["distinct_golden_sources"] = len(bases)
        for number, base in enumerate(bases):
            for tile in args.tile:
                for fraction in args.fractions:
                    case = _case(temporary / "work" / f"{number}-{tile}-{fraction}", base, tile, fraction, args.repeat)
                    case["source"] = number
                    report["cases"].append(case)
                    print(f"source {number} tile {tile} fraction {fraction}: "
                          f"{case['records_after']} records, full build {case['full_build_s']['build_total']} s, "
                          f"implementation A {case['implementation']['A']['build_s']} s, "
                          f"B {case['implementation']['B']['build_s']} s "
                          f"(prototype A {case['incremental_prototype']['A']['wall_s']} s, "
                          f"B {case['incremental_prototype']['B']['wall_s']} s), "
                          f"checks {all(case['checks'].values())} "
                          f"{[v for lv in case['incremental_prototype'].values() for v in lv.values() if isinstance(v, bool)]}",
                          flush=True)
        report["summary"] = _summary(report["cases"])
    finally:
        if args.keep:
            report["kept_folder"] = str(temporary)
        else:
            shutil.rmtree(temporary, ignore_errors=True)
    return report


def _summary(cases: list[dict]) -> dict:
    """Per tile: median seconds per stage, full build vs an incremental estimate."""
    out = {}
    for tile in sorted({case["tile"] for case in cases}):
        rows = [case for case in cases if case["tile"] == tile]
        median = lambda key, group="pieces_s": round(statistics.median(c[group].get(key, 0.0) for c in rows), 4)
        out[f"tile_{tile}"] = {
            "cases": len(rows),
            "median_records_after": int(statistics.median(c["records_after"] for c in rows)),
            "median_full_build_s": median("build_total", "full_build_s"),
            "median_full_stage_s": {key: median(key, "full_build_s") for key in sorted(rows[0]["full_build_s"])},
            "median_piece_s": {key: median(key) for key in sorted(rows[0]["pieces_s"])},
            "median_incremental_wall_s": {
                level: round(statistics.median(c["incremental_prototype"][level]["wall_s"] for c in rows), 4)
                for level in ("A", "B")
            },
            "median_incremental_steps_s": {
                level: {key: round(statistics.median(c["incremental_prototype"][level]["steps_s"].get(key, 0.0)
                                                     for c in rows), 4)
                        for key in rows[0]["incremental_prototype"][level]["steps_s"]}
                for level in ("A", "B")
            },
            "median_implementation_build_s": {
                level: round(statistics.median(c["implementation"][level]["build_s"] for c in rows), 4)
                for level in ("A", "B")
            },
            "implementation_outcomes": sorted({
                key for c in rows for level in ("A", "B") for key in c["implementation"][level]["outcome"]
            }),
            "all_checks_pass": all(
                all(c["checks"].values())
                and all(v for level in c["incremental_prototype"].values() for k, v in level.items()
                        if isinstance(v, bool))
                and all(level["bytes_equal_full_build"] for level in c["implementation"].values())
                for c in rows
            ),
        }
    return out


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--fractions", default="0.5,0.9,0.99",
                        type=lambda v: [float(x) for x in v.split(",")],
                        help="share of the records already in the previous file")
    parser.add_argument("--tile", default="1", type=lambda v: [int(x) for x in v.split(",")],
                        help="repeat each golden source's records this many times (a longer test)")
    parser.add_argument("--repeat", type=int, default=3, help="best of N for each piece")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--keep", action="store_true")
    args = parser.parse_args(argv)
    report = run(args)
    text = json.dumps(report, indent=2)
    if args.output:
        args.output.write_text(text, encoding="utf-8")
    print(json.dumps(report.get("summary", {}), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
