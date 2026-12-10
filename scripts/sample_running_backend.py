"""Spec 132.1: sample a running CellXplorer backend from outside, read-only.

Every ``--interval`` seconds this reads the Python stacks of every
``cellxplorer-backend.exe`` process under ``--pid`` (the desktop app or its
backend) with the interpreter's own read-only reader (``_remote_debugging``,
Python 3.14), plus each process's CPU time and I/O counters once a second. It
never writes to, pauses or injects into the app, and never opens its data.
The sampling Python must be the same minor version as the bundled one.

The report holds code locations (module file names, functions, line numbers),
sample counts, CPU seconds and byte counts: no source paths, cell names or
data. It stops after ``--seconds`` or when ``<out>/STOP`` appears.

    python scripts\\sample_running_backend.py --pid 12345 --out %TEMP%\\cx-sample --seconds 600
    python scripts\\sample_running_backend.py --summarize %TEMP%\\cx-sample\\result.json
"""
from __future__ import annotations

import argparse
import collections
import json
import os
import sys
import time

IDLE_FRAMES = frozenset({
    "Condition.wait", "_exhaustive_wait", "IocpProactor._poll", "Event.wait", "wait",
    "_wait_for_tstate_lock", "select", "sleep", "_recv_bytes", "poll", "get", "SemLock.__enter__",
})
BACKEND_EXE = "cellxplorer-backend.exe"


def _is_idle(funcname: str) -> bool:
    return funcname in IDLE_FRAMES or funcname.rsplit(".", 1)[-1] in IDLE_FRAMES


def _windows():
    import ctypes
    import ctypes.wintypes as wt

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateToolhelp32Snapshot.restype = wt.HANDLE
    k32.OpenProcess.restype = wt.HANDLE

    class Entry(ctypes.Structure):
        _fields_ = [
            ("dwSize", wt.DWORD), ("cntUsage", wt.DWORD), ("th32ProcessID", wt.DWORD),
            ("th32DefaultHeapID", ctypes.c_void_p), ("th32ModuleID", wt.DWORD),
            ("cntThreads", wt.DWORD), ("th32ParentProcessID", wt.DWORD),
            ("pcPriClassBase", ctypes.c_long), ("dwFlags", wt.DWORD), ("szExeFile", wt.WCHAR * 260),
        ]

    class IoCounters(ctypes.Structure):
        _fields_ = [(name, ctypes.c_ulonglong) for name in (
            "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
            "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]

    def table() -> dict[int, tuple[int, str]]:
        snapshot = k32.CreateToolhelp32Snapshot(0x2, 0)
        entry = Entry()
        entry.dwSize = ctypes.sizeof(entry)
        found = {}
        ok = k32.Process32FirstW(snapshot, ctypes.byref(entry))
        while ok:
            found[entry.th32ProcessID] = (entry.th32ParentProcessID, entry.szExeFile)
            ok = k32.Process32NextW(snapshot, ctypes.byref(entry))
        k32.CloseHandle(snapshot)
        return found

    def counters(pid: int) -> dict | None:
        handle = k32.OpenProcess(0x1000, False, pid)  # query limited information only
        if not handle:
            return None
        try:
            created, ended, kernel, user = (wt.FILETIME() for _ in range(4))
            k32.GetProcessTimes(handle, ctypes.byref(created), ctypes.byref(ended),
                                ctypes.byref(kernel), ctypes.byref(user))
            io = IoCounters()
            k32.GetProcessIoCounters(handle, ctypes.byref(io))
            seconds = lambda value: ((value.dwHighDateTime << 32) | value.dwLowDateTime) / 1e7  # noqa: E731
            return {"cpu_s": seconds(kernel) + seconds(user), "read_bytes": io.ReadTransferCount,
                    "write_bytes": io.WriteTransferCount, "other_ops": io.OtherOperationCount}
        finally:
            k32.CloseHandle(handle)

    return table, counters


def _descendants(table: dict[int, tuple[int, str]], root: int) -> set[int]:
    found = {root} if root in table else set()
    grew = True
    while grew:
        grew = False
        for pid, (parent, _name) in table.items():
            if parent in found and pid not in found:
                found.add(pid)
                grew = True
    return found


def sample(root: int, out: str, interval: float, seconds: float) -> dict:
    import _remote_debugging

    table_of, counters_of = _windows()
    os.makedirs(out, exist_ok=True)
    stop_file = os.path.join(out, "STOP")
    stacks: dict[int, collections.Counter] = collections.defaultdict(collections.Counter)
    busy: dict[int, collections.Counter] = collections.defaultdict(collections.Counter)
    timeline: list[dict] = []
    unwinders: dict[int, object] = {}
    errors: collections.Counter = collections.Counter()
    started = time.perf_counter()
    last_second = -1
    table = table_of()
    tree = _descendants(table, root)
    samples = 0
    while time.perf_counter() - started < seconds and not os.path.exists(stop_file):
        second = int(time.perf_counter() - started)
        if second != last_second:
            last_second = second
            table = table_of()
            tree = _descendants(table, root)
            timeline.append({"t": second, "processes": {
                str(pid): values for pid in tree if (values := counters_of(pid)) is not None}})
        for pid in tree:
            if table.get(pid, (0, ""))[1].casefold() != BACKEND_EXE:
                continue
            try:
                unwinder = unwinders.get(pid) or unwinders.setdefault(
                    pid, _remote_debugging.RemoteUnwinder(pid, all_threads=True))
                trace = unwinder.get_stack_trace()
            except Exception as exc:  # noqa: BLE001 - a process may exit mid-sample
                errors[type(exc).__name__] += 1
                unwinders.pop(pid, None)
                continue
            for item in trace:
                for thread in (getattr(item, "threads", None) or [item]):
                    frames = thread.frame_info
                    if not frames:
                        continue
                    key = ";".join(f"{frame.funcname}@{os.path.basename(frame.filename)}:{frame.lineno}"
                                   for frame in reversed(frames))
                    stacks[pid][key] += 1
                    if not _is_idle(frames[0].funcname):
                        busy[second][pid] += 1
        samples += 1
        time.sleep(interval)
    report = {
        "duration_s": round(time.perf_counter() - started, 2), "samples": samples, "interval_s": interval,
        "errors": dict(errors), "timeline": timeline,
        "busy_per_second": {str(s): {str(p): n for p, n in c.items()} for s, c in busy.items()},
        "stacks": {str(pid): dict(counter.most_common(500)) for pid, counter in stacks.items()},
    }
    with open(os.path.join(out, "result.json"), "w", encoding="utf-8") as handle:
        json.dump(report, handle)
    return report


def summarize(report: dict, top: int = 15) -> None:
    """Busy thread-samples per innermost CellXplorer frame, per process."""
    print(f"{report['duration_s']} s, {report['samples']} samples, errors {report['errors']}")
    for pid, counter in report["stacks"].items():
        grouped: collections.Counter = collections.Counter()
        for key, count in counter.items():
            frames = key.split(";")
            if _is_idle(frames[-1].split("@")[0]):
                continue
            ours = [frame for frame in frames if "@" in frame and not frame.split("@")[1].startswith(
                ("threading.py", "thread.py", "__init__.py", "queues.py", "process.py"))]
            grouped[(ours[-1] if ours else frames[-1]) + "  <  " + frames[-1]] += count
        total = sum(grouped.values())
        if not total:
            continue
        print(f"\nprocess {pid}: {total} busy thread-samples")
        for label, count in grouped.most_common(top):
            print(f"  {count:7d}  {count / total * 100:5.1f}%  {label}")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--pid", type=int, help="the desktop app's or the backend's process id")
    parser.add_argument("--out", help="folder for result.json (and the STOP file)")
    parser.add_argument("--interval", type=float, default=0.05)
    parser.add_argument("--seconds", type=float, default=1800)
    parser.add_argument("--summarize", help="print a summary of an existing result.json")
    args = parser.parse_args(argv)
    if args.summarize:
        with open(args.summarize, encoding="utf-8") as handle:
            summarize(json.load(handle))
        return
    if os.name != "nt" or sys.version_info < (3, 14):
        raise SystemExit("Needs Windows and Python 3.14 (the bundled backend's version).")
    if args.pid is None or not args.out:
        raise SystemExit("Give --pid and --out, or --summarize.")
    summarize(sample(args.pid, args.out, args.interval, args.seconds))


if __name__ == "__main__":
    main()
