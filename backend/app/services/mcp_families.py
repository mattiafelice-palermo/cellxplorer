"""Steps, DCIR, chargeability and rate-capability tasks for the MCP tools (Spec 126.8).

One Pydantic settings model per family is the single source for the tool schema
(like ``mcp_cycles.CycleSettings`` for Cycles). ``family_spec`` writes a model to
exactly the spec keys the family's plot card reads, so a saved result opens in the
editor as the assistant had it. Values are shaped from the same result the compute
route returns (``family_compute``); nothing here is a new scientific calculation.

Library names are data: they appear in results as text only and never in an error
that carries a path or SQL.
"""

from __future__ import annotations

import copy
import math
from typing import Any, Literal

from pydantic import Field, ValidationError, field_validator, model_validator
from sqlalchemy.orm import Session

from . import mcp_cycles
from .mcp_cycles import CycleSettings, SampleRef, ToolInputError, _Strict

TASK_FAMILIES = ("cycles", "steps", "dcir", "chargeability", "rate_capability", "time_capacity")
FAMILY_TAB = {
    "cycles": "cycles",
    "time_capacity": "time_capacity",
    "steps": "steps",
    "dcir": "dcir",
    "chargeability": "chargeability",
    "rate_capability": "crate",
}
TAB_FAMILY = {tab: family for family, tab in FAMILY_TAB.items()}
FAMILY_LABEL = {
    "cycles": "Cycles",
    "time_capacity": "Time/Capacity",
    "steps": "Steps",
    "dcir": "DCIR",
    "chargeability": "Chargeability",
    "rate_capability": "Rate capability",
}
MAX_PLOTS = 8
MAX_SEGMENTS = 10
MAX_SERIES = 60
MAX_VALUES = mcp_cycles.MAX_VALUES_PER_SAMPLE
MAX_PULSE_CANDIDATES = 200

STEP_QUANTITIES = ("time", "cv_charge_time", "voltage", "capacity", "block_duration")
PROTOCOL_NOTE = (
    "Targets name a protocol by its signature and the step numbers of that protocol, both from "
    "get_protocol (or find_dcir_pulses for DCIR)."
)


# ------------------------------------------------------------------ settings


def _span(numbers: list[int]) -> str:
    """Step numbers as a short list: consecutive runs become ranges (28, 29 -> 28–29)."""
    runs: list[list[int]] = []
    for number in sorted(set(numbers)):
        if runs and number == runs[-1][1] + 1:
            runs[-1][1] = number
        else:
            runs.append([number, number])
    return ", ".join(str(a) if a == b else f"{a}–{b}" for a, b in runs)


def _fill_segment_names(segments: list, describe) -> None:
    """Give every unnamed segment a readable name that is unique within the plot (an explicit name always wins)."""
    taken = {s.name.casefold() for s in segments if s.name}
    for segment in segments:
        if not segment.name:
            segment.name = _unique_name(describe(segment), taken)


def _steps_label(segment: "StepSegment") -> str:
    numbers = [i for t in segment.targets for i in t.step_indices]
    return f"{'Step' if len(set(numbers)) == 1 else 'Steps'} {_span(numbers)}"


def _pulse_label(segment: "DcirSegment") -> str:
    pairs = [f"{t.rest_step_index}–{t.pulse_step_index}" for t in segment.targets]
    return f"{'Pulse' if len(pairs) == 1 else 'Pulses'} {', '.join(dict.fromkeys(pairs))}"


class StepTarget(_Strict):
    protocol_signature: str = Field(min_length=1, max_length=400, description="Protocol signature from get_protocol.")
    step_indices: list[int] = Field(min_length=1, max_length=300, description="Step numbers of that protocol.")


class StepSegment(_Strict):
    name: str | None = Field(None, min_length=1, max_length=80, description="Unique within the plot. Omit for a name made from the steps (for example 'Step 71' or 'Steps 28–29'); series refer to the segment by this name.")
    targets: list[StepTarget] = Field(min_length=1, max_length=20, description=PROTOCOL_NOTE)
    segment_id: str | None = Field(
        None, max_length=200, description="Kept when the plot came from an analysis; leave empty otherwise."
    )


class DcirTarget(_Strict):
    protocol_signature: str = Field(min_length=1, max_length=400)
    rest_step_index: int = Field(ge=1)
    pulse_step_index: int = Field(ge=1)
    direction: Literal["charge", "discharge"]
    current_ma: float | None = None
    c_rate: float | None = None
    rest_duration_s: float | None = None
    pulse_duration_s: float | None = None


class DcirSegment(_Strict):
    name: str | None = Field(None, min_length=1, max_length=80, description="Unique within the plot. Omit for a name made from the steps (rest step – pulse step, for example 'Pulse 28–29'); series refer to the segment by this name.")
    targets: list[DcirTarget] = Field(
        min_length=1, max_length=20, description="Rest/pulse pairs as returned by find_dcir_pulses (its 'target' objects)."
    )
    segment_id: str | None = Field(
        None, max_length=200, description="Kept when the plot came from an analysis; leave empty otherwise."
    )


class SeriesRef(_Strict):
    cell_id: int = Field(ge=1, description="A cell of the task's samples (a group's member counts).")
    segment: str = Field(min_length=1, max_length=80, description="Name of one of the plot's segments.")
    series_id: str | None = Field(
        None, max_length=200, description="Kept when the plot came from an analysis; leave empty otherwise."
    )


class StepsSettings(_Strict):
    segments: list[StepSegment] = Field(default_factory=list, max_length=MAX_SEGMENTS, description="At least one.")
    series: list[SeriesRef] | None = Field(
        None,
        max_length=MAX_SERIES,
        description="One line per cell and segment. Omit for every cell of the samples with every segment.",
    )
    mode: Literal["union", "contiguous"] = Field(
        "union", description="union: every selected step is one block; contiguous: neighbouring steps form one block."
    )
    quantity: Literal["time", "cv_charge_time", "voltage", "capacity", "block_duration"] = "time"
    direction: Literal["charge", "discharge", "total"] | None = Field(
        None,
        description=(
            "charge, discharge or total. Omit to take it from the chosen steps (all charge steps: charge; all discharge "
            "steps: discharge; a mix or unknown steps: charge). A direction that contradicts every chosen step is refused."
        ),
    )
    include_rest: bool = Field(False, description="With quantity time and direction total: include rest in the elapsed time.")
    x_axis: Literal["occurrence", "cycle", "time"] = "occurrence"

    @model_validator(mode="after")
    def _name_segments(self):
        _fill_segment_names(self.segments, _steps_label)
        return self


class CandidateFilter(_Strict):
    min_rest_s: float = Field(600, ge=1, le=86400)
    max_pulse_s: float = Field(120, ge=0.1, le=3600)
    min_ratio: float = Field(10, ge=1, le=10000)


class DcirSettings(_Strict):
    segments: list[DcirSegment] = Field(default_factory=list, max_length=MAX_SEGMENTS, description="At least one.")
    series: list[SeriesRef] | None = Field(
        None,
        max_length=MAX_SERIES,
        description="One line per cell and segment. Omit for every cell of the samples with every segment.",
    )
    quantity: Literal["absolute", "relative"] = Field("absolute", description="absolute resistance or % change from the first pulse.")
    x_axis: Literal["occurrence", "cycle", "time"] = "occurrence"
    unit: Literal["mohm", "ohm"] = "mohm"
    candidate_filter: CandidateFilter = Field(default_factory=CandidateFilter)

    @model_validator(mode="after")
    def _name_segments(self):
        _fill_segment_names(self.segments, _pulse_label)
        return self


class ChargeabilitySettings(_Strict):
    initial_soc_max_pct: float = Field(20.0, ge=0, le=100, description="Charge steps must start at or below this SoC.")
    final_soc_min_pct: float = Field(80.0, ge=0, le=100, description="...and end at or above this SoC.")
    min_current_ceiling_c: float = Field(7.0, ge=0, le=1000, description="Fewest C of the current ceiling to count.")
    soc_tolerance_pct: float = Field(2.0, ge=0, le=100)
    x_axis: Literal["time", "soc_pct", "capacity_mah", "capacity_mah_g", "capacity_mah_cm2"] = "soc_pct"
    y_axis: Literal["c_rate", "current_ma", "current_ma_g", "current_ma_cm2"] = "c_rate"
    time_unit: Literal["s", "min", "h", "d"] = "min"


class RatePattern(_Strict):
    enabled: bool = True
    charge_structure: Literal["auto", "cc_cv", "cccv", "cc"] = "auto"
    fixed_rate_c: float | None = Field(None, gt=0, description="The fixed rate of the other direction; omit to detect.")
    selected_rates_c: list[float] = Field(default_factory=list, max_length=50, description="Only these rates; empty for all.")
    monotonic: Literal["ignore", "prefer", "require"] = "prefer"
    scaffold: Literal["ignore", "prefer", "require"] = "prefer"


class RateCapabilitySettings(_Strict):
    min_points: int = Field(3, ge=2, le=50)
    cutoff_tolerance_v: float = Field(0.03, ge=0.001, le=1)
    rate_tolerance_fraction: float = Field(0.03, ge=0.001, le=1)
    charge: RatePattern = Field(default_factory=RatePattern)
    discharge: RatePattern = Field(default_factory=RatePattern)
    x_axis: Literal["c_rate", "current_ma", "current_ma_g", "current_ma_cm2"] = "c_rate"
    y_axis: Literal["capacity_mah", "capacity_mah_g", "capacity_mah_cm2", "retention_pct", "asymmetry_ratio"] = "capacity_mah"
    show_charge: bool = True
    show_discharge: bool = True
    x_spacing: Literal["equal", "proportional"] = "equal"
    visualization: Literal["line", "bar"] = "line"


class BalanceReference(_Strict):
    start_soc_pct: float | None = Field(None, ge=0, le=100, description="Estimated SOC at the first recorded sample.")
    basis: Literal["measured", "mass"] = Field(
        "measured", description="measured: use capacity_mah; mass: mass_mg x specific_capacity_mah_g."
    )
    capacity_mah: float | None = Field(None, gt=0, description="basis measured: the capacity that is 100 % SOC (mAh).")
    mass_mg: float | None = Field(None, gt=0, description="basis mass: active mass (mg).")
    specific_capacity_mah_g: float | None = Field(
        None, gt=0, description="basis mass: specific capacity at 100 % SOC (mAh/g); the app's default is 820."
    )


class ChargeBalanceSettings(_Strict):
    unit: Literal["mah", "soc"] = Field("mah", description="Show the charge balance in mAh or as an estimated state of charge.")
    show_voltage: bool = Field(False, description="Also return the voltage (right axis in figures).")
    references: dict[str, BalanceReference] = Field(
        default_factory=dict,
        max_length=MAX_SERIES,
        description=(
            "SOC calibration per cell, keyed by the cell's library ID as text, for example \"12\" (a group's "
            "members count). A cell without a start SOC and a 100 % capacity has no SOC values."
        ),
    )

    @field_validator("references")
    @classmethod
    def _cell_keys(cls, value: dict[str, BalanceReference]) -> dict[str, BalanceReference]:
        bad = [key for key in value if not (key.isascii() and key.isdigit() and int(key) >= 1)]
        if bad:
            raise ValueError(f"keys are cell IDs (positive whole numbers); got {bad[0]!r}")
        return {str(int(key)): ref for key, ref in value.items()}


class TimeCapacitySettings(_Strict):
    view: Literal["voltage_current", "dqdv", "dvdq", "charge_balance"] = Field(
        "voltage_current", description="Voltage and current, incremental capacity dQ/dV, differential voltage dV/dQ, or charge balance."
    )
    x_axis: Literal["time", "capacity_mah", "capacity_mah_g", "capacity_mah_cm2"] = Field(
        "time", description="voltage_current: time or (specific, areal) capacity. charge_balance: time or capacity_mah only."
    )
    time_unit: Literal["s", "min", "h", "d"] = "min"
    display_mode: Literal["consecutive", "overlap_reset", "overlap_mirror"] = Field(
        "consecutive",
        description="consecutive: cycles one after another; overlap_reset: each half-cycle from zero; overlap_mirror: discharge mirrored onto its charge.",
    )
    time_reference: Literal["selected_range", "test_start"] = Field(
        "selected_range",
        description=(
            "Time zero: the first selected cycle, or the start of the test. consecutive + test_start with a "
            "time axis is the app's 'Continuous time': every cycle is used and the cycle window is ignored."
        ),
    )
    cycle_start: int | None = Field(1, ge=1, description="First cycle of the window.")
    cycle_end: int | None = Field(3, ge=1, description="Last cycle of the window; null for the last recorded cycle.")
    cycles: list[int] = Field(
        default_factory=list, max_length=200, description="Explicit cycles; when given they replace the window."
    )
    stacked: bool = Field(False, description="Figure only: current in its own panel under the voltage.")
    current_left: Literal["current_ma", "current_density", "c_rate"] = Field(
        "current_ma", description="Current unit: mA, mA/cm2 (needs an electrode area) or C-rate (needs a nominal capacity)."
    )
    current_right: Literal["none", "current_ma", "current_density", "c_rate"] = "none"
    electrode_area_cm2: float | None = Field(None, gt=0, description="Overrides each cell's electrode area for areal values.")
    voltage_channels: list[Literal["voltage", "working_potential", "counter_potential"]] = Field(
        default_factory=lambda: ["voltage"], min_length=1, max_length=3,
        description="Electrode potentials to return; only three-electrode sources have the working/counter potentials.",
    )
    derivative_phase: Literal["both", "charge", "discharge"] = "both"
    derivative_specific: bool = Field(False, description="dQ/dV and dV/dQ per gram of active material.")
    derivative_absolute_discharge: bool = Field(True, description="Discharge dQ/dV as a positive value, as the app draws it.")
    smoothing_window: int = Field(7, ge=1, le=101, description="Points averaged before the derivative; odd, 1-101.")
    max_points_per_cell: int = Field(
        4000, ge=100, le=1_000_000, description="The most points the calculation keeps per cell (before get_task_values max_points)."
    )
    balance: ChargeBalanceSettings = Field(default_factory=ChargeBalanceSettings, description="charge_balance view only.")
    cycle_pairing: Literal["programmed", "charge_discharge", "discharge_charge"] = Field(
        "programmed",
        description="How a cycle is formed from steps: as programmed, or pairing charge then discharge, or discharge then charge.",
    )

    @field_validator("smoothing_window")
    @classmethod
    def _odd_window(cls, value: int) -> int:
        if value % 2 == 0:
            raise ValueError("must be odd (1, 3, ... 101)")
        return value

    @field_validator("cycles")
    @classmethod
    def _positive_cycles(cls, value: list[int]) -> list[int]:
        if any(c < 1 for c in value):
            raise ValueError("cycle numbers start at 1")
        return sorted(set(value))


_MODELS: dict[str, type] = {
    "cycles": CycleSettings,
    "steps": StepsSettings,
    "dcir": DcirSettings,
    "chargeability": ChargeabilitySettings,
    "rate_capability": RateCapabilitySettings,
    "time_capacity": TimeCapacitySettings,
}


def settings_model(family: str) -> type:
    try:
        return _MODELS[family]
    except KeyError:
        raise ToolInputError(
            f"Unsupported family '{family}'. Supported: {', '.join(TASK_FAMILIES)}."
        ) from None


def _strip_required(node: Any) -> Any:
    if isinstance(node, dict):
        return {key: _strip_required(value) for key, value in node.items() if key != "required"}
    if isinstance(node, list):
        return [_strip_required(value) for value in node]
    return node


def settings_schema(schema: dict, *, patch: bool) -> None:
    """Make the ``settings`` property of a tool's JSON schema name every family's model.

    The tools take ``settings`` as a plain object so one tool serves every family;
    the schema shown to the client still lists each family's exact fields. With
    ``patch`` every field is optional (an update only names what changes).
    """
    defs = schema.setdefault("$defs", {})
    options = []
    for family in TASK_FAMILIES:
        model = _MODELS[family]
        generated = model.model_json_schema(ref_template="#/$defs/{model}")
        nested = generated.pop("$defs", {})
        for name, body in nested.items():
            defs[name] = _strip_required(body) if patch else body
        generated["description"] = (
            f"{FAMILY_LABEL[family]} settings; use when the task's plot family is '{family}'."
        )
        defs[model.__name__] = _strip_required(generated) if patch else generated
        options.append({"$ref": f"#/$defs/{model.__name__}"})
    prop = schema.get("properties", {}).get("settings")
    if prop is not None:
        prop.pop("additionalProperties", None)
        prop.pop("type", None)
        prop["anyOf"] = options + [{"type": "null"}]


def parse_settings(family: str, data: dict | None) -> Any:
    model = settings_model(family)
    try:
        return model.model_validate(data or {})
    except ValidationError as error:
        raise ToolInputError(f"Invalid {FAMILY_LABEL[family]} settings. {_errors(error)}") from None


def _errors(error: ValidationError) -> str:
    return "; ".join(
        f"{'.'.join(str(p) for p in item['loc']) or '(settings)'}: {item['msg']}" for item in error.errors()
    )


def _deep_merge(old: dict, patch: dict) -> dict:
    merged = dict(old)
    for key, value in patch.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _deep_merge(merged[key], value)
        else:
            merged[key] = value
    return merged


def merge_settings(family: str, current: Any, patch: dict | None) -> Any:
    """``current`` changed by ``patch``: only the named settings differ (nested objects merge)."""
    model = settings_model(family)
    base = current.model_dump()
    merged = {**base, **(patch or {})} if family == "cycles" else _deep_merge(base, patch or {})
    try:
        return model.model_validate(merged)
    except ValidationError as error:
        raise ToolInputError(f"Invalid settings. {_errors(error)}") from None


def default_settings(family: str) -> Any:
    """Settings for a new plot with none given; Steps and DCIR cannot be empty."""
    return settings_model(family)()


# --------------------------------------------------------------- cells and protocols


def sample_cells(resolved: list[dict]) -> list:
    seen: dict[int, Any] = {}
    for item in resolved:
        for cell in item["cells"]:
            seen.setdefault(cell.id, cell)
    return list(seen.values())


def _series_plan(
    settings: StepsSettings | DcirSettings, cells: list, problems: list[str]
) -> list[tuple[Any, int, SeriesRef | None]]:
    """``(cell, segment index, explicit ref)`` for every line, or problems."""
    names = [segment.name for segment in settings.segments]
    by_cell = {cell.id: cell for cell in cells}
    plan: list[tuple[Any, int, SeriesRef | None]] = []
    if settings.series is None:
        for cell in cells:
            for index in range(len(names)):
                plan.append((cell, index, None))
    else:
        for ref in settings.series:
            cell = by_cell.get(ref.cell_id)
            if cell is None:
                problems.append(f"Series cell {ref.cell_id} is not one of the task's cells.")
                continue
            if ref.segment not in names:
                problems.append(f"Series segment '{ref.segment}' is not one of the segments ({', '.join(names)}).")
                continue
            plan.append((cell, names.index(ref.segment), ref))
    if len(plan) > MAX_SERIES:
        problems.append(
            f"This would draw {len(plan)} lines; at most {MAX_SERIES} are allowed. "
            "Name fewer series or use fewer cells or segments."
        )
    return plan


def _cell_protocols(db: Session, cell_ids: list[int]) -> dict[int, list[dict]]:
    from . import mcp_discovery

    infos = mcp_discovery.cell_facts(db, cell_ids)
    out: dict[int, list[dict]] = {}
    for cell_id in cell_ids:
        info = infos[cell_id]
        nominal = info["facts"]["nominal_capacity_mah"]
        protocols = []
        for source in info["sources"]:
            try:
                value = mcp_discovery.source_protocol(db, source["source_id"], nominal)
            except ToolInputError:
                continue
            public = value["public"]
            numbers = {s.get("index") for s in public["steps"] if isinstance(s.get("index"), int)}
            protocols.append(
                {
                    "signatures": set(value["candidates"]),
                    "steps": numbers,
                    "kinds": {s["index"]: s.get("direction") for s in public["steps"] if isinstance(s.get("index"), int)},
                    "complete": public.get("n_steps", len(numbers)) <= len(numbers),
                }
            )
        out[cell_id] = protocols
    return out


def _check_targets(
    segment_name: str,
    targets: list[tuple[str, list[int]]],
    protocols: list[dict],
    problems: list[str],
) -> None:
    for signature, indices in targets:
        matching = [p for p in protocols if signature in p["signatures"]]
        if not matching:
            problems.append(
                f"Segment '{segment_name}': no selected cell has a protocol with signature "
                f"'{signature[:60]}'. List signatures with get_protocol."
            )
            continue
        for index in indices:
            if any(index in p["steps"] for p in matching) or any(not p["complete"] for p in matching):
                continue
            problems.append(
                f"Segment '{segment_name}': step {index} does not exist in the protocol with signature "
                f"'{signature[:60]}'. Read the step numbers with get_protocol."
            )


def _validate_segments(db: Session, family: str, settings: Any, cells: list, problems: list[str]) -> list:
    label = FAMILY_LABEL[family]
    if not settings.segments:
        problems.append(f"{label} needs at least one segment naming the protocol steps to analyse.")
        return []
    names = [segment.name for segment in settings.segments]
    if len(set(name.casefold() for name in names)) != len(names):
        problems.append("Segment names must be unique within the plot.")
    plan = _series_plan(settings, cells, problems)
    if not plan:
        problems.append(f"{label} has no cell and segment pair to draw.")
        return plan
    protocols = _cell_protocols(db, sorted({cell.id for cell, _i, _r in plan}))
    kinds: list[str | None] = []
    for index, segment in enumerate(settings.segments):
        used = [cell for cell, i, _ref in plan if i == index]
        pooled = [p for cell in used for p in protocols.get(cell.id, [])]
        if family == "steps":
            targets = [(t.protocol_signature, list(t.step_indices)) for t in segment.targets]
        else:
            targets = [
                (t.protocol_signature, [t.rest_step_index, t.pulse_step_index]) for t in segment.targets
            ]
        _check_targets(segment.name, targets, pooled, problems)
        if family == "steps":
            kinds.extend(_step_kinds(targets, pooled))
    if family == "steps":
        _settle_direction(settings, kinds, problems)
    return plan


def _step_kinds(targets: list[tuple[str, list[int]]], protocols: list[dict]) -> list[str | None]:
    """The kind (charge, discharge, rest, other) of every chosen step; None where the protocol does not say."""
    found: list[str | None] = []
    for signature, indices in targets:
        matching = [p for p in protocols if signature in p["signatures"]]
        for index in indices:
            known = {p["kinds"].get(index) for p in matching if p["kinds"].get(index)}
            found.append(next(iter(known)) if len(known) == 1 else None)
    return found


def _settle_direction(settings: Any, kinds: list[str | None], problems: list[str]) -> None:
    """Take an omitted direction from the chosen steps; refuse one that contradicts every one of them.

    The app counts a step towards a direction only when the step has that direction, so charge time of
    discharge steps is silently zero (Spec 126 qualification D3). Rest and unknown steps neither
    decide nor contradict; ``total`` always stands. The resolved value is written to the settings
    so every later reader (values, drawing, saving) sees what the plot really uses.
    """
    if settings.quantity not in ("time", "capacity", "voltage"):
        if settings.direction is None:
            settings.direction = "charge"
        return
    directional = {kind for kind in kinds if kind in ("charge", "discharge")}
    all_known = bool(kinds) and all(kind is not None for kind in kinds)
    if settings.direction is None:
        settings.direction = next(iter(directional)) if len(directional) == 1 and all_known else "charge"
        return
    if settings.direction in ("charge", "discharge") and all_known and directional == {
        "discharge" if settings.direction == "charge" else "charge"
    } and all(kind in ("charge", "discharge") for kind in kinds):
        other = "discharge" if settings.direction == "charge" else "charge"
        problems.append(
            f"Steps direction '{settings.direction}' contradicts every chosen step: they are all {other} steps, so "
            f"{settings.direction} values would all be zero. Use direction '{other}' (or omit direction to take it from the steps)."
        )


# ----------------------------------------------------------------- validation


def _needs(settings_needs: set[str], cells: list, db: Session, problems: list[str]) -> None:
    """Missing per-gram or areal facts, named per cell."""
    if not cells or not settings_needs:
        return
    from . import mcp_discovery

    facts = mcp_discovery.cell_facts(db, [cell.id for cell in cells])
    labels = {
        "active_mass_mg": ("active mass", "per-gram values"),
        "electrode_area_cm2": ("electrode area", "areal values"),
    }
    for key in sorted(settings_needs):
        what, why = labels[key]
        for cell in cells:
            if not facts[cell.id]["facts"][key]:
                problems.append(f"{what.capitalize()} is missing for cell '{cell.name}' (ID {cell.id}); {why} need it.")


def _soc_calibrated(reference: BalanceReference | None) -> bool:
    """``hasSocCalibration`` (``chargeBalanceCalibration.ts``)."""
    if reference is None or reference.start_soc_pct is None:
        return False
    if reference.basis == "mass":
        specific = 820.0 if reference.specific_capacity_mah_g is None else reference.specific_capacity_mah_g
        return bool(reference.mass_mg and reference.mass_mg > 0 and specific > 0)
    return bool(reference.capacity_mah and reference.capacity_mah > 0)


def _validate_time_capacity(settings: TimeCapacitySettings, cells: list, needs: set[str], problems: list[str]) -> None:
    view = settings.view
    if not settings.cycles and settings.cycle_end is not None and settings.cycle_start is not None:
        if settings.cycle_end < settings.cycle_start:
            problems.append(f"cycle_end ({settings.cycle_end}) is before cycle_start ({settings.cycle_start}).")
    if view == "charge_balance":
        if settings.x_axis not in ("time", "capacity_mah"):
            problems.append("Charge balance can use only the time or capacity_mah x axis.")
        shown = {str(cell.id) for cell in cells}
        for key in settings.balance.references:
            if key not in shown:
                problems.append(f"balance.references names cell {key}, which is not one of the task's cells.")
        if settings.balance.unit == "soc" and cells and not any(
            _soc_calibrated(settings.balance.references.get(str(cell.id))) for cell in cells
        ):
            problems.append(
                "No cell has an SOC calibration (a start SOC and a 100 % capacity, or an active mass); give "
                "balance.references per cell, or show the balance in mAh."
            )
        return
    if view == "voltage_current":
        if settings.x_axis == "capacity_mah_g":
            needs.add("active_mass_mg")
        if settings.x_axis == "capacity_mah_cm2" or "current_density" in (
            settings.current_left,
            settings.current_right,
        ):
            if settings.electrode_area_cm2 is None:
                needs.add("electrode_area_cm2")
    elif settings.derivative_specific:
        needs.add("active_mass_mg")


def validate(
    db: Session, family: str, samples: list[SampleRef], settings: Any
) -> tuple[dict, list[str], list[dict]]:
    """``(effective_settings, problems, resolved_samples)``; never calculates."""
    if family == "cycles":
        return mcp_cycles.validate(db, samples, settings)
    resolved, problems = mcp_cycles._resolve_samples(db, samples)
    cells = sample_cells(resolved)
    effective: dict[str, Any] = settings.model_dump()
    needs: set[str] = set()
    if family in ("steps", "dcir"):
        plan = _validate_segments(db, family, settings, cells, problems)
        effective["segments"] = settings.model_dump()["segments"]
        if family == "steps":
            effective["direction"] = settings.direction
        effective["series"] = [
            {
                "cell_id": cell.id,
                "cell": cell.name,
                "segment": settings.segments[index].name,
            }
            for cell, index, _ref in plan
        ]
    elif family == "chargeability":
        if settings.final_soc_min_pct < settings.initial_soc_max_pct:
            problems.append(
                f"final_soc_min_pct ({settings.final_soc_min_pct}) is below initial_soc_max_pct "
                f"({settings.initial_soc_max_pct}); the window would be empty."
            )
        if settings.x_axis.endswith("_g") or settings.y_axis.endswith("_g"):
            needs.add("active_mass_mg")
        if settings.x_axis.endswith("_cm2") or settings.y_axis.endswith("_cm2"):
            needs.add("electrode_area_cm2")
    elif family == "time_capacity":
        _validate_time_capacity(settings, cells, needs, problems)
    else:
        if not (settings.charge.enabled or settings.discharge.enabled):
            problems.append("Enable at least one of charge and discharge.")
        if not (settings.show_charge or settings.show_discharge) and settings.y_axis != "asymmetry_ratio":
            problems.append("Show at least one of charge and discharge.")
        axes = {settings.x_axis, settings.y_axis}
        if any(axis.endswith("_g") for axis in axes):
            needs.add("active_mass_mg")
        if any(axis.endswith("_cm2") for axis in axes):
            needs.add("electrode_area_cm2")
    _needs(needs, cells, db, problems)
    return effective, problems, resolved


# ---------------------------------------------------------------------- specs


def _entries(samples: list[SampleRef]) -> list[dict]:
    return [
        {"kind": "replicate_group" if sample.kind == "group" else "cell", "ref_id": sample.id}
        for sample in samples
    ]


def _segment_id(plot_key: str, index: int, segment: StepSegment | DcirSegment) -> str:
    return segment.segment_id or f"mcp-{plot_key}-seg{index + 1}"


def _series_entries(
    plan: list[tuple[Any, int, SeriesRef | None]], segment_ids: list[str], plot_key: str
) -> list[dict]:
    entries = []
    for number, (cell, index, ref) in enumerate(plan, start=1):
        entries.append(
            {
                "id": (ref.series_id if ref and ref.series_id else f"mcp-{plot_key}-s{number}"),
                "cell_id": cell.id,
                "segment_id": segment_ids[index],
            }
        )
    return entries


def family_spec(
    db: Session,
    family: str,
    samples: list[SampleRef],
    settings: Any,
    title: str,
    kept: dict | None = None,
    plot_key: str = "p1",
) -> dict:
    """An ordinary analysis spec whose active plot is ``family`` with ``settings``.

    ``kept`` (``kept_from_plot``) lays an existing plot's other settings under the
    expressed fields, which always win. Steps and DCIR write their segments at the
    spec level, as the cards do.
    """
    from . import analysis_engine as engine

    if family == "cycles":
        return mcp_cycles.cycles_spec(samples, settings, title, kept)
    spec = engine.default_spec(title)
    for section in mcp_cycles._KEPT_SECTIONS:
        spec[section].update(copy.deepcopy((kept or {}).get(section) or {}))
    spec["selection"].update(copy.deepcopy((kept or {}).get("selection") or {}))
    spec["selection"]["entries"] = _entries(samples)
    computation, presentation = spec["computation"], spec["presentation"]
    if family in ("steps", "dcir"):
        resolved, _problems = mcp_cycles._resolve_samples(db, samples)
        plan = _series_plan(settings, sample_cells(resolved), [])
        segment_ids = [_segment_id(plot_key, i, s) for i, s in enumerate(settings.segments)]
        series = _series_entries(plan, segment_ids, plot_key)
        if family == "steps":
            spec["protocol_segments"] = [
                {
                    "id": segment_ids[i],
                    "name": segment.name,
                    "targets": [
                        {"protocol_signature": t.protocol_signature, "step_indices": list(t.step_indices)}
                        for t in segment.targets
                    ],
                }
                for i, segment in enumerate(settings.segments)
            ]
            computation["steps"] = {"series": series, "mode": settings.mode}
            presentation["steps_view"] = {
                "quantity": settings.quantity,
                "direction": settings.direction or "charge",
                "include_rest": settings.include_rest,
                "x_axis": settings.x_axis,
            }
        else:
            spec["dcir_segments"] = [
                {
                    "id": segment_ids[i],
                    "name": segment.name,
                    "targets": [t.model_dump() for t in segment.targets],
                }
                for i, segment in enumerate(settings.segments)
            ]
            computation["dcir"] = {"series": series}
            view = {
                "quantity": settings.quantity,
                "x_axis": settings.x_axis,
                "candidate_filter": settings.candidate_filter.model_dump(),
            }
            if settings.unit != "mohm":
                view["unit"] = settings.unit
            presentation["dcir_view"] = view
    elif family == "chargeability":
        computation["chargeability"] = {
            "initial_soc_max_pct": settings.initial_soc_max_pct,
            "final_soc_min_pct": settings.final_soc_min_pct,
            "min_current_ceiling_c": settings.min_current_ceiling_c,
            "soc_tolerance_pct": settings.soc_tolerance_pct,
        }
        presentation["chargeability_view"] = {
            "x_axis": settings.x_axis,
            "y_axis": settings.y_axis,
            "time_unit": settings.time_unit,
        }
    elif family == "time_capacity":
        _write_time_capacity(computation, settings)
    else:
        computation["rate_capability"] = {
            "min_points": settings.min_points,
            "cutoff_tolerance_v": settings.cutoff_tolerance_v,
            "rate_tolerance_fraction": settings.rate_tolerance_fraction,
            "families": {
                direction: getattr(settings, direction).model_dump() for direction in ("charge", "discharge")
            },
        }
        presentation["rate_capability_view"] = {
            "x_axis": settings.x_axis,
            "y_axis": settings.y_axis,
            "show_charge": settings.show_charge,
            "show_discharge": settings.show_discharge,
            "x_spacing": settings.x_spacing,
            "visualization": settings.visualization,
        }
    return spec


_VOLTAGE_ORDER = ("voltage", "working_potential", "counter_potential")


def _write_time_capacity(computation: dict, settings: TimeCapacitySettings) -> None:
    """``computation.time_capacity`` with the keys the card itself writes (``DEFAULT_TIME_CAPACITY``)."""
    channels = [c for c in _VOLTAGE_ORDER if c in settings.voltage_channels]
    config: dict[str, Any] = {
        "x_axis": settings.x_axis,
        "time_unit": settings.time_unit,
        "display_mode": settings.display_mode,
        "time_reference": settings.time_reference,
        "stacked": settings.stacked,
        "current_left": settings.current_left,
        "current_right": settings.current_right,
        "electrode_area_cm2": settings.electrode_area_cm2,
        "view": settings.view,
        "derivative_phase": settings.derivative_phase,
        "derivative_specific": settings.derivative_specific,
        "derivative_absolute_discharge": settings.derivative_absolute_discharge,
        "smoothing_window": settings.smoothing_window,
        "cycle_start": settings.cycle_start,
        "cycle_end": settings.cycle_end,
        "cycles": list(settings.cycles),
        "max_points_per_cell": settings.max_points_per_cell,
        "voltage_channel": channels[0],
        "voltage_channels": channels,
    }
    balance = settings.balance
    if settings.view == "charge_balance" or balance.references:
        config["balance"] = {
            "unit": balance.unit,
            "show_voltage": balance.show_voltage,
            "references": {
                key: reference.model_dump(exclude_none=True) for key, reference in balance.references.items()
            },
        }
    computation["time_capacity"] = config
    if settings.cycle_pairing != "programmed":
        computation["cycle_pairing"] = settings.cycle_pairing


def merge_segments(specs: list[dict]) -> tuple[list[dict], list[dict]]:
    """The union of the plots' Steps and DCIR segments (the spec owns them for all its plots)."""
    merged: dict[str, dict[str, dict]] = {"protocol_segments": {}, "dcir_segments": {}}
    for spec in specs:
        for key, bucket in merged.items():
            for segment in spec.get(key) or []:
                known = bucket.get(segment["id"])
                if known is not None and known != segment:
                    raise ToolInputError(
                        f"Two plots define a segment with the same ID '{segment['id']}' but different "
                        "steps; give the segments different IDs."
                    )
                bucket[segment["id"]] = segment
    return list(merged["protocol_segments"].values()), list(merged["dcir_segments"].values())


# ------------------------------------------------------ settings from a saved plot


def _g(values: Any, *path: str, default: Any = None) -> Any:
    for key in path:
        if not isinstance(values, dict):
            return default
        values = values.get(key)
    return default if values is None else values


def _unique_name(base: str, taken: set[str]) -> str:
    name = (base or "Segment").strip()[:80] or "Segment"
    candidate, number = name, 1
    while candidate.casefold() in taken:
        number += 1
        suffix = f" ({number})"
        candidate = name[: 80 - len(suffix)] + suffix
    taken.add(candidate.casefold())
    return candidate


def settings_from_plot(family: str, plot: dict, spec: dict, samples: list[SampleRef]) -> Any:
    """Task settings equal to the stored plot's own; raises ``ToolInputError`` when inexpressible."""
    computation = plot.get("computation") or {}
    presentation = plot.get("presentation") or {}
    try:
        if family in ("steps", "dcir"):
            return _segment_settings(family, computation, presentation, spec, samples)
        if family == "time_capacity":
            return _time_capacity_settings_from_plot(computation)
        if family == "chargeability":
            view = presentation.get("chargeability_view") or {}
            return ChargeabilitySettings.model_validate(
                {**(computation.get("chargeability") or {}), **{k: view[k] for k in ("x_axis", "y_axis", "time_unit") if k in view}}
            )
        rate = computation.get("rate_capability") or {}
        view = presentation.get("rate_capability_view") or {}
        families = rate.get("families") or {}
        return RateCapabilitySettings.model_validate(
            {
                **{k: rate[k] for k in ("min_points", "cutoff_tolerance_v", "rate_tolerance_fraction") if k in rate},
                **{d: families[d] for d in ("charge", "discharge") if isinstance(families.get(d), dict)},
                **view,
            }
        )
    except ValidationError as error:
        raise ToolInputError(
            "This plot's settings cannot be expressed as an assistant task: " + _errors(error)
        ) from None


def _time_capacity_settings_from_plot(computation: dict) -> TimeCapacitySettings:
    """The stored plot's own settings; an even smoothing window is read as the engine reads it (+1)."""
    cfg = computation.get("time_capacity") or {}
    data: dict[str, Any] = {}
    for name in TimeCapacitySettings.model_fields:
        if name in ("voltage_channels", "balance", "cycle_pairing", "smoothing_window"):
            continue
        if name in cfg and (cfg[name] is not None or name in ("cycle_start", "cycle_end", "electrode_area_cm2")):
            data[name] = cfg[name]
    if isinstance(cfg.get("cycles"), list):
        data["cycles"] = [c for c in cfg["cycles"] if c is not None]
    if isinstance(cfg.get("voltage_channels"), list):
        data["voltage_channels"] = [c for c in _VOLTAGE_ORDER if c in cfg["voltage_channels"]] or ["voltage"]
    elif cfg.get("voltage_channel") in _VOLTAGE_ORDER:
        data["voltage_channels"] = [cfg["voltage_channel"]]
    window = cfg.get("smoothing_window")
    if isinstance(window, (int, float)) and not isinstance(window, bool):
        window = max(1, min(101, int(window)))
        data["smoothing_window"] = window + 1 if window % 2 == 0 else window
    if isinstance(cfg.get("balance"), dict):
        balance = dict(cfg["balance"])
        references = balance.get("references")
        balance["references"] = (
            {str(k): v for k, v in references.items() if isinstance(v, dict)} if isinstance(references, dict) else {}
        )
        data["balance"] = {k: v for k, v in balance.items() if k in ChargeBalanceSettings.model_fields}
    if computation.get("cycle_pairing") in ("charge_discharge", "discharge_charge"):
        data["cycle_pairing"] = computation["cycle_pairing"]
    return TimeCapacitySettings.model_validate(data)


def _segment_settings(family: str, computation: dict, presentation: dict, spec: dict, samples: list[SampleRef]):
    steps = family == "steps"
    config = computation.get("steps" if steps else "dcir") or {}
    segments_by_id = {
        str(s.get("id")): s
        for s in (spec.get("protocol_segments" if steps else "dcir_segments") or [])
        if isinstance(s, dict) and s.get("id") is not None
    }
    series = [s for s in (config.get("series") or []) if isinstance(s, dict)]
    legacy = config.get("segment_id") if steps else None
    if not series and legacy:
        series = [
            {"id": None, "cell_id": sample.id, "segment_id": legacy} for sample in samples if sample.kind == "cell"
        ]
    taken: set[str] = set()
    name_of: dict[str, str] = {}
    segments: list[dict] = []
    for item in series:
        segment_id = str(item.get("segment_id") or "")
        if segment_id in name_of or segment_id not in segments_by_id:
            continue
        source = segments_by_id[segment_id]
        name = _unique_name(str(source.get("name") or segment_id), taken)
        name_of[segment_id] = name
        targets = [t for t in (source.get("targets") or []) if isinstance(t, dict)]
        if steps:
            body = [
                {"protocol_signature": t.get("protocol_signature"), "step_indices": t.get("step_indices") or []}
                for t in targets
            ]
        else:
            body = [
                {k: t.get(k) for k in DcirTarget.model_fields}
                for t in targets
            ]
        segments.append({"name": name, "targets": body, "segment_id": segment_id})
    refs = [
        {"cell_id": item.get("cell_id"), "segment": name_of[str(item.get("segment_id"))],
         **({"series_id": str(item["id"])} if item.get("id") else {})}
        for item in series
        if str(item.get("segment_id")) in name_of
    ]
    if steps:
        view = presentation.get("steps_view") or {}
        return StepsSettings.model_validate(
            {
                "segments": segments,
                "series": refs,
                "mode": config.get("mode") if config.get("mode") in ("union", "contiguous") else "union",
                **{k: view[k] for k in ("quantity", "direction", "include_rest", "x_axis") if k in view},
            }
        )
    view = presentation.get("dcir_view") or {}
    return DcirSettings.model_validate(
        {
            "segments": segments,
            "series": refs,
            **{k: view[k] for k in ("quantity", "x_axis", "unit", "candidate_filter") if k in view},
        }
    )


# ------------------------------------------------------------ change descriptions


def describe_change(family: str, old: Any, new: Any) -> list[str]:
    if family == "cycles":
        from .mcp_tasks import describe_settings_change

        return describe_settings_change(old, new)
    changes: list[str] = []
    before, after = old.model_dump(), new.model_dump()
    for key, value in after.items():
        if before.get(key) == value:
            continue
        label = key.replace("_", " ")
        if isinstance(value, (str, int, float, bool)) or value is None:
            changes.append(f"Set {label} to {value}")
        else:
            changes.append(f"Changed the {label}")
    return changes


# ----------------------------------------------------------- visibility and values


def cell_hidden(plot_selection: dict, cell_id: int, contexts: list[dict] | None = None) -> bool:
    """The card's ``isCellHiddenInAnalysis`` (``analysisVisibility.ts``)."""
    exclusions = [e for e in (plot_selection.get("exclusions") or []) if e.get("cell_id") == cell_id]
    if any(e.get("entry_kind") is None and e.get("entry_ref_id") is None for e in exclusions):
        return True
    if contexts is None:
        return bool(exclusions)
    mine = [c for c in contexts if c.get("cell_id") == cell_id]
    if not mine:
        return False
    hidden_groups = set(plot_selection.get("hidden_replicate_group_ids") or [])
    return all(
        (c.get("entry_kind") == "replicate_group" and c.get("entry_ref_id") in hidden_groups)
        or any(
            (e.get("entry_kind") is None or e.get("entry_kind") == c.get("entry_kind"))
            and (e.get("entry_ref_id") is None or e.get("entry_ref_id") == c.get("entry_ref_id"))
            for e in exclusions
        )
        for c in mine
    )


def _hidden_ids(spec: dict, key: str) -> set:
    return set((spec.get("presentation") or {}).get(key) or [])


def _capped(points: list[dict], note_name: str = "series") -> tuple[list[dict], dict]:
    extra: dict[str, Any] = {"n_values": len(points), "truncated": len(points) > MAX_VALUES}
    if extra["truncated"]:
        extra["note"] = f"Capped at {MAX_VALUES} values for this {note_name}; narrow the selection to see the rest."
    return points[:MAX_VALUES], extra


def _finite(value: Any) -> Any:
    return value if isinstance(value, (int, float)) and math.isfinite(value) else None


def steps_column(settings: StepsSettings) -> tuple[str, str, str]:
    """``(result column, label, unit)`` the Steps card plots (``quantityColumn``/``quantityLabel``)."""
    quantity, direction = settings.quantity, settings.direction or "charge"
    if quantity == "cv_charge_time":
        return "cv_charge_time_h", "CV charge time", "h"
    if quantity == "block_duration":
        return "block_duration_h", "Block duration", "h"
    if quantity == "capacity":
        return (
            ("discharge_capacity_mah", "Discharge capacity", "mAh")
            if direction == "discharge"
            else ("charge_capacity_mah", "Charge capacity", "mAh")
        )
    if quantity == "voltage":
        if direction == "discharge":
            return "mean_discharge_voltage_v", "Mean discharge voltage", "V"
        if direction == "total":
            return "mean_voltage_v", "Mean voltage", "V"
        return "mean_charge_voltage_v", "Mean charge voltage", "V"
    if direction == "discharge":
        return "discharge_time_h", "Discharge time", "h"
    if direction == "total":
        return (
            ("block_duration_h", "Total elapsed time", "h")
            if settings.include_rest
            else ("total_time_h", "Charge + discharge time", "h")
        )
    return "charge_time_h", "Charge time", "h"


def _x_name(axis: str) -> str:
    return {"cycle": "cycle at block start", "time": "elapsed time at block start (h)"}.get(axis, "occurrence")


def _line_points(item: dict, axis: str, values: list, extra_keys: dict[str, list] | None = None) -> list[dict]:
    x = {"cycle": item["x_cycle"], "time": item["x_time"]}.get(axis, item["x_occurrence"])
    points = []
    for index, value in enumerate(values):
        if _finite(value) is None:
            continue
        point = {
            "occurrence": item["x_occurrence"][index],
            "cycle": item["x_cycle"][index],
            "time_h": item["x_time"][index],
            "x": x[index],
            "value": value,
        }
        points.append(point)
    return points


def _shape_lines(result: dict, spec: dict, settings: Any, family: str) -> dict:
    hidden_series = _hidden_ids(spec, "hidden_series_ids")
    hidden_segments = _hidden_ids(spec, "hidden_analysis_segment_ids")
    selection = spec.get("selection") or {}
    if family == "steps":
        column, label, unit = steps_column(settings)
    elif settings.quantity == "relative":
        column, label, unit = "dcir_change_pct", "DCIR change from the first pulse", "%"
    else:
        ohm = settings.unit == "ohm"
        column, label, unit = "dcir_mohm", "DCIR", "Ω" if ohm else "mΩ"
    lines = []
    hidden = 0
    for item in result.get("cell_series", []):
        count = item.get("n_blocks" if family == "steps" else "n_measurements") or 0
        if count <= 0:
            continue
        if (
            cell_hidden(selection, item["cell_id"])
            or item["segment_id"] in hidden_segments
            or item["series_id"] in hidden_series
        ):
            hidden += 1
            continue
        values = item["quantities"].get(column) or []
        if family == "dcir" and settings.quantity == "absolute" and settings.unit == "ohm":
            values = [None if v is None else v / 1000.0 for v in values]
        points, extra = _capped(_line_points(item, settings.x_axis, values))
        line = {
            "cell": {"id": item["cell_id"], "name": item["cell_name"]},
            "segment": item["segment_name"],
            "label": item["label"],
            **extra,
            "points": points,
        }
        if family == "dcir":
            line.update(
                direction=item.get("direction"), c_rate=item.get("c_rate"), current_ma=item.get("current_ma")
            )
        lines.append(line)
    out = {
        "quantity": {"label": label, "unit": unit},
        "x_axis": _x_name(settings.x_axis),
        "lines": lines,
        "badges": _plain_badges(result),
    }
    if hidden:
        out["hidden_by_analysis"] = hidden
    return out


_CHARGEABILITY_X = {
    "soc_pct": ("Capacity-based SoC", "%"),
    "capacity_mah": ("Added capacity", "mAh"),
    "capacity_mah_g": ("Specific added capacity", "mAh/g"),
    "capacity_mah_cm2": ("Areal added capacity", "mAh/cm²"),
}
_CHARGEABILITY_Y = {
    "c_rate": ("C-rate", "C"),
    "current_ma": ("Current", "mA"),
    "current_ma_g": ("Specific current", "mA/g"),
    "current_ma_cm2": ("Areal current density", "mA/cm²"),
}
_TIME_SECONDS = {"s": 1.0, "min": 60.0, "h": 3600.0, "d": 86400.0}


def _has_finite(values: list | None) -> bool:
    return any(_finite(v) is not None for v in (values or []))


def _shape_chargeability(result: dict, spec: dict, settings: ChargeabilitySettings) -> dict:
    selection = spec.get("selection") or {}
    hidden_series = _hidden_ids(spec, "hidden_series_ids")
    if settings.x_axis == "time":
        x_label, x_unit = "Elapsed time", settings.time_unit
    else:
        x_label, x_unit = _CHARGEABILITY_X[settings.x_axis]
    y_label, y_unit = _CHARGEABILITY_Y[settings.y_axis]
    curves = []
    hidden = 0
    matches = result.get("matches", [])
    for match in matches:
        if settings.x_axis == "time":
            factor = _TIME_SECONDS[settings.time_unit]
            x = [None if v is None else v / factor for v in match["x"]["time_s"]]
        else:
            x = match["x"][settings.x_axis]
        y = match["y"][settings.y_axis]
        if not (_has_finite(x) and _has_finite(y)):
            continue
        if cell_hidden(selection, match["cell_id"]) or f"chargeability-{match['id']}" in hidden_series:
            hidden += 1
            continue
        points = [{"x": a, "y": b} for a, b in zip(x, y) if _finite(a) is not None and _finite(b) is not None]
        points, extra = _capped(points, "curve")
        same_cell = sum(1 for other in matches if other["cell_id"] == match["cell_id"])
        curves.append(
            {
                "cell": {"id": match["cell_id"], "name": match["cell_name"]},
                "label": match["label"] if same_cell < 2 else f"{match['label']} - cycle {match.get('cycle')}",
                "cycle": match.get("cycle"),
                "initial_soc_pct": match.get("initial_soc_pct"),
                "final_soc_pct": match.get("final_soc_pct"),
                "current_ceiling_c": match.get("current_ceiling_c"),
                "target_voltage_v": match.get("target_voltage_v"),
                "duration_s": match.get("duration_s"),
                **extra,
                "points": points,
            }
        )
    out = {
        "x": {"label": x_label, "unit": x_unit},
        "y": {"label": y_label, "unit": y_unit},
        "curves": curves,
        "cells": [
            {k: cell.get(k) for k in ("cell_id", "cell_name", "candidate_count", "match_count", "status")}
            for cell in result.get("cells", [])
        ],
        "compatibility": result.get("compatibility"),
        "badges": _plain_badges(result),
    }
    if hidden:
        out["hidden_by_analysis"] = hidden
    return out


def _shape_rate(result: dict, spec: dict, settings: RateCapabilitySettings) -> dict:
    selection = spec.get("selection") or {}
    contexts = result.get("selection_contexts")
    shown = {"charge": settings.show_charge, "discharge": settings.show_discharge}
    blocks = []
    hidden = 0
    for block in result.get("blocks", []):
        if not shown.get(block["family"], True):
            continue
        if cell_hidden(selection, block["cell_id"], contexts):
            hidden += 1
            continue
        points = []
        for point in block["points"]:
            row = {"rate_c": point.get("rate_c"), "cycle": point.get("cycle")}
            for key in ("capacity_mah", "capacity_mah_g", "capacity_mah_cm2", "retention_pct",
                        "current_ma", "current_ma_g", "current_ma_cm2"):
                if _finite(point.get(key)) is not None:
                    row[key] = point[key]
            points.append(row)
        points, extra = _capped(points, "block")
        blocks.append(
            {
                "cell": {"id": block["cell_id"], "name": block["cell_name"]},
                "direction": block["family"],
                "charge_structure": block.get("charge_structure"),
                "fixed_rate_c": block.get("fixed_rate_c"),
                "rates_c": block.get("rates_c"),
                "upper_voltage_v": block.get("upper_voltage_v"),
                "lower_voltage_v": block.get("lower_voltage_v"),
                "monotonic": block.get("monotonic"),
                **extra,
                "points": points,
            }
        )
    comparison = result.get("comparison") or {}
    comparison_points = [
        p for p in (comparison.get("points") or []) if not cell_hidden(selection, p["cell_id"], contexts)
    ]
    out = {
        "plotted": {"x": settings.x_axis, "y": settings.y_axis},
        "blocks": blocks,
        "comparison": {
            "available": comparison.get("available"),
            "reason": comparison.get("reason"),
            "reference_rate_c": comparison.get("reference_rate_c"),
            "common_rates_c": comparison.get("common_rates_c"),
            "n_points": len(comparison_points),
            "truncated": len(comparison_points) > MAX_VALUES,
            "points": comparison_points[:MAX_VALUES],
        },
        "cells": [
            {"cell_id": c["cell_id"], "cell_name": c["cell_name"], "families": c.get("families")}
            for c in result.get("cells", [])
        ],
        "badges": _plain_badges(result),
    }
    if hidden:
        out["hidden_by_analysis"] = hidden
    if len(comparison_points) > MAX_VALUES:
        out["comparison"]["note"] = (
            f"Capped at {MAX_VALUES} comparison points; narrow the selection to see the rest."
        )
    return out


def _plain_badges(result: dict) -> list[dict]:
    return mcp_cycles.plain_badges(result)


def shape_values(
    family: str,
    result: dict,
    spec: dict,
    settings: Any,
    max_points: int | None = None,
    db: Any = None,
    max_total_points: int | None = None,
) -> dict:
    """Plain values of a family result as the plot card would draw them."""
    if family == "time_capacity":
        from . import mcp_time_capacity

        return mcp_time_capacity.shape_values(
            result,
            spec,
            settings,
            mcp_time_capacity.DEFAULT_MAX_POINTS if max_points is None else max_points,
            db,
            mcp_time_capacity.DEFAULT_TOTAL_POINTS if max_total_points is None else max_total_points,
        )
    if family in ("steps", "dcir"):
        return _shape_lines(result, spec, settings, family)
    if family == "chargeability":
        return _shape_chargeability(result, spec, settings)
    return _shape_rate(result, spec, settings)


def values_summary(family: str, shaped: dict, n_samples: int) -> str:
    label = FAMILY_LABEL[family]
    if family == "time_capacity":
        from . import mcp_time_capacity

        return mcp_time_capacity.values_summary(shaped, n_samples)
    if family in ("steps", "dcir"):
        count, noun = len(shaped["lines"]), "line"
    elif family == "chargeability":
        count, noun = len(shaped["curves"]), "curve"
    else:
        count, noun = len(shaped["blocks"]), "rate block"
    return f"{label}: {count} {noun}{'' if count == 1 else 's'} for {n_samples} sample(s)."


def compute_family(db: Session, family: str, spec: dict, progress: Any = None) -> dict:
    """The family's result through the shared cache; errors become ``ToolInputError``.

    ``progress`` is the engine's ``(completed, total, label, detail)`` callback (Spec 126.13); it
    may raise to stop the calculation.
    """
    from . import analysis_engine as engine
    from . import family_compute
    from .cycles_compute import compute_cycles_result

    try:
        if family == "cycles":
            return compute_cycles_result(db, spec, None, background=True, progress=progress)
        if family == "time_capacity_exact":
            from . import mcp_time_capacity

            return mcp_time_capacity.compute_exact(db, spec, progress)
        if family == "time_capacity":
            from . import time_capacity_compute

            return time_capacity_compute.compute_overview_result(db, spec, None, background=True, progress=progress)
        return family_compute.compute_family_result(db, family, spec, None, background=True, progress=progress)
    except engine.CanonicalCyclingUnavailable as error:
        raise ToolInputError(str(error)) from error
    except family_compute.ProtocolGuardRefused as error:
        raise ToolInputError(protocol_guard_message(error.detail)) from error


def protocol_guard_message(detail: dict) -> str:
    names = ", ".join(
        f"'{c.get('name')}' (ID {c.get('id')})" for c in (detail.get("unsupported_cells") or [])[:10]
    )
    text = str(detail.get("message") or "This selection cannot be analysed by protocol.")
    return f"{text} Affected cells: {names}." if names else text


# ------------------------------------------------------------- find_dcir_pulses


class FindDcirPulsesInput(_Strict):
    samples: list[SampleRef] = Field(min_length=1, max_length=mcp_cycles.MAX_SAMPLES)
    candidate_filter: CandidateFilter | None = Field(
        None, description="What counts as a DCIR pulse; omit for the app's defaults (rest at least 600 s, pulse at most 120 s, ratio at least 10)."
    )


def _find_dcir_pulses(db: Session, args: FindDcirPulsesInput) -> dict:
    from . import analysis_engine as engine
    from . import family_compute

    resolved, problems = mcp_cycles._resolve_samples(db, args.samples)
    if problems:
        raise ToolInputError(" ".join(problems))
    spec = family_spec(db, "dcir", args.samples, DcirSettings(), "MCP DCIR pulses", None)
    detail = engine.canonical_cycling_capability(db, spec)
    if detail is not None:
        raise ToolInputError(str(detail))
    refused = engine.protocol_analysis_guard(db, spec, "dcir")
    if refused is not None:
        raise ToolInputError(protocol_guard_message(refused))
    window = args.candidate_filter or CandidateFilter()
    found = family_compute.dcir_protocol_candidates(
        db, spec, min_rest_s=window.min_rest_s, max_pulse_s=window.max_pulse_s, min_ratio=window.min_ratio
    )
    candidates = []
    for candidate in found["candidates"][:MAX_PULSE_CANDIDATES]:
        target = {key: candidate.get(key) for key in DcirTarget.model_fields}
        candidates.append(
            {
                "id": candidate["id"],
                "label": candidate.get("label"),
                "rest_pulse_ratio": candidate.get("rest_pulse_ratio"),
                "compatible_cells": [
                    {"id": cid, "name": name}
                    for cid, name in zip(candidate["compatible_cell_ids"], candidate["compatible_cell_names"])
                ],
                "target": target,
            }
        )
    out = {
        "summary": f"{len(found['candidates'])} DCIR pulse candidate(s) in {len(found['protocols'])} protocol(s).",
        "protocols": [
            {
                "signature": family["signature"],
                "cells": [{"id": cid, "name": name} for cid, name in zip(family["cell_ids"], family["cell_names"])],
            }
            for family in found["protocols"]
        ],
        "candidates": candidates,
        "samples": [{"kind": item["kind"], "id": item["id"], "name": item["name"]} for item in resolved],
    }
    if len(found["candidates"]) > MAX_PULSE_CANDIDATES:
        out["note"] = f"Showing the first {MAX_PULSE_CANDIDATES} candidates; narrow the filter or the samples."
    return out


FAMILY_TOOLS: list[dict[str, Any]] = [
    {
        "name": "find_dcir_pulses",
        "read_only": True,
        "category": "read",
        "description": (
            "Find DCIR rest/pulse pairs in the protocols of 1-20 cells or groups, as the DCIR tab's "
            "assisted search does. Each candidate's 'target' goes into a DCIR segment's targets "
            "(add_task_plot / start_task with family dcir). Refuses cells with several source files "
            "or permissive-MPR sources, as the DCIR tab does."
        ),
        "input_model": FindDcirPulsesInput,
        "handler": _find_dcir_pulses,
    },
]
