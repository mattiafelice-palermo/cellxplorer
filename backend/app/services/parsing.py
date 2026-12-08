"""Parsing service — format-neutral source dispatch facade (Spec 040.2).

This module is the ONLY place NewareNDA is imported and the single dispatch
point every supported source format funnels through. Route handlers never
call NewareNDA or `neware_excel` directly; they go through here (usually
indirectly via `cache.py`).

It owns:

- stable format identifiers (`FORMAT_NEWARE_BINARY`, `FORMAT_NEWARE_EXCEL`, and
  `FORMAT_BIOLOGIC_MPR`)
  and a narrow static descriptor per format (`SourceFormatDescriptor`) —
  a frozen dataclass registry, not a plugin framework: no dynamic loading,
  no importlib discovery, no base-class hierarchy;
- format recognition (`recognize_source`) and one centralized extension table used by
  import admission, inspection, scanning, direct parsing, and parser identity;
- the direct NewareNDA integration for `.nda`/`.ndax`: `RAW_COLUMNS`, the
  vectorized fast-path installation (`fast_neware.install()`), and the
  direct NDAX XML metadata optimization (`_read_ndax_metadata_flat`);
- the format-neutral curated metadata contract returned by
  `read_header_metadata` for every supported format, built from whichever
  format's flattened header map it received.

Error taxonomy (Spec 040.2's "small format-neutral error layer", completed by
the 040.2 follow-up): `source_format_errors.py` defines the format-neutral
base `SourceFormatError(ValueError)` and its two neutral subclasses
`UnsupportedSourceFormatError`/`InvalidSourceFormatError`. `parsing` and
`neware_excel` both import from that module rather than from each other
(`parsing` imports `neware_excel`, so the reverse would be circular); this
module re-exports `UnsupportedSourceFormatError` (and the other two neutral
types) rather than redefining them, so there is exactly one class of each
name. `UnsupportedSourceFormatError` is raised directly by this module for
both a wholly unknown extension and a recognized extension whose content
fails its format's own structural check (e.g. a generic `.xlsx` workbook) —
`ensure_supported_source_metadata` translates the latter case so callers see
one consistent unsupported-format error regardless of which case applied.
`neware_excel.NewareExcelError` and its `UnsupportedNewareExcelError`/
`InvalidNewareExcelError` subclasses carry Excel-specific diagnostic detail
without being erased — they are chained (`from exc`) or surfaced verbatim
through `read_header_metadata`'s `error` field rather than being flattened
into a generic message — and additionally inherit from the matching neutral
type (`UnsupportedNewareExcelError` <- `UnsupportedSourceFormatError`,
`InvalidNewareExcelError` <- `InvalidSourceFormatError`), so a caller can
catch either `NewareExcelError` for Excel-specific detail or the neutral
`SourceFormatError` to reject any adapter's bad source uniformly, without
either catch also swallowing a genuine adapter bug. `ValueError` remains in
every one of these types' MRO, so existing `except ValueError` call sites
(e.g. `scanner.py`'s `except (OSError, ValueError)`) are unaffected.
`canonical_cycling.CanonicalCyclingError` remains a separate, later boundary
(`cache.build`/`cache.build_write_behind`) and is deliberately *not* part of
this hierarchy: a source can be recognized and fully parsed by this facade
and still fail canonical validation afterward, and that failure means an
adapter produced an invalid canonical frame — an adapter bug, not a bad
source file — so it must not be catchable by `except SourceFormatError`.

Spec 040.3 note: `parser_identity()` (content-aware, built on
`source_parser_descriptor()`) and `current_parser_identity_for_extension()`
(cheap, no I/O) are the per-source parser identity this module now exposes.
`PARSER_VERSION` remains a legacy transitional constant — some remaining
call sites still read it as a fallback for a source that predates 040.3 and
has no stored `parser_version`, and test fixtures use it as a stand-in
version string — but it is no longer the identity any cache build, cache
lookup, or analysis provenance keys on. See `docs/agent-knowledge/
canonical-cycling-data.md` and `docs/specs/040.3-per-source-parser-cache-
stitching-and-provenance.md` for the full per-source identity design.
"""
from __future__ import annotations

import hashlib
import logging
import math
import os
import re
import struct
import zipfile
import xml.etree.ElementTree as ET
from collections import Counter
from copy import deepcopy
from datetime import datetime, timedelta
from dataclasses import dataclass
from pathlib import Path
from stat import S_ISREG
from typing import Any, Callable

import NewareNDA
import numpy as np
import pandas as pd
from sqlalchemy import inspect as sqlalchemy_inspect

from . import biologic_cp_ocv, biologic_gcpl, biologic_mpr, canonical_cycling, fast_neware, maccor_binary, maccor_records, maccor_text, neware_excel, range_reads
from .source_extensions import MACCOR_CHANNEL_FORMAT, extension_key, source_suffix
from .source_paths import rename_paths_in_exception
from .source_format_errors import (
    InvalidSourceFormatError,
    SourceFormatError,
    UnsupportedSourceFormatError,
    source_format_damage,
    source_rejection_kind,
)

logger = logging.getLogger(__name__)

NEWARE_NDA_VERSION: str = NewareNDA.version.__version__
EXCEL_PARSER_REVISION: int = neware_excel.EXCEL_PARSER_REVISION
PARSER_VERSION: str = f"{NEWARE_NDA_VERSION}-cxp{EXCEL_PARSER_REVISION}"
# ^ Transitional global parser-bundle identity (Spec 039), NOT a per-source
# parser identity. Every current cache/provenance consumer — cache.py,
# scanner.py, continuations.py, analysis_engine.py, analysis_cache.py,
# chargeability.py, rate_capability.py, portable_analysis.py,
# routers/library.py, routers/replicates.py, routers/files.py, main.py —
# still keys on this single value regardless of which format actually
# produced a given source. Spec 040.3 replaces this with per-source parser
# identity built from `source_parser_descriptor()` below; until that child
# lands, this stays the one compatibility bundle every one of those call
# sites depends on, so it must keep matching both adapter revisions it is
# built from.


@dataclass(frozen=True)
class SourceFormatDescriptor:
    """Narrow, static identity for one recognized source format.

    This — plus the static module-level descriptors and the explicit extension
    lookups built from them below — is the complete "adapter registry" this
    facade needs. It is deliberately not a plugin interface: no dynamic
    loading, no importlib discovery, no abstract base class hierarchy.
    `adapter_revision` is per-format identity information reserved for Spec
    040.3's future per-source parser identity; nothing reads it from a cache
    or provenance boundary in this child.
    """

    format_id: str
    extensions: frozenset[str]
    adapter_revision: str


FORMAT_NEWARE_BINARY = "neware_binary"
FORMAT_NEWARE_EXCEL = "neware_excel"
FORMAT_BIOLOGIC_MPR = "biologic_mpr"
FORMAT_MACCOR_TEXT = "maccor_text"
FORMAT_MACCOR_BINARY = "maccor_binary"
FORMAT_MACCOR_EXCEL = "maccor_excel"

_NEWARE_BINARY_FORMAT = SourceFormatDescriptor(
    format_id=FORMAT_NEWARE_BINARY,
    extensions=frozenset({".nda", ".ndax"}),
    adapter_revision=NEWARE_NDA_VERSION,
)
_NEWARE_EXCEL_FORMAT = SourceFormatDescriptor(
    format_id=FORMAT_NEWARE_EXCEL,
    extensions=frozenset({".xlsx"}),
    adapter_revision=str(EXCEL_PARSER_REVISION),
)
_BIOLOGIC_MPR_FORMAT = SourceFormatDescriptor(
    format_id=FORMAT_BIOLOGIC_MPR,
    extensions=frozenset({".mpr"}),
    adapter_revision=(
        f"{biologic_gcpl.BIOLOGIC_GCPL_ADAPTER_REVISION}"
        f"cpocv{biologic_cp_ocv.BIOLOGIC_CP_OCV_ADAPTER_REVISION}"
    ),
)
_FORMAT_DESCRIPTORS: dict[str, SourceFormatDescriptor] = {
    FORMAT_MACCOR_BINARY: SourceFormatDescriptor(FORMAT_MACCOR_BINARY, frozenset({MACCOR_CHANNEL_FORMAT}), str(maccor_binary.ADAPTER_REVISION)),
    FORMAT_MACCOR_EXCEL: SourceFormatDescriptor(FORMAT_MACCOR_EXCEL, frozenset({".xlsx"}), str(maccor_records.WORKBOOK_REVISION)),
    FORMAT_MACCOR_TEXT: SourceFormatDescriptor(FORMAT_MACCOR_TEXT, frozenset({".txt", ".csv"}), str(maccor_text.ADAPTER_REVISION)),
    _NEWARE_BINARY_FORMAT.format_id: _NEWARE_BINARY_FORMAT,
    _NEWARE_EXCEL_FORMAT.format_id: _NEWARE_EXCEL_FORMAT,
    _BIOLOGIC_MPR_FORMAT.format_id: _BIOLOGIC_MPR_FORMAT,
}


def source_glob(*format_ids: str) -> str:
    """Return native-picker patterns derived from the format registry."""

    selected = set(format_ids) if format_ids else set(_FORMAT_DESCRIPTORS)
    extensions = sorted(
        {
            extension
            for format_id, descriptor in _FORMAT_DESCRIPTORS.items()
            if format_id in selected
            for extension in descriptor.extensions
        }
    )
    return " ".join("*.[0-9][0-9][0-9]" if ext == MACCOR_CHANNEL_FORMAT else f"*{ext}" for ext in extensions)


# This is the one user-facing source-admission policy. Every extension is
# derived from the descriptor registry so scanners, import inspection,
# browser enumeration, native filters, direct parsing, and parser identity
# cannot drift into separate format lists.
_EXTENSION_FORMAT_ID: dict[str, str] = {
    extension: format_id
    for format_id, descriptor in _FORMAT_DESCRIPTORS.items()
    for extension in descriptor.extensions
}
SUPPORTED_SOURCE_EXTENSIONS = frozenset(_EXTENSION_FORMAT_ID)
# Compatibility name retained for older callers that only need the Neware
# subset. It is derived from the same registry and is not an admission policy.
SUPPORTED_NEWARE_SOURCE_EXTENSIONS = frozenset(
    extension
    for extension, format_id in _EXTENSION_FORMAT_ID.items()
    if format_id in {FORMAT_NEWARE_BINARY, FORMAT_NEWARE_EXCEL}
)
_DIRECT_EXTENSION_FORMAT_ID = _EXTENSION_FORMAT_ID
SUPPORTED_DIRECT_SOURCE_EXTENSIONS = SUPPORTED_SOURCE_EXTENSIONS

SUPPORTED_SOURCE_DESCRIPTION = (
    "Cycler files: Neware (.nda, .ndax, structured .xlsx) and BioLogic (.mpr; GCPL "
    "canonical cycling, CP/OCV curves, MB cycling with EIS excluded), and Maccor record exports (.txt, .csv, structured .xlsx) or binary channel files (.NNN)"
)
SUPPORTED_SOURCE_GLOB = source_glob()

_FORMAT_FAMILY = {
    FORMAT_MACCOR_BINARY: "maccor_binary",
    FORMAT_MACCOR_TEXT: "maccor",
    FORMAT_MACCOR_EXCEL: "maccor_excel",
    FORMAT_NEWARE_BINARY: "binary",
    FORMAT_NEWARE_EXCEL: "excel",
    FORMAT_BIOLOGIC_MPR: "biologic",
}


# `UnsupportedSourceFormatError` (raised below for both a wholly unknown
# extension and a recognized extension whose content fails its format's own
# structural check, e.g. a generic `.xlsx` workbook) is re-exported here, not
# redefined: `source_format_errors` is the one place this class — and its
# neutral siblings `SourceFormatError`/`InvalidSourceFormatError` — are
# defined, so there is exactly one `UnsupportedSourceFormatError` class
# regardless of which module imports it. See that module's docstring and
# this module's own docstring "Error taxonomy" note for the full hierarchy.


def source_filename_allowed(filename: str | Path) -> bool:
    """Return whether a filename can enter the supported source path."""

    return extension_key(source_suffix(str(filename or ""))) in SUPPORTED_SOURCE_EXTENSIONS


def _stored_format(suffix: str, header_meta: object) -> str | None:
    format_id = _EXTENSION_FORMAT_ID.get(extension_key(suffix))
    if isinstance(header_meta, dict):
        facts = header_meta.get("raw", header_meta)
        if isinstance(facts, dict):
            dialect = facts.get("maccor_format")
            if format_id == FORMAT_NEWARE_EXCEL and dialect == "workbook":
                return FORMAT_MACCOR_EXCEL
            if format_id == FORMAT_MACCOR_BINARY:
                # Earlier text-reader revisions stored the accepted record header
                # before introducing a dialect marker. Binary headers never had it.
                if dialect == "text" or (dialect is None and "Maccor" in facts and "record_columns" in facts):
                    return FORMAT_MACCOR_TEXT
    return format_id


def source_parser_family(filename: str | Path, *, header_meta: object = None) -> str | None:
    """Resolve a relink family without I/O, using same-hash header facts for shared suffixes."""

    value = str(filename or "")
    suffix = source_suffix(value)
    if not suffix:
        suffix = f".{value.lstrip('.')}"
    format_id = _stored_format(suffix, header_meta)
    return _FORMAT_FAMILY.get(format_id) if format_id is not None else None


def _numbered_reader(path: Path) -> str:
    # Some Maccor exports retain the instrument's numeric channel filename.
    with path.open("rb") as stream:
        prefix = stream.read(32).removeprefix(b"\xef\xbb\xbf")
    if prefix.startswith((b"Name:\t", b"Today''s Date\t", b"Today''s Date,")):
        return FORMAT_MACCOR_TEXT
    return FORMAT_MACCOR_BINARY


def workbook_format(path: str | Path) -> str:
    try:
        neware_excel.validate_supported_workbook(path)
    except neware_excel.UnsupportedNewareExcelError:
        if maccor_records.workbook_fields(Path(path)) is not None:
            return FORMAT_MACCOR_EXCEL
        raise
    return FORMAT_NEWARE_EXCEL


def index_workbook(path: str | Path, *, metadata: bool) -> tuple[str, dict | None]:
    """Recognize an `.xlsx` and read its indexing header with one open of the file.

    Spec 130 C. Exactly ``workbook_format(path)`` followed, when ``metadata``,
    by ``read_header_metadata(path, fast_excel_hint=True)``, with the same
    results and exceptions; inside ``neware_excel.shared_workbook`` their
    readers share one archive instead of each opening the file. Raises
    ``UnsupportedNewareExcelError`` for a workbook neither reader recognizes.
    """
    with neware_excel.shared_workbook(path):
        kind = workbook_format(path)
        return kind, (read_header_metadata(path, fast_excel_hint=True) if metadata else None)


def recognize_source(path: str | Path) -> str | None:
    """Return the recognized `format_id` for `path`, or `None` if unrecognized.

    Neware binary recognition is extension-only: NewareNDA performs the real
    format validation during header/full read, so a separate content sniff
    here would mean opening the file twice for no safety benefit (see the
    spec's "Recognition policy" section). Excel recognition additionally
    requires `neware_excel.is_supported_workbook`'s bounded record-sheet
    header check, so a generic `.xlsx` workbook is never recognized by
    extension alone — this preserves Parent 039's structural contract.
    Maccor text and numbered channel files require their bounded header checks.
    """

    suffix = source_suffix(path)
    format_id = _DIRECT_EXTENSION_FORMAT_ID.get(extension_key(suffix))
    if format_id is None:
        return None
    if format_id == FORMAT_NEWARE_EXCEL:
        if neware_excel.is_supported_workbook(path):
            return FORMAT_NEWARE_EXCEL
        return FORMAT_MACCOR_EXCEL if maccor_records.workbook_fields(Path(path)) is not None else None
    if format_id == FORMAT_MACCOR_BINARY:
        format_id = _numbered_reader(Path(path))
    if format_id in {FORMAT_MACCOR_TEXT, FORMAT_MACCOR_BINARY}:
        reader = maccor_binary if format_id == FORMAT_MACCOR_BINARY else maccor_text
        try:
            reader.read_header_metadata(path)
        except (InvalidSourceFormatError, UnsupportedSourceFormatError):
            return None
    return format_id


def discoverable_source_path(path: str | Path) -> bool:
    """Check ambiguous text and numbered filenames before hashing."""
    if extension_key(source_suffix(path)) not in {".txt", ".csv", MACCOR_CHANNEL_FORMAT}:
        return source_filename_allowed(path)
    try:
        return recognize_source(path) is not None
    except OSError:
        return False


def source_parser_descriptor(path: str | Path) -> dict[str, Any]:
    """Return the format-neutral adapter identity for `path`.

    Exposes `format_id`, `adapter_revision`, and `canonical_raw_version`
    (Spec 040.1) for Spec 040.3's future per-source parser identity.
    Nothing in this child persists or reads this value from a cache or
    provenance boundary; `PARSER_VERSION` remains the identity every
    current consumer reads.

    Raises:
        UnsupportedSourceFormatError: `path` is not a recognized source —
            same "one clear unsupported-format result" contract as
            `parse_timeseries`/`read_header_metadata`.
    """

    format_id = recognize_source(path)
    if format_id is None:
        raise UnsupportedSourceFormatError(
            f"Unsupported cycling source format: {Path(str(path)).suffix or '<none>'}."
        )
    descriptor = _FORMAT_DESCRIPTORS[format_id]
    return {
        "format_id": descriptor.format_id,
        "adapter_revision": descriptor.adapter_revision,
        "canonical_raw_version": canonical_cycling.CANONICAL_RAW_VERSION,
    }


# Per-source parser identity (Spec 040.3). One compact, documented grammar:
#
#   <prefix>:<adapter_revision>:r<canonical_raw_version>
#
# `<prefix>` is a short per-format token (not `format_id` itself, which is
# longer than the 30-character `SourceFile.parser_version` budget allows for
# some formats once the adapter revision and raw-version suffix are added).
# Measured against the real values 040.2 exposes:
#   nb:v2026.06.11:r1   (Neware binary; 17 characters)
#   nx:6:r1             (Neware Excel; 7 characters)
# both comfortably inside the 30-character bound. `_MAX_PARSER_IDENTITY_LENGTH`
# below is asserted at construction time rather than trusted by eye, so a
# future longer upstream version string fails loudly instead of silently
# producing a value `SourceFile.parser_version` cannot store.
_FORMAT_IDENTITY_PREFIX: dict[str, str] = {
    FORMAT_MACCOR_BINARY: "mb",
    FORMAT_MACCOR_TEXT: "mt",
    FORMAT_MACCOR_EXCEL: "mx",
    FORMAT_NEWARE_BINARY: "nb",
    FORMAT_NEWARE_EXCEL: "nx",
    FORMAT_BIOLOGIC_MPR: "bm",
}
_MAX_PARSER_IDENTITY_LENGTH = 30  # SourceFile.parser_version = String(30)

# Spec 131 review H1: adapter revisions that changed no scientific value of the
# previous one, only added display-only data. gcpl23 adds the derived CV current
# column (written only when a value exists); every other column, the cycles and
# the capacities are those of gcpl22. A source whose cache cannot yet be rebuilt
# at the newer identity (online-only, unreachable, not yet prepared) may keep
# rendering from its registered cache at the predecessor, with the usual
# newer-parser notice. Kept explicit: no other bump qualifies by default.
SCIENCE_EQUIVALENT_PREDECESSOR_REVISIONS: dict[str, dict[str, str]] = {
    "bm": {"gcpl23": "gcpl22"},
}


def science_equivalent_predecessor_identity(identity: str | None) -> str | None:
    """The previous identity whose cached science equals ``identity``'s, or None."""
    parts = str(identity or "").split(":")
    if len(parts) < 3:
        return None
    revisions = SCIENCE_EQUIVALENT_PREDECESSOR_REVISIONS.get(parts[0], {})
    for newer, older in revisions.items():
        if parts[1].startswith(newer):
            parts[1] = older + parts[1][len(newer):]
            return ":".join(parts)
    return None


def _identity_for_format(format_id: str) -> str:
    descriptor = _FORMAT_DESCRIPTORS[format_id]
    prefix = _FORMAT_IDENTITY_PREFIX[format_id]
    identity = f"{prefix}:{descriptor.adapter_revision}:r{canonical_cycling.CANONICAL_RAW_VERSION}"
    if len(identity) > _MAX_PARSER_IDENTITY_LENGTH:
        raise ValueError(
            f"Parser identity {identity!r} ({len(identity)} chars) exceeds the "
            f"{_MAX_PARSER_IDENTITY_LENGTH}-character SourceFile.parser_version "
            "budget. Shorten the identity grammar rather than adding a migration."
        )
    return identity


def normalize_mpr_read_mode(value: object = "safe") -> str:
    mode = str(value or "safe")
    if mode not in {"safe", "permissive"}:
        raise ValueError("MPR read mode must be safe or permissive")
    return mode


def source_read_mode(source: object) -> str:
    # Parsed records encode mode in their scalar identity, avoiding a deferred
    # full-header load on every library/analysis availability check.
    identity = getattr(source, "parser_version", None) if not isinstance(source, dict) else source.get("parser_version")
    if identity:
        return "permissive" if str(identity).endswith(":p1") else "safe"
    header = source.get("raw", source.get("header_meta", source)) if isinstance(source, dict) else getattr(source, "header_meta", None)
    return "permissive" if isinstance(header, dict) and header.get("mpr_read_mode") == "permissive" else "safe"


def source_interpretation(source: object) -> str:
    if source_read_mode(source) != "permissive":
        status = source.get("parse_status") if isinstance(source, dict) else getattr(source, "parse_status", None)
        return "verified" if status == "parsed" else "unavailable" if status in {"error", "metadata_only"} else "pending"
    header = source.get("raw", source.get("header_meta", source)) if isinstance(source, dict) else getattr(source, "header_meta", None)
    value = header.get("mpr_interpretation") if isinstance(header, dict) else None
    return value if value in {"verified", "exploratory"} else "pending"


def source_is_exploratory(source: object) -> bool:
    return source_interpretation(source) == "exploratory"


def source_interpretation_warnings(source: object) -> list[dict]:
    if not source_is_exploratory(source):
        return []
    header = source.get("raw", source.get("header_meta", source)) if isinstance(source, dict) else getattr(source, "header_meta", None)
    entries = header.get("mpr_diagnostics", []) if isinstance(header, dict) else []
    result = []
    for item in entries[:8] if isinstance(entries, list) else []:
        if not isinstance(item, dict) or not isinstance(item.get("message"), str):
            continue
        warning = {"code": str(item.get("code", ""))[:80], "message": item["message"][:500], "count": item.get("count", 1)}
        examples = item.get("examples")
        if isinstance(examples, list):
            warning["examples"] = [{str(key)[:80]: value[:240] if isinstance(value, str) else value for key, value in example.items() if isinstance(value, (str, int, float, bool, type(None)))} for example in examples[:3] if isinstance(example, dict)]
        result.append(warning)
    return result


def record_source_interpretation(source: object, info: dict) -> None:
    identity = str(info.get("parser_version") or "").removesuffix(":p1")
    if identity.endswith(f":cp{biologic_cp_ocv.CP_ELECTRODE_MAPPING_REVISION}") and _has_cp_electrodes(getattr(source, "header_meta", None)):
        header = deepcopy(getattr(source, "header_meta", None) or {})
        target = header.get("raw") if isinstance(header.get("raw"), dict) else header
        target[canonical_cycling.VOLTAGE_CAPABILITIES_METADATA_KEY] = biologic_cp_ocv.electrode_voltage_capabilities()
        source.header_meta = header
    if info.get("cycle_identity_source") == biologic_gcpl.UNRESOLVED_CYCLE_SOURCE:
        header = deepcopy(getattr(source, "header_meta", None) or {})
        for container in _biologic_mpr_header_containers(header):
            capabilities = container.get("capabilities")
            if isinstance(capabilities, dict):
                capabilities.update(cycle_identity_source=biologic_gcpl.UNRESOLVED_CYCLE_SOURCE,
                                    cycle_reconstruction_verification="unavailable",
                                    complete_cycles_inferred=False)
        source.header_meta = header
    if source_read_mode(source) != "permissive":
        return
    header = deepcopy(getattr(source, "header_meta", None) or {})
    interpretation = info.get("scientific_interpretation")
    if interpretation not in {"verified", "exploratory"}:
        cycle_source = info.get("cycle_identity_source")
        if not cycle_source:
            return
        interpretation = "exploratory" if cycle_source == "exploratory_unverified" else "verified"
    header["mpr_interpretation"] = interpretation
    if interpretation == "exploratory":
        from . import cache
        file_hash = getattr(source, "hash", None)
        identity = info.get("parser_version") or getattr(source, "parser_version", None)
        if file_hash and identity:
            header["mpr_diagnostics"] = cache.load_parser_warnings(file_hash, identity)[:8]
    else:
        header.pop("mpr_diagnostics", None)
    source.header_meta = header


def current_parser_identity_for_source(source: object) -> str | None:
    ext = getattr(source, "ext", None)
    if str(ext or "").casefold().lstrip(".") != "mpr":
        # Scalar identity records which reader accepted an ambiguous suffix.
        identity = str(getattr(source, "parser_version", None) or "")
        if identity.startswith("mx:") and str(ext).casefold().lstrip(".") == "xlsx":
            return _identity_for_format(FORMAT_MACCOR_EXCEL)
        if identity.startswith("mt:") and extension_key("." + str(ext).lstrip(".")) == MACCOR_CHANNEL_FORMAT:
            return _identity_for_format(FORMAT_MACCOR_TEXT)
        header = getattr(source, "__dict__", {}).get("header_meta")
        return current_parser_identity_for_extension(ext, header_meta=header)
    if "header_meta" in getattr(source, "__dict__", {}):
        header_meta = source.header_meta
    else:
        state = sqlalchemy_inspect(source, raiseerr=False)
        detached_without_evidence = (state is not None and state.detached
            and "cp_electrodes_recorded" not in source.__dict__)
        projected = None if detached_without_evidence else getattr(source, "cp_electrodes_recorded", None)
        if projected is not None:
            header_meta = ({"settings": {"technique_id": biologic_mpr.MPR_CP_TECHNIQUE_ID},
                            "data": {"field_offsets": {"raw_mean_counter_potential": 0}}}
                           if projected else None)
        else:
            header_meta = None if detached_without_evidence else getattr(source, "header_meta", None)
    return current_parser_identity_for_extension(
        ext, read_mode=source_read_mode(source), header_meta=header_meta,
    )


def _has_cp_electrodes(header_meta: object) -> bool:
    """Bounded persisted facts only; never open a source during status checks."""
    for container in _biologic_mpr_header_containers(header_meta):
        settings = container.get("settings") or {}
        data = container.get("data") or {}
        if not isinstance(settings, dict) or not isinstance(data, dict):
            continue
        cp = settings.get("technique_id") == biologic_mpr.MPR_CP_TECHNIQUE_ID
        fields = data.get("field_offsets") or {}
        if cp and isinstance(fields, dict) and fields.get("raw_mean_counter_potential") is not None:
            return True
    return False


def metadata_for_read_mode(path: str | Path, metadata: dict, read_mode: str = "safe") -> dict:
    mode = normalize_mpr_read_mode(read_mode)
    if mode != "permissive" or Path(path).suffix.casefold() != ".mpr":
        return metadata
    from copy import deepcopy
    result = deepcopy(metadata)
    # Validate the binary container/layout even when settings semantics failed.
    with biologic_mpr.read_mpr_header(path) as document:
        if biologic_mpr.mpr_technique_id(document) == biologic_mpr.MPR_MB_TECHNIQUE_ID:
            result = _metadata_only_biologic_header(document, technique_id=biologic_mpr.MPR_MB_TECHNIQUE_ID)
            result["raw"]["mpr_read_mode"] = "permissive"
            result["read_mode"] = "permissive"
            return result
        from .biologic_mpr_exploratory import validate_metadata_envelopes
        validate_metadata_envelopes(document)
        fields = document.vmp_data.field_offsets
        has_voltage = bool({"raw_ewe_v", "raw_context_dependent_working_potential"}.intersection(fields))
        is_curve = biologic_mpr.mpr_technique_id(document) in {biologic_mpr.MPR_CP_TECHNIQUE_ID, biologic_mpr.MPR_OCV_TECHNIQUE_ID}
        has_counter = "raw_ece_v" in fields and not is_curve
        if not has_voltage:
            raise UnsupportedSourceFormatError("MPR permissive reading requires a verified voltage field")
    result.pop("error", None)
    result.pop("error_kind", None)
    result.pop("error_message", None)
    raw = result.setdefault("raw", {})
    raw["mpr_read_mode"] = "permissive"
    raw["mpr_interpretation"] = "pending"
    voltage = (result.get("voltage_capabilities") or canonical_cycling.voltage_capabilities(voltage_origin="measured")) if is_curve else canonical_cycling.voltage_capabilities(working_potential_available=has_counter, counter_potential_available=has_counter, voltage_derived=has_counter, voltage_role="cell" if has_counter else "working_vs_reference", voltage_origin="derived_working_minus_counter" if has_counter else "measured_ewe")
    raw[canonical_cycling.VOLTAGE_CAPABILITIES_METADATA_KEY] = voltage
    result["voltage_capabilities"] = voltage
    caps = dict(result.get("capabilities") or raw.get("capabilities") or {})
    caps.update(metadata_only=False, canonical_cycling=True, canonical_cycling_pending=False)
    for key in list(caps):
        if key.endswith("_candidate"):
            caps[key] = False
    result["capabilities"] = caps
    raw["capabilities"] = caps
    result["read_mode"] = "permissive"
    return result


def current_parser_identity_for_extension(ext: str | None, *, read_mode: str = "safe", header_meta: object = None) -> str | None:
    """Cheap, no-I/O "what identity would building this extension produce now".

    Derived from the static format registry and bounded persisted header facts — never opens the source
    file. This is what list/current-cache-status checks must use (per the
    spec's "no file I/O, no parser imports... to answer 'is this source's
    cache current'" performance requirement): it answers "current" from a
    stored `SourceFile.ext` and, for CP electrodes, structural header evidence. It intentionally cannot distinguish a
    genuine Neware Excel export from an arbitrary `.xlsx` (that requires
    content sniffing, which `parser_identity()` below performs) — a
    `SourceFile` only reaches this path after already being accepted at
    registration time, so that distinction is not this function's job.

    Returns ``None`` when the extension is not a recognized suffix for any
    registered format.
    """

    suffix = str(ext or "")
    if suffix and not suffix.startswith("."):
        suffix = f".{suffix}"
    format_id = _stored_format(suffix, header_meta)
    if format_id is None:
        return None
    identity = _identity_for_format(format_id)
    if format_id == FORMAT_BIOLOGIC_MPR:
        if _has_cp_electrodes(header_meta):
            identity += f":cp{biologic_cp_ocv.CP_ELECTRODE_MAPPING_REVISION}"
        if normalize_mpr_read_mode(read_mode) == "permissive":
            identity += ":p1"
    if len(identity) > _MAX_PARSER_IDENTITY_LENGTH:
        raise ValueError("Effective parser identity exceeds the SourceFile parser-version budget")
    return identity


def parser_identity(path: str | Path, *, read_mode: str = "safe") -> str:
    """Content-aware effective parser identity for an actual source file.

    Use this at real build/parse time, when `path` is available and
    readable — it calls `recognize_source`, which for Excel additionally
    sniffs the workbook header. For a cheap "is the stored identity still
    current" check with no file I/O, use
    `current_parser_identity_for_extension` instead.

    Raises:
        UnsupportedSourceFormatError: `path` is not a recognized source.
    """

    format_id = recognize_source(path)
    if format_id is None:
        raise UnsupportedSourceFormatError(
            f"Unsupported cycling source format: {Path(str(path)).suffix or '<none>'}."
        )
    if format_id != FORMAT_BIOLOGIC_MPR:
        return _identity_for_format(format_id)
    with biologic_mpr.read_mpr_header(path) as document:
        header_meta = {"settings": {"technique_id": biologic_mpr.mpr_technique_id(document)},
                       "data": {"field_offsets": dict(document.vmp_data.field_offsets)}}
    return current_parser_identity_for_extension(source_suffix(path), read_mode=read_mode, header_meta=header_meta)


def ensure_supported_source_metadata(path: str | Path, metadata: dict) -> None:
    """Reject a recognized source whose bounded header read failed.

    Adapter-specific detail remains in ``metadata["error"]`` while the
    concise user-facing taxonomy is carried in ``error_message``.
    """

    from . import source_readability

    rejection = source_readability.known_rejection(path) if source_read_mode(metadata) != "permissive" else None
    if rejection is not None:
        error_type = UnsupportedSourceFormatError if rejection.kind == "unsupported" else InvalidSourceFormatError
        raise error_type(rejection.error)
    suffix = source_suffix(path)
    if extension_key(suffix) not in {".xlsx", ".mpr", ".txt", ".csv", MACCOR_CHANNEL_FORMAT}:
        return
    error = metadata.get("error") if isinstance(metadata, dict) else None
    if not error:
        return
    message = metadata.get("error_message") or str(error)
    if metadata.get("error_kind") == "unsupported":
        raise UnsupportedSourceFormatError(message)
    if metadata.get("error_kind") == "invalid":
        raise InvalidSourceFormatError(message)
    if extension_key(suffix) in {".mpr", ".txt", ".csv", MACCOR_CHANNEL_FORMAT}:
        raise SourceFormatError(message)
    raise UnsupportedSourceFormatError(str(error))

# Vectorized fast paths for NewareNDA — verified output-identical (see
# tests/test_fast_neware.py); the bundle version above still records both parser owners.
if os.environ.get("CELLXPLORER_FAST_NDAX", "1") != "0":
    fast_neware.install()

# canonical column names for the raw time-series cache
RAW_COLUMNS = {
    "Index": "record_index",
    "Cycle": "cycle",
    "Step": "step",
    "Step_Index": "step_index",
    "Status": "status",
    "Time": "time_s",
    "Voltage": "voltage_v",
    "Current(mA)": "current_ma",
    "Charge_Capacity(mAh)": "charge_capacity_mah",
    "Discharge_Capacity(mAh)": "discharge_capacity_mah",
    "Charge_Energy(mWh)": "charge_energy_mwh",
    "Discharge_Energy(mWh)": "discharge_energy_mwh",
    "Timestamp": "timestamp",
}

# ``gcpl3`` briefly exposed canonical cycling rows before the logical cycle
# identity requirement was made explicit.  Those rows and their caches are
# not a reproducible historical scientific result: the adapter can no longer
# vouch for their cycle labels.  ``gcpl4`` is a different upgrade boundary:
# R8 withdrew a synthetic-only 15-ID/49-byte binary layout, so persisted
# gcpl4 metadata must be reconciled from its stored data-header evidence
# before it can receive the new identity. ``gcpl5`` and ``gcpl6`` are previous
# identities whose MPR fallback output must be re-inspected after the
# candidate/verified boundary and declared-direction checks changed. ``gcpl7``
# and ``gcpl8`` are also historical now: gcpl8 widened the accepted contract
# for a header-proven neutral setup/control preamble, gcpl9 widened the
# binary column-layout contract, gcpl10 widened logical-cycle reconstruction,
# gcpl11 added validated settings profiles, gcpl12 added evidence-selected
# capacity-counter interpretation, gcpl13 adds verified CP/OCV layouts plus
# narrow ID-13 increment precision tolerance, and gcpl14 counts only complete
# charge/discharge pairs. Sources under each prior identity must pass the
# current source-reading path before receiving the current identity.
# Keep these sets explicit so a later BioLogic revision can add its own
# bounded migration decision without changing unrelated source formats.
RETIRED_BIOLOGIC_MPR_PARSER_IDENTITIES = frozenset({"bm:gcpl3:r1"})
PRE_R8_BIOLOGIC_MPR_PARSER_IDENTITIES = frozenset({"bm:gcpl4:r1"})
LEGACY_BIOLOGIC_MPR_PARSER_IDENTITIES = frozenset(
    {
        "bm:gcpl5:r1",
        "bm:gcpl6:r1",
        "bm:gcpl7:r1",
        "bm:gcpl8:r1",
        "bm:gcpl9:r1",
        "bm:gcpl10:r1",
        "bm:gcpl11:r1",
        "bm:gcpl12:r1",
        "bm:gcpl13:r1",
        "bm:gcpl13cpocv1:r1",
    }
)
BIOLOGIC_MPR_RECONCILIATION_IDENTITIES = (
    RETIRED_BIOLOGIC_MPR_PARSER_IDENTITIES
    | PRE_R8_BIOLOGIC_MPR_PARSER_IDENTITIES
)
# Symbolic migration result: the current value means a registry-resolved
# layout, not one exact column count or record width.
BIOLOGIC_MPR_VERIFIED_LAYOUT = "registry_resolved_gcpl_layout"
BIOLOGIC_MPR_WITHDRAWN_LAYOUT = "withdrawn_15_id_49_byte"
BIOLOGIC_MPR_UNKNOWN_LAYOUT = "unknown_or_unrecorded"
RETIRED_BIOLOGIC_MPR_WARNING = (
    "BioLogic MPR canonical cycling from parser bm:gcpl3:r1 is no longer "
    "scientifically valid because logical cycle identity was not independently "
    "verified; this source is metadata-only."
)
BIOLOGIC_MPR_VERIFIED_RECONCILIATION_WARNING = (
    "BioLogic MPR parser bm:gcpl4:r1 was reconciled to the current gcpl14 "
    "identity from stored registry-resolved layout evidence; canonical "
    "cycling remains unavailable until logical cycle identity is independently "
    "verified, so this source is metadata-only."
)
BIOLOGIC_MPR_REINSPECTION_WARNING = (
    "This BioLogic MPR was registered under a pre-gcpl14 parser identity, but "
    "its stored binary-layout evidence does not prove a safe registry-resolved "
    "layout. Re-inspect the source before using it; it remains metadata-only."
)
BIOLOGIC_MPR_LEGACY_REINSPECTION_WARNING = (
    "This BioLogic MPR was registered under a previous parser identity before "
    "the current single-direction and extensible-column contracts. Re-inspect "
    "the source before using it; it remains "
    "metadata-only until the upgrade is verified."
)
BIOLOGIC_CYCLE_IDENTITY_SOURCES = frozenset(
    {
        "explicit_full_cycle",
        "protocol_loop_reconstruction",
        "non_repeating_cycle_1",
        "verified_repeated_executions",
        biologic_gcpl.UNRESOLVED_CYCLE_SOURCE,
    }
)


class SourceReadCancelled(Exception):
    """Raised when a cooperative caller cancels a source read."""


def compute_hash(
    path: str | Path,
    *,
    cancel_check: Callable[[], bool] | None = None,
) -> str:
    """Content hash = file identity. sha256, streamed."""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            if cancel_check is not None and cancel_check():
                raise SourceReadCancelled("Source read cancelled")
            chunk = f.read(1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


@dataclass(frozen=True)
class SourceFingerprint:
    """Plain, process-safe identity snapshot for one source read."""

    hash: str
    size: int
    mtime_ns: int


class SourceIdentityError(ValueError):
    """The source disappeared, moved, or no longer matches its identity."""


def capture_source_fingerprint(
    path: str | Path,
    *,
    expected_hash: str | None = None,
    cancel_check: Callable[[], bool] | None = None,
) -> SourceFingerprint:
    """Hash a regular source between two stat checks.

    This is the shared source-read boundary for inspection, registration,
    scanner updates, and cache publication. It intentionally performs no
    adapter-specific parsing.
    """
    source_path = Path(path)
    try:
        initial = source_path.stat()
    except OSError as exc:
        raise SourceIdentityError(f"Source is missing or unreadable: {source_path}") from exc
    if not S_ISREG(initial.st_mode):
        raise SourceIdentityError(f"Source is not a regular file: {source_path}")
    try:
        file_hash = (
            compute_hash(source_path, cancel_check=cancel_check)
            if cancel_check is not None
            else compute_hash(source_path)
        )
        final = source_path.stat()
    except OSError as exc:
        raise SourceIdentityError(f"Source became unavailable while being read: {source_path}") from exc
    if (initial.st_size, initial.st_mtime_ns) != (final.st_size, final.st_mtime_ns):
        raise SourceIdentityError("Source changed during identity read")
    if expected_hash and file_hash.casefold() != expected_hash.casefold():
        raise SourceIdentityError("Source bytes do not match the inspected content hash")
    return SourceFingerprint(file_hash, final.st_size, final.st_mtime_ns)


def assert_source_fingerprint(
    path: str | Path,
    fingerprint: SourceFingerprint,
    *,
    verify_hash: bool = True,
) -> None:
    """Require a source to retain one inspected size/mtime/hash snapshot."""
    source_path = Path(path)
    try:
        before = source_path.stat()
    except OSError as exc:
        raise SourceIdentityError("Source became unavailable while being read") from exc
    if (before.st_size, before.st_mtime_ns) != (fingerprint.size, fingerprint.mtime_ns):
        raise SourceIdentityError("Source changed during identity read")
    if not verify_hash:
        return
    try:
        current_hash = compute_hash(source_path)
    except OSError as exc:
        raise SourceIdentityError("Source became unavailable while being read") from exc
    try:
        after = source_path.stat()
    except OSError as exc:
        raise SourceIdentityError("Source became unavailable while being read") from exc
    if (after.st_size, after.st_mtime_ns) != (fingerprint.size, fingerprint.mtime_ns):
        raise SourceIdentityError("Source changed during identity read")
    if current_hash.casefold() != fingerprint.hash.casefold():
        raise SourceIdentityError("Source bytes no longer match the inspected content hash")


def _metadata_capabilities(metadata: dict | None) -> dict | None:
    if not isinstance(metadata, dict):
        return None
    capabilities = metadata.get("capabilities")
    if not isinstance(capabilities, dict):
        raw = metadata.get("raw")
        capabilities = raw.get("capabilities") if isinstance(raw, dict) else None
    return capabilities if isinstance(capabilities, dict) else None


def source_metadata_cycling_pending(metadata: dict | None) -> bool:
    """Return whether header facts describe a candidate awaiting full parsing."""

    if source_read_mode(metadata) == "permissive":
        return False
    capabilities = _metadata_capabilities(metadata)
    if not capabilities:
        return False
    return bool(
        capabilities.get("canonical_cycling_pending")
        or capabilities.get("single_direction_cycle_candidate")
        or capabilities.get("single_direction_cycle_verification") == "pending"
        or capabilities.get("cycle_reconstruction_candidate")
        or capabilities.get("cycle_reconstruction_verification") == "pending"
        or capabilities.get("protocol_loop_cycle_candidate")
        or capabilities.get("non_repeating_cycle_candidate")
    )


def source_metadata_only(metadata: dict | None) -> bool:
    """Return whether a recognized source has no canonical cycling contract.

    Format adapters may still expose useful header facts while deliberately
    withholding scientific rows.  Keep this decision in the shared parsing
    layer so registration, scanner preparation, and UI responses cannot drift
    into treating those sources as analysis-ready.
    """

    capabilities = _metadata_capabilities(metadata)
    if not capabilities:
        return False
    if capabilities.get("metadata_only") is True:
        return True
    # A settings-eligible BioLogic source has canonical_cycling=False while
    # its decoded-row proof is still pending. It is not metadata-only for
    # registration purposes: it must proceed automatically to full parsing.
    if source_metadata_cycling_pending(metadata):
        return False
    return capabilities.get("canonical_cycling") is False


def source_metadata_only_message(metadata: dict | None) -> str:
    if isinstance(metadata, dict):
        candidates: list[dict] = [metadata]
        raw = metadata.get("raw")
        if isinstance(raw, dict):
            candidates.append(raw)
            declared = raw.get("_cellxplorer_declared_protocol")
            if isinstance(declared, dict):
                candidates.append(declared)
        for candidate in candidates:
            warnings = candidate.get("protocol_warnings") or candidate.get("warnings")
            if isinstance(warnings, (list, tuple)):
                for warning in warnings:
                    text = str(warning).strip()
                    if text and ("cycle" in text.casefold() or "canonical" in text.casefold()):
                        return text
    return (
        "This source has readable metadata but no independently verified canonical cycling "
        "rows yet; it is metadata-only until the source cycle identity is resolved."
    )


def is_retired_biologic_parser_identity(
    ext: str | None,
    parser_version: str | None,
) -> bool:
    """Return whether a persisted BioLogic identity has been withdrawn.

    This is deliberately a cheap relational check.  It never opens the MPR,
    consults a cache, or imports an adapter, so list, startup, and analysis
    capability paths can fail closed before any scientific data is read.
    """

    suffix = str(ext or "").casefold().lstrip(".")
    return (
        suffix == "mpr"
        and str(parser_version or "") in RETIRED_BIOLOGIC_MPR_PARSER_IDENTITIES
    )


def source_uses_retired_biologic_parser(source: object) -> bool:
    return is_retired_biologic_parser_identity(
        getattr(source, "ext", None),
        getattr(source, "parser_version", None),
    )


def is_pre_r8_biologic_parser_identity(
    ext: str | None,
    parser_version: str | None,
) -> bool:
    suffix = str(ext or "").casefold().lstrip(".")
    return (
        suffix == "mpr"
        and str(parser_version or "") in PRE_R8_BIOLOGIC_MPR_PARSER_IDENTITIES
    )


def source_uses_pre_r8_biologic_parser(source: object) -> bool:
    return is_pre_r8_biologic_parser_identity(
        getattr(source, "ext", None),
        getattr(source, "parser_version", None),
    )


def is_legacy_biologic_parser_identity(
    ext: str | None,
    parser_version: str | None,
) -> bool:
    suffix = str(ext or "").casefold().lstrip(".")
    return (
        suffix == "mpr"
        and str(parser_version or "") in LEGACY_BIOLOGIC_MPR_PARSER_IDENTITIES
    )


def source_uses_legacy_biologic_parser(source: object) -> bool:
    return is_legacy_biologic_parser_identity(
        getattr(source, "ext", None),
        getattr(source, "parser_version", None),
    )


def staged_mpr_measurements(path: Path, metadata: dict) -> dict:
    """Read just the two elapsed-time fields of a selected EC-Lab recording."""
    if metadata.get("technique") not in {"GCPL", "CP", "OCV"} or not metadata.get("start_time"):
        return {}
    try:
        origin = datetime.fromisoformat(metadata["start_time"])
        with biologic_mpr.read_mpr_header(path) as doc:
            data = doc.vmp_data
            offset = data.field_offsets.get("elapsed_time_s")
            if offset is None or data.n_datapoints < 1:
                return {}
            first_offset = data.record_offset + offset
            last_offset = first_offset + (data.n_datapoints - 1) * data.record_stride
            first = struct.unpack_from("<d", data.payload, first_offset)[0]
            last = struct.unpack_from("<d", data.payload, last_offset)[0]
            if not (0 <= first <= last and math.isfinite(last)):
                return {}
            times = {
                "first_measurement": (origin + timedelta(seconds=first)).isoformat(),
                "last_measurement": (origin + timedelta(seconds=last)).isoformat(),
            }
    except (ValueError, OverflowError, OSError):
        return {}
    device = ((metadata.get("raw") or {}).get("log") or {}).get("device_serial")
    if device:
        times["instrument_serial"] = str(device)[:128]
    return times


def recorded_biologic_masses(header: object) -> list[dict]:
    """Return selectable specimen masses only from unit-verified GCPL settings."""
    for container in _biologic_mpr_header_containers(header):
        settings = container.get("settings")
        if not isinstance(settings, dict) or settings.get("technique") != "GCPL":
            continue
        choices = []
        for kind, value, unit in (
            ("active_material", settings.get("active_material_mass_mg"), settings.get("active_material_mass_unit")),
            ("characteristic", settings.get("characteristic_mass_raw"), settings.get("characteristic_mass_unit")),
        ):
            if unit not in ("g", "mg") or type(value) not in (int, float):
                continue
            if value > 0 and math.isfinite(value):
                choices.append({"kind": kind, "value": value, "unit": unit})
        return choices
    return []


def characteristic_mass_mg(header: object) -> float | None:
    for mass in recorded_biologic_masses(header):
        if mass["kind"] == "characteristic":
            return mass["value"] * (1000 if mass["unit"] == "g" else 1)
    return None


def first_characteristic_mass_mg(headers) -> float | None:
    for header in headers:
        mass = characteristic_mass_mg(header)
        if mass is not None:
            return mass
    return None


def _biologic_mpr_header_containers(header_meta: object) -> list[dict]:
    if not isinstance(header_meta, dict):
        return []
    containers = [header_meta]
    raw = header_meta.get("raw")
    if isinstance(raw, dict) and raw is not header_meta:
        containers.append(raw)
    return containers


def source_has_pending_biologic_cycle_verification(source: object) -> bool:
    """Return whether a registered MPR is awaiting decoded-row promotion."""

    if str(getattr(source, "ext", "") or "").casefold().lstrip(".") != "mpr":
        return False
    if source_read_mode(source) == "permissive":
        return False
    header = getattr(source, "header_meta", None)
    return any(
        source_metadata_cycling_pending(container)
        for container in _biologic_mpr_header_containers(header)
    )


def _source_has_pending_biologic_cycle_verification_without_header(
    source: object,
) -> bool:
    """Recognize the pending registration state without loading ``header_meta``.

    Registration persists eligible MPR candidates as ``unparsed``/``parsing``
    with no parser identity until the full cache build promotes or downgrades
    them. This scalar state is the fail-closed capability signal for cache-hit,
    artifact, and warmup paths that intentionally defer the header document.
    """

    return (
        str(getattr(source, "ext", "") or "").casefold().lstrip(".") == "mpr"
        and getattr(source, "parse_status", None) in {"unparsed", "parsing"}
        and not getattr(source, "parser_version", None)
    )


def persisted_biologic_mpr_layout(source: object) -> str | None:
    """Classify only the binary-layout evidence already persisted in a source row.

    This helper intentionally performs no path, cache, or adapter I/O.  A
    missing data header is represented as ``None``; an unreadable or
    unrecognized persisted header is represented by the explicit unknown
    layout.  The reconciliation caller treats both as requiring reinspection.
    """

    if str(getattr(source, "ext", "") or "").casefold().lstrip(".") != "mpr":
        return None
    saw_data_header = False
    for container in _biologic_mpr_header_containers(getattr(source, "header_meta", None)):
        data = container.get("data")
        if not isinstance(data, dict):
            continue
        saw_data_header = True
        try:
            n_columns = int(data.get("n_columns"))
            column_ids = tuple(int(value) for value in data.get("column_ids") or ())
            record_offset = int(data.get("record_offset"))
            # ``record_itemsize`` is the historical persisted key and some
            # pre-gcpl9 reconciliation records only update that field.
            record_stride = int(data.get("record_itemsize", data.get("record_stride")))
        except (TypeError, ValueError):
            continue
        if (
            n_columns == len(column_ids)
            and record_offset == biologic_mpr.VMP_DATA_RECORD_OFFSET
        ):
            try:
                biologic_mpr._resolve_column_layout(
                    column_ids,
                    record_stride=record_stride,
                )
            except (biologic_mpr.MprError, TypeError, ValueError):
                continue
            return BIOLOGIC_MPR_VERIFIED_LAYOUT
    return BIOLOGIC_MPR_UNKNOWN_LAYOUT if saw_data_header else None


def source_requires_biologic_mpr_reinspection(
    source: object,
    *,
    include_header: bool = True,
) -> bool:
    """Return the persisted reinspection state for a BioLogic source.

    ``include_header=False`` is the cache-hit capability path. It treats any
    pre-R8 identity as unavailable until reconciliation and uses the scalar
    parse error for a current metadata-only reinspection marker. It never
    materializes deferred ``header_meta``.
    """

    if str(getattr(source, "ext", "") or "").casefold().lstrip(".") != "mpr":
        return False
    if source_uses_legacy_biologic_parser(source):
        return True
    if source_uses_pre_r8_biologic_parser(source):
        if not include_header:
            return True
    if not include_header:
        parse_error = str(getattr(source, "parse_error", "") or "").casefold()
        return "re-inspect" in parse_error or "reinspect" in parse_error
    for container in _biologic_mpr_header_containers(getattr(source, "header_meta", None)):
        capabilities = container.get("capabilities")
        if isinstance(capabilities, dict) and capabilities.get("requires_reinspection") is True:
            return True
    if not source_uses_pre_r8_biologic_parser(source):
        return False
    return persisted_biologic_mpr_layout(source) != BIOLOGIC_MPR_VERIFIED_LAYOUT


def source_record_metadata_only_message(
    source: object,
    *,
    include_header: bool = True,
) -> str:
    """Return the persisted source's truthful metadata-only explanation."""

    if source_uses_retired_biologic_parser(source):
        return RETIRED_BIOLOGIC_MPR_WARNING
    if source_uses_legacy_biologic_parser(source):
        return BIOLOGIC_MPR_LEGACY_REINSPECTION_WARNING
    if source_requires_biologic_mpr_reinspection(
        source,
        include_header=include_header,
    ):
        stored_error = getattr(source, "parse_error", None)
        if stored_error:
            return str(stored_error)
        if not include_header:
            return source_metadata_only_message(None)
        return BIOLOGIC_MPR_REINSPECTION_WARNING
    if source_uses_pre_r8_biologic_parser(source):
        return BIOLOGIC_MPR_VERIFIED_RECONCILIATION_WARNING
    if (
        getattr(source, "parse_status", None) == "metadata_only"
        and getattr(source, "parse_error", None)
    ):
        return str(source.parse_error)
    if not include_header:
        stored_error = getattr(source, "parse_error", None)
        if stored_error:
            return str(stored_error)
        return source_metadata_only_message(None)
    header = getattr(source, "header_meta", None)
    return source_metadata_only_message({"raw": header} if isinstance(header, dict) else None)


def _mark_biologic_source_metadata_only(
    source: object,
    *,
    warning: str,
    parser_version: str | None,
    requires_reinspection: bool,
) -> None:
    """Persist one bounded BioLogic capability downgrade without source I/O."""

    original = getattr(source, "header_meta", None)
    header = deepcopy(original) if isinstance(original, dict) else {}
    containers = _biologic_mpr_header_containers(header) or [header]

    for container in containers:
        capabilities = container.get("capabilities")
        capabilities = dict(capabilities) if isinstance(capabilities, dict) else {}
        capabilities.update(
            {
                "cycling_rows": False,
                "canonical_cycling": False,
                "canonical_cycling_pending": False,
                "canonical_cycling_verified": False,
                "metadata_only": True,
                "single_direction_cycle_candidate": False,
                "single_direction_cycle_verification": "failed",
                "cycle_reconstruction_candidate": False,
                "cycle_reconstruction_verification": "failed",
                "protocol_loop_cycle_candidate": False,
                "non_repeating_cycle_candidate": False,
                "requires_reinspection": requires_reinspection,
            }
        )
        if "cycle_identity_source" in capabilities:
            capabilities["cycle_identity_source"] = "unresolved"
        container["capabilities"] = capabilities
        warnings = container.get("protocol_warnings")
        warnings = list(warnings) if isinstance(warnings, (list, tuple)) else []
        if warning not in warnings:
            warnings.append(warning)
        container["protocol_warnings"] = warnings

        declared = container.get("_cellxplorer_declared_protocol")
        if isinstance(declared, dict):
            declared_copy = deepcopy(declared)
            declared_capabilities = declared_copy.get("capabilities")
            declared_capabilities = (
                dict(declared_capabilities)
                if isinstance(declared_capabilities, dict)
                else {}
            )
            declared_capabilities.update(
                {
                    "cycling_rows": False,
                    "canonical_cycling": False,
                    "canonical_cycling_pending": False,
                    "canonical_cycling_verified": False,
                    "metadata_only": True,
                    "single_direction_cycle_candidate": False,
                    "single_direction_cycle_verification": "failed",
                    "cycle_reconstruction_candidate": False,
                    "cycle_reconstruction_verification": "failed",
                    "protocol_loop_cycle_candidate": False,
                    "non_repeating_cycle_candidate": False,
                    "requires_reinspection": requires_reinspection,
                }
            )
            if "cycle_identity_source" in declared_capabilities:
                declared_capabilities["cycle_identity_source"] = "unresolved"
            declared_copy["capabilities"] = declared_capabilities
            declared_warnings = declared_copy.get("warnings")
            declared_warnings = (
                list(declared_warnings)
                if isinstance(declared_warnings, (list, tuple))
                else []
            )
            if warning not in declared_warnings:
                declared_warnings.append(warning)
            declared_copy["warnings"] = declared_warnings
            container["_cellxplorer_declared_protocol"] = declared_copy

    source.header_meta = header
    source.parser_version = parser_version
    source.parse_status = "metadata_only"
    source.parse_error = warning
    source.row_count = None
    source.cycle_count = None
    source.capacity_summary_status = "unavailable"
    source.total_charge_capacity_mah = None
    source.total_discharge_capacity_mah = None
    source.max_discharge_capacity_mah = None


def mark_biologic_mpr_canonical(
    source: object,
    *,
    cycle_identity_source: str | None = None,
) -> bool:
    """Promote a settings-only MPR candidate after a successful full parse."""

    if not source_has_pending_biologic_cycle_verification(source):
        return False
    original = getattr(source, "header_meta", None)
    header = deepcopy(original) if isinstance(original, dict) else {}
    containers = _biologic_mpr_header_containers(header) or [header]
    for container in containers:
        capabilities = container.get("capabilities")
        capabilities = dict(capabilities) if isinstance(capabilities, dict) else {}
        pending_source = str(capabilities.get("cycle_identity_source") or "")
        if cycle_identity_source:
            if cycle_identity_source not in BIOLOGIC_CYCLE_IDENTITY_SOURCES:
                raise ValueError(
                    "BioLogic canonical promotion received unknown cycle identity "
                    f"{cycle_identity_source!r}"
                )
            verified_source = cycle_identity_source
        elif pending_source == "protocol_loop_pending":
            verified_source = "protocol_loop_reconstruction"
        elif pending_source == "single_direction_pending":
            verified_source = "non_repeating_cycle_1"
        else:
            raise ValueError(
                "BioLogic canonical promotion requires exact adapter cycle provenance"
            )
        single_direction_verified = (
            verified_source in {"non_repeating_cycle_1", "verified_repeated_executions"}
            and bool(capabilities.get("single_direction_cycle_candidate"))
        )
        capabilities.update(
            {
                "cycling_rows": True,
                "canonical_cycling": True,
                "canonical_cycling_pending": False,
                "canonical_cycling_verified": True,
                "metadata_only": False,
                "single_direction_cycle_candidate": False,
                "single_direction_cycle_verification": (
                    "verified" if single_direction_verified else "unavailable"
                ),
                "cycle_reconstruction_candidate": False,
                "cycle_reconstruction_verification": (
                    "unavailable" if verified_source == biologic_gcpl.UNRESOLVED_CYCLE_SOURCE else "verified"
                ),
                "protocol_loop_cycle_candidate": False,
                "non_repeating_cycle_candidate": False,
                "cycle_identity_source": verified_source,
            }
        )
        container["capabilities"] = capabilities
        warnings = container.get("protocol_warnings")
        if isinstance(warnings, (list, tuple)):
            warnings = [
                warning
                for warning in warnings
                if "canonical cycling remains pending" not in str(warning).casefold()
            ]
            container["protocol_warnings"] = warnings

        declared = container.get("_cellxplorer_declared_protocol")
        if isinstance(declared, dict):
            declared_copy = deepcopy(declared)
            declared_capabilities = declared_copy.get("capabilities")
            declared_capabilities = (
                dict(declared_capabilities)
                if isinstance(declared_capabilities, dict)
                else {}
            )
            declared_pending_source = str(
                declared_capabilities.get("cycle_identity_source") or ""
            )
            if cycle_identity_source:
                if cycle_identity_source not in BIOLOGIC_CYCLE_IDENTITY_SOURCES:
                    raise ValueError(
                        "BioLogic canonical promotion received unknown cycle identity "
                        f"{cycle_identity_source!r}"
                    )
                declared_verified_source = cycle_identity_source
            elif declared_pending_source == "protocol_loop_pending":
                declared_verified_source = "protocol_loop_reconstruction"
            elif declared_pending_source == "single_direction_pending":
                declared_verified_source = "non_repeating_cycle_1"
            else:
                raise ValueError(
                    "BioLogic canonical promotion requires exact adapter cycle provenance"
                )
            declared_single_direction_verified = (
                declared_verified_source in {"non_repeating_cycle_1", "verified_repeated_executions"}
                and bool(declared_capabilities.get("single_direction_cycle_candidate"))
            )
            declared_capabilities.update(
                {
                    "cycling_rows": True,
                    "canonical_cycling": True,
                    "canonical_cycling_pending": False,
                    "canonical_cycling_verified": True,
                    "metadata_only": False,
                    "single_direction_cycle_candidate": False,
                    "single_direction_cycle_verification": (
                        "verified" if declared_single_direction_verified else "unavailable"
                    ),
                    "cycle_reconstruction_candidate": False,
                    "cycle_reconstruction_verification": (
                        "unavailable" if declared_verified_source == biologic_gcpl.UNRESOLVED_CYCLE_SOURCE else "verified"
                    ),
                    "protocol_loop_cycle_candidate": False,
                    "non_repeating_cycle_candidate": False,
                    "cycle_identity_source": declared_verified_source,
                }
            )
            declared_copy["capabilities"] = declared_capabilities
            declared_warnings = declared_copy.get("warnings")
            if isinstance(declared_warnings, (list, tuple)):
                declared_copy["warnings"] = [
                    warning
                    for warning in declared_warnings
                    if "canonical cycling remains pending"
                    not in str(warning).casefold()
                ]
            container["_cellxplorer_declared_protocol"] = declared_copy
    source.header_meta = header
    return True


def mark_biologic_mpr_cycle_verification_failed(
    source: object,
    *,
    detail: str | None = None,
) -> None:
    """Persist a fail-closed downgrade after candidate row verification fails."""

    detail_text = str(detail or "decoded rows did not satisfy the fallback contract").strip()
    warning = (
        "BioLogic MPR decoded rows did not verify a deterministic logical-cycle "
        "reconstruction contract; this source is metadata-only."
    )
    _mark_biologic_source_metadata_only(
        source,
        warning=warning,
        parser_version=current_parser_identity_for_extension(getattr(source, "ext", None)),
        requires_reinspection=False,
    )
    source.parse_error = f"{warning} Last row verification failure: {detail_text}"


def reclassify_retired_biologic_source(source: object) -> bool:
    """Downgrade one withdrawn BioLogic registration without source I/O.

    Old parser caches are intentionally left on disk for later forensic
    cleanup.  The relational registration and its persisted capability flags
    are the live authority, so every current consumer sees the source as
    metadata-only after this bounded state transition.
    """

    if not source_uses_retired_biologic_parser(source):
        return False
    _mark_biologic_source_metadata_only(
        source,
        warning=RETIRED_BIOLOGIC_MPR_WARNING,
        parser_version=current_parser_identity_for_extension(getattr(source, "ext", None)),
        requires_reinspection=False,
    )
    return True


def reclassify_pre_r8_biologic_source(source: object) -> bool:
    """Reconcile a pre-R8 MPR row from its persisted binary-layout evidence."""

    if not source_uses_pre_r8_biologic_parser(source):
        return False
    layout = persisted_biologic_mpr_layout(source)
    if layout == BIOLOGIC_MPR_VERIFIED_LAYOUT:
        _mark_biologic_source_metadata_only(
            source,
            warning=BIOLOGIC_MPR_VERIFIED_RECONCILIATION_WARNING,
            parser_version=current_parser_identity_for_extension(getattr(source, "ext", None)),
            requires_reinspection=False,
        )
    else:
        _mark_biologic_source_metadata_only(
            source,
            warning=BIOLOGIC_MPR_REINSPECTION_WARNING,
            parser_version=None,
            requires_reinspection=True,
        )
    return True


def mark_biologic_mpr_reinspection_required(
    source: object,
    *,
    detail: str | None = None,
) -> None:
    """Persist a failed adapter-upgrade reinspection without exposing caches."""

    _mark_biologic_source_metadata_only(
        source,
        warning=BIOLOGIC_MPR_LEGACY_REINSPECTION_WARNING,
        parser_version=None,
        requires_reinspection=True,
    )
    if detail:
        source.parse_error = (
            f"{BIOLOGIC_MPR_LEGACY_REINSPECTION_WARNING} "
            f"Last reinspection attempt failed: {detail}"
        )


def source_record_metadata_only(
    source: object,
    *,
    include_header: bool = True,
) -> bool:
    """Return the persisted capability boundary without opening the source.

    Registered sources must be safe to inspect from database state alone. In
    particular, a metadata-only BioLogic source must never be reparsed merely
    because a cache or preview consumer asks for cycling data. Set
    ``include_header=False`` for cache-hit capability checks where deferred
    ``header_meta`` must remain unloaded.
    """

    if (
        source_uses_retired_biologic_parser(source)
        or source_uses_pre_r8_biologic_parser(source)
        or source_uses_legacy_biologic_parser(source)
        or getattr(source, "parse_status", None) == "metadata_only"
    ):
        return True
    pending = (
        source_has_pending_biologic_cycle_verification(source)
        if include_header
        else _source_has_pending_biologic_cycle_verification_without_header(source)
    )
    if pending:
        # A pending candidate is not metadata-only for registration: the
        # scanner explicitly bypasses this capability gate while it builds the
        # full cache. It is nevertheless unavailable to every scientific
        # consumer until promotion, so fail closed here.
        return True
    if not include_header:
        return False
    if source_requires_biologic_mpr_reinspection(source):
        return True
    header = getattr(source, "header_meta", None)
    return source_metadata_only({"raw": header} if isinstance(header, dict) else None)


def source_record_capability(
    source: object,
    *,
    include_header: bool = True,
) -> dict[str, object]:
    """Describe the stable persisted scientific capability of one source."""

    pending = (
        source_has_pending_biologic_cycle_verification(source)
        if include_header
        else _source_has_pending_biologic_cycle_verification_without_header(source)
    )
    if pending:
        return {
            "status": "pending",
            "metadata_only": False,
            "canonical_cycling": False,
            "canonical_cycling_pending": True,
            "warning": source_record_metadata_only_message(
                source,
                include_header=include_header,
            ),
            "requires_reinspection": False,
        }
    metadata_only = source_record_metadata_only(source, include_header=include_header)
    warning = (
        source_record_metadata_only_message(source, include_header=include_header)
        if metadata_only
        else None
    )
    return {
        "status": "metadata_only" if metadata_only else "canonical_cycling",
        "metadata_only": metadata_only,
        "canonical_cycling": not metadata_only,
        "canonical_cycling_pending": False,
        "warning": warning,
        "requires_reinspection": source_requires_biologic_mpr_reinspection(
            source,
            include_header=include_header,
        ),
    }


def _bounded_source_presentation_text(value: object, limit: int = 96) -> str | None:
    if value is None:
        return None
    text = " ".join(str(value).split())
    if not text:
        return None
    return text[:limit] if len(text) <= limit else text[: limit - 3] + "..."


def source_presentation(source: object) -> dict[str, object]:
    """Return bounded BioLogic facts for source-list/detail presentation.

    ``SourceFile.header_meta`` is the persisted raw header document. This
    helper reads only the small normalized settings/log/capability facts that
    the UI needs and never returns the full decoded settings payload. Other
    formats retain the existing source-detail shape by receiving null facts.
    """

    empty = {
        "source_format": None,
        "technique": None,
        "software_version": None,
        "reference_electrode": None,
        "voltage_capabilities": None,
        "voltage_v_origin": None,
        "voltage_v_derived": None,
    }
    ext = str(getattr(source, "ext", "") or "").casefold().lstrip(".")
    if ext != "mpr":
        return empty

    header = getattr(source, "header_meta", None)
    if not isinstance(header, dict):
        return {**empty, "source_format": "BioLogic EC-Lab", "read_mode": source_read_mode(source), "exploratory": source_is_exploratory(source), "scientific_interpretation": source_interpretation(source), "interpretation_warnings": source_interpretation_warnings(source)}

    voltage = header.get(canonical_cycling.VOLTAGE_CAPABILITIES_METADATA_KEY)
    if not isinstance(voltage, dict):
        voltage = header.get("voltage_capabilities")
    voltage = voltage if isinstance(voltage, dict) else {}
    raw_capabilities = voltage.get("capabilities")
    capabilities = (
        {
            key: bool(raw_capabilities.get(key))
            for key in (
                "primary_voltage",
                "working_potential",
                "counter_potential",
            )
            if key in raw_capabilities
        }
        if isinstance(raw_capabilities, dict)
        else {}
    )
    raw_roles = voltage.get("voltage_roles")
    roles = (
        {
            key: _bounded_source_presentation_text(raw_roles.get(key), 64)
            for key in (
                "voltage_v",
                "working_potential_v",
                "counter_potential_v",
            )
            if isinstance(raw_roles.get(key), str) and raw_roles.get(key).strip()
        }
        if isinstance(raw_roles, dict)
        else {}
    )
    settings = header.get("settings")
    settings = settings if isinstance(settings, dict) else {}
    log = header.get("log")
    log = log if isinstance(log, dict) else {}
    reference = _bounded_source_presentation_text(voltage.get("reference_electrode"))
    origin = _bounded_source_presentation_text(voltage.get("voltage_v_origin"), 64)
    return {
        "source_format": "BioLogic EC-Lab",
        "read_mode": source_read_mode(source),
        "exploratory": source_is_exploratory(source), "scientific_interpretation": source_interpretation(source), "interpretation_warnings": source_interpretation_warnings(source),
        "technique": _bounded_source_presentation_text(settings.get("technique"), 64),
        "software_version": _bounded_source_presentation_text(
            log.get("ec_lab_version"), 64
        ),
        "reference_electrode": reference,
        "voltage_capabilities": {
            "capabilities": capabilities,
            "voltage_roles": roles,
            "reference_electrode": reference,
            "voltage_v_origin": origin,
            "voltage_v_derived": bool(voltage.get("voltage_v_derived")),
        },
        "voltage_v_origin": origin,
        "voltage_v_derived": bool(voltage.get("voltage_v_derived")),
    }


def parse_timeseries(
    path: str | Path,
    *,
    read_mode: str = "safe",
    staged_from: tuple[str | Path, "SourceFingerprint"] | None = None,
) -> pd.DataFrame:
    """Parse canonically and retain only identity-stable adapter rejections.

    ``staged_from`` names the original source and its fingerprint when
    ``path`` is a local staging copy of it (Spec 128). The rejection memory
    then belongs to the original, and an error names the original file.
    """
    from . import source_readability

    mode = normalize_mpr_read_mode(read_mode)
    before = source_readability.file_identity(path) if staged_from is None else None
    try:
        frame = _parse_source_timeseries(path, read_mode=mode) if mode != "safe" else _parse_source_timeseries(path)
    except SourceFormatError as exc:
        if staged_from is not None:
            original = Path(staged_from[0])
            rename_paths_in_exception(exc, [(path, original), (Path(path).parent, original.parent)])
        if mode == "safe":
            if staged_from is None:
                source_readability.remember_rejection(path, before, exc)
            else:
                source_readability.remember_staged_rejection(staged_from[0], staged_from[1], exc)
        raise
    if mode == "safe":
        if staged_from is None:
            source_readability.clear_success(path, before)
        else:
            source_readability.clear_staged_success(staged_from[0])
    return frame


def _parse_source_timeseries(path: str | Path, *, read_mode: str = "safe") -> pd.DataFrame:
    """Full parse of a supported cycling source into a normalized DataFrame.

    This is the shared dispatch point for both binary and Excel sources, but
    it deliberately does NOT enforce the canonical raw contract (Spec 040.1)
    itself: existing dispatch-mechanics tests call this function directly
    with deliberately minimal/mocked frames that are not meant to satisfy the
    full contract. Canonical validation instead runs at the full-parse /
    cache-build boundary in `cache.build` / `cache.build_write_behind`, the
    only production callers of this function.

    Dispatch is deterministic and suffix-based, through the centralized
    adapter registry. It does not
    call `recognize_source` (which additionally sniffs Excel content) —
    `neware_excel.parse_timeseries` performs that same structural check
    itself as a side effect of actually parsing, so a second check here
    would open the workbook header twice for no benefit.
    """
    source_path = Path(path)
    format_id = _DIRECT_EXTENSION_FORMAT_ID.get(extension_key(source_suffix(source_path)))
    if format_id == FORMAT_NEWARE_EXCEL:
        try:
            return neware_excel.parse_timeseries(source_path)
        except neware_excel.UnsupportedNewareExcelError:
            if maccor_records.workbook_fields(source_path) is None:
                raise
            return maccor_records.parse(source_path, workbook=True)
    if format_id == FORMAT_MACCOR_BINARY:
        format_id = _numbered_reader(source_path)
    if format_id == FORMAT_MACCOR_TEXT:
        return maccor_text.parse_timeseries(source_path)
    if format_id == FORMAT_MACCOR_BINARY:
        return maccor_binary.parse_timeseries(source_path)
    if format_id == FORMAT_NEWARE_BINARY:
        return _parse_neware_binary_timeseries(source_path)
    if format_id == FORMAT_BIOLOGIC_MPR:
        with biologic_mpr.read_mpr(source_path) as document:
            if read_mode == "permissive" and biologic_mpr.mpr_technique_id(document) != biologic_mpr.MPR_MB_TECHNIQUE_ID:
                from .biologic_mpr_exploratory import validate_metadata_envelopes
                validate_metadata_envelopes(document)
            technique_id = biologic_mpr.mpr_technique_id(document)
            if technique_id == biologic_mpr.MPR_MB_TECHNIQUE_ID:
                from .biologic_mb import map_mb_to_canonical
                frame = map_mb_to_canonical(document)
                if read_mode == "permissive":
                    frame["mpr_read_mode"] = "permissive"
                return frame
            if technique_id in {
                biologic_mpr.MPR_CP_TECHNIQUE_ID,
                biologic_mpr.MPR_OCV_TECHNIQUE_ID,
            }:
                start_time = biologic_gcpl.decode_gcpl_log(document.vmp_log).get("start_time")
                try:
                    if read_mode == "permissive" and np.any(np.diff(document.vmp_data.records["elapsed_time_s"]) < 0):
                        raise UnsupportedSourceFormatError("BioLogic CP/OCV acquisition clock decreases in recorded order")
                    frame = biologic_cp_ocv.map_curve_to_canonical(
                        document, technique_id=technique_id, acquisition_start=start_time,
                    )
                except SourceFormatError as exc:
                    if read_mode != "permissive":
                        raise
                    from .biologic_mpr_exploratory import map_measurements
                    return map_measurements(document, exc)
                frame.attrs.setdefault("biologic_gcpl", {}).setdefault("cycle_source", "verified_cp_ocv_curve")
                if read_mode == "permissive":
                    frame["mpr_read_mode"] = "permissive"
                    frame.attrs.setdefault("biologic_gcpl", {}).update(read_mode="permissive", scientific_interpretation="verified")
                return frame
            try:
                frame = biologic_gcpl.map_gcpl_to_canonical(
                    document,
                    acquisition_start=biologic_gcpl.decode_gcpl_log(document.vmp_log).get("start_time"),
                )
            except SourceFormatError as exc:
                if read_mode != "permissive":
                    raise
                from .biologic_mpr_exploratory import map_measurements
                return map_measurements(document, exc)
            if read_mode == "permissive":
                frame["mpr_read_mode"] = "permissive"
                frame.attrs.setdefault("biologic_gcpl", {}).update(read_mode="permissive", scientific_interpretation="verified")
            return frame
    raise UnsupportedSourceFormatError(
        f"Unsupported cycling source format: {source_path.suffix or '<none>'}."
    )


def _parse_neware_binary_timeseries(source_path: Path) -> pd.DataFrame:
    """Neware `.nda`/`.ndax` full parse — the only `NewareNDA.read()` call site."""

    df = NewareNDA.read(str(source_path), software_cycle_number=True, log_level="WARNING")
    keep = {src: dst for src, dst in RAW_COLUMNS.items() if src in df.columns}
    df = df.rename(columns=keep)
    # keep any aux columns (temperature etc.) under their original names
    if "timestamp" in df.columns:
        df["timestamp"] = pd.to_datetime(df["timestamp"], errors="coerce")
    if "status" in df.columns:
        df["status"] = df["status"].astype(str)
    return df


def validate_parsed_output(
    path: str | Path,
    raw: pd.DataFrame,
    cycles: pd.DataFrame,
) -> None:
    """Run source-owned independent checks after raw/cycle derivation."""

    if Path(path).suffix.casefold() == ".xlsx" and "maccor_mode" not in raw:
        neware_excel.validate_cycles(path, raw, cycles)


def _flatten(d: Any, prefix: str = "") -> dict[str, str]:
    out: dict[str, str] = {}
    if isinstance(d, dict):
        for k, v in d.items():
            out.update(_flatten(v, f"{prefix}{k}." if prefix else f"{k}."))
    elif isinstance(d, list):
        for i, v in enumerate(d):
            out.update(_flatten(v, f"{prefix}{i}."))
    else:
        key = prefix.rstrip(".")
        if d is not None and str(d).strip():
            out[key] = str(d)
    return out


class _NdaxXmlFallback(Exception):
    """The direct XML reader cannot preserve a feature of the library parser."""


def _read_ndax_metadata_flat(path: str | Path) -> dict[str, str]:
    """Read NDAX header XML directly into the flattened metadata map.

    NewareNDA currently parses each XML member with ElementTree, serializes
    the result back to XML, and parses that XML a second time with xmltodict.
    Header consumers only need the flattened leaf map, so this walks the
    ElementTree once and reproduces the keys emitted by ``_flatten``.  XML
    namespaces are deliberately delegated to NewareNDA because ElementTree
    represents namespaced tags differently from xmltodict's default output.
    """
    flat: dict[str, str] = {}

    def add_value(key: str, value: object) -> None:
        text = str(value)
        if text.strip():
            # _flatten preserves the value returned by xmltodict; only the
            # emptiness check is whitespace-aware.
            flat[key] = text

    def visit(element: ET.Element, prefix: str) -> None:
        if "{" in element.tag:
            raise _NdaxXmlFallback

        children = list(element)
        has_attributes = bool(element.attrib)
        for key, value in element.attrib.items():
            add_value(f"{prefix}{key}", value)

        text = element.text or ""
        if text.strip():
            text_key = f"{prefix}#text" if has_attributes or children else prefix.rstrip(".")
            add_value(text_key, text)

        counts = Counter(child.tag for child in children)
        seen: Counter[str] = Counter()
        for child in children:
            suffix = ""
            if counts[child.tag] > 1:
                suffix = f".{seen[child.tag]}"
                seen[child.tag] += 1
            visit(child, f"{prefix}{child.tag}{suffix}.")

    # Spec 130 B: the tail fetch brings the end record and central directory;
    # one prefetch brings every XML member, so a typical header is 2 requests.
    with range_reads.open_read_through(path) as source, zipfile.ZipFile(source) as archive:
        source.prefetch(range_reads.zip_member_extents(
            archive, [name for name in archive.namelist() if name.endswith(".xml")]))
        for xml_file in archive.namelist():
            if not xml_file.endswith(".xml"):
                continue
            document_root = ET.fromstring(archive.read(xml_file).decode(errors="ignore"))
            if "{" in document_root.tag:
                raise _NdaxXmlFallback
            root = document_root.find("config")
            if root is None:
                raise ValueError(f"missing config element in {xml_file}")
            name = xml_file.split("/")[-1].split(".")[0]
            visit(root, f"{name}.")
    return flat


def _read_neware_binary_header_flat(path: Path) -> dict[str, str]:
    """Flattened header for `.nda`/`.ndax`, preferring the direct XML fast path.

    `.ndax` tries the direct-XML flattener first and falls back to
    `NewareNDA.read_metadata` only when that reader hits a feature it
    cannot preserve (`_NdaxXmlFallback`); `.nda` has no XML fast path and
    always uses the library reader. Any other exception propagates to the
    caller's broad `except Exception` in `read_header_metadata` unchanged.
    """

    if path.suffix.casefold() == ".ndax":
        try:
            return _read_ndax_metadata_flat(path)
        except _NdaxXmlFallback:
            pass
    return _flatten(NewareNDA.read_metadata(str(path)))


def _metadata_only_biologic_header(
    document: biologic_mpr.MprDocument,
    *,
    technique_id: int,
) -> dict[str, Any]:
    """Normalize a verified non-cycling BioLogic layout without cycle claims."""

    technique = {
        biologic_mpr.MPR_CP_TECHNIQUE_ID: "CP",
        biologic_mpr.MPR_OCV_TECHNIQUE_ID: "OCV",
        biologic_mpr.MPR_MB_TECHNIQUE_ID: "MB",
    }[technique_id]
    layout = next(
        profile.name
        for profile in biologic_mpr.MPR_TECHNIQUE_LAYOUT_PROFILES
        if technique_id in profile.technique_ids
    )
    is_mb = technique == "MB"
    cp_electrodes = technique == "CP" and 185 in document.vmp_data.resolved_base_id_set
    voltage_metadata = (biologic_cp_ocv.electrode_voltage_capabilities() if cp_electrodes
                        else canonical_cycling.voltage_capabilities(voltage_origin="measured"))
    log = ({"absolute_timestamps": False} if is_mb else biologic_gcpl.decode_gcpl_log(document.vmp_log))
    from .biologic_mb import NOTICE as mb_notice
    warning = mb_notice if is_mb else (
        "BioLogic OCV provides a voltage-time curve and is not counted as a cycling test."
        if technique == "OCV"
        else "BioLogic CP provides voltage/current data; complete cycles are inferred only "
        "when positive and negative current phases alternate."
    )
    data = document.vmp_data
    data_header = {
        "n_datapoints": data.n_datapoints,
        "n_columns": data.n_columns,
        "column_ids": list(data.column_ids),
        "resolved_base_ids": list(data.resolved_base_ids),
        "record_offset": data.record_offset,
        "record_stride": data.record_stride,
        "record_itemsize": data.record_itemsize,
        "field_offsets": dict(data.field_offsets),
        "ignored_known_column_ids": list(data.ignored_known_column_ids),
        "opaque_trailing_column_ids": list(data.opaque_trailing_column_ids),
        "opaque_trailing_base_ids": list(data.opaque_trailing_base_ids),
    }
    modules = [
        {
            "short_name": module.short_name,
            "long_name": module.long_name,
            "version": module.version,
            "old_version": module.old_version,
            "length": module.length,
            "date": module.date_text,
        }
        for module in document.modules
    ]
    capabilities = {
        "cycling_rows": True,
        "canonical_cycling": True,
        "canonical_cycling_pending": False,
        "canonical_cycling_verified": True,
        "metadata_only": False,
        "cycle_identity_source": "mb_half_cycle_pairs" if is_mb else "curve_only" if technique == "OCV" else "current_sign_alternation",
        "absolute_timestamps": bool(log.get("absolute_timestamps")),
        "measurement_voltage_available": (6 if is_mb else 174) in data.resolved_base_id_set,
        "curve_data": True,
        "complete_cycles_inferred": technique == "CP",
    }
    channel_number = log.get("channel_number")
    device_parts: list[str] = []
    for field, label in (
        ("host", "host"),
        ("address", "address"),
        ("device_serial", "device"),
        ("channel_serial", "channel serial"),
    ):
        if log.get(field) is not None:
            device_parts.append(f"{label} {log[field]}")
    return {
        "source_format": FORMAT_BIOLOGIC_MPR,
        "technique": technique,
        "raw": {
            **({canonical_cycling.VOLTAGE_CAPABILITIES_METADATA_KEY: voltage_metadata} if cp_electrodes else {}),
            "modules": modules,
            "settings": {
                "technique_id": technique_id,
                "technique": technique,
                "technique_family": technique,
                "layout_profile": layout,
                "settings_decoded": False,
            },
            "log": log,
            "data": data_header,
            "capabilities": capabilities,
            "protocol_warnings": [warning],
        },
        "start_time": log.get("start_time"),
        "absolute_timestamps": bool(log.get("absolute_timestamps")),
        "timestamp_timezone": log.get("timestamp_timezone"),
        "channel": None if channel_number is None else str(channel_number + 1),
        "channel_number": channel_number,
        "device_info": "; ".join(device_parts) or None,
        "software_version": log.get("ec_lab_version"),
        "software": {
            key: log.get(key)
            for key in (
                "ec_lab_version",
                "server_version",
                "interpreter_version",
            )
            if log.get(key) is not None
        },
        "active_mass_mg": None,
        "nominal_capacity_mah": None,
        "electrode_area_cm2": None,
        "protocol_warnings": [warning],
        "capabilities": capabilities,
        "voltage_capabilities": voltage_metadata,
    }


def read_header_metadata(
    path: str | Path,
    *,
    fast_excel_hint: bool = False,
) -> dict:
    """Cheap header/metadata extraction (no full parse).

    Returns the normalized source metadata contract.  Neware sources retain
    the historical flattened ``raw`` map; direct BioLogic MPR metadata carries
    bounded decoded ``settings``, ``log``, and data-header objects in ``raw``.

    The complete raw header stays server-side. Import routes expose only a
    bounded scalar preview, while registration persists this raw document in
    ``SourceFile.header_meta``.
    """
    path = Path(path)
    suffix = source_suffix(path)
    format_id = _DIRECT_EXTENSION_FORMAT_ID.get(extension_key(suffix))
    mpr_layout_verified = False
    try:
        if format_id == FORMAT_MACCOR_BINARY:
            format_id = _numbered_reader(path)
        if format_id == FORMAT_MACCOR_BINARY:
            return maccor_binary.read_header_metadata(path)
        if format_id == FORMAT_MACCOR_TEXT:
            return maccor_text.read_header_metadata(path)
        if format_id == FORMAT_BIOLOGIC_MPR:
            with biologic_mpr.read_mpr_header(path) as document:
                mpr_layout_verified = True
                technique_id = biologic_mpr.mpr_technique_id(document)
                if technique_id in {
                    biologic_mpr.MPR_CP_TECHNIQUE_ID,
                    biologic_mpr.MPR_OCV_TECHNIQUE_ID,
                    biologic_mpr.MPR_MB_TECHNIQUE_ID,
                }:
                    return _metadata_only_biologic_header(
                        document,
                        technique_id=technique_id,
                    )
                return biologic_gcpl.read_gcpl_header_metadata(document)
        if format_id == FORMAT_NEWARE_EXCEL:
            try:
                meta = (neware_excel.read_metadata_fast(path) if fast_excel_hint
                        else neware_excel.read_metadata(path))
            except neware_excel.UnsupportedNewareExcelError:
                fields = maccor_records.workbook_fields(path, include_statistics=True)
                if fields is None:
                    raise
                return maccor_records.metadata(fields, workbook=True)
            flat = _flatten(meta)
        elif format_id == FORMAT_NEWARE_BINARY:
            flat = _read_neware_binary_header_flat(path)
        else:
            raise UnsupportedSourceFormatError(
                f"Unsupported cycling source format: {path.suffix or '<none>'}."
            )
    except SourceFormatError as exc:
        # Unrelated text and numbered files are common in discovery roots.
        if format_id in {FORMAT_MACCOR_TEXT, FORMAT_MACCOR_BINARY} and isinstance(exc, UnsupportedSourceFormatError):
            logger.debug("unrecognized Maccor header for %s: %s", path, exc)
        else:
            logger.warning("metadata read failed for %s: %s", path, exc)
        from .source_error_messages import source_error_message

        error_kind = source_rejection_kind(exc)
        error_message = source_error_message(path, exc)
        result = {
            "raw": {},
            "error": str(exc),
            "error_kind": error_kind,
            "error_message": error_message,
            # Spec 131 D: the file's own bytes failed, not its access.
            "error_damaged": source_format_damage(exc),
        }
        if suffix == ".mpr":
            result["source_format"] = FORMAT_BIOLOGIC_MPR
            if not mpr_layout_verified and error_kind:
                # Both reading modes require the same binary container and layout.
                result["permissive_error"] = error_message
                if isinstance(exc, biologic_mpr.UnsupportedMprTechnique):
                    result["technique"] = exc.technique_name
        return result
    except Exception as exc:
        if suffix == ".mpr":
            # An unexpected adapter defect is not a user/source rejection and
            # must remain visible to the caller and test harness.
            logger.exception("unexpected BioLogic metadata failure for %s", path)
            raise
        logger.warning("metadata read failed for %s: %s", path, exc)
        return {
            "raw": {},
            "source_format": None,
            "error": str(exc),
            "error_kind": None,
            "error_message": str(exc),
            "error_damaged": source_format_damage(exc),
        }

    result: dict[str, Any] = {"raw": flat}

    def find(*needles: str) -> str | None:
        for key, val in flat.items():
            low = key.lower()
            if any(low.endswith(n) or low == n for n in needles):
                return val
        return None

    def find_path(*parts: str) -> str | None:
        for wanted in parts:
            wanted_low = wanted.lower()
            for key, val in flat.items():
                if wanted_low in key.lower():
                    return val
        return None

    def find_suffix(suffix: str) -> str | None:
        suffix_low = suffix.lower()
        for key, val in flat.items():
            if key.lower().endswith(suffix_low):
                return val
        return None

    def find_all_suffix(suffix: str) -> list[str]:
        suffix_low = suffix.lower()
        return [val for key, val in flat.items() if key.lower().endswith(suffix_low)]

    def as_float(value: str | None) -> float | None:
        if value is None:
            return None
        match = re.search(r"[-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?", str(value))
        if not match:
            return None
        try:
            return float(match.group(0))
        except ValueError:
            return None

    def scaled(value: str | None, factor: float) -> float | None:
        number = as_float(value)
        return None if number is None else number / factor

    def scaled_values(values: list[str], factor: float) -> list[float]:
        out: list[float] = []
        for value in values:
            scaled_value = scaled(value, factor)
            if scaled_value is not None:
                out.append(scaled_value)
        return out

    result["barcode"] = find("barcode") or find_path("barcode")
    result["remarks"] = find_path("head_info.remark.value") or find("remarks", "remark")
    result["nda_version"] = None if format_id == FORMAT_NEWARE_EXCEL else find("nda_version", "bts_version", "version")
    result["start_time"] = (
        find("starttime", "start_time", "startime")
        or find_path("starttime", "start_time", "startime")
    )
    result["start_step_id"] = find_suffix("head_info.start_step.value")
    result["part_number"] = find_suffix("head_info.pn.value")
    result["builder"] = find_suffix("head_info.creator.value")
    dev = find("devtype", "device", "devicetype")
    dev_id = find("devid", "deviceid")
    unit = find("unitid")
    chl = find("chlid", "channel", "chl")
    result["device_info"] = " ".join(x for x in (dev, dev_id and f"#{dev_id}") if x) or None
    result["channel"] = "-".join(x for x in (unit, chl) if x) or None
    mass = as_float(find("active_mass_mg", "activemass"))
    if mass is None:
        mass = scaled(find_suffix("head_info.scq.value"), 1000.0)
    result["active_mass_mg"] = mass
    result["active_material_mg"] = mass
    result["nominal_capacity_mah"] = scaled(find_suffix("head_info.multcap.value"), 3600.0)
    uppers = scaled_values(find_all_suffix("protect.main.volt.upper.value"), 10000.0)
    lowers = scaled_values(find_all_suffix("protect.main.volt.lower.value"), 10000.0)
    result["protection_voltage_upper_v"] = uppers[0] if uppers else None
    result["protection_voltage_lower_v"] = lowers[0] if lowers else None
    # Compatibility aliases for existing imports/API consumers. These values
    # are protection limits, not the operational charge/discharge cutoffs.
    result["voltage_upper_v"] = result["protection_voltage_upper_v"]
    result["voltage_lower_v"] = result["protection_voltage_lower_v"]
    from .protocol import reconstruct_protocol

    protocol = reconstruct_protocol(flat, result["nominal_capacity_mah"])
    charge_cutoffs = protocol["summary"]["charge_cutoffs"]
    discharge_cutoffs = protocol["summary"]["discharge_cutoffs"]
    result["charge_cutoff_v"] = charge_cutoffs[0]["voltage_v"] if charge_cutoffs else None
    result["discharge_cutoff_v"] = discharge_cutoffs[0]["voltage_v"] if discharge_cutoffs else None
    record_times = scaled_values(find_all_suffix("record.main.time.value"), 1000.0)
    result["record_interval_s"] = record_times[0] if record_times else None
    if format_id == FORMAT_NEWARE_EXCEL:
        result["source_format"] = "Neware Excel"
        result["capabilities"] = {
            key.removeprefix("Excel.Capabilities.").removesuffix(".Value"): value.casefold() == "true"
            for key, value in flat.items()
            if key.startswith("Excel.Capabilities.") and key.endswith(".Value")
        }
        result["protocol_warnings"] = list(protocol["warnings"])
    # Spec 040.4: bounded, format-neutral voltage-role capability (distinct
    # from the Excel-only `Excel.Capabilities.*` block above, which predates
    # this and covers unrelated header features). Legacy Neware adapters use
    # the two-electrode default here; the direct BioLogic MPR path returns its
    # verified roles from `biologic_gcpl` before reaching this facade.
    result["voltage_capabilities"] = canonical_cycling.voltage_capabilities()
    return result
