// Spec 131 B: one plain notice per kind of per-Cell header badge instead of one badge per source.
// Pure policy: groups the analysis result's badges by kind and Cell and words each notice.
import type { Badge } from "../../../../api";

export type SourceNoticeKind = "source_offline" | "source_changed" | "cache_missing" | "cell_archived";

/** Header order: what can't be found first, then what changed, then preparation and archive state. */
export const SOURCE_NOTICE_KINDS: readonly SourceNoticeKind[] = [
  "source_offline",
  "source_changed",
  "cache_missing",
  "cell_archived",
];

/** Colours by meaning (visual style guide): unavailable data red, changed orange, cached/inactive gray. */
export const SOURCE_NOTICE_COLORS: Readonly<Record<SourceNoticeKind, string>> = {
  source_offline: "red",
  source_changed: "orange",
  cache_missing: "gray",
  cell_archived: "gray",
};

export interface SourceNoticeCell {
  key: string;
  cellId: number | null;
  cellName: string;
  /** Missing paths (offline) or changed file names; empty for kinds that are about the Cell. */
  items: string[];
}

export interface SourceNotice {
  kind: SourceNoticeKind;
  cells: SourceNoticeCell[];
  /** The one-line notice shown in the header. */
  label: string;
  /** The popover's explanation above the list of Cells. */
  explanation: string;
}

export function isSourceNoticeKind(kind: string): kind is SourceNoticeKind {
  return (SOURCE_NOTICE_KINDS as readonly string[]).includes(kind);
}

function cellKey(badge: Badge): string {
  if (badge.cell_id != null) return `id:${badge.cell_id}`;
  return `name:${badge.cell_name ?? ""}`;
}

function badgeItem(badge: Badge): string | null {
  if (badge.kind === "source_offline") return badge.path || badge.file || null;
  if (badge.kind === "source_changed") return badge.file || null;
  return null;
}

function cellsPhrase(count: number): string {
  return count === 1 ? "1 Cell" : `${count} Cells`;
}

/** The notice sentence for one kind; counts Cells, never sources. */
export function sourceNoticeLabel(kind: SourceNoticeKind, cellCount: number, itemCount = cellCount): string {
  const one = cellCount === 1;
  const cells = cellsPhrase(cellCount);
  switch (kind) {
    case "source_offline":
      return `${cells} ${one ? "uses" : "use"} ${itemCount === 1 ? "a source file" : "source files"} that can't be found. Plots use saved data.`;
    case "source_changed":
      return `${cells} ${one ? "has" : "have"} ${itemCount === 1 ? "a source file" : "source files"} that changed since ${itemCount === 1 ? "it was" : "they were"} read. Plots use saved data.`;
    case "cache_missing":
      return `${cells} ${one ? "has" : "have"} data that isn't prepared for this analysis yet.`;
    case "cell_archived":
      return `${cells} ${one ? "is" : "are"} archived. Plots use saved data.`;
  }
}

/** The popover's explanation; it says plainly what the plots show. */
export function sourceNoticeExplanation(kind: SourceNoticeKind, itemCount: number): string {
  const these = itemCount === 1 ? "This file is" : "These files are";
  switch (kind) {
    case "source_offline":
      return `${these} not at ${itemCount === 1 ? "its" : "their"} last known location. The plots remain correct: they use the data saved when each file was read.`;
    case "source_changed":
      return "The source changed on disk after it was read. The plots remain correct for the data that was read.";
    case "cache_missing":
      return "A Cell whose data isn't prepared is left out of the plots until it is. Recompute prepares it.";
    case "cell_archived":
      return "Archived Cells stay in this analysis. The plots remain correct: they use the saved data.";
  }
}

/** Groups the per-source badges into one notice per kind, each listing its Cells once. */
export function groupSourceNotices(badges: readonly Badge[] | null | undefined): SourceNotice[] {
  const byKind = new Map<SourceNoticeKind, Map<string, SourceNoticeCell>>();
  for (const badge of badges ?? []) {
    if (!isSourceNoticeKind(badge.kind)) continue;
    let cells = byKind.get(badge.kind);
    if (!cells) {
      cells = new Map();
      byKind.set(badge.kind, cells);
    }
    const key = cellKey(badge);
    let cell = cells.get(key);
    if (!cell) {
      cell = { key, cellId: badge.cell_id ?? null, cellName: badge.cell_name || "Unnamed Cell", items: [] };
      cells.set(key, cell);
    }
    const item = badgeItem(badge);
    if (item && !cell.items.includes(item)) cell.items.push(item);
  }
  const notices: SourceNotice[] = [];
  for (const kind of SOURCE_NOTICE_KINDS) {
    const cells = byKind.get(kind);
    if (!cells || cells.size === 0) continue;
    const list = [...cells.values()];
    const itemCount = list.reduce((sum, cell) => sum + Math.max(cell.items.length, 1), 0);
    notices.push({
      kind,
      cells: list,
      label: sourceNoticeLabel(kind, list.length, itemCount),
      explanation: sourceNoticeExplanation(kind, itemCount),
    });
  }
  return notices;
}
