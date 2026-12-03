// Spec 125 D1/D2: which saved plots the panel shows and which are selected.

/** With more plots than this in a tab, the panel offers a name filter. */
export const SAVED_PLOT_FILTER_THRESHOLD = 8;
/** The list shows this many cards before it scrolls; the half card shows there is more. */
export const SAVED_PLOT_VISIBLE_CARDS = 4.5;

export interface SavedPlotSearchFields {
  id: string;
  name: string;
  subtitle?: string | null;
  description?: string | null;
}

/** Plots whose name, subtitle or description contains the query, case-insensitive. */
export function filterSavedPlots<T extends SavedPlotSearchFields>(plots: readonly T[], query: string): T[] {
  const needle = query.trim().toLocaleLowerCase();
  if (!needle) return [...plots];
  return plots.filter((plot) =>
    [plot.name, plot.subtitle ?? "", plot.description ?? ""].some((text) =>
      text.toLocaleLowerCase().includes(needle),
    ),
  );
}

export type SelectAllState = "none" | "some" | "all";

/**
 * The header checkbox's look: checked when exactly the shown plots are
 * selected, indeterminate when anything else is (Spec 125 Revision 1).
 */
export function savedPlotSelectAllState(shownIds: readonly string[], selected: ReadonlySet<string>): SelectAllState {
  if (selected.size === 0) return "none";
  const shownSelected = shownIds.filter((id) => selected.has(id)).length;
  return shownSelected > 0 && shownSelected === shownIds.length && selected.size === shownSelected ? "all" : "some";
}

/**
 * The header checkbox: with anything selected it clears the whole selection,
 * including plots the filter hides; with nothing selected it selects every
 * shown plot.
 */
export function toggleAllSavedPlots(shownIds: readonly string[], selected: ReadonlySet<string>): Set<string> {
  return selected.size > 0 ? new Set() : new Set(shownIds);
}

export interface SavedPlotSelectionUpdate {
  selected: Set<string>;
  anchor: string | null;
}

/**
 * A card checkbox. Shift extends from the last clicked checkbox over the shown
 * order, selecting or clearing the range to match the clicked plot's new state,
 * as the import browser does.
 */
export function toggleSavedPlotSelection(
  id: string,
  shownIds: readonly string[],
  selected: ReadonlySet<string>,
  anchor: string | null,
  shiftKey = false,
): SavedPlotSelectionUpdate {
  const next = new Set(selected);
  const shouldSelect = !next.has(id);
  const from = anchor === null ? -1 : shownIds.indexOf(anchor);
  const to = shownIds.indexOf(id);
  if (shiftKey && from >= 0 && to >= 0) {
    const [start, end] = from < to ? [from, to] : [to, from];
    shownIds.slice(start, end + 1).forEach((candidate) =>
      shouldSelect ? next.add(candidate) : next.delete(candidate),
    );
  } else if (shouldSelect) {
    next.add(id);
  } else {
    next.delete(id);
  }
  return { selected: next, anchor: id };
}

/** Drops selected ids that no longer exist; returns the same set when nothing changed. */
export function pruneSavedPlotSelection(
  selected: ReadonlySet<string>,
  existingIds: readonly string[],
): ReadonlySet<string> {
  const existing = new Set(existingIds);
  for (const id of selected) {
    if (!existing.has(id)) return new Set([...selected].filter((candidate) => existing.has(candidate)));
  }
  return selected;
}

/** The list's maximum height for a measured card height and the gap between cards. */
export function savedPlotListMaxHeight(cardHeight: number, gap: number): number | null {
  if (!Number.isFinite(cardHeight) || cardHeight <= 0) return null;
  const whole = Math.floor(SAVED_PLOT_VISIBLE_CARDS);
  return Math.round(cardHeight * SAVED_PLOT_VISIBLE_CARDS + gap * whole);
}

/** Plots removed by a batch delete, and what the workspace opens afterwards (D3). */
export function savedPlotsAfterDelete<T extends { id: string; tab: string }>(
  plots: readonly T[],
  deleteIds: ReadonlySet<string>,
  activePlotId: string | null,
): { remaining: T[]; deleted: T[]; replacement: T | null; activeDeleted: boolean } {
  const remaining = plots.filter((plot) => !deleteIds.has(plot.id));
  const deleted = plots.filter((plot) => deleteIds.has(plot.id));
  const active = activePlotId === null ? null : plots.find((plot) => plot.id === activePlotId) ?? null;
  const activeDeleted = active !== null && deleteIds.has(active.id);
  const replacement = activeDeleted ? remaining.find((plot) => plot.tab === active.tab) ?? null : null;
  return { remaining, deleted, replacement, activeDeleted };
}
