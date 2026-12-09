// Spec 131 B: one plain notice per kind of per-Cell header badge instead of one badge per source.
// Pure policy: groups the analysis result's badges by kind and Cell and words each notice.
// Review round 1 (M2): the per-source "newer parser" and per-Cell "continuation source missing"
// badges repeat the same way and are grouped too.
// Review round 5 (L4): a Cell left out because a source with no prepared data is stored online only
// gets its own notice.
// Review round 8 (L1): one cause, one notice. The backend leaves out the preparation and chain notices
// for a source it did not read because it is online only (and the preparation notice for one it can't
// find), so the preparation notice only promises what Recompute does.
import type { Badge } from "../../../../api";

export type SourceNoticeKind =
  | "source_offline"
  | "source_online_only"
  | "continuation_source_missing"
  | "source_changed"
  | "cache_missing"
  | "newer_parser"
  | "cell_archived";

/** Header order: what can't be found or is left out first, then what changed, then preparation,
 * reader version and archive state. */
export const SOURCE_NOTICE_KINDS: readonly SourceNoticeKind[] = [
  "source_offline",
  "source_online_only",
  "continuation_source_missing",
  "source_changed",
  "cache_missing",
  "newer_parser",
  "cell_archived",
];

/** Colours by meaning (visual style guide): unavailable data red, changed orange, cached/inactive gray. */
export const SOURCE_NOTICE_COLORS: Readonly<Record<SourceNoticeKind, string>> = {
  source_offline: "red",
  // Light blue marks online-only files everywhere (a Spec 129 owner decision).
  source_online_only: "blue",
  continuation_source_missing: "red",
  source_changed: "orange",
  cache_missing: "gray",
  newer_parser: "gray",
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
  if (badge.kind === "source_changed" || badge.kind === "newer_parser" || badge.kind === "source_online_only") {
    return badge.file || null;
  }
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
    case "source_online_only":
      return `${cells} ${one ? "is" : "are"} left out: ${itemCount === 1 ? "a source file is" : "source files are"} stored online only.`;
    case "source_changed":
      return `${cells} ${one ? "has" : "have"} ${itemCount === 1 ? "a source file" : "source files"} that changed since ${itemCount === 1 ? "it was" : "they were"} read. Plots use saved data.`;
    case "cache_missing":
      return `${cells} ${one ? "has" : "have"} data that isn't prepared for this analysis yet.`;
    case "continuation_source_missing":
      return `${cells} ${one ? "is" : "are"} left out: a source in ${one ? "its" : "their"} chain has no prepared data.`;
    case "newer_parser":
      return `${cells} ${one ? "was" : "were"} read with an earlier file reader. Plots use saved data.`;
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
    case "source_online_only":
      return `${these} stored online only (OneDrive or SharePoint) and ${itemCount === 1 ? "its" : "their"} data isn't prepared yet. Reading ${itemCount === 1 ? "it" : "them"} would download ${itemCount === 1 ? "it" : "them"}, so ${itemCount === 1 ? "it was" : "they were"} not read. Download ${itemCount === 1 ? "it" : "them"} or turn on Download without asking in Settings → File search, then Recompute.`;
    case "source_changed":
      return `The source ${itemCount === 1 ? "file changed on disk after it was" : "files changed on disk after they were"} read. The plots remain correct for the data that was read.`;
    case "cache_missing":
      return "A Cell whose data isn't prepared is left out of the plots until it is. Recompute prepares it when its source file can be read; a file that can't be found or is stored online only has its own notice.";
    case "continuation_source_missing":
      // No file names for this kind: one item per Cell, so the count is the Cells'.
      return `Every source of a Cell is needed to draw it, so ${itemCount === 1 ? "this Cell is" : "these Cells are"} left out of the plots until ${itemCount === 1 ? "its" : "their"} sources are prepared.`;
    case "newer_parser":
      return `${these} shown as read by an earlier version of the file reader; the plots remain correct for that reading. Recompute reads ${itemCount === 1 ? "it" : "them"} again with the newer version where the file is on this computer and unchanged since it was last checked. Elsewhere, when the newer version only adds display data, the earlier reading stays: a file on a network share keeps the earlier reading until the app checks it and reads it again in the background when it starts, or until it is updated from source; a file stored online only keeps the earlier reading until it is downloaded or Download without asking is on, a file that changed (or may have changed) until it is updated from source, and a file that can't be found until it is back. For any other change, Recompute needs to read the file itself.`;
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
