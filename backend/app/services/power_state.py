"""Whether background work may overlap or chain without slowing the user (Spec 132.3).

The owner's rule (Spec 132.2 D3): overlap I/O with processing, or run queued
work back to back, only when the computer is on mains power, energy saver is
off and the processor is mostly idle. Otherwise background work keeps its
ordinary pace. Anything that cannot be read counts as "not allowed".
"""

from __future__ import annotations

import ctypes
import sys
import threading
import time

# The processor counts as idle below this share of busy time, measured over
# the interval since the previous sample (at least MIN_SAMPLE_SECONDS).
BUSY_LIMIT = 0.5
MIN_SAMPLE_SECONDS = 0.25
# Review L4: an average over a longer gap says little about now, so a
# previous sample older than this is replaced by a fresh short sample.
MAX_SAMPLE_AGE_SECONDS = 5.0

_lock = threading.Lock()
_previous: tuple[float, int, int] | None = None  # (monotonic, idle, total) in 100 ns ticks
_last_busy: float | None = None


class _PowerStatus(ctypes.Structure):
    _fields_ = [
        ("ACLineStatus", ctypes.c_ubyte),
        ("BatteryFlag", ctypes.c_ubyte),
        ("BatteryLifePercent", ctypes.c_ubyte),
        ("SystemStatusFlag", ctypes.c_ubyte),
        ("BatteryLifeTime", ctypes.c_ulong),
        ("BatteryFullLifeTime", ctypes.c_ulong),
    ]


class _Guid(ctypes.Structure):
    _fields_ = [
        ("Data1", ctypes.c_ulong),
        ("Data2", ctypes.c_ushort),
        ("Data3", ctypes.c_ushort),
        ("Data4", ctypes.c_ubyte * 8),
    ]

    def text(self) -> str:
        tail = bytes(self.Data4).hex()
        return f"{self.Data1:08x}-{self.Data2:04x}-{self.Data3:04x}-{tail[:4]}-{tail[4:]}"


# The "Power saver" plan, and the Windows 10/11 "Best power efficiency" mode
# (Spec 132.2 D3: no overlap on battery saver or the power-saving plan).
POWER_SAVER_SCHEME = "a1841308-3541-4fab-bc81-f71556f20b4a"
BEST_EFFICIENCY_OVERLAY = "961cc777-2547-4f9d-8174-7d86181b8a7a"


def _power_saving_plan() -> bool | None:
    """True when the power-saving plan or efficiency mode is on; None when unknown."""
    try:
        powrprof = ctypes.windll.powrprof
        scheme = ctypes.POINTER(_Guid)()
        if powrprof.PowerGetActiveScheme(None, ctypes.byref(scheme)) != 0 or not scheme:
            return None
        try:
            if scheme.contents.text() == POWER_SAVER_SCHEME:
                return True
        finally:
            ctypes.windll.kernel32.LocalFree(scheme)
        overlay_reader = getattr(powrprof, "PowerGetEffectiveOverlayScheme", None)
        if overlay_reader is not None:
            overlay = _Guid()
            if overlay_reader(ctypes.byref(overlay)) == 0 and overlay.text() == BEST_EFFICIENCY_OVERLAY:
                return True
        return False
    except (AttributeError, OSError, ValueError):
        return None


def on_mains_without_energy_saver() -> bool:
    """True on AC power with energy (battery) saver off and no power-saving plan."""
    if sys.platform != "win32":
        return False
    status = _PowerStatus()
    try:
        if not ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(status)):
            return False
    except (AttributeError, OSError):
        return False
    # ACLineStatus 1 = online; SystemStatusFlag bit 0 = battery saver on.
    if status.ACLineStatus != 1 or status.SystemStatusFlag & 1:
        return False
    return _power_saving_plan() is False


def _system_times() -> tuple[int, int] | None:
    """(idle, total) processor time in 100 ns ticks, or None."""
    if sys.platform != "win32":
        return None

    class FileTime(ctypes.Structure):
        _fields_ = [("low", ctypes.c_ulong), ("high", ctypes.c_ulong)]

    idle, kernel, user = FileTime(), FileTime(), FileTime()
    try:
        if not ctypes.windll.kernel32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user)):
            return None
    except (AttributeError, OSError):
        return None

    def ticks(value: FileTime) -> int:
        return (value.high << 32) | value.low

    # Kernel time includes idle time.
    return ticks(idle), ticks(kernel) + ticks(user)


def processor_busy_share() -> float | None:
    """The processor's busy share since the previous sample, or None when unknown.

    The first call, or one more than ``MAX_SAMPLE_AGE_SECONDS`` after the last
    sample, takes a short sample of its own; one sooner than
    ``MIN_SAMPLE_SECONDS`` reuses the last answer.
    """
    global _previous, _last_busy
    with _lock:
        now = time.monotonic()
        current = _system_times()
        if current is None:
            return None
        stale = _previous is not None and now - _previous[0] > MAX_SAMPLE_AGE_SECONDS
        if _previous is None or stale or now - _previous[0] < MIN_SAMPLE_SECONDS:
            if not stale and _previous is not None and _last_busy is not None:
                return _last_busy
            start = current
            time.sleep(MIN_SAMPLE_SECONDS)
            current = _system_times()
            if current is None:
                return None
            now = time.monotonic()
            idle, total = current[0] - start[0], current[1] - start[1]
        else:
            idle, total = current[0] - _previous[1], current[1] - _previous[2]
        _previous = (now, current[0], current[1])
        if total <= 0:
            return _last_busy
        _last_busy = max(0.0, min(1.0, 1.0 - idle / total))
        return _last_busy


def boost_allowed() -> bool:
    """Mains power, energy saver and the power-saving plan off, processor mostly idle (Spec 132.2 D3)."""
    if not on_mains_without_energy_saver():
        return False
    busy = processor_busy_share()
    return busy is not None and busy < BUSY_LIMIT
