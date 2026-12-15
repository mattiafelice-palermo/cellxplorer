"""All-family JSON parity snapshot for Spec 138 D5.

Builds a disposable library from the committed golden Neware sources and
synthetic BioLogic GCPL fixtures, then records the complete serialized output of
every analysis entry point for four cohorts:

* ``neware_single``: the three golden single-source Cells;
* ``multi_source``: one Cell whose chain is two different Neware sources;
* ``gcpl``: verified BioLogic GCPL Cells with calculated, mixed and unavailable
  energy, plus an interleaved charge/discharge pair across two sources
  (``cross_source_gcpl_cycle_ids``);
* ``replicates``: a replicate group with a Cell whose cache is missing, plus
  missing Cell/group references and a duplicated entry.

Families: ``cycles``, ``cycle_energy`` (Cycles over a later cycle range, so the
energy prefix resolves before the range), ``cycle_throughput`` (Cycles with
replicate aggregation, which carries the cumulative cohort), ``diagnostic_cycles``
(the portable/MCP detector over the Cycles result), ``time_capacity``,
``charge_balance`` (Time/Capacity charge-balance view), ``dcir``,
``rate_capability`` and ``chargeability``, plus ``steps``.

An entry point that raises is recorded as ``{"error": <type>, "detail": ...}``:
on ``main`` DCIR raises when one Cell's raw data is missing (an open review
finding), and the harness records that as the expected outcome rather than a
result. Everything runs in a temporary ``CELLXPLORER_DATA``; nothing touches a
user's library or any network location.

Usage::

    python scripts/capture_analysis_parity.py --write tmp/parity-main.json
    python scripts/capture_analysis_parity.py --compare tmp/parity-main.json
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys
import tempfile
from copy import deepcopy
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]

FAMILIES = (
    "cycles",
    "cycle_energy",
    "cycle_throughput",
    "diagnostic_cycles",
    "time_capacity",
    "charge_balance",
    "dcir",
    "rate_capability",
    "chargeability",
    "steps",
)
COHORTS = ("neware_single", "multi_source", "gcpl", "replicates")


def _bootstrap_environment(data_root: Path) -> None:
    os.environ["CELLXPLORER_DATA"] = str(data_root)
    for name in ("OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
        os.environ.setdefault(name, "1")
    for path in (ROOT / "backend", ROOT / "tests", ROOT):
        if str(path) not in sys.path:
            sys.path.insert(0, str(path))


# --------------------------------------------------------------- canonical JSON


def canonical(value: Any) -> Any:
    """A JSON-safe, deterministic projection that keeps every value exact."""
    import numpy as np
    import pandas as pd

    if isinstance(value, dict):
        return {str(key): canonical(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [canonical(item) for item in value]
    if isinstance(value, (set, frozenset)):
        return sorted(canonical(item) for item in value)
    if isinstance(value, np.ndarray):
        return [canonical(item) for item in value.tolist()]
    if isinstance(value, (pd.Timestamp,)):
        return value.isoformat()
    if isinstance(value, np.generic):
        value = value.item()
    if isinstance(value, float):
        if math.isnan(value):
            return "NaN"
        if math.isinf(value):
            return "Infinity" if value > 0 else "-Infinity"
        return float.hex(value)
    if value is None or isinstance(value, (bool, int, str)):
        return value
    return repr(value)


def _outcome(call) -> Any:
    try:
        return {"result": canonical(call())}
    except Exception as error:  # recorded, not hidden: an error is an outcome
        detail = getattr(error, "detail", None)
        return {"error": type(error).__name__, "detail": canonical(detail if detail is not None else str(error))}


# ------------------------------------------------------------------ the library


def _golden_spec(name: str) -> dict:
    path = ROOT / "tests" / "fixtures" / "golden_analysis" / "specs" / f"{name}.json"
    return json.loads(path.read_text(encoding="utf-8"))


def _gcpl_raw(n_cycles: int, *, drop_energy: bool, bad_voltage_cycle: int | None = None, energy_hole: int | None = None):
    import pandas as pd

    rows, index, elapsed = [], 0, 0.0
    for cycle in range(1, n_cycles + 1):
        capacity = 2.0 * 0.99 ** (cycle - 1)
        for status, sign in (("CC_Chg", 1), ("CC_DChg", -1)):
            for fraction in (0.0, 0.5, 1.0):
                index += 1
                elapsed += 900
                rows.append({
                    "record_index": index, "cycle": cycle, "step": cycle * 2 + (0 if sign > 0 else 1),
                    "step_index": 1 if sign > 0 else 2, "status": status,
                    "time_s": 1800.0 * fraction, "total_time_s": elapsed,
                    "voltage_v": 3.3 + sign * 0.2 * (1 + fraction),
                    "current_ma": sign * 1000.0,
                    "charge_capacity_mah": capacity * fraction if sign > 0 else capacity,
                    "discharge_capacity_mah": 0.0 if sign > 0 else capacity * fraction * 0.99,
                    "charge_energy_mwh": capacity * fraction * 3.5 if sign > 0 else capacity * 3.5,
                    "discharge_energy_mwh": 0.0 if sign > 0 else capacity * fraction * 3.2,
                    "cycle_complete": True,
                    "timestamp": pd.Timestamp("2026-01-01") + pd.Timedelta(seconds=elapsed),
                })
    raw = pd.DataFrame(rows)
    if drop_energy:
        raw = raw.drop(columns=["charge_energy_mwh", "discharge_energy_mwh"])
    if bad_voltage_cycle is not None:
        raw.loc[raw.cycle.eq(bad_voltage_cycle) & raw.status.eq("CC_Chg"), "voltage_v"] = -1.0
    if energy_hole is not None and not drop_energy:
        raw.loc[raw.cycle.eq(energy_hole) & raw.status.eq("CC_DChg"), "discharge_energy_mwh"] = float("nan")
    raw.attrs["biologic_gcpl"] = {"adapter_revision": "gcpl18", "scientific_interpretation": "verified"}
    return raw


class ParityLibrary:
    """The disposable library: golden Neware Cells plus synthetic cohorts."""

    def __init__(self) -> None:
        from golden_analysis_support import GoldenFixtureEnvironment

        self.env = GoldenFixtureEnvironment.create()
        self.db = self.env.db
        self.cohorts: dict[str, list[dict]] = {}
        self._build()

    def close(self) -> None:
        self.env.close()

    # -- helpers
    def _cell_with_sources(self, name: str, sources: list) -> int:
        from app.models import Cell, Test, TestFile

        cell = Cell(name=name)
        self.db.add(cell)
        self.db.flush()
        test = Test(cell_id=cell.id, name=f"{name}-test")
        self.db.add(test)
        self.db.flush()
        for position, source in enumerate(sources):
            self.db.add(TestFile(test_id=test.id, file_id=source.id, position=position))
        self.db.flush()
        return cell.id

    def _clone_source(self, source, label: str):
        """A distinct SourceFile row whose cache is a byte copy of ``source``'s."""
        import hashlib
        import shutil

        from app.models import SourceFile
        from app.services import cache

        digest = hashlib.sha256(f"spec138-parity-clone:{label}".encode()).hexdigest()
        clone = SourceFile(
            hash=digest, path=source.path, filename=f"{label}.{source.ext}", size=source.size,
            ext=source.ext, header_meta=deepcopy(source.header_meta),
            nominal_capacity_mah=source.nominal_capacity_mah, row_count=source.row_count,
            cycle_count=source.cycle_count, parse_status="parsed", parser_version=source.parser_version,
        )
        self.db.add(clone)
        self.db.flush()
        shutil.copytree(
            cache.raw_path(source.hash, source.parser_version).parent,
            cache.raw_path(digest, source.parser_version).parent,
        )
        return clone

    def _cached_gcpl_source(self, label: str, raw) -> Any:
        import hashlib

        from app.models import SourceFile
        from app.services import cache, calc, parsing

        digest = hashlib.sha256(f"spec138-parity:{label}".encode()).hexdigest()
        identity = parsing.current_parser_identity_for_extension("mpr")
        source = SourceFile(
            hash=digest, path=str(self.env.data_root / f"{label}.mpr"), filename=f"{label}.mpr",
            size=1, ext="mpr", header_meta={}, row_count=len(raw), cycle_count=int(raw.cycle.max()),
            parse_status="parsed", parser_version=identity, location_status="offline",
        )
        self.db.add(source)
        self.db.flush()
        cache._write_atomic(raw, cache.raw_path(digest, identity))
        cache._write_atomic(calc.per_cycle(raw), cache.cycles_path(digest, identity))
        return source

    def _build(self) -> None:
        from app.models import CellMetadata, ReplicateGroup, ReplicateGroupCell, SourceFile
        from app.services import scanner

        db = self.db
        by_key = {}
        for source in self.env.manifest["sources"]:
            by_key[source["key"]] = db.query(SourceFile).filter(SourceFile.hash == source["sha256"]).one()

        self.cohorts["neware_single"] = [
            {"kind": "cell", "ref_id": 101}, {"kind": "cell", "ref_id": 102}, {"kind": "cell", "ref_id": 103},
        ]

        multi = self._cell_with_sources("parity-multi-source", [
            self._clone_source(by_key["chargeability"], "multi-first"),
            self._clone_source(by_key["cycles_time_steps"], "multi-second"),
        ])
        db.add(CellMetadata(cell_id=multi, key="active_material_mg", value="330.0"))
        self.cohorts["multi_source"] = [{"kind": "cell", "ref_id": multi}]

        # Verified GCPL: calculated energy with a negative-voltage cycle (rejected),
        # measured energy with a hole (unavailable), a calculated + measured chain
        # (mixed), and a real interleaved discharge/charge MPR pair.
        calculated = self._cached_gcpl_source("gcpl-calculated", _gcpl_raw(6, drop_energy=True, bad_voltage_cycle=2))
        measured = self._cached_gcpl_source("gcpl-measured", _gcpl_raw(5, drop_energy=False, energy_hole=3))
        chain_a = self._cached_gcpl_source("gcpl-chain-a", _gcpl_raw(3, drop_energy=True))
        chain_b = self._cached_gcpl_source("gcpl-chain-b", _gcpl_raw(4, drop_energy=False))
        gcpl_ids = [
            self._cell_with_sources("parity-gcpl-calculated", [calculated]),
            self._cell_with_sources("parity-gcpl-measured", [measured]),
            self._cell_with_sources("parity-gcpl-chain", [chain_a, chain_b]),
        ]
        from test_biologic_repeated_executions import write_repeated

        mpr_dir = self.env.data_root / "mpr"
        mpr_dir.mkdir(parents=True, exist_ok=True)
        pair = [
            scanner.ingest_path(db, write_repeated(mpr_dir / "discharge.mpr", -1), parse_now=True),
            scanner.ingest_path(db, write_repeated(mpr_dir / "charge.mpr", 1), parse_now=True),
        ]
        gcpl_ids.append(self._cell_with_sources("parity-gcpl-interleaved", pair))
        for cell_id in gcpl_ids:
            db.add(CellMetadata(cell_id=cell_id, key="active_material_mg", value="1.5"))
        self.cohorts["gcpl"] = [{"kind": "cell", "ref_id": cell_id} for cell_id in gcpl_ids]

        # Replicates: one member's cache is missing.
        missing_source = SourceFile(
            hash="5138" * 16, path=str(self.env.data_root / "missing.ndax"), filename="missing.ndax",
            size=1, ext="ndax", header_meta={}, row_count=10, cycle_count=2,
            parse_status="parsed", parser_version=by_key["dcir"].parser_version, location_status="offline",
        )
        db.add(missing_source)
        db.flush()
        missing_cell = self._cell_with_sources("parity-missing-cache", [missing_source])
        # A two-source chain whose second source's cache is missing (the DCIR
        # per-source lookup of the open review finding).
        missing_second = SourceFile(
            hash="5139" * 16, path=str(self.env.data_root / "missing-second.ndax"), filename="missing-second.ndax",
            size=1, ext="ndax", header_meta={}, row_count=10, cycle_count=2,
            parse_status="parsed", parser_version=by_key["dcir"].parser_version, location_status="offline",
        )
        db.add(missing_second)
        db.flush()
        partial_cell = self._cell_with_sources(
            "parity-partial-chain", [self._clone_source(by_key["dcir"], "partial-first"), missing_second],
        )
        group = ReplicateGroup(name="parity-replicates")
        db.add(group)
        db.flush()
        for position, cell_id in enumerate([101, missing_cell, 103, gcpl_ids[1]]):
            db.add(ReplicateGroupCell(group_id=group.id, cell_id=cell_id, position=position))
        db.commit()
        self.cohorts["replicates"] = [
            {"kind": "replicate_group", "ref_id": group.id, "label_override": "Replicates"},
            {"kind": "cell", "ref_id": 102},
            {"kind": "cell", "ref_id": 102},
            {"kind": "cell", "ref_id": partial_cell},
            {"kind": "cell", "ref_id": 987654},
            {"kind": "replicate_group", "ref_id": 987655},
        ]

    # -- specs
    def cell_ids(self, cohort: str) -> list[int]:
        from app.services import analysis_engine

        units, _missing = analysis_engine.resolve_selection(self.db, {"selection": {"entries": self.cohorts[cohort]}})
        return [unit["cell"].id for unit in units]

    def spec(self, family: str, cohort: str) -> dict:
        base_name = {
            "cycles": "cycles_baseline", "cycle_energy": "cycles_baseline",
            "cycle_throughput": "cycles_baseline", "diagnostic_cycles": "cycles_baseline",
            "time_capacity": "time_capacity_baseline", "charge_balance": "time_capacity_baseline",
            "dcir": "dcir_baseline", "steps": "steps_baseline",
            "rate_capability": "rate_capability_baseline", "chargeability": "chargeability_baseline",
        }[family]
        spec = _golden_spec(base_name)
        spec["selection"]["entries"] = deepcopy(self.cohorts[cohort])
        computation = spec.setdefault("computation", {})
        if family == "cycle_energy":
            computation["cycle_range"] = {"start": 2, "end": None}
        if family == "cycle_throughput":
            spec.setdefault("aggregation", {})["mode"] = "replicate_mean"
            computation["cycle_range"] = {"start": 3, "end": 40}
        if family == "charge_balance":
            computation["time_capacity"]["view"] = "charge_balance"
        if family in {"dcir", "steps"}:
            templates = [item for item in computation.get(family, {}).get("series") or [] if isinstance(item, dict)]
            series = []
            for cell_id in self.cell_ids(cohort):
                for index, template in enumerate(templates):
                    item = deepcopy(template)
                    item["cell_id"] = cell_id
                    item["id"] = f"spec138-{family}-{cell_id}-{index}"
                    series.append(item)
            computation[family]["series"] = series
        return spec


def run_family(db, family: str, spec: dict) -> Any:
    from app.services import analysis_engine as engine, chargeability, diagnostic_cycles, rate_capability

    if family in {"cycles", "cycle_energy", "cycle_throughput"}:
        return engine.compute(db, spec, None)
    if family == "diagnostic_cycles":
        result = engine.compute(db, spec, None)
        return {
            "default": diagnostic_cycles.find_across(result, formation_cycles=int(spec["computation"].get("formation_cycles") or 0)),
            "tight": diagnostic_cycles.find_across(result, tolerance=0.02, formation_cycles=0),
        }
    if family in {"time_capacity", "charge_balance"}:
        return engine.compute_time_capacity(db, spec, None, viewport_width=1200, precision="full")
    if family == "dcir":
        return engine.compute_dcir(db, spec, None)
    if family == "steps":
        return engine.compute_steps(db, spec, None)
    if family == "chargeability":
        return chargeability.compute(db, spec, None)
    if family == "rate_capability":
        return rate_capability.compute(db, spec, None)
    raise ValueError(family)


# Fields that differ between two captures of identical science (per-run
# clocks or memo state), found by capturing main twice.
VOLATILE_KEYS = frozenset({"computed_at", "timings", "timing", "profiling", "elapsed_ms"})


def _scrub(value: Any, roots: tuple[str, ...] = ()) -> Any:
    """Drop per-run fields and replace the disposable data folder with ``<DATA>``."""
    if isinstance(value, dict):
        return {key: _scrub(item, roots) for key, item in value.items() if key not in VOLATILE_KEYS}
    if isinstance(value, list):
        return [_scrub(item, roots) for item in value]
    if isinstance(value, str):
        for root in roots:
            value = value.replace(root, "<DATA>")
    return value


def capture() -> dict[str, Any]:
    library = ParityLibrary()
    try:
        snapshot: dict[str, Any] = {}
        root = str(library.env.data_root)
        roots = (root, root.replace("\\", "/"), Path(root).as_posix())
        for cohort in COHORTS:
            for family in FAMILIES:
                spec = library.spec(family, cohort)
                library.db.expire_all()
                snapshot[f"{cohort}/{family}"] = _scrub(_outcome(lambda: run_family(library.db, family, spec)), roots)
        return snapshot
    finally:
        library.close()


def _first_difference(expected: Any, actual: Any, path: str = "") -> str | None:
    if type(expected) is not type(actual):
        return f"{path or '/'}: {type(expected).__name__} != {type(actual).__name__}"
    if isinstance(expected, dict):
        for key in sorted(set(expected) | set(actual)):
            if key not in expected or key not in actual:
                return f"{path}/{key}: present only in {'actual' if key in actual else 'expected'}"
            found = _first_difference(expected[key], actual[key], f"{path}/{key}")
            if found:
                return found
        return None
    if isinstance(expected, list):
        if len(expected) != len(actual):
            return f"{path}: length {len(expected)} != {len(actual)}"
        for index, (left, right) in enumerate(zip(expected, actual)):
            found = _first_difference(left, right, f"{path}/{index}")
            if found:
                return found
        return None
    return None if expected == actual else f"{path}: {expected!r} != {actual!r}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--write", type=Path, help="write the snapshot to this JSON file")
    group.add_argument("--compare", type=Path, help="capture again and compare with this snapshot")
    args = parser.parse_args(argv)

    with tempfile.TemporaryDirectory(prefix="cellxplorer-parity-") as temp:
        _bootstrap_environment(Path(temp))
        snapshot = capture()
    if args.write:
        args.write.parent.mkdir(parents=True, exist_ok=True)
        args.write.write_text(json.dumps(snapshot, sort_keys=True, indent=0), encoding="utf-8")
        errors = sorted(key for key, value in snapshot.items() if "error" in value)
        print(f"wrote {len(snapshot)} outcomes to {args.write}; errors recorded for: {errors or 'none'}")
        return 0
    expected = json.loads(args.compare.read_text(encoding="utf-8"))
    actual = json.loads(json.dumps(snapshot, sort_keys=True))
    differences = {}
    for key in sorted(set(expected) | set(actual)):
        found = _first_difference(expected.get(key), actual.get(key))
        if found:
            differences[key] = found
    print(f"compared {len(actual)} outcomes: {len(differences)} differ")
    for key, found in differences.items():
        print(f"  {key}: {found[:400]}")
    return 1 if differences else 0


if __name__ == "__main__":
    raise SystemExit(main())
