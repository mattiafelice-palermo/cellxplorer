import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

import {
  blockPlotlyLegendVisibility,
  disablePlotlyLegendVisibility,
} from "../src/features/analyses/editor/policies/analysisVisibility.ts";

test("the shared Plotly legend policy blocks click and double-click mutations", () => {
  assert.equal(blockPlotlyLegendVisibility(), false);
  assert.deepEqual(
    disablePlotlyLegendVisibility({
      legend: { orientation: "h", itemclick: "toggleothers", itemdoubleclick: "toggle" },
      height: 400,
    }),
    {
      legend: { orientation: "h", itemclick: false, itemdoubleclick: false },
      height: 400,
    },
  );
});

test("legend policy supplies a passive legend even when a plot has no layout", () => {
  assert.deepEqual(disablePlotlyLegendVisibility(undefined), {
    legend: { itemclick: false, itemdoubleclick: false },
  });
});

test("shared Plot memoizes the passive layout by incoming layout identity", () => {
  const source = readFileSync(new URL("../src/components/Plot.tsx", import.meta.url), "utf8");
  assert.match(source, /const passiveLayout = useMemo\(/);
  assert.match(source, /useMeasuredLegend\(navigationGraph, props\.data, props\.layout,/);
  assert.match(source, /disablePlotlyLegendVisibility\(measured\.layout\),\s*\[measured\.layout\]/);
  assert.match(source, /layout=\{passiveLayout\}/);
});

test("Plotly CSS zoom compensation keeps Plotly drag origins and scales aligned", () => {
  const source = readFileSync(
    new URL("../src/features/analyses/editor/plotting/plotRuntime.ts", import.meta.url),
    "utf8",
  );
  assert.match(source, /applyPlotlyCssZoomInteractionScale/);
  assert.match(source, /patchPlotlyInverseTransformCalculation/);
  assert.match(source, /_invTransform/);
  assert.match(source, /baseX \/ scale\.x/);
  assert.match(source, /baseY \/ scale\.y/);
});
