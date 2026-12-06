import assert from "node:assert/strict";
import test from "node:test";
import {
  importRevealDecision, importRevealListReady, importRevealNoticeText, importRevealTarget, queueImportedCells,
} from "../src/importedCellHighlight.ts";

test("overlapping imports keep unseen rows and reveal the latest batch", () => {
  const initial = queueImportedCells(null, [3, 4], 0);
  const next = queueImportedCells(initial, [4, 7], 1);
  assert.deepEqual(next.pending, [3, 4, 7]);
  assert.deepEqual(next.reveal, [4, 7]);
  assert.deepEqual(queueImportedCells(next, [8], next.expiresAt).pending, [8]);
});

test("reveal keeps the current page when possible and respects filtered order", () => {
  const rows = [6, 3, 1, 2, 4].map(id => ({ cell: { id } }));
  assert.deepEqual(importRevealTarget(rows, [6, 2], 2, 2), { id: 2, page: 2 });
  assert.deepEqual(importRevealTarget(rows, [4], 1, 2), { id: 4, page: 3 });
  assert.equal(importRevealTarget(rows, [7], 1, 2), null);
});

// Spec 129 B: 50 library Cells plus 2 imported Cells that sort last. The old
// reveal switched to page 3, which held only the 2 new rows, so the library
// looked as if every other Cell had gone.
test("reveal never switches page by itself; it reports where the imported Cells are", () => {
  const rows = Array.from({ length: 52 }, (_, index) => ({ cell: { id: index + 1 } }));
  const decision = importRevealDecision(rows, [51, 52], 1, 25, true);
  assert.deepEqual(decision, { kind: "elsewhere", id: 51, page: 3, count: 2, pages: [3] });
  assert.equal(importRevealNoticeText(decision as Extract<typeof decision, { kind: "elsewhere" }>),
    "The 2 imported Cells are on page 3.");
  assert.deepEqual(importRevealDecision(rows, [51, 52], 3, 25, true), { kind: "here", id: 51 });
  assert.deepEqual(importRevealDecision(rows, [5, 30, 60], 2, 25, true), { kind: "here", id: 30 });
});

test("reveal waits for a Cell list fetched after the import was queued", () => {
  const batch = queueImportedCells(null, [51], 1_000);
  assert.equal(importRevealListReady(batch, 999, false), false);
  assert.equal(importRevealListReady(batch, 1_200, true), false);
  assert.equal(importRevealListReady(batch, 1_200, false), true);
  const rows = Array.from({ length: 50 }, (_, index) => ({ cell: { id: index + 1 } }));
  assert.deepEqual(importRevealDecision(rows, [51], 1, 25, false), { kind: "wait" });
  // A refreshed list that does not hold the Cells (filtered out) reveals nothing.
  assert.deepEqual(importRevealDecision(rows, [51], 1, 25, true), { kind: "none" });
});

test("notice text names every page the imported Cells are on", () => {
  const rows = Array.from({ length: 120 }, (_, index) => ({ cell: { id: index + 1 } }));
  const spread = importRevealDecision(rows, [30, 80, 110], 1, 25, true);
  assert.equal(importRevealNoticeText(spread as Extract<typeof spread, { kind: "elsewhere" }>),
    "The 3 imported Cells are on pages 2, 4 and 5.");
  const one = importRevealDecision(rows, [100], 1, 25, true);
  assert.equal(importRevealNoticeText(one as Extract<typeof one, { kind: "elsewhere" }>), "The imported Cell is on page 4.");
});
