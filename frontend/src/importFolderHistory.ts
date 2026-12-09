import { importPathsEqual } from "./importPathBreadcrumbs.ts";

/** Successful folder locations only; refresh and failed requests never add a visit. */
export function recordImportFolderVisit(
  history: readonly string[],
  path: string,
  backTarget: string | null = null,
): readonly string[] {
  const current = history[history.length - 1];
  if (current && importPathsEqual(current, path)) return history;
  if (backTarget && importPathsEqual(backTarget, path)
    && history.length > 1 && importPathsEqual(history[history.length - 2], path)) {
    return history.slice(0, -1);
  }
  return [...history, path].slice(-100);
}

export function previousImportFolder(history: readonly string[]): string | null {
  return history.length > 1 ? history[history.length - 2] : null;
}

/**
 * Browser-style Back/Forward history (Spec 131 C). `visits` ends with the
 * folder on screen; `forward` holds the folders Back left, nearest last.
 */
export type ImportFolderHistory = {
  readonly visits: readonly string[];
  readonly forward: readonly string[];
};

/** The Back or Forward step a request was made for, so its success can move through history. */
export type ImportFolderHistoryMove = { readonly kind: "back" | "forward"; readonly target: string };

export const EMPTY_IMPORT_FOLDER_HISTORY: ImportFolderHistory = { visits: [], forward: [] };

/**
 * Record a successful folder listing. A Back or Forward step moves through the
 * history; any other navigation (a click, Up, a typed path, Quick access)
 * clears the forward entries. Refreshing the same folder changes nothing.
 */
export function recordImportFolderNavigation(
  history: ImportFolderHistory,
  path: string,
  move: ImportFolderHistoryMove | null = null,
): ImportFolderHistory {
  const { visits, forward } = history;
  const current = visits[visits.length - 1];
  if (current && importPathsEqual(current, path)) return history;
  if (move?.kind === "back" && current && importPathsEqual(move.target, path)
    && visits.length > 1 && importPathsEqual(visits[visits.length - 2], path)) {
    return { visits: visits.slice(0, -1), forward: [...forward, current].slice(-100) };
  }
  const next = forward[forward.length - 1];
  if (move?.kind === "forward" && next && importPathsEqual(move.target, path) && importPathsEqual(next, path)) {
    return { visits: [...visits, path].slice(-100), forward: forward.slice(0, -1) };
  }
  return { visits: recordImportFolderVisit(visits, path), forward: [] };
}

export function nextImportFolder(history: ImportFolderHistory): string | null {
  return history.forward.length ? history.forward[history.forward.length - 1] : null;
}
