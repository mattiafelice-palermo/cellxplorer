"""MCP Time/Capacity tools (Spec 126.9): settings, values, the figure gate and the route share."""

import copy
import json
import os
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
from fastapi import FastAPI

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("CELLXPLORER_DATA", str(ROOT / ".test-cellxplorer"))
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT))

from app import config
from app.db import get_db
from app.models import Analysis
from app.routers import analyses as analyses_router
from app.routers import mcp as mcp_router
from app.services import (
    analysis_engine as engine,
    mcp_connector,
    mcp_families,
    mcp_render_queue,
    mcp_task_tools,
    mcp_tasks,
    mcp_time_capacity,
    mcp_tools,
    time_capacity_compute,
)
from tests import test_mcp_tasks as tasks_base

structured = tasks_base.structured
raw_request = tasks_base.raw_request
JSON = tasks_base.JSON


def call(db, tool, **arguments):
    return mcp_tools.call_tool(db, tool, arguments)


def message(result):
    return result["content"][0]["text"]


def nan(values):
    return np.array([np.nan if v is None else v for v in values], dtype=float)


class TimeCapacityBase(tasks_base.TasksBase):
    def setUp(self):
        super().setUp()
        self.addCleanup(mcp_connector.set_connector, self.db, policies={"work": "allow", "create": "ask"})
        mcp_connector.set_connector(self.db, policies={"work": "allow", "create": "allow"})

    def cell(self, name):
        return {"kind": "cell", "id": self.cells[name].id}

    def start_tc(self, names=("c1",), samples=None, **settings):
        return call(
            self.db, "start_task", title="TC task", family="time_capacity",
            samples=samples or [self.cell(n) for n in names], settings=settings,
        )

    def values(self, task, **extra):
        return structured(call(self.db, "get_task_values", task_id=task["task_id"], **extra))

    def route_result(self, spec, **options):
        """What the Time/Capacity route returns for the card's overview request of ``spec``."""
        scientific = time_capacity_compute.scientific_spec(spec)
        analysis = Analysis(title="route", spec=scientific)
        self.db.add(analysis)
        self.db.commit()
        self.addCleanup(lambda: (self.db.delete(analysis), self.db.commit()))
        body = {"spec": scientific, "viewport_width": 1200, "precision": "standard", "compact": True, **options}
        response = analyses_router.compute_time_capacity_analysis(
            analysis.id, analyses_router.ComputeRequest(**body), self.db
        )
        return json.loads(response.body)

    def task_spec(self, task):
        spec, _plot, _task = mcp_task_tools.task_spec_and_plot(self.db, task["task_id"])
        return spec


class SettingsTests(TimeCapacityBase):
    def refused(self, **settings):
        result = self.start_tc(**settings)
        self.assertTrue(result["isError"], settings)
        return message(result)

    def test_defaults_are_the_cards(self):
        task = structured(self.start_tc())
        plot = task["plots"][0]
        self.assertEqual(plot["family"], "time_capacity")
        settings = plot["settings"]
        self.assertEqual(
            (settings["view"], settings["x_axis"], settings["time_unit"], settings["display_mode"],
             settings["cycle_start"], settings["cycle_end"], settings["max_points_per_cell"],
             settings["smoothing_window"], settings["current_left"], settings["current_right"],
             settings["voltage_channels"], settings["derivative_phase"]),
            ("voltage_current", "time", "min", "consecutive", 1, 3, 4000, 7, "current_ma", "none", ["voltage"], "both"),
        )
        spec = self.task_spec(task)
        cfg = spec["computation"]["time_capacity"]
        card_default_keys = {
            "x_axis", "time_unit", "display_mode", "time_reference", "stacked", "current_left", "current_right",
            "electrode_area_cm2", "view", "derivative_phase", "derivative_specific", "derivative_absolute_discharge",
            "smoothing_window", "cycle_start", "cycle_end", "cycles", "max_points_per_cell", "voltage_channel",
            "voltage_channels",
        }
        self.assertEqual(set(cfg), card_default_keys)
        self.assertNotIn("balance", cfg)
        self.assertNotIn("cycle_pairing", spec["computation"])

    def test_the_cards_rules(self):
        self.assertIn("must be odd", self.refused(smoothing_window=8))
        self.assertIn("at most 101", self.refused(smoothing_window=103).replace("less than or equal to 101", "at most 101"))
        self.assertIn("x axis", self.refused(view="charge_balance", x_axis="capacity_mah_g"))
        self.assertIn("is before cycle_start", self.refused(cycle_start=9, cycle_end=3))
        self.assertIn("Unknown", message(self.start_tc(samples=[{"kind": "cell", "id": 99999}])))
        text = self.refused(unknown_setting=1)
        self.assertIn("unknown_setting", text)

    def test_mass_and_area_refusals_name_the_cell(self):
        group = [{"kind": "group", "id": self.group.id}]
        result = self.start_tc(samples=group, x_axis="capacity_mah_g")
        self.assertTrue(result["isError"])
        self.assertIn("Active mass is missing for cell 'cell-c2'", message(result))
        self.assertNotIn("'cell-c1'", message(result))
        self.assertFalse(self.start_tc(names=("c1",), x_axis="capacity_mah_g")["isError"])
        derivative = self.start_tc(samples=group, view="dqdv", derivative_specific=True)
        self.assertIn("Active mass is missing for cell 'cell-c2'", message(derivative))
        # The derivative per gram is only needed for the derivative views.
        self.assertFalse(self.start_tc(samples=group, view="voltage_current", derivative_specific=True)["isError"])
        for extra in ({"x_axis": "capacity_mah_cm2"}, {"current_left": "current_density"},
                      {"current_right": "current_density"}):
            result = self.start_tc(names=("c1", "c2"), **extra)
            self.assertTrue(result["isError"], extra)
            self.assertIn("Electrode area is missing for cell 'cell-c1'", message(result))
            self.assertIn("'cell-c2'", message(result))
            fixed = self.start_tc(names=("c1", "c2"), electrode_area_cm2=1.5, **extra)
            self.assertFalse(fixed["isError"], extra)

    def test_soc_needs_a_calibration_for_at_least_one_cell(self):
        text = self.refused(view="charge_balance", balance={"unit": "soc"})
        self.assertIn("No cell has an SOC calibration", text)
        foreign = self.start_tc(
            view="charge_balance",
            balance={"unit": "soc", "references": {str(self.cells["c2"].id): {"start_soc_pct": 10, "capacity_mah": 1}}},
        )
        self.assertIn(f"names cell {self.cells['c2'].id}", message(foreign))
        mass_basis = self.start_tc(
            view="charge_balance",
            balance={"unit": "soc", "references": {str(self.cells["c1"].id): {
                "start_soc_pct": 20, "basis": "mass", "mass_mg": 10, "specific_capacity_mah_g": 100}}},
        )
        self.assertFalse(mass_basis["isError"], mass_basis)
        bad_key = self.start_tc(view="charge_balance", balance={"references": {"abc": {"capacity_mah": 1}}})
        self.assertIn("cell IDs", message(bad_key))

    def test_update_merges_nested_balance_references(self):
        c1 = str(self.cells["c1"].id)
        task = structured(self.start_tc(
            view="charge_balance",
            balance={"unit": "soc", "references": {c1: {"start_soc_pct": 20, "capacity_mah": 2}}},
        ))
        updated = structured(call(
            self.db, "update_task", task_id=task["task_id"], expected_revision=1,
            settings={"balance": {"references": {c1: {"start_soc_pct": 30}}}},
        ))
        reference = updated["plots"][0]["settings"]["balance"]["references"][c1]
        self.assertEqual((reference["start_soc_pct"], reference["capacity_mah"]), (30, 2))
        self.assertIn("Changed the balance", updated["actions"][-1]["text"])

    def test_the_schema_names_the_family_settings(self):
        tools = {t["name"]: t for t in mcp_tools.list_tools()}
        defs = tools["start_task"]["inputSchema"]["$defs"]
        self.assertIn("TimeCapacitySettings", defs)
        self.assertIn("Continuous time", defs["TimeCapacitySettings"]["properties"]["time_reference"]["description"])
        self.assertIn("time_capacity", tools["start_task"]["inputSchema"]["properties"]["family"]["enum"])
        limit = tools["get_task_values"]["inputSchema"]["properties"]["max_points"]
        self.assertIn(mcp_time_capacity.MAX_POINTS, [o.get("maximum") for o in limit["anyOf"]])
        info = structured(call(self.db, "get_library_info"))
        self.assertIn("time_capacity", info["supported_families"])


class SpecRoundTripTests(TimeCapacityBase):
    def test_settings_to_spec_and_back(self):
        c1 = str(self.cells["c1"].id)
        settings = mcp_families.TimeCapacitySettings(
            view="charge_balance", x_axis="capacity_mah", time_unit="h", cycle_start=2, cycle_end=None, cycles=[4, 2],
            current_left="c_rate", current_right="current_ma", electrode_area_cm2=1.2, stacked=True,
            voltage_channels=["counter_potential", "voltage"], smoothing_window=9, max_points_per_cell=900,
            derivative_phase="charge", derivative_specific=True, derivative_absolute_discharge=False,
            cycle_pairing="charge_discharge",
            balance={"unit": "soc", "show_voltage": True, "references": {
                c1: {"start_soc_pct": 20, "basis": "mass", "mass_mg": 10, "specific_capacity_mah_g": 100}}},
        )
        samples = [mcp_families.SampleRef(kind="cell", id=self.cells["c1"].id)]
        spec = mcp_families.family_spec(self.db, "time_capacity", samples, settings, "T")
        cfg = spec["computation"]["time_capacity"]
        self.assertEqual(cfg["voltage_channels"], ["voltage", "counter_potential"])
        self.assertEqual(cfg["voltage_channel"], "voltage")
        self.assertEqual(cfg["cycles"], [2, 4])
        self.assertEqual(spec["computation"]["cycle_pairing"], "charge_discharge")
        self.assertEqual(spec["selection"]["entries"], [{"kind": "cell", "ref_id": self.cells["c1"].id}])
        plot = mcp_task_tools.build_plot(self.db, spec, "TC", "p", "time_capacity")
        self.assertEqual(plot["tab"], "time_capacity")
        back = mcp_families.settings_from_plot("time_capacity", plot, spec, [mcp_cycles_sample(self.cells["c1"].id)])
        expected = settings.model_dump()
        expected["voltage_channels"] = ["voltage", "counter_potential"]
        expected["cycles"] = [2, 4]
        self.assertEqual(back.model_dump(), expected)

    def test_a_plot_from_an_analysis_reads_as_the_engine_reads_it(self):
        cfg = {
            "view": "dqdv", "x_axis": "time", "smoothing_window": 8, "cycle_start": 1, "cycle_end": 3, "cycles": [1, None],
            "voltage_channel": "working_potential", "time_unit": "min", "max_points_per_cell": 500000,
        }
        spec = mcp_families.family_spec(
            self.db, "time_capacity", [mcp_cycles_sample(self.cells["c1"].id)], mcp_families.TimeCapacitySettings(), "T"
        )
        spec["computation"]["time_capacity"] = cfg
        plot = mcp_task_tools.build_plot(self.db, spec, "Old", "old", "time_capacity")
        settings = mcp_families.settings_from_plot("time_capacity", plot, spec, [])
        self.assertEqual((settings.smoothing_window, settings.cycles, settings.voltage_channels), (9, [1], ["working_potential"]))
        self.assertEqual(settings.max_points_per_cell, 500000)
        engine_view = engine.time_capacity_settings(spec["computation"])
        self.assertEqual(engine_view["smoothing_window"], 8)  # the engine evens it up itself

    def analysis_with_plot(self, mutate=None):
        samples = [mcp_cycles_sample(self.cells["c1"].id), mcp_cycles_sample(self.cells["c2"].id)]
        spec = mcp_families.family_spec(
            self.db, "time_capacity", samples,
            mcp_families.TimeCapacitySettings(view="dqdv", cycle_end=4, derivative_phase="charge", smoothing_window=11),
            "Saved",
        )
        plot = mcp_task_tools.build_plot(self.db, spec, "Saved dQ/dV", "tc-plot", "time_capacity")
        style = {
            "palette": "default", "custom_colors": {}, "line_width": 3,
            "cycle_shading": {"defaults": {"enabled": True, "mode": "lightness", "cycle_start": 1, "cycle_end": 4}},
            "series_overrides": {f"c{self.cells['c1'].id}": {"shades": {"enabled": True, "quantity": "cycle"}}},
        }
        plot["presentation"]["plot_style"] = copy.deepcopy(style)
        plot["presentation"]["plot_styles"] = {"time_capacity": copy.deepcopy(style)}
        plot["presentation"]["hidden_series_ids"] = ["time_capacity:c%d" % self.cells["c2"].id]
        plot["selection"]["exclusions"] = [{"cell_id": self.cells["c2"].id, "entry_kind": "cell", "entry_ref_id": self.cells["c2"].id}]
        if mutate:
            mutate(plot)
        spec["saved_plots"] = [plot]
        analysis = Analysis(title="Colleague", spec=spec)
        self.db.add(analysis)
        self.db.commit()
        self.addCleanup(lambda: (self.db.delete(analysis), self.db.commit()))
        return analysis, plot

    def test_start_task_from_analysis_keeps_what_the_model_cannot_express(self):
        analysis, plot = self.analysis_with_plot()
        before = copy.deepcopy(analysis.spec)
        task = structured(call(self.db, "start_task_from_analysis", analysis_id=analysis.id, plot_id="tc-plot"))
        settings = task["plots"][0]["settings"]
        self.assertEqual(task["plots"][0]["family"], "time_capacity")
        self.assertEqual((settings["view"], settings["cycle_end"], settings["derivative_phase"], settings["smoothing_window"]),
                         ("dqdv", 4, "charge", 11))
        kept = task["kept_from_analysis"]
        self.assertIn("presentation.plot_style", kept)
        self.assertIn("presentation.plot_styles", kept)
        self.assertIn("presentation.hidden_series_ids", kept)
        self.assertIn("selection.exclusions", kept)
        self.assertNotIn("computation.time_capacity", kept)
        # The shading survives into every spec the task builds, so its figure and its save show it.
        spec = self.task_spec(task)
        style = spec["presentation"]["plot_styles"]["time_capacity"]
        self.assertTrue(style["cycle_shading"]["defaults"]["enabled"])
        self.assertEqual(time_capacity_shades_quantities(spec), ["cycle"])
        self.assertEqual(spec["selection"]["exclusions"], plot["selection"]["exclusions"])
        self.assertEqual(self.db.get(Analysis, analysis.id).spec, before)
        saved = structured(call(
            self.db, "save_as_new_analysis", task_id=task["task_id"], title="Copy", request_id="request-0001",
        ))
        new = self.db.get(Analysis, saved["analysis_id"])
        copied = new.spec["saved_plots"][0]
        self.assertEqual(copied["tab"], "time_capacity")
        self.assertEqual(copied["computation"]["time_capacity"]["view"], "dqdv")
        self.assertEqual(copied["computation"]["time_capacity"]["smoothing_window"], 11)
        self.assertEqual(copied["presentation"]["plot_styles"]["time_capacity"]["cycle_shading"],
                         style["cycle_shading"])

    def test_a_balance_plot_with_a_reference_starts_a_task(self):
        c1 = self.cells["c1"].id

        def balance(plot):
            plot["computation"]["time_capacity"].update(
                view="charge_balance",
                balance={"unit": "soc", "show_voltage": True, "references": {
                    str(c1): {"start_soc_pct": 10.0, "basis": "measured", "capacity_mah": 2.0, "mass_mg": None}}},
            )

        analysis, _plot = self.analysis_with_plot(balance)
        task = structured(call(self.db, "start_task_from_analysis", analysis_id=analysis.id, plot_id="tc-plot"))
        reference = task["plots"][0]["settings"]["balance"]["references"][str(c1)]
        self.assertEqual((reference["start_soc_pct"], reference["capacity_mah"]), (10.0, 2.0))


def mcp_cycles_sample(cell_id):
    return mcp_families.SampleRef(kind="cell", id=cell_id)


def time_capacity_shades_quantities(spec):
    from app.services import time_capacity_shades

    return time_capacity_shades.requested_quantities(spec)


def by_cycle(trace, columns, by_phase=False):
    """``{(cycle[, phase]): {column: [...]}}`` of a route trace's rows, in order."""
    groups = {}
    for index, cycle in enumerate(trace["cycle"]):
        key = (cycle, trace["phase"][index] if by_phase else None)
        group = groups.setdefault(key, {name: [] for name in columns})
        for name in columns:
            group[name].append(trace[name][index])
    return groups


class ValueParityTests(TimeCapacityBase):
    """The assistant's values are the numbers the Time/Capacity route returns."""

    def check(self, names, settings, columns, series_columns, *, by_phase=False, group_ids=None, **extra):
        samples = [{"kind": "group", "id": self.group.id}] if group_ids else [self.cell(n) for n in names]
        task = structured(call(
            self.db, "start_task", title="Parity", family="time_capacity", samples=samples, settings=settings
        ))
        values = self.values(task, max_points=10000, **extra)
        route = self.route_result(self.task_spec(task))
        self.assertEqual(values["data_signature"], route["data_signature"], "one cache entry for the card and the assistant")
        expected_cells = [t for t in route["cell_traces"] if t["cycle"]]
        self.assertEqual([c["cell"]["id"] for c in values["cells"]], [t["cell_id"] for t in expected_cells])
        compared = 0
        for cell, trace in zip(values["cells"], expected_cells):
            groups = by_cycle(trace, columns, by_phase)
            kept = [(key, g) for key, g in groups.items() if series_columns[0](g) is not None]
            self.assertEqual([(s["cycle"], s.get("phase")) for s in cell["series"]],
                             [(k[0], k[1]) for k, _g in kept])
            for series, (_key, group) in zip(cell["series"], kept):
                for name, getter in series_columns[1].items():
                    want = getter(group, trace)
                    got = series[name]
                    self.assertEqual(len(got), len(want), name)
                    for a, b in zip(got, want):
                        if b is None:
                            self.assertIsNone(a)
                        else:
                            self.assertAlmostEqual(a, b, places=9)
                self.assertFalse(series["downsampled"])
                self.assertEqual(series["n_points"], len(series["x"]))
                compared += 1
        self.assertGreater(compared, 0)
        return task, values, route

    def vi_columns(self):
        return ["display_x", "voltage_v", "current_ma"]

    def test_voltage_and_current_against_time(self):
        task, values, route = self.check(
            ("c1",), {"cycle_end": 3},
            self.vi_columns(),
            (lambda g: g["voltage_v"], {
                "x": lambda g, t: g["display_x"],
                "voltage_v": lambda g, t: g["voltage_v"],
                "current": lambda g, t: g["current_ma"],
            }),
        )
        self.assertEqual(values["x"], {"label": "Time from the first selected cycle", "unit": "min"})
        self.assertEqual(values["y"]["voltage"], [{"channel": "voltage", "label": "Voltage", "unit": "V"}])
        self.assertEqual(values["y"]["current"], {"label": "Current", "unit": "mA"})
        series = values["cells"][0]["series"]
        self.assertEqual([s["cycle"] for s in series], [1, 2, 3])
        first = series[0]
        # The cycle facts come from the engine's exact pre-sampling spans.
        low, high = route["cell_traces"][0]["display_cycle_spans"]["1"]
        self.assertAlmostEqual(first["duration"]["value"], high - low, places=9)
        self.assertGreater(first["duration"]["value"], 0)
        self.assertEqual(first["x_range"], {"min": low, "max": high})
        self.assertEqual(first["duration"]["unit"], "min")
        self.assertEqual(first["voltage_range"], {"min": 3.1, "max": 3.5})
        self.assertNotIn("capacity_reached", first)
        self.assertEqual(route["settings"]["view"], "voltage_current")

    def test_current_units_and_a_capacity_axis(self):
        task, values, route = self.check(
            ("c1",), {"cycle_end": 2, "x_axis": "capacity_mah_g", "current_left": "c_rate",
                      "current_right": "current_density", "electrode_area_cm2": 2.0},
            self.vi_columns(),
            (lambda g: g["voltage_v"], {
                "x": lambda g, t: g["display_x"],
                "current": lambda g, t: [None if v is None else v / t["nominal_capacity_mah"] for v in g["current_ma"]],
                "current_right": lambda g, t: [None if v is None else v / 2.0 for v in g["current_ma"]],
            }),
        )
        self.assertEqual(values["x"], {"label": "Specific capacity", "unit": "mAh/g"})
        self.assertEqual(values["y"]["current"], {"label": "C-rate", "unit": "C"})
        self.assertEqual(values["y"]["current_right"], {"label": "Current density", "unit": "mA/cm²"})
        first = values["cells"][0]["series"][0]
        self.assertNotIn("capacity_reached", first)
        self.assertEqual(first["capacity_span"]["unit"], "mAh/g")
        # The span is the width of the cycle on the consecutive axis, not the running total.
        self.assertAlmostEqual(first["capacity_span"]["value"], first["x_range"]["max"] - first["x_range"]["min"])
        second = values["cells"][0]["series"][1]
        self.assertAlmostEqual(second["capacity_span"]["value"], second["x_range"]["max"] - second["x_range"]["min"])
        self.assertAlmostEqual(second["x_range"]["min"], first["x_range"]["max"])
        self.assertLess(second["capacity_span"]["value"], second["x_range"]["max"])

    def test_continuous_time_ignores_the_cycle_window(self):
        task = structured(self.start_tc(
            ("c1",), display_mode="consecutive", time_reference="test_start", cycle_start=2, cycle_end=2,
        ))
        values = self.values(task, max_points=10000)
        self.assertEqual(values["x"]["label"], "Test time")
        self.assertEqual(len(values["cells"][0]["series"]), 50)
        cfg = self.task_spec(task)["computation"]["time_capacity"]
        self.assertEqual((cfg["cycle_start"], cfg["cycle_end"]), (2, 2), "the saved window is kept in the plot")
        scientific = time_capacity_compute.scientific_spec(self.task_spec(task))
        self.assertEqual(scientific["computation"]["time_capacity"]["cycles"], [])
        self.assertIsNone(scientific["computation"]["time_capacity"]["cycle_start"])

    def test_overlap_modes_and_explicit_cycles(self):
        for mode in ("overlap_reset", "overlap_mirror"):
            task = structured(self.start_tc(("c1",), display_mode=mode, cycles=[2, 4]))
            values = self.values(task, max_points=10000)
            self.assertEqual(sorted({s["cycle"] for s in values["cells"][0]["series"]}), [2, 4], mode)
            route = self.route_result(self.task_spec(task))
            self.assertEqual(values["data_signature"], route["data_signature"])
            trace = route["cell_traces"][0]
            got = [x for s in values["cells"][0]["series"] for x in s["x"] if x is not None]
            want = [x for x in trace["display_x"] if x is not None]
            self.assertEqual(sorted(got), sorted(want), mode)
            self.assertNotIn("duration", values["cells"][0]["series"][0])  # a half-cycle clock is not a duration

    def test_incremental_capacity_and_differential_voltage_labels_and_empty_curves(self):
        # The synthetic recording holds constant voltage per step, so dQ/dV has no finite value
        # (the golden-corpus parity test checks real numbers); the tool says so instead of failing.
        for view, unit_y, x_label in (("dqdv", "mAh/V", "Voltage"), ("dvdq", "V/mAh", "Capacity")):
            task = structured(self.start_tc(("c1",), view=view, smoothing_window=3))
            values = self.values(task)
            self.assertEqual((values["y"]["unit"], values["x"]["label"]), (unit_y, x_label), view)
            self.assertEqual((values["smoothing_window"], values["derivative_phase"]), (3, "both"))
            self.assertEqual(values["cells"], [])
            self.assertIn("0 series", values["summary"])
            route = self.route_result(self.task_spec(task))
            self.assertEqual(values["data_signature"], route["data_signature"])
        specific = structured(self.start_tc(("c1",), view="dqdv", derivative_specific=True, derivative_phase="charge"))
        shaped = self.values(specific)
        self.assertEqual(shaped["y"]["unit"], "mAh/g/V")
        self.assertTrue(shaped["derivative_specific"])

    def test_derivative_curves_split_by_cycle_and_phase(self):
        rows = 8
        trace = {
            "cell_id": 1, "cell_name": "Cell A", "label": "Cell A", "group_id": None, "group_name": None,
            "cycle": [1, 1, 1, 1, 1, 1, 2, 2], "phase": ["charge"] * 3 + ["discharge"] * 3 + ["charge"] * 2,
            "derivative_x": [3.0, 3.1, 3.2, 4.0, 3.9, None, 3.0, 3.1],
            "derivative_y": [1.0, 2.0, 3.0, 5.0, 4.0, None, 7.0, None],
        }
        settings = mcp_families.TimeCapacitySettings(view="dqdv")
        shaped = mcp_time_capacity.shape_values({"cell_traces": [trace], "badges": []}, {"selection": {}}, settings)
        series = shaped["cells"][0]["series"]
        self.assertEqual([(s["cycle"], s["phase"]) for s in series], [(1, "charge"), (1, "discharge"), (2, "charge")])
        self.assertEqual(series[0]["x"], [3.0, 3.1, 3.2])
        self.assertEqual(series[1]["y"], [5.0, 4.0], "points without a finite pair are dropped")
        self.assertEqual(series[1]["y_range"], {"min": 4.0, "max": 5.0})
        self.assertEqual(series[2]["x"], [3.0])
        self.assertEqual(rows, len(trace["cycle"]))

    def test_charge_balance_in_mah_and_as_soc_with_a_mass_basis_reference(self):
        c1 = self.cells["c1"].id
        mah, _v, _r = self.check(
            ("c1",), {"view": "charge_balance", "cycle_end": 3},
            ["display_x", "charge_balance_mah", "cycle", "phase"][:3],
            (lambda g: g["charge_balance_mah"], {
                "x": lambda g, t: g["display_x"],
                "balance": lambda g, t: g["charge_balance_mah"],
            }),
        )
        self.assertEqual(_v["y"], {"label": "Charge balance", "unit": "mAh"})
        self.assertEqual(_v["cells"][0]["soc_basis"]["calibrated"], False)
        soc_settings = {
            "view": "charge_balance", "cycle_end": 3,
            "balance": {"unit": "soc", "references": {str(c1): {
                "start_soc_pct": 20, "basis": "mass", "mass_mg": 10, "specific_capacity_mah_g": 100}}},
        }
        task, values, route = self.check(
            ("c1",), soc_settings, ["display_x", "estimated_soc_pct"],
            (lambda g: g["estimated_soc_pct"], {
                "x": lambda g, t: g["display_x"],
                "balance": lambda g, t: g["estimated_soc_pct"],
            }),
        )
        basis = values["cells"][0]["soc_basis"]
        self.assertEqual(basis, {"calibrated": True, "start_soc_pct": 20.0, "capacity_at_100_pct_mah": 1.0, "basis": "mass"})
        self.assertEqual(values["y"], {"label": "Estimated SOC", "unit": "%"})
        # SOC = start + 100 x balance / (mass x specific capacity), as the engine computes it.
        trace = route["cell_traces"][0]
        for soc, balance in zip(trace["estimated_soc_pct"], trace["charge_balance_mah"]):
            if soc is not None:
                self.assertAlmostEqual(soc, 20 + 100 * balance / 1.0, places=3)
        # A group with an uncalibrated member shows only the calibrated one and says so.
        group = structured(call(
            self.db, "start_task", title="Group SOC", family="time_capacity",
            samples=[{"kind": "group", "id": self.group.id}], settings=soc_settings,
        ))
        shaped = self.values(group)
        self.assertEqual([c["cell"]["id"] for c in shaped["cells"]], [c1])

    def test_hidden_samples_are_reported_not_drawn(self):
        task = structured(self.start_tc(("c1", "c2")))
        with mock.patch.object(mcp_families, "cell_hidden", side_effect=lambda sel, cid, ctx=None: cid == self.cells["c2"].id):
            values = self.values(task)
        self.assertEqual([c["cell"]["id"] for c in values["cells"]], [self.cells["c1"].id])
        self.assertEqual(values["hidden_by_analysis"], 1)

    def test_library_names_and_no_paths_in_the_values(self):
        task = structured(self.start_tc(("c1", "c2")))
        self.assert_private(self.values(task))

    def test_the_action_log_names_the_calculation(self):
        task = structured(self.start_tc(("c1",)))
        self.values(task)
        log = structured(call(self.db, "get_task", task_id=task["task_id"]))["actions"]
        self.assertIn("Calculated Time/Capacity", log[-1]["text"])


class DownsamplingTests(TimeCapacityBase):
    def test_a_curve_is_capped_with_the_apps_sampler_and_says_so(self):
        task = structured(self.start_tc(("c1",), cycle_end=2))
        values = self.values(task, max_points=2)
        for series in values["cells"][0]["series"]:
            self.assertLessEqual(series["n_points"], 2)
            self.assertEqual(series["n_points"], len(series["x"]))
            self.assertTrue(series["downsampled"])
            self.assertEqual(series["n_source_points"], 4)
        self.assertTrue(values["downsampled"])
        self.assertIn("downsampled to at most 2 points per series", values["note"])
        self.assertIn("fewer cycles", values["note"])
        full = self.values(task)
        self.assertFalse(full["downsampled"])
        self.assertNotIn("note", full)
        self.assertEqual(full["max_points"], mcp_time_capacity.DEFAULT_MAX_POINTS)

    def test_max_points_is_bounded(self):
        task = structured(self.start_tc(("c1",)))
        for bad in (1, mcp_time_capacity.MAX_POINTS + 1):
            result = call(self.db, "get_task_values", task_id=task["task_id"], max_points=bad)
            self.assertTrue(result["isError"], bad)
        ok = call(self.db, "get_task_values", task_id=task["task_id"], max_points=mcp_time_capacity.MAX_POINTS)
        self.assertFalse(ok["isError"])

    def test_the_sampler_keeps_extremes_and_never_exceeds_the_cap(self):
        length = 50_000
        t = np.linspace(0, 1, length)
        voltage = 3.5 + 0.5 * np.sin(40 * t)
        voltage[12_345] = 5.0  # a narrow spike an even stride would drop
        voltage[40_001] = 2.0
        current = np.where(t < 0.5, 1.0, -1.0)
        for cap in (50, 300, 2000, 10_000):
            take = mcp_time_capacity.downsample([voltage, current], cap, voltage)
            self.assertLessEqual(len(take), cap, cap)
            self.assertEqual(take[0], 0)
            self.assertEqual(take[-1], length - 1)
            self.assertTrue(np.all(np.diff(take) > 0))
            if cap >= 300:
                self.assertEqual(voltage[take].max(), 5.0, cap)
                self.assertEqual(voltage[take].min(), 2.0, cap)
        self.assertEqual(len(mcp_time_capacity.downsample([voltage], 100_000, voltage)), length)

    def test_a_shaped_result_is_bounded_per_series_and_in_total(self):
        rows = 30_000
        trace = {
            "cell_id": 1, "cell_name": "Cell A", "label": "Cell A", "group_id": None, "group_name": None,
            "cycle": [1] * (rows // 2) + [2] * (rows // 2),
            "display_x": list(np.linspace(0, 100, rows)),
            "voltage_v": list(3.5 + 0.4 * np.sin(np.linspace(0, 80, rows))),
            "current_ma": [1.0] * rows, "nominal_capacity_mah": 2.0, "electrode_area_cm2": None,
            "display_cycle_spans": {"1": [0.0, 50.0], "2": [50.0, 100.0]},
        }
        result = {"cell_traces": [trace], "badges": []}
        settings = mcp_families.TimeCapacitySettings()
        shaped = mcp_time_capacity.shape_values(result, {"selection": {}}, settings, 1000)
        series = shaped["cells"][0]["series"]
        self.assertEqual([s["cycle"] for s in series], [1, 2])
        for item in series:
            self.assertLessEqual(item["n_points"], 1000)
            self.assertEqual(item["n_source_points"], rows // 2)
            self.assertTrue(item["downsampled"])
        self.assertAlmostEqual(series[0]["duration"]["value"], 50.0)
        # Many cycles are capped as a whole too.
        many = dict(trace, cycle=[i // 2 for i in range(rows)], display_cycle_spans={})
        capped = mcp_time_capacity.shape_values({"cell_traces": [many], "badges": []}, {"selection": {}}, settings, 10)
        self.assertEqual(len(capped["cells"][0]["series"]), mcp_time_capacity.MAX_SERIES)
        self.assertIn(f"first {mcp_time_capacity.MAX_SERIES} of", capped["note"])
        self.assertTrue(capped["series_capped"])


class GateConstantTests(unittest.TestCase):
    def test_the_gate_constant_is_on(self):
        self.assertIs(config.MCP_TIME_CAPACITY_FIGURES, True)


class FigureGateTests(TimeCapacityBase):
    """The gate is on since Spec 126.18; the off path stays covered with the gate patched off."""

    def setUp(self):
        super().setUp()
        gate = mock.patch.object(config, "MCP_TIME_CAPACITY_FIGURES", False)
        gate.start()
        self.addCleanup(gate.stop)
        self.app = FastAPI()
        self.app.include_router(mcp_router.router)
        self.app.dependency_overrides[get_db] = lambda: self.db

    def test_figures_are_refused_with_the_plain_message_and_nothing_is_queued(self):
        task = structured(self.start_tc(("c1",)))
        result = call(self.db, "render_figure", task_id=task["task_id"])
        self.assertTrue(result["isError"])
        self.assertIn("Figures for Time/Capacity are not available yet; the values are.", message(result))
        self.assertIn("get_task_values", message(result))
        self.assertEqual(mcp_render_queue._requests, {})
        snapshot = structured(call(self.db, "get_task", task_id=task["task_id"]))
        self.assertEqual(snapshot["state"], "ready", "a gated figure is not a failed task")
        self.assertIn("Time/Capacity figures are not available yet", snapshot["actions"][-1]["text"])
        # The values still work, and so do the other families' figures (queued, not refused).
        self.assertFalse(call(self.db, "get_task_values", task_id=task["task_id"])["isError"])
        with mock.patch.object(mcp_render_queue, "WAIT_FOR_WINDOW_SECONDS", 0.05):
            cycles = structured(call(
                self.db, "start_task", title="c", samples=[self.cell("c1")], settings={"cycle_end": 3}))
            refused = call(self.db, "render_figure", task_id=cycles["task_id"])
        self.assertNotIn("Time/Capacity", message(refused))

    def test_a_task_with_a_time_capacity_plot_names_the_plot(self):
        task = structured(call(
            self.db, "start_task", title="c", samples=[self.cell("c1")], settings={"cycle_end": 3}))
        two = structured(call(
            self.db, "add_task_plot", task_id=task["task_id"], expected_revision=1, family="time_capacity",
            name="Curves"))
        result = call(self.db, "render_figure", task_id=task["task_id"], plot_key="p2")
        self.assertIn("Figures for Time/Capacity are not available yet", message(result))
        self.assertEqual(two["plots"][1]["family"], "time_capacity")
        self.assertIn("Curves: Time/Capacity figures", structured(
            call(self.db, "get_task", task_id=task["task_id"]))["actions"][-1]["text"])

    def draw_with_window(self, task, body, results):
        """Serve one request like the app window: claim it, fetch the overview and the rows, upload."""
        def window():
            deadline = time.monotonic() + 5
            claimed = None
            while claimed is None and time.monotonic() < deadline:
                claimed = mcp_render_queue.try_claim()
                time.sleep(0.01)
            results["payload"] = claimed.app_payload()
            results["status"], data = raw_request(self.app, "GET", f"/api/mcp/render-queue/{claimed.id}/result")
            results["overview"] = json.loads(data)
            results["rows_status"], data = raw_request(
                self.app, "POST", f"/api/mcp/render-queue/{claimed.id}/figure-data", body=json.dumps(body).encode(),
                headers=JSON)
            results["rows"] = json.loads(data)
            mcp_render_queue.store_image(
                claimed.id, variant="full", data=b"\x89PNG-tc", content_type="image/png", width=1600, height=800)

        thread = threading.Thread(target=window)
        thread.start()
        self.addCleanup(thread.join)
        answer = call(self.db, "render_figure", task_id=task["task_id"], width_px=1600)
        thread.join()
        return answer

    def test_with_the_gate_on_the_window_gets_the_overview_and_the_full_detail_rows(self):
        task = structured(self.start_tc(("c1",), cycle_end=4))
        results = {}
        body = {"x_range": None, "max_points_per_cell": 1000}
        with mock.patch.object(config, "MCP_TIME_CAPACITY_FIGURES", True):
            answer = self.draw_with_window(task, body, results)
        self.assertFalse(answer["isError"], answer)
        self.assertEqual(results["payload"]["family"], "time_capacity")
        self.assertEqual(results["payload"]["plot"]["tab"], "time_capacity")
        self.assertEqual(results["status"], 200)
        self.assertEqual(results["overview"]["settings"]["view"], "voltage_current")
        self.assertTrue(results["overview"]["rendering"]["compact"])
        # The same overview the card's route returns for the plot (one cache entry).
        route = self.route_result(self.task_spec(task))
        self.assertEqual(results["overview"]["data_signature"], route["data_signature"])
        self.assertEqual(results["rows_status"], 200)
        rows = results["rows"]["cell_traces"][0]
        self.assertEqual(len(rows["cycle"]), 16)
        self.assertEqual(rows["display_x"], results["overview"]["cell_traces"][0]["display_x"])

    def test_the_rows_are_the_apps_own_figure_rows(self):
        task = structured(self.start_tc(("c1",), cycle_end=4))
        spec = self.task_spec(task)
        analysis = Analysis(title="route", spec=time_capacity_compute.scientific_spec(spec))
        self.db.add(analysis)
        self.db.commit()
        self.addCleanup(lambda: (self.db.delete(analysis), self.db.commit()))
        for x_range in (None, (1.0, 30.0)):
            request = analyses_router.TimeCapacityFigureExportRequest(
                spec=time_capacity_compute.scientific_spec(spec), x_range=x_range, max_points_per_cell=1000)
            route = json.loads(analyses_router.time_capacity_figure_export_data(analysis.id, request, self.db).body)
            mine = json.loads(json.dumps(time_capacity_compute.compute_figure_result(
                self.db, spec, None, x_range=x_range, max_points_per_cell=1000)))
            for payload in (route, mine):
                payload.pop("computed_at", None)
            self.assertEqual(mine, route)

    def test_the_rows_route_only_serves_a_claimed_time_capacity_request(self):
        mcp_connector.set_connector(self.db, enabled=True)
        cycles = structured(call(
            self.db, "start_task", title="c", samples=[self.cell("c1")], settings={"cycle_end": 3}))
        spec, plot, _ = mcp_task_tools.task_spec_and_plot(self.db, cycles["task_id"])
        request = mcp_render_queue.submit(
            task_id=cycles["task_id"], revision=1, spec=spec, plot=plot, result_key=None, fmt="png", width=800,
            height=None)
        path = f"/api/mcp/render-queue/{request.id}/figure-data"
        body = json.dumps({"x_range": None, "max_points_per_cell": 1000}).encode()
        self.assertEqual(raw_request(self.app, "POST", path, body=body, headers=JSON)[0], 404, "not claimed yet")
        claimed = mcp_render_queue.try_claim()
        self.assertEqual(claimed.id, request.id)
        self.assertEqual(raw_request(self.app, "POST", path, body=body, headers=JSON)[0], 409, "a Cycles request")
        bad = json.dumps({"x_range": None, "max_points_per_cell": 10}).encode()
        self.assertEqual(raw_request(self.app, "POST", path, body=bad, headers=JSON)[0], 422)
        mcp_connector.set_connector(self.db, enabled=False)
        self.assertEqual(raw_request(self.app, "POST", path, body=body, headers=JSON)[0], 403)


class SaveAndProvenanceTests(TimeCapacityBase):
    def test_a_time_capacity_only_save_pins_nothing_and_is_repeat_safe(self):
        task = structured(self.start_tc(("c1", "c2")))
        saved = structured(call(
            self.db, "save_as_new_analysis", task_id=task["task_id"], title="TC copy", request_id="request-tc-1"))
        again = structured(call(
            self.db, "save_as_new_analysis", task_id=task["task_id"], title="TC copy", request_id="request-tc-1"))
        self.assertTrue(again["already_saved"])
        self.assertEqual(saved["analysis_id"], again["analysis_id"])
        analysis = self.db.get(Analysis, saved["analysis_id"])
        self.assertEqual(analysis.provenance["sources"], [])
        self.assertEqual(analysis.provenance["mcp_save_request"]["request_id"], "request-tc-1")
        self.assertEqual([p["tab"] for p in analysis.spec["saved_plots"]], ["time_capacity"])

    def test_a_mixed_task_takes_the_pins_of_its_sourced_plots(self):
        mixed = structured(call(
            self.db, "start_task", title="mixed", samples=[self.cell("c1")], settings={"cycle_end": 3}))
        structured(call(
            self.db, "add_task_plot", task_id=mixed["task_id"], expected_revision=1, family="time_capacity",
            name="Curves"))
        saved = structured(call(
            self.db, "save_as_new_analysis", task_id=mixed["task_id"], title="Mixed", request_id="request-mixed-1"))
        analysis = self.db.get(Analysis, saved["analysis_id"])
        self.assertEqual([s["cell_id"] for s in analysis.provenance["sources"]], [self.cells["c1"].id])
        self.assertEqual([p["tab"] for p in analysis.spec["saved_plots"]], ["cycles", "time_capacity"])


if __name__ == "__main__":
    unittest.main()
