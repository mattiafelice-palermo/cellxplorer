"""Spec 138.1 timing and exact-parity snapshot for parsing and cache-build compute.

Everything runs on synthetic files written into a disposable data root, plus the
committed golden ``.ndax`` sources. Nothing is read from a network location.

    python scripts/benchmark_spec138_1.py                     # timings only
    python scripts/benchmark_spec138_1.py --write snap.pkl    # capture outputs (run on the base code)
    python scripts/benchmark_spec138_1.py --compare snap.pkl  # compare outputs with the capture
"""
from __future__ import annotations

import argparse
import os
import pickle
import random
import shutil
import statistics
import sys
import tempfile
import time
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_DATA = Path(tempfile.mkdtemp(prefix="cx-spec138-1-"))
os.environ["CELLXPLORER_DATA"] = str(_DATA)
sys.path[:0] = [str(ROOT), str(ROOT / "backend")]

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from app.services import cache, maccor_records, maccor_text, parsing, time_capacity_derived  # noqa: E402

GOLDEN = ROOT / "tests" / "fixtures" / "golden_analysis" / "sources"
VARIABLES = [f"VAR{i}" for i in range(1, 16)]
COLUMNS = [*maccor_text._REQUIRED, *VARIABLES]


def maccor_rows(rows: int, seed: int) -> list[str]:
    rng = random.Random(seed)
    start = datetime(2026, 1, 2, 3)
    lines = []
    for rec in range(1, rows + 1):
        stamp = start + timedelta(seconds=rec * 7)
        values = [rec, rec // 300, rec // 600 + 1, rec % 12, f"{rec * 7 / 60:.6f}", f"{(rec % 300) * 7 / 60:.6f}",
                  f"{rng.random() * 0.05:.7f}", f"{rng.random() * 0.2:.7f}", f"{rng.random() * 0.01:.7f}",
                  f"{2.5 + rng.random() * 1.7:.5f}", rng.choice("CDR"), rng.choice((0, 0, 0, 129, 133)),
                  stamp.strftime(maccor_text._LOCAL_TIME), *(f"{rng.uniform(-50, 50):.4f}" for _ in VARIABLES)]
        lines.append("\t".join(map(str, values)))
    return lines


def maccor_file(path: Path, lines: list[str], *, trailing_tab: bool = True) -> Path:
    header = ["Name:\tsynthetic.001", "Channel:\t3", "Tester\tMaccor #2", "Started\t02/01/2026 03:00:00", "",
              "\t".join(COLUMNS), ""]
    tail = "\t" if trailing_tab else ""
    path.write_bytes(("\r\n".join(header + [line + tail for line in lines]) + "\r\n").encode("ascii", "surrogateescape"))
    return path


def malformed_maccor(folder: Path) -> dict[str, Path]:
    base = maccor_rows(40_000, 5)
    cases = {}

    def case(name, mutate, **kw):
        lines = list(base)
        mutate(lines)
        cases[name] = maccor_file(folder / f"bad-{name}.txt", lines, **kw)

    case("short_row", lambda l: l.__setitem__(30, l[30].rsplit("\t", 1)[0]))
    case("long_row_value", lambda l: l.__setitem__(31, l[31] + "\t9"))
    case("long_row_second_chunk", lambda l: l.__setitem__(20_000, l[20_000] + "\t9"))
    case("trailing_empty", lambda l: l.__setitem__(32, l[32] + "\t\t"))
    case("comma_decimal", lambda l: l.__setitem__(33, l[33].replace(".", ",", 1)))
    case("comma_everywhere", lambda l: l.__setitem__(slice(None), [x.replace(".", ",") for x in l]))
    case("nan", lambda l: l.__setitem__(34, l[34].replace(l[34].split("\t")[9], "nan")))
    case("inf", lambda l: l.__setitem__(35, l[35].replace(l[35].split("\t")[8], "inf")))
    case("negative_rec", lambda l: l.__setitem__(36, "-" + l[36]))
    case("negative_step", lambda l: l.__setitem__(37, "\t".join(
        (v if i != 3 else "-1") for i, v in enumerate(l[37].split("\t")))))
    case("empty_value", lambda l: l.__setitem__(38, "\t".join(
        (v if i != 9 else "") for i, v in enumerate(l[38].split("\t")))))
    case("bad_time", lambda l: l.__setitem__(39, l[39].replace("/2026", "-2026")))
    case("quote", lambda l: l.__setitem__(40, l[40].replace("R", '"R"').replace("C\t", '"C"\t')))
    case("carriage_return", lambda l: l.__setitem__(41, l[41].replace("\t", "\r\t", 1)))
    case("non_ascii_md", lambda l: l.__setitem__(42, "\t".join(
        (v if i != 10 else "\udce9") for i, v in enumerate(l[42].split("\t")))))
    case("non_ascii_two_columns", lambda l: l.__setitem__(43, "\t".join(
        (v if i not in (4, 10) else "\udce9") for i, v in enumerate(l[43].split("\t")))))
    case("spaces", lambda l: l.__setitem__(44, l[44].replace("\t", " \t", 2)))
    case("exponent_and_sign", lambda l: l.__setitem__(45, "\t".join(
        (v if i != 6 else "+1.5e-3") for i, v in enumerate(l[45].split("\t")))))
    case("blank_lines", lambda l: l.insert(46, "   "))
    case("fractional_cycle", lambda l: l.__setitem__(47, "\t".join(
        (v if i != 2 else "3.5") for i, v in enumerate(l[47].split("\t")))))
    case("no_trailing_tab", lambda l: None, trailing_tab=False)
    return cases


def durations(rows: int, seed: int) -> pd.Series:
    rng = random.Random(seed)
    values = []
    for _ in range(rows):
        seconds = rng.random() * 9 * 86400
        day, rest = divmod(seconds, 86400)
        hours, rest = divmod(rest, 3600)
        minutes, sec = divmod(rest, 60)
        values.append(f"{int(day)}d {int(hours):02d}:{int(minutes):02d}:{sec:06.3f}")
    return pd.Series(values, index=pd.RangeIndex(10, 10 + rows))


DURATION_EDGES = {
    "padded": pd.Series(["  0d 00:00:00  ", "1d 23:59:59.999", "12d 01:02:03"]),
    "whole_seconds": pd.Series(["0d 00:00:01", "3d 04:05:06"]),
    "bad_hour": pd.Series(["0d 24:00:00"]),
    "bad_minute": pd.Series(["0d 00:60:00"]),
    "missing_day": pd.Series(["00:01:00"]),
    "unicode_digit": pd.Series(["٣d 00:00:01"]),
    "nbsp": pd.Series([" 0d 00:00:01"]),
    "nan": pd.Series(["0d 00:00:01", None]),
    "numbers": pd.Series([1.5, 2.0]),
    "empty": pd.Series([], dtype=object),
    "trailing_newline": pd.Series(["0d 00:00:01\n"]),
}


def phase_frames() -> dict[str, tuple[pd.DataFrame, list[str]]]:
    frames = {}
    for source in sorted(GOLDEN.glob("*.ndax")):
        raw = parsing.parse_timeseries(source)
        frames[source.stem] = (raw, time_capacity_derived.phase_from_raw(raw))
    rng = np.random.default_rng(7)
    n = 5_000
    cycles = np.repeat(np.arange(1, 51), 100).astype(float)
    charge = np.tile(np.linspace(0, 10, 100), 50)
    charge[rng.choice(n, 400, replace=False)] = np.nan
    charge[[120, 121, 130, 4999]] = [9.0, 1.0, 0.2, np.nan]
    discharge = np.where(rng.random(n) < 0.5, charge * 0.9, np.nan)
    phases = list(rng.choice(["charge", "discharge", "rest"], n))
    edge = pd.DataFrame({"cycle": cycles, "charge_capacity_mah": charge, "discharge_capacity_mah": discharge})
    frames["synthetic"] = (edge, phases)
    nan_cycles = edge.copy()
    nan_cycles.loc[200:260, "cycle"] = np.nan
    nan_cycles.loc[300:305, "cycle"] = 2.5
    frames["nan_cycles"] = (nan_cycles, phases)
    repeated = edge.copy()
    repeated.loc[4000:4099, "cycle"] = 1.0
    frames["repeated_cycle"] = (repeated, phases)
    resets = pd.DataFrame({"cycle": np.ones(12), "charge_capacity_mah": [1, 5, np.nan, 2, 6, 7, np.nan, np.nan, 3, 2.9, -0.0, 4]})
    frames["resets_across_nan"] = (resets, ["charge"] * 12)
    frames["int_cycles"] = (edge.assign(cycle=edge.cycle.astype("int64")), phases)
    frames["nullable_cycles"] = (nan_cycles.assign(cycle=nan_cycles.cycle.astype("Float64")), phases)
    frames["no_cycle_column"] = (edge.drop(columns="cycle"), phases)
    frames["standby"] = (edge.assign(maccor_standby_phase=np.where(np.arange(n) % 7 == 0, "charge", None)), phases)
    frames["empty"] = (edge.iloc[:0], [])
    return frames


def time_frames(frames) -> dict[str, pd.DataFrame]:
    out = {name: frame for name, (frame, _) in frames.items() if "time_s" in frame}
    rng = np.random.default_rng(11)
    t = np.tile(np.arange(100, dtype=float), 30)
    cycles = np.repeat(np.arange(30), 100).astype(float)
    cycles[[5, 6, 700]] = [np.nan, np.inf, 3.5]
    cycles[2000:2100] = 2.0
    cycles[2500] = -0.0
    t[rng.choice(len(t), 50, replace=False)] = np.nan
    out["synthetic"] = pd.DataFrame({"time_s": t, "cycle": cycles})
    out["huge_cycle"] = pd.DataFrame({"time_s": [1.0, 2.0], "cycle": [2.0 ** 60, 3.0]})
    out["empty"] = pd.DataFrame({"time_s": [], "cycle": []})
    return out


def outcome(function, *args):
    try:
        return ("ok", function(*args))
    except Exception as exc:  # noqa: BLE001 -- the class and message are the compared result
        return ("error", type(exc).__name__, str(exc))


def capture(folder: Path) -> dict:
    snap = {}
    big = maccor_file(folder / "big.txt", maccor_rows(62_426, 1))
    snap["maccor/big"] = outcome(maccor_text._read_records, big)
    for name, path in malformed_maccor(folder).items():
        snap[f"maccor/{name}"] = outcome(maccor_text._read_records, path)
    snap["duration/big"] = outcome(maccor_records._duration_minutes, durations(50_295, 2))
    for name, series in DURATION_EDGES.items():
        snap[f"duration/{name}"] = outcome(maccor_records._duration_minutes, series)
    frames = phase_frames()
    for name, (frame, phases) in frames.items():
        snap[f"phase/{name}"] = outcome(time_capacity_derived.phase_capacity, frame, phases)
    for name, frame in time_frames(frames).items():
        snap[f"time/{name}"] = outcome(cache._consecutive_time_metadata, frame)
    for source in sorted(GOLDEN.glob("*.ndax")):
        snap[f"header/{source.stem}"] = outcome(parsing.read_header_metadata, source)
    return snap


def same(a, b) -> bool:
    if type(a) is not type(b):
        return False
    if isinstance(a, pd.DataFrame):
        return a.equals(b) and list(a.dtypes) == list(b.dtypes) and list(a.columns) == list(b.columns) and a.index.equals(b.index)
    if isinstance(a, pd.Series):
        return a.equals(b) and a.dtype == b.dtype and a.name == b.name and a.index.equals(b.index)
    if isinstance(a, np.ndarray):
        return a.dtype == b.dtype and a.shape == b.shape and np.array_equal(a, b, equal_nan=True) and (
            a.dtype.kind != "f" or np.array_equal(np.signbit(a), np.signbit(b)))
    if isinstance(a, dict):
        return a.keys() == b.keys() and list(a) == list(b) and all(same(a[k], b[k]) for k in a)
    if isinstance(a, (list, tuple)):
        return len(a) == len(b) and all(same(x, y) for x, y in zip(a, b))
    if isinstance(a, float) and np.isnan(a):
        return np.isnan(b)
    return a == b


def timings(folder: Path, repeats: int) -> dict[str, float]:
    big = maccor_file(folder / "big.txt", maccor_rows(62_426, 1))
    series = durations(50_295, 2)
    raw = parsing.parse_timeseries(GOLDEN / "cycles_time_steps.ndax")
    phases = time_capacity_derived.phase_from_raw(raw)
    cases = {
        "maccor_text_read_records_62k": lambda: maccor_text._read_records(big),
        "maccor_duration_minutes_50k": lambda: maccor_records._duration_minutes(series),
        "phase_capacity_71k": lambda: time_capacity_derived.phase_capacity(raw, phases),
        "consecutive_time_metadata_71k": lambda: cache._consecutive_time_metadata(raw),
    }
    result = {}
    for name, run in cases.items():
        run()
        samples = []
        for _ in range(repeats):
            start = time.perf_counter()
            run()
            samples.append((time.perf_counter() - start) * 1000)
        result[name] = statistics.median(samples)
    return result


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--write")
    parser.add_argument("--compare")
    parser.add_argument("--repeats", type=int, default=5)
    args = parser.parse_args()
    folder = Path(tempfile.mkdtemp(prefix="cx-spec138-1-files-"))
    try:
        if args.write or args.compare:
            snap = capture(folder)
            if args.write:
                Path(args.write).write_bytes(pickle.dumps(snap))
                print(f"Wrote {len(snap)} outcomes")
                return 0
            else:
                before = pickle.loads(Path(args.compare).read_bytes())
                differ = [key for key in before if key not in snap or not same(before[key], snap[key])]
                extra = sorted(set(snap) - set(before))
                for key in differ:
                    print("DIFFERS", key, str(before[key])[:300], "->", str(snap.get(key))[:300])
                print(f"{len(before)} outcomes, {len(differ)} differ, {len(extra)} new")
                return 1 if differ else 0
        for name, ms in timings(folder, args.repeats).items():
            print(f"{name:34s} {ms:9.1f} ms")
        return 0
    finally:
        shutil.rmtree(folder, ignore_errors=True)
        shutil.rmtree(_DATA, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
