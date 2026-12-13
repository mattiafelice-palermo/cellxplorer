import assert from "node:assert/strict";
import test from "node:test";
import {
  extendZoom, hiddenGrowth, seriesEnds, type RangeSnapshot,
} from "../src/features/analyses/editor/plotting/updatedRange.ts";

function snapshot(revision: string, right: number, scope = "cycles"): RangeSnapshot {
  return { scope, revision, ends: new Map([["short", right], ["long", 600]]) };
}

test("only new hidden growth on a comparable revision prompts, even behind a longer Cell", () => {
  const prior = snapshot("a", 450);
  const updated = snapshot("b", 470);
  assert.equal(hiddenGrowth(prior, updated, 430), 470);
  assert.equal(hiddenGrowth(prior, updated, null), null); // Auto or lower limit only
  assert.equal(hiddenGrowth(prior, updated, 470), null);
  assert.equal(hiddenGrowth(prior, updated, 500), null);
  assert.equal(hiddenGrowth(undefined, updated, 430), null);
  assert.equal(hiddenGrowth(prior, snapshot("a", 470), 430), null);
  assert.equal(hiddenGrowth(prior, snapshot("b", 470, "other window"), 430), null);
  assert.equal(hiddenGrowth(updated, snapshot("c", 470), 430), null);
  assert.equal(hiddenGrowth(updated, snapshot("c", 460), 430), null);
  assert.equal(hiddenGrowth(updated, snapshot("c", 480), 430), 480);
});

test("series endpoints ignore gaps, hidden traces and new visibility, and combine split segments by Cell", () => {
  const trace = (id: number, end: number) => ({
    cellxplorer_series: "group", cellxplorer_analysis_sample: { cell_id: id },
    x: [1, end, 900, Infinity, 700], y: [3, 4, null, 3, NaN],
  });
  const ends = seriesEnds([
    trace(1, 25), trace(2, 120), trace(1, 10), { ...trace(2, 230), visible: false },
    { ...trace(1, 800), visible: "legendonly" }, { x: [500], y: [1] },
  ]);
  assert.deepEqual([...ends.values()], [25, 120]);
  const next = seriesEnds([trace(1, 32), trace(2, 120), trace(3, 700)]);
  assert.equal(hiddenGrowth({ scope: "time", revision: "a", ends },
    { scope: "time", revision: "b", ends: next }, 20), 32);
});

test("extension keeps the lower bound and never shrinks the zoom or confuses logarithmic coordinates", () => {
  assert.deepEqual(extendZoom([3.5, 10], 45, false), [3.5, 45]);
  assert.deepEqual(extendZoom([-1, 1], 1000, true), [-1, 3]);
  assert.equal(extendZoom([-1, 1], 0, true), null);
  assert.equal(extendZoom([3, 10], 9, false), null);
  assert.equal(extendZoom([], 10, false), null);
});
