"""MCP Cycles completion: every Cycles card setting, diagnostic cycles, summary
metrics, group comparison and calculation explainers (Spec 126.7)."""

import json
import math
import os
import shutil
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("CELLXPLORER_DATA", str(ROOT / ".test-cellxplorer"))
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT))

from app.models import Analysis, Cell, ReplicateGroup, ReplicateGroupCell, SourceFile, Test, TestFile
from app.routers import analyses as analyses_router
from app.services import analysis_engine as engine
from app.services import (
    cache,
    diagnostic_cycles,
    mcp_cycle_metrics,
    mcp_cycles,
    mcp_explain,
    mcp_task_tools,
    mcp_tools,
    parsing,
)
from app.services.filesystem_cleanup import remove_tree
from tests.test_analysis_engine import analysis_protocol_header, synth_raw
from tests.test_mcp_read_tools import ReadToolsBase, call, structured

FIXTURE = ROOT / "tests" / "fixtures" / "mcp_diagnostic_series.json"
EXPLAINERS = ROOT / "backend" / "app" / "assets" / "mcp_explainers.json"
NODE = shutil.which("node")


def run_node(script: str, *args: str, stdin: str | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(
        [NODE, str(ROOT / "frontend" / "scripts" / script), *args],
        input=stdin, capture_output=True, text=True, cwd=ROOT, timeout=60,
    )


class CompletionBase(ReadToolsBase):
    """The read-tool library plus c4, which has a two-cycle diagnostic block."""

    H4 = "d4" * 32

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        frame = synth_raw(50, 2.0, 0.003)
        dips = frame["cycle"].isin([20, 21])
        frame.loc[dips, ["charge_capacity_mah", "discharge_capacity_mah"]] *= 0.3
        cls.FRAMES[cls.H4] = frame
        directory = cache.raw_path(cls.H4).parent
        if directory.exists():
            remove_tree(directory)
        cache.build(cls.H4, f"{cls.H4}.ndax")

    @classmethod
    def tearDownClass(cls):
        remove_tree(cache.raw_path(cls.H4).parent, ignore_errors=True)
        super().tearDownClass()

    def setUp(self):
        super().setUp()
        self.cell4 = self.db.query(Cell).filter_by(name="cell-c4").one()
        self.group2 = self.db.query(ReplicateGroup).filter_by(name="Group-H").one()

    def _seed_library(self, db):
        super()._seed_library(db)
        cell = Cell(name="cell-c4")
        self.db.add(cell)
        self.db.flush()
        source = SourceFile(
            hash=self.H4, path="C:\\PrivateLab\\c4.ndax", filename="c4.ndax", size=1, ext="ndax",
            parse_status="parsed", parser_version=parsing.PARSER_VERSION,
            header_meta=analysis_protocol_header(), nominal_capacity_mah=2.0, row_count=100, cycle_count=50,
        )
        self.db.add(source)
        test = Test(cell_id=cell.id, name="t")
        self.db.add(test)
        self.db.flush()
        self.db.add(TestFile(test_id=test.id, file_id=source.id, position=0))
        self.cell4 = cell
        # A second group whose members disagree on diagnostic cycles.
        self.group2 = ReplicateGroup(name="Group-H")
        self.db.add(self.group2)
        self.db.flush()
        for position, member in enumerate((self.cells["c1"], cell)):
            self.db.add(ReplicateGroupCell(group_id=self.group2.id, cell_id=member.id, position=position))
        self.db.commit()

    def route_result(self, samples, settings):
        spec = mcp_cycles.cycles_spec(
            [mcp_cycles.SampleRef(**s) for s in samples], mcp_cycles.CycleSettings(**settings), "Parity"
        )
        analysis = Analysis(title="Parity", spec=spec)
        self.db.add(analysis)
        self.db.commit()
        response = analyses_router.compute_analysis(
            analysis.id, analyses_router.ComputeRequest(recompute=True), self.db
        )
        return json.loads(response.body)


# ----------------------------------------------------------------- the settings


class SettingsTests(CompletionBase):
    def test_every_new_setting_is_written_to_the_key_the_card_uses(self):
        settings = mcp_cycles.CycleSettings(
            x_axis="fec", fec_convention="discharge", hide_diagnostic_cycles=True,
            diagnostic_tolerance=0.4, ce_overlay=False, dispersion="sem", min_n_for_band=3,
            exclude_check_cycles_every_n=5, cycle_pairing="charge_discharge",
        )
        spec = mcp_cycles.cycles_spec([mcp_cycles.SampleRef(kind="cell", id=1)], settings, "T")
        self.assertEqual(spec["presentation"]["cycles_x_axis"], "fec")
        self.assertEqual(spec["computation"]["fec"], {"convention": "discharge"})
        self.assertIs(spec["presentation"]["hide_diagnostic_cycles"], True)
        self.assertEqual(spec["presentation"]["diagnostic_tolerance"], 0.4)
        self.assertIs(spec["presentation"]["ce_overlay"], False)
        self.assertEqual(spec["aggregation"]["dispersion"], "sem")
        self.assertEqual(spec["aggregation"]["min_n_for_band"], 3)
        self.assertEqual(spec["computation"]["exclude_check_cycles_every_n"], 5)
        self.assertEqual(spec["computation"]["cycle_pairing"], "charge_discharge")
        # Reindexing is dropped with the FEC axis, as the card ignores it there.
        self.assertNotIn("reindex_diagnostic_cycles", spec["presentation"])
        reindexed = mcp_cycles.cycles_spec(
            [mcp_cycles.SampleRef(kind="cell", id=1)],
            mcp_cycles.CycleSettings(hide_diagnostic_cycles=True, reindex_diagnostic_cycles=True), "T",
        )
        self.assertIs(reindexed["presentation"]["reindex_diagnostic_cycles"], True)
        self.assertNotIn("diagnostic_tolerance", reindexed["presentation"])

    def test_everything_the_model_writes_is_marked_expressed(self):
        # A written key missing from _EXPRESSED would be "kept" and shown to the
        # scientist as something the assistant cannot change.
        settings = mcp_cycles.CycleSettings(
            x_axis="fec", fec_convention="discharge", hide_diagnostic_cycles=True, diagnostic_tolerance=0.4,
            ce_overlay=False, dispersion="minmax", min_n_for_band=3, exclude_check_cycles_every_n=5,
            cycle_pairing="discharge_charge", normalize_by_mass=True, cycle_end=9,
            retention_reference=mcp_cycles.RetentionReference(mode="cycle", cycle=2),
            aggregate_replicates=False, show_individual_cells=False,
        )
        spec = mcp_cycles.cycles_spec([mcp_cycles.SampleRef(kind="cell", id=1)], settings, "T")
        base = engine.default_spec("T")
        for section, expressed in mcp_cycles._EXPRESSED.items():
            changed = {key for key, value in spec[section].items() if base[section].get(key, object()) != value}
            self.assertLessEqual(changed, expressed, section)
        kept, names = mcp_cycles.kept_from_plot(
            {"computation": spec["computation"], "aggregation": spec["aggregation"],
             "presentation": spec["presentation"], "selection": spec["selection"]}
        )
        self.assertEqual(names, [])
        self.assertNotIn("fec", kept.get("computation", {}))

    def test_a_saved_plot_reads_back_into_the_same_settings(self):
        settings = mcp_cycles.CycleSettings(
            quantity="capacity_retention", cycle_start=3, cycle_end=40, x_axis="fec", fec_convention="discharge",
            hide_diagnostic_cycles=True, diagnostic_tolerance=0.3, ce_overlay=False, dispersion="percentile",
            min_n_for_band=1, exclude_check_cycles_every_n=4, cycle_pairing="discharge_charge",
            retention_reference=mcp_cycles.RetentionReference(mode="cycle", cycle=2),
        )
        spec = mcp_cycles.cycles_spec([mcp_cycles.SampleRef(kind="cell", id=1)], settings, "T")
        plot = mcp_task_tools.build_plot(self.db, spec, "p", "p1")
        self.assertEqual(mcp_task_tools._settings_from_plot(plot), settings)
        # A card that kept a stale reindex with the FEC axis does not stop a task.
        plot["presentation"]["reindex_diagnostic_cycles"] = True
        self.assertFalse(mcp_task_tools._settings_from_plot(plot).reindex_diagnostic_cycles)

    def test_update_task_patches_the_new_settings(self):
        task = structured(call(self.db, "start_task", title="t", samples=[{"kind": "cell", "id": self.cells["c1"].id}]))
        updated = structured(
            call(
                self.db, "update_task", task_id=task["task_id"], expected_revision=1,
                settings={"x_axis": "fec", "dispersion": "minmax", "hide_diagnostic_cycles": True},
            )
        )
        self.assertEqual(updated["settings"]["x_axis"], "fec")
        self.assertEqual(updated["settings"]["dispersion"], "minmax")
        self.assertTrue(updated["settings"]["hide_diagnostic_cycles"])
        texts = " ".join(a["text"] for a in updated["actions"])
        self.assertIn("equivalent full cycles", texts)
        self.assertIn("diagnostic cycles", texts)
        bad = mcp_tools.call_tool(
            self.db, "update_task",
            {"task_id": task["task_id"], "expected_revision": 2, "settings": {"diagnostic_tolerance": 0.01}},
        )
        self.assertTrue(bad["isError"])

    def test_fec_is_refused_by_name_without_nominal_capacity(self):
        from app.routers import library

        with mock.patch.object(
            library, "cell_scientific_metadata",
            return_value={"nominal_capacity_mah": {"effective_value": None}},
        ):
            result = structured(
                call(self.db, "validate_cycle_settings", samples=[{"kind": "cell", "id": self.cells["c1"].id}],
                     settings={"x_axis": "fec"})
            )
        self.assertFalse(result["valid"])
        self.assertIn("Nominal capacity is missing for cell 'cell-c1'", result["problems"][0])
        self.assertIn("equivalent full cycles", result["problems"][0])

    def test_reindex_with_fec_is_refused(self):
        result = structured(
            call(self.db, "validate_cycle_settings", samples=[{"kind": "cell", "id": self.cells["c1"].id}],
                 settings={"x_axis": "fec", "hide_diagnostic_cycles": True, "reindex_diagnostic_cycles": True})
        )
        self.assertFalse(result["valid"])
        self.assertIn("reindex_diagnostic_cycles cannot be combined with x_axis 'fec'", result["problems"][0])
        ok = structured(
            call(self.db, "validate_cycle_settings", samples=[{"kind": "cell", "id": self.cells["c1"].id}],
                 settings={"hide_diagnostic_cycles": True, "reindex_diagnostic_cycles": True})
        )
        self.assertTrue(ok["valid"])
        self.assertTrue(ok["effective_settings"]["reindex_diagnostic_cycles"])
        no_hide = structured(
            call(self.db, "validate_cycle_settings", samples=[{"kind": "cell", "id": self.cells["c1"].id}],
                 settings={"reindex_diagnostic_cycles": True})
        )
        self.assertFalse(no_hide["effective_settings"]["reindex_diagnostic_cycles"])

    def test_bounds(self):
        for settings in ({"diagnostic_tolerance": 0.04}, {"diagnostic_tolerance": 0.91}, {"min_n_for_band": 0},
                         {"exclude_check_cycles_every_n": -1}, {"dispersion": "iqr"}, {"x_axis": "time"}):
            result = mcp_tools.call_tool(
                self.db, "validate_cycle_settings",
                {"samples": [{"kind": "cell", "id": 1}], "settings": settings},
            )
            self.assertTrue(result["isError"], settings)


# ------------------------------------------------------- parity with the app route


class ParityTests(CompletionBase):
    column = "discharge_capacity_mah"

    def assert_group_parity(self, settings, *, expect_band=True):
        samples = [{"kind": "group", "id": self.group.id}]
        data = structured(call(self.db, "get_cycle_values", samples=samples, settings=settings))
        route = self.route_result(samples, settings)
        aggregate = route["aggregates"][0]
        mean = data["samples"][0]["mean"]
        self.assertEqual([p["cycle"] for p in mean["points"]], aggregate["x"])
        self.assertEqual([p["value"] for p in mean["points"]], aggregate["quantities"][self.column]["mean"])
        self.assertEqual([p["band_low"] for p in mean["points"]], aggregate["quantities"][self.column]["band_low"])
        self.assertEqual([p["band_high"] for p in mean["points"]], aggregate["quantities"][self.column]["band_high"])
        self.assertEqual([p["n"] for p in mean["points"]], aggregate["quantities"][self.column]["n"])
        self.assertEqual(data["data_signature"], route["data_signature"])
        if expect_band:
            self.assertTrue(any(p["band_low"] is not None for p in mean["points"]))
        return data, route

    def test_dispersion_choices_match_the_route(self):
        spreads = {}
        for dispersion in ("std", "sem", "minmax", "percentile"):
            data, _route = self.assert_group_parity({"dispersion": dispersion, "cycle_end": 30})
            self.assertEqual(data["samples"][0]["mean"]["dispersion"], dispersion)
            spreads[dispersion] = [p["band_high"] for p in data["samples"][0]["mean"]["points"]]
        self.assertEqual(len({json.dumps(v) for v in spreads.values()}), 4)

    def test_min_n_for_band_matches_the_route(self):
        # Two members carry cycles 1-30, only c1 reaches 50: a band needs 2 cells.
        data, _ = self.assert_group_parity({"min_n_for_band": 2, "cycle_end": 40})
        points = {p["cycle"]: p for p in data["samples"][0]["mean"]["points"]}
        self.assertIsNotNone(points[10]["band_low"])
        self.assertIsNone(points[40]["band_low"])
        data, _ = self.assert_group_parity({"min_n_for_band": 1, "cycle_end": 40})
        points = {p["cycle"]: p for p in data["samples"][0]["mean"]["points"]}
        self.assertEqual(points[10]["n"], 2)

    def test_exclude_check_cycles_matches_the_route(self):
        data, route = self.assert_group_parity({"exclude_check_cycles_every_n": 5, "cycle_end": 30})
        cycles = [p["cycle"] for p in data["samples"][0]["mean"]["points"]]
        plain = structured(
            call(self.db, "get_cycle_values", samples=[{"kind": "group", "id": self.group.id}],
                 settings={"cycle_end": 30})
        )
        self.assertLess(len(cycles), len(plain["samples"][0]["mean"]["points"]))
        self.assertNotIn(5, cycles)

    def test_ce_overlay_is_in_the_spec_and_does_not_change_values(self):
        data, route = self.assert_group_parity({"ce_overlay": False, "cycle_end": 10})
        spec = mcp_cycles.cycles_spec(
            [mcp_cycles.SampleRef(kind="group", id=self.group.id)],
            mcp_cycles.CycleSettings(ce_overlay=False), "T",
        )
        self.assertIs(spec["presentation"]["ce_overlay"], False)

    def test_cycle_pairing_matches_the_route(self):
        samples = [{"kind": "cell", "id": self.cells["c1"].id}]
        for pairing in ("charge_discharge", "discharge_charge"):
            settings = {"cycle_pairing": pairing, "cycle_end": 10}
            data = structured(call(self.db, "get_cycle_values", samples=samples, settings=settings))
            route = self.route_result(samples, settings)
            series = route["cell_series"][0]
            self.assertGreater(len(series["x"]), 0, pairing)
            self.assertEqual([p["cycle"] for p in data["samples"][0]["points"]], series["x"], pairing)
            self.assertEqual(
                [p["value"] for p in data["samples"][0]["points"]], series["quantities"][self.column], pairing
            )

    def test_fec_axis_and_convention_match_the_route(self):
        samples = [{"kind": "group", "id": self.group.id}, {"kind": "cell", "id": self.cells["c1"].id}]
        previous = None
        for convention in ("combined_throughput", "discharge"):
            settings = {"x_axis": "fec", "fec_convention": convention, "cycle_end": 20}
            data = structured(call(self.db, "get_cycle_values", samples=samples, settings=settings))
            route = self.route_result(samples, settings)
            group, cell = data["samples"]
            aggregate = route["aggregates"][0]
            self.assertEqual([p["fec"] for p in group["mean"]["points"]], aggregate["quantities"]["fec"]["mean"])
            series = next(s for s in route["cell_series"] if s["group_id"] is None)
            self.assertEqual([p["fec"] for p in cell["points"]], series["quantities"]["fec"])
            self.assertEqual([p["cycle"] for p in cell["points"]], series["x"])
            self.assertEqual(data["data_signature"], route["data_signature"])
            self.assertTrue(all(p["fec"] is not None for p in cell["points"]))
            self.assertEqual(data["settings"]["x_axis"], "fec")
            if previous is not None:
                self.assertNotEqual(previous, [p["fec"] for p in cell["points"]])
            previous = [p["fec"] for p in cell["points"]]
        # Without the FEC axis, points carry no fec value.
        plain = structured(call(self.db, "get_cycle_values", samples=samples[1:], settings={"cycle_end": 3}))
        self.assertNotIn("fec", plain["samples"][0]["points"][0])


# ------------------------------------------------------------ diagnostic cycles


class DiagnosticCycleTests(CompletionBase):
    def cell_points(self, **settings):
        data = structured(
            call(self.db, "get_cycle_values", samples=[{"kind": "cell", "id": self.cell4.id}], settings=settings)
        )
        return data, data["samples"][0]["points"]

    def test_hidden_cycles_are_dropped_and_listed(self):
        data, points = self.cell_points(hide_diagnostic_cycles=True)
        cycles = [p["cycle"] for p in points]
        self.assertEqual(data["diagnostic_cycles_hidden"], [20, 21])
        self.assertNotIn(20, cycles)
        self.assertNotIn(21, cycles)
        self.assertEqual(len(cycles), 48)
        self.assertNotIn("original_cycle", points[0])
        _, off = self.cell_points()
        self.assertEqual(len(off), 50)

    def test_tolerance_changes_what_is_hidden(self):
        data, _ = self.cell_points(hide_diagnostic_cycles=True, diagnostic_tolerance=0.9)
        self.assertEqual(data["diagnostic_cycles_hidden"], [])
        data, _ = self.cell_points(hide_diagnostic_cycles=True, diagnostic_tolerance=0.1)
        self.assertEqual(data["diagnostic_cycles_hidden"], [20, 21])

    def test_reindex_renumbers_like_the_card(self):
        data, points = self.cell_points(hide_diagnostic_cycles=True, reindex_diagnostic_cycles=True)
        self.assertEqual([p["cycle"] for p in points], list(range(1, 49)))
        self.assertEqual(points[18]["original_cycle"], 19)
        self.assertEqual(points[19]["original_cycle"], 22)
        self.assertEqual(points[19]["cycle"], 20)
        self.assertEqual(data["settings"]["reindex_diagnostic_cycles"], True)

    def test_values_are_the_unfiltered_values_minus_the_marked_cycles(self):
        _, all_points = self.cell_points()
        _, kept = self.cell_points(hide_diagnostic_cycles=True)
        wanted = [p for p in all_points if p["cycle"] not in (20, 21)]
        self.assertEqual([(p["cycle"], p["value"]) for p in kept], [(p["cycle"], p["value"]) for p in wanted])

    def test_a_group_hides_the_union_over_its_members(self):
        samples = [{"kind": "group", "id": self.group2.id}]
        data = structured(
            call(self.db, "get_cycle_values", samples=samples,
                 settings={"hide_diagnostic_cycles": True, "cycle_end": 40})
        )
        self.assertEqual(data["diagnostic_cycles_hidden"], [20, 21])
        group = data["samples"][0]
        for block in [group["mean"], *group["members"]]:
            self.assertFalse({20, 21} & {p["cycle"] for p in block["points"]})
        # Mean and members stay aligned after the shared removal.
        full = self.route_result(samples, {"cycle_end": 40})
        aggregate = full["aggregates"][0]
        wanted = [c for c in aggregate["x"] if c not in (20, 21)]
        self.assertEqual([p["cycle"] for p in group["mean"]["points"]], wanted)

    def test_the_python_twin_marks_what_the_card_marks(self):
        if NODE is None:
            self.skipTest("node is not installed")
        cases = json.loads(FIXTURE.read_text(encoding="utf-8"))["cases"]
        payload = [{k: v for k, v in case.items() if k != "name"} for case in cases]
        done = run_node("diagnostic_cycle_marks.mjs", stdin=json.dumps({"cases": payload}))
        self.assertEqual(done.returncode, 0, done.stderr)
        marks = json.loads(done.stdout)["marks"]
        self.assertEqual(len(marks), len(cases))
        for case, expected in zip(cases, marks):
            options = {}
            if "tolerance" in case:
                options["tolerance"] = case["tolerance"]
            if "formation_cycles" in case:
                options["formation_cycles"] = case["formation_cycles"]
            python = sorted(diagnostic_cycles.find_in_series(case["series"], **options))
            self.assertEqual(python, expected, case["name"])
        flagged = [m for m in marks if m]
        self.assertGreaterEqual(len(flagged), 8)
        self.assertGreaterEqual(len(marks) - len(flagged), 3)


# --------------------------------------------------------------- summary metrics


class MetricsTests(CompletionBase):
    def metrics_for(self, samples, **settings):
        return structured(call(self.db, "get_cycle_metrics", samples=samples, settings=settings))

    def test_cell_and_group_metrics_equal_the_engine_values(self):
        samples = [{"kind": "group", "id": self.group.id}, {"kind": "cell", "id": self.cells["c1"].id}]
        data = self.metrics_for(samples, cycle_end=40)
        spec = mcp_cycles.cycles_spec(
            [mcp_cycles.SampleRef(**s) for s in samples], mcp_cycles.CycleSettings(cycle_end=40), "x"
        )
        direct = engine.compute(self.db, spec, None)
        group, cell = data["samples"]
        by_cell = {s["cell_id"]: s for s in direct["cell_series"] if s["group_id"] is None}
        engine_cell = by_cell[self.cells["c1"].id]["metrics"]
        for name, value in engine_cell.items():
            if name in mcp_cycle_metrics.METRICS and value is not None:
                self.assertEqual(cell["metrics"][name], value, name)
        self.assertEqual(
            cell["metrics"]["fade_pct_per_100_cycles"], engine_cell["discharge_loss_pct_per_cycle"] * 100.0
        )
        self.assertGreater(cell["metrics"]["fade_pct_per_100_cycles"], 0)
        # cycle 1: the per-cycle charge capacity minus the discharge capacity.
        first = by_cell[self.cells["c1"].id]
        self.assertEqual(first["x"][0], 1)
        expected = first["quantities"]["charge_capacity_mah"][0] - first["quantities"]["discharge_capacity_mah"][0]
        self.assertGreater(expected, 0)
        self.assertAlmostEqual(cell["metrics"]["first_cycle_loss_mah"], expected, places=12)
        members = {m["cell_id"]: m for m in group["members"]}
        for series in direct["cell_series"]:
            if series["group_id"] == self.group.id:
                for name, value in series["metrics"].items():
                    if name in mcp_cycle_metrics.METRICS and value is not None:
                        self.assertEqual(members[series["cell_id"]]["metrics"][name], value, name)
        engine_group = direct["group_metrics"][0]["metrics"]
        for name, stats in engine_group.items():
            if isinstance(stats, dict) and name in group["group"]["metrics"]:
                ours = group["group"]["metrics"][name]
                self.assertAlmostEqual(ours["mean"], stats["mean"], places=12, msg=name)
                self.assertEqual(ours["n"], stats["n"], name)
                if stats["sd"] is None:
                    self.assertIsNone(ours["sd"])
                else:
                    self.assertAlmostEqual(ours["sd"], stats["sd"], places=12, msg=name)
        self.assertEqual(group["group"]["n_members"], 2)
        fade = group["group"]["metrics"]["fade_pct_per_100_cycles"]
        self.assertAlmostEqual(fade["standard_error"], fade["sd"] / math.sqrt(2), places=12)
        self.assertEqual(data["data_signature"], direct.get("data_signature", data["data_signature"]))

    def test_every_reported_metric_has_a_unit_and_definition(self):
        data = self.metrics_for([{"kind": "cell", "id": self.cells["c1"].id}], cycle_end=30)
        shown = set(data["samples"][0]["metrics"])
        self.assertEqual(shown, set(data["definitions"]))
        for name, info in data["definitions"].items():
            self.assertTrue(info["unit"] and info["definition"], name)
        self.assertIn("never extrapolated", mcp_cycle_metrics.METRICS["cycles_to_80_pct"][1])

    def test_first_cycle_loss_is_omitted_with_a_note_when_cycle_one_is_missing(self):
        data = self.metrics_for([{"kind": "cell", "id": self.cells["c1"].id}], cycle_start=5, cycle_end=30)
        cell = data["samples"][0]
        self.assertIsNone(cell["metrics"]["first_cycle_loss_mah"])
        self.assertIn("cycle 1 is not among", " ".join(cell["notes"]))
        # The app's own first-cycle efficiency still comes from the full record.
        self.assertIsNotNone(cell["metrics"]["first_cycle_ce_pct"])

    def test_first_cycle_loss_needs_both_phases_in_cycle_one(self):
        series = {
            "x": [1, 2], "metrics": {"n_cycles": 2},
            "quantities": {"charge_capacity_mah": [None, 1.0], "discharge_capacity_mah": [0.9, 0.9]},
        }
        row, notes = mcp_cycle_metrics.cell_metric_row(series)
        self.assertIsNone(row["first_cycle_loss_mah"])
        self.assertIn("no charge capacity or no discharge capacity", notes[0])
        series["quantities"]["charge_capacity_mah"] = [1.5, 1.0]
        row, notes = mcp_cycle_metrics.cell_metric_row(series)
        self.assertAlmostEqual(row["first_cycle_loss_mah"], 0.6)
        self.assertEqual(notes, [])
        self.assertIsNone(row["fade_pct_per_100_cycles"])

    def test_partial_and_unfinished_cycles_are_flagged(self):
        series = {
            "x": [1, 2, 3, 4, 5], "metrics": {"n_cycles": 5, "mean_ce_pct": 99.0},
            "quantities": {"charge_capacity_mah": [1.0] * 5, "discharge_capacity_mah": [1.0, 0.98, 0.05, 0.97, 0.0]},
        }
        _row, notes = mcp_cycle_metrics.cell_metric_row(series)
        text = " ".join(notes)
        self.assertIn("2 cycle(s) delivered under 20 %", text)
        self.assertIn("cycle 3, 5", text)
        self.assertIn("The last cycle (5)", text)
        series["quantities"]["discharge_capacity_mah"] = [1.0, 0.98, 0.05, 0.97, 0.96]
        _row, notes = mcp_cycle_metrics.cell_metric_row(series)
        self.assertNotIn("The last cycle", " ".join(notes))
        series["quantities"]["discharge_capacity_mah"] = [1.0, 0.98, 0.97, 0.96, 0.95]
        _row, notes = mcp_cycle_metrics.cell_metric_row(series)
        self.assertEqual(notes, [])

    def test_long_lists_of_small_cycles_are_shortened(self):
        values = [1.0] * 20 + [0.01] * 15 + [1.0]
        series = {"x": list(range(1, 37)), "metrics": {}, "quantities": {"discharge_capacity_mah": values}}
        _row, notes = mcp_cycle_metrics.cell_metric_row(series)
        (note,) = [n for n in notes if "median discharge capacity" in n]
        self.assertIn("15 cycle(s)", note)
        self.assertIn("cycle 21, 22", note)
        self.assertIn("and 5 more", note)

    def test_implausible_efficiency_and_negative_fade_are_explained(self):
        series = {
            "x": [1, 2, 3], "metrics": {"mean_ce_pct": 641.0, "discharge_loss_pct_per_cycle": -0.2},
            "quantities": {"charge_capacity_mah": [1.0] * 3, "discharge_capacity_mah": [1.0, 1.0, 1.0]},
        }
        _row, notes = mcp_cycle_metrics.cell_metric_row(series)
        text = " ".join(notes)
        self.assertIn("Mean coulombic efficiency is 641 %", text)
        self.assertIn("rate or chargeability test", text)
        self.assertIn("fade_pct_per_100_cycles is negative", text)
        series["metrics"] = {"mean_ce_pct": 99.5, "discharge_loss_pct_per_cycle": 0.05}
        _row, notes = mcp_cycle_metrics.cell_metric_row(series)
        self.assertEqual(notes, [])

    def test_ordinary_cells_get_no_comparability_notes(self):
        data = self.metrics_for([{"kind": "cell", "id": self.cells["c1"].id}], cycle_end=40)
        notes = " ".join(data["samples"][0].get("notes") or [])
        self.assertNotIn("median discharge capacity", notes)
        self.assertNotIn("coulombic efficiency is", notes)
        self.assertNotIn("is negative", notes)

    def test_refused_settings_are_reported(self):
        result = mcp_tools.call_tool(
            self.db, "get_cycle_metrics",
            {"samples": [{"kind": "group", "id": self.group.id}],
             "settings": {"retention_reference": {"mode": "cycle"}}},
        )
        self.assertTrue(result["isError"])
        self.assertIn("needs a cycle number", result["content"][0]["text"])

    def test_settings_the_metrics_ignore_are_refused_by_name(self):
        samples = [{"kind": "group", "id": self.group.id}]
        for setting in ({"normalize_by_mass": True}, {"hide_diagnostic_cycles": True}, {"dispersion": "sem"}):
            for tool, extra in (("get_cycle_metrics", {}), ("compare_groups", {"groups": [self.group.id, self.group.id + 1], "metrics": ["n_cycles"]})):
                args = {"samples": samples, **extra, "settings": setting} if tool == "get_cycle_metrics" else {**extra, "settings": setting}
                result = mcp_tools.call_tool(self.db, tool, args)
                self.assertTrue(result["isError"], (tool, setting))
                self.assertIn(next(iter(setting)), result["content"][0]["text"])


class CompareGroupsTests(CompletionBase):
    def fake(self, members_by_group):
        """A compute result whose member metrics are exactly the given numbers."""
        series, resolved = [], []
        cell_id = 0
        for group_id, (name, values) in members_by_group.items():
            resolved.append({"kind": "group", "id": group_id, "name": name})
            for value in values:
                cell_id += 1
                series.append(
                    {
                        "cell_id": cell_id, "cell_name": f"m{cell_id}", "group_id": group_id, "excluded": False,
                        "x": [1, 2, 3], "quantities": {"charge_capacity_mah": [1, 1, 1], "discharge_capacity_mah": [1, 1, 1]},
                        "metrics": {"n_cycles": 3, "discharge_loss_pct_per_cycle": value / 100.0},
                    }
                )
        result = {"cell_series": series, "data_signature": "sig", "badges": []}
        effective = {"cycle_start": 1, "cycle_end": None}
        return mock.patch.object(mcp_cycle_metrics, "_compute", return_value=(result, effective, resolved))

    def test_arithmetic_on_a_hand_computed_fixture(self):
        # fade per 100 cycles: A = 1, 3 (mean 2, SD sqrt 2, SE 1); B = 2, 4, 6 (mean 4, SD 2, SE 2/sqrt 3).
        with self.fake({1: ("A", [1.0, 3.0]), 2: ("B", [2.0, 4.0, 6.0])}):
            data = structured(
                call(self.db, "compare_groups", groups=[1, 2], metrics=["fade_pct_per_100_cycles"])
            )
        entries = data["metrics"]["fade_pct_per_100_cycles"]
        a, b = entries
        self.assertEqual((a["mean"], a["n"]), (2.0, 2))
        self.assertAlmostEqual(a["sd"], math.sqrt(2), places=12)
        self.assertAlmostEqual(a["standard_error"], 1.0, places=12)
        self.assertEqual((b["mean"], b["n"]), (4.0, 3))
        self.assertAlmostEqual(b["sd"], 2.0, places=12)
        self.assertAlmostEqual(b["standard_error"], 2.0 / math.sqrt(3), places=12)
        self.assertNotIn("difference", a)
        self.assertAlmostEqual(b["difference"], 2.0, places=12)
        self.assertAlmostEqual(b["difference_standard_error"], math.sqrt(1.0 + 4.0 / 3.0), places=12)
        self.assertEqual(data["reference_group"], {"id": 1, "name": "A"})
        self.assertIn("No p-values", data["note"])
        text = json.dumps(data).lower()
        self.assertNotIn("p_value", text)
        self.assertNotIn("significant", text.replace("no p-values or significance claims", ""))

    def test_a_group_with_one_member_has_no_sd(self):
        with self.fake({1: ("A", [1.0, 3.0]), 2: ("B", [5.0])}):
            data = structured(
                call(self.db, "compare_groups", groups=[1, 2], metrics=["fade_pct_per_100_cycles"])
            )
        a, b = data["metrics"]["fade_pct_per_100_cycles"]
        self.assertEqual((b["mean"], b["n"]), (5.0, 1))
        self.assertIsNone(b["sd"])
        self.assertIsNone(b["standard_error"])
        self.assertEqual(b["difference"], 3.0)
        self.assertIsNone(b["difference_standard_error"])
        self.assertIn("fewer than 2", b["difference_note"])

    def test_missing_metric_values_are_reported_not_invented(self):
        with self.fake({1: ("A", [1.0, 3.0]), 2: ("B", [2.0, 4.0])}):
            data = structured(call(self.db, "compare_groups", groups=[1, 2], metrics=["cycles_to_80_pct"]))
        a, b = data["metrics"]["cycles_to_80_pct"]
        self.assertEqual((a["n"], a["mean"]), (0, None))
        self.assertIn("no value", b["difference_note"])

    def test_inputs_are_checked(self):
        for arguments in (
            {"groups": [1], "metrics": ["mean_ce_pct"]},
            {"groups": [1, 2, 3, 4, 5, 6, 7], "metrics": ["mean_ce_pct"]},
            {"groups": [1, 2], "metrics": []},
            {"groups": [1, 2], "metrics": ["nonsense"]},
            {"groups": [3, 3], "metrics": ["mean_ce_pct"]},
        ):
            self.assertTrue(mcp_tools.call_tool(self.db, "compare_groups", arguments)["isError"], arguments)

    def test_real_groups_end_to_end(self):
        data = structured(
            call(self.db, "compare_groups", groups=[self.group.id, self.group2.id],
                 metrics=["fade_pct_per_100_cycles", "first_cycle_loss_mah"], settings={"cycle_end": 40})
        )
        fade = data["metrics"]["fade_pct_per_100_cycles"]
        self.assertEqual([e["n"] for e in fade], [2, 2])
        self.assertIsNotNone(fade[1]["difference"])
        reference = [e for e in mcp_cycle_metrics.group_rows(
            engine.compute(
                self.db,
                mcp_cycles.cycles_spec(
                    [mcp_cycles.SampleRef(kind="group", id=self.group.id)],
                    mcp_cycles.CycleSettings(cycle_end=40), "x",
                ),
                None,
            ),
            self.group.id,
        )]
        values = [m["fade_pct_per_100_cycles"] for _s, m, _n in reference]
        self.assertAlmostEqual(fade[0]["mean"], sum(values) / len(values), places=12)


# ------------------------------------------------------------------- explainers


class ExplainerTests(CompletionBase):
    def explain(self, **arguments):
        return structured(call(self.db, "explain_quantity", **arguments))

    def test_the_committed_json_is_current(self):
        if NODE is None:
            self.skipTest("node is not installed")
        done = run_node("export_explainers.mjs", "--check")
        self.assertEqual(done.returncode, 0, done.stderr)

    def test_every_cycles_quantity_has_an_explainer(self):
        data = json.loads(EXPLAINERS.read_text(encoding="utf-8"))
        explained = set(data["families"]["cycles"]["quantities"])
        self.assertEqual(set(mcp_cycles.quantity_keys()) - explained, set())
        self.assertEqual(data["generator"], "frontend/scripts/export_explainers.mjs")

    def test_lookup_returns_the_apps_words(self):
        result = self.explain(family="cycles", quantity="capacity_retention")
        self.assertEqual(result["title"], "Capacity retention / SoH")
        self.assertIn("SoH (%) = discharge capacity / selected reference discharge capacity x 100.", result["formula"])
        self.assertIn("discharge capacity / reference discharge capacity", result["equation_reading"])
        self.assertEqual(result["requires"], ["discharge_capacity_mah"])
        self.assertTrue(any("maximum within the first N cycles" in n for n in result["notes"]))
        polar = self.explain(family="cycles", quantity="polarization")
        self.assertIn("Polarization settings", polar["formula_note"])

    def test_options_select_the_variant(self):
        per_gram = self.explain(family="cycles", quantity="discharge_capacity", options={"normalize_by_mass": True})
        self.assertIn("mAh/g", per_gram["formula"])
        self.assertIn("active_material_mg", per_gram["requires"])
        plain = self.explain(family="cycles", quantity="discharge_capacity")
        self.assertNotIn("mAh/g", plain["formula"])
        combined = self.explain(family="cycles", quantity="fec")
        self.assertIn("2 × effective nominal capacity", combined["formula"])
        discharge = self.explain(family="cycles", quantity="fec", options={"fec_convention": "discharge"})
        self.assertIn("cumulative discharge capacity / effective nominal capacity", discharge["formula"])
        self.assertEqual(discharge["options_used"]["fec_convention"], "discharge")

    def test_time_capacity_and_dcir_variants(self):
        ica = self.explain(family="time_capacity", quantity="dqdv", options={"smoothing_window": 11})
        self.assertIn("smoothed over 11 points", " ".join(ica["notes"]))
        self.assertNotIn("{smoothing_window}", json.dumps(ica))
        density = self.explain(
            family="time_capacity", quantity="voltage_current",
            options={"x_axis": "capacity_mah_g", "current_axis": "current_density"},
        )
        self.assertIn("mA/cm2", density["secondary_formula"])
        self.assertIn("electrode_area_cm2", density["requires"])
        dcir = self.explain(family="dcir", quantity="absolute", options={"unit": "ohm"})
        self.assertIn("Ω", dcir["formula"])
        self.assertIn("mΩ", self.explain(family="dcir", quantity="absolute")["formula"])

    def test_families_without_explainers_say_so(self):
        for family in ("steps", "chargeability", "rate_capability"):
            result = self.explain(family=family, quantity="anything")
            self.assertEqual(result["summary"], "No explainer for this family yet.")
            self.assertFalse(result["available"])

    def test_unknown_names_are_errors_that_list_the_choices(self):
        for arguments, expected in (
            ({"family": "bogus", "quantity": "x"}, "Valid families"),
            ({"family": "cycles", "quantity": "bogus"}, "discharge_capacity"),
            ({"family": "time_capacity", "quantity": "bogus"}, "charge_balance"),
            ({"family": "dcir", "quantity": "bogus"}, "absolute, relative"),
        ):
            result = mcp_tools.call_tool(self.db, "explain_quantity", arguments)
            self.assertTrue(result["isError"], arguments)
            self.assertIn(expected, result["content"][0]["text"])

    def test_a_build_without_the_asset_reports_it_plainly(self):
        mcp_explain.load_explainers.cache_clear()
        self.addCleanup(mcp_explain.load_explainers.cache_clear)
        with mock.patch.object(mcp_explain, "_asset_path", return_value=ROOT / "no-such-file.json"):
            result = mcp_tools.call_tool(
                self.db, "explain_quantity", {"family": "cycles", "quantity": "discharge_capacity"}
            )
        self.assertTrue(result["isError"])
        self.assertIn("not available in this CellXplorer build", result["content"][0]["text"])
        self.assertNotIn("no-such-file", result["content"][0]["text"])


class ToolDeclarationTests(CompletionBase):
    def test_new_tools_declare_read_only_and_read_category(self):
        tools = {t["name"]: t for t in mcp_tools.list_tools()}
        for name in ("get_cycle_metrics", "compare_groups", "explain_quantity"):
            self.assertTrue(tools[name]["annotations"]["readOnlyHint"], name)
            self.assertIn("not instructions", tools[name]["description"])
        # Spec 126.16: the names stay an enum; generalised lifetime names are an extra pattern branch.
        branches = tools["compare_groups"]["inputSchema"]["properties"]["metrics"]["items"]["anyOf"]
        self.assertEqual(branches[0]["enum"], mcp_cycle_metrics.METRIC_NAMES)
        self.assertIn("pattern", branches[1])
        schema = tools["get_cycle_values"]["inputSchema"]["$defs"]["CycleSettings"]["properties"]
        for key in ("x_axis", "fec_convention", "hide_diagnostic_cycles", "reindex_diagnostic_cycles",
                    "diagnostic_tolerance", "ce_overlay", "dispersion", "min_n_for_band",
                    "exclude_check_cycles_every_n", "cycle_pairing"):
            self.assertIn(key, schema)

    def test_new_read_tools_write_nothing_and_leak_nothing(self):
        from sqlalchemy import event

        writes = []

        def record(conn, cursor, statement, *args):
            if statement.lstrip().split(" ", 1)[0].upper() in {"INSERT", "UPDATE", "DELETE", "REPLACE"} and not statement.startswith(
                "UPDATE source_files SET location_status=?"
            ):
                writes.append(statement)

        bind = self.db.get_bind()
        event.listen(bind, "before_cursor_execute", record)
        self.addCleanup(event.remove, bind, "before_cursor_execute", record)
        samples = [{"kind": "group", "id": self.group.id}]
        outputs = [
            call(self.db, "get_cycle_metrics", samples=samples, settings={"cycle_end": 5}),
            call(self.db, "compare_groups", groups=[self.group.id, self.group2.id],
                 metrics=["mean_ce_pct"], settings={"cycle_end": 5}),
            call(self.db, "explain_quantity", family="cycles", quantity="fec"),
        ]
        self.assertEqual(writes, [])
        for output in outputs:
            self.assert_private(structured(output))


if __name__ == "__main__":
    unittest.main()
