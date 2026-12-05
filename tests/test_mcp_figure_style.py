"""MCP figure style, presets and saved-plot redraw (Spec 126.10)."""

import copy
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("CELLXPLORER_DATA", str(ROOT / ".test-cellxplorer"))
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT))

from app import config
from app.models import Analysis
from app.routers import mcp as mcp_router
from app.routers import settings as settings_router
from app.services import mcp_connector, mcp_render_queue, mcp_style, mcp_task_tools, mcp_tasks, mcp_tools
from tests import test_mcp_tasks as tasks_base
from tests.test_mcp_connector import asgi_request

call = tasks_base.call
structured = tasks_base.structured
NODE = shutil.which("node")
GROUPS_JSON = ROOT / "backend" / "app" / "assets" / "mcp_style_groups.json"


def run_node(*args, payload=None):
    return subprocess.run(
        [NODE, str(ROOT / "frontend" / "scripts" / "export_style_groups.mjs"), *args],
        input=json.dumps(payload) if payload is not None else None,
        capture_output=True, text=True, cwd=ROOT, timeout=60,
    )


def node_json(*args, payload):
    done = run_node(*args, payload=payload)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


class StyleBase(tasks_base.TasksBase):
    def setUp(self):
        super().setUp()
        self.addCleanup(mcp_connector.set_connector, self.db, policies={"work": "allow", "create": "ask"})
        mcp_connector.set_connector(self.db, policies={"work": "allow", "create": "allow"})

    def set_style(self, task, style, revision=None, **extra):
        return call(
            self.db, "set_figure_style", task_id=task["task_id"],
            expected_revision=revision or task["revision"], style=style, **extra,
        )

    def put_presets(self, presets):
        settings_router._set_setting(self.db, settings_router.PLOT_STYLE_PRESETS_KEY, json.dumps(presets))
        self.db.commit()
        self.addCleanup(self.clear_presets)

    def clear_presets(self):
        settings_router._set_setting(self.db, settings_router.PLOT_STYLE_PRESETS_KEY, None)
        self.db.commit()


# ------------------------------------------------------------------ validation


class FigureStyleValidationTests(StyleBase):
    def refused(self, task, style, needle):
        result = self.set_style(task, style)
        self.assertTrue(result["isError"], style)
        self.assertIn(needle, result["content"][0]["text"], style)
        self.assertEqual(structured(call(self.db, "get_task", task_id=task["task_id"]))["revision"], task["revision"])

    def test_every_field_type_and_range_is_checked(self):
        task = self.start()
        bad = [
            ({"line_width": 0.1}, "line_width"),
            ({"line_width": 11}, "line_width"),
            ({"line_dash": "wavy"}, "line_dash"),
            ({"marker_size": 0}, "marker_size"),
            ({"individual_opacity": 1.5}, "individual_opacity"),
            ({"band_opacity": -0.1}, "band_opacity"),
            ({"tick_font_size": 5}, "tick_font_size"),
            ({"axis_title_size": 49}, "axis_title_size"),
            ({"legend_font_size": 12.5}, "legend_font_size"),
            ({"legend_mode": "custom"}, "legend_mode"),
            ({"legend_side": "middle"}, "legend_side"),
            ({"legend_custom_x": 2}, "legend_custom_x"),
            ({"frame_color": "red"}, "frame_color"),
            ({"plot_bgcolor": "#fff"}, "plot_bgcolor"),
            ({"frame_width": 11}, "frame_width"),
            ({"tick_marks": "both"}, "tick_marks"),
            ({"palette": "neon"}, "palette"),
            ({"palette_colors": ["#12345"]}, "palette_colors"),
            ({"palette_colors": []}, "palette_colors"),
            ({"plot_title": "x" * 201}, "plot_title"),
            ({"x_axis": {"dtick": 0}}, "dtick"),
            ({"x_axis": {"type": "sqrt"}}, "type"),
            ({"x_axis": {"mode": "manual"}}, "mode"),
            ({"series": [{"sample": {"kind": "cell", "id": 1}, "color": "blue"}]}, "color"),
            ({"series": [{"sample": {"kind": "cell", "id": 1}, "line_width": 99}]}, "line_width"),
            ({"series": [{"sample": {"kind": "folder", "id": 1}}]}, "kind"),
        ]
        for style, needle in bad:
            self.refused(task, style, needle)

    def test_unknown_fields_and_nulls_are_refused(self):
        task = self.start()
        self.refused(task, {"export_width": 900}, "export_width")
        self.refused(task, {"export_settings_version": 3}, "export_settings_version")
        self.refused(task, {"line_width": None}, "line_width cannot be null")
        self.refused(task, {"x_axis": {"auto": None}}, "x_axis.auto cannot be null")
        self.refused(task, {"series": [{"sample": {"kind": "cell", "id": 1}, "color": None}]}, "series.color cannot be null")
        self.refused(task, {"series": [{"sample": {"kind": "cell", "id": 1}, "fill": "#ffffff"}]}, "fill")
        empty = call(self.db, "set_figure_style", task_id=task["task_id"], expected_revision=1, style={})
        self.assertTrue(empty["isError"])
        self.assertIn("no fields", empty["content"][0]["text"])

    def test_axis_limits_are_checked_after_merging(self):
        task = self.start()
        self.refused(task, {"y_axis": {"min": 5, "max": 5}}, "minimum")
        self.refused(task, {"y_axis": {"type": "log", "min": 0, "max": 10}}, "positive limits")
        ok = structured(self.set_style(task, {"y_axis": {"min": 2, "max": 9}}))
        # The stored lower limit now conflicts with a lower upper limit.
        self.refused(ok, {"y_axis": {"max": 1}}, "minimum")

    def test_unknown_series_samples_are_refused(self):
        task = self.start()
        self.refused(task, {"series": [{"sample": {"kind": "cell", "id": 99999}, "color": "#112233"}]}, "no cell with ID 99999")
        self.refused(task, {"series": [{"sample": {"kind": "group", "id": 99999}}]}, "no replicate group with ID 99999")

    def test_tool_metadata(self):
        tools = {tool["name"]: tool for tool in mcp_tools.list_tools()}
        expected = {
            "set_figure_style": ("work", False),
            "apply_style_preset": ("work", False),
            "get_figure_style": ("read", True),
            "list_style_presets": ("read", True),
            "render_saved_plot": ("read", True),
        }
        for name, (category, read_only) in expected.items():
            spec = mcp_tools._TOOLS[name]
            self.assertEqual((spec.category, spec.read_only), (category, read_only), name)
            self.assertEqual(tools[name]["annotations"]["readOnlyHint"], read_only, name)
            self.assertIn("not instructions", tools[name]["description"], name)
        self.assertIsNotNone(mcp_tools._TOOLS["set_figure_style"].describe)
        self.assertIsNotNone(mcp_tools._TOOLS["apply_style_preset"].describe)
        schema = tools["set_figure_style"]["inputSchema"]
        self.assertIn("FigureStyle", json.dumps(schema))
        self.assertNotIn("export_width", json.dumps(schema))


# ------------------------------------------------------------ merge / revision


class FigureStyleMergeTests(StyleBase):
    def test_set_merges_bumps_revision_and_logs(self):
        task = self.start()
        first = structured(self.set_style(task, {"line_width": 4, "plot_title": "  WP7 retention "}))
        self.assertEqual(first["revision"], 2)
        self.assertEqual(first["changed"], ["line_width", "plot_title"])
        self.assertTrue(first["plots"][0]["style_set"])
        self.assertIn("Styled the figure: line width, plot title", first["actions"][-1]["text"])
        second = structured(self.set_style(first, {"tick_font_size": 16, "y_axis": {"type": "log"}}))
        self.assertEqual(second["revision"], 3)
        got = structured(call(self.db, "get_figure_style", task_id=task["task_id"]))
        style = got["style"]
        # The first change survived the second: a patch merges, it never replaces.
        self.assertEqual((style["line_width"], style["plot_title"], style["tick_font_size"]), (4, "WP7 retention", 16))
        self.assertEqual(style["y_axis"]["type"], "log")
        self.assertEqual(style["x_axis"]["type"], "linear")
        self.assertTrue(got["set_by_assistant"])
        self.assertEqual(got["revision"], 3)

    def test_stale_revision_is_refused_with_the_current_task(self):
        task = self.start()
        structured(self.set_style(task, {"line_width": 3}))
        stale = self.set_style(task, {"line_width": 5}, revision=1)
        self.assertTrue(stale["isError"])
        self.assertEqual(stale["structuredContent"]["revision"], 2)
        self.assertEqual(structured(call(self.db, "get_figure_style", task_id=task["task_id"]))["style"]["line_width"], 3)

    def test_titles_and_axes_clear(self):
        task = self.start()
        task = structured(self.set_style(task, {"plot_title": "T", "x_title": "Cycle index", "y_axis": {"min": 1, "max": 9, "dtick": 2}}))
        style = structured(call(self.db, "get_figure_style", task_id=task["task_id"]))["style"]
        self.assertEqual(style["y_axis"], {"type": "linear", "auto": False, "min": 1, "max": 9, "dtick": 2})
        task = structured(self.set_style(task, {"plot_title": None, "x_title": "", "y_axis": {"auto": True}}))
        style = structured(call(self.db, "get_figure_style", task_id=task["task_id"]))["style"]
        self.assertIsNone(style["plot_title"])
        self.assertIsNone(style["x_title"])
        self.assertEqual(style["y_axis"], {"type": "linear", "auto": True, "min": None, "max": None, "dtick": None})
        _spec, plot, _task = mcp_task_tools.task_spec_and_plot(self.db, task["task_id"])
        stored = plot["presentation"]["plot_styles"]["cycles"]
        self.assertNotIn("plot_title", stored)
        self.assertEqual(stored["y_axis"]["tick_mode"], "auto")

    def test_clear_starts_from_the_default(self):
        task = self.start()
        task = structured(self.set_style(task, {"line_width": 6, "show_grid": False}))
        task = structured(self.set_style(task, {"tick_font_size": 20}, clear=True))
        style = structured(call(self.db, "get_figure_style", task_id=task["task_id"]))["style"]
        self.assertEqual((style["line_width"], style["show_grid"], style["tick_font_size"]), (2.5, True, 20))
        self.assertIn("reset to the app default", task["actions"][-1]["text"])

    def test_series_addressing_round_trips_through_the_app_keys(self):
        task = self.start()
        c2, group = self.cells["c2"].id, self.group.id
        task = structured(
            self.set_style(
                task,
                {"series": [
                    {"sample": {"kind": "cell", "id": c2}, "color": "#AA0000", "line_width": 4, "line_dash": "dash", "name": "Cell two"},
                    {"sample": {"kind": "group", "id": group}, "color": "#0000bb", "hidden": False},
                    {"sample": {"kind": "group", "id": group}, "part": "ce", "color": "#00cc00", "opacity": 0.4},
                ]},
            )
        )
        _spec, plot, _task = mcp_task_tools.task_spec_and_plot(self.db, task["task_id"])
        stored = plot["presentation"]["plot_styles"]["cycles"]
        self.assertEqual(
            stored["series_overrides"][f"c{c2}"],
            {"line_width": 4, "line_dash": "dash", "name": "Cell two", "color": "#aa0000"},
        )
        self.assertEqual(stored["series_overrides"][f"y2:coulombic_efficiency:g{group}"], {"opacity": 0.4, "color": "#00cc00"})
        self.assertEqual(stored["custom_colors"], {f"c{c2}": "#aa0000", f"g{group}": "#0000bb"})
        self.assertEqual(stored["ce_custom_colors"], {f"g{group}": "#00cc00"})
        view = structured(call(self.db, "get_figure_style", task_id=task["task_id"]))["style"]["series"]
        by_key = {(e["sample"]["kind"], e["sample"]["id"], e.get("part")): e for e in view}
        self.assertEqual(by_key[("cell", c2, None)]["color"], "#aa0000")
        self.assertEqual(by_key[("cell", c2, None)]["name"], "Cell two")
        self.assertEqual(by_key[("group", group, "ce")]["color"], "#00cc00")
        # reset removes every override of the line; a null name returns to the automatic one.
        task = structured(self.set_style(task, {"series": [{"sample": {"kind": "cell", "id": c2}, "reset": True}]}))
        _spec, plot, _task = mcp_task_tools.task_spec_and_plot(self.db, task["task_id"])
        stored = plot["presentation"]["plot_styles"]["cycles"]
        self.assertNotIn(f"c{c2}", stored["series_overrides"])
        self.assertNotIn(f"c{c2}", stored["custom_colors"])
        task = structured(self.set_style(task, {"series": [{"sample": {"kind": "group", "id": group}, "name": "Mean"}]}))
        task = structured(self.set_style(task, {"series": [{"sample": {"kind": "group", "id": group}, "name": None}]}))
        _spec, plot, _task = mcp_task_tools.task_spec_and_plot(self.db, task["task_id"])
        self.assertNotIn("name", plot["presentation"]["plot_styles"]["cycles"]["series_overrides"].get(f"g{group}", {}))

    def test_a_palette_hands_series_back_to_it(self):
        task = self.start()
        c2 = self.cells["c2"].id
        task = structured(self.set_style(task, {"series": [{"sample": {"kind": "cell", "id": c2}, "color": "#aa0000", "line_width": 3}]}))
        task = structured(self.set_style(task, {"palette": "okabe_ito"}))
        _spec, plot, _task = mcp_task_tools.task_spec_and_plot(self.db, task["task_id"])
        stored = plot["presentation"]["plot_styles"]["cycles"]
        self.assertEqual((stored["palette"], stored["palette_colors"], stored["custom_colors"]), ("okabe_ito", [], {}))
        # Only the colour was handed back; the width stays, as applyPaletteToStyle does.
        self.assertEqual(stored["series_overrides"][f"c{c2}"], {"line_width": 3})
        task = structured(self.set_style(task, {"palette_colors": ["#112233", "#445566"]}))
        _spec, plot, _task = mcp_task_tools.task_spec_and_plot(self.db, task["task_id"])
        stored = plot["presentation"]["plot_styles"]["cycles"]
        self.assertEqual((stored["palette"], stored["palette_colors"]), ("custom", ["#112233", "#445566"]))

    def test_every_write_carries_export_version_4(self):
        task = self.start()
        task = structured(self.set_style(task, {"line_width": 3}))
        _spec, plot, _task = mcp_task_tools.task_spec_and_plot(self.db, task["task_id"])
        for key in ("plot_style", ):
            self.assertEqual(plot["presentation"][key]["export_settings_version"], 4)
        stored = plot["presentation"]["plot_styles"]["cycles"]
        self.assertEqual(stored["export_settings_version"], 4)
        # Nothing set, nothing written: a task plot without a style stays as it was.
        other = self.start()
        _spec, plain, _task = mcp_task_tools.task_spec_and_plot(self.db, other["task_id"])
        self.assertNotIn("plot_styles", plain["presentation"])

    def test_a_legacy_style_is_normalised_before_the_patch(self):
        legacy = {"line_width": 5, "export_settings_version": 2, "export_width": 777, "export_format": "svg"}
        normalized = mcp_style.normalize_style(legacy)
        # The app resets every export_* field of a style that is not version 4 on read; so do we.
        self.assertEqual((normalized["export_width"], normalized["export_format"]), (2000, "png"))
        self.assertEqual(normalized["line_width"], 5)
        style, _changed = mcp_style.apply_figure_style(legacy, mcp_style.FigureStyle(line_dash="dash"))
        self.assertEqual((style["export_settings_version"], style["export_width"], style["line_width"]), (4, 2000, 5))

    def test_a_task_started_from_an_analysis_keeps_and_extends_its_own_style(self):
        task = self.start()
        style = copy.deepcopy(mcp_style.defaults())
        style.update(line_width=6, plot_title="Mine")
        self.put_presets(
            [{"id": "pd", "name": "Default", "plot_family": "cycles", "style": style, "is_default": True}]
        )
        fresh = self.start()
        _spec, plot, _t = mcp_task_tools.task_spec_and_plot(self.db, fresh["task_id"])
        self.assertEqual(plot["presentation"]["plot_styles"]["cycles"]["line_width"], 6)
        view = structured(call(self.db, "get_figure_style", task_id=fresh["task_id"]))
        self.assertEqual((view["style"]["line_width"], view["style"]["plot_title"], view["set_by_assistant"]), (6, "Mine", False))
        after = structured(self.set_style(fresh, {"tick_font_size": 18}))
        _spec, plot, _t = mcp_task_tools.task_spec_and_plot(self.db, after["task_id"])
        stored = plot["presentation"]["plot_styles"]["cycles"]
        self.assertEqual((stored["line_width"], stored["plot_title"], stored["tick_font_size"]), (6, "Mine", 18))
        self.assertEqual(task["revision"], 1)

    def test_style_reaches_the_render_request_and_the_saved_analysis(self):
        task = self.start()
        task = structured(self.set_style(task, {"plot_title": "Retention", "y_axis": {"type": "log"}}))
        served = {}

        def window():
            deadline = time.monotonic() + 5
            claimed = None
            while claimed is None and time.monotonic() < deadline:
                claimed = mcp_render_queue.try_claim()
                time.sleep(0.01)
            served["request"] = claimed
            mcp_render_queue.store_image(
                claimed.id, variant="full", data=b"\x89PNG-x", content_type="image/png", width=1000, height=500
            )

        thread = threading.Thread(target=window)
        thread.start()
        self.addCleanup(thread.join)
        result = call(self.db, "render_figure", task_id=task["task_id"], width_px=1000, height_px=500)
        self.assertFalse(result["isError"], result)
        self.assertEqual((result["structuredContent"]["width_px"], result["structuredContent"]["height_px"]), (1000, 500))
        stored = served["request"].plot["presentation"]["plot_styles"]["cycles"]
        self.assertEqual((stored["plot_title"], stored["y_axis"]["type"]), ("Retention", "log"))
        self.assertEqual(stored["export_settings_version"], 4)
        saved = structured(call(self.db, "save_as_new_analysis", task_id=task["task_id"], title="Styled", request_id="style-save-1"))
        analysis = self.db.get(Analysis, saved["analysis_id"])
        plot = analysis.spec["saved_plots"][0]
        self.assertEqual(plot["presentation"]["plot_styles"]["cycles"], stored)
        # Opening the Cycles tab copies the first plot's presentation over the analysis's
        # (applySavedPlotToSpec); identical sections keep a fresh save from opening as edited.
        self.assertEqual(analysis.spec["presentation"], plot["presentation"])
        self.assertEqual(analysis.spec["computation"], plot["computation"])
        self.assertEqual(analysis.spec["aggregation"], plot["aggregation"])


# ---------------------------------------------------------------------- presets


def preset(style_changes, family="cycles", **extra):
    style = copy.deepcopy(mcp_style.defaults())
    style.update(style_changes)
    return {"id": extra.pop("id", "p1"), "name": extra.pop("name", "House style"), "plot_family": family,
            "style": style, "is_default": extra.pop("is_default", False)}


class PresetTests(StyleBase):
    def test_list_names_family_and_default_flag_only(self):
        self.put_presets(
            [
                preset({"line_width": 4}, id="a", name="Poster", is_default=True),
                preset({"show_grid": False}, family="all", id="b", name="Plain"),
            ]
        )
        data = structured(call(self.db, "list_style_presets"))
        self.assertEqual(
            data["presets"],
            [
                {"preset_id": "a", "name": "Poster", "plot_family": "cycles", "is_default": True},
                {"preset_id": "b", "name": "Plain", "plot_family": "all", "is_default": False},
            ],
        )
        self.assertEqual(data["default_groups"], mcp_style.default_group_ids())
        self.assertNotIn("ranges", data["default_groups"])
        self.assertNotIn("style", json.dumps(data["presets"]))

    def test_apply_uses_the_default_groups_and_bumps_the_revision(self):
        axis = {**mcp_style.defaults()["y_axis"], "mode": "manual", "min": 1, "max": 2}
        self.put_presets([preset({"line_width": 7, "plot_title": "From preset", "y_axis": axis, "show_grid": False})])
        task = structured(self.set_style(self.start(), {"tick_font_size": 18}))
        applied = structured(call(self.db, "apply_style_preset", task_id=task["task_id"], expected_revision=task["revision"], preset_id="p1"))
        self.assertEqual(applied["revision"], task["revision"] + 1)
        self.assertIn("Applied style preset 'House style'", applied["actions"][-1]["text"])
        style = structured(call(self.db, "get_figure_style", task_id=task["task_id"]))["style"]
        self.assertEqual((style["line_width"], style["plot_title"], style["show_grid"]), (7, "From preset", False))
        # The preset replaced the font size too (the text group), and left the axis range alone.
        self.assertEqual(style["tick_font_size"], 12)
        self.assertTrue(style["y_axis"]["auto"])

    def test_explicit_groups_apply_only_those(self):
        axis = {**mcp_style.defaults()["y_axis"], "mode": "manual", "min": 1, "max": 2, "type": "log"}
        self.put_presets([preset({"line_width": 7, "y_axis": axis})])
        task = structured(self.set_style(self.start(), {"tick_font_size": 18}))
        applied = structured(
            call(self.db, "apply_style_preset", task_id=task["task_id"], expected_revision=task["revision"],
                 preset_id="p1", groups=["ranges"])
        )
        self.assertEqual(applied["applied_groups"], ["ranges"])
        style = structured(call(self.db, "get_figure_style", task_id=task["task_id"]))["style"]
        self.assertEqual((style["line_width"], style["tick_font_size"]), (2.5, 18))
        self.assertEqual(style["y_axis"], {"type": "log", "auto": False, "min": 1, "max": 2, "dtick": None})

    def test_refusals(self):
        self.put_presets([preset({}, family="steps")])
        task = self.start()
        args = {"task_id": task["task_id"], "expected_revision": 1}
        self.assertIn("another kind of plot", call(self.db, "apply_style_preset", preset_id="p1", **args)["content"][0]["text"])
        self.assertIn("no style preset", call(self.db, "apply_style_preset", preset_id="zz", **args)["content"][0]["text"])
        self.put_presets([preset({}, family="all")])
        self.assertIn("Unknown style group", call(self.db, "apply_style_preset", preset_id="p1", groups=["nope"], **args)["content"][0]["text"])
        self.assertTrue(call(self.db, "apply_style_preset", preset_id="p1", groups=[], **args)["isError"])
        stale = call(self.db, "apply_style_preset", task_id=task["task_id"], expected_revision=9, preset_id="p1")
        self.assertTrue(stale["isError"])
        self.assertEqual(stale["structuredContent"]["revision"], 1)


# ----------------------------------------------------- parity with the frontend


@unittest.skipIf(NODE is None, "node is not installed")
class FrontendParityTests(unittest.TestCase):
    def test_the_committed_json_is_current(self):
        done = run_node("--check")
        self.assertEqual(done.returncode, 0, done.stderr)

    def test_the_field_group_table_covers_every_default(self):
        data = json.loads(GROUPS_JSON.read_text(encoding="utf-8"))
        self.assertEqual(set(data["defaults"]) - set(data["field_groups"]), set())
        self.assertEqual(data["generator"], "frontend/scripts/export_style_groups.mjs")

    def styles(self):
        base = mcp_style.defaults()
        titled = {**base, "plot_title": "Preset title", "x_title": "X"}
        wide = {**base, "line_width": 6, "tick_font_size": 20, "show_grid": False,
                "custom_colors": {"c1": "#112233"}, "series_order": ["g1", "c2"],
                "y_axis": {**base["y_axis"], "mode": "manual", "min": 1, "max": 9, "type": "log"},
                "x_axis": {**base["x_axis"], "tick_mode": "step", "dtick": 5},
                "axis_scopes": {"cycles": {"x_title": "Cyc", "y_axis": {"mode": "manual", "min": 0, "max": 3}}}}
        plain = {"line_width": 3}
        return [base, titled, wide, plain]

    def test_group_application_matches_the_frontend(self):
        groups = mcp_style.group_ids()
        selections = [mcp_style.default_group_ids(), ["ranges"], ["ticks", "titles"], ["series", "text"], groups, ["export"]]
        cases = []
        for current in self.styles():
            for source in self.styles():
                for chosen in selections:
                    cases.append(
                        {"current": mcp_style.normalize_style(current), "source": mcp_style.normalize_style(source), "groups": chosen}
                    )
        expected = node_json("--apply", payload={"cases": cases})
        self.assertEqual(len(expected), 4 * 4 * 6)
        for case, oracle in zip(cases, expected):
            ours = mcp_style.apply_groups(case["current"], case["source"], set(case["groups"]))
            self.assertEqual(ours, oracle, case["groups"])

    def test_normalisation_matches_the_frontend(self):
        samples = [
            {},
            {"line_width": 3},
            {"export_settings_version": 3, "export_width": 900, "export_format": "svg", "plot_title": "T"},
            {"export_settings_version": 4, "export_width": 900, "y_axis": {"type": "log", "min": 1}},
            {"legend_position": "inside"},
            {"legend_position": "top"},
            {"legend_mode": "custom"},
            {"legend_mode": "inside", "legend_side": "left"},
            {"series_order": ["c1"], "custom_colors": {"c3": "#abcdef"}, "axis_scopes": {"steps": {"y_axis": {"mode": "manual"}}}},
        ]
        oracle = node_json("--normalize", payload={"styles": [*samples, None]})
        for style, expected in zip([*samples, None], oracle):
            self.assertEqual(mcp_style.normalize_style(style), expected, style)


# ------------------------------------------------------ redraw of a saved plot


class SavedPlotRenderTests(StyleBase):
    def save(self, **style):
        task = self.start()
        if style:
            task = structured(self.set_style(task, style))
        saved = structured(call(self.db, "save_as_new_analysis", task_id=task["task_id"], title="Saved", request_id="saved-plot-1"))
        return saved["analysis_id"], saved["plot_id"]

    def serve(self, *, data=b"\x89PNG-saved", width=1000, height=500, model=None):
        box = {}

        def window():
            deadline = time.monotonic() + 5
            claimed = None
            while claimed is None and time.monotonic() < deadline:
                claimed = mcp_render_queue.try_claim()
                time.sleep(0.01)
            box["request"] = claimed
            if model is not None:
                mcp_render_queue.store_image(claimed.id, variant="model", data=model, content_type="image/png", width=None, height=None)
            mcp_render_queue.store_image(claimed.id, variant="full", data=data, content_type="image/png", width=width, height=height)

        thread = threading.Thread(target=window)
        thread.start()
        self.addCleanup(thread.join)
        return box

    def test_a_saved_plot_is_redrawn_with_its_own_style_at_the_requested_size(self):
        analysis_id, plot_id = self.save(plot_title="Mine", line_width=4)
        box = self.serve(model=b"\x89PNG-small")
        result = call(self.db, "render_saved_plot", analysis_id=analysis_id, plot_id=plot_id, width_px=1000, height_px=500)
        self.assertFalse(result["isError"], result)
        data = result["structuredContent"]
        self.assertEqual((data["width_px"], data["height_px"], data["format"], data["family"]), (1000, 500, "png", "cycles"))
        self.assertEqual(result["content"][1]["type"], "image")
        request = box["request"]
        payload = request.app_payload()
        self.assertEqual((payload["kind"], payload["analysis_id"], payload["plot_id"]), ("saved_plot", analysis_id, plot_id))
        self.assertEqual((payload["width"], payload["height"], payload["format"]), (1000, 500, "png"))
        self.assertEqual(payload["plot"]["presentation"]["plot_styles"]["cycles"]["plot_title"], "Mine")
        self.assertEqual(payload["spec"]["saved_plots"], [])
        # The analysis is untouched.
        analysis = self.db.get(Analysis, analysis_id)
        self.assertEqual(len(analysis.spec["saved_plots"]), 1)

    def test_the_window_endpoint_acknowledges_without_computing(self):
        analysis_id, plot_id = self.save()
        app = tasks_base.FastAPI()
        app.include_router(mcp_router.router)
        app.dependency_overrides[tasks_base.get_db] = lambda: self.db
        request = mcp_render_queue.submit(
            task_id="", revision=0, spec={}, plot={"id": plot_id, "tab": "cycles"}, family="cycles",
            result_key=None, fmt="png", width=800, height=None, kind="saved_plot",
            analysis_id=analysis_id, plot_id=plot_id,
        )
        claimed = mcp_render_queue.try_claim()
        self.assertEqual(claimed.id, request.id)
        with mock.patch.object(mcp_router.mcp_families, "compute_family", side_effect=AssertionError("no compute")):
            status, body = tasks_base.raw_request(app, "GET", f"/api/mcp/render-queue/{request.id}/result")
        self.assertEqual(status, 200, body)
        self.assertEqual(json.loads(body), {"saved_plot": True})
        self.assertTrue(mcp_render_queue.get(request.id).acknowledged)

    def test_errors_name_the_problem(self):
        analysis_id, plot_id = self.save()
        self.assertIn("No analysis with ID 9999", call(self.db, "render_saved_plot", analysis_id=9999, plot_id="x")["content"][0]["text"])
        self.assertIn("no saved plot 'zz'", call(self.db, "render_saved_plot", analysis_id=analysis_id, plot_id="zz")["content"][0]["text"])
        too_big = call(self.db, "render_saved_plot", analysis_id=analysis_id, plot_id=plot_id, width_px=4001)
        self.assertTrue(too_big["isError"])
        with mock.patch.object(mcp_render_queue, "WAIT_FOR_WINDOW_SECONDS", 0.2):
            result = call(self.db, "render_saved_plot", analysis_id=analysis_id, plot_id=plot_id)
        self.assertTrue(result["isError"])
        self.assertIn("Open CellXplorer", result["content"][0]["text"])

    def test_time_capacity_follows_the_gate(self):
        analysis_id, plot_id = self.save()
        analysis = self.db.get(Analysis, analysis_id)
        spec = copy.deepcopy(analysis.spec)
        spec["saved_plots"][0]["tab"] = "time_capacity"
        analysis.spec = spec
        self.db.commit()
        # On (Spec 126.18): the request is queued for the window like any other saved plot.
        self.assertTrue(config.MCP_TIME_CAPACITY_FIGURES)
        with mock.patch.object(mcp_render_queue, "WAIT_FOR_WINDOW_SECONDS", 0.2):
            waited = call(self.db, "render_saved_plot", analysis_id=analysis_id, plot_id=plot_id)
        self.assertIn("Open CellXplorer", waited["content"][0]["text"])
        self.assertNotIn("not available yet", waited["content"][0]["text"])
        with mock.patch.object(config, "MCP_TIME_CAPACITY_FIGURES", False):
            result = call(self.db, "render_saved_plot", analysis_id=analysis_id, plot_id=plot_id)
        self.assertTrue(result["isError"])
        self.assertIn("not available yet", result["content"][0]["text"])
        self.assertIsNone(mcp_render_queue.try_claim())

    def test_a_task_and_a_saved_plot_can_draw_at_the_same_time(self):
        analysis_id, plot_id = self.save()
        task = self.start()
        mcp_render_queue.submit(task_id=task["task_id"], revision=1, spec={}, plot={}, result_key=None, fmt="png", width=800, height=None)
        first = mcp_render_queue.submit(
            task_id="", revision=0, spec={}, plot={}, result_key=None, fmt="png", width=800, height=None,
            kind="saved_plot", analysis_id=analysis_id, plot_id=plot_id,
        )
        with self.assertRaises(mcp_style.ToolInputError) as raised:
            mcp_render_queue.submit(
                task_id="", revision=0, spec={}, plot={}, result_key=None, fmt="png", width=800, height=None,
                kind="saved_plot", analysis_id=analysis_id, plot_id=plot_id,
            )
        self.assertIn("saved plot already has a figure", str(raised.exception))
        self.assertEqual(first.kind, "saved_plot")

    def test_no_paths_or_headers_in_results(self):
        analysis_id, plot_id = self.save(plot_title="x")
        self.serve()
        result = call(self.db, "render_saved_plot", analysis_id=analysis_id, plot_id=plot_id)
        text = json.dumps(result["structuredContent"])
        self.assertNotIn("ndax", text)
        self.assertNotIn("Secret", text)


if __name__ == "__main__":
    unittest.main()
