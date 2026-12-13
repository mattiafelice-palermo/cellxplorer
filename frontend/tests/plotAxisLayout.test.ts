import assert from "node:assert/strict";
import test from "node:test";

import type { PlotAxisStyle } from "../src/api.ts";
import {
  axisLayout,
  axisManualRangeShowsData,
  numericTraceExtent,
  paddedAutoRange,
  timeAxisRange,
} from "../src/features/analyses/editor/plotting/plotAxisLayout.ts";

const manualAxis: PlotAxisStyle = {
  mode: "manual",
  min: 0,
  max: 100,
  tick_mode: "step",
  dtick: 10,
  tick_count: null,
  title_standoff: 14,
  tick_label_standoff: 4,
};

test("automatic time ranges suppress subsecond exaggeration without touching ticks or manual ranges", () => {
  const axis = { ...manualAxis, mode: "auto", tick_mode: "auto" } as const;
  const observed = numericTraceExtent([{y: [null, 0.63720887, 0.63720889]}], "y", ["y"]);
  assert.deepEqual(observed, [0.63720887, 0.63720889]);
  assert.equal(numericTraceExtent([{y: [null, undefined]}], "y", ["y"]), undefined);
  for (const quantity of ["cycle_duration", "charge_time", "discharge_time", "cv_charge_time"]) {
    const [lo, hi] = timeAxisRange(quantity, axis, observed).range!;
    assert.ok(lo < 0.636 && hi > 0.638);
    assert.deepEqual(timeAxisRange(quantity, manualAxis, observed), {});
    assert.deepEqual(timeAxisRange(quantity, { ...axis, type: "log" }, observed), {});
    assert.deepEqual(timeAxisRange(quantity, { ...axis, tick_mode: "count" }, observed), {});
    assert.deepEqual(timeAxisRange(quantity, axis, [1.17, 1.28]), {});
  }
  assert.deepEqual(timeAxisRange("capacity_retention", axis, observed), {});
});

test("axisManualRangeShowsData detects overlap with trace bounds", () => {
  assert.equal(axisManualRangeShowsData(manualAxis, [20, 80]), true);
  assert.equal(axisManualRangeShowsData(manualAxis, [150, 200]), false);
  assert.equal(axisManualRangeShowsData(manualAxis, [50, 50]), true);
  assert.equal(axisManualRangeShowsData({ ...manualAxis, mode: "auto" }, [150, 200]), true);
});

test("auto range padding follows the visible data extent and handles a single value", () => {
  assert.deepEqual(paddedAutoRange([10, 20]), [9.6, 20.4]);
  assert.deepEqual(paddedAutoRange([5, 5]), [4.8, 5.2]);
  assert.equal(paddedAutoRange(undefined), undefined);
});

test("visible trace extents stay scoped to the requested Plotly axes", () => {
  const visibleTraces = [
    { x: [1, 2, 3], y: [0.5, 1.5], xaxis: "x", yaxis: "y" },
    { x: [100, 200], y: [20, 30], xaxis: "x2", yaxis: "y2" },
    { x: [100, 200], y: [-4, -2], xaxis: "x2", yaxis: "y3" },
  ] as unknown as Plotly.Data[];
  assert.deepEqual(numericTraceExtent(visibleTraces, "x", ["x"]), [1, 3]);
  assert.deepEqual(numericTraceExtent(visibleTraces, "y", ["y2"]), [20, 30]);
  assert.deepEqual(numericTraceExtent(visibleTraces, "y", ["y3"]), [-4, -2]);
});

test("axisLayout falls back to auto ranges when manual window hides all data", () => {
  const pinned = axisLayout(manualAxis, [0, 50]);
  assert.deepEqual(pinned.range, [0, 100]);
  assert.equal(pinned.autorange, false);

  const hidden = axisLayout(manualAxis, [200, 300]);
  assert.equal(hidden.range, undefined);
  assert.equal(hidden.autorange, undefined);
  assert.equal(hidden.dtick, undefined);
});

test("axisLayout keeps one-sided manual clamps when data is visible", () => {
  const axis: PlotAxisStyle = { ...manualAxis, max: null };
  const layout = axisLayout(axis, [50, 120]);
  assert.equal(layout.autorange, true);
  assert.deepEqual(layout.autorangeoptions, { minallowed: 0 });
});

test("cycle-aligned manual X ranges stay fixed when the new cycle window is shorter or empty", () => {
  for (const extent of [[20, 80], [200, 300], undefined] as const) {
    const layout = axisLayout(manualAxis, extent ? [...extent] : undefined, { preserveManualRange: true });
    assert.deepEqual(layout.range, [0, 100]);
    assert.equal(layout.autorange, false);
    assert.equal(layout.dtick, 10);
  }
  assert.deepEqual(axisLayout({ ...manualAxis, max: null }, [0, 10], { preserveManualRange: true }).autorangeoptions,
    { minallowed: 0 });
});

import { numericDraft } from "../src/components/numericDraft.ts";

test("signed drafts survive a pause, distinguish clearing from invalid, and respect limits", () => {
  for (const draft of ["-", "-0", "-0.", "1.", "", ".", "-."]) {
    assert.equal(numericDraft(draft, false, {}), undefined);
  }
  assert.equal(numericDraft("-", true, {}), undefined);
  assert.equal(numericDraft("", true, {}), null);
  assert.equal(numericDraft("-0.25", false, {}), -0.25);
  assert.equal(numericDraft("0", true, {}), 0);
  assert.equal(numericDraft("-3", true, { min: 1 }), 1);
  assert.equal(numericDraft("2.5", true, { allowDecimal: false }), undefined);
  assert.equal(numericDraft("9".repeat(400), true, {}), undefined);
});
