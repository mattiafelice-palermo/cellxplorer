/**
 * Spec 129 F: which files in a search location are not fully indexed, why,
 * and whether the user can do anything about it.
 */

import { formatImportBytes } from "./importSelectionSummary.ts";

export type SearchAttentionReason = "unreadable" | "metadata_unavailable" | "excluded" | "pending" | "online_only";

export interface SearchAttentionFile {
  path: string;
  name: string;
  extension: string;
  size: number;
  modified_at: string;
}

export interface SearchAttentionResult {
  totals: Record<SearchAttentionReason, number>;
  reason: SearchAttentionReason | null;
  offset: number;
  limit: number;
  total: number;
  files: SearchAttentionFile[];
}

export interface SearchAttentionReasonInfo {
  label: string;
  explanation: string;
  /** Retry re-reads the headers; otherwise no action is needed. */
  actionable: boolean;
}

export const SEARCH_ATTENTION_REASONS: readonly SearchAttentionReason[] = [
  "unreadable",
  "metadata_unavailable",
  "excluded",
  "pending",
  "online_only",
];

// One short sentence each: the list explains the reason, the rows show the files.
export const SEARCH_ATTENTION_INFO: Record<SearchAttentionReason, SearchAttentionReasonInfo> = {
  unreadable: {
    label: "Unreadable",
    explanation: "These files could not be opened. Retry checks them again; a file that still fails is probably damaged.",
    actionable: true,
  },
  metadata_unavailable: {
    label: "Metadata unavailable",
    explanation: "Searchable by name, but their header could not be read, so metadata filters miss them. Retry reads them again.",
    actionable: true,
  },
  excluded: {
    label: "Excluded",
    explanation: "Not a supported cycler export, so left out of search. No action needed.",
    actionable: false,
  },
  pending: {
    label: "Waiting",
    explanation: "Still waiting for their header check; they update on their own. No action needed.",
    actionable: false,
  },
  online_only: {
    label: "Online only",
    explanation: "Stored online only, so their headers are not read until the file is on this computer. No action needed.",
    actionable: false,
  },
};

/** The reasons worth a tab: those with files, plus the one on screen. */
export function visibleAttentionReasons(
  totals: Record<SearchAttentionReason, number> | undefined,
  shown: SearchAttentionReason,
): SearchAttentionReason[] {
  return SEARCH_ATTENTION_REASONS.filter((reason) => reason === shown || (totals?.[reason] ?? 0) > 0);
}

/** Files the user can act on; only these make the location's badge orange. */
export function actionableAttentionCount(totals: Record<SearchAttentionReason, number> | undefined): number {
  if (!totals) return 0;
  return SEARCH_ATTENTION_REASONS.filter((reason) => SEARCH_ATTENTION_INFO[reason].actionable)
    .reduce((sum, reason) => sum + (totals[reason] ?? 0), 0);
}

/** The reason the list opens on: the first non-empty one, actionable reasons first. */
export function defaultAttentionReason(
  totals: Record<SearchAttentionReason, number> | undefined,
): SearchAttentionReason {
  return SEARCH_ATTENTION_REASONS.find((reason) => (totals?.[reason] ?? 0) > 0) ?? "unreadable";
}

/** Whether a location has anything worth listing, from the settings counts. */
export function searchRootHasAttentionFiles(state: {
  pending?: number;
  excluded?: number;
  metadata_unavailable?: number;
  online_only?: number;
} | undefined): boolean {
  return Boolean(state && ((state.pending ?? 0) > 0 || (state.excluded ?? 0) > 0
    || (state.metadata_unavailable ?? 0) > 0 || (state.online_only ?? 0) > 0));
}

export function attentionFileFolder(path: string): string {
  const index = Math.max(path.lastIndexOf("\\"), path.lastIndexOf("/"));
  return index > 0 ? path.slice(0, index) : path;
}

/** The file's folder inside the search location; "" for the location itself. */
export function attentionRelativeFolder(path: string, rootPath: string): string {
  const folder = attentionFileFolder(path);
  const root = rootPath.replace(/[\\/]+$/, "");
  if (root && folder.toLocaleLowerCase().startsWith(root.toLocaleLowerCase())) {
    const rest = folder.slice(root.length);
    if (rest === "" || /^[\\/]/.test(rest)) return rest.replace(/^[\\/]+/, "");
  }
  return folder;
}

export function formatAttentionSize(bytes: number): string {
  return formatImportBytes(bytes);
}

/**
 * Spec 129 F: a Retry scan first moves the files it reads again to "Waiting",
 * which made an unresolved reason look resolved for the whole scan. While the
 * list is held (a Retry, or a scan that started while it was open), until both
 * lists have been read again after it, the list shows the counts from when the
 * hold began, and the rows from then only on the same reason and page and only
 * if they were that view's own rows (not placeholder rows of another view).
 */
export function attentionSnapshotUse(state: {
  retryActive: boolean;
  hasSnapshot: boolean;
  hasSnapshotFiles: boolean;
  sameView: boolean;
}): { totals: boolean; files: boolean } {
  const totals = state.retryActive && state.hasSnapshot;
  return { totals, files: totals && state.hasSnapshotFiles && state.sameView };
}

/** How many unchanged polls of the waiting count end the waiting-files poll. */
export const ATTENTION_WAITING_POLLS = 5;

/**
 * After a scan, the list keeps polling while files still wait for their
 * header, until the waiting count stays the same for a few polls (a scan that
 * stopped early, such as an offline location, leaves files waiting).
 */
export function attentionKeepsWaiting(seen: { count: number; unchanged: number }): boolean {
  return seen.count > 0 && seen.unchanged < ATTENTION_WAITING_POLLS;
}

interface QueryTimes {
  dataUpdatedAt: number;
  errorUpdatedAt: number;
}

/**
 * A hold is over once polling stopped and both lists were read again since;
 * a failed read counts, so a list that cannot be read never stays held.
 * `resuming` is true when the waiting-files poll is about to start again in
 * the same commit, before `polling` reflects it.
 */
export function attentionRetrySettled(state: {
  polling: boolean;
  resuming: boolean;
  pollingEndedAt: number;
  totals: QueryTimes;
  files: QueryTimes;
}): boolean {
  const readAt = (times: QueryTimes) => Math.max(times.dataUpdatedAt, times.errorUpdatedAt);
  return !state.polling && !state.resuming && state.pollingEndedAt > 0
    && readAt(state.totals) > state.pollingEndedAt && readAt(state.files) > state.pollingEndedAt;
}
