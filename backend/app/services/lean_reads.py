"""Source reads with one network request fewer per open (Spec 132.1).

Python's ``open()`` builds an ``io.FileIO``, which queries the new handle
(``fstat``) to refuse directories. On an SMB share that query is a round trip
to the server for every file, and the source readers never use its answer.
``LeanSourceFile`` opens with ``os.open`` and reads with ``os.readinto``, so
the open costs only the open.

``handle_identity`` gives the size and last-write time of an open handle. On
Windows it reads them from what the open already returned
(``GetFileInformationByHandleEx``), with no request to the server; the values
are converted exactly as ``os.stat`` converts them, so they compare equal to a
later path ``stat``. Elsewhere it is ``os.fstat``.
"""
from __future__ import annotations

import io
import os
import stat
from dataclasses import dataclass
from functools import cache

# FILETIME counts 100 ns ticks from 1601-01-01; os.stat's epoch is 1970-01-01.
_FILETIME_UNIX_EPOCH = 116444736000000000
_FILE_BASIC_INFO = 0
_FILE_STANDARD_INFO = 1
_OPEN_FLAGS = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOINHERIT", 0)


@dataclass(frozen=True)
class HandleIdentity:
    """The fields of an open source that the identity checks compare."""

    st_size: int
    st_mtime_ns: int
    is_regular: bool


class LeanSourceFile(io.RawIOBase):
    """A read-only raw file over ``os.open``: no handle query on open.

    Seeks, reads and errors match an unbuffered ``open(path, "rb")``: a
    negative seek raises ``OSError`` (EINVAL) and an offset that does not fit
    raises ``OverflowError``, as ``FileIO`` does. Opening a directory raises an
    ``OSError`` (``PermissionError`` on Windows) instead of
    ``IsADirectoryError``.
    """

    def __init__(self, path: str | os.PathLike) -> None:
        super().__init__()
        self.name = os.fspath(path)
        self._fd = -1
        self._fd = os.open(self.name, _OPEN_FLAGS)

    def readable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return True

    def fileno(self) -> int:
        self._check_open()
        return self._fd

    def readinto(self, buffer) -> int:  # type: ignore[override]
        self._check_open()
        return os.readinto(self._fd, buffer)

    def seek(self, offset: int, whence: int = os.SEEK_SET) -> int:
        self._check_open()
        return os.lseek(self._fd, offset, whence)

    def tell(self) -> int:
        return self.seek(0, os.SEEK_CUR)

    def identity(self) -> HandleIdentity:
        self._check_open()
        return handle_identity(self._fd)

    def close(self) -> None:
        if not self.closed:
            try:
                if self._fd >= 0:
                    os.close(self._fd)
            finally:
                self._fd = -1
                super().close()

    def _check_open(self) -> None:
        if self.closed:
            raise ValueError("I/O operation on closed file.")


def open_source_buffered(path: str | os.PathLike) -> io.BufferedReader:
    """A drop-in for ``open(path, "rb")`` over a ``LeanSourceFile``."""
    return io.BufferedReader(LeanSourceFile(path))


@cache
def _windows_api():
    import ctypes
    from ctypes import wintypes

    class FileBasicInfo(ctypes.Structure):
        _fields_ = [
            ("CreationTime", ctypes.c_longlong),
            ("LastAccessTime", ctypes.c_longlong),
            ("LastWriteTime", ctypes.c_longlong),
            ("ChangeTime", ctypes.c_longlong),
            ("FileAttributes", wintypes.DWORD),
        ]

    class FileStandardInfo(ctypes.Structure):
        _fields_ = [
            ("AllocationSize", ctypes.c_longlong),
            ("EndOfFile", ctypes.c_longlong),
            ("NumberOfLinks", wintypes.DWORD),
            ("DeletePending", wintypes.BOOLEAN),
            ("Directory", wintypes.BOOLEAN),
        ]

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    query = kernel32.GetFileInformationByHandleEx
    query.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    query.restype = wintypes.BOOL
    return ctypes, query, FileBasicInfo, FileStandardInfo


def handle_identity(fd: int) -> HandleIdentity:
    """Size, last-write time and regular-file flag of an open file descriptor."""
    if os.name != "nt":
        value = os.fstat(fd)
        return HandleIdentity(value.st_size, value.st_mtime_ns, stat.S_ISREG(value.st_mode))
    import msvcrt

    ctypes, query, FileBasicInfo, FileStandardInfo = _windows_api()
    handle = msvcrt.get_osfhandle(fd)
    basic = FileBasicInfo()
    standard = FileStandardInfo()
    if not query(handle, _FILE_BASIC_INFO, ctypes.byref(basic), ctypes.sizeof(basic)):
        raise ctypes.WinError(ctypes.get_last_error())
    if not query(handle, _FILE_STANDARD_INFO, ctypes.byref(standard), ctypes.sizeof(standard)):
        raise ctypes.WinError(ctypes.get_last_error())
    return HandleIdentity(
        st_size=int(standard.EndOfFile),
        st_mtime_ns=(int(basic.LastWriteTime) - _FILETIME_UNIX_EPOCH) * 100,
        is_regular=not standard.Directory,
    )

