import assert from "node:assert/strict";
import test from "node:test";

import {
  CANVAS_MAX_AREA,
  figureUsesWebgl,
  glPixelRatioForExport,
  isEmptyImageDataUrl,
  largestRasterWidth,
  rasterSizeProblem,
} from "../src/features/analyses/editor/plotting/imageSizeLimits.ts";

test("ordinary and large exports inside the canvas limits pass", () => {
  assert.equal(rasterSizeProblem(4000, 4834), null);
  assert.equal(rasterSizeProblem(12000, 14500), null);
  assert.equal(rasterSizeProblem(32767, 2000), null);
});

test("the sizes that drew an empty image are refused with the largest width", () => {
  // Measured in Chromium: 16 000 px wide at this shape drew nothing.
  const problem = rasterSizeProblem(16000, 19342);
  assert.ok(problem);
  assert.match(problem, /309 million pixels/);
  const largest = largestRasterWidth(16000, 19342);
  assert.ok(largest * Math.round((19342 / 16000) * largest) <= CANVAS_MAX_AREA * 1.001);
  assert.match(problem, new RegExp(largest.toLocaleString("en-US")));
});

test("a side over 32 767 px is refused even when the area is small", () => {
  const problem = rasterSizeProblem(40000, 500);
  assert.ok(problem);
  assert.match(problem, /side longer than 32,767 px/);
  assert.equal(largestRasterWidth(40000, 500), 32767);
});

test("WebGL is drawn at the export scale, within Plotly's range and the GPU's buffer", () => {
  assert.equal(glPixelRatioForExport(1, 900, 600, 16384), 2);
  assert.equal(glPixelRatioForExport(3.3, 900, 600, 16384), 3.3);
  assert.equal(glPixelRatioForExport(4.44, 900, 1088, 16384), 4);
  assert.equal(glPixelRatioForExport(4.44, 900, 1088, 4096), 3.76);
  assert.equal(glPixelRatioForExport(4.44, 900, 1088, null), 4);
  assert.equal(glPixelRatioForExport(4, 9000, 9000, 4096), 1);
});

test("WebGL traces and empty images are recognised", () => {
  assert.equal(figureUsesWebgl([{ type: "scatter" }, { type: "scattergl" }]), true);
  assert.equal(figureUsesWebgl([{ type: "scatter" }, {}]), false);
  assert.equal(isEmptyImageDataUrl("data:,"), true);
  assert.equal(isEmptyImageDataUrl("data:image/png;base64,"), true);
  assert.equal(isEmptyImageDataUrl(""), true);
  assert.equal(isEmptyImageDataUrl(`data:image/png;base64,${"A".repeat(200)}`), false);
});
