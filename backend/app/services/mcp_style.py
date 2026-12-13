"""Figure style for the MCP tools (Spec 126.10).

A task's plot style is the app's own ``PlotStyle`` (``frontend/src/api.ts``) stored in the plot's
``presentation.plot_styles[tab]``, so a style the assistant sets is exactly what the app shows,
saves and exports. This module is the validated, assistant-facing subset (``FigureStyle``) and the
Python ports of the two frontend functions that define a style's meaning:

* ``normalizePlotStyle`` (``plotStyle.ts``): defaults, per-axis merge, and the rule that a style
  whose ``export_settings_version`` is not 4 has every ``export_*`` field reset. A style written
  here always carries version 4, so the export fields mean what they say.
* ``applyPlotStyleGroups`` (``plotStyleGroups.ts``): how a preset is applied by group.

The defaults, the group table and the field owners are exported from the frontend by
``frontend/scripts/export_style_groups.mjs`` into ``backend/app/assets/mcp_style_groups.json``;
tests compare these ports with the frontend functions. Nothing here imports numpy or pandas.
"""

from __future__ import annotations

import copy
import json
import re
import sys
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

from pydantic import Field, model_validator

from .mcp_cycles import SampleRef, ToolInputError, _Strict

EXPORT_VERSION = 4
HEX = re.compile(r"^#[0-9a-fA-F]{6}$")
# The app keys a CE line as ``composeSeriesKey({sourceKey, axis: "y2", measure: "coulombic_efficiency"})``
# (``cycleCeSeriesKey``). ``ce:`` is the key the connection wrote before Spec 126.18; the app never
# reads it, so it is moved to the app's key whenever a style passes through ``normalize_style``.
CE_KEY_PREFIX = "y2:coulombic_efficiency:"
LEGACY_CE_PREFIX = "ce:"
_SERIES_KEY = re.compile(r"^(ce:|y2:coulombic_efficiency:)?([cg])(\d+)(?:\|(\w+))?$")
MAX_SERIES = 40
MAX_PALETTE_COLORS = 20
MAX_TITLE = 200


def _asset_path() -> Path:
    # Frozen builds unpack data files under sys._MEIPASS (see package.json build:backend).
    base = (
        Path(getattr(sys, "_MEIPASS", "")) / "app" / "assets"
        if getattr(sys, "frozen", False)
        else Path(__file__).resolve().parents[1] / "assets"
    )
    return base / "mcp_style_groups.json"


@lru_cache(maxsize=1)
def model() -> dict:
    """The exported style model (defaults, groups, field owners)."""
    try:
        return json.loads(_asset_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise ToolInputError("The style model of this build is not available.") from None


def defaults() -> dict:
    return copy.deepcopy(model()["defaults"])


# ------------------------------------------------------------ normalizePlotStyle


def normalize_style(style: dict | None) -> dict:
    """Port of ``normalizePlotStyle`` (``plotStyle.ts``) for the fields this module writes.

    Reference lines and cycle shading are kept as stored (the frontend normalises them again on
    every read), so a style round-trips through here without changing them.
    """
    base = defaults()
    given = copy.deepcopy(style or {})
    legacy_export = given.get("export_settings_version") != base["export_settings_version"]
    merged: dict[str, Any] = {**base, **given}
    for key in ("custom_colors", "ce_custom_colors"):
        merged[key] = dict(given.get(key) or {})
    for key in ("palette_colors", "ce_palette_colors"):
        merged[key] = list(given.get(key) or [])
    if "series_order" in given and given["series_order"] is not None:
        merged["series_order"] = list(given["series_order"])
    else:
        merged.pop("series_order", None)
    for axis in ("x_axis", "y_axis", "y2_axis"):
        merged[axis] = {**base[axis], **(given.get(axis) or {})}
    scopes: dict[str, Any] = {}
    for scope, scoped in (given.get("axis_scopes") or {}).items():
        scoped = scoped or {}
        entry = dict(scoped)
        for axis in ("x_axis", "y_axis", "y2_axis"):
            if scoped.get(axis):
                entry[axis] = {**base[axis], **scoped[axis]}
        scopes[scope] = entry
    merged["axis_scopes"] = scopes
    _canonical_ce_keys(merged)
    if given and not given.get("legend_mode") and given.get("legend_position"):
        if given["legend_position"] == "inside":
            merged["legend_mode"], merged["legend_side"] = "inside", "left"
        else:
            merged["legend_mode"], merged["legend_side"] = "outside", given["legend_position"]
    if given.get("legend_mode") == "custom":
        merged["legend_mode"] = "inside"
        merged["legend_inside_position"] = "custom"
    elif given.get("legend_mode") == "inside" and not given.get("legend_inside_position"):
        side = given.get("legend_side")
        merged["legend_inside_position"] = {
            "top": "top_center",
            "left": "center_left",
            "right": "center_right",
        }.get(side, "bottom_center")
    if legacy_export:
        for key in (
            "export_format",
            "export_aspect_ratio",
            "export_ppi",
            "export_width",
            "export_height",
            "export_scale",
            "export_settings_version",
        ):
            merged[key] = base[key]
    return merged


def _canonical_ce_keys(style: dict) -> None:
    """Move CE-line entries stored under the old ``ce:`` key to the app's key (Spec 126.18 D1).

    An entry already under the app's key wins field by field: it is what the app shows today.
    """
    overrides = style.get("series_overrides")
    if isinstance(overrides, dict) and any(str(k).startswith(LEGACY_CE_PREFIX) for k in overrides):
        moved: dict[str, Any] = {k: v for k, v in overrides.items() if not str(k).startswith(LEGACY_CE_PREFIX)}
        for key, value in overrides.items():
            if str(key).startswith(LEGACY_CE_PREFIX):
                target = CE_KEY_PREFIX + str(key)[len(LEGACY_CE_PREFIX):]
                moved[target] = {**(value or {}), **(moved.get(target) or {})}
        style["series_overrides"] = moved
    order = style.get("series_order")
    if isinstance(order, list) and any(str(k).startswith(LEGACY_CE_PREFIX) for k in order):
        renamed = [
            CE_KEY_PREFIX + str(k)[len(LEGACY_CE_PREFIX):] if str(k).startswith(LEGACY_CE_PREFIX) else k
            for k in order
        ]
        style["series_order"] = list(dict.fromkeys(renamed))


# ------------------------------------------------------- applyPlotStyleGroups


def _copy_field(value: Any) -> Any:
    if isinstance(value, list):
        return list(value)
    if isinstance(value, dict):
        return dict(value)
    return value


def _apply_axis(source: dict, current: dict, groups: set[str]) -> dict:
    out = dict(source)
    for field, group in model()["axis_field_groups"].items():
        if group in groups:
            continue
        if field in current:
            out[field] = current[field]
        else:
            out.pop(field, None)
    return out


def apply_groups(current: dict, source: dict, groups: set[str]) -> dict:
    """Port of ``applyPlotStyleGroups``: the chosen groups of ``source`` over ``current``."""
    owners = model()["field_groups"]
    out = dict(source)
    for key in set(current) | set(source):
        owner = owners.get(key)
        if owner is None or owner in ("axis", "series_order"):
            continue
        if owner in groups:
            continue
        if key in current:
            out[key] = _copy_field(current[key])
        else:
            out.pop(key, None)
    if "series" in groups:
        out["custom_colors"] = dict(source.get("custom_colors") or {})
        out["ce_custom_colors"] = dict(source.get("ce_custom_colors") or {})
        out["palette_colors"] = list(source.get("palette_colors") or [])
        out["ce_palette_colors"] = list(source.get("ce_palette_colors") or [])
    if current.get("series_order"):
        out["series_order"] = list(current["series_order"])
    elif source.get("series_order"):
        out["series_order"] = list(source["series_order"])
    else:
        out.pop("series_order", None)
    if "titles" in groups:
        out["axis_scopes"] = copy.deepcopy(source.get("axis_scopes") or {})
    for axis in ("x_axis", "y_axis", "y2_axis"):
        out[axis] = _apply_axis(source[axis], current[axis], groups)
    return out


def group_ids() -> list[str]:
    return [group["id"] for group in model()["groups"]]


def default_group_ids() -> list[str]:
    return list(model()["default_groups"])


# ------------------------------------------------------------------ the model

Color = Field(pattern=HEX.pattern, description="A colour as #rrggbb.")
LineDash = Literal["solid", "dot", "dash", "longdash"]
MarkerMode = Literal["none", "points", "lines_points"]
MarkerSymbol = Literal["circle", "square", "diamond", "triangle-up", "cross", "x"]
Palette = Literal[
    "app", "pastel", "publication", "presentation", "okabe_ito", "tableau", "blues", "viridis", "monochrome"
]


class AxisStyle(_Strict):
    """One axis. Setting min or max makes the range manual; ``auto`` returns it to automatic."""

    type: Literal["linear", "log"] | None = Field(
        None, description="linear (default) or log. A log axis needs positive data and positive limits."
    )
    auto: bool | None = Field(None, description="true: automatic range and ticks (clears min, max and dtick).")
    min: float | None = Field(None, description="Lower limit in data units; null clears it. Makes the range manual.")
    max: float | None = Field(None, description="Upper limit in data units; null clears it. Makes the range manual.")
    dtick: float | None = Field(None, gt=0, description="Tick spacing in data units (linear axes); null returns to automatic.")


class SeriesStyle(_Strict):
    """Appearance of one sample's line (a cell or a replicate group), like the app's Series appearance."""

    sample: SampleRef
    part: Literal["ce", "voltage", "working_potential", "counter_potential"] | None = Field(
        None,
        description=(
            "Which line of the sample: omit for its main line, 'ce' for the Cycles coulombic-efficiency "
            "overlay, or a Time/Capacity voltage channel."
        ),
    )
    reset: bool | None = Field(None, description="true: remove every override of this line first.")
    name: str | None = Field(None, max_length=120, description="Legend text; null returns to the automatic name.")
    color: str | None = Field(None, pattern=HEX.pattern, description="Line colour as #rrggbb.")
    line_width: float | None = Field(None, ge=0.5, le=10)
    line_dash: LineDash | None = None
    line_shape: Literal["linear", "spline", "hv"] | None = None
    marker_mode: MarkerMode | None = None
    marker_symbol: MarkerSymbol | None = None
    marker_size: float | None = Field(None, ge=1, le=30)
    marker_open: bool | None = None
    opacity: float | None = Field(None, ge=0, le=1)
    show_in_legend: bool | None = None
    hidden: bool | None = Field(None, description="Hide the line from the figure.")
    link_color: bool | None = None


# Fields where an explicit null means "clear it"; for every other field null is refused.
_NULLABLE_TOP = {"x_title", "y_title", "y2_title", "plot_title"}
_NULLABLE_SERIES = {"name"}
_SERIES_OVERRIDE_FIELDS = (
    "name",
    "line_width",
    "line_dash",
    "line_shape",
    "marker_mode",
    "marker_symbol",
    "marker_size",
    "marker_open",
    "opacity",
    "show_in_legend",
    "hidden",
    "link_color",
)


class FigureStyle(_Strict):
    """A style patch in the app's own style terms. Omitted fields are left as they are."""

    # Series base
    palette: Palette | None = Field(None, description="A named palette; replaces any custom colour list.")
    palette_colors: list[str] | None = Field(
        None,
        max_length=MAX_PALETTE_COLORS,
        description=f"A custom palette of 1-{MAX_PALETTE_COLORS} colours (#rrggbb). Like picking a palette in the app, this clears per-series colours.",
    )
    line_width: float | None = Field(None, ge=0.5, le=10)
    line_dash: LineDash | None = None
    marker_mode: MarkerMode | None = None
    marker_size: float | None = Field(None, ge=1, le=30)
    marker_symbol: MarkerSymbol | None = None
    marker_open: bool | None = None
    individual_opacity: float | None = Field(None, ge=0, le=1, description="Opacity of individual cells drawn with a replicate mean.")
    band_opacity: float | None = Field(None, ge=0, le=1, description="Opacity of the replicate dispersion band.")
    series: list[SeriesStyle] | None = Field(None, max_length=MAX_SERIES, description="Per-line overrides.")
    # Cycles CE overlay
    ce_line_width: float | None = Field(None, ge=0.5, le=10)
    ce_line_dash: LineDash | None = None
    ce_marker_mode: MarkerMode | None = None
    ce_marker_size: float | None = Field(None, ge=1, le=30)
    ce_marker_symbol: MarkerSymbol | None = None
    ce_marker_open: bool | None = None
    ce_opacity: float | None = Field(None, ge=0, le=1)
    # Fonts
    tick_font_size: int | None = Field(None, ge=6, le=48)
    axis_title_size: int | None = Field(None, ge=6, le=48)
    legend_font_size: int | None = Field(None, ge=6, le=48)
    # Legend
    legend_mode: Literal["outside", "inside"] | None = None
    legend_side: Literal["top", "bottom", "left", "right"] | None = Field(None, description="legend_mode outside: which side.")
    legend_inside_position: (
        Literal[
            "top_left", "top_center", "top_right", "center_left", "center", "center_right",
            "bottom_left", "bottom_center", "bottom_right", "custom",
        ]
        | None
    ) = Field(None, description="legend_mode inside: where in the plot ('custom' uses legend_custom_x/y).")
    legend_orientation: Literal["auto", "h", "v"] | None = None
    legend_align: Literal["start", "center", "end"] | None = None
    legend_columns: int | None = Field(None, ge=0, le=12)
    legend_row_gap: int | None = Field(None, ge=0, le=32)
    legend_gap: int | None = Field(None, ge=8, le=80)
    legend_bg: str | None = Field(None, pattern=HEX.pattern)
    legend_opacity: float | None = Field(None, ge=0, le=1)
    legend_border: bool | None = None
    legend_padding: int | None = Field(None, ge=0, le=32)
    legend_entry_width: int | None = Field(None, ge=0, le=600)
    export_transparent: bool | None = None
    legend_custom_x: float | None = Field(None, ge=0, le=1)
    legend_custom_y: float | None = Field(None, ge=0, le=1)
    # Titles and axes
    plot_title: str | None = Field(None, max_length=MAX_TITLE, description="A title above the plot; null or empty removes it.")
    x_title: str | None = Field(None, max_length=MAX_TITLE, description="Axis title; null or empty returns to the automatic title.")
    y_title: str | None = Field(None, max_length=MAX_TITLE)
    y2_title: str | None = Field(None, max_length=MAX_TITLE, description="Right axis title (the Cycles CE overlay).")
    x_axis: AxisStyle | None = None
    y_axis: AxisStyle | None = None
    y2_axis: AxisStyle | None = Field(None, description="Right axis (the Cycles CE overlay).")
    # Frame and background
    show_grid: bool | None = None
    show_zero_line: bool | None = None
    show_frame: bool | None = None
    frame_color: str | None = Field(None, pattern=HEX.pattern)
    frame_width: float | None = Field(None, ge=0, le=10)
    tick_marks: Literal["none", "outside", "inside"] | None = None
    plot_bgcolor: str | None = Field(None, pattern=HEX.pattern)
    paper_bgcolor: str | None = Field(None, pattern=HEX.pattern)

    @model_validator(mode="after")
    def _no_nulls(self):
        for name in self.model_fields_set:
            if getattr(self, name) is None and name not in _NULLABLE_TOP:
                raise ValueError(f"{name} cannot be null; omit it to leave it as it is.")
        for entry in self.series or []:
            for name in entry.model_fields_set:
                if getattr(entry, name) is None and name not in _NULLABLE_SERIES:
                    raise ValueError(f"series.{name} cannot be null; omit it to leave it as it is.")
        for axis_name in ("x_axis", "y_axis", "y2_axis"):
            axis = getattr(self, axis_name)
            if axis is None:
                continue
            for name in axis.model_fields_set - {"min", "max", "dtick"}:
                if getattr(axis, name) is None:
                    raise ValueError(f"{axis_name}.{name} cannot be null; omit it to leave it as it is.")
        if self.palette_colors is not None:
            if not self.palette_colors:
                raise ValueError("palette_colors needs at least one colour; use palette for a named one.")
            for color in self.palette_colors:
                if not HEX.match(color):
                    raise ValueError(f"palette_colors: '{color}' is not a #rrggbb colour.")
        return self


# ------------------------------------------------------------------- applying

_SIMPLE_FIELDS = (
    "line_width", "line_dash", "marker_mode", "marker_size", "marker_symbol", "marker_open",
    "individual_opacity", "band_opacity",
    "ce_line_width", "ce_line_dash", "ce_marker_mode", "ce_marker_size", "ce_marker_symbol", "ce_marker_open",
    "ce_opacity",
    "tick_font_size", "axis_title_size", "legend_font_size",
    "legend_mode", "legend_side", "legend_inside_position", "legend_orientation", "legend_custom_x",
    "legend_custom_y", "legend_entry_width",
    "legend_align", "legend_columns", "legend_row_gap", "legend_gap", "legend_bg", "legend_opacity", "legend_border", "legend_padding", "export_transparent",
    "show_grid", "show_zero_line", "show_frame", "frame_color", "frame_width", "tick_marks",
    "plot_bgcolor", "paper_bgcolor",
)  # fmt: skip
_TITLES = ("x_title", "y_title", "y2_title")


def series_key(sample: SampleRef, part: str | None) -> tuple[str, str | None]:
    """``(series_overrides key, colour-map key)`` of a sample's line in the app's identity grammar."""
    base = f"{'c' if sample.kind == 'cell' else 'g'}{sample.id}"
    if part == "ce":
        return f"{CE_KEY_PREFIX}{base}", base
    if part:
        return f"{base}|{part}", None
    return base, None


def _apply_axis_patch(name: str, current: dict, patch: AxisStyle) -> tuple[dict, str | None]:
    axis = dict(current)
    given = patch.model_fields_set
    if patch.auto:
        axis.update(mode="auto", min=None, max=None, tick_mode="auto", dtick=None, tick_count=None)
    if "type" in given:
        if patch.type == "log":
            axis["type"] = "log"
        else:
            axis.pop("type", None)
    if "min" in given:
        axis["min"] = patch.min
    if "max" in given:
        axis["max"] = patch.max
    if ("min" in given or "max" in given) and not patch.auto and (axis.get("min") is not None or axis.get("max") is not None):
        axis["mode"] = "manual"
    if "dtick" in given:
        if patch.dtick is None:
            axis.update(tick_mode="auto", dtick=None)
        else:
            axis.update(tick_mode="step", dtick=patch.dtick, tick_count=None)
    if axis.get("mode") == "manual" and axis.get("min") is None and axis.get("max") is None:
        axis["mode"] = "auto"
    low, high = axis.get("min"), axis.get("max")
    if axis.get("mode") == "manual" and low is not None and high is not None and low >= high:
        return axis, f"{name}: the minimum ({low:g}) must be smaller than the maximum ({high:g})."
    if axis.get("type") == "log" and axis.get("mode") == "manual" and any(
        limit is not None and limit <= 0 for limit in (low, high)
    ):
        return axis, f"{name}: a log axis needs positive limits."
    return axis, None


def _clean_title(value: str | None) -> str | None:
    if value is None:
        return None
    text = "".join(ch for ch in value if ch >= " " and ch != "\x7f").strip()
    return text or None


def _apply_series(style: dict, entry: SeriesStyle) -> str:
    key, color_key = series_key(entry.sample, entry.part)
    overrides = dict(style.get("series_overrides") or {})
    override = dict(overrides.get(key) or {})
    custom = dict(style["custom_colors"])
    ce_custom = dict(style["ce_custom_colors"])
    fields = entry.model_fields_set
    if entry.reset:
        override = {}
        custom.pop(key, None)
        ce_custom.pop(color_key or "", None)
    for field in _SERIES_OVERRIDE_FIELDS:
        if field in fields:
            value = getattr(entry, field)
            if value is None:
                override.pop(field, None)
            else:
                override[field] = value
    if "color" in fields and entry.color is not None:
        color = entry.color.lower()
        # The line's own colour outranks the sample colour; the sample colour also colours
        # what derives from it (a group's individual cells, a cell's CE line).
        override["color"] = color
        if color_key is not None:
            ce_custom[color_key] = color
        else:
            custom[key] = color
    if override:
        overrides[key] = override
    else:
        overrides.pop(key, None)
    style["series_overrides"] = overrides
    style["custom_colors"] = custom
    style["ce_custom_colors"] = ce_custom
    label = key
    return f"series {label}"


def apply_figure_style(base: dict | None, patch: FigureStyle, *, clear: bool = False) -> tuple[dict, list[str]]:
    """``(new full style, changed field names)``: ``patch`` over ``base`` (a stored style or None).

    The result is normalised and always carries ``export_settings_version`` 4.
    """
    style = normalize_style(None if clear else base)
    given = patch.model_fields_set
    changed: list[str] = ["all style fields reset to the app default"] if clear else []
    if "palette" in given or "palette_colors" in given:
        if patch.palette_colors is not None:
            style["palette"], style["palette_colors"] = "custom", [c.lower() for c in patch.palette_colors]
            changed.append("palette_colors")
        else:
            style["palette"], style["palette_colors"] = patch.palette, []
            changed.append("palette")
        style["palette_id"] = None
        # Applying a palette hands every series back to it (applyPaletteToStyle in the app).
        style["custom_colors"], style["ce_custom_colors"] = {}, {}
        overrides = {}
        for key, override in (style.get("series_overrides") or {}).items():
            kept = {k: v for k, v in override.items() if k != "color"}
            if kept:
                overrides[key] = kept
        style["series_overrides"] = overrides
    for field in _SIMPLE_FIELDS:
        if field in given:
            style[field] = getattr(patch, field)
            changed.append(field)
    for field in _TITLES:
        if field in given:
            style[field] = _clean_title(getattr(patch, field))
            changed.append(field)
    if "plot_title" in given:
        title = _clean_title(patch.plot_title)
        if title is None:
            style.pop("plot_title", None)
        else:
            style["plot_title"] = title
        changed.append("plot_title")
    for axis_name in ("x_axis", "y_axis", "y2_axis"):
        axis_patch = getattr(patch, axis_name)
        if axis_patch is None:
            continue
        style[axis_name], problem = _apply_axis_patch(axis_name, style[axis_name], axis_patch)
        if problem:
            raise ToolInputError(problem)
        changed.append(axis_name)
    for entry in patch.series or []:
        changed.append(_apply_series(style, entry))
    # Writes always carry version 4, or the app would reset every export_* field on read.
    style["export_settings_version"] = EXPORT_VERSION
    return style, changed


# ------------------------------------------------------------------- viewing

def view_style(style: dict | None) -> dict:
    """The effective style of a plot in ``FigureStyle`` terms (a stored style or None for the default)."""
    full = normalize_style(style)
    out: dict[str, Any] = {name: full.get(name) for name in ("palette", "palette_colors", *_SIMPLE_FIELDS)}
    out["plot_title"] = full.get("plot_title")
    for title in _TITLES:
        out[title] = full.get(title)
    for axis in ("x_axis", "y_axis", "y2_axis"):
        raw = full[axis]
        out[axis] = {
            "type": raw.get("type") or "linear",
            "auto": raw.get("mode") != "manual",
            "min": raw.get("min"),
            "max": raw.get("max"),
            "dtick": raw.get("dtick") if raw.get("tick_mode") == "step" else None,
        }
    series: dict[str, dict] = {}

    def entry_for(key: str) -> dict | None:
        match = _SERIES_KEY.match(key)
        if match is None:
            return None
        ce, letter, number, part = match.groups()
        entry = series.setdefault(
            key,
            {"sample": {"kind": "cell" if letter == "c" else "group", "id": int(number)}},
        )
        if ce:
            entry["part"] = "ce"
        elif part:
            entry["part"] = part
        return entry

    for key, override in (full.get("series_overrides") or {}).items():
        entry = entry_for(key)
        if entry is not None:
            entry.update({k: v for k, v in override.items() if k in _SERIES_OVERRIDE_FIELDS or k == "color"})
    for key, color in (full.get("custom_colors") or {}).items():
        entry = entry_for(key)
        if entry is not None:
            entry.setdefault("color", color)
    for key, color in (full.get("ce_custom_colors") or {}).items():
        entry = entry_for(f"{CE_KEY_PREFIX}{key}")
        if entry is not None:
            entry.setdefault("color", color)
    out["series"] = list(series.values())
    return out


def describe_changes(changed: list[str]) -> str:
    names = [name.replace("_", " ") for name in changed]
    shown = ", ".join(dict.fromkeys(names))
    return f"Styled the figure: {shown}" if shown else "Styled the figure (no visible change)"
