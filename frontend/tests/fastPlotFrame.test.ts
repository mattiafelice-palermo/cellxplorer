import assert from "node:assert/strict";
import test from "node:test";

import {
  MIN_POINTS_SAVED,
  drawnIndices,
  extremeIndices,
  isUniformMarkerTrace,
  plotFrame,
  plotlyRound,
} from "../src/features/analyses/editor/artifacts/fastPlotFrame.ts";

function markers(n: number, extra: Record<string, unknown> = {}) {
  return {
    type: "scatter",
    mode: "markers",
    x: Array.from({ length: n }, (_, i) => i),
    y: Array.from({ length: n }, (_, i) => Math.sin(i)),
    marker: { color: "#12b886", size: 5 },
    ...extra,
  };
}

test("only identical-looking numeric marker traces are reduced", () => {
  assert.equal(isUniformMarkerTrace(markers(10)), true);
  assert.equal(isUniformMarkerTrace(markers(10, { mode: "lines+markers" })), false);
  assert.equal(isUniformMarkerTrace(markers(10, { type: "scattergl" })), false);
  assert.equal(isUniformMarkerTrace(markers(10, { visible: "legendonly" })), false);
  assert.equal(isUniformMarkerTrace(markers(10, { fill: "toself" })), false);
  assert.equal(isUniformMarkerTrace(markers(10, { marker: { color: ["#000"] } })), false);
  assert.equal(isUniformMarkerTrace(markers(10, { marker: { line: { width: [1, 2] } } })), false);
  assert.equal(isUniformMarkerTrace(markers(10, { selectedpoints: [1] })), false);
  assert.equal(isUniformMarkerTrace(markers(10, { error_y: { array: [1] } })), false);
  assert.equal(isUniformMarkerTrace(markers(3, { x: ["2026-01-01", "2026-01-02", "2026-01-03"] })), false);
  // Text is not drawn in "markers" mode, so hover text does not stop it.
  assert.equal(isUniformMarkerTrace(markers(10, { text: Array(10).fill("a") })), true);
});

test("traces Plotly would draw differently from a frame keep Plotly's own export", () => {
  // Spec 132.3 review L8.
  assert.equal(isUniformMarkerTrace(markers(10, { stackgroup: "one" })), false);
  assert.equal(isUniformMarkerTrace(markers(10, { cliponaxis: false })), false);
  assert.equal(isUniformMarkerTrace(markers(10, { marker: { maxdisplayed: 5 } })), false);
  const shorter = markers(10);
  shorter.y = (shorter.y as number[]).slice(0, 8);
  assert.equal(isUniformMarkerTrace(shorter), false);
});

test("each axis keeps its own extremes, also of points not drawn", () => {
  // x = 9 has no y: Plotly still widens the x axis to it.
  const x = [3, 1, 5, 9, 2];
  const y = [0.5, 0.1, 0.9, null, -0.2];
  assert.deepEqual(extremeIndices(x, y), [1, 3, 4, 2].sort((a, b) => a - b));
  assert.deepEqual(drawnIndices(x, y), [0, 1, 2, 4]);
  assert.deepEqual(extremeIndices([null, Number.NaN], [1, 2]), [0, 1]);
  assert.deepEqual(extremeIndices([null], [null]), []);
});

test("the frame keeps extremes and every other trace whole", () => {
  const band = { type: "scatter", fill: "toself", x: [0, 1, 1, 0], y: [0, 0, 1, 1] };
  const data = [band, markers(500), markers(400)];
  const frame = plotFrame(data);
  assert.ok(frame);
  assert.equal(frame.data[0], band);
  assert.equal(frame.kept[0], null);
  const kept = frame.kept[1]!;
  assert.deepEqual(frame.data[1].x, kept.map((i) => i));
  assert.equal(frame.points[1]!.length, 500);
  assert.ok(kept.length <= 4);
  // The source figure is not changed.
  assert.equal((data[1].x as number[]).length, 500);
});

test("a figure with little to gain keeps Plotly's own export", () => {
  assert.equal(plotFrame([markers(MIN_POINTS_SAVED / 2)]), null);
  assert.equal(plotFrame([{ type: "scatter", mode: "lines", x: [1, 2], y: [1, 2] }]), null);
});

test("positions round as Plotly writes them", () => {
  assert.equal(plotlyRound(12.345678), 12.35);
  assert.equal(plotlyRound(-0.004), -0);
  assert.equal(plotlyRound(100), 100);
});
