import assert from "node:assert/strict";
import { readdirSync, readFileSync } from "node:fs";
import test from "node:test";

import {
  BACK_TO_AXIS_RANGES_BUTTON,
  backToAxisRangesUpdate,
  cartesianAxisNames,
  FIT_TO_DATA_BUTTON,
  fitToDataUpdate,
  hasManualAxisRanges,
  PLOT_TOOLBAR_BUILT_INS,
  PLOT_TOOLBAR_REMOVED,
  plotToolbarConfig,
  plotToolbarGroups,
  runBackToAxisRanges,
  runFitToData,
  snapshotAxisRanges,
  type PlotToolbarButton,
} from "../src/features/analyses/editor/plotting/plotToolbar.ts";
import { createZoomArmLatch } from "../src/features/analyses/editor/plotting/zoomArmLatch.ts";
import { createZoomMemory } from "../src/features/analyses/editor/plotting/zoomMemory.ts";

const button = (name: string): PlotToolbarButton => ({ name, title: name, icon: {}, click: () => undefined });
const auto = { mode: "auto", min: null, max: null } as never;
const manual = (min: number | null, max: number | null) => ({ mode: "manual", min, max }) as never;

function names(groups: ReturnType<typeof plotToolbarGroups>): string[] {
  return groups.flat().map((entry) => (typeof entry === "string" ? entry : entry.name));
}

test("the toolbar keeps zoom, pan, zoom in and out, and drops select, lasso, PNG, Home and Autoscale", () => {
  const groups = plotToolbarGroups({ fitToData: button(FIT_TO_DATA_BUTTON), backToAxisRanges: null });
  const shown = names(groups);
  for (const kept of PLOT_TOOLBAR_BUILT_INS) assert.ok(shown.includes(kept), kept);
  for (const removed of PLOT_TOOLBAR_REMOVED) assert.ok(!shown.includes(removed), removed);
  assert.ok(shown.includes(FIT_TO_DATA_BUTTON));
  assert.ok(!shown.includes(BACK_TO_AXIS_RANGES_BUTTON), "no Back without manual ranges");
});

test("Back to my axis ranges appears only with manual ranges, and family buttons come last", () => {
  const groups = plotToolbarGroups({
    fitToData: button(FIT_TO_DATA_BUTTON),
    backToAxisRanges: button(BACK_TO_AXIS_RANGES_BUTTON),
    familyButtons: [button("time-capacity-grid")],
  });
  const shown = names(groups);
  assert.ok(shown.includes(BACK_TO_AXIS_RANGES_BUTTON));
  assert.equal(shown.at(-1), "time-capacity-grid");
  assert.deepEqual(groups[0], ["zoom2d", "pan2d"]);
});

test("the config is explicit, names the pan shortcut and only sets legend editing when asked", () => {
  const groups = plotToolbarGroups({ fitToData: button(FIT_TO_DATA_BUTTON), backToAxisRanges: null });
  const config = plotToolbarConfig({ groups });
  assert.equal(config.displaylogo, false);
  assert.equal(config.displayModeBar, "hover");
  assert.equal(config.modeBarButtons, groups);
  assert.ok(!("modeBarButtonsToRemove" in config) && !("modeBarButtonsToAdd" in config));
  assert.ok(!("edits" in config));
  assert.ok(Object.values(config).every((value) => value !== undefined), "Plotly throws on undefined keys");
  const dictionary = (config.locales as Record<string, { dictionary: Record<string, string> }>)["en-US"].dictionary;
  assert.equal(dictionary.Pan, "Pan — or Shift + drag (Alt + drag: one direction)");
  assert.equal(dictionary["Zoom in"], "Zoom in — or wheel up");
  assert.deepEqual(plotToolbarConfig({ groups, legendEditable: true }).edits, { legendPosition: true });
  assert.equal(config.responsive, true);
  assert.equal(plotToolbarConfig({ groups, responsive: false }).responsive, false);
});

test("a plot card without a CSS plot height keeps Plotly's responsive mode off", () => {
  // Responsive mode fills the graph div; with no CSS height the first resize (page zoom, the
  // Style panel opening) collapsed the Time/Capacity plot to nothing.
  const root = new URL("../src/features/analyses/editor/families/", import.meta.url);
  const cards = readdirSync(root, { recursive: true })
    .map(String)
    .filter((path) => path.endsWith("PlotCard.tsx"));
  let checked = 0;
  for (const card of cards) {
    const source = readFileSync(new URL(card.replaceAll("\\", "/"), root), "utf8");
    if (!/usePlotToolbarConfig\(/.test(source)) continue;
    checked += 1;
    const sized = /useResizeHandler/.test(source) && /style=\{\{ width: "100%", height: \d+ \}\}/.test(source);
    if (!sized) assert.match(source, /responsive: false/, card);
  }
  assert.ok(checked >= 6);
  const timeCapacity = readFileSync(new URL("time-capacity/TimeCapacityPlotCard.tsx", root), "utf8");
  assert.match(timeCapacity, /responsive: false/);
});

test("manual ranges: a bound on x or y counts; the right axis only when the figure draws it", () => {
  assert.equal(hasManualAxisRanges({ x_axis: auto, y_axis: auto, y2_axis: auto }), false);
  assert.equal(hasManualAxisRanges({ x_axis: manual(null, null), y_axis: auto, y2_axis: auto }), false);
  assert.equal(hasManualAxisRanges({ x_axis: auto, y_axis: manual(0, null), y2_axis: auto }), true);
  assert.equal(hasManualAxisRanges({ x_axis: manual(1, 5), y_axis: auto, y2_axis: auto }), true);
  assert.equal(hasManualAxisRanges({ x_axis: auto, y_axis: auto, y2_axis: manual(90, 101) }, { yaxis: {} }), false);
  assert.equal(
    hasManualAxisRanges({ x_axis: auto, y_axis: auto, y2_axis: manual(90, 101) }, { yaxis: {}, yaxis2: {} }),
    true,
  );
});

test("Fit to data autoscales every axis and lifts one-sided bounds for the view only", () => {
  assert.deepEqual(cartesianAxisNames({ xaxis: {}, yaxis2: {}, yaxis: {}, legend: {}, xaxis3: null }), ["xaxis", "yaxis", "yaxis2"]);
  assert.deepEqual(fitToDataUpdate(["xaxis", "yaxis"]), {
    "xaxis.autorange": true,
    "xaxis.autorangeoptions.minallowed": null,
    "xaxis.autorangeoptions.maxallowed": null,
    "yaxis.autorange": true,
    "yaxis.autorangeoptions.minallowed": null,
    "yaxis.autorangeoptions.maxallowed": null,
  });
});

test("Back to my axis ranges restores manual ranges exactly and fits the other axes", () => {
  const home = {
    xaxis: { autorange: false, range: [10, 200] },
    yaxis: { autorange: true, autorangeoptions: { minallowed: 0 } },
    yaxis2: {},
  };
  const update = backToAxisRangesUpdate(["xaxis", "yaxis", "yaxis2"], home, {
    "xaxis.range": [0, 999],
    "yaxis2.range": [95, 100],
  });
  assert.equal(update["xaxis.autorange"], false);
  assert.deepEqual(update["xaxis.range"], [10, 200], "a manual range wins over any fit");
  assert.equal(update["yaxis.autorange"], true);
  assert.equal(update["yaxis.autorangeoptions.minallowed"], 0, "a one-sided bound comes back");
  assert.equal(update["yaxis.autorangeoptions.maxallowed"], null);
  assert.deepEqual(update["yaxis2.range"], [95, 100], "an Auto axis fits the shown samples when given");
  assert.deepEqual(home.xaxis.range, [10, 200], "the card's figure is never changed");
});

test("the home ranges are a copy: Plotly writing a zoom into the figure cannot change them", () => {
  const figure = {
    xaxis: { autorange: false, range: [20, 80], title: { text: "Cycle" } },
    yaxis: { autorangeoptions: { minallowed: 0 } },
    legend: {},
  };
  const home = snapshotAxisRanges(figure);
  // What Plotly's relayout does to the layout object it was given.
  figure.xaxis.autorange = true as never;
  figure.xaxis.range[0] = 1;
  figure.yaxis.autorangeoptions.minallowed = null as never;
  assert.deepEqual(home, {
    xaxis: { autorange: false, range: [20, 80], autorangeoptions: {} },
    yaxis: { autorangeoptions: { minallowed: 0 } },
  });
  const update = backToAxisRangesUpdate(["xaxis", "yaxis"], home);
  assert.deepEqual(update["xaxis.range"], [20, 80]);
  assert.equal(update["yaxis.autorangeoptions.minallowed"], 0);
});

function fakeGraph(): HTMLElement {
  return { _fullLayout: { xaxis: {}, yaxis: {} } } as unknown as HTMLElement;
}

test("Back to my axis ranges is never remembered as a user zoom", () => {
  const memory = createZoomMemory(createZoomArmLatch(undefined));
  const signature = "plot";
  // A user box zoom is remembered.
  memory.armOnPointerDown();
  assert.equal(memory.onRelayout({ "xaxis.range[0]": 2, "xaxis.range[1]": 4 }, signature, true), true);
  assert.deepEqual(memory.held(signature, true), { x: true, y: false });
  // The toolbar press arms the latch like any press on the plot; Back closes it first.
  memory.armOnPointerDown();
  const calls: string[] = [];
  let sent: Record<string, unknown> = {};
  runBackToAxisRanges(fakeGraph(), {
    forgetZoom: () => {
      calls.push("forget");
      memory.reset();
    },
    home: () => ({ xaxis: { autorange: false, range: [0, 50] }, yaxis: { autorange: false, range: [1, 2] } }),
    relayout: (_graph, update) => {
      calls.push("relayout");
      sent = update;
    },
  });
  assert.deepEqual(calls, ["forget", "relayout"]);
  // Plotly echoes the ranges Back set; they are not pointer-driven any more.
  assert.equal(memory.onRelayout(sent, signature, true), false);
  assert.deepEqual(memory.held(signature, true), { x: false, y: false });
});

test("Fit to data clears the remembered zoom through the autorange event, as a double-click does", () => {
  const memory = createZoomMemory(createZoomArmLatch(undefined));
  memory.armOnPointerDown();
  memory.onRelayout({ "yaxis.range": [1, 3] }, "plot", true);
  memory.armOnPointerDown();
  let sent: Record<string, unknown> = {};
  runFitToData(fakeGraph(), { relayout: (_graph, update) => void (sent = update) });
  assert.equal(memory.onRelayout(sent, "plot", true), true, "the card's autoscale handling still runs");
  assert.deepEqual(memory.held("plot", true), { x: false, y: false });
});

test("withdrawing a remembered zoom keeps an axis the figure pins to a manual range", () => {
  const memory = createZoomMemory(createZoomArmLatch(undefined));
  memory.armOnPointerDown();
  memory.onRelayout({ "xaxis.range": [2, 3], "yaxis.range": [4, 5] }, "plot", true);
  const figure = { xaxis: { autorange: false, range: [0, 10] }, yaxis: { title: { text: "V" } } } as Partial<Plotly.Layout>;
  const zoomed = memory.apply(figure, "plot", true) as Record<string, { range?: number[] }>;
  assert.deepEqual(zoomed.xaxis.range, [2, 3]);
  memory.reset();
  const withdrawn = memory.apply(figure, "plot", true) as Record<string, { autorange?: boolean; range?: number[] }>;
  assert.deepEqual(withdrawn.xaxis, { autorange: false, range: [0, 10] }, "the manual range comes back");
  assert.equal(withdrawn.yaxis.autorange, true, "an Auto axis is refitted once");
  assert.equal(memory.apply(figure, "plot", true), figure, "only once");
});

test("every analysis plot card takes its Plotly config from the shared toolbar", () => {
  const root = new URL("../src/features/analyses/editor/families/", import.meta.url);
  const cards = readdirSync(root, { recursive: true })
    .map(String)
    .filter((path) => path.endsWith("PlotCard.tsx"));
  assert.ok(cards.length >= 6, cards.join(", "));
  for (const card of cards) {
    const source = readFileSync(new URL(card.replaceAll("\\", "/"), root), "utf8");
    if (!/<Plot\b/.test(source)) continue;
    assert.match(source, /usePlotToolbarConfig\(/, card);
    assert.doesNotMatch(source, /displaylogo|modeBarButtonsToRemove|modeBarButtonsToAdd|downloadImage/, card);
  }
});
