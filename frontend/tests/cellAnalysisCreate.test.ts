import test from "node:test";
import assert from "node:assert/strict";

import {
  analysisEntriesForCells,
  defaultAnalysisNameForCells,
  excludedReplicateGroupsNote,
  importedAnalysisEntries,
  IMPORT_ANALYSIS_CONFIRM_ABOVE,
} from "../src/cellAnalysisCreate.ts";

test("import uses only the full ordered commit and counts new Cells", () => {
  assert.equal(IMPORT_ANALYSIS_CONFIRM_ABOVE, 30);
  assert.deepEqual(importedAnalysisEntries([9, 2], 2), [{ kind: "cell", ref_id: 9 }, { kind: "cell", ref_id: 2 }]);
  for (const ids of [undefined, [], [9], [9, 9], [9, 0], [9, 2.5]]) {
    assert.equal(importedAnalysisEntries(ids, 2), null);
  }
});

test("one Cell names the analysis after the Cell, several count them", () => {
  assert.equal(defaultAnalysisNameForCells([{ name: " NMC811_cell_03 " }], 1), "NMC811_cell_03");
  assert.equal(defaultAnalysisNameForCells([{ name: "a" }, { name: "b" }, { name: "c" }], 3), "Analysis of 3 cells");
  // The Cell list has not loaded the selected Cell: fall back to the count.
  assert.equal(defaultAnalysisNameForCells([], 1), "Analysis of 1 cell");
});

test("samples follow the table order, then selected Cells a filter hides", () => {
  const entries = analysisEntriesForCells([5, 3, 9, 1], new Set([1, 9, 42, 5]));
  assert.deepEqual(entries.map((entry) => entry.ref_id), [5, 9, 1, 42]);
  assert.ok(entries.every((entry) => entry.kind === "cell"));
});

test("selected replicate groups are named as left out", () => {
  assert.equal(excludedReplicateGroupsNote(0), null);
  assert.match(excludedReplicateGroupsNote(1) ?? "", /The selected replicate group is not included/);
  assert.match(excludedReplicateGroupsNote(3) ?? "", /The 3 selected replicate groups/);
});
