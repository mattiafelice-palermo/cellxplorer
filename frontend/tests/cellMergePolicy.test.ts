import assert from "node:assert/strict";
import test from "node:test";

import {
  acceptedFindingCodes, formatGap, mergeConfirmState, mergeGapText, mergeSuccessMessage, mergeUseText, otherCellChoices,
} from "../src/cellMergePolicy.ts";

const finding = (severity: "blocking" | "confirmation", code = "gap") => ({
  id: `${code}-1`, code, severity, source_keys: [], title: code, message: `${code} message`, details: {},
});
const preview = (over: Record<string, unknown> = {}) => ({
  cell: { id: 1, name: "A" },
  other: { id: 2, name: "B" },
  findings: [],
  blocking_findings: [],
  confirmation_findings: [],
  inspection_complete: true,
  suggested_order: [],
  moves_sources: [],
  last_measurement_of_cell: "2026-01-01T00:00:00Z",
  first_measurement_of_other: "2026-01-01T01:00:00Z",
  uses: [],
  reasons: [],
  can_merge: true,
  ...over,
}) as never;

test("the choices exclude this cell and archived cells and are sorted", () => {
  const choices = otherCellChoices([{ id: 1, name: "A" }, { id: 3, name: "Zed" }, { id: 2, name: "B" }, { id: 4, name: "Old", archived: true }], 1);
  assert.deepEqual(choices, [{ value: "2", label: "B" }, { value: "3", label: "Zed" }]);
});

test("nothing can be confirmed before the check has answered or while it is preparing", () => {
  assert.equal(mergeConfirmState(undefined, false).canConfirm, false);
  const preparing = mergeConfirmState(preview({ inspection_complete: false }), true);
  assert.equal(preparing.preparing, true);
  assert.equal(preparing.canConfirm, false);
});

test("a clean preview can be confirmed", () => {
  assert.equal(mergeConfirmState(preview(), false).canConfirm, true);
});

test("blocking reasons or a used cell disable confirmation and are listed", () => {
  const state = mergeConfirmState(preview({ reasons: ["Cell 'B' is still used by: analysis 'X'."], can_merge: false }), true);
  assert.equal(state.canConfirm, false);
  assert.equal(state.blockers.length, 1);
});

test("confirmation findings need the tick", () => {
  const withFinding = preview({ confirmation_findings: [finding("confirmation")] });
  assert.equal(mergeConfirmState(withFinding, false).needsTick, true);
  assert.equal(mergeConfirmState(withFinding, false).canConfirm, false);
  assert.equal(mergeConfirmState(withFinding, true).canConfirm, true);
  assert.deepEqual(acceptedFindingCodes(withFinding), ["gap"]);
});

test("gap text", () => {
  assert.equal(mergeGapText(preview()), "60 min");
  assert.equal(mergeGapText(preview({ first_measurement_of_other: null })), null);
  assert.equal(formatGap(-120), "overlap of 2 min");
  assert.equal(formatGap(30), "30 s");
});

test("use text and success message", () => {
  assert.equal(mergeUseText({ kind: "analysis", name: "X", via: "replicate group" }), "Analysis 'X' (through a replicate group)");
  assert.equal(mergeUseText({ kind: "notes", detail: "the cell has notes" }), "The cell has notes");
  assert.match(mergeSuccessMessage({ cell: { name: "A" }, removed_cell: { name: "B" }, moved_source_ids: [5] }), /Moved 1 source of B to the end of A/);
});
