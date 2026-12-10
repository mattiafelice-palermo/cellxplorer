"""Incremental cache build of a grown Neware source (Spec 132.4).

A running test's Neware file grows by new records at its end. Its cache is
keyed by content hash, so the grown file gets a new, empty cache directory,
while the previous hash's cache of the same file is still on disk. This module
builds the new cache from the previous one, recomputing only the rows from the
*joint*: the first row of the previous cache's last cycle.

Why the joint is safe (proven byte for byte by ``tests/test_incremental_cache.py``):

- Neware's software cycle number and step number are counters run in record
  order. The first row of a cycle above 1 is the row where the cycle counter
  incremented, with no pending flag: the same state a fresh run starts in. A
  run started there gives the same numbers minus a constant.
- Every per-cycle summary (``calc.per_cycle``) depends only on its own cycle's
  rows, so the cycles before the joint are final.
- The Time/Capacity phase capacity carry restarts at every (cycle, phase)
  change, which happens at the joint; with increasing cycles and record
  indexes the stable sort of the full path is the identity.

Two ways to get the new raw rows:

- **A** parses the whole file as today and proves rows before the joint equal
  the previous cache, value for value. Any Neware layout.
- **B** reads the one-member ``data.ndc`` version 5 layout directly: a digest
  of the previous records' bytes proves them unchanged, and only the pages from
  the joint on are decoded. B needs the digest kept at the previous build,
  which only an incremental build records, so a file that never grows pays
  nothing for it.

Anything that does not line up gives ``None`` here and the ordinary full
build runs; the reason is counted (``statistics``). The previous cache is found
through a small pointer per source path under ``cache/incremental/``, named by
a digest of the path; it stores no path.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import threading
import time
import uuid
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

import numpy as np
import pandas as pd

from ..config import CALC_VERSION
from . import calc, canonical_cycling, parsing, time_capacity_derived

logger = logging.getLogger(__name__)

POINTER_DIR_NAME = "incremental"
POINTER_VERSION = 1
RECORD_LAYOUT_NDC5 = "ndc5"
# A one-member data.ndc this large is read whole by NewareNDA anyway.
_MAX_MEMBER_BYTES = 4 * 1024 * 1024 * 1024
_PAGE = 4096

# Tests switch B off to prove A on the same files.
RECORD_READS_ENABLED = True

_statistics_lock = threading.Lock()
_statistics: Counter[str] = Counter()


def statistics() -> dict[str, int]:
    with _statistics_lock:
        return dict(_statistics)


def reset_statistics() -> None:
    with _statistics_lock:
        _statistics.clear()


def _count(outcome: str) -> None:
    with _statistics_lock:
        _statistics[outcome] += 1


def _neware_identity(parser_identity: str) -> bool:
    prefix = parsing.identity_prefix_for_format(parsing.FORMAT_NEWARE_BINARY)
    return parser_identity.startswith(prefix + ":")


def _versions() -> dict[str, Any]:
    from . import cache

    return {
        "calc_version": CALC_VERSION,
        "canonical_raw_version": canonical_cycling.CANONICAL_RAW_VERSION,
        "raw_layout_version": cache.RAW_CACHE_LAYOUT_VERSION,
        "derived_cache_version": cache.TIME_CAPACITY_DERIVED_CACHE_VERSION,
    }


def pointer_path(source_path: str | Path) -> Path:
    """The pointer of one source path; its name is a digest of the path."""
    from . import cache

    normalized = os.path.normcase(os.path.abspath(os.fspath(source_path)))
    key = hashlib.sha256(normalized.encode("utf-8", "surrogatepass")).hexdigest()[:40]
    return cache.CACHE_DIR / POINTER_DIR_NAME / f"{key}.json"


def _valid_hash(value: Any) -> bool:
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def _read_pointer_file(path: Path) -> dict[str, Any] | None:
    """A pointer's contents, or None when it is unreadable, of another version or malformed."""
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(value, dict) or value.get("version") != POINTER_VERSION:
        return None
    return value if _valid_hash(value.get("file_hash")) else None


def _read_pointer(source_path: str | Path) -> dict[str, Any] | None:
    return _read_pointer_file(pointer_path(source_path))


# A temporary pointer older than this was left by a crash; a build writes and
# renames its temporary file within milliseconds.
_STALE_TEMPORARY_SECONDS = 3600


def prune_pointers(*, now: float | None = None) -> int:
    """Remove pointers whose cache is gone, malformed ones and crash leftovers.

    Run by the periodic cache maintenance. A pointer only ever saves work, so a
    pointer removed while its path is rebuilt costs that path one full build.
    """
    from . import cache

    folder = cache.CACHE_DIR / POINTER_DIR_NAME
    try:
        entries = list(os.scandir(folder))
    except OSError:
        return 0
    current = time.time() if now is None else now
    removed = 0
    for entry in entries:
        try:
            if not entry.is_file(follow_symlinks=False):
                continue
            path = Path(entry.path)
            if entry.name.endswith(".tmp"):
                stale = current - entry.stat(follow_symlinks=False).st_mtime > _STALE_TEMPORARY_SECONDS
            elif entry.name.endswith(".json"):
                pointer = _read_pointer_file(path)
                stale = pointer is None or not cache._dir(pointer["file_hash"]).is_dir()
            else:
                continue
            if stale:
                path.unlink(missing_ok=True)
                removed += 1
        except OSError:
            continue
    return removed


# --------------------------------------------------------------------------- previous cache


@dataclass
class Previous:
    """The previous cache of a source path; its rows are read only once they can help."""

    file_hash: str
    parser_identity: str
    record_count: int
    record_digest: str | None
    record_layout: str | None
    raw: pd.DataFrame | None = None
    cycles: pd.DataFrame | None = None
    joint: int = 0
    phase_codes: np.ndarray | None = None
    phase_capacity: np.ndarray | None = None
    load_failure: str | None = None

    def head_matches(self, raw: pd.DataFrame) -> bool:
        """A cheap first check: the previous cache's first row group against the new rows."""
        from . import cache
        import pyarrow.parquet as pq

        columns = [name for name in ("record_index", "cycle", "voltage_v") if name in raw.columns]
        try:
            with cache.protect_hash_from_cleanup(self.file_hash):
                parquet = pq.ParquetFile(cache.raw_path(self.file_hash, self.parser_identity))
                try:
                    head = parquet.read_row_group(0, columns=columns)
                finally:
                    parquet.close()
        except Exception:  # noqa: BLE001 - an unreadable cache only means a full build
            return False
        rows = min(head.num_rows, len(raw))
        for name in columns:
            old = head.column(name).to_numpy().astype("float64")[:rows]
            new = pd.to_numeric(raw[name].iloc[:rows], errors="coerce").to_numpy(dtype="float64")
            if not np.array_equal(old, new, equal_nan=True):
                return False
        return rows > 0

    def load(self) -> str | None:
        """Read the previous raw rows, cycles and Time/Capacity data, or say why not."""
        if self.raw is not None or self.load_failure is not None:
            return self.load_failure
        self.load_failure = self._load()
        return self.load_failure

    def _load(self) -> str | None:
        from . import cache

        with cache.protect_hash_from_cleanup(self.file_hash):
            try:
                raw = pd.read_parquet(cache.raw_path(self.file_hash, self.parser_identity))
                cycles = pd.read_parquet(cache.cycles_path(self.file_hash, self.parser_identity, CALC_VERSION))
            except Exception:  # noqa: BLE001
                return "previous_cache_unreadable"
            if len(raw) != self.record_count or "cycle" not in raw or len(raw) == 0:
                return "previous_cache_mismatch"
            values = raw["cycle"].to_numpy()
            if not np.all(values[1:] >= values[:-1]):
                return "nothing_to_reuse"
            joint = int(np.searchsorted(values, values[-1], side="left"))
            if joint == 0:
                return "nothing_to_reuse"
            self.raw, self.cycles, self.joint = raw, cycles, joint
            try:
                if cache.time_capacity_derived_is_current(self.file_hash, self.parser_identity):
                    derived = pd.read_parquet(
                        cache.time_capacity_derived_path(self.file_hash, self.parser_identity),
                        columns=["record_index", "phase_code", "phase_capacity_mah"],
                    )
                    if len(derived) == len(raw) and np.array_equal(
                        derived["record_index"].to_numpy(), raw["record_index"].to_numpy()
                    ):
                        self.phase_codes = derived["phase_code"].to_numpy(dtype="int8")
                        self.phase_capacity = derived["phase_capacity_mah"].to_numpy(dtype="float64")
            except Exception:  # noqa: BLE001 - only the derived part is then computed in full
                logger.info("previous Time/Capacity data of %s not reusable", self.file_hash[:12])
        return None


def _find_previous(source_path, file_hash: str, parser_identity: str) -> Previous | str:
    """The previous cache of this source path from its pointer, or why there is none (no reads)."""
    from . import cache

    pointer = _read_pointer(source_path)
    if pointer is None:
        return "no_previous"
    old_hash = pointer["file_hash"]
    if old_hash == file_hash:
        return "no_previous"
    if pointer.get("parser_identity") != parser_identity:
        return "parser_identity_changed"
    if pointer.get("versions") != _versions():
        return "versions_changed"
    count = pointer.get("record_count")
    if not isinstance(count, int) or isinstance(count, bool) or count <= 0:
        return "no_previous"
    if old_hash in cache.pending_hashes():
        return "previous_still_building"
    if not (cache.raw_path(old_hash, parser_identity).is_file()
            and cache.cycles_path(old_hash, parser_identity, CALC_VERSION).is_file()):
        return "previous_cache_missing"
    digest, layout = pointer.get("record_digest"), pointer.get("record_layout")
    return Previous(
        old_hash, parser_identity, count,
        digest if isinstance(digest, str) else None,
        layout if isinstance(layout, str) else None,
    )


def _frames_equal(left: pd.DataFrame, right: pd.DataFrame) -> bool:
    if list(left.columns) != list(right.columns) or len(left) != len(right):
        return False
    try:
        pd.testing.assert_frame_equal(
            left.reset_index(drop=True), right.reset_index(drop=True),
            check_exact=True, check_dtype=True, check_index_type=True, check_column_type=True,
        )
    except AssertionError:
        return False
    return True


# --------------------------------------------------------------------------- extension


@dataclass
class Extension:
    """A raw frame joined from the previous cache, and how to derive the rest."""

    level: str
    raw: pd.DataFrame
    joint: int
    previous: Previous
    next_digest: str | None = None
    record_layout: str | None = None
    used: dict[str, bool] = field(default_factory=dict)

    def cycles(self) -> pd.DataFrame:
        """Cycle rows before the joint from the previous cache, the rest computed."""
        raw = self.raw
        before = self.previous.cycles
        last_kept = raw["cycle"].iat[self.joint - 1]
        kept = before[before["cycle"] <= last_kept]
        recomputed = calc.per_cycle(raw.iloc[self.joint:])
        if (
            kept.empty
            or recomputed.empty
            or list(kept.columns) != list(recomputed.columns)
            or list(kept.dtypes) != list(recomputed.dtypes)
            or int(kept["cycle"].iat[-1]) >= int(recomputed["cycle"].iat[0])
        ):
            self.used["cycles"] = False
            _count("part:cycles:full")
            return calc.per_cycle(raw)
        self.used["cycles"] = True
        _count("part:cycles:incremental")
        return pd.concat([kept, recomputed], ignore_index=True)

    def phase_rows(self, raw: pd.DataFrame) -> tuple[np.ndarray, np.ndarray] | None:
        """Phase codes and phase capacity in raw order, or None for the full path."""
        previous = self.previous
        if previous.phase_codes is None or len(raw) != len(self.raw):
            self.used["time_capacity"] = False
            _count("part:time_capacity:full")
            return None
        joint = self.joint
        cycles = raw["cycle"].to_numpy()
        records = raw["record_index"].to_numpy()
        if not (np.all(cycles[1:] >= cycles[:-1]) and np.all(records[1:] > records[:-1])
                and cycles[joint] != cycles[joint - 1]):
            self.used["time_capacity"] = False
            _count("part:time_capacity:full")
            return None
        # The full path sorts by (cycle, record_index); here that is the identity.
        tail = raw.iloc[joint:].reset_index(drop=True)
        phases = time_capacity_derived.phase_from_raw(tail)
        capacity = time_capacity_derived.phase_capacity(tail, phases)
        codes = np.concatenate([previous.phase_codes[:joint], time_capacity_derived.encode_phases(phases)])
        values = np.concatenate([previous.phase_capacity[:joint], np.asarray(capacity, dtype="float64")])
        self.used["time_capacity"] = True
        _count("part:time_capacity:incremental")
        return codes.astype("int8"), values


def _checked(raw: pd.DataFrame, previous: Previous) -> str | None:
    """Why the joined rows cannot be used, or None."""
    joint = previous.joint
    if len(raw) <= joint:
        return "ends_before_joint"
    if list(raw.columns) != list(previous.raw.columns):
        return "columns_differ"
    cycles = raw["cycle"].to_numpy()
    if not np.all(cycles[1:] >= cycles[:-1]) or cycles[joint] == cycles[joint - 1]:
        return "cycle_order"
    records = pd.to_numeric(raw["record_index"], errors="coerce").to_numpy(dtype="float64")
    if not np.all(records[1:] > records[:-1]):
        return "record_order"
    return None


def _level_a(raw: pd.DataFrame, previous: Previous) -> Extension | str:
    joint = previous.joint
    reason = _checked(raw, previous)
    if reason is not None:
        return reason
    if not _frames_equal(raw.iloc[:joint], previous.raw.iloc[:joint]):
        return "earlier_rows_differ"
    return Extension("A", raw, joint, previous)


def _record_view(read_path: str | Path):
    from . import fast_neware

    decoded = fast_neware._read_simple_ndax_records(read_path, max_member_bytes=_MAX_MEMBER_BYTES)
    if decoded is None or decoded.member[2] != 5 or not decoded.valid_prefix:
        return None
    return decoded


def _records_bytes(decoded, start: int, stop: int) -> bytes:
    """The whole 87-byte images of records ``start`` to ``stop`` (a valid prefix).

    Plain bytes, not the structured record view: copying that view keeps only
    its named fields and leaves the unnamed bytes undefined.
    """
    from . import fast_neware

    member = decoded.member
    pages = (len(member) - _PAGE) // _PAGE
    view = np.frombuffer(member, dtype=np.uint8, count=pages * _PAGE, offset=_PAGE)
    slots = view.reshape(pages, _PAGE)[:, fast_neware.PAGE_LO:fast_neware.PAGE_HI].reshape(-1, fast_neware.REC)
    return slots[start:stop].tobytes()


def _network_path(path: str | Path) -> bool:
    from .network_paths import is_network_path

    try:
        return is_network_path(path)
    except Exception:  # noqa: BLE001
        return True


def _digest_of_parsed(
    read_path: str | Path,
    raw: pd.DataFrame,
    *,
    source_path: str | Path,
    expected_fingerprint: Any,
    staged: bool,
) -> str | None:
    """The record digest of the bytes ``raw`` was parsed from, or None.

    After a level A build the digest needs a second read of the file. It is
    kept only when that read provably saw the parsed records: the same record
    count and record indexes, and, for a direct read, the source still holding
    the build's size and modification time afterwards. A staged copy is
    immutable and already verified.
    """
    from . import fast_neware

    decoded = _record_view(read_path)
    if decoded is None or decoded.valid_count != len(raw) or "record_index" not in raw.columns:
        return None
    images = _records_bytes(decoded, 0, decoded.valid_count)
    indexes = np.frombuffer(images, dtype=fast_neware._REC_DTYPE)["Index"]
    if not np.array_equal(indexes.astype("int64"), raw["record_index"].to_numpy(dtype="int64")):
        return None
    if not staged:
        if expected_fingerprint is None:
            return None
        try:
            parsing.assert_source_fingerprint(source_path, expected_fingerprint, verify_hash=False)
        except parsing.SourceIdentityError:
            return None
    return hashlib.sha256(images).hexdigest()


def _decode_from(member: bytes, joint: int, previous_raw: pd.DataFrame) -> pd.DataFrame:
    """The records from ``joint`` on, parsed exactly as the full parse does.

    Mirrors ``NewareNDA.NewareNDAx.read_ndax`` for the one-member layout and
    ``parsing._parse_neware_binary_timeseries``; the cycle and step counters
    continue from the previous cache (see the module docstring).
    """
    from NewareNDA import NewareNDAx
    from NewareNDA.dicts import dtype_dict, rec_columns

    from . import fast_neware

    slots = (_PAGE - fast_neware.PAGE_LO - (_PAGE - fast_neware.PAGE_HI)) // fast_neware.REC
    first_page = joint // slots
    window = bytearray(member[:_PAGE])
    window += member[_PAGE * (first_page + 1):]
    lead = joint - first_page * slots
    if lead:
        page = np.frombuffer(window, dtype=np.uint8, count=_PAGE, offset=_PAGE)
        page[fast_neware.PAGE_LO:fast_neware.PAGE_LO + lead * fast_neware.REC].reshape(lead, fast_neware.REC)[:, 7] = 0
    frame = fast_neware._fast_read_ndc_5_filetype_1(bytes(window))
    frame = frame.reindex(columns=rec_columns)
    frame["Cycle"] = NewareNDAx._generate_cycle_number(frame, "chg") + (int(previous_raw["cycle"].iat[joint]) - 1)
    frame["Step"] = frame["Step"] + (int(previous_raw["step"].iat[joint]) - 1)
    frame = frame.astype(dtype=dtype_dict)
    return parsing.normalize_neware_frame(frame)


def _level_b(read_path, previous: Previous) -> Extension | str:
    if previous.record_layout != RECORD_LAYOUT_NDC5 or previous.record_digest is None:
        return "no_record_digest"
    decoded = _record_view(read_path)
    if decoded is None:
        return "layout_not_supported"
    old_count = previous.record_count
    if decoded.valid_count < old_count:
        return "file_shrank"
    digest = hashlib.sha256(_records_bytes(decoded, 0, old_count))
    if digest.hexdigest() != previous.record_digest:
        return "earlier_records_changed"
    digest.update(_records_bytes(decoded, old_count, decoded.valid_count))
    reason = previous.load()
    if reason is not None:
        return reason
    if "step" not in previous.raw:
        return "layout_not_supported"
    joint = previous.joint
    tail = _decode_from(decoded.member, joint, previous.raw)
    if len(tail) != decoded.valid_count - joint:
        return "decode_mismatch"
    if not _frames_equal(tail.iloc[: old_count - joint], previous.raw.iloc[joint:]):
        return "joint_rows_differ"
    raw = pd.concat([previous.raw.iloc[:joint], tail], ignore_index=True)
    raw.attrs = dict(tail.attrs)
    reason = _checked(raw, previous)
    if reason is not None:
        return reason
    if list(raw.dtypes) != list(tail.dtypes):
        return "joint_not_aligned"
    return Extension("B", raw, joint, previous, digest.hexdigest(), RECORD_LAYOUT_NDC5)


def parse(
    read_path: str | Path,
    *,
    source_path: str | Path,
    file_hash: str,
    parser_identity: str,
    read_mode: str,
    force: bool,
    full_parse: Callable[[], pd.DataFrame],
    staged_from=None,
) -> tuple[pd.DataFrame, Extension | None]:
    """The new raw frame, joined from the previous cache when that is proven safe.

    ``full_parse`` is the build's ordinary parse call; it runs whenever B does
    not apply and keeps its errors and readability bookkeeping.
    """
    previous: Previous | str = "not_neware"
    if not force and read_mode == "safe" and _neware_identity(parser_identity):
        try:
            previous = _find_previous(source_path, file_hash, parser_identity)
        except Exception:  # noqa: BLE001
            logger.exception("previous cache of %s could not be read", file_hash[:12])
            previous = "previous_cache_unreadable"
    elif force:
        previous = "forced"
    if isinstance(previous, str):
        _count(f"full:{previous}")
        return full_parse(), None
    reason = "record_reads_off"
    if RECORD_READS_ENABLED:
        from . import source_readability

        before = source_readability.file_identity(read_path) if staged_from is None else None
        try:
            extension = _level_b(read_path, previous)
        except Exception:  # noqa: BLE001 - the full parse reports any real error
            logger.info("record read of %s fell back", file_hash[:12], exc_info=True)
            extension = "record_read_failed"
        if isinstance(extension, Extension):
            if staged_from is None:
                source_readability.clear_success(read_path, before)
            else:
                source_readability.clear_staged_success(staged_from[0])
            _count("incremental:B")
            return extension.raw, extension
        reason = extension
    raw = full_parse()
    try:
        if not previous.head_matches(raw):
            _count("full:earlier_rows_differ")
            return raw, None
        failed = previous.load()
        if failed is not None:
            _count(f"full:{failed}")
            return raw, None
        extension = _level_a(raw, previous)
    except Exception:  # noqa: BLE001
        logger.exception("joint check of %s failed", file_hash[:12])
        extension = "joint_check_failed"
    if isinstance(extension, str):
        _count(f"full:{extension}")
        return raw, None
    _count(f"incremental:A:{reason}")
    return raw, extension


def remember(
    source_path: str | Path,
    file_hash: str,
    parser_identity: str,
    raw: pd.DataFrame,
    extension: Extension | None,
    read_path: str | Path,
    *,
    staged: bool,
    expected_fingerprint: Any = None,
) -> None:
    """Point this source path at the cache just published. Never fails a build."""
    if not _neware_identity(parser_identity):
        return
    try:
        digest, layout = None, None
        if extension is not None and extension.next_digest is not None:
            digest, layout = extension.next_digest, extension.record_layout
        elif extension is not None and RECORD_READS_ENABLED and (staged or not _network_path(read_path)):
            # The file grew once: keep its digest so the next growth can use B.
            # A direct network read is not repeated for it.
            digest = _digest_of_parsed(
                read_path, raw, source_path=source_path,
                expected_fingerprint=expected_fingerprint, staged=staged,
            )
            layout = RECORD_LAYOUT_NDC5 if digest is not None else None
        value = {
            "version": POINTER_VERSION,
            "file_hash": file_hash,
            "parser_identity": parser_identity,
            "versions": _versions(),
            "record_count": len(raw),
            "record_digest": digest,
            "record_layout": layout,
        }
        target = pointer_path(source_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_name(f".{uuid.uuid4().hex}.tmp")
        try:
            temporary.write_text(json.dumps(value, sort_keys=True), encoding="utf-8")
            os.replace(temporary, target)
        finally:
            temporary.unlink(missing_ok=True)
    except Exception:  # noqa: BLE001
        logger.exception("incremental pointer for %s not written", file_hash[:12])
