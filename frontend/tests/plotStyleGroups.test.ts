import assert from "node:assert/strict";
import test from "node:test";

import type { PlotAxisStyle, PlotStyle } from "../src/api.ts";
import { DEFAULT_PLOT_STYLE, normalizePlotStyle } from "../src/features/analyses/editor/plotting/plotStyle.ts";
import {
  applyPlotStyleGroups,
  DEFAULT_PLOT_STYLE_GROUPS,
  PLOT_AXIS_FIELD_GROUPS,
  PLOT_STYLE_FIELD_GROUPS,
  PLOT_STYLE_GROUPS,
  plotStyleGroupsSummary,
  type PlotStyleGroupId,
} from "../src/features/analyses/editor/plotting/plotStyleGroups.ts";
import { applyPlotStylePreset } from "../src/features/analyses/editor/plotting/plotStylePresets.ts";

// The preset function exactly as released before Spec 125, kept as the reference.
function legacyPreserveAxisFields(applied: PlotAxisStyle, current: PlotAxisStyle, applyRanges: boolean, applyTicks: boolean): PlotAxisStyle {
  return {
    ...applied,
    ...(applyRanges ? {} : { mode: current.mode, min: current.min, max: current.max }),
    ...(applyTicks ? {} : { tick_mode: current.tick_mode, dtick: current.dtick, tick_count: current.tick_count }),
  };
}
function legacyApplyPlotStylePreset(current: PlotStyle, preset: PlotStyle, applyRanges: boolean, applyTicks: boolean): PlotStyle {
  return {
    ...preset,
    custom_colors: { ...preset.custom_colors },
    ce_custom_colors: { ...preset.ce_custom_colors },
    palette_colors: [...(preset.palette_colors ?? [])],
    ce_palette_colors: [...(preset.ce_palette_colors ?? [])],
    series_order: current.series_order ? [...current.series_order] : preset.series_order ? [...preset.series_order] : undefined,
    axis_scopes: { ...(preset.axis_scopes ?? {}) },
    x_axis: legacyPreserveAxisFields(preset.x_axis, current.x_axis, applyRanges, applyTicks),
    y_axis: legacyPreserveAxisFields(preset.y_axis, current.y_axis, applyRanges, applyTicks),
    y2_axis: legacyPreserveAxisFields(preset.y2_axis, current.y2_axis, applyRanges, applyTicks),
  };
}

const current = normalizePlotStyle({
  tick_font_size: 11,
  show_grid: true,
  legend_side: "right",
  x_title: "Mine",
  line_width: 1,
  ce_line_dash: "dash",
  ce_custom_colors: { "c1": "#111111" },
  series_overrides: { "ce:c1": { color: "#ff0000", line_width: 3 } },
  series_order: ["c2", "c1"],
  reference_lines: [],
  export_settings_version: DEFAULT_PLOT_STYLE.export_settings_version,
  export_width: 3000,
  x_axis: { ...DEFAULT_PLOT_STYLE.x_axis, mode: "manual", min: 1, max: 9, tick_mode: "step", dtick: 2, title_standoff: 4 },
} as Partial<PlotStyle>);
const preset = normalizePlotStyle({
  tick_font_size: 20,
  axis_title_size: 24,
  show_grid: false,
  frame_width: 4,
  plot_bgcolor: "#fafafa",
  legend_side: "top",
  x_title: "Theirs",
  palette_colors: ["#000000"],
  line_width: 2,
  ce_line_dash: "solid",
  series_rules: [],
  export_settings_version: DEFAULT_PLOT_STYLE.export_settings_version,
  export_width: 1200,
  data_row_stride: 5,
  x_axis: { ...DEFAULT_PLOT_STYLE.x_axis, mode: "auto", min: null, max: null, tick_mode: "count", tick_count: 6, title_standoff: 20 },
  axis_scopes: { cycles: { x_title: "Scoped" } },
} as Partial<PlotStyle>);

test("every style field, and every axis field, belongs to exactly one group", () => {
  const groupIds = new Set(PLOT_STYLE_GROUPS.map((group) => group.id));
  for (const key of Object.keys(DEFAULT_PLOT_STYLE)) {
    assert.ok(key in PLOT_STYLE_FIELD_GROUPS, `${key} has no group`);
  }
  for (const owner of Object.values(PLOT_STYLE_FIELD_GROUPS)) {
    assert.ok(groupIds.has(owner as PlotStyleGroupId) || owner === "axis" || owner === "series_order");
  }
  for (const key of Object.keys(DEFAULT_PLOT_STYLE.x_axis)) {
    assert.ok(key in PLOT_AXIS_FIELD_GROUPS, `axis field ${key} has no group`);
  }
});

test("the default groups give byte-identical results to the released preset function", () => {
  for (const [ranges, ticks] of [[false, false], [true, false], [false, true], [true, true]] as const) {
    const expected = JSON.stringify(legacyApplyPlotStylePreset(current, preset, ranges, ticks));
    assert.equal(JSON.stringify(applyPlotStylePreset(current, preset, ranges, ticks)), expected);
    // And the reverse direction, where the current plot has fields the preset lacks.
    assert.equal(
      JSON.stringify(applyPlotStylePreset(preset, current, ranges, ticks)),
      JSON.stringify(legacyApplyPlotStylePreset(preset, current, ranges, ticks)),
    );
  }
});

test("unticking series appearance keeps the plot's CE and per-series styles", () => {
  const groups = new Set(DEFAULT_PLOT_STYLE_GROUPS);
  groups.delete("series");
  const applied = applyPlotStyleGroups(current, preset, groups);
  assert.equal(applied.tick_font_size, 20);
  assert.equal(applied.axis_title_size, 24);
  assert.equal(applied.show_grid, false);
  assert.equal(applied.frame_width, 4);
  assert.equal(applied.ce_line_dash, "dash");
  assert.equal(applied.line_width, 1);
  assert.deepEqual(applied.series_overrides, current.series_overrides);
  assert.deepEqual(applied.ce_custom_colors, current.ce_custom_colors);
  assert.deepEqual(applied.palette_colors, current.palette_colors);
  assert.equal("series_rules" in applied, "series_rules" in current);
  // The copies are not shared with the current style.
  assert.notEqual(applied.ce_custom_colors, current.ce_custom_colors);
});

test("only the chosen groups change; axis fields split by group", () => {
  const applied = applyPlotStyleGroups(current, preset, new Set<PlotStyleGroupId>(["text"]));
  assert.equal(applied.tick_font_size, 20);
  assert.equal(applied.show_grid, true);
  assert.equal(applied.legend_side, "right");
  assert.equal(applied.x_title, "Mine");
  assert.equal(applied.export_width, current.export_width);
  assert.notEqual(current.export_width, preset.export_width);
  assert.equal(applied.data_row_stride, current.data_row_stride);
  assert.deepEqual(applied.x_axis, current.x_axis);
  assert.deepEqual(applied.axis_scopes, current.axis_scopes);
  assert.deepEqual(applied.series_order, ["c2", "c1"]);

  const frame = applyPlotStyleGroups(current, preset, new Set<PlotStyleGroupId>(["axes_frame"]));
  assert.equal(frame.x_axis.title_standoff, 20);
  assert.equal(frame.x_axis.mode, "manual");
  assert.equal(frame.x_axis.dtick, 2);
  const ranges = applyPlotStyleGroups(current, preset, new Set<PlotStyleGroupId>(["ranges", "ticks"]));
  assert.equal(ranges.x_axis.mode, "auto");
  assert.equal(ranges.x_axis.tick_count, 6);
  assert.equal(ranges.x_axis.title_standoff, 4);
  assert.equal(ranges.tick_font_size, 11);
});

test("a field the current plot lacks stays absent when its group is not applied", () => {
  const bare = { ...current } as Partial<PlotStyle>;
  delete bare.data_row_stride;
  const applied = applyPlotStyleGroups(bare as PlotStyle, preset, new Set<PlotStyleGroupId>(["text"]));
  assert.equal("data_row_stride" in applied, false);
  assert.equal(applyPlotStyleGroups(bare as PlotStyle, preset, new Set<PlotStyleGroupId>(["export"])).data_row_stride, 5);
});

test("the summary names what will be applied", () => {
  assert.equal(plotStyleGroupsSummary(DEFAULT_PLOT_STYLE_GROUPS), "Everything except axis ranges and tick spacing");
  assert.equal(plotStyleGroupsSummary(new Set(PLOT_STYLE_GROUPS.map((group) => group.id))), "Everything");
  assert.equal(plotStyleGroupsSummary(new Set()), "Nothing selected");
  assert.equal(plotStyleGroupsSummary(new Set<PlotStyleGroupId>(["text", "legend"])), "Only text sizes and legend");
  const noSeries = new Set(DEFAULT_PLOT_STYLE_GROUPS);
  noSeries.delete("series");
  assert.equal(
    plotStyleGroupsSummary(noSeries),
    "Everything except series appearance, axis ranges and tick spacing",
  );
});
