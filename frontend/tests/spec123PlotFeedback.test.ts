import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test, { mock } from "node:test";

import {
  normalizedRowStride,
  strideColumns,
  TIME_CAPACITY_EXPORT_TOTAL_POINTS,
  timeCapacityExportPointBudget,
} from "../src/features/analyses/editor/plotting/plotExport.ts";
import { createZoomArmLatch, ZOOM_ARM_GRACE_MS } from "../src/features/analyses/editor/plotting/zoomArmLatch.ts";
import { balanceEndSummary, balanceStopShapes } from "../src/features/analyses/editor/families/time-capacity/timeCapacityBalanceStop.ts";
import { sampleMembershipSignature } from "../src/features/analyses/editor/families/time-capacity/timeCapacityZoomScope.ts";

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

test("adding or removing a sample changes the zoom scope; hiding one does not", () => {
  const entries = [{ kind: "cell", ref_id: 1 }, { kind: "replicate_group", ref_id: 2 }];
  const base = sampleMembershipSignature({ entries });
  // Review 1, F1: the eye stores a hidden Cell as an exclusion, and hidden groups and series separately.
  const hidden = {
    entries,
    exclusions: [{ cell_id: 1, entry_kind: "cell", entry_ref_id: 1 }],
    hidden_replicate_group_ids: [2],
  };
  assert.equal(sampleMembershipSignature(hidden), base);
  assert.notEqual(sampleMembershipSignature({ entries: entries.slice(0, 1) }), base);
  assert.notEqual(sampleMembershipSignature({ entries: [...entries, { kind: "cell", ref_id: 3 }] }), base);
});

test("the card scopes zoom memory and Plotly UI state by sample membership", () => {
  const source = readFileSync(
    new URL("../src/features/analyses/editor/families/time-capacity/TimeCapacityPlotCard.tsx", import.meta.url),
    "utf8",
  );
  assert.match(source, /const sampleMembershipSignature = membershipSignature\(spec\.selection\);/);
  assert.match(source, /plotAxisStyle\.y2_axis\.mode\}\|\$\{sampleMembershipSignature\}`;\r?\n  const zoom = useZoomMemory\(/);
  assert.match(source, /next\.uirevision = `\$\{plotKey\}\|\$\{base\.uirevision\}\|\$\{textSignature\(sampleMembershipSignature\)\}`/);
});

test("an image export budget is per pixel and shared across many Cells", () => {
  assert.equal(timeCapacityExportPointBudget(800), 20_000);
  assert.equal(timeCapacityExportPointBudget(4000), 40_000);
  assert.equal(timeCapacityExportPointBudget(100_000), 250_000);
  assert.equal(timeCapacityExportPointBudget(Number.NaN), 20_000);
  assert.equal(timeCapacityExportPointBudget(4000, 10), 40_000);
  assert.equal(timeCapacityExportPointBudget(4000, 60), Math.floor(TIME_CAPACITY_EXPORT_TOTAL_POINTS / 60));
  assert.equal(timeCapacityExportPointBudget(4000, 5000), 1_000, "never below the server's minimum");
});

test("the balance notice says only what the plot shows", () => {
  const summary = balanceEndSummary([
    { cell_id: 1, cell_name: "A", stop_x: 3 },
    { cell_id: 2, cell_name: "B", unknown_from_start: true },
    { cell_id: 3, cell_name: "C" },
    { cell_id: 4 },
  ]);
  assert.deepEqual(summary, { names: ["A", "B", "C", "Cell 4"], drawn: ["A"], fromStart: ["B"], outside: ["C", "Cell 4"] });
});
