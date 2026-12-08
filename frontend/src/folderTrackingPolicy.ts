import type { ImportFolderWatchDraft, ImportPreview, SourceMonitoringSettings } from "./api";

export type FolderTrackingEligibility = {
  eligible: boolean;
  reason: string | null;
  folderPath: string | null;
  extensions: string[];
  sourceFormats: string[];
  defaultWatch: ImportFolderWatchDraft | null;
};

export type FolderTrackingOrderInput = {
  filename: string;
  start_time?: string | null;
  hash: string;
};

function normalizedPath(value: string | null | undefined): string {
  return (value ?? "").trim().replaceAll("/", "\\").replace(/[\\]+$/, "").toLocaleLowerCase();
}

function parentPath(value: string | null | undefined): string | null {
  const normalized = (value ?? "").trim().replaceAll("/", "\\");
  const index = normalized.lastIndexOf("\\");
  return index > 0 ? normalized.slice(0, index) : null;
}

function extensionOf(draft: Pick<ImportPreview, "ext" | "filename">): string {
  const parts = draft.filename.split(".");
  return (draft.ext || parts[parts.length - 1] || "").replace(/^\./, "").toLocaleLowerCase();
}

function formatKey(draft: Pick<ImportPreview, "ext" | "filename" | "source_format">): string {
  return (draft.source_format || "").trim().toLocaleLowerCase();
}

/** Decide whether the staged selection can seed a per-Cell folder watch. */
export function folderTrackingEligibility(
  drafts: readonly ImportPreview[],
): FolderTrackingEligibility {
  if (drafts.length === 0) {
    return { eligible: false, reason: "Select at least one source first.", folderPath: null, extensions: [], sourceFormats: [], defaultWatch: null };
  }
  const folderPath = parentPath(drafts[0]?.source_path);
  if (!folderPath || drafts.some((draft) => !draft.source_path)) {
    return { eligible: false, reason: "Folder tracking needs source files from one local folder.", folderPath, extensions: [], sourceFormats: [], defaultWatch: null };
  }
  if (drafts.some((draft) => parentPath(draft.source_path) === null || normalizedPath(parentPath(draft.source_path)) !== normalizedPath(folderPath))) {
    return { eligible: false, reason: "Folder tracking is available only when all selected files share one parent folder.", folderPath, extensions: [], sourceFormats: [], defaultWatch: null };
  }
  const extensions = [...new Set(drafts.map(extensionOf).filter(Boolean))].sort();
  const sourceFormats = [...new Set(drafts.map(formatKey).filter(Boolean))].sort();
  if (extensions.length === 0) {
    return { eligible: false, reason: "Folder tracking needs supported source files.", folderPath, extensions, sourceFormats, defaultWatch: null };
  }
  return {
    eligible: true,
    reason: null,
    folderPath,
    extensions,
    sourceFormats,
    defaultWatch: {
      enabled: true,
      folder_path: folderPath,
      pattern_kind: "glob",
      pattern: "*",
      extensions,
      source_formats: sourceFormats,
      ordering_rule: "timestamp_filename_hash",
    },
  };
}

function escapeRegex(value: string): string {
  return value.replace(/[|\\{}()[\]^$+?.]/g, "\\$&");
}

export function globToRegExp(pattern: string): RegExp {
  const source = [...pattern].map((character) => {
    if (character === "*") return ".*";
    if (character === "?") return ".";
    return escapeRegex(character);
  }).join("");
  return new RegExp(`^${source}$`, "i");
}

export function validateFolderTrackingPattern(
  patternKind: ImportFolderWatchDraft["pattern_kind"],
  pattern: string,
): string | null {
  const value = pattern.trim();
  if (!value) return "A filename pattern is required.";
  if (patternKind === "regex") {
    try {
      new RegExp(value);
    } catch (error) {
      return error instanceof Error ? `Invalid regular expression: ${error.message}` : "Invalid regular expression.";
    }
  }
  return null;
}

export function folderTrackingPatternMatches(
  filename: string,
  patternKind: ImportFolderWatchDraft["pattern_kind"],
  pattern: string,
): boolean {
  try {
    return patternKind === "regex"
      ? new RegExp(pattern, "i").test(filename)
      : globToRegExp(pattern).test(filename);
  } catch {
    return false;
  }
}

function naturalParts(filename: string): Array<number | string> {
  return filename.split(/(\d+)/).filter(Boolean).map((part) => /^\d+$/.test(part) ? Number(part) : part.toLocaleLowerCase());
}

function compareNatural(left: string, right: string): number {
  const a = naturalParts(left);
  const b = naturalParts(right);
  for (let index = 0; index < Math.max(a.length, b.length); index += 1) {
    const leftPart = a[index];
    const rightPart = b[index];
    if (leftPart === undefined) return -1;
    if (rightPart === undefined) return 1;
    if (leftPart === rightPart) continue;
    if (typeof leftPart === "number" && typeof rightPart === "number") return leftPart - rightPart;
    const leftText = String(leftPart);
    const rightText = String(rightPart);
    return leftText < rightText ? -1 : 1;
  }
  return 0;
}

function parsedTimestamp(value: string | null | undefined): number | null {
  if (!value?.trim()) return null;
  const time = Date.parse(value);
  return Number.isFinite(time) ? time : null;
}

/** Match the backend timestamp -> natural filename -> hash candidate ordering. */
export function compareFolderTrackingCandidates(
  left: FolderTrackingOrderInput,
  right: FolderTrackingOrderInput,
  orderingRule: ImportFolderWatchDraft["ordering_rule"] = "timestamp_filename_hash",
): number {
  if (orderingRule === "timestamp_filename_hash") {
    const leftTime = parsedTimestamp(left.start_time);
    const rightTime = parsedTimestamp(right.start_time);
    if (leftTime === null && rightTime !== null) return 1;
    if (leftTime !== null && rightTime === null) return -1;
    if (leftTime !== null && rightTime !== null && leftTime !== rightTime) return leftTime - rightTime;
  }
  const filenameOrder = compareNatural(left.filename, right.filename);
  if (filenameOrder !== 0) return filenameOrder;
  const leftHash = left.hash.toLocaleLowerCase();
  const rightHash = right.hash.toLocaleLowerCase();
  return leftHash < rightHash ? -1 : leftHash > rightHash ? 1 : 0;
}

export function folderTrackingInlineSummary(
  watch: Pick<ImportFolderWatchDraft, "folder_path" | "extensions">,
): string {
  const folderName = watch.folder_path.replace(/[\\/]+$/, "").split(/[\\/]/).pop() || watch.folder_path;
  const extensions = watch.extensions.map((extension) => `.${extension}`).join(", ");
  return `${folderName} · matching ${extensions || "supported source"} files`;
}

function cadenceText(value: number, unit: string): string {
  const numericValue = Number.isFinite(value) ? value : 1;
  const singular = numericValue === 1 ? unit.replace(/s$/, "") : unit;
  return numericValue === 1 ? singular : `${numericValue} ${singular}`;
}

/** Render the inherited source-monitor cadence without adding a local schedule control. */
export function formatFolderTrackingCadence(
  settings: Pick<
    SourceMonitoringSettings,
    "schedule_mode" | "interval_value" | "interval_unit" | "scheduled_every_value" | "scheduled_every_unit"
  > | undefined,
): string {
  if (!settings) return "Loading global source-monitor cadence…";
  if (settings.schedule_mode === "scheduled") {
    return `on the global schedule (every ${cadenceText(settings.scheduled_every_value, settings.scheduled_every_unit)})`;
  }
  return `every ${cadenceText(settings.interval_value, settings.interval_unit)}`;
}

/**
 * Spec 131 E: a tracked folder's new online-only file waits for the user's
 * Append, because reading it downloads it. Append marks it approved; the
 * backend then downloads and appends it.
 */
export const FOLDER_CANDIDATE_ONLINE_ONLY = "online_only";
export const FOLDER_CANDIDATE_DOWNLOAD_APPROVED = "download_approved";

export type FolderCandidateView = {
  label: string;
  onlineOnly: boolean;
  canAppend: boolean;
  canRetry: boolean;
};

/**
 * Review round 2 (M2): a later file of the folder waits for an earlier one that
 * is stored online only; it follows on its own once that one is appended.
 */
export const FOLDER_CANDIDATE_WAITING_FOR_EARLIER = "waiting_for_earlier";

/**
 * Review round 4 (H1): an appended online-only file that was read while other
 * online-only files still wait unread; it keeps its Append and follows in
 * start-time order once those are appended too.
 */
export const FOLDER_CANDIDATE_READ_WAITING = "read_waiting_for_order";

/**
 * Review round 9 (M1): a file an Append read but whose preparation had not
 * finished when the Append's check ended (`stability_state`). Retry appends it
 * at once; with monitoring on the watcher may append it on its own, so the
 * panel keeps checking and refreshes the Cell when it is appended.
 */
export const FOLDER_APPEND_PREPARING_STATE = "append_preparing";

type FolderCandidateState = { id?: number; status: string; stability_state?: string | null };

function appendPreparing(candidate: FolderCandidateState): boolean {
  return candidate.status === "attach_failed" && candidate.stability_state === FOLDER_APPEND_PREPARING_STATE;
}

/**
 * `canAppend` is the backend's `can_append`: files are appended in order, so
 * only the earliest waiting online-only file offers Append (review round 2, M2).
 */
export function folderCandidateView(
  status: string,
  canAppend = false,
  stalled = false,
  stabilityState?: string | null,
): FolderCandidateView {
  if (appendPreparing({ status, stability_state: stabilityState })) {
    return { label: "Preparing", onlineOnly: false, canAppend: false, canRetry: true };
  }
  if (status === FOLDER_CANDIDATE_ONLINE_ONLY) {
    return { label: "Online only", onlineOnly: true, canAppend, canRetry: false };
  }
  if (status === FOLDER_CANDIDATE_DOWNLOAD_APPROVED) {
    // Review round 3 (L2): an Append that made no progress for a while offers Append again.
    if (stalled) return { label: "Not appended", onlineOnly: true, canAppend, canRetry: false };
    return { label: "Appending", onlineOnly: true, canAppend: false, canRetry: false };
  }
  if (status === FOLDER_CANDIDATE_WAITING_FOR_EARLIER || status === FOLDER_CANDIDATE_READ_WAITING) {
    return { label: "Waiting", onlineOnly: false, canAppend: false, canRetry: false };
  }
  return { label: status, onlineOnly: false, canAppend: false, canRetry: true };
}

/**
 * Review round 3 (L2): how long an Append may show "Appending" without
 * finishing before the panel stops checking and offers Append again. The
 * backend also puts unfinished Appends back to waiting when it starts.
 */
export const FOLDER_APPEND_STALL_MS = 10 * 60 * 1000;

/** When each approved (or still preparing) candidate was first seen so; others are dropped. */
export function trackFolderAppendsSince(
  previous: ReadonlyMap<number, number>,
  candidates: readonly (FolderCandidateState & { id: number })[] | null | undefined,
  now: number,
): Map<number, number> {
  const next = new Map<number, number>();
  for (const candidate of candidates ?? []) {
    if (candidate.status !== FOLDER_CANDIDATE_DOWNLOAD_APPROVED && !appendPreparing(candidate)) continue;
    next.set(candidate.id, previous.get(candidate.id) ?? now);
  }
  return next;
}

export function folderAppendStalled(
  id: number,
  since: ReadonlyMap<number, number>,
  now: number,
  limitMs = FOLDER_APPEND_STALL_MS,
): boolean {
  const started = since.get(id);
  return started !== undefined && now - started >= limitMs;
}

/** The next moment an Append still running would count as stalled, or null. */
export function nextFolderAppendStallAt(
  since: ReadonlyMap<number, number>,
  now: number,
  limitMs = FOLDER_APPEND_STALL_MS,
): number | null {
  let next: number | null = null;
  for (const started of since.values()) {
    const at = started + limitMs;
    if (at > now && (next === null || at < next)) next = at;
  }
  return next;
}

/**
 * Whether an Append is under way, so the panel keeps checking until it ends or
 * stalls. A file an Append left preparing counts only while tracking runs
 * (`trackingActive`): only the watcher can then append it without a Retry.
 */
export function folderWatchAppendPending(
  candidates: readonly FolderCandidateState[] | null | undefined,
  since?: ReadonlyMap<number, number>,
  now = Date.now(),
  limitMs = FOLDER_APPEND_STALL_MS,
  trackingActive = false,
): boolean {
  return Boolean(candidates?.some((candidate) => (
    (candidate.status === FOLDER_CANDIDATE_DOWNLOAD_APPROVED || (trackingActive && appendPreparing(candidate)))
    && !(since && candidate.id !== undefined && folderAppendStalled(candidate.id, since, now, limitMs))
  )));
}

/** Approved (or still preparing) candidates that are gone from the list: appended (or no longer in the folder). */
export function finishedFolderAppends(
  before: readonly (FolderCandidateState & { id: number })[],
  after: readonly { id: number }[],
): number[] {
  const remaining = new Set(after.map((candidate) => candidate.id));
  return before
    .filter((candidate) => (
      (candidate.status === FOLDER_CANDIDATE_DOWNLOAD_APPROVED || appendPreparing(candidate))
      && !remaining.has(candidate.id)
    ))
    .map((candidate) => candidate.id);
}
