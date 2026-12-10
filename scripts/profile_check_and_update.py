"""Spec 132.2 investigation: "Check and update" and reopening analyses, simulated.

Builds a disposable library like the one reported: ``--cells`` Cells (one
Neware ``.ndax`` source each, on a folder classified as a network location),
``--analyses`` analyses of ``--cells-per-analysis`` Cells, each with
``--plots`` saved Cycles plots (capacity and polarization vs cycle). It
prepares every saved plot's result once, as an earlier session would have,
then replaces each source with a larger file (the "grown" test) and runs the
real "Check and update" job (``library.start_source_check_job`` with
``update_after_check``). Afterwards it replays, plot by plot, the backend
requests the editor makes for each saved-plot thumbnail.

With ``--latency``, source I/O pays a modelled network cost: a delay per
open, stat and read request, and a transfer rate shared by all threads (the share's
total rate, not per file). Process pools are replaced by threads so the model
also covers the work they would do; the report says so.

Timings, counts and sizes only: no paths or names. The data root and corpus
are temporary and removed unless ``--keep`` is given (then the report gives
the folder, for a browser check on the same library).

    python scripts\\profile_check_and_update.py --latency --output %TEMP%\\cx-update.json
    python scripts\\profile_check_and_update.py --cells 12 --analyses 1 --plots 4   (quick)
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile
import threading
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GOLDEN = ROOT / "tests" / "fixtures" / "golden_analysis"

# Twelve saved Cycles plots: quantity x how the Cells are shown.
PLOT_QUANTITIES = ("discharge_capacity", "charge_capacity", "capacity_retention", "coulombic_efficiency",
                   "polarization", "polarization_pct")
PLOT_AGGREGATIONS = ("individual", "replicate_mean")


class Timers:
    """Call counts and inclusive seconds per wrapped function (thread-safe)."""

    def __init__(self):
        self.lock = threading.Lock()
        self.values: dict[str, list[float]] = defaultdict(list)
        self.restore: list = []

    def wrap(self, module, name: str, label: str | None = None) -> None:
        real = getattr(module, name, None)
        if real is None:
            return
        label = label or f"{module.__name__.rsplit('.', 1)[-1]}.{name}"

        def wrapper(*args, **kwargs):
            started, cpu = time.perf_counter(), time.thread_time()
            try:
                return real(*args, **kwargs)
            finally:
                with self.lock:
                    self.values[label].append((time.perf_counter() - started, time.thread_time() - cpu))

        setattr(module, name, wrapper)
        self.restore.append((module, name, real))

    def unwrap(self) -> None:
        for module, name, real in reversed(self.restore):
            setattr(module, name, real)
        self.restore.clear()

    def snapshot(self, reset: bool = True) -> dict:
        with self.lock:
            report = {label: {"calls": len(values), "total_s": round(sum(v[0] for v in values), 3),
                              "cpu_s": round(sum(v[1] for v in values), 3),
                              "max_s": round(max(v[0] for v in values), 3)}
                      for label, values in sorted(self.values.items()) if values}
            if reset:
                self.values.clear()
        return report


class StackSampler:
    """Every ``interval`` s, the stack of every other thread: wall time by function.

    Only CellXplorer frames (``backend/app``) and the link model's sleep are
    named; ``inclusive`` counts a function once per sample if it is anywhere on
    a busy thread's stack, ``leaf`` names the innermost CellXplorer frame (or
    "link wait" when the thread sleeps in the network model). Idle waits
    (locks, queues, the job's polling sleep) are left out.
    """

    IDLE = frozenset({"wait", "_wait_for_tstate_lock", "get", "select", "_worker", "acquire", "join"})

    def __init__(self, interval: float = 0.005, *, include_main: bool = False):
        self.interval = interval
        self.include_main = include_main
        self.stop_event = threading.Event()
        self.thread = threading.Thread(target=self._run, name="profile-sampler", daemon=True)
        self.inclusive: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
        self.leaf: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
        self.samples: dict[str, float] = defaultdict(float)
        self.phase = "setup"
        self.app = os.path.normcase(str(ROOT / "backend" / "app"))

    def _label(self, frame) -> str | None:
        filename = os.path.normcase(frame.f_code.co_filename)
        if filename.startswith(self.app):
            module = os.path.relpath(filename, self.app).replace(os.sep, ".")[:-3]
            return f"{module}.{frame.f_code.co_name}"
        return None

    def _run(self) -> None:
        own = threading.get_ident()
        last = time.perf_counter()
        while not self.stop_event.wait(self.interval):
            # Weight each sample by the time since the last one: under load the
            # sampler runs late, and a fixed weight would undercount.
            now = time.perf_counter()
            weight, last = now - last, now
            phase = self.phase
            for ident, frame in sys._current_frames().items():
                if ident == own or (ident == threading.main_thread().ident and not self.include_main):
                    continue
                if frame.f_code.co_name in self.IDLE:
                    continue
                names, leaf, link_wait = [], None, False
                current = frame
                while current is not None:
                    if current.f_code.co_name == "delay" and "profile" in current.f_code.co_filename:
                        link_wait = True
                    label = self._label(current)
                    if label is not None:
                        names.append(label)
                        leaf = leaf or label
                    current = current.f_back
                if not names:
                    continue
                if "routers.library._sleep" in names or names[0].endswith("._sleep"):
                    continue
                self.samples[phase] += weight
                for name in set(names):
                    self.inclusive[phase][name] += weight
                self.leaf[phase]["link wait (network model)" if link_wait else leaf] += weight

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.stop_event.set()
        self.thread.join()
        return False

    def report(self, top: int = 25) -> dict:
        result = {}
        for phase, seconds in self.samples.items():
            result[phase] = {
                "busy_thread_s": round(seconds, 1),
                "inclusive_s": {k: round(v, 2) for k, v in
                                sorted(self.inclusive[phase].items(), key=lambda kv: -kv[1])[:top]},
                "leaf_s": {k: round(v, 2) for k, v in
                           sorted(self.leaf[phase].items(), key=lambda kv: -kv[1])[:top]},
            }
        return result


class SharedLink:
    """Per-operation delays plus one transfer rate shared by every thread."""

    def __init__(self, open_ms: float, stat_ms: float, seek_ms: float, mb_s: float):
        self.open_s, self.stat_s, self.seek_s = open_ms / 1000, stat_ms / 1000, seek_ms / 1000
        self.byte_s = 1.0 / (mb_s * 1024 * 1024)
        self.lock = threading.Lock()
        self.free_at = 0.0

    def delay(self, kind: str, amount: float = 1.0) -> None:
        if kind == "bytes":
            with self.lock:
                start = max(time.perf_counter(), self.free_at)
                self.free_at = start + amount * self.byte_s
                until = self.free_at
            remaining = until - time.perf_counter()
        else:
            remaining = {"open": self.open_s, "stat": self.stat_s, "seek": self.seek_s}[kind]
        if remaining > 0:
            time.sleep(remaining)


def _guard_data_root(data: Path) -> None:
    home = Path.home().resolve()
    for name in (".cellxplorer", ".cellxplorer-beta", ".cellxplorer-alpha"):
        real = home / name
        if data.resolve() == real or real in data.resolve().parents:
            raise SystemExit("Refusing to run inside a real CellXplorer data root")


def _setup(temporary: Path):
    data = temporary / "data"
    _guard_data_root(data)
    os.environ["CELLXPLORER_DATA"] = str(data)
    sys.path.insert(0, str(ROOT / "backend"))
    sys.path.insert(0, str(ROOT))
    sys.path.insert(0, str(ROOT / "scripts"))
    import app  # noqa: F401

    sys.modules.setdefault("backend.app", sys.modules["app"])
    from app import config

    if Path(config.APP_DATA_DIR).resolve() != data.resolve():
        raise SystemExit("CELLXPLORER_DATA was not honoured; refusing to continue")
    from app.db import initialize_database

    if not initialize_database().compatible:
        raise SystemExit("disposable database did not initialize")


def _make_sources(folder: Path, count: int, *, grown: bool, salt: int) -> list[Path]:
    """Before: the 0.5 MB golden source. Grown: a 1.8-1.9 MB one (more cycles)."""
    import profile_network_import as pni

    small = GOLDEN / "sources" / "chargeability_source.ndax"
    large = [GOLDEN / "sources" / "cycles_time_steps.ndax", GOLDEN / "sources" / "dcir_source.ndax"]
    paths = []
    for index in range(count):
        target = folder / f"channel-{index % 8:02d}" / f"cell_{index:03d}.ndax"
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(large[index % 2] if grown else small, target)
        pni._vary_zip(target, salt + index)
        paths.append(target)
    return paths


def _register(paths: list[Path]) -> list[int]:
    from app.db import SessionLocal
    from app.models import Cell
    from app.routers import files
    from app.services import import_inspection

    outcomes = import_inspection.inspect_files([str(p) for p in paths], network_io=False)
    bad = [o for o in outcomes if o.inspection is None]
    if bad:
        raise SystemExit(f"{len(bad)} sources failed inspection")
    captured: dict = {}

    def capture(ids, jobs):
        captured["ids"], captured["jobs"] = dict(ids), list(jobs)
        return {"queued": bool(jobs), "count": len(jobs), "job_id": None, "status": "queued"}

    original = files.start_import_cache_jobs
    files.start_import_cache_jobs = capture
    request = files.ImportCellsRequest(cells=[
        files.ImportCellDraft(
            staged_name=f"{index:03d}-{o.inspection.filename}", source_path=o.path,
            filename=o.inspection.filename,
            inspection={"hash": o.inspection.hash, "size": o.inspection.size, "mtime_ns": o.inspection.mtime_ns},
            cell_name=f"Cell {index:03d}",
        )
        for index, o in enumerate(outcomes)
    ])
    session = SessionLocal()
    try:
        files._create_imported_cells_impl(request, session)
    finally:
        files.start_import_cache_jobs = original
    try:
        def apply(job, item):
            item = dict(item)
            item.setdefault("source_path", job.get("path"))
            item.setdefault("source_hash", job.get("hash"))
            item.setdefault("source_fingerprint", job.get("source_fingerprint"))
            files.apply_import_cache_results(session, {job["staged_name"]: captured["ids"][job["staged_name"]]},
                                             {job["staged_name"]: item})

        results = files.build_import_caches_parallel(captured.get("jobs", []), executor_cls=ThreadPoolExecutor,
                                                     progress_callback=apply)
        if any(not r.get("ok") for r in results.values()):
            raise SystemExit("cache build failed during setup")
        return [cell.id for cell in session.query(Cell).order_by(Cell.id).all()]
    finally:
        session.close()


def _saved_plots(base: dict, analysis_index: int, count: int) -> list[dict]:
    plots = []
    stamp = datetime.now(timezone.utc).isoformat()
    for index in range(count):
        quantity = PLOT_QUANTITIES[index % len(PLOT_QUANTITIES)]
        aggregation = deepcopy(base["aggregation"])
        aggregation["mode"] = PLOT_AGGREGATIONS[(index // len(PLOT_QUANTITIES)) % len(PLOT_AGGREGATIONS)]
        presentation = deepcopy(base["presentation"])
        presentation["quantity"] = quantity
        plots.append({
            "id": f"plot-{analysis_index}-{index:02d}", "name": f"{quantity} {aggregation['mode']}",
            "tab": "cycles", "modified_at": stamp,
            "selection": {"exclusions": [], "hidden_replicate_group_ids": []},
            "computation": deepcopy(base["computation"]), "aggregation": aggregation,
            "presentation": presentation,
        })
    return plots


def _create_analyses(cell_ids: list[int], analyses: int, per_analysis: int, plots: int) -> list[int]:
    from app.db import SessionLocal
    from app.models import Analysis, ReplicateGroup, ReplicateGroupCell

    base = json.loads((GOLDEN / "specs" / "cycles_baseline.json").read_text(encoding="utf-8"))
    session = SessionLocal()
    ids = []
    try:
        for index in range(analyses):
            chosen = [cell_ids[(index * per_analysis + offset) % len(cell_ids)] for offset in range(per_analysis)]
            entries = []
            # Replicate groups of three, as a scientist would group them.
            for start in range(0, len(chosen), 3):
                group = ReplicateGroup(name=f"Group {index}-{start // 3}")
                session.add(group)
                session.flush()
                for position, cell_id in enumerate(chosen[start:start + 3]):
                    session.add(ReplicateGroupCell(group_id=group.id, cell_id=cell_id, position=position))
                entries.append({"kind": "replicate_group", "ref_id": group.id})
            spec = deepcopy(base)
            spec["title"] = f"Analysis {index}"
            spec["selection"] = {"entries": entries, "exclusions": [], "hidden_replicate_group_ids": []}
            spec["saved_plots"] = _saved_plots(base, index, plots)
            analysis = Analysis(title=spec["title"], spec=spec)
            session.add(analysis)
            session.flush()
            ids.append(analysis.id)
        session.commit()
    finally:
        session.close()
    return ids


def _plot_spec(analysis, plot: dict) -> dict:
    spec = deepcopy(analysis.spec)
    spec["computation"] = deepcopy(plot["computation"])
    spec["aggregation"] = deepcopy(plot["aggregation"])
    spec["presentation"] = deepcopy(plot["presentation"])
    return spec


def _open_analyses(analysis_ids: list[int]) -> dict:
    """The backend requests the editor makes per saved-plot thumbnail, plot by plot."""
    from fastapi import HTTPException

    from app.db import SessionLocal
    from app.models import Analysis
    from app.routers import analyses as routes

    report = {}
    session = SessionLocal()
    try:
        for analysis_id in analysis_ids:
            analysis = session.get(Analysis, analysis_id)
            rows = []
            for plot in analysis.spec.get("saved_plots", []):
                row = {}
                for step, call in (
                    ("thumbnail_lookup", lambda: routes.lookup_plot_thumbnail(
                        analysis_id, plot["id"], routes.PlotArtifactLookup(signature="sim"), session)),
                    ("artifact_lookup", lambda: routes.lookup_plot_artifact(
                        analysis_id, plot["id"], routes.PlotArtifactLookup(signature="sim"), session)),
                    ("compute", lambda: routes.compute_analysis(
                        analysis_id, routes.ComputeRequest(spec=_plot_spec(analysis, plot)), session)),
                ):
                    started = time.perf_counter()
                    try:
                        call()
                        row[step + "_status"] = 200
                    except HTTPException as exc:
                        row[step + "_status"] = exc.status_code
                    row[step + "_s"] = round(time.perf_counter() - started, 3)
                rows.append(row)
            report[f"analysis_{len(report)}"] = {
                "plots": len(rows),
                "sum_s": round(sum(v for r in rows for k, v in r.items() if k.endswith("_s")), 3),
                "per_step_s": {step: round(sum(r[step + "_s"] for r in rows), 3)
                               for step in ("thumbnail_lookup", "artifact_lookup", "compute")},
                "statuses": sorted({(k, v) for r in rows for k, v in r.items() if k.endswith("_status")}),
            }
    finally:
        session.close()
    return report


def _warm(analysis_ids: list[int]) -> float:
    from app.db import SessionLocal
    from app.models import Analysis
    from app.routers import analyses as routes

    started = time.perf_counter()
    session = SessionLocal()
    try:
        for analysis_id in analysis_ids:
            analysis = session.get(Analysis, analysis_id)
            for plot in analysis.spec.get("saved_plots", []):
                routes.compute_analysis(analysis_id, routes.ComputeRequest(spec=_plot_spec(analysis, plot)), session)
    finally:
        session.close()
    return time.perf_counter() - started


def _run_check_and_update(timeout_s: float, sampler: "StackSampler | None" = None) -> dict:
    from app.db import SessionLocal
    from app.routers import library

    session = SessionLocal()
    try:
        started_job = library.start_source_check_job(session, update_after_check=True)
    finally:
        session.close()
    job_id = started_job["id"]
    started = time.perf_counter()
    marks: dict[str, float] = {}
    cpu: dict[str, float] = {}
    last_phase, cpu_mark = None, time.process_time()
    while time.perf_counter() - started < timeout_s:
        snapshot = library._source_check_job_snapshot(job_id) or {}
        status = snapshot.get("status")
        phase = str(snapshot.get("phase") or status)
        marks.setdefault(phase, round(time.perf_counter() - started, 2))
        if phase != last_phase:
            now_cpu = time.process_time()
            if last_phase is not None:
                cpu[last_phase] = round(cpu.get(last_phase, 0) + now_cpu - cpu_mark, 2)
            last_phase, cpu_mark = phase, now_cpu
            if sampler is not None:
                sampler.phase = phase
        if status not in ("queued", "running"):
            break
        time.sleep(0.1)
    elapsed = time.perf_counter() - started
    if last_phase is not None:
        cpu[last_phase] = round(cpu.get(last_phase, 0) + time.process_time() - cpu_mark, 2)
    snapshot = library._source_check_job_snapshot(job_id) or {}
    return {
        "elapsed_s": round(elapsed, 2), "status": snapshot.get("status"), "phase_first_seen_s": marks,
        "process_cpu_s_by_phase": cpu,
        "counts": {key: snapshot.get(key) for key in ("total", "completed", "changed", "unchanged", "missing",
                                                         "failed", "update_total", "update_completed")},
    }


def run(args) -> dict:
    temporary = Path(tempfile.mkdtemp(prefix="cxupd-"))
    report: dict = {"args": vars(args), "data_root": "disposable"}
    try:
        _setup(temporary)
        from app.routers import library
        from app.services import (analysis_cache, analysis_engine, cache, cache_maintenance, calc,
                                  network_paths, parsing, scanner)

        share = temporary / "share"
        started = time.perf_counter()
        paths = _make_sources(share, args.cells, grown=False, salt=0)
        cell_ids = _register(paths)
        analysis_ids = _create_analyses(cell_ids, args.analyses, args.cells_per_analysis, args.plots)
        report["setup"] = {"cells": len(cell_ids), "analyses": len(analysis_ids),
                           "plots_per_analysis": args.plots, "seconds": round(time.perf_counter() - started, 1),
                           "bytes_before": sum(p.stat().st_size for p in paths)}
        report["warm_before_s"] = round(_warm(analysis_ids), 2)

        # The tests ran on: every source grows (new content, new hash).
        grown = _make_sources(share, args.cells - args.unchanged, grown=True, salt=10_000)
        # A running cycler last wrote the file some time ago; a file written in
        # the last 5 minutes is read again by the update (Spec 128.2 P4 rule).
        stamp = time.time() - args.grown_age_s
        for path in grown:
            os.utime(path, (stamp, stamp))
        report["grown"] = {"files": len(grown), "unchanged": args.unchanged, "age_s": args.grown_age_s}
        report["bytes_after"] = sum(p.stat().st_size for p in grown)

        timers = Timers()
        for module, name in ((parsing, "compute_hash"), (parsing, "capture_source_fingerprint"),
                             (parsing, "parse_timeseries"), (parsing, "read_header_metadata"),
                             (scanner, "update_source_from_path"), (cache, "build"),
                             (cache_maintenance, "invalidate_cell_dependents"),
                             (analysis_cache, "delete_analysis_artifacts"),
                             (analysis_cache, "saved_plot_data_signature"),
                             (analysis_engine, "compute"),
                             (cache, "_verified_cache_identity"), (cache, "_require_source_fingerprint"),
                             (cache, "_publish_optimized_raw"), (cache, "_write_atomic"),
                             (cache, "prepare_time_capacity_derived"), (calc, "per_cycle"),
                             (scanner, "_remove_replaced_cache"),
                             (library, "_record_source_check_result"), (library, "_source_adoption_skip_reason")):
            timers.wrap(module, name)
        warmup = getattr(cache_maintenance, "warmup", None)
        if warmup is not None:
            timers.wrap(warmup, "enqueue_analyses", "warmup.enqueue_analyses")
        original_pool = library.process_pool_executor
        library.process_pool_executor = lambda workers: ThreadPoolExecutor(max_workers=workers)
        report["process_pools"] = "replaced by threads so the link model applies"
        if args.no_stability_wait:
            library._sleep = lambda seconds: None
        link = None
        if args.latency:
            import profile_network_import as pni

            link = SharedLink(args.open_ms, args.stat_ms, args.seek_ms, args.bandwidth_mb_s)
            account = pni.IOAccount({"stat_ms": 0, "open_ms": 0, "seek_ms": 0, "bandwidth_mb_s": 1, "scale": 0})
            account.delay = link.delay
            real_read = account.read

            def read_with_request(key, count, _real=real_read):
                # One round trip per read request (a seek is local; the read
                # after it is what crosses the network), then the bytes.
                link.delay("seek")
                _real(key, count)

            account.read = read_with_request
            account.seek = lambda key, distance: None
            app_dir = os.path.normcase(str(ROOT / "backend" / "app"))
            stat_sites: dict[str, int] = defaultdict(int)
            real_stat = account.stat

            def stat_with_site(key, _real=real_stat):
                # Which CellXplorer function asked: the first backend/app frame.
                frame = sys._getframe(1)
                while frame is not None and not os.path.normcase(frame.f_code.co_filename).startswith(app_dir):
                    frame = frame.f_back
                site = "outside the app" if frame is None else (
                    f"{Path(frame.f_code.co_filename).stem}.{frame.f_code.co_name}")
                with account.lock:
                    stat_sites[site] += 1
                _real(key)

            account.stat = stat_with_site
            account.track(grown)
            pni.install_accounting(account)
            report["link_model"] = {"open_ms": args.open_ms, "stat_ms": args.stat_ms,
                                    "read_request_ms": args.seek_ms, "shared_mb_s": args.bandwidth_mb_s}
        try:
            with network_paths.treat_as_network(share):
                sampler = StackSampler() if args.sample else None
                if sampler is not None:
                    with sampler:
                        report["check_and_update"] = _run_check_and_update(args.timeout, sampler)
                    report["check_and_update"]["stack_samples"] = sampler.report()
                else:
                    report["check_and_update"] = _run_check_and_update(args.timeout)
                report["check_and_update"]["functions"] = timers.snapshot()
                if args.latency:
                    totals = defaultdict(int)
                    for records in account.records.values():
                        for record in records.values():
                            for field, value in record.items():
                                totals[field] += value
                    report["check_and_update"]["source_io"] = dict(totals)
                    report["check_and_update"]["full_reads_per_source"] = round(
                        totals["bytes_read"] / max(1, report["bytes_after"]), 2)
                    report["check_and_update"]["stat_sites"] = dict(
                        sorted(stat_sites.items(), key=lambda item: -item[1]))
                    account.records.clear()
                if args.skip_open:
                    return report
                timers.values.clear()
                started = time.perf_counter()
                if args.sample:
                    sampler = StackSampler(include_main=True)
                    sampler.phase = "open"
                    with sampler:
                        report["open_analyses"] = _open_analyses(analysis_ids)
                    report["open_analyses"]["stack_samples"] = sampler.report(top=40)
                else:
                    report["open_analyses"] = _open_analyses(analysis_ids)
                report["open_analyses"]["total_s"] = round(time.perf_counter() - started, 2)
                report["open_analyses"]["functions"] = timers.snapshot()
        finally:
            library.process_pool_executor = original_pool
            timers.unwrap()
        if warmup is not None and hasattr(warmup, "_tasks"):
            report["warmup_queue_length"] = len(getattr(warmup, "_tasks"))
        return report
    finally:
        if args.keep:
            report["kept"] = str(temporary)
        else:
            try:
                from app.db import engine

                engine.dispose()
            except Exception:  # noqa: BLE001
                pass
            shutil.rmtree(temporary, ignore_errors=True)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--cells", type=int, default=72)
    parser.add_argument("--analyses", type=int, default=3)
    parser.add_argument("--cells-per-analysis", type=int, default=24)
    parser.add_argument("--plots", type=int, default=12)
    parser.add_argument("--latency", action="store_true", help="model the share: per-request delays and a shared rate")
    parser.add_argument("--open-ms", type=float, default=70.0)
    parser.add_argument("--stat-ms", type=float, default=35.0)
    parser.add_argument("--seek-ms", type=float, default=35.0, help="round trip per read request")
    parser.add_argument("--bandwidth-mb-s", type=float, default=9.0, help="the share's total rate (Spec 130: 8-10)")
    parser.add_argument("--no-stability-wait", action="store_true", help="skip the job's stability wait")
    parser.add_argument("--sample", action="store_true", help="sample every thread's stack during the job")
    parser.add_argument("--grown-age-s", type=float, default=600.0,
                        help="how long before the check the grown files were last written")
    parser.add_argument("--unchanged", type=int, default=0, help="how many of the Cells did not grow")
    parser.add_argument("--timeout", type=float, default=1800)
    parser.add_argument("--skip-open", action="store_true",
                        help="stop after Check and update (with --keep: the state a user then opens)")
    parser.add_argument("--keep", action="store_true")
    parser.add_argument("--output")
    args = parser.parse_args(argv)
    report = run(args)
    text = json.dumps(report, indent=2, default=str)
    print(text)
    if args.output:
        Path(args.output).write_text(text, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
