import test from "node:test";
import assert from "node:assert/strict";

import {
  analysisEntriesForCells,
  defaultAnalysisNameForCells,
  excludedReplicateGroupsNote,
  importedAnalysisEntries,
  IMPORT_ANALYSIS_CONFIRM_ABOVE,
} from "../src/cellAnalysisCreate.ts";
import {
  analysisCellCount, changedCellName, committedCellIds, linkAnalysisEntries, linkedCellDetails, linkImportPlan,
  linkRegistrationCells, appLinkKind, notYetInspected, onlineOnlyChoiceLabel, onlineOnlyFiles, pathsToImport,
  unreadableFiles, withInspected, withUnreadableFiles, type LinkedCell,
} from "../src/analysisLink.ts";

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

// Spec 139: a new analysis from another program's link.
const cell = (index: number, changes: Partial<LinkedCell>): LinkedCell => ({
  index, sample: `Cell ${index}`, formulation: null, batch: null, file: `c${index}.ndax`, status: "not_found",
  reason: null, cell_id: null, cell_name: null, path: null, size: null, new_cell_name: null, ...changes,
});
const found = (index: number, changes: Partial<LinkedCell> = {}) => cell(index, {
  status: "will_import", path: `S:\\data\\c${index}.ndax`, size: 10, new_cell_name: `c${index}`, ...changes,
});
const inLibrary = (index: number, id: number) => cell(index, { status: "in_library", cell_id: id });
const preview = (index: number, changes: object = {}): any => ({
  staged_name: `s${index}`, source_path: `S:\\data\\c${index}.ndax`, filename: `c${index}.ndax`, hash: `h${index}`,
  inspection: { hash: `h${index}` }, metadata_only: false, metadata: { a: "1" }, remarks: "", import_match: null, ...changes,
});
const inspect = (...files: any[]) => withInspected(new Map(), { files, failures: [] }, []);

test("only a whole link name opens its dialog", () => {
  for (const scheme of ["cellxplorer", "cellxplorer-beta", "CELLXPLORER-ALPHA"]) {
    assert.equal(appLinkKind(`${scheme}://new-analysis?v=1&z=x`), "new-analysis");
    assert.equal(appLinkKind(`${scheme}://install-plugin?v=1&d=x`), "install-plugin");
  }
  for (const link of ["cellxplorer://import-analysis?source=x", "cellxplorer://new-analysisX?v=1", "https://new-analysis", ""]) {
    assert.equal(appLinkKind(link), null);
  }
});

test("samples keep the order of the link and nothing is added twice", () => {
  const cells = [found(0), inLibrary(1, 7), found(2), cell(3, {}), inLibrary(4, 7), found(5, { path: "s:/DATA/c0.ndax" })];
  assert.equal(analysisCellCount(cells, false), 3);
  assert.deepEqual(pathsToImport(cells, false), ["S:\\data\\c0.ndax", "S:\\data\\c2.ndax"]);
  const plan = linkImportPlan(cells, false, inspect(preview(2), preview(0)))!;
  assert.deepEqual(plan.register.map((row) => row.cell_name), ["c0", "c2"]);
  assert.deepEqual(linkAnalysisEntries(plan, [21, 22])?.map((entry) => entry.ref_id), [21, 7, 22]);
  assert.equal(linkAnalysisEntries(plan, [21]), null);
});

test("content that already is a Cell, or comes twice, is not imported again", () => {
  const known = preview(0, { import_match: { kind: "exact_duplicate", registered: true, cell_id: 7 } });
  const plan = linkImportPlan([found(0), inLibrary(1, 7), found(2), found(3)], false,
    inspect(known, preview(2), preview(3, { hash: "H2" })))!;
  assert.deepEqual(plan.samples, [{ cell_id: 7 }, { registered: 0 }]);
  assert.deepEqual(linkAnalysisEntries(plan, [30])?.map((entry) => entry.ref_id), [7, 30]);
});

test("new Cells are registered with the import dialog's defaults", () => {
  const plan = linkImportPlan([found(0, { new_cell_name: "c0 (2)" })], false, inspect(preview(0, { remarks: "note" })))!;
  assert.deepEqual(linkRegistrationCells(plan), [{
    staged_name: "s0", source_path: "S:\\data\\c0.ndax", read_mode: undefined, filename: "c0.ndax",
    inspection: { hash: "h0" }, allow_metadata_only: false, cell_name: "c0 (2)", description: "note", metadata: { a: "1" },
  }]);
  assert.equal(changedCellName(found(0, { new_cell_name: "c0 (2)" })), "c0 (2)");
  assert.equal(changedCellName(found(0)), null);
});

test("online-only files count only after the user agreed to their size", () => {
  const cells = [found(0), found(1, { status: "online_only", size: 3_000_000 }), found(2, { status: "online_only", path: "S:/data/c1.ndax", size: 3_000_000 })];
  assert.equal(analysisCellCount(cells, false), 1);
  assert.equal(analysisCellCount(cells, true), 2);
  assert.equal(onlineOnlyFiles(cells).bytes, 3_000_000);
  assert.match(onlineOnlyChoiceLabel(onlineOnlyFiles(cells)), /^Download and import 1 online-only file \(2\.9 MB\)$/);
});

test("a file that cannot be read leaves the list; the others are not read again", () => {
  const cells = [found(0), found(1), found(2)];
  const inspected = inspect(preview(0));
  const next = withUnreadableFiles(cells, [
    { path: "S:\\data\\c1.ndax", filename: "c1.ndax", error: "Damaged file." },
    { path: "S:\\data\\c2.ndax", filename: "c2.ndax", error: "x", source_error_kind: "online_only", size: 9 },
  ]);
  assert.deepEqual(next.map((row) => row.status), ["will_import", "not_found", "online_only"]);
  assert.equal(next[1].reason, "Damaged file.");
  assert.equal(analysisCellCount(next, false), 1);
  assert.deepEqual(notYetInspected(pathsToImport(next, true), inspected), ["S:\\data\\c2.ndax"]);
  assert.equal(linkImportPlan(next, true, inspected), null);
  // A header that cannot be read is no failure to the import dialog, but nobody reviews the file here.
  const damaged = unreadableFiles({ files: [preview(0), preview(1, { metadata_error: "File is not a zip file" })], failures: [] });
  assert.deepEqual(damaged.map((row) => [row.path, row.error]), [["S:\\data\\c1.ndax", "This file could not be read: File is not a zip file."]]);
});

test("the import is followed until its Cells are saved, or has saved nothing", async () => {
  const follow = (...answers: any[]) => committedCellIds(async () => {
    const answer = answers.shift();
    if (answer instanceof Error) throw answer;
    return answer;
  }, async () => undefined);
  const running = { status: "running" };
  assert.deepEqual(await follow(null, running, new Error("lost"), { ...running, registration_committed: true, created_cell_ids: [4] }), [4]);
  await assert.rejects(follow(running, { status: "failed", error: "Name taken" }), /Name taken/);
  await assert.rejects(follow(...Array(5).fill(new Error("backend gone"))), /backend gone/);
});

test("a line names the formulation and batch the link has", () => {
  assert.equal(linkedCellDetails({ formulation: "ABC-LE-101", batch: "01" }), "ABC-LE-101, batch 01");
  assert.equal(linkedCellDetails({ formulation: null, batch: null }), null);
});
