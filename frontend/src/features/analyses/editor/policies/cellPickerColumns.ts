/**
 * Spec 133 Part A: the analysis Cell picker's columns.
 *
 * One list owns every column: its label, how it sorts and filters, its widths,
 * whether it is shown by default and which optional backend column set it needs
 * (`GET /api/cells?picker_columns=`). Columns without a set come from fields the
 * picker list already carries. The visible set is a per-user local preference,
 * not part of any analysis.
 */

export type CellPickerColumnKey =
  | "name"
  | "cycle_count"
  | "max_specific_discharge_capacity_mah_g"
  | "created_at"
  | "last_modified_at"
  | "active_mass_mg"
  | "nominal_capacity_mah"
  | "source_count"
  | "file_types"
  | "instrument"
  | "channel"
  | "barcode"
  | "test_start"
  | "folder_names"
  | "replicate_group_names"
  | "analysis_count"
  | "notes";

export type CellPickerColumnKind = "text" | "number" | "date";

/** Backend column sets, as `library.CELL_PICKER_COLUMN_SETS` names them. */
export type CellPickerColumnSet = "source_details" | "membership" | "analysis_use";

export type CellPickerColumnDefinition = {
  key: CellPickerColumnKey;
  label: string;
  /** Wider name for the Columns menu when the header label is short. */
  menuLabel?: string;
  kind: CellPickerColumnKind;
  defaultVisible: boolean;
  width: number;
  minWidth: number;
  columnSet?: CellPickerColumnSet;
  firstSortDirection: "asc" | "desc";
};

export const CELL_PICKER_COLUMNS: readonly CellPickerColumnDefinition[] = [
  { key: "name", label: "Cell", kind: "text", defaultVisible: true, width: 460, minWidth: 220, firstSortDirection: "asc" },
  { key: "cycle_count", label: "Cycles", kind: "number", defaultVisible: true, width: 142, minWidth: 116, firstSortDirection: "desc" },
  { key: "max_specific_discharge_capacity_mah_g", label: "Max mAh/g", menuLabel: "Max specific capacity (mAh/g)", kind: "number", defaultVisible: true, width: 184, minWidth: 152, firstSortDirection: "desc" },
  { key: "created_at", label: "Added", menuLabel: "Added (to the library)", kind: "date", defaultVisible: true, width: 158, minWidth: 136, firstSortDirection: "desc" },
  { key: "last_modified_at", label: "Last modified", kind: "date", defaultVisible: true, width: 182, minWidth: 136, firstSortDirection: "desc" },
  { key: "active_mass_mg", label: "Active mass (mg)", kind: "number", defaultVisible: false, width: 168, minWidth: 136, firstSortDirection: "desc" },
  { key: "nominal_capacity_mah", label: "Nominal capacity (mAh)", kind: "number", defaultVisible: false, width: 206, minWidth: 152, firstSortDirection: "desc" },
  { key: "source_count", label: "Sources", kind: "number", defaultVisible: false, width: 124, minWidth: 110, firstSortDirection: "desc" },
  { key: "file_types", label: "File type", kind: "text", defaultVisible: false, width: 160, minWidth: 124, firstSortDirection: "asc" },
  { key: "instrument", label: "Instrument", kind: "text", defaultVisible: false, width: 170, minWidth: 124, columnSet: "source_details", firstSortDirection: "asc" },
  { key: "channel", label: "Channel", kind: "text", defaultVisible: false, width: 130, minWidth: 110, columnSet: "source_details", firstSortDirection: "asc" },
  { key: "barcode", label: "Barcode", kind: "text", defaultVisible: false, width: 170, minWidth: 124, columnSet: "source_details", firstSortDirection: "asc" },
  { key: "test_start", label: "Test start", kind: "date", defaultVisible: false, width: 158, minWidth: 136, columnSet: "source_details", firstSortDirection: "desc" },
  { key: "folder_names", label: "Folder", kind: "text", defaultVisible: false, width: 190, minWidth: 124, columnSet: "membership", firstSortDirection: "asc" },
  { key: "replicate_group_names", label: "Replicate group", kind: "text", defaultVisible: false, width: 200, minWidth: 140, columnSet: "membership", firstSortDirection: "asc" },
  { key: "analysis_count", label: "Analyses", menuLabel: "Analyses (using the Cell)", kind: "number", defaultVisible: false, width: 130, minWidth: 116, columnSet: "analysis_use", firstSortDirection: "desc" },
  { key: "notes", label: "Notes", kind: "text", defaultVisible: false, width: 240, minWidth: 140, firstSortDirection: "asc" },
];

const DEFINITIONS = new Map(CELL_PICKER_COLUMNS.map((column) => [column.key, column] as const));

export function cellPickerColumn(key: CellPickerColumnKey): CellPickerColumnDefinition {
  const definition = DEFINITIONS.get(key);
  if (!definition) throw new Error(`Unknown Cell picker column: ${key}`);
  return definition;
}

export function isCellPickerColumnKey(value: unknown): value is CellPickerColumnKey {
  return typeof value === "string" && DEFINITIONS.has(value as CellPickerColumnKey);
}

export const DEFAULT_CELL_PICKER_COLUMNS: readonly CellPickerColumnKey[] = CELL_PICKER_COLUMNS
  .filter((column) => column.defaultVisible)
  .map((column) => column.key);

/** Known keys only, in the definition order, always with Cell. */
export function normalizeCellPickerColumns(value: unknown): CellPickerColumnKey[] {
  if (!Array.isArray(value)) return [...DEFAULT_CELL_PICKER_COLUMNS];
  const wanted = new Set(value.filter(isCellPickerColumnKey));
  wanted.add("name");
  return CELL_PICKER_COLUMNS.filter((column) => wanted.has(column.key)).map((column) => column.key);
}

export function toggleCellPickerColumn(
  visible: readonly CellPickerColumnKey[],
  key: CellPickerColumnKey,
): CellPickerColumnKey[] {
  if (key === "name") return normalizeCellPickerColumns(visible);
  return normalizeCellPickerColumns(
    visible.includes(key) ? visible.filter((item) => item !== key) : [...visible, key],
  );
}

export function cellPickerColumnsAreDefault(visible: readonly CellPickerColumnKey[]): boolean {
  const normalized = normalizeCellPickerColumns(visible);
  return normalized.length === DEFAULT_CELL_PICKER_COLUMNS.length
    && normalized.every((key, index) => key === DEFAULT_CELL_PICKER_COLUMNS[index]);
}

/** The backend sets the shown columns need, sorted so the query key is stable. */
export function cellPickerColumnSets(visible: readonly CellPickerColumnKey[]): CellPickerColumnSet[] {
  const sets = new Set<CellPickerColumnSet>();
  visible.forEach((key) => {
    const set = DEFINITIONS.get(key)?.columnSet;
    if (set) sets.add(set);
  });
  return Array.from(sets).sort();
}

export const CELL_PICKER_COLUMNS_STORAGE_KEY = "cellxplorer.cellPicker.columns.v1";

type PreferenceStorage = Pick<Storage, "getItem" | "setItem" | "removeItem">;

/** Read the stored choice; storage that is missing, blocked or malformed gives the default. */
export function loadCellPickerColumns(storage: PreferenceStorage | null | undefined): CellPickerColumnKey[] {
  try {
    const raw = storage?.getItem(CELL_PICKER_COLUMNS_STORAGE_KEY);
    if (!raw) return [...DEFAULT_CELL_PICKER_COLUMNS];
    return normalizeCellPickerColumns(JSON.parse(raw));
  } catch {
    return [...DEFAULT_CELL_PICKER_COLUMNS];
  }
}

/** Store the choice; the default set is stored as no preference at all. */
export function saveCellPickerColumns(
  storage: PreferenceStorage | null | undefined,
  visible: readonly CellPickerColumnKey[],
): void {
  try {
    if (!storage) return;
    if (cellPickerColumnsAreDefault(visible)) storage.removeItem(CELL_PICKER_COLUMNS_STORAGE_KEY);
    else storage.setItem(CELL_PICKER_COLUMNS_STORAGE_KEY, JSON.stringify(normalizeCellPickerColumns(visible)));
  } catch {
    // A preference that cannot be stored only lasts for this session.
  }
}

/** The picker list request, with optional column sets only for shown columns. */
export function cellPickerListPath(visible: readonly CellPickerColumnKey[]): string {
  const sets = cellPickerColumnSets(visible);
  const base = "/api/cells?include_archived=true&include_picker_metadata=true";
  return sets.length ? `${base}&picker_columns=${sets.join(",")}` : base;
}

const SYSTEM_LABELS: Record<string, string> = { neware: "Neware", biologic: "BioLogic", maccor: "Maccor" };

/** File type labels in source order: Excel for a workbook, else the instrument family. */
export function cellPickerFileTypes(
  facets: readonly { system: string; format: string | null }[] | undefined,
): string | null {
  const labels: string[] = [];
  (facets ?? []).forEach((facet) => {
    const label = facet.format?.toLowerCase() === ".xlsx" ? "Excel" : SYSTEM_LABELS[facet.system] ?? "Other";
    if (!labels.includes(label)) labels.push(label);
  });
  return labels.length ? labels.join(", ") : null;
}

/** The first non-empty line of a note, as the Notes column shows it. */
export function cellPickerNoteLine(note: string | null | undefined, limit = 120): string | null {
  const line = (note ?? "").split(/\r?\n/).map((part) => part.trim()).find(Boolean);
  if (!line) return null;
  return line.length > limit ? `${line.slice(0, limit - 1)}…` : line;
}

export function cellPickerJoinedNames(names: readonly string[] | null | undefined): string | null {
  const clean = (names ?? []).map((name) => name.trim()).filter(Boolean);
  return clean.length ? clean.join("; ") : null;
}
