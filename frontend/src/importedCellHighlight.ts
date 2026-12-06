export const importedCellHighlightKey = ["imported-cell-highlight"] as const;

export interface ImportedCellHighlight {
  pending: number[];
  reveal: number[];
  expiresAt: number;
  /** When the batch was queued. A Cell list fetched before this moment cannot
   *  contain the new Cells, so the reveal waits for a newer one (Spec 129 B). */
  queuedAt?: number;
}

export function queueImportedCells(previous: ImportedCellHighlight | null | undefined, ids: number[], now: number) {
  const pending = previous && previous.expiresAt > now ? previous.pending : [];
  return {
    pending: [...new Set([...pending, ...ids])],
    reveal: ids,
    expiresAt: now + 60_000,
    queuedAt: now,
  };
}

// Prefer a new row on the current page. Otherwise reveal the first matching
// new row in the user's existing sort and filter order.
export function importRevealTarget(
  rows: readonly { cell: { id: number } }[], ids: readonly number[], page: number, size: number,
) {
  const targets = new Set(ids);
  const start = (page - 1) * size;
  const indexOnPage = rows.slice(start, start + size).findIndex(row => targets.has(row.cell.id));
  const index = indexOnPage >= 0 ? start + indexOnPage : rows.findIndex(row => targets.has(row.cell.id));
  return index < 0 ? null : { id: rows[index].cell.id, page: Math.floor(index / size) + 1 };
}

/**
 * A list can be used for the reveal only once it settled after the batch was
 * queued. Revealing against the list that was on screen during the hand-off
 * computed the target from rows that did not hold the new Cells yet.
 */
export function importRevealListReady(
  batch: Pick<ImportedCellHighlight, "queuedAt">,
  listUpdatedAt: number,
  listFetching: boolean,
) {
  return !listFetching && listUpdatedAt >= (batch.queuedAt ?? 0);
}

export type ImportRevealDecision =
  | { kind: "wait" }
  | { kind: "none" }
  | { kind: "here"; id: number }
  | { kind: "elsewhere"; id: number; page: number; count: number; pages: number[] };

/**
 * Spec 129 B. The reveal used to switch the table to the page of the first
 * imported Cell. When that was a short last page, the library looked as if
 * every other Cell had gone. The table now stays on the user's page; when no
 * imported Cell is on it, the Library offers to show them instead.
 */
export function importRevealDecision(
  rows: readonly { cell: { id: number } }[],
  ids: readonly number[],
  page: number,
  size: number,
  listReady: boolean,
): ImportRevealDecision {
  if (!ids.length) return { kind: "none" };
  if (!listReady) return { kind: "wait" };
  const target = importRevealTarget(rows, ids, page, size);
  if (!target) return { kind: "none" };
  if (target.page === page) return { kind: "here", id: target.id };
  const wanted = new Set(ids);
  const pages = new Set<number>();
  let count = 0;
  rows.forEach((row, index) => {
    if (!wanted.has(row.cell.id)) return;
    count += 1;
    pages.add(Math.floor(index / size) + 1);
  });
  return { kind: "elsewhere", id: target.id, page: target.page, count, pages: [...pages].sort((a, b) => a - b) };
}

export function importRevealNoticeText(decision: Extract<ImportRevealDecision, { kind: "elsewhere" }>) {
  const cells = decision.count === 1 ? "The imported Cell is" : `The ${decision.count} imported Cells are`;
  const pages = decision.pages;
  const where = pages.length <= 1
    ? `on page ${decision.page}`
    : pages.length <= 3
      ? `on pages ${pages.slice(0, -1).join(", ")} and ${pages[pages.length - 1]}`
      : `on ${pages.length} pages from ${pages[0]} to ${pages[pages.length - 1]}`;
  return `${cells} ${where}.`;
}
