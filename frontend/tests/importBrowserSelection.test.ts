import assert from "node:assert/strict";
import test from "node:test";

import type { ImportBrowseEntry } from "../src/api.ts";
import {
  clampImportBrowserLeftPaneWidth,
  folderSelectionState,
  importShownSelectionState,
  importKeyboardAction,
  importRowAction,
  maxImportBrowserLeftPaneWidth,
  isImportFolderCheckboxDisabled,
  resetImportBrowserNavigation,
  toggleImportShownSelection,
  toggleImportFileSelection,
  toggleImportFolderSelection,
} from "../src/importBrowserSelection.ts";

function file(path: string): ImportBrowseEntry {
  return { path, name: path.split(/[\\/]/).at(-1) ?? path, kind: "file", size: 1, modified_at: null };
}

function folder(path: string): ImportBrowseEntry {
  return { path, name: path.split(/[\\/]/).at(-1) ?? path, kind: "folder", size: null, modified_at: null };
}

test("folder row click focuses, Enter navigates, and Space toggles inclusion", () => {
  const entry = folder("C:/data");
  const selected = new Map([["C:/old.ndax", file("C:/old.ndax")]]);
  assert.equal(importRowAction(entry), "focus");
  assert.equal(importKeyboardAction(entry, "Enter"), "navigate");
  assert.equal(importKeyboardAction(entry, " "), "toggle");
  assert.deepEqual([...toggleImportFileSelection(entry, [entry], selected, null).selected.keys()], ["C:/old.ndax"]);
});

test("folder checkbox selects and deselects the recursive folder selection", () => {
  const entry = folder("C:/data");
  const selected = toggleImportFolderSelection(new Map(), entry, [file("C:/data/a.ndax"), file("C:/data/nested/b.nda")]);
  assert.deepEqual([...selected.keys()], ["C:/data"]);
  assert.equal(folderSelectionState(entry, selected), "all");
  assert.equal(toggleImportFolderSelection(selected, entry).size, 0);
});

test("folder state supports mixed and empty known descendants", () => {
  const entry = folder("C:/data");
  const one = file("C:/data/a.ndax");
  const two = file("C:/data/b.ndax");
  assert.equal(folderSelectionState(entry, new Map([[one.path, one]]), [one.path, two.path]), "some");
  assert.equal(folderSelectionState(entry, new Map([[one.path, one], [two.path, two]]), [one.path, two.path]), "all");
  assert.equal(isImportFolderCheckboxDisabled(entry, []), true);
  assert.equal(isImportFolderCheckboxDisabled(entry, [one.path]), false);
});

test("file row previews while keyboard Space toggles inclusion", () => {
  const entry = file("C:/data/a.ndax");
  assert.equal(importRowAction(entry), "preview");
  assert.equal(importKeyboardAction(entry, "Enter"), "preview");
  assert.equal(importKeyboardAction(entry, " "), "toggle");
  const selected = toggleImportFileSelection(entry, [entry], new Map(), null).selected;
  assert.deepEqual([...selected.keys()], [entry.path]);
  assert.equal(toggleImportFileSelection(entry, [entry], selected, entry.path).selected.size, 0);
});

test("Shift range uses visible files only and excludes folders", () => {
  const first = file("C:/data/a.ndax");
  const middle = folder("C:/data/folder");
  const last = file("C:/data/z.nda");
  const result = toggleImportFileSelection(last, [first, middle, last], new Map(), first.path, { shiftKey: true });
  assert.deepEqual([...result.selected.keys()], [first.path, last.path]);
});

test("navigation resets the search and file range anchor", () => {
  assert.deepEqual(resetImportBrowserNavigation(), { search: "", lastSelectedPath: null });
});

test("shown selection includes selectable folders in folder-only views", () => {
  const entries = [folder("C:/data/one"), folder("C:/data/two")];
  const state = importShownSelectionState(entries, new Map());
  assert.equal(state.disabled, false);
  assert.equal(state.allSelected, false);
  assert.deepEqual([...toggleImportShownSelection(new Map(), entries).keys()], entries.map((entry) => entry.path));
});

test("shown selection handles mixed files and folders with an indeterminate state", () => {
  const entries = [folder("C:/data/folder"), file("C:/data/cell.ndax")];
  const selected = new Map([[entries[1].path, entries[1]]]);
  const state = importShownSelectionState(entries, selected);
  assert.equal(state.allSelected, false);
  assert.equal(state.someSelected, true);
  assert.deepEqual(
    [...toggleImportShownSelection(selected, entries).keys()],
    [entries[1].path, entries[0].path],
  );
});

test("shown selection is scoped to filtered entries and preserves hidden selections", () => {
  const hidden = file("C:/data/hidden.ndax");
  const shown = file("C:/data/shown.ndax");
  const selected = new Map([[hidden.path, hidden]]);
  const next = toggleImportShownSelection(selected, [shown]);
  assert.deepEqual([...next.keys()], [hidden.path, shown.path]);
  assert.deepEqual([...toggleImportShownSelection(next, [shown]).keys()], [hidden.path]);
});

test("clearing a shown folder preserves independently selected hidden descendants", () => {
  const shownFolder = folder("C:/data");
  const hidden = file("C:/data/hidden.ndax");
  const selected = new Map([
    [shownFolder.path, shownFolder],
    [hidden.path, hidden],
  ]);
  assert.deepEqual([...toggleImportShownSelection(selected, [shownFolder]).keys()], [hidden.path]);
});

test("disabled empty folders do not make shown selection available", () => {
  const empty = folder("C:/data/empty");
  const state = importShownSelectionState([empty], new Map(), () => false);
  assert.equal(state.disabled, true);
  assert.deepEqual([...toggleImportShownSelection(new Map(), [empty], () => false).keys()], []);
});

test("import browser pane width stays within the layout limits", () => {
  assert.equal(clampImportBrowserLeftPaneWidth(100), 200);
  assert.equal(clampImportBrowserLeftPaneWidth(999), 400);
  assert.equal(maxImportBrowserLeftPaneWidth(850), 278);
  assert.equal(clampImportBrowserLeftPaneWidth(400, 850), 278);
});


test("production row, range and shown selection use normalized identity across scopes", () => {
  const a = file("C:/Data/A.ndax");
  const b = file("C:/Data/B.ndax");
  const hidden = file("C:/Else/hidden.ndax");
  const aliases = new Map([["c:\\data\\a.ndax", { ...a, path: "c:\\data\\a.ndax" }], [hidden.path, hidden]]);
  assert.equal(importShownSelectionState([a], aliases).allSelected, true);
  assert.deepEqual([...toggleImportShownSelection(aliases, [a]).keys()], [hidden.path]);
  assert.deepEqual([...toggleImportFileSelection(a, [a, b], aliases, null).selected.keys()], [hidden.path]);
  const range = toggleImportFileSelection(b, [a, b], aliases, "c:\\data\\a.ndax", { shiftKey: true }).selected;
  assert.equal(range.size, 3);
  assert.deepEqual([...range.keys()], [hidden.path, a.path, b.path]);
});

test("a large reviewed selection answers rows from its index and stays correct as it changes", async () => {
  const { isImportFileSelected } = await import("../src/importBrowserSelection.ts");
  // Spec 129.2 A: 12,000 reviewed files, as after reviewing a big folder.
  const root = folder(String.raw`C:\Data\Big`);
  const members = Array.from({ length: 12_000 }, (_, index) => file(String.raw`C:\Data\Big\Batch_` + Math.floor(index / 120) + String.raw`\Cell_` + index + ".ndax"));
  const batch0 = folder(String.raw`C:\Data\Big\Batch_0`);
  let selected = new Map(members.map(entry => [entry.path, entry]));
  const memberPaths = members.map(entry => entry.path);
  assert.equal(folderSelectionState(root, selected, memberPaths), "all");
  assert.equal(folderSelectionState(folder("c:/data"), selected), "some");
  assert.equal(folderSelectionState(folder("C:/Other"), selected), "none");
  // Another spelling of a selected file is the same file.
  assert.equal(isImportFileSelected(selected, "c:/data/big/batch_0/cell_5.ndax"), true);

  // Deselect one file: the folder becomes partial, the batch too.
  selected = toggleImportFileSelection(members[5], members, selected, null).selected;
  assert.equal(isImportFileSelected(selected, members[5].path), false);
  assert.equal(folderSelectionState(root, selected, memberPaths), "some");
  assert.equal(folderSelectionState(batch0, selected, memberPaths), "some");
  // Shift-clicking it from an earlier file reselects the range, through the same index.
  selected = toggleImportFileSelection(members[5], members, selected, members[3].path, { shiftKey: true }).selected;
  assert.equal(isImportFileSelected(selected, members[5].path), true);
  assert.equal(folderSelectionState(root, selected, memberPaths), "all");

  // Toggling the batch folder off removes all 120 of its files.
  selected = toggleImportFolderSelection(selected, batch0, members.slice(0, 120));
  assert.equal(selected.size, 12_000 - 120);
  assert.equal(folderSelectionState(batch0, selected, memberPaths), "none");
  assert.equal(folderSelectionState(root, selected, memberPaths), "some");
  // And on again, as the folder's own path.
  selected = toggleImportFolderSelection(selected, batch0, members.slice(0, 120));
  assert.equal(isImportFileSelected(selected, batch0.path), true);
  assert.equal(folderSelectionState(batch0, selected, memberPaths), "all");
});

test("a selection changed directly, outside the helpers, is indexed again", () => {
  const dir = folder("C:/data");
  const one = file("C:/data/one.ndax");
  const two = file("C:/data/two.ndax");
  const three = file("C:/data/three.ndax");
  const all = [one.path, two.path, three.path];
  const selected = new Map([[one.path, one], [two.path, two], [three.path, three]]);
  assert.equal(folderSelectionState(dir, selected, all), "all");
  selected.delete(two.path);
  assert.equal(folderSelectionState(dir, selected, all), "some");
  // A delete then an add through a helper must not leave the old index looking current.
  selected.set(two.path, two);
  selected.delete(one.path);
  assert.equal(folderSelectionState(dir, selected, all), "some");
  const next = toggleImportFileSelection(one, [one, two, three], selected, null).selected;
  assert.equal(folderSelectionState(dir, next, all), "all");
});

test("Shift+click ranges over folders and files in the listing", async () => {
  const { toggleImportRowSelection } = await import("../src/importBrowserSelection.ts");
  const folder = (name: string) => ({ name, path: `C:/data/${name}`, kind: "folder" as const });
  const file = (name: string) => ({ name, path: `C:/data/${name}`, kind: "file" as const, size: 1, modified: 0 });
  const rows = [folder("A"), folder("B"), folder("C"), file("x.ndax"), file("y.ndax")];
  // Plain click on a folder makes it the anchor; Shift+click on a later folder ticks the range.
  let state = toggleImportRowSelection(rows[0] as never, rows as never, new Map(), null, false);
  assert.equal(state.lastSelectedPath, "C:/data/A");
  state = toggleImportRowSelection(rows[2] as never, rows as never, state.selected, state.lastSelectedPath, true);
  assert.deepEqual([...state.selected.keys()].sort(), ["C:/data/A", "C:/data/B", "C:/data/C"]);
  // The range can run from a folder into files.
  state = toggleImportRowSelection(rows[4] as never, rows as never, state.selected, "C:/data/B", true);
  assert.deepEqual([...state.selected.keys()].sort(), ["C:/data/A", "C:/data/B", "C:/data/C", "C:/data/x.ndax", "C:/data/y.ndax"]);
  // Shift+click on a ticked row unticks the range; disabled rows are skipped.
  const unticked = toggleImportRowSelection(rows[2] as never, rows as never, state.selected, "C:/data/A", true, (row) => row.path !== "C:/data/B");
  assert.deepEqual([...unticked.selected.keys()].sort(), ["C:/data/B", "C:/data/x.ndax", "C:/data/y.ndax"]);
});
