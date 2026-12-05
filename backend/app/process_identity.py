"""Process identity and liveness for the MCP bridge (Spec 126 qualification D2).

Standard library only. A bridge reports its own process id and, where cheap, its creation time;
the backend asks whether that very process still runs. Only a clear "gone" answer counts: any
unexpected failure answers ``UNKNOWN`` so a session is never ended by a broken check.
"""

from __future__ import annotations

import os
import sys

ALIVE = "alive"
GONE = "gone"
UNKNOWN = "unknown"

_STILL_ACTIVE = 259
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_ERROR_INVALID_PARAMETER = 87  # no process has this id


def _windows_open(pid: int):
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    return kernel32, handle, ctypes, wintypes


def start_token(pid: int | None = None) -> int | None:
    """The process creation time (Windows FILETIME ticks) or None when it cannot be read cheaply."""
    if sys.platform != "win32":
        return None
    try:
        pid = os.getpid() if pid is None else int(pid)
        kernel32, handle, ctypes, wintypes = _windows_open(pid)
        if not handle:
            return None
        try:
            created, exited, kernel, user = (wintypes.FILETIME() for _ in range(4))
            kernel32.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
            if not kernel32.GetProcessTimes(handle, *(ctypes.byref(t) for t in (created, exited, kernel, user))):
                return None
            return (created.dwHighDateTime << 32) | created.dwLowDateTime
        finally:
            kernel32.CloseHandle(handle)
    except Exception:
        return None


def check(pid: int, started: int | None = None) -> str:
    """ALIVE, GONE (no such process, it exited, or the id now belongs to another process) or UNKNOWN."""
    try:
        pid = int(pid)
        if pid <= 0:
            return UNKNOWN
        if sys.platform == "win32":
            return _check_windows(pid, started)
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return GONE
        except PermissionError:
            return ALIVE  # it exists, it is just not ours
        return ALIVE
    except Exception:
        return UNKNOWN


def _check_windows(pid: int, started: int | None) -> str:
    import ctypes
    from ctypes import wintypes

    kernel32, handle, ctypes, wintypes = _windows_open(pid)
    if not handle:
        return GONE if ctypes.get_last_error() == _ERROR_INVALID_PARAMETER else UNKNOWN
    try:
        code = wintypes.DWORD()
        kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
            return UNKNOWN
        if code.value != _STILL_ACTIVE:
            return GONE
    finally:
        kernel32.CloseHandle(handle)
    if started is not None:
        current = start_token(pid)
        if current is not None and current != started:
            return GONE  # the id was reused by a newer process
    return ALIVE
