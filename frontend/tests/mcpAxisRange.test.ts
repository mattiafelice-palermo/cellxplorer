import assert from "node:assert/strict";
import test from "node:test";

import { pointsOutsideAxisRanges } from "../src/features/mcp/mcpAxisRange.ts";

test("points outside a manual range are counted per axis, never dropped (Spec 126.18)", () => {
  const figure = {
    data: [
      { name: "LRC SK-07", x: [10.4, 11.07, 11.08, 11.1], y: [3.46, 3.49, 0.1624, 3.23] },
      { name: "AI SK-01", x: [0, 50, 114], y: [3.3, 3.2, 2.8] },
      { name: "hidden", x: [1], y: [-5], visible: "legendonly" as const },
    ],
    layout: { xaxis: { title: { text: "Specific capacity (mAh/g)" } }, yaxis: { range: [2.7, 3.7], title: { text: "Voltage (V)" } } },
  };
  assert.deepEqual(pointsOutsideAxisRanges(figure), [
    { axis: "y", title: "Voltage (V)", range: [2.7, 3.7], below: 1, above: 0, min: 0.1624, max: 0.1624, lines: ["LRC SK-07"] },
  ]);
});

test("automatic, reversed, log and secondary axes", () => {
  const figure = {
    data: [
      { name: "CE", x: [1, 2, 3], y: [99, 150, 20], yaxis: "y2" },
      { name: "Capacity", x: [1, 2, 3], y: [0.5, 5, 500] },
    ],
    layout: {
      xaxis: { range: [3, 1] }, // given high to low: still [1, 3]
      yaxis: { type: "log", range: [0, 2] }, // 1 to 100
      yaxis2: { range: [80, 105], autorange: true }, // automatic wins over a stale range
    },
  };
  const found = pointsOutsideAxisRanges(figure);
  assert.equal(found.length, 1);
  assert.equal(found[0].axis, "y");
  assert.equal(found[0].below, 1);
  assert.equal(found[0].above, 1);
  assert.equal(found[0].min, 0.5);
  assert.equal(found[0].max, 500);
});

test("nothing is reported when every point is inside or the axis is automatic", () => {
  assert.deepEqual(
    pointsOutsideAxisRanges({ data: [{ x: [1, 2], y: [null, Number.NaN] }], layout: { yaxis: { range: [0, 1] } } }),
    [],
  );
  assert.deepEqual(pointsOutsideAxisRanges({ data: [{ x: [1, 2], y: [-10, 10] }], layout: {} }), []);
});
