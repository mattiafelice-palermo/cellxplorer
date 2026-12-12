"""Disposable scientific inputs for the reference verifier and golden consumers only.

Call after checking the original bytes. Each consumer owns a fresh data root.
Only published cache files cross process boundaries, never ORM objects or results.
"""
from __future__ import annotations

from contextlib import contextmanager
from functools import lru_cache
import hashlib
from importlib import metadata
import json
import os
from pathlib import Path
import shutil
import sys
import time
from unittest.mock import patch

from backend.app.services.filesystem_cleanup import TemporaryDirectory, remove_tree
from scripts.preflight_lock import _try_lock, _unlock

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / ".test-cellxplorer" / "assets"
LIMIT = 30


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


@lru_cache(maxsize=1)
def producer_digest():
    """Conservatively invalidate even for parser changes without a version bump."""
    backend = ROOT / "backend"
    requirements = backend / "requirements.txt"
    files = [requirements, Path(__file__), *sorted((backend / "app").rglob("*.py"))]
    code = hashlib.sha256()
    for path in files:
        code.update(path.relative_to(ROOT).as_posix().encode())
        code.update(path.read_bytes())
    packages = [line.split("==")[0] for line in requirements.read_text().splitlines() if "==" in line]
    return digest([code.hexdigest(), sys.version, sys.platform,
                   {name: metadata.version(name) for name in [*packages, "numpy"]}])


def source_key(cache, path, checksum, mode, limit):
    from app.services.canonical_cycling import CANONICAL_RAW_VERSION

    return dict(sha256=checksum, extension=Path(path).suffix.lower(), mode=mode,
                recipe="complete-prefix-v1" if limit else "original", first=1, limit=limit,
                parser=cache.parsing.parser_identity(path, read_mode=mode),
                canonical=CANONICAL_RAW_VERSION, layout=cache.RAW_CACHE_LAYOUT_VERSION,
                calc=cache.CALC_VERSION, derived=cache.TIME_CAPACITY_DERIVED_CACHE_VERSION,
                prepare_time_capacity=True, fast_ndax=os.environ.get("CELLXPLORER_FAST_NDAX", "1"),
                producer=producer_digest())


def prefix(frame, limit):
    """Cut after the last row of the Nth complete cycle. Keep intervening neutral rows."""
    labels = frame["cycle"]
    complete = labels
    if "cycle_complete" in frame:
        complete = labels[frame["cycle_complete"].fillna(True).astype(bool)]
    cycles = complete.dropna().unique()
    if not limit or len(cycles) <= limit:
        return frame, len(cycles)
    if not labels.is_monotonic_increasing:
        raise ValueError("A nonmonotone recording needs an explicit reference recipe")
    end = labels.searchsorted(cycles[limit - 1], side="right")
    return frame.iloc[:end].copy(), len(cycles)


def dense_maccor(frame):
    """Keep real measurements, both sides of transitions and the voltage/current envelope."""
    import numpy as np
    from app.services import charge_balance

    n = len(frame)
    if n < 200_000 or "maccor_mode" not in frame:
        return frame
    changes = np.zeros(n - 1, dtype=bool)
    for column in ("cycle", "step", "status", "maccor_end_status", "cycle_complete"):
        values = frame[column].to_numpy()
        changes |= values[1:] != values[:-1]
    changes |= np.diff(frame["record_index"].to_numpy()) != 1
    keep = np.r_[True, changes] | np.r_[changes, True]
    for column in ("voltage_v", "current_ma", "charge_capacity_mah", "discharge_capacity_mah"):
        values = frame[column].to_numpy(dtype=float)
        edge = np.isfinite(values[1:]) != np.isfinite(values[:-1])
        if column == "current_ma":
            edge |= np.sign(values[1:]) != np.sign(values[:-1])
        if column.endswith("_mah"):
            edge |= values[1:] < values[:-1]
        keep[1:] |= edge
        keep[:-1] |= edge
        if column in ("voltage_v", "current_ma"):
            for bucket in np.array_split(np.arange(n), 2048):
                group = values[bucket]
                if np.isfinite(group).any():
                    keep[bucket[np.nanargmin(group)]] = keep[bucket[np.nanargmax(group)]] = True
    sample = frame.iloc[keep].reset_index(drop=True)
    # Never let a gap straddle a counter reset or change cumulative state.
    def inventory_at(rows, mask):
        state = charge_balance.trajectory(rows.assign(segment=1), include_half_cycle=True)
        return state.loc[mask, ["charge_balance_mah", "charge_throughput_mah", "half_cycle_mah"]].to_numpy()

    np.testing.assert_allclose(inventory_at(frame, keep), inventory_at(sample, slice(None)),
                               atol=1e-8, rtol=1e-9, equal_nan=True)
    return sample


def inventory(folder):
    files = {}
    for path in folder.iterdir():
        if path.is_symlink() or not path.is_file():
            raise ValueError("Unexpected reference asset entry")
        with path.open("rb") as stream:
            files[path.name] = hashlib.file_digest(stream, "sha256").hexdigest()
    return files


@contextmanager
def locked(path):
    # The suite-wide lock is inherited. Asset locks must also serialize siblings.
    with path.open("a+b") as handle:
        if not handle.tell():
            handle.write(b"\0")
            handle.flush()
        deadline = time.monotonic() + 600
        while not _try_lock(handle):
            if time.monotonic() >= deadline:
                raise TimeoutError("Reference asset lock unavailable")
            time.sleep(.05)
        try:
            yield
        finally:
            _unlock(handle)


def publish(stage, asset):
    """Keep the per-key lock while a transient Windows sharing conflict clears."""
    deadline = time.monotonic() + 2
    while True:
        try:
            stage.rename(asset)
            return
        except PermissionError as exc:
            if getattr(exc, "winerror", None) not in (5, 32) or time.monotonic() >= deadline:
                raise
            time.sleep(.02)


def materialize(root, key, target, build):
    """Publish a complete folder by rename. Validate before copying, under the same lock."""
    root.mkdir(exist_ok=True, parents=True)
    asset = root / digest(key)[:32]
    if target.exists() and any(target.iterdir()):
        raise ValueError("Reference consumer needs an empty cache")
    with locked(asset.with_suffix(".lock")):
        if asset.exists():
            try:
                entry = json.loads((asset / "manifest.json").read_bytes())
                files = inventory(asset / "files")
                if (files and entry["input"] == key and entry["files"] == files
                        and entry["identity"] == digest([key, entry["mapping"], files])):
                    valid = True
                else:
                    valid = False
            except (OSError, ValueError, TypeError, KeyError):
                valid = False
            if valid:
                shutil.copytree(asset / "files", target, dirs_exist_ok=True)
                return entry["mapping"], True
            remove_tree(asset)
        mapping = build()
        files = inventory(target)
        if not files:
            raise ValueError("Missing prepared reference")
        entry = dict(input=key, mapping=mapping, files=files, identity=digest([key, mapping, files]))
        with TemporaryDirectory(dir=root) as work:
            stage = Path(work) / "ready"
            shutil.copytree(target, stage / "files")
            (stage / "manifest.json").write_text(json.dumps(entry), encoding="utf-8")
            publish(stage, asset)
        return mapping, False


def unpatched(*functions):
    """Instrumented parser/build tests must neither read nor publish shared inputs."""
    for function in functions:
        code = getattr(function, "__code__", None)
        if not code or not Path(code.co_filename).resolve().is_relative_to(ROOT / "backend/app"):
            return False
    return True


def prepare_source(db, source, *, limit=None):
    """Prepare a verified source in the caller's isolated cache and register it normally."""
    from app.services import cache, canonical_cycling, parsing, scanner

    mode = parsing.source_read_mode(source)
    key = source_key(cache, source.path, source.hash, mode, limit)
    target = cache.raw_path(source.hash, key["parser"]).parent
    original = parsing.parse_timeseries
    reusable = unpatched(original, parsing.parser_identity, cache.build, cache.calc.per_cycle,
                         canonical_cycling.validate_raw_timeseries, scanner.parse_file)
    mapping = {}

    def read(*args, **kwargs):
        raw = original(*args, **kwargs)
        canonical_cycling.validate_raw_timeseries(raw)
        selected, count = prefix(raw, limit)
        end = len(selected)
        if limit and count >= limit:
            selected = dense_maccor(selected)
        mapping.update(original_rows=len(raw), original_cycles=count, end=end, rows=len(selected),
                       first_label=int(selected["cycle"].iloc[0]), last_label=int(selected["cycle"].iloc[-1]),
                       cycles=min(count, limit) if limit else count,
                       attrs=hashlib.sha256(repr(raw.attrs).encode()).hexdigest())
        return selected

    def build():
        scanner.parse_file(db, source)
        if source.parse_status != "parsed" or not mapping:
            raise ValueError("Reference source did not parse")
        return mapping

    with patch.object(parsing, "parse_timeseries", read):
        saved, hit = materialize(ASSETS, key, target, build) if reusable else (build(), False)
        if hit:
            scanner.parse_file(db, source)
    if (source.parse_status != "parsed" or source.parser_version != key["parser"]
            or source.row_count != saved["rows"] or source.cycle_count != saved["cycles"]):
        raise ValueError("Reference cache does not match the selected source")
    return dict(saved, hit=hit and not mapping)
