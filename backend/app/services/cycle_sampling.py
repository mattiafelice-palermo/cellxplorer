"""Display-only reduction of consecutive time traces. Return original row indices only."""
from __future__ import annotations

import numpy as np


def _extreme_rows(values: np.ndarray, starts: np.ndarray, ends: np.ndarray, maximum: bool):
    """First occurrence in each contiguous run, without a Python loop per cycle."""
    op = np.maximum if maximum else np.minimum
    levels = op.reduceat(values, starts)
    hits = np.flatnonzero(values == np.repeat(levels, ends - starts))
    return hits[np.searchsorted(hits, starts)]


def cycle_rows(cycles, clock, primary, current, limit: int) -> np.ndarray | None:
    """Anchor cycle turns, then split the least faithful straight segments first.

    Fall back to the general envelope for masks, non-finite or non-monotone
    coordinates, uncounted data and more turns than the budget can represent.
    No samples are generated. Interpolation only ranks candidate *indices*.
    """
    n = len(clock)
    if n <= limit:
        return np.arange(n)
    # Bound temporary interpolation / run arrays per worker for exceptionally
    # large sources. The bucket envelope below this caller is memory bounded.
    if n > 2_000_000:
        return None
    x = np.asarray(clock, dtype=float)
    y = np.asarray(primary, dtype=float)
    c = np.asarray(cycles, dtype=float)
    if (not np.isfinite(x).all() or not np.isfinite(y).all() or not np.isfinite(c).all()
            or np.any(c < 1) or np.any(x[1:] < x[:-1])):
        return None
    starts = np.r_[0, np.flatnonzero(c[1:] != c[:-1]) + 1]
    if len(starts) < 2 or 2 * len(starts) > limit:
        return None
    ends = np.r_[starts[1:], n]
    keep = np.unique(np.concatenate(([0, n - 1], _extreme_rows(y, starts, ends, False),
                                     _extreme_rows(y, starts, ends, True))))
    if keep.size > limit:
        return None
    # Current is also rendered on voltage plots. Keep short pulses and
    # their edges when possible. Never displace the primary turning points.
    if current is not None:
        amps = np.asarray(current, dtype=float)
        if not np.isfinite(amps).all():
            return None
        pulses = np.unique(np.concatenate((_extreme_rows(amps, starts, ends, False),
                                           _extreme_rows(amps, starts, ends, True))))
        combined = np.union1d(keep, pulses)
        if combined.size > limit:
            return None
        keep = combined
        transitions = np.flatnonzero(np.sign(amps[1:]) != np.sign(amps[:-1])) + 1
        if transitions.size <= limit:
            edges = np.union1d(keep, np.r_[transitions - 1, transitions])
            if edges.size <= limit:
                keep = edges

    # Bounded passes, including on very large or nearly straight recordings.
    # Work in source order. Equal clocks can mark a vertical transition.
    for _ in range(4):
        slots = limit - keep.size
        if slots <= 0:
            return keep
        error = np.interp(x, x[keep], y[keep])
        np.subtract(error, y, out=error)
        np.abs(error, out=error)
        error[keep] = -1
        left, right = keep[:-1], keep[1:]
        split = _extreme_rows(error[:-1], left, right, True)
        split = split[error[split] > 0]
        if not split.size:
            break
        if split.size > slots:
            split = split[np.argsort(-error[split], kind="stable")[:slots]]
        keep = np.union1d(keep, split)
    return keep
