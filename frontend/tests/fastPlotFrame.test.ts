import assert from "node:assert/strict";
import test from "node:test";

import {
  MIN_POINTS_SAVED,
  drawnIndices,
  extremeIndices,
  frameableTrace,
  isUniformMarkerTrace,
  plotFrame,
  plotlyRound,
  pointLooks,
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
  assert.equal(frame.reduced[0], null);
  const reduced = frame.reduced[1]!;
  assert.equal(reduced.source, 1);
  assert.equal(reduced.split, false);
  assert.deepEqual(frame.data[1].x, reduced.kept.map((i) => i));
  assert.equal(reduced.points.length, 500);
  assert.ok(reduced.kept.length <= 4);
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

// Spec 132.5: lines and markers, and points of several looks.

test("lines and markers, and per-point looks, can use the frame", () => {
  assert.deepEqual(frameableTrace(markers(10, { mode: "lines+markers" })), { lines: true });
  assert.deepEqual(frameableTrace(markers(10, { mode: "markers+lines" })), { lines: true });
  assert.deepEqual(frameableTrace(markers(10)), { lines: false });
  assert.equal(frameableTrace(markers(10, { mode: "lines" })), null);
  assert.equal(frameableTrace(markers(10, { mode: "lines+markers+text" })), null);
  const sizes = Array.from({ length: 10 }, (_, i) => (i === 3 ? 11 : 5));
  assert.ok(frameableTrace(markers(10, { marker: { color: "#000", size: sizes } })));
  assert.ok(frameableTrace(markers(10, { marker: { color: Array(10).fill("#000") } })));
  // A number in a colour array goes through a colour scale.
  assert.equal(frameableTrace(markers(10, { marker: { color: Array(10).fill(1) } })), null);
  assert.equal(frameableTrace(markers(10, { marker: { size: sizes.slice(0, 5) } })), null);
  assert.equal(frameableTrace(markers(10, { marker: { angle: Array(10).fill(30) } })), null);
  // A line backed off from its markers depends on them.
  assert.equal(frameableTrace(markers(10, { mode: "lines+markers", line: { backoff: 4 } })), null);
  assert.equal(frameableTrace(markers(10, { mode: "lines+markers", marker: { standoff: 2 } })), null);
  // Review M1: an arrow symbol backs the line off by default.
  for (const symbol of ["arrow-up", "arrow-bar-left-open", 53, 145, ["circle", "arrow"]]) {
    assert.equal(frameableTrace(markers(10, { mode: "lines+markers", marker: { color: "#000", symbol } })), null);
  }
  assert.ok(frameableTrace(markers(10, { marker: { color: "#000", symbol: "arrow-up" } })));
});

test("points are grouped by their look, in order of first appearance", () => {
  const trace = markers(6, {
    marker: { color: ["a", "a", "b", "a", "b", "a"], size: [5, 5, 5, 8, 5, 5] },
  });
  assert.deepEqual(pointLooks(trace), [0, 0, 1, 2, 1, 0]);
  assert.deepEqual(pointLooks(markers(4)), [0, 0, 0, 0]);
  // Review M2: a per-point standoff moves a marker, so it is part of the look.
  assert.deepEqual(pointLooks(markers(3, { marker: { angle: 45, standoff: [0, 8, 0] } })), [0, 1, 0]);
});

test("each look keeps its own extremes", () => {
  // Look 1 (one large point) sits inside look 0's range but widens the axis
  // by its own size, so it is kept.
  const x = [0, 1, 2, 3, 4];
  const y = [0, 1, 2, 1, 0];
  assert.deepEqual(extremeIndices(x, y), [0, 2, 4]);
  assert.deepEqual(extremeIndices(x, y, [0, 0, 0, 1, 0]), [0, 2, 3, 4]);
});

test("a lines-and-markers trace is drawn as its line and its reduced points", () => {
  const trace = markers(500, { mode: "lines+markers", line: { color: "#12b886", width: 2 } });
  // Review H1: without a set legend, Plotly would count the line half.
  assert.equal(plotFrame([trace]), null);
  const frame = plotFrame([trace], { showlegend: true });
  assert.ok(frame);
  assert.equal(frame.data.length, 2);
  assert.deepEqual(frame.lineHalf, [true, false]);
  // The line half: every point, no markers, not in the legend.
  assert.equal(frame.data[0].mode, "lines");
  assert.equal(frame.data[0].showlegend, false);
  assert.equal((frame.data[0].x as number[]).length, 500);
  // The points half keeps the mode, so the legend shows line and marker.
  assert.equal(frame.data[1].mode, "lines+markers");
  assert.equal(frame.reduced[0], null);
  assert.equal(frame.reduced[1]!.split, true);
  assert.ok((frame.data[1].x as number[]).length <= 4);
});

test("no trace is split when a colour depends on a trace's position", () => {
  const split = markers(500, { mode: "lines+markers", line: { color: "#12b886" } });
  // Plotly colours this one by its position, which a split would move.
  const implicit = { type: "scatter", mode: "lines", x: [0, 1], y: [0, 1] };
  const frame = plotFrame([split, implicit], { showlegend: true });
  assert.equal(frame, null);
  // A band's line of width 0 is not drawn, so its colour does not matter.
  const band = {
    type: "scatter", fill: "toself", fillcolor: "rgba(0,0,0,0.2)", line: { width: 0 },
    x: Array.from({ length: 40 }, (_, i) => i), y: Array.from({ length: 40 }, () => 1),
  };
  assert.ok(plotFrame([band, split], { showlegend: false }));
  // Markers alone are never split, so they keep the frame.
  assert.ok(plotFrame([markers(500), implicit]));
});

test("reduced per-point values keep their points, and the legend is checked", () => {
  const n = 400;
  const sizes = Array.from({ length: n }, (_, i) => (i === 7 ? 11 : 0));
  const colours = Array.from({ length: n }, (_, i) => (i % 2 ? "#111" : "#222"));
  const trace = markers(n, { marker: { color: colours, size: sizes } });
  const frame = plotFrame([trace]);
  assert.ok(frame);
  const reduced = frame.reduced[0]!;
  const marker = frame.data[0].marker as { color: string[]; size: number[] };
  assert.deepEqual(marker.size, reduced.kept.map((i) => sizes[i]));
  assert.deepEqual(marker.color, reduced.kept.map((i) => colours[i]));
  // The first point (the legend's colour) and a point of each look are kept.
  assert.ok(reduced.kept.includes(0));
  assert.ok(reduced.kept.includes(7));
  // Plotly's legend shows the bounded mean size: 0.03 and the kept points'
  // mean are both drawn at the minimum of 2.
  assert.equal(reduced.legendSame, true);
  const large = Array.from({ length: n }, (_, i) => (i < 200 ? 4 : 12));
  const uneven = plotFrame([markers(n, { marker: { color: "#000", size: large } })]);
  assert.ok(uneven);
  // Mean 8 over all points, but the kept points of each look are equally many.
  assert.equal(uneven.reduced[0]!.legendSame, true);
  const skewed = Array.from({ length: n }, (_, i) => (i < 300 ? 4 : 12));
  const lopsided = plotFrame([markers(n, { marker: { color: "#000", size: skewed } })]);
  assert.equal(lopsided!.reduced[0]!.legendSame, false);
});
