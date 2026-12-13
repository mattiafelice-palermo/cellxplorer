import { importSourcePathKey } from "./importSourceReadability.ts";
import type { ImportBrowseEntry } from "./api";

export interface SearchRoot { id: string; path: string; enabled: boolean; refresh_hours?: number; startup_reuse_hours?: 0 | 24 | 72 | 168; network_load_acknowledged?: boolean }
export interface FileSearchConfig {
  roots: SearchRoot[]; formats: string[]; metadata_enabled: boolean; refresh_hours: number; paused: boolean;
}
export interface SearchRootState {
  id: string; path: string; status: string; count: number; pending: number;
  last_success: string | null; message: string | null;
  discovered?: number; excluded?: number; metadata_ready?: number; metadata_unavailable?: number; online_only?: number;
  /** Spec 131 D: header failed on the file's own bytes; never a warning. */
  damaged?: number;
  scan_phase?: string; headers_completed?: number; headers_total?: number;
  monitor_state?: string; monitor_message?: string | null; next_refresh?: string | null; startup_catch_up?: string | null;
}
export interface FileSearchSettings { config: FileSearchConfig; roots: SearchRootState[]; revision?: number }
export interface IndexedFile extends ImportBrowseEntry {
  readability_error?: string | null;
  source_error_kind?: "unsupported" | "invalid" | null;
  canonical: string; relative_path: string; root_id: string; root_path: string; root_status: string; extension: string;
  supplier: string; recognition: string; metadata_state: string; metadata: Record<string, string>; registered: boolean;
  cells?: { id: number; name: string }[]; analyses?: { id: number; name: string }[]; replicates?: { id: number; name: string }[];
  folder_count?: number; folder_count_partial?: boolean; file_created_at?: string | null; first_indexed_at?: string | null;
  matched_conditions?: number[];
  condition_values?: Record<string, string>;
  indexed_values?: Record<string, number | null>;
  library_matches?: string[];
}
export interface FileSearchResults {
  items: Omit<IndexedFile, "kind">[]; total: number; offset: number; limit: number;
  has_more: boolean; roots: Omit<SearchRootState, "count" | "pending">[];
  techniques?: string[];
  relationships?: { analyses: { id: number; name: string }[]; replicates: { id: number; name: string }[] };
}
export function indexedFileAvailable(file: IndexedFile) {
  return (file.recognition === "recognized" || file.metadata_state === "online_only") && !file.registered && file.root_status !== "offline" && !file.readability_error;
}
export function indexedFileStatus(file: IndexedFile) {
  if (file.root_status === "offline") return "Location unavailable";
  if (file.readability_error) return "Cannot import";
  if (file.registered) return "Already in Cell Database";
  if (file.metadata_state === "online_only") return "Online only";
  if (file.recognition === "pending") return file.metadata_state === "unavailable" ? "Refresh to check format" : "Checking format";
  if (file.metadata_state === "pending") return "Indexing metadata";
  if (file.metadata_state === "unavailable") return "Metadata unavailable";
  return "Available";
}

export function searchLocationName(path: string) {
  return path.replace(/[\\/]+$/, "").split(/[\\/]/).pop() || path;
}

const METADATA_LABELS: Record<string, string> = {
  barcode: "Barcode", remarks: "Remarks", part_number: "Part number", start_time: "Started", technique: "Technique",
};
/** Match reasons describe source-export fields, never inferred Cell metadata. */
export function indexedMatchExplanation(file: IndexedFile, query: string) {
  const terms = query.trim().toLocaleLowerCase().split(/\s+/).filter(Boolean).slice(0, 8);
  const normalize = (value: string) => value.toLocaleLowerCase().replace(/\//g, "\\");
  const matches = (value: string) => terms.some((term) => normalize(value).includes(normalize(term)));
  const metadata = Object.entries(file.metadata).filter(([, value]) => matches(value));
  const explanation: string[] = [];
  explanation.push(...(file.library_matches ?? []));
  if (matches(file.name)) explanation.push("Filename");
  explanation.push(...metadata.map(([key, value]) => `File header “${METADATA_LABELS[key] ?? key}”: ${value}`));
  const folder = file.path.replace(/[\\/][^\\/]*$/, "");
  if (terms.some((term) => normalize(folder).includes(normalize(term)) && !normalize(file.name).includes(normalize(term)))) {
    explanation.push(`Folder: ${folder}`);
  } else if (matches(file.canonical) && !matches(file.name) && !matches(folder)) {
    explanation.push(`Resolved source path: ${file.canonical}`);
  }
  if (explanation.length) return `Matched: ${explanation.join(" · ")}`;
  return Object.entries(file.metadata).slice(0, 2).map(([key, value]) => `File header “${METADATA_LABELS[key] ?? key}”: ${value}`).join(" · ");
}

export function searchRootStatus(status: string) {
  return ({ queued: "Waiting to scan", scanning: "Scanning", paused: "Indexing paused", offline: "Location unavailable", needs_attention: "Some files need attention", ready: "Ready" } as Record<string, string>)[status] ?? status;
}
export function searchMonitorStatus(status: string) {
  return ({ connected: "Monitoring connected", connecting: "Connecting", reconnecting: "Reconnecting", refresh_only: "Refresh-only", paused: "Paused", disabled: "Disabled" } as Record<string, string>)[status] ?? "Connecting";
}
/** Cross-scope staging keeps the existing map keys but coalesces Windows path aliases. */
export function mergeIndexedSelection(current: ReadonlyMap<string, ImportBrowseEntry>, next: ReadonlyMap<string, ImportBrowseEntry>) {
  const result = new Map(current);
  const keys = new Map([...current.keys()].map(path => [importSourcePathKey(path), path]));
  for (const entry of next.values()) {
    const key = importSourcePathKey(entry.path);
    const previous = keys.get(key);
    if (previous !== undefined) result.delete(previous);
    result.set(entry.path, entry);
    keys.set(key, entry.path);
  }
  return result;
}

export function searchIndexProgressLabel(phase: string | undefined, discovered: number, completed: number, total: number) {
  if (phase === "complete") return total > 0 ? `Scan complete · ${completed} / ${total} headers checked` : "Scan complete · no headers needed checking";
  if (phase === "discovering" || !phase) return `Finding files · ${discovered} candidates found`;
  return total > 0 ? `Checking source headers · ${completed} / ${total}` : "Finishing scan · no headers need checking";
}

/** Spec 127 D1: the request header that marks an automatic search-list refresh. */
export const SEARCH_REFRESH_HEADER = "X-CellXplorer-Refresh";
/** Interval of the automatic search-list refresh while a location is scanning or queued. */
export const SEARCH_REFRESH_INTERVAL_MS = 2000;

/** Stable identity of an indexed-search request (text, filters, page, config). */
export function searchQueryKeyId(key: readonly unknown[]): string {
  return JSON.stringify(key);
}

/**
 * Headers for one indexed-search fetch. A fetch of the same query key as the last
 * successful one (interval or progress refetch) is an automatic refresh and is marked,
 * so it does not hold indexing off; a changed key or a user retry is foreground work.
 * The marker changes indexing admission only, never the response.
 */
export function searchRefreshHeaders(lastSucceededKey: string | null, key: string, userInitiated = false): Record<string, string> {
  return !userInitiated && lastSucceededKey !== null && lastSucceededKey === key ? { [SEARCH_REFRESH_HEADER]: "1" } : {};
}

/** Milliseconds to wait before a progress-driven refetch so it never outpaces the refresh interval. */
export function progressRefetchDelay(lastFetchAt: number | null, now: number, interval = SEARCH_REFRESH_INTERVAL_MS): number {
  return lastFetchAt === null ? 0 : Math.max(0, lastFetchAt + interval - now);
}
