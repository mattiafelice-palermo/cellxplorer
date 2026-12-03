import assert from "node:assert/strict";
import test from "node:test";

import type { SavedAnalysisPlot } from "../src/api.ts";
import { normalizePlotStyle } from "../src/features/analyses/editor/plotting/plotStyle.ts";
import { DEFAULT_PLOT_STYLE_GROUPS, type PlotStyleGroupId } from "../src/features/analyses/editor/plotting/plotStyleGroups.ts";
import {
  applyStyleToSavedPlots,
  restoreSavedPlotStyles,
  savedPlotStyle,
} from "../src/features/analyses/editor/policies/savedPlotStyleBatch.ts";

function plot(id: string, tab: SavedAnalysisPlot["tab"], presentation: Record<string, unknown>): SavedAnalysisPlot {
  return {
    id, tab, name: id, subtitle: "", description: null,
    selection: { entries: [], exclusions: [] },
    computation: {} as SavedAnalysisPlot["computation"],
    aggregation: {} as SavedAnalysisPlot["aggregation"],
    presentation: presentation as SavedAnalysisPlot["presentation"],
    created_at: "2026-01-01T00:00:00Z",
    modified_at: "2026-01-02T00:00:00Z",
  };
}

const source = normalizePlotStyle({ tick_font_size: 22, show_grid: false, ce_line_dash: "solid" });
// One plot with a per-tab style, one with only the older shared style, one on another tab.
const plots = [
  plot("a", "cycles", { plot_styles: { cycles: normalizePlotStyle({ ce_line_dash: "dash", tick_font_size: 10 }) } }),
  plot("b", "cycles", { plot_style: normalizePlotStyle({ tick_font_size: 9, show_grid: true }) }),
  plot("c", "dcir", { plot_styles: { dcir: normalizePlotStyle({}) } }),
  plot("d", "cycles", { plot_styles: { cycles: normalizePlotStyle({}) } }),
];

test("a batch writes each target's style for the tab and leaves the rest alone", () => {
  const groups = new Set<PlotStyleGroupId>(DEFAULT_PLOT_STYLE_GROUPS);
  groups.delete("series");
  const result = applyStyleToSavedPlots(plots, new Set(["a", "b", "c"]), "cycles", source, groups, "2026-12-03T00:00:00Z");
  const [a, b, c, d] = result.plots;
  assert.equal(savedPlotStyle(a, "cycles").tick_font_size, 22);
  assert.equal(savedPlotStyle(a, "cycles").ce_line_dash, "dash", "series appearance was not applied");
  // The older shared style is resolved first, so its other fields survive.
  assert.equal(savedPlotStyle(b, "cycles").show_grid, false);
  assert.equal(b.presentation.plot_style?.tick_font_size, 9, "the shared style itself is untouched");
  assert.equal(a.modified_at, "2026-12-03T00:00:00Z");
  assert.equal(c, plots[2], "another tab's plot is never a target");
  assert.equal(d, plots[3]);
  assert.deepEqual(Object.keys(result.previous).sort(), ["a", "b"]);
});

test("undo restores exactly what was there, including an absent per-tab style", () => {
  const result = applyStyleToSavedPlots(plots, new Set(["a", "b"]), "cycles", source, DEFAULT_PLOT_STYLE_GROUPS, "2026-12-03T00:00:00Z");
  const restored = restoreSavedPlotStyles(result.plots, result.previous);
  assert.deepEqual(restored, plots);
  assert.equal("plot_styles" in restored[1].presentation, false);
  // A plot deleted after the batch is simply not restored.
  const afterDelete = restoreSavedPlotStyles(result.plots.filter((p) => p.id !== "a"), result.previous);
  assert.deepEqual(afterDelete.map((p) => p.id), ["b", "c", "d"]);
  assert.equal(savedPlotStyle(afterDelete[0], "cycles").tick_font_size, 9);
});

test("undo reverts only the batch's tab style, not a later save of the plot", () => {
  const result = applyStyleToSavedPlots(plots, new Set(["a"]), "cycles", source, DEFAULT_PLOT_STYLE_GROUPS, "2026-12-03T00:00:00Z");
  // The user then saves the plot again: a style for another tab and a new time.
  const resaved = result.plots.map((p) =>
    p.id === "a"
      ? {
          ...p,
          presentation: { ...p.presentation, plot_styles: { ...p.presentation.plot_styles, steps: normalizePlotStyle({ tick_font_size: 30 }) } },
          modified_at: "2026-12-03T00:00:05Z",
        }
      : p,
  );
  const [a] = restoreSavedPlotStyles(resaved, result.previous);
  assert.deepEqual(a.presentation.plot_styles?.cycles, plots[0].presentation.plot_styles?.cycles);
  assert.equal(a.presentation.plot_styles?.steps?.tick_font_size, 30);
  assert.equal(a.modified_at, "2026-12-03T00:00:05Z");
});
