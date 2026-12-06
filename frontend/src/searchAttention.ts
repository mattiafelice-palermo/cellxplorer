/**
 * Spec 129 F: which files in a search location are not fully indexed, why,
 * and whether the user can do anything about it.
 */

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

export const SEARCH_ATTENTION_INFO: Record<SearchAttentionReason, SearchAttentionReasonInfo> = {
  unreadable: {
    label: "Could not be read",
    explanation:
      "These files could not be opened to check their format. They may have been open in another program, changed during the scan, or the location may have dropped. Retry checks them again; if a file still fails, it is probably damaged or not a cycler export.",
    actionable: true,
  },
  metadata_unavailable: {
    label: "Header unavailable",
    explanation:
      "These files are searchable by name, but their header could not be read, so barcode, remarks and other metadata filters do not match them. Retry reads the headers again; if a file still fails, its header is probably damaged.",
    actionable: true,
  },
  excluded: {
    label: "Excluded",
    explanation:
      "These files have a cycler file extension but are not a supported cycler export, for example an arbitrary spreadsheet. They are left out of search. No action needed.",
    actionable: false,
  },
  pending: {
    label: "Waiting",
    explanation: "These files are still waiting for their header check. They update on their own. No action needed.",
    actionable: false,
  },
  online_only: {
    label: "Online only",
    explanation:
      "These files are stored online only (OneDrive or SharePoint). They are searchable by name; their headers are not read, because reading downloads the whole file. Once a file is on this computer, the next refresh reads it. No action needed.",
    actionable: false,
  },
};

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

export function formatAttentionSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(bytes < 10 * 1024 ? 1 : 0)} kB`;
  if (bytes < 1024 * 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
  return `${(bytes / (1024 * 1024 * 1024)).toFixed(2)} GB`;
}
