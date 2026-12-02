import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test, { mock } from "node:test";

import { normalizedRowStride, strideColumns } from "../src/features/analyses/editor/plotting/plotExport.ts";
import { createZoomArmLatch, ZOOM_ARM_GRACE_MS } from "../src/features/analyses/editor/plotting/zoomArmLatch.ts";
import { balanceStopShapes } from "../src/features/analyses/editor/families/time-capacity/timeCapacityBalanceStop.ts";

test("a data export stride keeps every Nth row and each column's last row", () => {
  const columns = [
    { header: "x", values: [0, 1, 2, 3, 4, 5, 6, 7] },
    { header: "y", values: [10, 11, 12] },
    { header: "empty", values: [] },
  ];
  assert.equal(strideColumns(columns, 1), columns);
  assert.deepEqual(strideColumns(columns, 3).map((column) => column.values), [[0, 3, 6, 7], [10, 12], []]);
  assert.deepEqual(strideColumns(columns, 1000)[0].values, [0, 7]);
  for (const [value, expected] of [[undefined, 1], [0, 1], [2.6, 3], [5000, 1000], ["x", 1]] as const) {
    assert.equal(normalizedRowStride(value), expected);
  }
});

test("an incomplete balance draws a dotted marker only where its stop is shown", () => {
  const shapes = balanceStopShapes(
    [{ cell_id: 1, cell_name: "A", stop_x: 12.5 }, { cell_id: 2, cell_name: "B" }, { cell_id: 3, stop_x: Number.NaN }],
    (cellId) => (cellId === 1 ? "#123456" : undefined),
  );
  assert.equal(shapes.length, 1);
  assert.deepEqual(
    { x0: shapes[0].x0, x1: shapes[0].x1, xref: shapes[0].xref, yref: shapes[0].yref },
    { x0: 12.5, x1: 12.5, xref: "x", yref: "paper" },
  );
  assert.equal((shapes[0].line as { color: string }).color, "#123456");
  assert.equal(balanceStopShapes([{ cell_id: 4, stop_x: 1 }], () => undefined).length, 1);
});

test("a press that produced no relayout does not keep the zoom latch open", () => {
  mock.timers.enable({ apis: ["setTimeout"] });
  const target = Object.assign(new EventTarget(), {
    setTimeout: (callback: () => void, delay: number) => setTimeout(callback, delay),
    clearTimeout: (handle: ReturnType<typeof setTimeout>) => clearTimeout(handle),
  });
  try {
    const latch = createZoomArmLatch(target as never);
    assert.equal(latch.armed(), false);
    // A drag: Plotly reports the zoom shortly after the pointer is released.
    latch.arm();
    target.dispatchEvent(new Event("pointerup"));
    mock.timers.tick(ZOOM_ARM_GRACE_MS / 3);
    assert.equal(latch.armed(), true);
    // A legend or toolbar click with no relayout: the latch closes after the grace period.
    mock.timers.tick(ZOOM_ARM_GRACE_MS);
    assert.equal(latch.armed(), false);
    // A held press stays armed; a cancelled pointer closes it too.
    latch.arm();
    mock.timers.tick(ZOOM_ARM_GRACE_MS * 3);
    assert.equal(latch.armed(), true);
    target.dispatchEvent(new Event("pointercancel"));
    mock.timers.tick(ZOOM_ARM_GRACE_MS + 1);
    assert.equal(latch.armed(), false);
    latch.arm();
    latch.disarm();
    assert.equal(latch.armed(), false);
  } finally {
    mock.timers.reset();
  }
});

test("Time/Capacity zoom memory and Plotly UI state reset when samples are added or removed", () => {
  const source = readFileSync(
    new URL("../src/features/analyses/editor/families/time-capacity/TimeCapacityPlotCard.tsx", import.meta.url),
    "utf8",
  );
  assert.match(source, /plotAxisStyle\.y2_axis\.mode\}\|\$\{sampleMembershipSignature\}`;\r?\n  const zoom = useZoomMemory\(/);
  assert.match(source, /next\.uirevision = `\$\{plotKey\}\|\$\{base\.uirevision\}\|\$\{textSignature\(sampleMembershipSignature\)\}`/);
  const plot = readFileSync(new URL("../src/components/Plot.tsx", import.meta.url), "utf8");
  assert.match(plot, /if \(internalVisibilityUpdateDepthRef\.current > 0\) return;\r?\n\s+props\.onRelayout\?\.\(event\);/);
});
