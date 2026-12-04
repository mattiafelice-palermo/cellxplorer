"""The ``explain_quantity`` tool (Spec 126.7).

The explanations are the app's own explainer text, exported from the frontend by
``frontend/scripts/export_explainers.mjs`` into ``backend/app/assets/mcp_explainers.json``
(the frontend stays the single source; a test fails when the committed JSON is stale).
"""

from __future__ import annotations

import json
import sys
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

from pydantic import Field
from sqlalchemy.orm import Session

from .mcp_cycles import ToolInputError, _Strict

NO_EXPLAINER = "No explainer for this family yet."
KNOWN_FAMILIES = ("cycles", "time_capacity", "dcir", "steps", "chargeability", "rate_capability")
FAMILIES_WITH_EXPLAINERS = ("cycles", "time_capacity", "dcir")


def _asset_path() -> Path:
    # Frozen builds unpack data files under sys._MEIPASS (see package.json build:backend).
    base = Path(getattr(sys, "_MEIPASS", "")) / "app" / "assets" if getattr(sys, "frozen", False) else Path(__file__).resolve().parents[1] / "assets"
    return base / "mcp_explainers.json"


@lru_cache(maxsize=1)
def load_explainers() -> dict | None:
    try:
        return json.loads(_asset_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


class ExplainOptions(_Strict):
    normalize_by_mass: bool = Field(False, description="cycles: the per-gram form of the quantity.")
    fec_convention: Literal["combined_throughput", "discharge"] = Field(
        "combined_throughput", description="cycles, quantity fec: the convention."
    )
    x_axis: Literal["time", "capacity_mah", "capacity_mah_g", "capacity_mah_cm2"] = Field(
        "time", description="time_capacity voltage_current view: the horizontal axis."
    )
    current_axis: Literal["none", "current_ma", "current_density", "c_rate"] = Field(
        "none", description="time_capacity voltage_current view: the current panel."
    )
    derivative_specific: bool = Field(False, description="time_capacity dqdv/dvdq: per gram.")
    smoothing_window: int = Field(7, ge=1, le=999, description="time_capacity dqdv/dvdq: points smoothed.")
    unit: Literal["mohm", "ohm"] = Field("mohm", description="dcir: display unit.")


class ExplainQuantityInput(_Strict):
    family: str = Field(
        min_length=1,
        max_length=40,
        description="cycles, time_capacity or dcir have explainers; steps, chargeability and rate_capability do not yet.",
    )
    quantity: str = Field(
        min_length=1,
        max_length=80,
        description=(
            "cycles: a Cycles quantity key, for example capacity_retention. time_capacity: the view "
            "(voltage_current, dqdv, dvdq, charge_balance). dcir: absolute or relative."
        ),
    )
    options: ExplainOptions | None = None


def _present(entry: dict, **extra: Any) -> dict:
    out: dict[str, Any] = {
        "title": entry["title"],
        "formula": entry["formula"],
    }
    if "equation_reading" in entry:
        out["equation_reading"] = entry["equation_reading"]
    if "formula_note" in entry:
        out["formula_note"] = entry["formula_note"]
    for key in ("secondary_formula", "secondary_equation_reading", "secondary_formula_note"):
        if key in entry:
            out[key] = entry[key]
    out["requires"] = list(entry.get("requires") or [])
    out["notes"] = list(entry.get("notes") or [])
    out.update(extra)
    return out


def _substitute(value: Any, window: int) -> Any:
    if isinstance(value, str):
        return value.replace("{smoothing_window}", str(window))
    if isinstance(value, list):
        return [_substitute(item, window) for item in value]
    if isinstance(value, dict):
        return {key: _substitute(item, window) for key, item in value.items()}
    return value


def _explain(db: Session, args: ExplainQuantityInput) -> dict:
    family = args.family.strip().lower()
    if family not in KNOWN_FAMILIES:
        raise ToolInputError(f"Unknown family '{args.family}'. Valid families: {', '.join(KNOWN_FAMILIES)}.")
    if family not in FAMILIES_WITH_EXPLAINERS:
        return {"summary": NO_EXPLAINER, "family": family, "available": False}
    data = load_explainers()
    if data is None:
        raise ToolInputError("The explanation text is not available in this CellXplorer build.")
    options = args.options or ExplainOptions()
    quantity = args.quantity.strip()
    section = data["families"][family]
    used: dict[str, Any] = {}
    if family == "cycles":
        entry_set = section["quantities"].get(quantity)
        if entry_set is None:
            raise ToolInputError(
                f"No explainer for cycles quantity '{quantity}'. Available: {', '.join(section['quantities'])}."
            )
        entry = entry_set["default"]
        if quantity == "fec" and options.fec_convention == "discharge":
            entry = entry_set["fec_discharge"]
            used["fec_convention"] = "discharge"
        elif quantity == "fec":
            used["fec_convention"] = "combined_throughput"
        if options.normalize_by_mass:
            if "per_gram" in entry_set and quantity != "fec":
                entry = entry_set["per_gram"]
            used["normalize_by_mass"] = "per_gram" in entry_set
    elif family == "time_capacity":
        views = section["views"]
        if quantity == "voltage_current":
            key = f"voltage_current|{options.x_axis}|{options.current_axis}"
            used = {"x_axis": options.x_axis, "current_axis": options.current_axis}
        elif quantity == "charge_balance":
            key = "charge_balance"
        elif quantity in ("dqdv", "dvdq"):
            key = f"{quantity}|{'specific' if options.derivative_specific else 'absolute'}"
            used = {"derivative_specific": options.derivative_specific, "smoothing_window": options.smoothing_window}
        else:
            raise ToolInputError(
                f"No explainer for time_capacity view '{quantity}'. Views: voltage_current, dqdv, dvdq, charge_balance."
            )
        entry = _substitute(views[key], options.smoothing_window)
    else:
        key = f"{quantity}|{options.unit}"
        if key not in section["quantities"]:
            raise ToolInputError(f"No explainer for dcir quantity '{quantity}'. Available: absolute, relative.")
        entry = section["quantities"][key]
        used = {"unit": options.unit}
    return {
        "summary": f"{entry['title']}: {entry['formula']}",
        "family": family,
        "quantity": quantity,
        "available": True,
        "options_used": used,
        **_present(entry),
    }


EXPLAIN_TOOLS: list[dict[str, Any]] = [
    {
        "name": "explain_quantity",
        "read_only": True,
        "category": "read",
        "description": (
            "Say exactly how CellXplorer calculates a plotted quantity, in the app's own words: title, "
            "plain formula, what the symbols mean, the data it requires and notes. Cycles quantities "
            "(optionally per gram, or the FEC convention), Time/Capacity views and DCIR are covered; "
            "other families answer that there is no explainer yet."
        ),
        "input_model": ExplainQuantityInput,
        "handler": _explain,
    },
]
