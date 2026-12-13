#!/usr/bin/env python3
"""Run backend unittest modules and record how long each test takes (Spec 134).

Two modes:

* ``--module tests.test_x --report out.json`` runs one module in this process and
  writes its timing report. ``run_backend_tests.py`` uses it for modules that
  declare ``ISOLATED_PROCESS = True``.
* ``--serve --report-dir DIR`` keeps one process alive and runs many modules in
  turn, reading one module name per line from standard input (Part B). The app
  is imported once; between modules the worker restores the environment, points
  the app at the next module's data folder and clears the registered singletons.

A report holds the module's wall time, its import time, the time spent in class
and module fixtures, and every test's duration and outcome.
"""

from __future__ import annotations

import argparse
import contextlib
import contextvars
import gc
import io
import json
import os
import sys
import tempfile
import time
import traceback
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
CASE_SCOPES = {}
COVERAGE_ENV = "CELLXPLORER_TEST_COVERAGE"
RESET_FAILED = "worker reset failed"
RETIRE_WORD = "retire"
DONE_MARK = "@@cellxplorer-test-worker-done"
READY_MARK = "@@cellxplorer-test-worker-ready"


class TimedResult(unittest.TextTestResult):
    """A text result that also records every test's duration and outcome."""

    PHASES = {"_callSetUp": "setup_s", "_callTestMethod": "body_s",
              "_callTearDown": "teardown_s", "_callCleanup": "cleanup_s"}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.timings: list[list] = []
        self.phases: list[dict[str, float]] = []
        self.class_fixtures: dict[str, float] = {}
        self._test_started: float | None = None
        self._last_stop = time.perf_counter()
        self._outcome: dict[str, str] = {}
        self._current_class: str | None = None

    def _class_name(self, test) -> str:
        cls = type(test)
        return f"{cls.__module__}.{cls.__qualname__}"

    @staticmethod
    def _timed(call, phases, key):
        def measured(*args, **kwargs):
            start = time.perf_counter()
            try:
                return call(*args, **kwargs)
            finally:
                phases[key] += time.perf_counter() - start

        return measured

    def startTest(self, test):
        now = time.perf_counter()
        name = self._class_name(test)
        # Time between the previous test and this one is spent in fixtures:
        # tearDownClass of the previous class and setUpClass of this one.
        gap = now - self._last_stop
        if name != self._current_class:
            self.class_fixtures[name] = self.class_fixtures.get(name, 0.0) + gap
            self._current_class = name
        elif gap > 0.001:
            self.class_fixtures[name] = self.class_fixtures.get(name, 0.0) + gap
        self._test_started = time.perf_counter()
        super().startTest(test)
        # Wrap instance dispatch hooks only. unittest still controls whether each
        # phase runs (including skips, setup failures and async fixtures).
        self._restore = {k: vars(test)[k] for k in self.PHASES if k in vars(test)}
        self._phases = dict.fromkeys(self.PHASES.values(), 0.0)
        for attr, key in self.PHASES.items():
            setattr(test, attr, self._timed(getattr(test, attr), self._phases, key))

    def stopTest(self, test):
        for attr in self.PHASES:
            vars(test).pop(attr, None)
        vars(test).update(self._restore)
        self.phases.append({k: round(v, 6) for k, v in self._phases.items()})
        super().stopTest(test)
        now = time.perf_counter()
        started = self._test_started if self._test_started is not None else now
        test_id = test.id()
        self.timings.append(
            [test_id, round(now - started, 6), self._outcome.pop(test_id, "ok")]
        )
        self._test_started = None
        self._last_stop = now

    def _mark(self, test, outcome: str) -> None:
        test_id = getattr(test, "id", lambda: str(test))()
        self._outcome[test_id] = outcome

    def addError(self, test, err):
        self._mark(test, "error")
        super().addError(test, err)

    def addFailure(self, test, err):
        self._mark(test, "fail")
        super().addFailure(test, err)

    def addSkip(self, test, reason):
        self._mark(test, "skip")
        super().addSkip(test, reason)

    def addSubTest(self, test, subtest, err):
        if err is not None:
            self._mark(test, "fail")
        super().addSubTest(test, subtest, err)

    def addUnexpectedSuccess(self, test):
        self._mark(test, "fail")
        super().addUnexpectedSuccess(test)


def run_module_in_process(module: str, stream) -> dict:
    """Import and run one module; return its timing report."""
    started = time.perf_counter()
    loader = unittest.TestLoader()
    names = CASE_SCOPES.get(module)
    if names is not None:
        loader.testNamePatterns = names
    import_error = None
    try:
        suite = loader.loadTestsFromName(module)
    except Exception:  # noqa: BLE001 - reported as the module's failure
        import_error = traceback.format_exc()
        suite = unittest.TestSuite()
    if loader.errors:
        import_error = "\n".join(loader.errors)
    imported = time.perf_counter()

    runner = unittest.TextTestRunner(stream=stream, verbosity=1, resultclass=TimedResult)
    result = runner.run(suite)
    finished = time.perf_counter()

    tests_s = sum(item[1] for item in result.timings)
    ok = import_error is None and result.wasSuccessful()
    if import_error:
        stream.write(import_error)
    elif result.testsRun == 0 and not result.skipped and names != []:
        # As ``python -m unittest`` (exit 5): a module that runs nothing has not passed.
        ok = False
        stream.write(f"NO TESTS RAN in {module}\n")
    return {
        "module": module,
        "ok": ok,
        "tests_run": result.testsRun,
        "failures": len(result.failures) + len(result.unexpectedSuccesses),
        "errors": len(result.errors) + (1 if import_error else 0),
        "skipped": len(result.skipped),
        "import_s": round(imported - started, 6),
        "run_s": round(finished - imported, 6),
        "fixture_s": round(max(0.0, finished - imported - tests_s), 6),
        "tests": result.timings,
        "test_phases": result.phases,
        "class_fixtures": {
            name: round(value, 6) for name, value in result.class_fixtures.items()
        },
    }


def write_report(path: Path, report: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(report), encoding="utf-8")
    os.replace(temporary, path)


def run_single(module: str, report_path: Path) -> int:
    """Run one module in this fresh process (the isolated mode)."""
    sys.path.insert(0, str(ROOT))
    os.chdir(ROOT)
    measured = start_coverage()
    switch_coverage_context(measured, module)
    try:
        report = run_module_in_process(module, sys.stderr)
    finally:
        stop_coverage(measured)
    write_report(report_path, report)
    return 0 if report["ok"] else 1


def start_coverage():
    """Line coverage of ``backend/app`` when the runner asks for it (decision 10)."""
    folder = os.environ.get(COVERAGE_ENV)
    if not folder:
        return None
    import coverage  # noqa: PLC0415 - development-only dependency

    Path(folder).mkdir(parents=True, exist_ok=True)
    measured = coverage.Coverage(
        data_file=str(Path(folder) / ".coverage"),
        data_suffix=True,
        source=[str(ROOT / "backend" / "app")],
        config_file=False,
    )
    measured.start()
    return measured


def switch_coverage_context(measured, module: str) -> None:
    """Label what runs next with its module, for the quick preflight's test map (Part H.3)."""
    if measured is not None:
        measured.switch_context(module)


def stop_coverage(measured) -> None:
    if measured is not None:
        measured.stop()
        measured.save()


# --- Serve mode (Part B) ----------------------------------------------------


@contextlib.contextmanager
def _captured_descriptors(capture_path: Path):
    """Send file descriptors 1 and 2 (and Python's streams) to one file.

    Child processes a test starts inherit the same file, so their output lands
    in the module's report rather than in the worker's command channel.
    """
    sys.stdout.flush()
    sys.stderr.flush()
    saved_out = os.dup(1)
    saved_err = os.dup(2)
    saved_streams = (sys.stdout, sys.stderr)
    with open(capture_path, "w", encoding="utf-8", errors="replace") as capture:
        os.dup2(capture.fileno(), 1)
        os.dup2(capture.fileno(), 2)
        text = io.TextIOWrapper(
            os.fdopen(os.dup(capture.fileno()), "wb", buffering=0),
            encoding="utf-8",
            errors="replace",
            write_through=True,
        )
        sys.stdout = text
        sys.stderr = text
        try:
            yield text
        finally:
            try:
                text.flush()
            except Exception:  # noqa: BLE001
                pass
            sys.stdout, sys.stderr = saved_streams
            os.dup2(saved_out, 1)
            os.dup2(saved_err, 2)
            os.close(saved_out)
            os.close(saved_err)
            try:
                text.close()
            except Exception:  # noqa: BLE001
                pass


def serve(report_dir: Path) -> int:
    """Run modules named on standard input, one at a time, until it closes."""
    sys.path.insert(0, str(ROOT))
    os.chdir(ROOT)
    import test_worker_state  # noqa: PLC0415 - lives beside this script

    # Commands arrive on a private copy of stdin; children get the null device
    # so a test's subprocess can never read a module name meant for us.
    commands = os.fdopen(os.dup(0), "r", encoding="utf-8")
    replies = os.fdopen(os.dup(1), "w", encoding="utf-8", buffering=1)
    null_in = os.open(os.devnull, os.O_RDONLY)
    os.dup2(null_in, 0)
    os.close(null_in)

    sys.path.insert(0, str(ROOT / "backend"))
    measured = start_coverage()
    state = test_worker_state.WorkerState(root=ROOT)
    stderr = sys.stderr
    with _captured_descriptors(report_dir / f"worker-{os.getpid()}-start.log") as startup:
        state.preload(Path(os.environ["CELLXPLORER_DATA"]))
        # The preload may install a root handler on this temporary stream.
        # Descriptor 2 follows each subsequent module's capture for its lifetime.
        for handler in state.log_handlers:
            if getattr(handler, "stream", None) is startup:
                handler.setStream(stderr)
    # This interpreter owns the preloaded app until exit. Keep the collector
    # from rescanning that graph after every module. Test objects are allocated
    # after this point and the worker still collects cycles after each module.
    gc.collect()
    gc.freeze()
    # Each module runs in a fresh copy of this context, so a context variable an
    # earlier module set (an MCP call's known paths, say) never reaches the next.
    clean_context = contextvars.copy_context()
    replies.write(READY_MARK + "\n")
    replies.flush()
    for line in commands:
        line = line.strip()
        if not line:
            continue
        payload = json.loads(line)
        module = payload["module"]
        data_dir = Path(payload["data_dir"])
        report_path = Path(payload["report"])
        capture_path = report_path.with_suffix(".log")
        wall_started = time.perf_counter()
        report: dict
        with _captured_descriptors(capture_path) as stream:
            try:
                switch_coverage_context(measured, module)
                state.before_module(data_dir, payload.get("env", {}))
                context = clean_context.run(contextvars.copy_context)
                report = context.run(run_module_in_process, module, stream)
            except BaseException:  # noqa: BLE001 - keep serving other modules
                stream.write(traceback.format_exc())
                report = {
                    "module": module,
                    "ok": False,
                    "tests_run": 0,
                    "failures": 0,
                    "errors": 1,
                    "skipped": 0,
                    "import_s": 0.0,
                    "run_s": 0.0,
                    "fixture_s": 0.0,
                    "tests": [],
                    "class_fixtures": {},
                }
            finally:
                try:
                    leaks = state.after_module()
                except BaseException:  # noqa: BLE001
                    stream.write(traceback.format_exc())
                    leaks = [RESET_FAILED]
        report["worker_s"] = round(time.perf_counter() - wall_started, 6)
        if leaks:
            report["leaks"] = leaks
        if measured is not None:
            measured.save()
        write_report(report_path, report)
        # A worker whose reset failed is no longer the clean process the next
        # module needs: it retires and the runner starts a fresh one.
        retire = RESET_FAILED in (leaks or [])
        replies.write(f"{DONE_MARK} {module}{' ' + RETIRE_WORD if retire else ''}\n")
        replies.flush()
        if retire:
            break
    stop_coverage(measured)
    return 0


def main(argv: list[str] | None = None) -> int:
    global ROOT, CASE_SCOPES
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--module", help="Run one module in this process.")
    mode.add_argument("--serve", action="store_true", help="Run modules read from stdin.")
    parser.add_argument("--report", type=Path, help="Report path for --module.")
    parser.add_argument("--report-dir", type=Path, help="Report folder for --serve.")
    parser.add_argument("--case-file", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.case_file:
        ROOT = Path.cwd()
        sys.path.insert(0, str(ROOT / "scripts"))
        CASE_SCOPES = json.loads(args.case_file.read_bytes())
    if args.module:
        report = args.report or Path(tempfile.gettempdir()) / f"{args.module}.json"
        return run_single(args.module, report)
    if args.report_dir is None:
        parser.error("--serve needs --report-dir")
    return serve(args.report_dir)


if __name__ == "__main__":
    raise SystemExit(main())
