import assert from "node:assert/strict";
import test from "node:test";

import {
  acceptedFindingCodes, confirmationKey, confirmedFindingIds, earlierGroupForced, earlierGroupOpen, entryLabel, formatGap, mergeConfirmState, mergeFindingColor, mergeFindingText,
  mergeFindingTitle, mergeFoldersText, mergeGapText, mergeNotesText, mergeSuccessMessage, mergeUseText, otherCellChoices, splitMergeFindings,
} from "../src/cellMergePolicy.ts";

const finding = (severity: "blocking" | "confirmation" | "info", code = "gap") => ({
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

test("a blocking finding is listed once: as a finding, not again among the reasons", () => {
  const blocking = finding("blocking", "timestamp_overlap");
  const state = mergeConfirmState(
    preview({ blocking_findings: [blocking], findings: [blocking], reasons: [blocking.message, "Cell 'B' is still used by: replicate group 'G'."], can_merge: false }),
    true,
  );
  assert.deepEqual(state.blockers, ["Cell 'B' is still used by: replicate group 'G'."]);
  assert.equal(state.canConfirm, false);
});

test("the tick belongs to the set of confirmation findings it was given for", () => {
  const one = preview({ confirmation_findings: [finding("confirmation", "a")] });
  const two = preview({ confirmation_findings: [finding("confirmation", "a"), finding("confirmation", "b")] });
  assert.notEqual(confirmationKey(one), confirmationKey(two));
  assert.equal(confirmationKey(one), confirmationKey(preview({ confirmation_findings: [finding("confirmation", "a")] })));
  assert.equal(confirmationKey(undefined), "");
});

test("finding text leaves out the internal source keys", () => {
  const text = mergeFindingText({ title: "Gap", message: "There is a gap." });
  assert.equal(text, "Gap: There is a gap.");
  assert.equal(mergeFindingText({ title: "Gap", message: "Gap between files." }), "Gap between files.");
});

test("findings that involve a moved source come first; the cell's own earlier findings are grouped apart", () => {
  const mine = { ...finding("confirmation", "gap_a"), id: "gap_a-1", source_keys: ["existing-1", "existing-2"] };
  const boundary = { ...finding("confirmation", "gap_b"), id: "gap_b-1", source_keys: ["existing-2", "existing-7"] };
  const blocking = { ...finding("blocking", "overlap"), id: "overlap-1", source_keys: ["existing-1", "existing-2"] };
  const groups = splitMergeFindings(preview({ findings: [mine, boundary, blocking], moves_sources: [{ source_file_id: 7, filename: "b.ndax" }] }));
  assert.deepEqual(groups.involvingMoved.map((f) => f.id), ["gap_b-1", "overlap-1"]);
  assert.deepEqual(groups.alreadyInCell.map((f) => f.id), ["gap_a-1"]);
});

test("severity colors: blocking red, decisions caution orange, information neutral gray", () => {
  assert.equal(mergeFindingColor("blocking"), "red");
  assert.equal(mergeFindingColor("confirmation"), "orange");
  assert.equal(mergeFindingColor("warning"), "orange");
  assert.equal(mergeFindingColor("info"), "gray");
  assert.equal(mergeFindingTitle("info"), "Note");
});

test("the confirm request names the confirmation findings that were shown", () => {
  const shown = preview({ confirmation_findings: [{ ...finding("confirmation", "b"), id: "b-1" }, { ...finding("confirmation", "a"), id: "a-1" }] });
  assert.deepEqual(confirmedFindingIds(shown), ["a-1", "b-1"]);
});

test("the cell's earlier findings open by themselves when one needs the tick", () => {
  assert.equal(earlierGroupOpen([{ severity: "info" }], false), false);
  assert.equal(earlierGroupOpen([{ severity: "info" }, { severity: "confirmation" }], false), true);
  assert.equal(earlierGroupOpen([{ severity: "info" }], true), true);
});

test("entries that are not kept are named in words, not by internal key", () => {
  assert.equal(entryLabel("part_number"), "Part number");
  assert.equal(entryLabel("protection_voltage_lower_v"), "Lower protection voltage");
  assert.equal(entryLabel("some_new_entry_mah"), "Some new entry");
});

test("folder references are listed as a removal and never as a blocker", () => {
  const withFolders = preview({ removed_from_folders: [{ id: 1, name: "Cathodes" }, { id: 2, name: "Run 4" }] });
  assert.equal(mergeFoldersText(withFolders), "B is removed from folders: Cathodes, Run 4.");
  assert.equal(mergeFoldersText(preview()), null);
  assert.deepEqual(mergeConfirmState(withFolders, true).blockers, []);
  assert.equal(mergeConfirmState(withFolders, true).canConfirm, true);
});

test("the earlier group is forced open, and has no toggle, only when it holds a confirmation", () => {
  assert.equal(earlierGroupForced([{ severity: "confirmation" }]), true);
  assert.equal(earlierGroupForced([{ severity: "info" }]), false);
});

test("the other cell's notes never block and say where they go (Spec 126.17 Amendment 1)", () => {
  assert.equal(mergeNotesText(preview()), null);
  assert.equal(mergeNotesText(preview({ notes: { kind: "none", message: null, preview: null } })), null);
  const remarks = mergeNotesText(preview({ notes: { kind: "remarks", message: "m", preview: null } }));
  assert.equal(remarks?.title, "The notes of B are its file's Remarks");
  assert.match(remarks?.body ?? "", /stay with the file/);
  const appended = mergeNotesText(preview({ notes: { kind: "appended", message: "m", preview: "Electrolyte refilled" } }));
  assert.equal(appended?.title, "The notes of B are added to the end of this cell's notes");
  assert.equal(appended?.body, "Electrolyte refilled");
  assert.deepEqual(mergeConfirmState(preview({ notes: { kind: "appended", message: "m", preview: "x" } }), true).blockers, []);
});
