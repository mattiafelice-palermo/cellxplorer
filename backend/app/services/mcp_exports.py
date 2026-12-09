"""Tables for the MCP value exports (Spec 126.11, D13).

``export_values`` writes what ``get_task_values`` returns, as a CSV or XLSX file. This module
only turns that shaped result into rows; it reads nothing and writes nothing itself. Cycles
values share one cycle column and get one column per series. The other families have a
separate x per series, so each series contributes its own columns, side by side. Units are in
the headers. A header that starts like a spreadsheet formula is made inert.
"""

from __future__ import annotations

import csv
import io
import re
from typing import Any

_UNITS = {
    "capacity_mah": "mAh",
    "capacity_mah_g": "mAh/g",
    "capacity_mah_cm2": "mAh/cm²",
    "retention_pct": "%",
    "current_ma": "mA",
    "current_ma_g": "mA/g",
    "current_ma_cm2": "mA/cm²",
    "rate_c": "C",
    "voltage_v": "V",
    "time_h": "h",
}
_LABELS = {
    "capacity_mah": "Capacity",
    "capacity_mah_g": "Specific capacity",
    "capacity_mah_cm2": "Areal capacity",
    "retention_pct": "Capacity retention",
    "current_ma": "Current",
    "current_ma_g": "Specific current",
    "current_ma_cm2": "Areal current",
    "rate_c": "Rate",
    "voltage_v": "Voltage",
    "time_h": "Time",
    "cycle": "Cycle",
    "occurrence": "Occurrence",
}
_FORMULA_START = re.compile(r"^[=+\-@\t\r]")
MAX_ROWS = 1_000_000


def safe_text(text: Any) -> str:
    """Text for a header cell: library names are data, so one that looks like a formula is quoted."""
    value = " ".join(str(text).split())
    return "'" + value if _FORMULA_START.match(value) else value


def with_unit(label: str, unit: str | None) -> str:
    # Some quantity labels already name their unit ("Capacity retention / SoH (%)").
    if not unit or label.rstrip().endswith(f"({unit})"):
        return label
    return f"{label} ({unit})"


def _key_header(key: str) -> str:
    return with_unit(_LABELS.get(key, key.replace("_", " ").capitalize()), _UNITS.get(key))


class Table:
    """Columns of equal length filled left to right, then written row by row."""

    def __init__(self) -> None:
        self.headers: list[str] = []
        self.columns: list[list[Any]] = []

    def add(self, header: str, values: list[Any]) -> None:
        taken = set(self.headers)
        name, number = safe_text(header), 1
        while name in taken:
            number += 1
            name = f"{safe_text(header)} #{number}"
        self.headers.append(name)
        self.columns.append(list(values))

    def rows(self) -> list[list[Any]]:
        length = max((len(c) for c in self.columns), default=0)
        return [[c[i] if i < len(c) else None for c in self.columns] for i in range(length)]


# ------------------------------------------------------------------- cycles


def _cycles_table(data: dict) -> Table:
    quantity = data.get("quantity") or {}
    label, unit = quantity.get("label") or "Value", quantity.get("unit")
    series: list[tuple[str, str, dict[int, Any]]] = []  # (name, header, {cycle: value})

    def add_block(name: str, block: dict) -> None:
        points = block.get("points") or []
        series.append((name, with_unit(f"{name} – {label}", unit), {p["cycle"]: p.get("value") for p in points}))
        if any(p.get("original_cycle") is not None for p in points):
            series.append((name, f"{name} – Original cycle", {p["cycle"]: p.get("original_cycle") for p in points}))
        if any(p.get("fec") is not None for p in points):
            series.append((name, f"{name} – Equivalent full cycles", {p["cycle"]: p.get("fec") for p in points}))
        for key, text, unit_text in (("band_low", "lower band", unit), ("band_high", "upper band", unit), ("n", "cells", None)):
            if any(p.get(key) is not None for p in points):
                series.append((name, with_unit(f"{name} – {text}", unit_text), {p["cycle"]: p.get(key) for p in points}))
        ce = block.get("coulombic_efficiency_pct")
        if ce:
            series.append((name, f"{name} – Coulombic efficiency (%)", {int(p["cycle"]): p.get("value") for p in ce}))

    for sample in data.get("samples") or []:
        name = str(sample.get("name") or sample.get("kind") or "sample")
        if sample.get("kind") == "cell":
            add_block(name, sample)
            continue
        if sample.get("mean"):
            add_block(f"{name} (mean)", sample["mean"])
        for member in sample.get("members") or []:
            add_block(f"{name} / {member.get('name')}", member)
    cycles = sorted({cycle for _n, _h, values in series for cycle in values})
    table = Table()
    table.add("Cycle", cycles)
    for _name, header, values in series:
        table.add(header, [values.get(cycle) for cycle in cycles])
    return table


# --------------------------------------------------------- the other families


def _add_series(table: Table, prefix: str, arrays: list[tuple[str, list]]) -> None:
    for header, values in arrays:
        table.add(f"{prefix} – {header}" if prefix else header, values)


def _lines_table(data: dict) -> Table:
    quantity = data.get("quantity") or {}
    y_header = with_unit(quantity.get("label") or "Value", quantity.get("unit"))
    x_header = str(data.get("x_axis") or "x").capitalize()
    table = Table()
    for line in data.get("lines") or []:
        points = line.get("points") or []
        name = " / ".join(
            str(v) for v in ((line.get("cell") or {}).get("name"), line.get("segment"), line.get("label")) if v
        )
        _add_series(table, name, [(x_header, [p.get("x") for p in points]), (y_header, [p.get("value") for p in points])])
    return table


def _curves_table(data: dict) -> Table:
    x = data.get("x") or {}
    y = data.get("y") or {}
    table = Table()
    for curve in data.get("curves") or []:
        points = curve.get("points") or []
        name = " / ".join(str(v) for v in ((curve.get("cell") or {}).get("name"), curve.get("label")) if v)
        _add_series(
            table,
            name,
            [
                (with_unit(x.get("label") or "x", x.get("unit")), [p.get("x") for p in points]),
                (with_unit(y.get("label") or "y", y.get("unit")), [p.get("y") for p in points]),
            ],
        )
    return table


def _blocks_table(data: dict) -> Table:
    table = Table()
    for block in data.get("blocks") or []:
        points = block.get("points") or []
        keys: list[str] = []
        for point in points:
            keys.extend(k for k in point if k not in keys)
        name = f"{(block.get('cell') or {}).get('name')} / {block.get('direction')}"
        _add_series(table, name, [(_key_header(k), [p.get(k) for p in points]) for k in keys])
    return table


def _time_capacity_table(data: dict) -> Table:
    x = data.get("x") or {}
    y = data.get("y") or {}
    view = data.get("view")
    table = Table()
    for cell in data.get("cells") or []:
        for entry in cell.get("series") or []:
            name = f"{(cell.get('cell') or {}).get('name')} / cycle {entry.get('cycle')}"
            if entry.get("phase"):
                name += f" {entry['phase']}"
            arrays: list[tuple[str, list]] = [(with_unit(x.get("label") or "x", x.get("unit")), entry.get("x") or [])]
            if view in ("dqdv", "dvdq"):
                arrays.append((with_unit(y.get("label") or "y", y.get("unit")), entry.get("y") or []))
            elif view == "charge_balance":
                arrays.append((with_unit(y.get("label") or "Balance", y.get("unit")), entry.get("balance") or []))
                if entry.get("voltage_v") is not None:
                    arrays.append(("Voltage (V)", entry["voltage_v"]))
            else:
                if entry.get("voltage_v") is not None:
                    arrays.append(("Voltage (V)", entry["voltage_v"]))
                for channel, values in (entry.get("voltage_v_by_channel") or {}).items():
                    arrays.append((f"Voltage {channel} (V)", values))
                current = y.get("current") or {}
                if entry.get("current") is not None:
                    arrays.append((with_unit(current.get("label") or "Current", current.get("unit")), entry["current"]))
                right = y.get("current_right") or {}
                if entry.get("current_right") is not None:
                    arrays.append((with_unit(right.get("label") or "Current", right.get("unit")), entry["current_right"]))
                # Spec 131 Part A: the display-only CV current keeps its origin in the header.
                for key in ("derived_cv_current", "derived_cv_current_right"):
                    if entry.get(key) is not None:
                        meta = y.get(key) or {}
                        arrays.append((with_unit(meta.get("label") or "CV current", meta.get("unit")), entry[key]))
            _add_series(table, name, arrays)
    return table


def values_table(family: str, data: dict) -> Table:
    """The table of a ``get_task_values`` result of ``family``."""
    if family == "cycles":
        table = _cycles_table(data)
    elif family in ("steps", "dcir"):
        table = _lines_table(data)
    elif family == "chargeability":
        table = _curves_table(data)
    elif family == "rate_capability":
        table = _blocks_table(data)
    else:
        table = _time_capacity_table(data)
    return table


# --------------------------------------------------------------------- files


def to_csv(table: Table) -> bytes:
    """UTF-8 with a byte-order mark, so Excel reads units such as Ω and ² correctly."""
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer, lineterminator="\r\n")
    writer.writerow(table.headers)
    writer.writerows(table.rows())
    return buffer.getvalue().encode("utf-8-sig")


def to_xlsx(table: Table, sheet: str = "Values") -> bytes:
    from openpyxl import Workbook

    workbook = Workbook(write_only=True)
    worksheet = workbook.create_sheet(sheet)
    worksheet.append(table.headers)
    for row in table.rows():
        worksheet.append(row)
    output = io.BytesIO()
    workbook.save(output)
    return output.getvalue()


def row_count(table: Table) -> int:
    return max((len(c) for c in table.columns), default=0)
