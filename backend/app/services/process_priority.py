from __future__ import annotations

import contextlib
import multiprocessing
import multiprocessing.connection
import os
import threading
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor

# Windows scheduling classes. These only nudge background work aside; they do
# not change scientific results or correctness.
THREAD_PRIORITY_BELOW_NORMAL = -1
BELOW_NORMAL_PRIORITY_CLASS = 0x00004000

_PARENT_WATCHDOG_LOCK = threading.Lock()
_PARENT_WATCHDOG_STARTED = False


def apply_background_thread_priority() -> bool:
    """Lower only the current thread on Windows."""
    if os.name != "nt":
        return False
    try:
        import ctypes

        kernel32 = ctypes.windll.kernel32
        thread = kernel32.GetCurrentThread()
        return bool(kernel32.SetThreadPriority(thread, THREAD_PRIORITY_BELOW_NORMAL))
    except Exception:
        return False


def apply_background_process_priority() -> bool:
    """Lower the whole worker process on Windows."""
    if os.name != "nt":
        return False
    try:
        import ctypes

        kernel32 = ctypes.windll.kernel32
        process = kernel32.GetCurrentProcess()
        return bool(kernel32.SetPriorityClass(process, BELOW_NORMAL_PRIORITY_CLASS))
    except Exception:
        return False


def install_parent_death_watchdog() -> bool:
    """Make this pool worker exit as soon as the process that spawned it is gone.

    A backend that is killed (crash, Task Manager, an installer replacing the app) runs no shutdown
    code, so its pool workers would otherwise live on as stray Python processes holding CPU, memory
    and open files. Every spawned worker already holds a handle to its parent, opened by
    multiprocessing at the very start of the worker (``parent_process().sentinel``). Waiting on that
    handle cannot be fooled by a later process reusing the parent's PID, unlike opening the parent by
    PID from here. Returns whether a watchdog is running in this process.
    """
    global _PARENT_WATCHDOG_STARTED
    parent = multiprocessing.parent_process()
    sentinel = getattr(parent, "sentinel", None)
    if parent is None or sentinel is None:
        return False  # the main process, or a worker started some other way
    with _PARENT_WATCHDOG_LOCK:
        if _PARENT_WATCHDOG_STARTED:
            return True

        def _watch_parent() -> None:
            try:
                multiprocessing.connection.wait([sentinel])
            except Exception:
                return  # never take a working worker down because the watch failed
            os._exit(0)

        threading.Thread(target=_watch_parent, name="parent-death-watchdog", daemon=True).start()
        _PARENT_WATCHDOG_STARTED = True
        return True


def background_pool_initializer() -> None:
    """ProcessPoolExecutor worker entry hook."""
    install_parent_death_watchdog()
    apply_background_process_priority()


def process_pool_executor(max_workers: int) -> ProcessPoolExecutor:
    kwargs: dict = {"max_workers": max_workers}
    if os.name == "nt":
        kwargs["initializer"] = background_pool_initializer
    return ProcessPoolExecutor(**kwargs)


def thread_pool_executor(max_workers: int, **kwargs) -> ThreadPoolExecutor:
    if os.name == "nt":
        kwargs.setdefault("initializer", apply_background_thread_priority)
    return ThreadPoolExecutor(max_workers=max_workers, **kwargs)


@contextlib.contextmanager
def background_thread_priority(enabled: bool = True):
    """Temporarily lower only the current worker thread on Windows."""
    if not enabled or os.name != "nt":
        yield
        return
    try:
        import ctypes

        kernel32 = ctypes.windll.kernel32
        thread = kernel32.GetCurrentThread()
        previous = kernel32.GetThreadPriority(thread)
        configured = bool(kernel32.SetThreadPriority(thread, THREAD_PRIORITY_BELOW_NORMAL))
    except Exception:
        configured = False
        kernel32 = thread = previous = None
    if not configured:
        yield
        return
    try:
        yield
    finally:
        kernel32.SetThreadPriority(thread, previous)
