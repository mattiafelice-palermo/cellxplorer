import assert from "node:assert/strict";
import test from "node:test";

import {
  CELL_PICKER_COLUMNS,
  CELL_PICKER_COLUMNS_STORAGE_KEY,
  DEFAULT_CELL_PICKER_COLUMNS,
  cellPickerColumnSets,
  cellPickerColumnsAreDefault,
  cellPickerFileTypes,
  cellPickerJoinedNames,
  cellPickerListPath,
  cellPickerNoteLine,
  loadCellPickerColumns,
  normalizeCellPickerColumns,
  saveCellPickerColumns,
  toggleCellPickerColumn,
} from "../src/features/analyses/editor/policies/cellPickerColumns.ts";
import {
  DEFAULT_CELL_PICKER_SORT,
  cellMatchesPickerColumnFilters,
  nextCellPickerSort,
  sortCellPickerCells,
  type CellPickerCell,
} from "../src/features/analyses/editor/policies/analysisSamplePickerPolicy.ts";

function memoryStorage(initial: Record<string, string> = {}) {
  const values = new Map(Object.entries(initial));
  return {
    values,
    getItem: (key: string) => values.get(key) ?? null,
    setItem: (key: string, value: string) => void values.set(key, value),
    removeItem: (key: string) => void values.delete(key),
  };
}

test("the default columns are today's set, with Added in place of Created", () => {
  assert.deepEqual(DEFAULT_CELL_PICKER_COLUMNS, [
    "name", "cycle_count", "max_specific_discharge_capacity_mah_g", "created_at", "last_modified_at",
  ]);
  const added = CELL_PICKER_COLUMNS.find((column) => column.key === "created_at");
  assert.equal(added?.label, "Added");
  assert.ok(!CELL_PICKER_COLUMNS.some((column) => column.label === "Created"));
});

test("the picker sorts by Added, newest first, until another sort is picked", () => {
  assert.deepEqual(DEFAULT_CELL_PICKER_SORT, { primary: { key: "created_at", direction: "desc" } });
  const rows = [
    { id: 1, created_at: "2026-01-01T00:00:00" },
    { id: 2, created_at: "2026-03-01T00:00:00" },
    { id: 3, created_at: null },
    { id: 4, created_at: "2026-02-01T00:00:00" },
  ].map((row) => ({
    ...row, name: `Cell ${row.id}`, cycle_count: null, max_specific_discharge_capacity_mah_g: null,
    last_modified_at: null, source_facets: [],
  }));
  assert.deepEqual(sortCellPickerCells(rows, DEFAULT_CELL_PICKER_SORT).map((row) => row.id), [2, 4, 1, 3]);
  assert.deepEqual(nextCellPickerSort(DEFAULT_CELL_PICKER_SORT, "name"), { primary: { key: "name", direction: "asc" } });
});

test("Cell is always shown and columns keep the definition order", () => {
  assert.deepEqual(normalizeCellPickerColumns(["notes", "barcode"]), ["name", "barcode", "notes"]);
  assert.deepEqual(normalizeCellPickerColumns(["bogus", 3, null]), ["name"]);
  assert.deepEqual(normalizeCellPickerColumns("not a list"), [...DEFAULT_CELL_PICKER_COLUMNS]);
  assert.deepEqual(toggleCellPickerColumn(["name"], "name"), ["name"]);
  const withNotes = toggleCellPickerColumn(DEFAULT_CELL_PICKER_COLUMNS, "notes");
  assert.equal(withNotes.at(-1), "notes");
  assert.deepEqual(toggleCellPickerColumn(withNotes, "notes"), [...DEFAULT_CELL_PICKER_COLUMNS]);
  assert.deepEqual(toggleCellPickerColumn(DEFAULT_CELL_PICKER_COLUMNS, "cycle_count").includes("cycle_count"), false);
});

test("the choice is stored per user, Reset clears it, and bad storage gives the default", () => {
  const storage = memoryStorage();
  assert.deepEqual(loadCellPickerColumns(storage), [...DEFAULT_CELL_PICKER_COLUMNS]);
  const chosen = toggleCellPickerColumn(DEFAULT_CELL_PICKER_COLUMNS, "instrument");
  saveCellPickerColumns(storage, chosen);
  assert.deepEqual(loadCellPickerColumns(storage), chosen);
  saveCellPickerColumns(storage, [...DEFAULT_CELL_PICKER_COLUMNS]);
  assert.equal(storage.values.has(CELL_PICKER_COLUMNS_STORAGE_KEY), false);
  assert.ok(cellPickerColumnsAreDefault(loadCellPickerColumns(storage)));
  assert.deepEqual(
    loadCellPickerColumns(memoryStorage({ [CELL_PICKER_COLUMNS_STORAGE_KEY]: "{not json" })),
    [...DEFAULT_CELL_PICKER_COLUMNS],
  );
  const throwing = {
    getItem: () => { throw new Error("blocked"); },
    setItem: () => { throw new Error("blocked"); },
    removeItem: () => { throw new Error("blocked"); },
  };
  assert.deepEqual(loadCellPickerColumns(throwing), [...DEFAULT_CELL_PICKER_COLUMNS]);
  assert.doesNotThrow(() => saveCellPickerColumns(throwing, chosen));
  assert.deepEqual(loadCellPickerColumns(null), [...DEFAULT_CELL_PICKER_COLUMNS]);
});

test("only shown columns ask the backend for their set, in a stable order", () => {
  assert.deepEqual(cellPickerColumnSets(DEFAULT_CELL_PICKER_COLUMNS), []);
  assert.equal(cellPickerListPath(DEFAULT_CELL_PICKER_COLUMNS), "/api/cells?include_archived=true&include_picker_metadata=true");
  // Columns the list already carries need no set.
  assert.deepEqual(cellPickerColumnSets(["name", "active_mass_mg", "nominal_capacity_mah", "source_count", "file_types", "notes"]), []);
  assert.deepEqual(cellPickerColumnSets(["analysis_count", "channel", "folder_names", "barcode"]), [
    "analysis_use", "membership", "source_details",
  ]);
  assert.equal(
    cellPickerListPath(["name", "replicate_group_names", "test_start"]),
    "/api/cells?include_archived=true&include_picker_metadata=true&picker_columns=membership,source_details",
  );
});

test("file types, names and notes read as the columns show them", () => {
  assert.equal(cellPickerFileTypes([
    { system: "neware", format: ".ndax" }, { system: "neware", format: ".xlsx" },
    { system: "biologic", format: ".mpr" }, { system: "neware", format: ".nda" }, { system: "x", format: null },
  ]), "Neware, Excel, BioLogic, Other");
  assert.equal(cellPickerFileTypes([]), null);
  assert.equal(cellPickerJoinedNames([" Batch A ", "", "Batch B"]), "Batch A; Batch B");
  assert.equal(cellPickerJoinedNames([]), null);
  assert.equal(cellPickerNoteLine("\n  \nFirst line  \nsecond"), "First line");
  assert.equal(cellPickerNoteLine("x".repeat(200), 10), `${"x".repeat(9)}…`);
  assert.equal(cellPickerNoteLine(null), null);
});

test("every optional column sorts and filters by its kind", () => {
  const base = { cycle_count: null, max_specific_discharge_capacity_mah_g: null, created_at: null, last_modified_at: null, source_facets: [] };
  const rows: CellPickerCell[] = [
    { ...base, id: 1, name: "A", active_mass_mg: 5, instrument: "BTS-2", test_start: "2026/03/04 10:00:00", folder_names: "Batch B" },
    { ...base, id: 2, name: "B", active_mass_mg: 12, instrument: "bts-10", test_start: "2026-01-02 08:00:00", folder_names: null },
    { ...base, id: 3, name: "C", active_mass_mg: null, instrument: null, test_start: "unparseable", folder_names: "Batch A" },
  ];
  assert.deepEqual(sortCellPickerCells(rows, { primary: { key: "active_mass_mg", direction: "desc" } }).map((row) => row.id), [2, 1, 3]);
  assert.deepEqual(sortCellPickerCells(rows, { primary: { key: "instrument", direction: "asc" } }).map((row) => row.id), [1, 2, 3]);
  assert.deepEqual(sortCellPickerCells(rows, { primary: { key: "test_start", direction: "asc" } }).map((row) => row.id), [2, 1, 3]);
  const keep = (filters: Parameters<typeof cellMatchesPickerColumnFilters>[1]) =>
    rows.filter((row) => cellMatchesPickerColumnFilters(row, filters)).map((row) => row.id);
  assert.deepEqual(keep({ instrument: { operator: "contains", value: "BTS", secondValue: "" } }), [1, 2]);
  assert.deepEqual(keep({ folder_names: { operator: "equals", value: "batch a", secondValue: "" } }), [3]);
  assert.deepEqual(keep({ active_mass_mg: { operator: "gt", value: "6", secondValue: "" } }), [2]);
  assert.deepEqual(keep({ test_start: { operator: "after", value: "2026-02-01", secondValue: "" } }), [1]);
});
