"""Library discovery for the MCP tools (Spec 126.6).

Cell facts and filters, folder browsing, protocol structure and whole-analysis
reads. Everything here is read-only and never returns source paths, file hashes,
raw headers, cell notes, user metadata entries, barcodes, remarks, device
information or channels (Spec 126 D2): facts are built from an explicit
allow-list of columns and keys, not by filtering a larger record.
"""

from __future__ import annotations

import copy
import json
import logging
import threading
from collections import OrderedDict
from datetime import datetime, time, timedelta
from typing import Any

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, literal_column, select
from sqlalchemy.orm import Session

from ..config import CALC_VERSION
from ..models import (
    Analysis,
    Cell,
    CellMetadata,
    CellTag,
    Folder,
    FolderCell,
    FolderReplicateGroup,
    ReplicateGroup,
    ReplicateGroupCell,
    SourceFile,
    Tag,
    Test,
    TestFile,
)
from . import database_maintenance, mcp_access, mcp_cycles, sample_folders
from .mcp_cycles import ToolInputError, _Strict

logger = logging.getLogger(__name__)

MAX_PROTOCOL_CANDIDATES = 500
MAX_PROTOCOL_STEPS = 300
PROTOCOL_MEMO_SIZE = 200
MAX_FOLDER_LIST = 200
MAX_STORED_JSON_CHARS = 20000
_ID_CHUNK = 400

# Everything the summary needs from CellMetadata; user entries stay private.
_FACT_METADATA_KEYS = (
    "override.active_mass_mg",
    "override.nominal_capacity_mah",
    "override.electrode_area_cm2",
    "override.active_material_name",
    "override.active_material_specific_capacity_mah_g",
    "active_material_mg",
    "active_mass_mg",
    "nominal_capacity_mah",
    "nominal_capacity",
    "electrode_area_cm2",
)


def page(limit: int, offset: int, total: int) -> dict:
    following = offset + limit
    return {"total": total, "limit": limit, "offset": offset, "next_offset": following if following < total else None}


def escape_like(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def plot_family(plot: dict) -> str:
    return "rate_capability" if plot.get("tab") == "crate" else str(plot.get("tab") or "cycles")


def _chunks(values: list[int]):
    for start in range(0, len(values), _ID_CHUNK):
        yield values[start : start + _ID_CHUNK]


# --------------------------------------------------------------------- filters


class NumberRange(_Strict):
    min: float | None = None
    max: float | None = None


class DateRange(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    from_: str | None = Field(None, alias="from", description="ISO date or date-time, inclusive.")
    to: str | None = Field(None, description="ISO date or date-time; a plain date includes that whole day.")


class SampleFilters(_Strict):
    """Facts a cell must have; every given filter must hold (AND)."""

    active_material: str | None = Field(
        None, max_length=100, description="Case-insensitive part of the active-material name."
    )
    active_mass_mg: NumberRange | None = None
    nominal_capacity_mah: NumberRange | None = None
    electrode_area_cm2: NumberRange | None = None
    cycle_count: NumberRange | None = Field(None, description="Cycles in the parsed source summaries.")
    source_format: str | None = Field(None, max_length=20, description="For example nda, ndax, xlsx, mpr, txt.")
    system: str | None = Field(None, max_length=20, description="neware, biologic or maccor.")
    technique: str | None = Field(None, max_length=64, description="Case-insensitive part of the technique name.")
    started: DateRange | None = Field(None, description="Start date of the first source file.")
    updated: DateRange | None = Field(None, description="When the cell's data last changed.")
    cycling_status: str | None = Field(None, max_length=20)
    tags: list[str] | None = Field(None, max_length=20, description="Every listed tag must be on the cell.")
    folder_id: int | None = Field(None, ge=1, description="Cells filed directly in this folder.")
    replicate_group_id: int | None = Field(None, ge=1)
    same_protocol_as_cell: int | None = Field(
        None, ge=1, description="Cells whose last source has the same protocol as this cell's."
    )


def _parse_when(text: str | None) -> datetime | None:
    """Lenient timestamp parsing; None when the text is not a recognisable date."""
    if not text:
        return None
    clean = str(text).strip().replace("/", "-").replace("Z", "")
    if "T" not in clean and " " in clean:
        clean = clean.replace(" ", "T", 1)
    try:
        parsed = datetime.fromisoformat(clean)
    except ValueError:
        return None
    return parsed.replace(tzinfo=None) if parsed.tzinfo else parsed


def _filter_bound(text: str | None, *, upper: bool, label: str) -> datetime | None:
    if text is None:
        return None
    parsed = _parse_when(text)
    if parsed is None:
        raise ToolInputError(f"{label}: '{text}' is not an ISO date (for example 2026-03-01).")
    date_only = len(text.strip()) <= 10
    if upper and date_only:
        return datetime.combine(parsed.date() + timedelta(days=1), time.min)  # exclusive
    return parsed


def _in_range(value: float | None, bounds: NumberRange | None) -> bool:
    if bounds is None:
        return True
    if value is None:
        return False
    if bounds.min is not None and value < bounds.min:
        return False
    return bounds.max is None or value <= bounds.max


def _system(extension: str, parser_version: str | None) -> str:
    from .source_extensions import MACCOR_CHANNEL_FORMAT, extension_key

    return (
        "biologic" if extension == "mpr"
        else "maccor" if (extension_key("." + extension) in {MACCOR_CHANNEL_FORMAT, ".txt", ".csv"}
                          or str(parser_version or "").startswith("mx:"))
        else "neware" if extension in {"nda", "ndax", "xlsx"}
        else "other"
    )


def _technique_label(raw: Any) -> str | None:
    if not isinstance(raw, (str, int, float)):
        return None
    label = str(raw).strip()[:64]
    if label.startswith(("{", "[")):
        try:
            decoded = json.loads(label)
        except (TypeError, ValueError):
            return None
        if not isinstance(decoded, dict):
            return None
        label = str(
            decoded.get("technique") or decoded.get("technique_family") or decoded.get("name") or decoded.get("type") or ""
        ).strip()[:64]
    return label or None


# ----------------------------------------------------------------- cell facts


def cell_facts(db: Session, cell_ids: list[int]) -> dict[int, dict]:
    """Scientific facts and per-source summaries for ``cell_ids`` in a few queries.

    Source rows carry only scalar columns, and no path. The technique name is
    read by source id in a second query whose expression is spelled exactly as
    migration 0009 indexes it, so SQLite answers it from that covering index
    and never parses the large header document (Spec 138.4 M1).
    """
    from ..routers import library

    facts: dict[int, dict] = {
        cell_id: {"sources": [], "metadata": {}, "tags": []} for cell_id in cell_ids
    }
    by_source: dict[int, list[dict]] = {}
    for chunk in _chunks(cell_ids):
        rows = db.execute(
            select(
                Test.cell_id,
                TestFile.position,
                SourceFile.id,
                SourceFile.filename,
                SourceFile.ext,
                SourceFile.parser_version,
                SourceFile.start_time,
                SourceFile.cycle_count,
                SourceFile.row_count,
                SourceFile.parse_status,
                SourceFile.location_status,
                SourceFile.active_mass_mg,
                SourceFile.nominal_capacity_mah,
            )
            .join(TestFile, TestFile.test_id == Test.id)
            .join(SourceFile, SourceFile.id == TestFile.file_id)
            .where(Test.cell_id.in_(chunk))
            .order_by(Test.cell_id, TestFile.position, TestFile.id)
        )
        for row in rows:
            extension = str(row.ext or "").casefold().lstrip(".")
            source = {
                    "source_id": row.id,
                    "filename": row.filename,
                    "format": extension,
                    "system": _system(extension, row.parser_version),
                    "technique": None,
                    "start_time": row.start_time,
                    "cycle_count": row.cycle_count,
                    "record_count": row.row_count,
                    "parse_status": row.parse_status,
                    "file_status": row.location_status,
                    "_mass": row.active_mass_mg,
                    "_nominal": row.nominal_capacity_mah,
            }
            facts[int(row.cell_id)]["sources"].append(source)
            by_source.setdefault(int(row.id), []).append(source)
        for entry in db.execute(
            select(CellMetadata.cell_id, CellMetadata.key, CellMetadata.value).where(
                CellMetadata.cell_id.in_(chunk), CellMetadata.key.in_(_FACT_METADATA_KEYS)
            )
        ):
            facts[int(entry.cell_id)]["metadata"][entry.key] = entry.value
        for tag in db.execute(
            select(CellTag.cell_id, Tag.name).join(Tag, Tag.id == CellTag.tag_id).where(CellTag.cell_id.in_(chunk))
        ):
            facts[int(tag.cell_id)]["tags"].append(tag.name)
    technique = literal_column(database_maintenance.picker_technique_sql(f"{SourceFile.__tablename__}.header_meta"))
    for chunk in _chunks(list(by_source)):
        for source_id, raw in db.execute(select(SourceFile.id, technique).where(SourceFile.id.in_(chunk))):
            label = _technique_label(raw)
            for source in by_source[int(source_id)]:
                source["technique"] = label
    for info in facts.values():
        sources = info["sources"]
        source_mass = next((v for s in sources if (v := library._positive_float(s["_mass"])) is not None), None)
        source_nominal = next((v for s in sources if (v := library._positive_float(s["_nominal"])) is not None), None)
        scientific = library._scientific_metadata_values(info["metadata"], source_mass, source_nominal)
        meta = info["metadata"]
        counts = [s["cycle_count"] for s in sources if s["parse_status"] == "parsed" and s["cycle_count"] is not None]
        first_start = sources[0]["start_time"] if sources else None
        parsed_start = _parse_when(first_start)
        info["facts"] = {
            "active_mass_mg": scientific["active_mass_mg"]["effective_value"],
            "nominal_capacity_mah": scientific["nominal_capacity_mah"]["effective_value"],
            "electrode_area_cm2": scientific["electrode_area_cm2"]["effective_value"],
            "active_material": (meta.get("override.active_material_name") or None),
            "active_material_specific_capacity_mah_g": library._positive_float(
                meta.get("override.active_material_specific_capacity_mah_g")
            ),
            "started": parsed_start.date().isoformat() if parsed_start else None,
            "systems": list(dict.fromkeys(s["system"] for s in sources)),
            "source_formats": list(dict.fromkeys(s["format"] for s in sources if s["format"])),
            "techniques": list(dict.fromkeys(s["technique"] for s in sources if s["technique"])),
            "cycle_count": sum(counts) if counts else None,
            "_started": parsed_start,
        }
        info["tags"] = sorted(info["tags"])
        for source in sources:
            source.pop("_mass"), source.pop("_nominal")
    return facts


def load_cells(db: Session, cell_ids) -> dict[int, Cell]:
    """Cells with their source chain and metadata in three statements, however many (Spec 138.4 M2).

    Purely a loading strategy: the session's identity map then answers each
    ``db.get`` and relationship walk the callers already make, so every result
    is the one the per-row loads gave.
    """
    from sqlalchemy.orm import selectinload

    wanted = sorted({int(cell_id) for cell_id in cell_ids})
    cells: dict[int, Cell] = {}
    for chunk in _chunks(wanted):
        for cell in db.scalars(
            select(Cell)
            .where(Cell.id.in_(chunk))
            .options(
                selectinload(Cell.tests).selectinload(Test.file_links).joinedload(TestFile.file),
                selectinload(Cell.metadata_entries),
            )
        ):
            cells[cell.id] = cell
    return cells


def public_facts(info: dict) -> dict:
    return {key: value for key, value in info["facts"].items() if not key.startswith("_")}


def _matches_facts(info: dict, filters: SampleFilters, started: tuple) -> bool:
    facts = info["facts"]
    if not (
        _in_range(facts["active_mass_mg"], filters.active_mass_mg)
        and _in_range(facts["nominal_capacity_mah"], filters.nominal_capacity_mah)
        and _in_range(facts["electrode_area_cm2"], filters.electrode_area_cm2)
        and _in_range(facts["cycle_count"], filters.cycle_count)
    ):
        return False
    if filters.active_material and filters.active_material.strip().lower() not in (facts["active_material"] or "").lower():
        return False
    if filters.source_format and filters.source_format.strip().lower().lstrip(".") not in facts["source_formats"]:
        return False
    if filters.system and filters.system.strip().lower() not in facts["systems"]:
        return False
    if filters.technique:
        needle = filters.technique.strip().lower()
        if not any(needle in value.lower() for value in facts["techniques"]):
            return False
    if filters.started is not None:
        lower, upper = started
        when = facts["_started"]
        if when is None:  # an unparsable start time never matches a date filter
            return False
        if lower is not None and when < lower:
            return False
        if upper is not None and when >= upper:
            return False
    return True


def find_cell_ids(
    db: Session, query: str | None, include_archived: bool, filters: SampleFilters | None
) -> tuple[list[tuple[int, str]], dict[int, dict]]:
    """``[(cell_id, name)]`` sorted by name, plus the facts loaded for them.

    Name, status, tag, folder, group and update filters run in SQL; the fact
    filters run over the survivors; protocol matching runs last and is limited.
    """
    needle = (query or "").strip().lower()
    statement = select(Cell.id, Cell.name)
    if not include_archived:
        statement = statement.where(Cell.archived.is_(False))
    if needle:
        statement = statement.where(func.lower(Cell.name).like(f"%{escape_like(needle)}%", escape="\\"))
    loaded: dict[int, dict] = {}
    if filters is not None:
        if filters.cycling_status:
            statement = statement.where(Cell.cycling_status == filters.cycling_status.strip())
        if filters.folder_id is not None:
            statement = statement.where(
                Cell.id.in_(select(FolderCell.cell_id).where(FolderCell.folder_id == filters.folder_id))
            )
        if filters.replicate_group_id is not None:
            statement = statement.where(
                Cell.id.in_(
                    select(ReplicateGroupCell.cell_id).where(
                        ReplicateGroupCell.group_id == filters.replicate_group_id
                    )
                )
            )
        for tag in dict.fromkeys(t.strip().lower() for t in (filters.tags or []) if t.strip()):
            statement = statement.where(
                Cell.id.in_(
                    select(CellTag.cell_id).join(Tag, Tag.id == CellTag.tag_id).where(func.lower(Tag.name) == tag)
                )
            )
        if filters.updated is not None:
            lower = _filter_bound(filters.updated.from_, upper=False, label="updated.from")
            upper = _filter_bound(filters.updated.to, upper=True, label="updated.to")
            statement = statement.where(Cell.last_data_update_at.is_not(None))
            if lower is not None:
                statement = statement.where(Cell.last_data_update_at >= lower)
            if upper is not None:
                inclusive = len((filters.updated.to or "").strip()) > 10
                statement = statement.where(
                    Cell.last_data_update_at <= upper if inclusive else Cell.last_data_update_at < upper
                )
    rows = [(int(cid), name) for cid, name in db.execute(statement)]
    if filters is not None:
        fact_filters = any(
            getattr(filters, key) is not None
            for key in (
                "active_material", "active_mass_mg", "nominal_capacity_mah", "electrode_area_cm2",
                "cycle_count", "source_format", "system", "technique", "started",
            )
        )
        if fact_filters:
            started = (
                _filter_bound(filters.started.from_, upper=False, label="started.from"),
                _filter_bound(filters.started.to, upper=True, label="started.to"),
            ) if filters.started is not None else (None, None)
            if filters.started is not None and filters.started.to and len(filters.started.to.strip()) > 10:
                # a time of day is an inclusive instant; make the bound exclusive by a microsecond
                started = (started[0], started[1] + timedelta(microseconds=1))
            loaded = cell_facts(db, [cid for cid, _ in rows])
            rows = [(cid, name) for cid, name in rows if _matches_facts(loaded[cid], filters, started)]
        if filters.same_protocol_as_cell is not None:
            rows = _same_protocol(db, rows, filters.same_protocol_as_cell)
    rows.sort(key=lambda item: (item[1].lower(), item[0]))
    return rows, loaded


# -------------------------------------------------------------------- protocol


class _ProtocolMemo:
    """Bounded in-memory memo keyed by (source id, checksum, CALC_VERSION, nominal)."""

    def __init__(self, size: int):
        self.size = size
        self._data: OrderedDict[tuple, dict] = OrderedDict()
        self._lock = threading.Lock()
        self.hits = 0

    def get(self, key: tuple) -> dict | None:
        with self._lock:
            value = self._data.get(key)
            if value is not None:
                self._data.move_to_end(key)
                self.hits += 1
            return value

    def put(self, key: tuple, value: dict) -> None:
        with self._lock:
            self._data[key] = value
            self._data.move_to_end(key)
            while len(self._data) > self.size:
                self._data.popitem(last=False)

    def clear(self) -> None:
        with self._lock:
            self._data.clear()
            self.hits = 0


PROTOCOL_MEMO = _ProtocolMemo(PROTOCOL_MEMO_SIZE)

_STEP_KEYS = (
    "type", "direction", "current_ma", "c_rate", "target_voltage_v", "stop_voltage_v", "stop_current_ma",
    "stop_c_rate", "time_limit_s", "record_interval_s", "protection_upper_v", "protection_lower_v",
    "loop_start_step", "loop_count", "summary",
)


def _public_step(step: dict) -> dict:
    out: dict[str, Any] = {"index": step.get("number")}
    for key in _STEP_KEYS:
        if key in step:
            out[key] = step[key]
    conditions = [
        {
            "expression": str(item.get("expression") or "")[:200],
            "name": (str(item["name"])[:80] if item.get("name") else None),
            "value": item.get("value"),
            "jump_step": item.get("jump_step"),
        }
        for item in (step.get("conditions") or [])
        if isinstance(item, dict)
    ]
    if conditions:
        out["conditions"] = conditions
    return out


def _json_safe(value: Any) -> Any:
    return json.loads(json.dumps(value, default=str))


def _public_protocol(protocol: dict) -> dict:
    from .protocol import protocol_signature_candidates

    steps = [step for step in (protocol.get("steps") or []) if isinstance(step, dict)]
    shown = steps[:MAX_PROTOCOL_STEPS]
    groups = _json_safe(protocol.get("groups") or [])
    public: dict[str, Any] = {
        "signature": protocol.get("signature"),
        "n_steps": protocol.get("n_steps", len(steps)),
        "n_executable_steps": protocol.get("n_executable_steps"),
        "nominal_capacity_mah": protocol.get("nominal_capacity_mah"),
        "steps": [_public_step(step) for step in shown],
        "groups": groups if len(json.dumps(groups)) <= MAX_STORED_JSON_CHARS else [],
        "summary": _json_safe(protocol.get("summary") or {}),
        "warnings": [str(w)[:300] for w in (protocol.get("warnings") or [])][:20],
        "capabilities": _json_safe(protocol.get("capabilities") or {}),
    }
    notes = []
    if len(steps) > len(shown):
        notes.append(f"Showing the first {MAX_PROTOCOL_STEPS} of {len(steps)} steps.")
    if groups and not public["groups"]:
        notes.append("The step groups are too large to list.")
    if notes:
        public["note"] = " ".join(notes)
    return {"public": public, "candidates": protocol_signature_candidates(protocol)}


def source_protocol(db: Session, source_id: int, nominal_capacity_mah: float | None) -> dict:
    """``{"public": ..., "candidates": [...]}`` for one source, memoised."""
    from .protocol import reconstruct_declared_protocol

    source = db.get(SourceFile, source_id)
    if source is None:
        raise ToolInputError("That source file no longer exists.")
    key = (source.id, source.hash, CALC_VERSION, nominal_capacity_mah)
    cached = PROTOCOL_MEMO.get(key)
    if cached is not None:
        return cached
    try:
        value = _public_protocol(reconstruct_declared_protocol(source.header_meta, nominal_capacity_mah))
    except Exception:
        logger.exception("MCP protocol reconstruction failed")
        raise ToolInputError("The protocol of this source could not be read.") from None
    PROTOCOL_MEMO.put(key, value)
    return value


def _last_source_id(info: dict) -> int | None:
    return info["sources"][-1]["source_id"] if info["sources"] else None


def _same_protocol(db: Session, rows: list[tuple[int, str]], target_cell_id: int) -> list[tuple[int, str]]:
    target = db.get(Cell, target_cell_id)
    if target is None:
        raise ToolInputError(f"No cell with ID {target_cell_id}.")
    access = mcp_access.current()
    in_scope = sum(1 for cid, _ in rows if access.cell_ok(cid))
    if in_scope > MAX_PROTOCOL_CANDIDATES:
        raise ToolInputError(
            f"same_protocol_as_cell compares at most {MAX_PROTOCOL_CANDIDATES} cells but "
            f"{in_scope} match the other filters; add filters or a name part to narrow them first."
        )
    ids = [target_cell_id] + [cid for cid, _ in rows if cid != target_cell_id]
    infos = cell_facts(db, ids)
    wanted = _protocol_for(db, infos[target_cell_id])
    if wanted is None:
        raise ToolInputError(f"Cell {target_cell_id} has no source whose protocol can be read.")
    from .protocol import protocol_signature_matches

    kept = []
    for cid, name in rows:
        mine = _protocol_for(db, infos[cid])
        if mine is None:
            continue
        probe = {"signature": mine["candidates"][0] if mine["candidates"] else None,
                 "legacy_signatures": mine["candidates"][1:]}
        if any(protocol_signature_matches(probe, signature) for signature in wanted["candidates"]):
            kept.append((cid, name))
    return kept


def _protocol_for(db: Session, info: dict) -> dict | None:
    source_id = _last_source_id(info)
    if source_id is None:
        return None
    nominal = info["facts"]["nominal_capacity_mah"]
    try:
        return source_protocol(db, source_id, nominal)
    except ToolInputError:
        return None


class GetProtocolInput(_Strict):
    cell_id: int = Field(ge=1)
    source_position: int | None = Field(None, ge=1, description="1-based source position; default the last source.")


def _get_protocol(db: Session, args: GetProtocolInput) -> dict:
    cell = db.get(Cell, args.cell_id)
    if cell is None:
        raise ToolInputError(f"No cell with ID {args.cell_id}.")
    info = cell_facts(db, [cell.id])[cell.id]
    sources = info["sources"]
    if not sources:
        raise ToolInputError(f"Cell {args.cell_id} has no source files.")
    position = args.source_position or len(sources)
    if position > len(sources):
        raise ToolInputError(f"Cell {args.cell_id} has {len(sources)} source(s); there is no source {position}.")
    chosen = sources[position - 1]
    protocol = source_protocol(db, chosen["source_id"], info["facts"]["nominal_capacity_mah"])["public"]
    return {
        "summary": f"Protocol of source {position} of cell '{cell.name}': {protocol['n_steps']} step(s).",
        "cell": {"id": cell.id, "name": cell.name},
        "source": {"position": position, "filename": mcp_access.current().source_name(position, chosen["filename"], chosen["format"]), "format": chosen["format"]},
        "protocol": protocol,
    }


# ---------------------------------------------------------------- browse_folders


class BrowseFoldersInput(_Strict):
    folder_id: int | None = Field(None, ge=1, description="Omit for the top level.")


def _folder_counts(db: Session, folder_ids: list[int]) -> dict[int, dict]:
    counts = {fid: {"child_folders": 0, "cells": 0, "replicate_groups": 0, "analyses": 0} for fid in folder_ids}
    if not folder_ids:
        return counts
    for column, model, key in (
        (Folder.parent_id, Folder, "child_folders"),
        (FolderCell.folder_id, FolderCell, "cells"),
        (FolderReplicateGroup.folder_id, FolderReplicateGroup, "replicate_groups"),
        (Analysis.folder_id, Analysis, "analyses"),
    ):
        for fid, total in db.execute(
            select(column, func.count()).select_from(model).where(column.in_(folder_ids)).group_by(column)
        ):
            counts[int(fid)][key] = int(total)
    return counts


def _folder_item(folder: Folder, counts: dict) -> dict:
    return {"id": folder.id, "name": folder.name, **counts}


def _analysis_item(analysis: Analysis) -> dict:
    plots = [p for p in ((analysis.spec or {}).get("saved_plots") or []) if isinstance(p, dict)]
    return {
        "id": analysis.id,
        "title": analysis.title,
        "n_plots": len(plots),
        "plots": [{"name": str(p.get("name") or "Saved plot"), "family": plot_family(p)} for p in plots],
    }


def _capped(items: list, noun: str) -> dict:
    out: dict[str, Any] = {"items": items[:MAX_FOLDER_LIST]}
    if len(items) > MAX_FOLDER_LIST:
        out["note"] = f"Showing {MAX_FOLDER_LIST} of {len(items)} {noun}."
    return out


def _browse_folders(db: Session, args: BrowseFoldersInput) -> dict:
    access = mcp_access.current()
    if args.folder_id is None and access.restricted:
        # Folder scope: the chosen folders are the top level; nothing outside them is counted (Spec 126.14).
        roots = [
            f
            for f in db.scalars(select(Folder).where(Folder.id.in_(access.chosen or [0])).order_by(Folder.position, Folder.name, Folder.id))
            if f.parent_id is None or f.parent_id not in access.folders
        ]
        counts = _folder_counts(db, [f.id for f in roots])
        return {
            "summary": f"{len(roots)} shared folder(s).",
            "folders": [_folder_item(f, counts[f.id]) for f in roots],
            "note": "The scientist shares only these folders (and the folders below them) with you.",
        }
    if args.folder_id is None:
        folders = db.scalars(select(Folder).where(Folder.parent_id.is_(None)).order_by(Folder.position, Folder.name, Folder.id)).all()
        counts = _folder_counts(db, [f.id for f in folders])
        unfiled_analyses = int(db.scalar(select(func.count()).select_from(Analysis).where(Analysis.folder_id.is_(None))) or 0)
        unfiled_cells = int(
            db.scalar(
                select(func.count()).select_from(Cell).where(
                    Cell.archived.is_(False), ~Cell.id.in_(select(FolderCell.cell_id))
                )
            )
            or 0
        )
        return {
            "summary": f"{len(folders)} top-level folder(s).",
            "folders": [_folder_item(f, counts[f.id]) for f in folders],
            "unfiled_analyses": unfiled_analyses,
            "cells_in_no_folder": unfiled_cells,
        }
    folder = db.get(Folder, args.folder_id)
    if folder is None:
        raise ToolInputError(f"No folder with ID {args.folder_id}.")
    parent = db.get(Folder, folder.parent_id) if folder.parent_id else None
    if parent is not None and not access.folder_ok(parent.id):
        parent = None
    children = db.scalars(
        select(Folder).where(Folder.parent_id == folder.id).order_by(Folder.position, Folder.name, Folder.id)
    ).all()
    counts = _folder_counts(db, [c.id for c in children])
    cells = db.execute(
        select(Cell.id, Cell.name, Cell.archived)
        .join(FolderCell, FolderCell.cell_id == Cell.id)
        .where(FolderCell.folder_id == folder.id)
        .order_by(FolderCell.position, Cell.name)
    ).all()
    groups = db.execute(
        select(ReplicateGroup.id, ReplicateGroup.name, func.count(ReplicateGroupCell.id))
        .join(FolderReplicateGroup, FolderReplicateGroup.group_id == ReplicateGroup.id)
        .outerjoin(ReplicateGroupCell, ReplicateGroupCell.group_id == ReplicateGroup.id)
        .where(FolderReplicateGroup.folder_id == folder.id)
        .group_by(ReplicateGroup.id)
        .order_by(ReplicateGroup.name)
    ).all()
    analyses = db.scalars(select(Analysis).where(Analysis.folder_id == folder.id).order_by(Analysis.title, Analysis.id)).all()
    cell_list = _capped([{"id": c, "name": n, "archived": bool(a)} for c, n, a in cells], "cells")
    group_list = _capped([{"id": g, "name": n, "n_members": int(m)} for g, n, m in groups], "replicate groups")
    analysis_list = _capped([_analysis_item(a) for a in analyses], "analyses")
    result: dict[str, Any] = {
        "summary": f"Folder '{folder.name}'.",
        "folder": {"id": folder.id, "name": folder.name},
        "parent": {"id": parent.id, "name": parent.name} if parent else None,
        "child_folders": [_folder_item(c, counts[c.id]) for c in children],
        "cells": cell_list["items"],
        "replicate_groups": group_list["items"],
        "analyses": analysis_list["items"],
    }
    notes = [x["note"] for x in (cell_list, group_list, analysis_list) if "note" in x]
    if notes:
        result["note"] = " ".join(notes)
    return result


# ------------------------------------------------------------------ get_analysis

# Which stored keys belong to each family (Spec 126.6 tool 5). Style keys are
# left out on purpose: figure style has its own tools (126.10).
_FAMILY_KEYS: dict[str, dict[str, tuple[str, ...]]] = {
    "cycles": {
        "computation": ("cycle_range", "retention_reference", "exclude_check_cycles_every_n", "formation_cycles",
                        "polarization", "protocol_filter", "fec", "cycle_pairing"),
        "aggregation": ("mode", "dispersion", "min_n_for_band"),
        "presentation": ("quantity", "ce_overlay", "show_individual_cells", "normalize_by_mass", "cycles_x_axis",
                         "hide_diagnostic_cycles", "reindex_diagnostic_cycles", "diagnostic_tolerance"),
    },
    "time_capacity": {
        "computation": ("time_capacity", "cycle_pairing", "cycle_range"),
        "aggregation": (),
        "presentation": (),
    },
    "steps": {"computation": ("steps",), "aggregation": (), "presentation": ("steps_view",)},
    "dcir": {"computation": ("dcir",), "aggregation": (), "presentation": ("dcir_view",)},
    "chargeability": {
        "computation": ("chargeability",),
        "aggregation": (),
        "presentation": ("chargeability_view",),
    },
    "rate_capability": {
        "computation": ("rate_capability",),
        "aggregation": (),
        "presentation": ("rate_capability_view",),
    },
}
# Keys that carry presentation only; never reported as "unknown".
_STYLE_KEYS = {"plot_style", "plot_styles", "legend", "hidden_protocol_segment_ids", "series_overrides"}


def _cap_json(value: Any) -> Any:
    safe = _json_safe(value)
    if len(json.dumps(safe)) > MAX_STORED_JSON_CHARS:
        return {"truncated": True, "note": "Too large to list; open the analysis in CellXplorer."}
    return safe


def stored_settings(plot: dict) -> dict:
    family = plot_family(plot)
    keys = _FAMILY_KEYS.get(family, _FAMILY_KEYS["cycles"])
    stored: dict[str, Any] = {}
    unknown: list[str] = []
    for section in ("computation", "aggregation", "presentation"):
        values = plot.get(section) or {}
        if not isinstance(values, dict):
            continue
        chosen = {key: _cap_json(values[key]) for key in keys[section] if key in values}
        if chosen:
            stored[section] = chosen
        known = set(keys[section]) | _STYLE_KEYS
        unknown += [f"{section}.{key}" for key in values if key not in known and not _other_family_key(family, section, key)]
    out: dict[str, Any] = {"stored": stored}
    if unknown:
        out["other_keys"] = sorted(unknown)
    return out


def _other_family_key(family: str, section: str, key: str) -> bool:
    """Keys of another family's settings that every plot carries by default."""
    return any(
        key in other.get(section, ())
        for name, other in _FAMILY_KEYS.items()
        if name != family
    )


def _g(values: Any, *path: str, default: Any = None) -> Any:
    for key in path:
        if not isinstance(values, dict):
            return default
        values = values.get(key)
    return default if values is None else values


def plain_settings(plot: dict) -> dict:
    """The plot's main settings in plain words, for every analysis family."""
    family = plot_family(plot)
    computation = plot.get("computation") or {}
    presentation = plot.get("presentation") or {}
    out: dict[str, Any] = {"family": family}
    if family == "cycles":
        from .mcp_read_tools import _plot_settings_in_plain_terms

        return _plot_settings_in_plain_terms(plot)
    if family == "time_capacity":
        s = computation.get("time_capacity") or {}
        out["view"] = s.get("view")
        out["x_axis"] = s.get("x_axis")
        out["cycles"] = s.get("cycles") or (
            f"{_g(s, 'cycle_start', default=1)}-{_g(s, 'cycle_end', default='last')}"
        )
        out["description"] = (
            f"Time/Capacity {str(s.get('view') or 'voltage_current').replace('_', ' ')} against "
            f"{str(s.get('x_axis') or 'time').replace('_', ' ')}, cycles {out['cycles']}."
        )
    elif family == "steps":
        v = presentation.get("steps_view") or {}
        series = _g(computation, "steps", "series", default=[])
        out.update({"quantity": v.get("quantity"), "direction": v.get("direction"), "x_axis": v.get("x_axis"),
                    "include_rest": v.get("include_rest"), "n_series": len(series) if isinstance(series, list) else 0})
        out["description"] = (
            f"Steps: {v.get('direction', 'charge')} {str(v.get('quantity', 'time')).replace('_', ' ')} "
            f"against {v.get('x_axis', 'occurrence')} for {out['n_series']} series."
        )
    elif family == "dcir":
        v = presentation.get("dcir_view") or {}
        series = _g(computation, "dcir", "series", default=[])
        out.update({"quantity": v.get("quantity"), "x_axis": v.get("x_axis"), "unit": v.get("unit"),
                    "n_series": len(series) if isinstance(series, list) else 0})
        out["description"] = (
            f"DCIR {v.get('quantity', 'absolute')} resistance against {v.get('x_axis', 'occurrence')} "
            f"for {out['n_series']} series."
        )
    elif family == "chargeability":
        c = computation.get("chargeability") or {}
        v = presentation.get("chargeability_view") or {}
        out.update({"initial_soc_max_pct": c.get("initial_soc_max_pct"), "final_soc_min_pct": c.get("final_soc_min_pct"),
                    "min_current_ceiling_c": c.get("min_current_ceiling_c"), "soc_tolerance_pct": c.get("soc_tolerance_pct"),
                    "x_axis": v.get("x_axis"), "y_axis": v.get("y_axis")})
        out["description"] = (
            f"Chargeability of charges from at most {c.get('initial_soc_max_pct', 20)}% to at least "
            f"{c.get('final_soc_min_pct', 80)}% state of charge, {v.get('y_axis', 'c_rate')} against "
            f"{v.get('x_axis', 'soc_pct')}."
        )
    elif family == "rate_capability":
        r = computation.get("rate_capability") or {}
        v = presentation.get("rate_capability_view") or {}
        families = r.get("families") if isinstance(r.get("families"), dict) else {}
        out.update({"min_points": r.get("min_points"),
                    "enabled_directions": [k for k, f in families.items() if isinstance(f, dict) and f.get("enabled", True)],
                    "x_axis": v.get("x_axis"), "y_axis": v.get("y_axis"), "visualization": v.get("visualization")})
        out["description"] = (
            f"Rate capability: {str(v.get('y_axis', 'capacity_mah')).replace('_', ' ')} against "
            f"{str(v.get('x_axis', 'c_rate')).replace('_', ' ')} ({v.get('visualization', 'line')})."
        )
    return out


# -------------------------------------------------------------------- the tools


class GetAnalysisInput(_Strict):
    analysis_id: int = Field(ge=1)


def _sample_names(db: Session, entries: list[dict]) -> list[dict]:
    out = []
    access = mcp_access.current()
    for entry in entries:
        group = entry.get("kind") == "replicate_group"
        if not mcp_access.entry_sample_ok(access, entry):
            out.append({"kind": "group" if group else "cell", "name": None, "outside_shared_folders": True})
            continue
        row = db.get(ReplicateGroup if group else Cell, entry.get("ref_id"))
        out.append({"kind": "group" if group else "cell", "id": entry.get("ref_id"), "name": row.name if row else None})
    return out


def _get_analysis(db: Session, args: GetAnalysisInput) -> dict:
    from .mcp_read_tools import _direct_cell_hidden

    analysis = db.get(Analysis, args.analysis_id)
    if analysis is None:
        raise ToolInputError(f"No analysis with ID {args.analysis_id}.")
    spec = analysis.spec or {}
    folder = db.get(Folder, analysis.folder_id) if analysis.folder_id else None
    plots = [p for p in (spec.get("saved_plots") or []) if isinstance(p, dict) and p.get("id")]
    entries = (spec.get("selection") or {}).get("entries") or []
    samples = _sample_names(db, entries)
    # Spec 133 E: the folder a sample sits in, in the analysis's sample panel, for samples in one.
    # A sample outside the shared folders shows no folder either.
    folder_names = sample_folders.folder_names_by_key(spec)
    for entry, sample in zip(entries, samples):
        key = sample_folders.sample_key(entry)
        if key in folder_names and not sample.get("outside_shared_folders"):
            sample["folder"] = folder_names[key]
    for sample in samples:
        sample["visible_in"] = {}
        for plot in plots:
            selection = plot.get("selection") or {}
            hidden = (
                sample["id"] in (selection.get("hidden_replicate_group_ids") or [])
                if sample["kind"] == "group"
                else _direct_cell_hidden(selection.get("exclusions") or [], sample.get("id"))
            )
            sample["visible_in"][str(plot["id"])] = not hidden
    plot_items = []
    for plot in plots:
        exclusions = (plot.get("selection") or {}).get("exclusions") or []
        item = {
            "id": str(plot["id"]),
            "name": str(plot.get("name") or "Saved plot"),
            "family": plot_family(plot),
            "subtitle": plot.get("subtitle") or None,
            "settings": plain_settings(plot),
            **stored_settings(plot),
        }
        group_exclusions = [
            {"cell_id": e.get("cell_id"), "group_id": e.get("entry_ref_id")}
            for e in exclusions
            if isinstance(e, dict) and e.get("entry_kind") == "replicate_group"
        ]
        if group_exclusions:
            item["excluded_cells_in_groups"] = group_exclusions[:200]
        plot_items.append(item)
    return {
        "summary": f"Analysis '{analysis.title}' with {len(samples)} sample(s) and {len(plot_items)} saved plot(s).",
        "analysis": {
            "id": analysis.id,
            "title": analysis.title,
            "folder": {"id": folder.id, "name": folder.name} if folder else None,
        },
        "samples": samples,
        "plots": plot_items,
    }


DISCOVERY_TOOLS: list[dict[str, Any]] = [
    {
        "name": "browse_folders",
        "read_only": True,
        "category": "read",
        "description": (
            "Browse the folder tree one level at a time. Without folder_id: top-level folders with "
            "counts, plus the number of unfiled analyses and of cells in no folder. With folder_id: "
            "its child folders, cells, replicate groups and analyses (with plot names and families)."
        ),
        "input_model": BrowseFoldersInput,
        "handler": _browse_folders,
    },
    {
        "name": "get_protocol",
        "read_only": True,
        "category": "read",
        "description": (
            "Read the cycling protocol of one cell source: step list (type, direction, current or "
            f"C-rate, voltage and time limits, loops; at most {MAX_PROTOCOL_STEPS} steps), structural "
            "groups, voltage windows, warnings. Never returns file paths or raw headers."
        ),
        "input_model": GetProtocolInput,
        "handler": _get_protocol,
    },
    {
        "name": "get_analysis",
        "read_only": True,
        "category": "read",
        "description": (
            "Read one analysis completely: title, folder, samples with their visibility in each "
            "saved plot, and every saved plot with its family, name and settings (stored JSON "
            "subset and a plain-words description). Figure style is not included."
        ),
        "input_model": GetAnalysisInput,
        "handler": _get_analysis,
    },
]
