import assert from "node:assert/strict";
import test from "node:test";

import type { ImportBrowseEntry } from "../src/api.ts";
import {
  EMPTY_IMPORT_BROWSER_FILTERS,
  filterAndSortImportEntries,
  heldImportEntries,
  importCheckingText,
  importLeftOutText,
  importEntryExtension,
  importEntryFormat,
  importHeaderError,
  importEntrySupplier,
  nextImportBrowserSort,
  prioritizeImportHeaderHintPaths,
  type ImportBrowserSort,
  type ImportHeaderHint,
} from "../src/importFilePickerPolicy.ts";

const entries: ImportBrowseEntry[] = [
  { path: "folder", name: "Folder", kind: "folder", size: null, modified_at: null },
  { path: "b.mpr", name: "b.mpr", kind: "file", size: 50, modified_at: "2026-09-02T00:00:00Z" },
  { path: "a.ndax", name: "a.ndax", kind: "file", size: 100, modified_at: "2026-09-01T00:00:00Z" },
  { path: "c.mpr", name: "c.mpr", kind: "file", size: 25, modified_at: "2026-09-03T00:00:00Z" },
];
const hints = new Map<string, ImportHeaderHint>([
  ["b.mpr", { path: "b.mpr", source_format: "BioLogic EC-Lab", supplier: "BioLogic", technique: "GCPL", cycle_count: 18, error: null }],
  ["c.mpr", { path: "c.mpr", source_format: "BioLogic EC-Lab", supplier: "BioLogic", technique: "OCV", cycle_count: null, error: null }],
]);
const sort: ImportBrowserSort = { key: "name", direction: "asc" };

test("file browser resolves supplier and format immediately from extension", () => {
  assert.equal(importEntryFormat(entries[2]), "Neware NDAX");
  assert.equal(importEntrySupplier(entries[1]), "BioLogic");
  assert.equal(importEntryExtension(entries[2]), ".ndax");
});

test("filtering keeps folders first and filters files by scanned protocol", () => {
  const visible = filterAndSortImportEntries(entries, hints, "", {
    ...EMPTY_IMPORT_BROWSER_FILTERS,
    suppliers: ["BioLogic"],
    protocols: ["GCPL"],
  }, sort);
  assert.deepEqual(visible.map((entry) => entry.path), ["folder", "b.mpr"]);
});

test("unsupported Neware Excel files are removed after the automatic compatibility scan", () => {
  const excelEntries: ImportBrowseEntry[] = [
    { path: "good.xlsx", name: "good.xlsx", kind: "file", size: 100, modified_at: null },
    { path: "bad.xlsx", name: "bad.xlsx", kind: "file", size: 100, modified_at: null },
    { path: "unknown.xlsx", name: "unknown.xlsx", kind: "file", size: 100, modified_at: null },
  ];
  const excelHints = new Map<string, ImportHeaderHint>([
    ["good.xlsx", { path: "good.xlsx", source_format: "Neware Excel", supplier: "Neware", technique: null, cycle_count: null, compatible: true, registered: false, error: null }],
    ["bad.xlsx", { path: "bad.xlsx", source_format: null, supplier: null, technique: null, cycle_count: null, compatible: false, registered: false, error: "Not a supported workbook" }],
  ]);
  assert.deepEqual(filterAndSortImportEntries(excelEntries, excelHints, "", EMPTY_IMPORT_BROWSER_FILTERS, sort).map((entry) => entry.path), ["good.xlsx", "unknown.xlsx"]);
});

test("Maccor text is identified by its header and ordinary text is hidden after inspection", () => {
  const entry = { path: "cell.TXT", name: "cell.TXT", kind: "file" as const, size: 50, modified_at: null };
  const notes = { ...entry, path: "notes.txt", name: "notes.txt" };
  const maccor = { source_format: "Maccor text", supplier: "Maccor", compatible: true, technique: null, cycle_count: null, error: null };
  const checked = new Map<string, ImportHeaderHint>([
    [entry.path, { ...maccor, path: entry.path }],
    [notes.path, { ...maccor, path: notes.path, compatible: false, supplier: null, source_format: null }],
  ]);
  assert.equal(importEntrySupplier(entry), "Unknown");
  assert.equal(importEntryFormat(entry, checked.get(entry.path)), "Maccor text");
  const visible = filterAndSortImportEntries([entry, notes], checked, "", {
    ...EMPTY_IMPORT_BROWSER_FILTERS, suppliers: ["Maccor"],
  }, sort);
  assert.deepEqual(visible, [entry]);
});

test("numbered channels and unrelated numbered files are distinguished by their headers", () => {
  const channel = { path: "cell.060", name: "cell.060", kind: "file" as const, size: 50, modified_at: null };
  const other = { ...channel, path: "archive.001", name: "archive.001" };
  const hint = { source_format: "Maccor binary", supplier: "Maccor", compatible: true, technique: null, cycle_count: null, error: null };
  const hints = new Map<string, ImportHeaderHint>([
    [channel.path, { ...hint, path: channel.path }],
    [other.path, { ...hint, path: other.path, compatible: false, source_format: null, supplier: null }],
  ]);
  assert.equal(importEntryExtension(channel), ".060");
  assert.equal(importEntrySupplier(channel), "Unknown");
  assert.equal(importEntryFormat(channel, hints.get(channel.path)), "Maccor binary");
  assert.deepEqual(filterAndSortImportEntries([other, channel], hints, "", EMPTY_IMPORT_BROWSER_FILTERS, sort), [channel]);
});

test("file browser sorts by size and leaves unavailable hint values last", () => {
  const visible = filterAndSortImportEntries(entries, hints, "", EMPTY_IMPORT_BROWSER_FILTERS, {
    key: "size",
    direction: "asc",
  });
  assert.deepEqual(visible.map((entry) => entry.path), ["folder", "c.mpr", "b.mpr", "a.ndax"]);
});

test("sorting a different import column starts with its preferred direction", () => {
  assert.deepEqual(nextImportBrowserSort(sort, "modified"), { key: "modified", direction: "desc" });
  assert.deepEqual(nextImportBrowserSort({ key: "modified", direction: "desc" }, "modified"), {
    key: "modified", direction: "asc",
  });
});

test("size and modified-date ranges filter using source file metadata", () => {
  const bySize = filterAndSortImportEntries(entries, hints, "", {
    ...EMPTY_IMPORT_BROWSER_FILTERS,
    minSize: "0.00005",
  }, sort);
  assert.deepEqual(bySize.map((entry) => entry.path), ["folder", "a.ndax"]);

  const byDate = filterAndSortImportEntries(entries, hints, "", {
    ...EMPTY_IMPORT_BROWSER_FILTERS,
    modifiedAfter: "2026-09-02",
    modifiedBefore: "2026-09-03",
  }, sort);
  assert.deepEqual(byDate.map((entry) => entry.path), ["folder", "b.mpr", "c.mpr"]);
});

test("extension filters and folder visibility are applied before sorting", () => {
  const visible = filterAndSortImportEntries(entries, hints, "", {
    ...EMPTY_IMPORT_BROWSER_FILTERS,
    extensions: [".mpr"],
  }, sort, false);
  assert.deepEqual(visible.map((entry) => entry.path), ["b.mpr", "c.mpr"]);
});

test("header scan prioritizes viewport order before the rest of the active sort", () => {
  const fartherDown = { path: "a.ndax", name: "a.ndax", kind: "file" as const, size: 100, modified_at: null };
  const inViewport = { path: "c.mpr", name: "c.mpr", kind: "file" as const, size: 25, modified_at: null };
  const nextVisible = { path: "b.mpr", name: "b.mpr", kind: "file" as const, size: 50, modified_at: null };
  const folder = { path: "folder", name: "folder", kind: "folder" as const, size: null, modified_at: null };
  assert.deepEqual(prioritizeImportHeaderHintPaths(
    [inViewport, folder],
    [fartherDown, inViewport, nextVisible],
    [folder, fartherDown, inViewport, nextVisible],
    new Set(["a.ndax"]),
    new Set(),
    new Set(),
    2,
  ), ["c.mpr", "b.mpr"]);
});

test("both modes block a structural rejection, while a Safe-only rejection permits exploratory reading", () => {
  const safeOnly = { ...hints.get("b.mpr")!, compatible: false, error: "Ambiguous cycles" };
  const peis = { ...safeOnly, technique: "PEIS", permissive_error: "Unsupported technique" };
  assert.equal(importHeaderError(peis, "permissive"), peis.permissive_error);
  assert.equal(importHeaderError(peis, "safe"), peis.error);
  assert.equal(importHeaderError(safeOnly, "permissive"), undefined);
  assert.equal(importHeaderError(safeOnly, "safe"), safeOnly.error);
  assert.equal(importHeaderError({ ...safeOnly, compatible: null, technique: null }, "safe"), undefined);
});

test("workbooks and text exports are held until their check answers; Neware and BioLogic files show at once", () => {
  const folder: ImportBrowseEntry[] = [
    { path: "a.ndax", name: "a.ndax", kind: "file", size: 1, modified_at: null },
    { path: "r.mpr", name: "r.mpr", kind: "file", size: 1, modified_at: null },
    { path: "x1.xlsx", name: "x1.xlsx", kind: "file", size: 1, modified_at: null },
    { path: "x2.xlsx", name: "x2.xlsx", kind: "file", size: 1, modified_at: null },
    { path: "x3.xlsx", name: "x3.xlsx", kind: "file", size: 1, modified_at: null },
    { path: "e.csv", name: "e.csv", kind: "file", size: 1, modified_at: null },
    { path: "Cell.012", name: "Cell.012", kind: "file", size: 1, modified_at: null },
  ];
  const none = new Map<string, ImportHeaderHint>();
  const held = heldImportEntries(folder, none, new Set());
  assert.deepEqual(held.map((entry) => entry.path), ["x1.xlsx", "x2.xlsx", "x3.xlsx", "e.csv", "Cell.012"]);
  assert.equal(importCheckingText(held), "Checking 3 Excel files, 1 CSV file and 1 Maccor channel file for cycling data…");
  const shown = filterAndSortImportEntries(folder, none, "", EMPTY_IMPORT_BROWSER_FILTERS, sort, true, new Set(held.map((entry) => entry.path)));
  assert.deepEqual(shown.map((entry) => entry.path), ["a.ndax", "r.mpr"]);

  // Answers arrive: a workbook appears once confirmed, the others are left out,
  // and a file whose check request failed is released and listed as before.
  const answered = new Map<string, ImportHeaderHint>([
    ["x1.xlsx", { path: "x1.xlsx", source_format: "Neware Excel", supplier: "Neware", technique: null, cycle_count: null, compatible: true, error: null }],
    ["x2.xlsx", { path: "x2.xlsx", source_format: null, supplier: null, technique: null, cycle_count: null, compatible: false, error: "Not a Neware export." }],
    ["x3.xlsx", { path: "x3.xlsx", source_format: null, supplier: null, technique: null, cycle_count: null, compatible: false, error: "Not a Neware export." }],
    ["Cell.012", { path: "Cell.012", source_format: null, supplier: null, technique: null, cycle_count: null, compatible: null, error: "Permission denied" }],
  ]);
  const stillHeld = heldImportEntries(folder, answered, new Set(["e.csv"]));
  assert.deepEqual(stillHeld, []);
  assert.equal(importCheckingText(stillHeld), null);
  const listed = filterAndSortImportEntries(folder, answered, "", EMPTY_IMPORT_BROWSER_FILTERS, sort, true, new Set());
  assert.deepEqual(listed.map((entry) => entry.path), ["a.ndax", "Cell.012", "e.csv", "r.mpr", "x1.xlsx"]);
  assert.equal(importLeftOutText(folder, answered), "2 Excel files aren't cycling data");
  assert.equal(importLeftOutText(folder.slice(0, 3), answered), null);
  assert.equal(importLeftOutText(folder.slice(0, 4), new Map([...answered].filter(([path]) => path !== "x3.xlsx"))), "1 Excel file isn't cycling data");
});
