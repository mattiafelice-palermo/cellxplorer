import assert from "node:assert/strict";
import { readdirSync, readFileSync } from "node:fs";
import test from "node:test";

import {
  isPlotEditDoubleClick,
  plotEditAxisFor,
  plotEditDestination,
  plotEditPressTarget,
  plotEditReferenceId,
  plotEditSeriesKey,
  plotEditTargetKey,
  rectContains,
  samePlotEditTarget,
  unionRect,
  PLOT_EDIT_DOUBLE_CLICK_MS,
  PLOT_EDIT_REFERENCE_PREFIX,
} from "../src/features/analyses/editor/plotting/plotEditTargets.ts";
import { REFERENCE_NAME_PREFIX } from "../src/features/analyses/editor/plotting/plotReferenceLines.ts";

const read = (path: string) => readFileSync(new URL(path, import.meta.url), "utf8");

test("each target opens its own settings (Spec 133 D)", () => {
  assert.deepEqual(plotEditDestination({ kind: "title" }), { place: "section", section: "axes", anchor: "plot_title" });
  assert.deepEqual(plotEditDestination({ kind: "axis", axis: "y2" }), { place: "section", section: "axes", anchor: "axis_y2" });
  assert.deepEqual(plotEditDestination({ kind: "legend" }), { place: "section", section: "legend", anchor: "legend" });
  assert.deepEqual(plotEditDestination({ kind: "series", key: "c12" }), { place: "series_editor", key: "c12" });
  assert.deepEqual(plotEditDestination({ kind: "reference_line", id: "r1" }), { place: "reference_lines", id: "r1" });
});

test("the panel has every anchor a destination names", () => {
  const panel = read("../src/features/analyses/editor/plotting/PlotStylePanel.tsx");
  for (const anchor of ["plot_title", "axis_x", "axis_y", "axis_y2", "legend"]) {
    assert.match(panel, new RegExp(`data-edit-anchor="${anchor}"`), anchor);
  }
});

test("two presses on the same target within Plotly's window are a double-click", () => {
  const axis = { kind: "axis", axis: "x" } as const;
  assert.equal(isPlotEditDoubleClick(null, 100, axis), false);
  assert.equal(isPlotEditDoubleClick({ at: 100, target: axis }, 100 + PLOT_EDIT_DOUBLE_CLICK_MS, axis), true);
  assert.equal(isPlotEditDoubleClick({ at: 100, target: axis }, 101 + PLOT_EDIT_DOUBLE_CLICK_MS, axis), false);
  assert.equal(isPlotEditDoubleClick({ at: 100, target: axis }, 200, { kind: "axis", axis: "y" }), false);
  assert.equal(isPlotEditDoubleClick({ at: 100, target: { kind: "series", key: "a" } }, 200, { kind: "series", key: "b" }), false);
  assert.equal(samePlotEditTarget({ kind: "reference_line", id: "r" }, { kind: "reference_line", id: "r" }), true);
  assert.equal(plotEditTargetKey({ kind: "series", key: null }), "series:");
});

test("Plotly axes map to the style's axes", () => {
  assert.equal(plotEditAxisFor("x"), "x");
  assert.equal(plotEditAxisFor("x2"), "x", "stacked Time/Capacity's matched x");
  assert.equal(plotEditAxisFor("y"), "y");
  assert.equal(plotEditAxisFor("y2"), "y2");
  assert.equal(plotEditAxisFor("y3"), "y2", "Time/Capacity's right axis");
  assert.equal(plotEditAxisFor("legend"), null);
});

test("a trace names its series by its own tag, else a legend group that is a series key", () => {
  assert.equal(plotEditSeriesKey({ cellxplorer_series: "c3", legendgroup: "other" }), "c3");
  assert.equal(plotEditSeriesKey({ legendgroup: "c3|voltage" }), "c3|voltage");
  assert.equal(plotEditSeriesKey({ legendgroup: "cell-7" }, new Set(["c7"])), null);
  assert.equal(plotEditSeriesKey({}), null);
  assert.equal(plotEditSeriesKey(null), null);
});

test("reference lines are found by the name the layout gives them", () => {
  assert.equal(PLOT_EDIT_REFERENCE_PREFIX, REFERENCE_NAME_PREFIX);
  assert.equal(plotEditReferenceId(`${REFERENCE_NAME_PREFIX}abc`), "abc");
  assert.equal(plotEditReferenceId("other"), null);
  assert.equal(plotEditReferenceId(undefined), null);
});

test("outline rectangles", () => {
  assert.deepEqual(unionRect([{ left: 0, top: 0, width: 10, height: 5 }, null, { left: 5, top: 2, width: 10, height: 10 }]),
    { left: 0, top: 0, width: 15, height: 12 });
  assert.equal(unionRect([]), null);
  assert.equal(rectContains({ left: 0, top: 0, width: 10, height: 10 }, 12, 5), false);
  assert.equal(rectContains({ left: 0, top: 0, width: 10, height: 10 }, 12, 5, 2), true);
});

test("every analysis plot card offers double-click editing to its plot and its style panel", () => {
  const root = new URL("../src/features/analyses/editor/families/", import.meta.url);
  const cards = readdirSync(root, { recursive: true }).map(String).filter((path) => path.endsWith("PlotCard.tsx"));
  let checked = 0;
  for (const card of cards) {
    const source = readFileSync(new URL(card.replaceAll("\\", "/"), root), "utf8");
    if (!/<Plot\b/.test(source) || !/<PlotStylePanel\b/.test(source)) continue;
    checked += 1;
    assert.match(source, /const plotEditing = usePlotEditing\(/, card);
    assert.match(source, /editing=\{plotEditing\.plotEditing\}/, card);
    assert.match(source, /editRequest=\{plotEditing\.editRequest\}/, card);
    assert.match(source, /onEditSelectionEnd=\{plotEditing\.clearEditSelection\}/, card);
  }
  assert.equal(checked, 6);
});

test("family traces carry the series a double-click edits", () => {
  for (const card of ["chargeability/ChargeabilityPlotCard.tsx", "dcir/DcirPlotCard.tsx", "rate-capability/RateCapabilityPlotCard.tsx", "steps/StepsPlotCard.tsx", "cycles/CyclePlotCard.tsx"]) {
    const source = read(`../src/features/analyses/editor/families/${card}`);
    assert.match(source, /cellxplorer_series: /, card);
  }
  // Time/Capacity traces carry their series key as the legend group.
  assert.match(read("../src/features/analyses/editor/families/time-capacity/TimeCapacityPlotCard.tsx"), /legendgroup: seriesKey,/);
});

test("Cycles: the first click of a double-click selects nothing", () => {
  const selection = read("../src/features/analyses/editor/families/cycles/useCyclePointSelection.ts");
  assert.match(selection, /plainCommitTimerRef\.current = window\.setTimeout\(\(\) => \{\s*plainCommitTimerRef\.current = null;\s*commit\(shape\);\s*\}, PLOT_EDIT_DOUBLE_CLICK_MS\);/);
  assert.match(selection, /const cancelPlainClick = useCallback\(\(\) => \{\s*plainPointerRef\.current = null;\s*if \(plainCommitTimerRef\.current !== null\) window\.clearTimeout/);
  assert.match(read("../src/features/analyses/editor/families/cycles/CyclePlotCard.tsx"),
    /usePlotEditing\(\{ beforeEdit: \(\) => pointSelection\.cancelPlainClick\(\) \}\)/);
});

test("outlines are drawn over the plot, never into the figure", () => {
  const runtime = read("../src/features/analyses/editor/plotting/plotEditRuntime.ts");
  assert.match(runtime, /document\.createElement\("div"\)/);
  assert.doesNotMatch(runtime, /relayout|restyle|shapes\.push|annotations\.push/, "the runtime never edits the figure");
  // The figure builders and exports never mention the outline layer.
  for (const path of [
    "../src/features/analyses/editor/artifacts/plotImages.ts",
    "../src/features/analyses/editor/artifacts/fastPlotImages.ts",
    "../src/features/analyses/editor/plotting/plotReferenceLines.ts",
  ]) {
    assert.doesNotMatch(read(path), /cx-plot-edit/, path);
  }
});

test("the second press of a double-click keeps the first press's target when Plotly cleared its hover", () => {
  const series = { kind: "series", key: "c1" } as const;
  const first = { at: 100, x: 50, y: 60, target: series };
  assert.deepEqual(plotEditPressTarget(null, first, 200, 52, 61), series);
  assert.equal(plotEditPressTarget(null, first, 200, 60, 60), null, "too far from the first press");
  assert.equal(plotEditPressTarget(null, first, 100 + PLOT_EDIT_DOUBLE_CLICK_MS + 1, 50, 60), null, "too late");
  assert.deepEqual(plotEditPressTarget({ kind: "legend" }, first, 200, 50, 60), { kind: "legend" }, "what is under the press wins");
  assert.equal(plotEditPressTarget(null, null, 200, 50, 60), null);
});

test("the series and reference-line editors open on the double-clicked item", () => {
  const series = read("../src/features/analyses/editor/plotting/SeriesStyleModal.tsx");
  assert.match(series, /const opening = initialKey && descriptors\.some\(\(descriptor\) => descriptor\.key === initialKey\) \? initialKey : null;/);
  // The prune that runs in the same commit filters the current selection, so it cannot undo the opening one.
  assert.match(series, /setSelectedKeys\(\(current\) => \{\s*const valid = Array\.from\(current\)\.filter\(\(key\) => descriptorKeySet\.has\(key\)\);/);
  const lines = read("../src/features/analyses/editor/plotting/ReferenceLinesEditor.tsx");
  assert.match(lines, /setSelected\(lines\.find\(\(line\) => line\.id === initialId\)\?\.id \?\? lines\[0\]\?\.id \?\? null\);/);
  const panel = read("../src/features/analyses/editor/plotting/PlotStylePanel.tsx");
  assert.match(panel, /initialKey=\{seriesInitialKey\}/);
  assert.match(panel, /initialId=\{referenceInitialId\}/);
});

test("double-click editing measures in the plot's own pixels under the app's CSS zoom", () => {
  const runtime = read("../src/features/analyses/editor/plotting/plotEditRuntime.ts");
  assert.match(runtime, /scale: cssZoomScale\(rect\.width, graph\.offsetWidth\)/);
  const navigation = read("../src/features/analyses/editor/plotting/plotNavigationRuntime.ts");
  assert.match(navigation, /const dx = \(event\.clientX - pan\.startX\) \/ scale;/);
});
