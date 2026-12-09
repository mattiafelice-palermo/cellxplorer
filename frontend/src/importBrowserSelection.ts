import { importSourcePathKey } from "./importSourceReadability.ts";
import type { ImportBrowseEntry } from "./api";

export type ImportSelection = ReadonlyMap<string, ImportBrowseEntry>;

export type ImportRowAction = "navigate" | "preview" | "focus";

export type FolderSelectionState = "none" | "some" | "all";

export type ImportSelectionUpdate = {
  selected: Map<string, ImportBrowseEntry>;
  lastSelectedPath: string | null;
};

export type ImportKeyboardAction = ImportRowAction | "toggle" | null;

export type ImportShownSelectionState = {
  entries: ImportBrowseEntry[];
  allSelected: boolean;
  someSelected: boolean;
  disabled: boolean;
};

export const IMPORT_BROWSER_LEFT_PANE_MIN = 200;
export const IMPORT_BROWSER_LEFT_PANE_MAX = 400;
export const IMPORT_BROWSER_RIGHT_PANE_MIN = 560;
export const IMPORT_BROWSER_RESIZE_HANDLE_WIDTH = 12;

function computeNormalizedPath(path: string): string {
  const normalized = path.replaceAll("\\", "/").replace(/\/{2,}/g, "/");
  if (normalized.length > 1 && /:\/$/.test(normalized)) return normalized.toLocaleLowerCase();
  return normalized.replace(/\/$/, "").toLocaleLowerCase();
}

// Spec 129.2 A: a Review can put tens of thousands of files in the selection,
// and every rendered row asked about all of them, normalizing each path again.
// Normalized paths are remembered, and each selection gets one index.
const MAX_NORMALIZED_PATHS = 200_000;
const normalizedPaths = new Map<string, string>();

function normalizedPath(path: string): string {
  let normalized = normalizedPaths.get(path);
  if (normalized === undefined) {
    normalized = computeNormalizedPath(path);
    if (normalizedPaths.size >= MAX_NORMALIZED_PATHS) normalizedPaths.clear();
    normalizedPaths.set(path, normalized);
  }
  return normalized;
}

/** Each strict ancestor folder of a normalized path, as `isImportPathDescendant` sees them. */
function ancestorFolders(normalized: string): string[] {
  const ancestors: string[] = [];
  for (let index = normalized.indexOf("/", 1); index > 0; index = normalized.indexOf("/", index + 1)) {
    ancestors.push(normalized.slice(0, index));
    if (normalized[index - 1] === ":") ancestors.push(normalized.slice(0, index + 1));
  }
  return ancestors;
}

type SelectionIndex = { paths: Map<string, number>; under: Map<string, number>; version: number; keys: number };
const selectionIndexes = new WeakMap<ImportSelection, SelectionIndex>();
// Unique across rebuilt indexes, so a cached folder state never matches a newer index.
let indexVersions = 0;

function countIn(map: Map<string, number>, key: string, step: number) {
  const next = (map.get(key) ?? 0) + step;
  if (next > 0) map.set(key, next); else map.delete(key);
}

function indexPath(index: SelectionIndex, key: string, step: number) {
  index.version = ++indexVersions;
  index.keys += step;
  const normalized = normalizedPath(key);
  countIn(index.paths, normalized, step);
  for (const folder of ancestorFolders(normalized)) countIn(index.under, folder, step);
}

/**
 * Built once per selection; the helpers below keep it current as they change a
 * selection. A Map changed directly is noticed by its size and indexed again.
 */
function selectionIndex(selected: ImportSelection): SelectionIndex {
  let index = selectionIndexes.get(selected);
  if (!index || index.keys !== selected.size) {
    index = { paths: new Map(), under: new Map(), version: ++indexVersions, keys: 0 };
    for (const key of selected.keys()) indexPath(index, key, 1);
    selectionIndexes.set(selected, index);
  }
  return index;
}

/** The selection's index only while it still matches; a stale one is rebuilt when next read. */
function currentIndex(selected: ImportSelection): SelectionIndex | undefined {
  const index = selectionIndexes.get(selected);
  if (index && index.keys === selected.size) return index;
  // Forget a stale index now, so later changes cannot bring its count back into line.
  selectionIndexes.delete(selected);
  return undefined;
}

function setSelectedEntry(selected: Map<string, ImportBrowseEntry>, entry: ImportBrowseEntry, key = entry.path) {
  const index = currentIndex(selected);
  if (index && !selected.has(key)) indexPath(index, key, 1);
  selected.set(key, entry);
}

function removeSelectedKey(selected: Map<string, ImportBrowseEntry>, key: string) {
  const index = currentIndex(selected);
  if (index && selected.has(key)) indexPath(index, key, -1);
  selected.delete(key);
}

function hasSelectedDescendant(selected: ImportSelection, folderPath: string): boolean {
  return selectionIndex(selected).under.has(normalizedPath(folderPath));
}

export function isImportPathDescendant(folderPath: string, candidatePath: string): boolean {
  const folder = normalizedPath(folderPath);
  const candidate = normalizedPath(candidatePath);
  if (folder === candidate) return false;
  if (folder.endsWith("/")) return candidate.startsWith(folder);
  return candidate.startsWith(`${folder}/`);
}

export function isImportFileSelected(selected: ImportSelection, path: string): boolean {
  return selectionIndex(selected).paths.has(normalizedPath(path));
}

function deleteSelectedPath(selected: Map<string, ImportBrowseEntry>, path: string) {
  const normalized = normalizedPath(path);
  if (!selectionIndex(selected).paths.has(normalized)) return;
  for (const key of [...selected.keys()]) if (normalizedPath(key) === normalized) removeSelectedKey(selected, key);
}

function includeSelectedPath(selected: Map<string, ImportBrowseEntry>, entry: ImportBrowseEntry) {
  const normalized = normalizedPath(entry.path);
  const spelled = selectionIndex(selected).paths.get(normalized) ?? 0;
  // Another spelling of the same path is replaced; the common case has none.
  if (spelled > (selected.has(entry.path) ? 1 : 0)) {
    for (const key of [...selected.keys()]) if (key !== entry.path && normalizedPath(key) === normalized) removeSelectedKey(selected, key);
  }
  setSelectedEntry(selected, entry);
}

export function folderSelectionState(
  folder: ImportBrowseEntry,
  selected: ImportSelection,
  knownDescendantPaths: readonly string[] = [],
): FolderSelectionState {
  if (folder.kind !== "folder") return "none";

  const index = selectionIndex(selected);
  const folderSelected = index.paths.has(normalizedPath(folder.path));
  if (folderSelected) return "all";
  // Nothing selected under the folder: no descendant check is needed.
  if (!hasSelectedDescendant(selected, folder.path)) return "none";
  // A Review folder can list thousands of members; answer each row once per selection.
  const cached = folderStates.get(knownDescendantPaths)?.get(selected);
  if (cached && cached.version === index.version && cached.folder === folder.path) return cached.state;
  const state = descendantSelectionState(folder, selected, index, knownDescendantPaths);
  let bySelection = folderStates.get(knownDescendantPaths);
  if (!bySelection) folderStates.set(knownDescendantPaths, bySelection = new WeakMap());
  bySelection.set(selected, { folder: folder.path, version: index.version, state });
  return state;
}

const folderStates = new WeakMap<readonly string[], WeakMap<ImportSelection, { folder: string; version: number; state: FolderSelectionState }>>();

function descendantSelectionState(
  folder: ImportBrowseEntry,
  selected: ImportSelection,
  index: SelectionIndex,
  knownDescendantPaths: readonly string[],
): FolderSelectionState {
  const descendants = knownDescendantPaths.filter((path) =>
    isImportPathDescendant(folder.path, path),
  );
  const selectedDescendants = descendants.filter((path) => index.paths.has(normalizedPath(path)));
  if (descendants.length > 0 && selectedDescendants.length === descendants.length) {
    return "all";
  }
  if (selectedDescendants.length > 0 || hasSelectedDescendant(selected, folder.path)) {
    return "some";
  }
  return "none";
}

export function isImportFolderCheckboxDisabled(
  folder: ImportBrowseEntry,
  knownDescendantPaths: readonly string[] | boolean | undefined,
): boolean {
  if (folder.kind !== "folder") return true;
  if (typeof knownDescendantPaths === "boolean") return !knownDescendantPaths;
  return knownDescendantPaths !== undefined && knownDescendantPaths.length === 0;
}

export function importSelectableEntries(
  visibleEntries: readonly ImportBrowseEntry[],
  isFolderSelectable: (entry: ImportBrowseEntry) => boolean = () => true,
): ImportBrowseEntry[] {
  return visibleEntries.filter(
    (entry) => entry.kind === "file" || isFolderSelectable(entry),
  );
}

const memberPathLists = new WeakMap<readonly ImportBrowseEntry[], string[]>();

/** The same path list for the same members, so a folder row's state is cached between renders. */
export function importMemberPaths(members: readonly ImportBrowseEntry[] | undefined): string[] | undefined {
  if (!members) return undefined;
  let paths = memberPathLists.get(members);
  if (!paths) memberPathLists.set(members, paths = members.map(file => file.path));
  return paths;
}

function isShownEntrySelected(
  entry: ImportBrowseEntry,
  selected: ImportSelection,
  members?: readonly ImportBrowseEntry[],
): boolean {
  return entry.kind === "folder"
    ? folderSelectionState(entry, selected, importMemberPaths(members)) === "all"
    : isImportFileSelected(selected, entry.path);
}

export function importShownSelectionState(
  visibleEntries: readonly ImportBrowseEntry[],
  selected: ImportSelection,
  isFolderSelectable: (entry: ImportBrowseEntry) => boolean = () => true,
  members?: ReadonlyMap<string, ImportBrowseEntry[]>,
): ImportShownSelectionState {
  const entries = importSelectableEntries(visibleEntries, isFolderSelectable);
  const selectedCount = entries.filter((entry) => isShownEntrySelected(entry, selected, members?.get(importSourcePathKey(entry.path)))).length;
  const partiallySelected = entries.some(
    (entry) => entry.kind === "folder" && folderSelectionState(entry, selected) === "some",
  );
  return {
    entries,
    allSelected: entries.length > 0 && selectedCount === entries.length,
    someSelected: selectedCount > 0 || partiallySelected,
    disabled: entries.length === 0,
  };
}

export function toggleImportShownSelection(
  selected: ImportSelection,
  visibleEntries: readonly ImportBrowseEntry[],
  isFolderSelectable: (entry: ImportBrowseEntry) => boolean = () => true,
  members?: ReadonlyMap<string, ImportBrowseEntry[]>,
): Map<string, ImportBrowseEntry> {
  const state = importShownSelectionState(visibleEntries, selected, isFolderSelectable, members);
  const next = new Map(selected);
  if (state.allSelected) {
    state.entries.forEach((entry) => {
      // Clearing the shown scope must not remove independently selected paths
      // hidden by the current search or directory. A folder's own path is the
      // visible selection representation; its descendants remain untouched.
      if (!next.has(entry.path)) for (const file of members?.get(importSourcePathKey(entry.path)) ?? []) deleteSelectedPath(next, file.path);
      deleteSelectedPath(next, entry.path);
    });
    return next;
  }
  state.entries.forEach((entry) => {
    if (entry.kind === "folder") {
      if (isShownEntrySelected(entry, next, members?.get(importSourcePathKey(entry.path)))) return;
      const selectedFolder = toggleImportFolderSelection(next, entry);
      for (const key of [...next.keys()]) if (!selectedFolder.has(key)) removeSelectedKey(next, key);
      selectedFolder.forEach((value, key) => setSelectedEntry(next, value, key));
    } else {
      includeSelectedPath(next, entry);
    }
  });
  return next;
}

export function maxImportBrowserLeftPaneWidth(containerWidth: number): number {
  return Math.max(
    IMPORT_BROWSER_LEFT_PANE_MIN,
    Math.min(
      IMPORT_BROWSER_LEFT_PANE_MAX,
      Math.floor(containerWidth - IMPORT_BROWSER_RIGHT_PANE_MIN - IMPORT_BROWSER_RESIZE_HANDLE_WIDTH),
    ),
  );
}

export function clampImportBrowserLeftPaneWidth(
  width: number,
  containerWidth = Number.POSITIVE_INFINITY,
): number {
  return Math.min(
    maxImportBrowserLeftPaneWidth(containerWidth),
    Math.max(IMPORT_BROWSER_LEFT_PANE_MIN, Math.round(width)),
  );
}

/** Selecting a folder is represented by its folder path; import selection expands it for review. */
export function toggleImportFolderSelection(
  selected: ImportSelection,
  folder: ImportBrowseEntry,
  knownDescendantEntries: readonly ImportBrowseEntry[] = [],
): Map<string, ImportBrowseEntry> {
  const next = new Map(selected);
  const descendants = knownDescendantEntries.filter(
    (entry) => entry.kind === "file" && isImportPathDescendant(folder.path, entry.path),
  );
  const state = folderSelectionState(
    folder,
    selected,
    descendants.map((entry) => entry.path),
  );
  if (state === "all") {
    deleteSelectedPath(next, folder.path);
    [...next.keys()]
      .filter((path) => isImportPathDescendant(folder.path, path))
      .forEach((path) => removeSelectedKey(next, path));
  } else {
    includeSelectedPath(next, folder);
  }
  return next;
}

export function importRowAction(entry: ImportBrowseEntry): ImportRowAction {
  return entry.kind === "folder" ? "focus" : "preview";
}

export function importKeyboardAction(
  entry: ImportBrowseEntry,
  key: string,
): ImportKeyboardAction {
  if (key === " ") return "toggle";
  if (key === "Enter") return entry.kind === "folder" ? "navigate" : "preview";
  return null;
}

export function toggleImportFileSelection(
  entry: ImportBrowseEntry,
  visibleEntries: readonly ImportBrowseEntry[],
  selected: ImportSelection,
  lastSelectedPath: string | null,
  modifiers: { shiftKey?: boolean; ctrlKey?: boolean; metaKey?: boolean } = {},
): ImportSelectionUpdate {
  if (entry.kind !== "file") return { selected: new Map(selected), lastSelectedPath };

  const next = new Map(selected);
  const visibleFiles = visibleEntries.filter((candidate) => candidate.kind === "file");
  if (modifiers.shiftKey && lastSelectedPath) {
    const from = visibleFiles.findIndex((item) => normalizedPath(item.path) === normalizedPath(lastSelectedPath));
    const to = visibleFiles.findIndex((item) => normalizedPath(item.path) === normalizedPath(entry.path));
    if (from >= 0 && to >= 0) {
      const [start, end] = from < to ? [from, to] : [to, from];
      const shouldSelect = !isImportFileSelected(next, entry.path);
      visibleFiles.slice(start, end + 1).forEach((candidate) =>
        shouldSelect ? includeSelectedPath(next, candidate) : deleteSelectedPath(next, candidate.path),
      );
      return { selected: next, lastSelectedPath: entry.path };
    }
  }

  if (isImportFileSelected(next, entry.path)) deleteSelectedPath(next, entry.path);
  else includeSelectedPath(next, entry);
  return { selected: next, lastSelectedPath: entry.path };
}

export function resetImportBrowserNavigation(): {
  search: string;
  lastSelectedPath: null;
} {
  return { search: "", lastSelectedPath: null };
}

/**
 * Tick or untick one row of the folder listing, folders included (Spec 131 browser check).
 * A plain click toggles the row and becomes the Shift anchor. Shift+click applies the clicked
 * row's new state to every selectable row between the anchor and it, folders and files alike; a
 * folder takes the same "all files in this folder" meaning as its own checkbox. `canSelect`
 * leaves out rows whose checkbox is disabled.
 */
export function toggleImportRowSelection(
  entry: ImportBrowseEntry,
  visibleEntries: readonly ImportBrowseEntry[],
  selected: ImportSelection,
  lastSelectedPath: string | null,
  shiftKey: boolean,
  canSelect: (entry: ImportBrowseEntry) => boolean = () => true,
): ImportSelectionUpdate {
  const next = new Map(selected);
  const rowSelected = (row: ImportBrowseEntry) =>
    row.kind === "folder" ? folderSelectionState(row, next) === "all" : isImportFileSelected(next, row.path);
  const setRow = (row: ImportBrowseEntry, on: boolean) => {
    if (row.kind === "folder") {
      if (on) includeSelectedPath(next, row);
      else {
        deleteSelectedPath(next, row.path);
        [...next.keys()].filter((path) => isImportPathDescendant(row.path, path)).forEach((path) => removeSelectedKey(next, path));
      }
    } else if (on) includeSelectedPath(next, row);
    else deleteSelectedPath(next, row.path);
  };
  const rows = visibleEntries.filter(canSelect);
  const shouldSelect = !rowSelected(entry);
  if (shiftKey && lastSelectedPath) {
    const from = rows.findIndex((row) => normalizedPath(row.path) === normalizedPath(lastSelectedPath));
    const to = rows.findIndex((row) => normalizedPath(row.path) === normalizedPath(entry.path));
    if (from >= 0 && to >= 0) {
      const [start, end] = from < to ? [from, to] : [to, from];
      rows.slice(start, end + 1).forEach((row) => setRow(row, shouldSelect));
      return { selected: next, lastSelectedPath: entry.path };
    }
  }
  setRow(entry, shouldSelect);
  return { selected: next, lastSelectedPath: entry.path };
}
