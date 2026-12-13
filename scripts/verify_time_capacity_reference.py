"""Exercise real reference recordings through Time/Capacity and build an offline evidence report."""
from __future__ import annotations

import argparse
import base64
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from contextlib import contextmanager, nullcontext
from copy import deepcopy
from collections import defaultdict
from dataclasses import dataclass, field
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from unittest.mock import patch

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
PAIRINGS = ("programmed", "charge_discharge", "discharge_charge")
AXES = ("time", "capacity_mah")
MODES = ("overlap_reset", "overlap_mirror")
CELL41_MANIFEST = ROOT / ".local-regression/time-capacity/cell-41/manifest.json"


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def checksum(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def load_plot_exports(manifest, version, cases):
    """Embed unchanged program exports only when their application version and sources match."""
    if not manifest:
        return []
    gallery = read_json(manifest)
    if gallery["version"] != version:
        raise ValueError(f"PNG export manifest is for {gallery['version']}, expected {version}")
    sources = {tuple(case.hashes) for case in cases}
    groups = []
    for group in gallery["groups"]:
        figures = []
        for figure in group["figures"]:
            path = manifest.parent / figure["file"]
            if not path.resolve().is_relative_to(manifest.parent.resolve()) or tuple(figure["sources"]) not in sources:
                raise ValueError(f"Unmatched plot export or source in {group['title']}")
            content = path.read_bytes()
            if hashlib.sha256(content).hexdigest() != figure["sha256"]:
                raise ValueError(f"Plot export checksum mismatch for {path.name}")
            if content.startswith(b"\x89PNG\r\n\x1a\n"):
                mime = "image/png"
            elif content.startswith(b"\xff\xd8\xff"):
                mime = "image/jpeg"
            else:
                raise ValueError(f"Expected a PNG export or an interface screenshot for {path.name}")
            figures.append(dict(title=figure["title"], caption=figure["caption"], filename=path.name,
                mime=mime, src=f"data:{mime};base64," + base64.b64encode(content).decode("ascii")))
        groups.append(dict(title=group["title"], note=group["note"], figures=figures))
    return groups


def retained_cell41_chain():
    if not CELL41_MANIFEST.exists():
        return []
    paths = []
    for source in read_json(CELL41_MANIFEST)["sources"]:
        path = CELL41_MANIFEST.parent / source["filename"]
        if checksum(path) != source["sha256"]:
            raise ValueError(f"Checksum mismatch in the retained Cell 41 chain: {path.name}")
        paths.append(path)
    if len(paths) != 6:
        raise ValueError("The retained Cell 41 chain requires six ordered MPR sources")
    return paths


@dataclass
class Case:
    family: str
    name: str
    paths: list[Path]
    hashes: list[str]
    mode: str = "safe"
    expected: str = "plotted"
    aliases: list[str] = field(default_factory=list)


def reference_cases(families, chain=()):
    cases = []
    if "Neware" in families:
        root = ROOT / "tests/fixtures/golden_analysis"
        for item in read_json(root / "manifest.json")["sources"]:
            cases.append(Case("Neware", item["key"], [root / item["binary_path"]], [item["sha256"]]))
    if "BioLogic" in families:
        root = Path(os.environ.get("CELLXPLORER_PRIVATE_CORPUS", ROOT / ".local-regression/parser-corpus"))
        modes, names = {}, {}
        declared = set()
        for manifest in sorted(root.rglob("manifest.json")):
            data = read_json(manifest)
            for item in data if isinstance(data, list) else data["cases"]:
                digest = item["sha256"]
                declared.add(digest)
                if item.get("read_mode") == "permissive":
                    modes[digest] = "permissive"
                names[digest] = item.get("original_name") or names.get(digest) or item.get("filename")
        copies = defaultdict(list)
        for path in sorted(root.rglob("*.mpr")):
            copies[checksum(path)].append(path)
        if not copies or declared - copies.keys():
            raise ValueError("Missing retained BioLogic sources or a manifest checksum mismatch")
        for digest, paths in copies.items():
            cases.append(Case("BioLogic", names.get(digest) or paths[0].name, [paths[0]], [digest],
                              modes.get(digest, "safe"), aliases=[p.relative_to(root).as_posix() for p in paths]))
    if "Maccor" in families:
        root = ROOT / "data/maccor-audit"
        expectations = {r["id"]: r for r in read_json(root / "record-formats-validation.json")["results"]}
        for item in read_json(root / "manifest.json")["cases"]:
            ref = expectations.pop(item["id"])
            if item["sha256"] != ref["sha256"]:
                raise ValueError(f"Maccor source identity differs between manifests for {item['id']}")
            cases.append(Case("Maccor", item["id"], [root / item["local_path"]], [item["sha256"]],
                              expected=ref["result"]))
        if expectations:
            raise ValueError("Maccor expectations have no matching source")
        receipt = read_json(root / "large-file-profile/copy-receipt.json")
        path = root / "large-file-profile" / Path(receipt["local"]).name
        cases.append(Case("Maccor", "Large-file reference", [path], [receipt["sha256"]]))
    if chain:
        digests = [checksum(p) for p in chain]
        for i, (path, digest) in enumerate(zip(chain, digests, strict=True), 1):
            if not any(case.hashes == [digest] for case in cases):
                cases.append(Case("BioLogic", f"Cell 41 · source {i}", [path], [digest]))
        cases.append(Case("Continued cell", "Cell 41", list(chain), digests))
    return cases


def numeric(trace, key):
    return np.asarray(trace[key], dtype=float)


def close(actual, expected, what, *, atol=2e-5):
    np.testing.assert_allclose(actual, expected, rtol=1e-8, atol=atol, equal_nan=True, err_msg=what)


@dataclass
class ReferenceHalf:
    cycle: int
    phase: str
    pair: int
    rows: list[int] = field(default_factory=list)
    spans: dict = field(default_factory=dict)


def reference_halves(trace):
    """Pair successive polarity runs independently using full, unrounded acquisition rows."""
    halves = []
    flags = trace.get("display_only_cycle", [False] * len(trace["cycle"]))
    gaps = set(trace.get("source_boundary_indices", ())) | set(trace.get("display_break_before", ()))
    blocks = []
    interrupted = False
    for i, (cycle, phase, flag) in enumerate(zip(trace["cycle"], trace["phase"], flags, strict=True)):
        interrupted |= i in gaps or phase == "unverified"
        if phase not in ("charge", "discharge"):
            continue
        label = 0 if flag or not cycle or cycle <= 0 else cycle
        if not blocks or blocks[-1][-1].cycle != label or (not label and interrupted):
            blocks.append([])
        block = blocks[-1]
        if not block or block[-1].phase != phase:
            pair = len(halves) if len(block) % 2 == 0 else block[-1].pair
            half = ReferenceHalf(label, phase, pair)
            block.append(half)
            halves.append(half)
        block[-1].rows.append(i)
        interrupted = False
    for axis, values in (("time", numeric(trace, "time_s") / 60), ("capacity_mah", numeric(trace, "capacity_mah"))):
        for half in halves:
            finite = values[half.rows]
            finite = finite[np.isfinite(finite)]
            if finite.size:
                half.spans[axis] = (finite[0], finite[-1] - finite[0])
    return halves


def check_view(trace, halves, axis, mode, drivers, full):
    x = numeric(trace, "display_x")
    raw = numeric(trace, "time_s") / 60 if axis == "time" else numeric(trace, "capacity_mah")
    cycle = np.asarray(trace["cycle"], dtype=float)
    phase = np.asarray(trace["phase"], dtype=object)
    uncounted = np.asarray(trace.get("display_only_cycle", np.zeros(len(x))), dtype=bool) | ~(cycle > 0)
    measured = (phase == "charge") | (phase == "discharge")
    is_mirror = mode == "overlap_mirror"
    verified = np.zeros(len(x), dtype=bool)
    charges = {h.pair: h.spans[axis][1] for h in halves if h.cycle and h.phase == "charge" and axis in h.spans}
    pairs = []
    plotted = dict(charge=0, discharge=0)
    voltage = numeric(trace, "voltage_v")
    for half in halves:
        rows = half.rows if full else np.flatnonzero((cycle == half.cycle) & (phase == half.phase) & ~uncounted)
        start, span = half.spans.get(axis, (np.nan, np.nan))
        expected = raw[rows] - start
        charge = charges.get(half.pair, np.nan)
        if is_mirror and half.phase == "discharge":
            expected = charge - expected
        close(x[rows], expected, f"{axis}/{mode}, cycle {half.cycle} {half.phase}")
        verified[rows] = True
        if np.any(np.isfinite(x[rows]) & np.isfinite(voltage[rows])):
            plotted[half.phase] += 1
        if half.phase == "discharge" and np.isfinite(charge) and np.isfinite(span):
            endpoints = x[rows]
            endpoints = endpoints[np.isfinite(endpoints)]
            begin, end = (charge, charge-span) if is_mirror else (0., span)
            assert endpoints.size, f"Missing discharge for cycle {half.cycle}"
            close(endpoints[[0,-1]], [begin,end], f"Plotted endpoints of cycle {half.cycle}")
            pairs.append(dict(cycle=half.cycle, charge=charge, discharge=span, start=endpoints[0], finish=endpoints[-1]))
    assert not np.isfinite(x[~measured | ~verified]).any(), "Recorded timeline leaked into half-cycle overlap"
    if is_mirror:
        assert not np.isfinite(x[uncounted & (phase == "discharge")]).any(), "Unpaired discharge acquired a charge anchor"
    projected = trace["shade_values"]
    assert set(drivers) == set(projected), (drivers, list(projected))
    for key in drivers:
        values = np.asarray(projected[key], dtype=float)
        assert len(values) == len(x), f"{key}: misaligned shade array"
        finite = values[np.isfinite(values)]
        domain = trace["shade_domains"].get(key)
        if len(finite):
            assert domain and domain[0] <= finite.min() + 1e-8 and domain[1] >= finite.max() - 1e-8, key
        if key == "cycle":
            close(values, np.where(uncounted, np.nan, cycle), key)
        elif key in ("voltage", "current_ma", "capacity_mah"):
            close(values, numeric(trace, "voltage_v" if key == "voltage" else key), key)
        elif key.startswith("coord:"):
            close(values[verified], x[verified], key)
        elif key == "half_cycle_mah":
            # A witnessed Maccor Standby can continue measuring its previous counter
            # at zero current. The voltage phase alone cannot identify that capability.
            standby = np.asarray([str(s).lower() == "standby" for s in trace["status"]]) if trace["status"] else np.zeros(len(x), dtype=bool)
            assert not np.isfinite(values[~measured & ~standby]).any(), "Neutral rest received half-cycle capacity"
            assert not (finite < -1e-9).any(), key
        elif key == "charge_throughput_mah":
            assert not (np.diff(finite) < -1e-8).any(), key
        elif key == "estimated_soc_pct":
            close(values, 80 + np.asarray(projected["charge_balance_mah"], dtype=float), key)
    return int(np.count_nonzero(verified & np.isfinite(x))), pairs, plotted


def render_sample(trace, downsample):
    """Use the application's voltage envelope within each uninterrupted part of a measured half."""
    n = len(trace["cycle"])
    boundaries = set(trace.get("display_break_before", ())) | set(trace.get("source_boundary_indices", ()))
    voltage = numeric(trace, "voltage_v")
    drawable = np.isfinite(voltage) & np.isfinite(numeric(trace, "display_x"))
    runs = []
    first_for_half = {}
    for i, (cycle, phase) in enumerate(zip(trace["cycle"], trace["phase"], strict=True)):
        if not drawable[i]:
            continue
        if not i or not drawable[i-1] or i in boundaries or (cycle, phase) != runs[-1][0]:
            first_for_half.setdefault((cycle, phase), len(runs))
            runs.append(((cycle, phase), []))
        runs[-1][1].append(i)
    # A multi-step programmed cycle can contain thousands of short active episodes.
    # The numerical checks above still cover the complete returned preview.
    chosen = set(np.linspace(0, len(runs) - 1, min(len(runs), 24), dtype=int)) | set(first_for_half.values())
    drawings = []
    for j in sorted(chosen):
        (_, phase), indices = runs[j]
        positions = downsample(len(indices), 48, np.ones(len(indices), dtype=bool), [voltage[indices]])
        indices = [indices[k] for k in positions]
        drawings.append(dict(phase=phase, x=[trace["display_x"][i] for i in indices],
                             y=[trace["voltage_v"][i] for i in indices],
                             shades={k: [values[i] for i in indices] for k, values in trace["shade_values"].items()}))
    return drawings


VIEW_DRIVERS = {
    ("time", "overlap_reset"): ("cycle", "voltage", "current_ma"),
    ("time", "overlap_mirror"): ("cycle", "coord:overlap_mirror:time_min", "estimated_soc_pct", "charge_balance_mah"),
    ("capacity_mah", "overlap_reset"): ("cycle", "half_cycle_mah", "charge_throughput_mah"),
    ("capacity_mah", "overlap_mirror"): ("cycle", "coord:overlap_mirror:capacity_mah", "half_cycle_mah", "capacity_mah"),
}


def _prepared_sources(function):
    """A case has a private, immutable set of ordered sources and parser versions."""
    prepared = {}

    def read(refs, *args, **kwargs):
        key = (tuple(refs), args, tuple(sorted(kwargs.items())))
        if key not in prepared:
            prepared[key] = function(refs, *args, **kwargs)
        return deepcopy(prepared[key])

    return read


def _last_transform(function, inputs, clone):
    """Share a pure row transform only for identical arguments within a pairing.

    Compare values, dtypes and row order. A filter or a different preview
    can change any of them even when the cycle selection and lengths match.
    Keep just one private snapshot. A view can freely mutate its result.
    """
    previous = None

    def transform(*args, **kwargs):
        nonlocal previous
        key, columns = inputs(*args, **kwargs)
        if previous is not None:
            last_key, last_columns, result = previous
            if key == last_key and all(
                left.equals(right) for left, right in zip(columns, last_columns, strict=True)
            ):
                return clone(result)
        result = function(*args, **kwargs)
        previous = key, tuple(column.copy() for column in columns), clone(result)
        return result

    return transform


def _source_inputs(frame, files):
    # Keep in sync with analysis_engine.source_columns.
    names = tuple(c for c in ("source_hash", "source_cycle", "display_only_cycle") if c in frame)
    key = len(frame), names, tuple((f.hash, f.filename) for f in files)
    return key, tuple(frame[c] for c in names)


def _capacity_inputs(frame, phases):
    # Keep in sync with time_capacity_derived.phase_capacity and capacity_phases.
    names = tuple(c for c in ("cycle", "charge_capacity_mah", "discharge_capacity_mah",
                              "maccor_standby_phase") if c in frame)
    return (len(frame), names, tuple(phases)), tuple(frame[c] for c in names)


def _phase_inputs(frame):
    names = tuple(c for c in ("status", "current_ma") if c in frame)
    return (len(frame), names), tuple(frame[c] for c in names)


def _voltage_inputs(frame, files, *, parser_versions=None):
    from backend.app.services.canonical_cycling import VOLTAGE_QUANTITIES

    names = tuple(c for c in ("source_hash", *VOLTAGE_QUANTITIES.values()) if c in frame)
    # Header edits can change reference labels without changing parser version.
    headers = tuple((f.hash, json.dumps(f.header_meta)) for f in files)
    key = len(frame), names, headers, tuple(sorted((parser_versions or {}).items()))
    return key, tuple(frame[c] for c in names)


def _programmed_inputs(refs, cycles, segments, missing):
    # The mixed-run fallback depends on the ordered source identities,
    # the complete programmed summary (including attrs) and its descriptors.
    from tests.cache_assets import frame_digest

    return (tuple(refs), frame_digest(cycles), deepcopy(segments), tuple(missing)), ()


@contextmanager
def prepared_pairing():
    """Recompute all views, coordinates, shading, projections and comparisons."""
    from app.services import analysis_cycle_pairing, analysis_engine as engine, time_capacity_derived

    with (
        patch.object(analysis_cycle_pairing, "measurements", _prepared_sources(analysis_cycle_pairing.measurements)),
        patch.object(analysis_cycle_pairing, "standard_fallback", _last_transform(
            analysis_cycle_pairing.standard_fallback, _programmed_inputs, deepcopy)),
        patch.object(engine, "_time_capacity_voltage_context", _last_transform(
            engine._time_capacity_voltage_context, _voltage_inputs, deepcopy)),
        patch.object(time_capacity_derived, "phase_from_raw", _last_transform(
            time_capacity_derived.phase_from_raw, _phase_inputs, list.copy)),
        patch.object(engine, "source_columns", _last_transform(
            engine.source_columns, _source_inputs, lambda result: {k: v.copy() for k, v in result.items()})),
        patch.object(engine, "_textsafe", _last_transform(
            engine._textsafe, lambda series: (series.name, (series,)), list.copy)),
        patch.object(engine, "_phase_capacity", _last_transform(
            engine._phase_capacity, _capacity_inputs, np.copy)),
    ):
        yield


def run_matrix(db, cell, case, *, timings=None):
    from app.services import analysis_engine, stitch
    spec = analysis_engine.default_spec("Reference verification")
    spec["selection"]["entries"] = [{"kind": "cell", "ref_id": cell.id}]
    config = spec["computation"].setdefault("time_capacity", {})
    config.update(view="voltage_current", time_unit="min", time_reference="test_start", cycle_start=None,
                  cycle_end=None, stacked=True, current_left="current_ma", current_right="current_density",
                  electrode_area_cm2=1, balance={"references": {str(cell.id): {
                      "basis": "measured", "start_soc_pct": 80, "capacity_mah": 100}}})
    style = spec.setdefault("presentation", {}).setdefault("plot_styles", {}).setdefault("time_capacity", {})
    prefix = f"c{cell.id}"
    def compute(axis, mode, cycles, drivers=(), *, full=False):
        channels = ["voltage", "working_potential"] if len(drivers) > 3 else ["voltage"]
        voltage_keys = [prefix + "|" + ch for ch in channels] if len(channels) > 1 else [prefix]
        keys = [*voltage_keys, prefix + "|current_left|current_ma", prefix + "|current_right|current_density"]
        config.update(x_axis=axis, display_mode=mode, cycles=cycles, voltage_channels=channels)
        style["series_overrides"] = {k: {"shades": {"enabled": True, "quantity": q}} for k, q in zip(keys, drivers)}
        response = analysis_engine.compute_time_capacity(db, spec, None, use_current_versions=True,
            precision="full" if full else "standard", compact=not full, viewport_width=960)
        trace, = response["cell_traces"]
        return trace

    rows = []
    # Pairing relabels a copy of the same acquisition rows. Keep this
    # snapshot inside the case, never across cells or full-original reports.
    routine = timings is not None
    with patch.object(stitch, "stitch_raw", _prepared_sources(stitch.stitch_raw)) if routine else nullcontext():
        for pairing in PAIRINGS:
            started = time.monotonic()
            if not routine and any(path.stat().st_size > 256 * 1024**2 for path in case.paths):
                print(f"  {pairing}: checking complete-record domains and selected half-cycles", flush=True)
            spec["computation"]["cycle_pairing"] = pairing
            with prepared_pairing() if routine else nullcontext():
                rows.extend(pairing_views(compute, pairing, case, routine=routine))
            if routine:
                timings[pairing] = time.monotonic() - started
    return rows


def pairing_views(compute, pairing, case, *, routine):
    from app.services import analysis_engine
    from tests.reference_assets import LIMIT

    rows = []
    # A continuation acquires its cycle identity only after ordered stitching.
    # Retain the preceding history for balance and the frozen mirror endpoints.
    window = list(range(22, 22 + LIMIT)) if routine and case.family == "Continued cell" else []
    overview = compute("time", "overlap_reset", window, ("cycle",))
    cycle_domain = overview.get("shade_domains", {}).get("cycle")
    labels = sorted(int(k) for k in overview.get("display_cycle_spans", {}) if int(k) > 0)
    if cycle_domain:
        labels = sorted(set(labels) | {int(v) for v in cycle_domain})
    if window:
        labels = sorted(set(labels).intersection(window))
    elif routine and len(labels) > LIMIT:
        # A pairing can infer more labels than the source's completed cycles.
        # Sample in label order, retaining the original first, middle and last.
        mid = len(labels) // 2
        indices = [*np.linspace(0, mid, LIMIT // 2, endpoint=False, dtype=int),
                   *np.linspace(mid, len(labels)-1, LIMIT - LIMIT // 2, dtype=int)]
        labels = [labels[i] for i in indices]
        overview = compute("time", "overlap_reset", labels, ("cycle",))
        assert overview.get("shade_domains", {}).get("cycle") == cycle_domain
    selected = sorted({labels[0], labels[len(labels)//2], labels[-1]} if labels else set())
    if case.family == "Continued cell":
        selected = sorted(set(selected) | ({22, 51} & set(labels)))
    # Ask the same analysis for a full scientific export, independent of display sampling.
    full = compute("capacity_mah", "overlap_reset", selected, full=True)
    halves = reference_halves(full)
    # Repeated runs with one label or uncounted halves need their exact row positions.
    half_keys = [(h.cycle, h.phase) for h in halves]
    exact = not halves or any(c == 0 for c, _ in half_keys) or len(set(half_keys)) != len(half_keys)
    standby = any(str(s).lower() == "standby" for s in full["status"])
    del full
    for axis in AXES:
        for mode in MODES:
            drivers = VIEW_DRIVERS[axis, mode]
            full_rows = exact or (standby and "half_cycle_mah" in drivers)
            trace = compute(axis, mode, selected, drivers, full=full_rows)
            if not trace["cycle"]:
                raise ValueError("A plotted source returned no measurement rows")
            verified, pairs, plotted = check_view(trace, halves, axis, mode, drivers, full_rows)
            if "cycle" in drivers:
                assert trace.get("shade_domains", {}).get("cycle") == cycle_domain
            rows.append(dict(pairing=pairing, axis=axis, mode=mode, selected=selected, pairs=pairs,
                plotted=plotted, measured_halves=len(halves),
                rows=len(trace["cycle"]), checked=verified, domain=cycle_domain, domains=trace["shade_domains"],
                resolution="full-resolution" if full_rows else "preview",
                runs=render_sample(trace, analysis_engine._downsample_indices), drivers=list(drivers)))
            if routine:
                rows[-1]["window"] = labels
            del trace
    return rows


def verify_case(db, case, *, timings=None):
    from app.models import Cell, Test, TestFile
    from app.services import scanner
    from app.services.source_format_errors import SourceFormatError
    start = time.monotonic()
    for path, digest in zip(case.paths, case.hashes, strict=True):
        if checksum(path) != digest:
            raise ValueError(f"Checksum mismatch for {case.name}")
    result = dict(family=case.family, name=case.name, files=[p.name for p in case.paths],
                  hashes=case.hashes, aliases=case.aliases, readMode=case.mode, views=[])
    if timings is not None:
        timings["checksum"] = time.monotonic() - start
        start = time.monotonic()
        result["sources"] = []
    try:
        sources = []
        for path, digest in zip(case.paths, case.hashes, strict=True):
            prepare = timings is not None and case.expected not in ("excluded", "metadata only")
            source = scanner.ingest_path(db, path, parse_now=not prepare, read_mode=case.mode)
            if source.hash != digest:
                raise ValueError("Reference changed during registration")
            if prepare:
                from tests.reference_assets import LIMIT, prepare_source
                mapping = prepare_source(db, source, limit=LIMIT if len(case.paths) == 1 else None)
                result["sources"].append(mapping)
            sources.append(source)
    except SourceFormatError as exc:
        if case.expected == "metadata only" and "only stop snapshots" in str(exc).lower():
            return dict(result, status="Stop snapshots only", reason=str(exc))
        if case.expected != "excluded":
            raise
        return dict(result, status="Expected exclusion", reason=str(exc))
    errors = [s.parse_error for s in sources if s.parse_status != "parsed"]
    if case.expected == "excluded":
        assert errors and all(errors), "Expected the unsupported export to be rejected"
        return dict(result, status="Expected exclusion", reason=str(errors[0]))
    if case.expected == "metadata only":
        assert sources[0].parse_status == "metadata_only", "Expected a metadata-only recording"
        return dict(result, status="Metadata only", reason="Stop snapshots contain no cycling measurements.")
    if errors:
        raise ValueError(str(errors))
    cell = Cell(name=case.name)
    db.add(cell)
    db.flush()
    internal = Test(cell_id=cell.id, name="internal")
    db.add(internal)
    db.flush()
    db.add_all([TestFile(test_id=internal.id, file_id=s.id, position=i) for i, s in enumerate(sources)])
    db.commit()
    if timings is not None:
        # All 18 requests see the same committed metadata for this one Cell.
        # The real scalar lookups use the loaded collection when available.
        db.refresh(cell, ["metadata_entries"])
        timings["prepare"] = time.monotonic() - start
    result["views"] = run_matrix(db, cell, case, timings=timings)
    if timings is None:
        render_batch([result])
    return dict(result, status="Verified")


def render_batch(results):
    views = [view for result in results for view in result["views"]]
    if not views:
        return
    node = ROOT / "scripts/time_capacity_reference_shades.ts"
    rendered = subprocess.run(["node", str(node)], input=json.dumps(views), text=True,
                              encoding="utf-8", capture_output=True, check=False)
    if rendered.returncode:
        raise RuntimeError(rendered.stderr[-2000:])
    output = json.loads(rendered.stdout)
    if len(output) != len(views):
        raise ValueError("Missing rendered reference views")
    offset = 0
    for result in results:
        end = offset + len(result["views"])
        result["views"] = output[offset:end]
        offset = end


def routine_case(item):
    ordinal, case = item
    import pyarrow as pa
    from sqlalchemy.orm import Session
    from app import models
    from app.services import cache
    from app.services.filesystem_cleanup import TemporaryDirectory
    from app.services.time_capacity_workers import process_rss_bytes
    from tests.db_template import memory_engine

    pa.set_cpu_count(1)
    pa.set_io_thread_count(1)
    start = time.monotonic()
    timings = dict(ordinal=ordinal)
    engine = memory_engine(models.Base.metadata)
    try:
        # A chain can contain the very same bytes as a short single-source fixture.
        with (TemporaryDirectory(prefix="cxr-") as work,
              patch.object(cache, "CACHE_DIR", Path(work)),
              Session(engine, expire_on_commit=False) as db):
            result = verify_case(db, case, timings=timings)
    except Exception as exc:
        # Report the operation without printing a private source path or message.
        import traceback

        where = traceback.extract_tb(exc.__traceback__)[-1]
        code = getattr(exc, "winerror", None)
        raise RuntimeError(f"Reference {ordinal} failed ({type(exc).__name__}, "
                           f"{where.name}:{where.lineno}, winerror={code})") from exc
    finally:
        engine.dispose()
    timings.update(elapsed=time.monotonic() - start, rss_bytes=process_rss_bytes(),
                   hits=sum(s["hit"] for s in result["sources"]), assets=len(result["sources"]))
    for source in result["sources"]:
        del source["hit"]
    return result, timings


def routine_report(args, cases, version):
    """Run bounded, isolated cases and render batches in manifest order."""
    import multiprocessing

    started = time.monotonic()
    from scripts.run_backend_tests import cpu_budget

    jobs = max(1, min(args.jobs, 4, len(cases), cpu_budget()))
    os.environ["CELLXPLORER_NDAX_MAX_WORKERS"] = "1"
    indexed = list(enumerate(cases, 1))
    # Dispatch the single largest recording early. Never overlap two large builds.
    large, ordinary = [], []
    for item in indexed:
        (large if any(p.stat().st_size > 256 * 1024**2 for p in item[1].paths) else ordinary).append(item)
    if jobs == 1:
        pairs = list(map(routine_case, indexed))
    else:
        # Put the continuation and the longer recordings ahead of small independent cases.
        ordinary.sort(key=lambda item: (len(item[1].paths), sum(p.stat().st_size for p in item[1].paths)),
                      reverse=True)
        with ProcessPoolExecutor(jobs, mp_context=multiprocessing.get_context("spawn")) as workers:
            heavy = workers.submit(routine_case, large[0]) if large else None
            pairs = list(workers.map(routine_case, ordinary))
            if heavy:
                pairs.append(heavy.result())
                for item in large[1:]:
                    pairs.append(workers.submit(routine_case, item).result())
        pairs.sort(key=lambda pair: pair[1]["ordinal"])
    results = [r for r, _ in pairs]
    drawing = time.monotonic()
    # The scientific workers have exited. Reuse their slots for bounded Node batches.
    batches = [results[i:i+12] for i in range(0, len(results), 12)]
    with ThreadPoolExecutor(max_workers=jobs) as renderers:
        list(renderers.map(render_batch, batches))
    writing = time.monotonic()
    args.output.write_text(json.dumps(dict(version=version, total=len(results), cases=results),
                                     allow_nan=False, separators=(",", ":")), encoding="utf-8")
    finished = time.monotonic()
    if args.timings:
        stats = dict(jobs=jobs, elapsed=finished-started, render=writing-drawing, write=finished-writing,
                     cases=[t for _, t in pairs])
        args.timings.write_text(json.dumps(stats, indent=2), encoding="utf-8")
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--family", choices=["BioLogic", "Neware", "Maccor"], action="append")
    parser.add_argument("--case", action="append", help="Run only the named case(s)")
    parser.add_argument("--chain", type=Path, nargs="+", help="Ordered Cell 41 MPR sources")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--routine", action="store_true", help="Run shortened test inputs and write JSON once")
    parser.add_argument("--jobs", type=int, default=1, help="Routine case workers (maximum four)")
    parser.add_argument("--timings", type=Path, help="Anonymous routine phase timings (JSON)")
    parser.add_argument("--plot-exports", type=Path, default=os.environ.get("CELLXPLORER_REFERENCE_PNG_MANIFEST"),
                        help="Optional versioned manifest of actual CellXplorer PNGs and interface screenshots")
    args = parser.parse_args()
    families = args.family or ["BioLogic", "Neware", "Maccor"]
    chain = args.chain if args.chain is not None else (retained_cell41_chain() if "BioLogic" in families else [])
    cases = reference_cases(families, chain)
    if args.case:
        cases = [case for case in cases if case.name in args.case]
        if set(args.case) != {case.name for case in cases}:
            parser.error("Unknown reference case")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="cx-pair-") as private:
        os.environ["CELLXPLORER_DATA"] = private
        sys.path[:0] = [str(ROOT / "backend"), str(ROOT)]
        from app import models
        from app.config import APP_VERSION
        if args.routine:
            return routine_report(args, cases, APP_VERSION)
        gallery = load_plot_exports(args.plot_exports, APP_VERSION, cases)
        import pyarrow as pa
        from sqlalchemy import create_engine
        from sqlalchemy.orm import Session
        # Keep whole-record verification within the preflight's shared worker budget.
        pa.set_cpu_count(min(pa.cpu_count(), 2))
        pa.set_io_thread_count(min(pa.io_thread_count(), 2))
        results = []
        for case in cases:
            # Different fixture roles can intentionally contain identical source bytes.
            engine = create_engine("sqlite://")
            models.Base.metadata.create_all(engine)
            start = time.monotonic()
            print(f"Checking {case.family} / {case.name}", flush=True)
            try:
                with Session(engine, expire_on_commit=False) as db:
                    result = verify_case(db, case)
            except Exception as exc:
                import traceback
                traceback.print_exc()
                result = dict(family=case.family, name=case.name, status="Failed", reason=str(exc),
                              files=[p.name for p in case.paths], hashes=case.hashes, aliases=case.aliases, views=[])
            finally:
                engine.dispose()
            results.append(result)
            print(f"  {result['status']} ({time.monotonic()-start:.1f}s)", flush=True)
            template = (ROOT / "scripts/time_capacity_reference_report.html").read_text(encoding="utf-8")
            payload = json.dumps(dict(version=APP_VERSION, total=len(cases), cases=results,
                                      exports=gallery if len(results) == len(cases) else []),
                                 ensure_ascii=True, allow_nan=False, separators=(",", ":")).replace("<", "\\u003c")
            args.output.write_text(template.replace('"__CELLXPLORER_REFERENCE_DATA__"', payload), encoding="utf-8")
        return int(any(r["status"] == "Failed" for r in results))


if __name__ == "__main__":
    raise SystemExit(main())
