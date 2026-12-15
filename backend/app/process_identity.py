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


_kernel32 = None


def _windows_open(pid: int):
    """Spec 138.4 M7: kernel32 and its signatures are set up once per process."""
    global _kernel32
    import ctypes
    from ctypes import wintypes

    if _kernel32 is None:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
        kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        kernel32.QueryFullProcessImageNameW.argtypes = [
            wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)
        ]
        _kernel32 = kernel32
    handle = _kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    return _kernel32, handle, ctypes, wintypes


def _creation_ticks(kernel32, handle, ctypes, wintypes) -> int | None:
    created, exited, kernel, user = (wintypes.FILETIME() for _ in range(4))
    if not kernel32.GetProcessTimes(handle, *(ctypes.byref(t) for t in (created, exited, kernel, user))):
        return None
    return (created.dwHighDateTime << 32) | created.dwLowDateTime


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
            return _creation_ticks(kernel32, handle, ctypes, wintypes)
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
    kernel32, handle, ctypes, wintypes = _windows_open(pid)
    if not handle:
        return GONE if ctypes.get_last_error() == _ERROR_INVALID_PARAMETER else UNKNOWN
    try:
        code = wintypes.DWORD()
        if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
            return UNKNOWN
        if code.value != _STILL_ACTIVE:
            return GONE
        # The same handle answers the start time: one OpenProcess per check (Spec 138.4 M7).
        current = None
        if started is not None:
            try:
                current = _creation_ticks(kernel32, handle, ctypes, wintypes)
            except Exception:  # as start_token: an unreadable time is no evidence of reuse
                current = None
    finally:
        kernel32.CloseHandle(handle)
    if started is not None and current is not None and current != started:
        return GONE  # the id was reused by a newer process
    return ALIVE


# Spec 126.19: programs that start a bridge from a script or a shell rather than from an AI client.
SCRIPT_HOSTS = frozenset(
    {"python", "pythonw", "py", "pyw", "powershell", "pwsh", "cmd", "bash", "sh", "zsh", "wsl", "node", "conhost"}
)


def image_name(path: str | None) -> str | None:
    r"""``C:\...\PowerShell.EXE`` -> ``powershell``: the lower-case file name without ``.exe``."""
    if not path:
        return None
    name = path.replace("\\", "/").rsplit("/", 1)[-1].strip().lower()
    if name.endswith(".exe"):
        name = name[:-4]
    return name[:64] or None


def parent_image() -> str | None:
    """The program that started this process (see ``image_name``); None when it cannot be read."""
    try:
        ppid = os.getppid()
        if ppid <= 0:
            return None
        if sys.platform == "win32":
            return image_name(_windows_image_path(ppid))
        with open(f"/proc/{ppid}/comm", encoding="utf-8") as comm:
            return image_name(comm.read())
    except Exception:
        return None


def _windows_image_path(pid: int) -> str | None:
    kernel32, handle, ctypes, wintypes = _windows_open(pid)
    if not handle:
        return None
    try:
        size = wintypes.DWORD(1024)
        buffer = ctypes.create_unicode_buffer(size.value)
        if not kernel32.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size)):
            return None
        return buffer.value
    finally:
        kernel32.CloseHandle(handle)
