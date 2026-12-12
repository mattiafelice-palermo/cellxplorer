/**
 * Spec 129 C: create an analysis from the Cells selected in the Cell database.
 * Pure policy so the dialog and its tests agree on the prefilled name, the
 * samples sent and the note about replicate groups that are left out.
 */

export function defaultAnalysisNameForCells(cells: readonly { name: string }[], count: number): string {
  if (count === 1 && cells.length === 1 && cells[0].name.trim()) return cells[0].name.trim();
  return `Analysis of ${count} ${count === 1 ? "cell" : "cells"}`;
}

/** Selected Cells as analysis samples, in the order the user sees them. */
export function analysisEntriesForCells(
  orderedIds: readonly number[],
  selected: ReadonlySet<number>,
): { kind: "cell"; ref_id: number }[] {
  const seen = new Set<number>();
  const entries: { kind: "cell"; ref_id: number }[] = [];
  for (const id of orderedIds) {
    if (!selected.has(id) || seen.has(id)) continue;
    seen.add(id);
    entries.push({ kind: "cell", ref_id: id });
  }
  // Selected Cells that the current filter hides still belong to the selection.
  for (const id of [...selected].sort((a, b) => a - b)) {
    if (seen.has(id)) continue;
    seen.add(id);
    entries.push({ kind: "cell", ref_id: id });
  }
  return entries;
}

export function excludedReplicateGroupsNote(groupCount: number): string | null {
  if (groupCount <= 0) return null;
  return groupCount === 1
    ? "The selected replicate group is not included. Add it from the analysis editor."
    : `The ${groupCount} selected replicate groups are not included. Add them from the analysis editor.`;
}

export const IMPORT_ANALYSIS_CONFIRM_ABOVE = 30;

/** Match only the committed job. A partial selection is never a successful handoff. */
export function importedAnalysisEntries(ids: readonly number[] | undefined, expected: number) {
  if (!ids || !expected || ids.length !== expected || new Set(ids).size !== expected ||
      ids.some(id => !Number.isSafeInteger(id) || id <= 0)) return null;
  return analysisEntriesForCells(ids, new Set(ids));
}
