/**
 * Spec 129 I: OneDrive and SharePoint files that are stored online only.
 * Reading one downloads the whole file, so the import picker never reads them
 * on its own and asks before an import or preview downloads them.
 */

import { formatImportBytes } from "./importSelectionSummary.ts";

export interface OnlineOnlyCandidate {
  path: string;
  kind?: "file" | "folder";
  size?: number | null;
  online_only?: boolean;
  metadata_state?: string;
}

export function isOnlineOnlyEntry(
  entry: OnlineOnlyCandidate,
  hint?: { online_only?: boolean } | null,
): boolean {
  if (entry.kind === "folder") return false;
  return entry.online_only === true || hint?.online_only === true || entry.metadata_state === "online_only";
}

export function onlineOnlyDownload(
  entries: readonly OnlineOnlyCandidate[],
  hintFor: (path: string) => { online_only?: boolean } | undefined = () => undefined,
): { count: number; bytes: number } {
  let count = 0;
  let bytes = 0;
  for (const entry of entries) {
    if (!isOnlineOnlyEntry(entry, hintFor(entry.path))) continue;
    count += 1;
    bytes += Math.max(0, entry.size ?? 0);
  }
  return { count, bytes };
}

/** The same KB/MB/GB wording as the rest of the import dialog. */
export function formatDownloadSize(bytes: number): string {
  return formatImportBytes(bytes);
}

export function onlineOnlyImportText(download: { count: number; bytes: number }): string {
  const files = download.count === 1 ? "1 selected file is" : `${download.count} selected files are`;
  return `${files} stored online only. Importing downloads ${download.count === 1 ? "it" : "them"} to this computer: ${formatDownloadSize(download.bytes)} in total.`;
}

/**
 * Settings → File search: download online-only files without asking. The
 * server holds the setting (Spec 131 E). Until the server has answered it is
 * off (Spec 131 review L2): an old browser copy of "on" must never let a file
 * download unasked, so no browser copy is kept or read.
 */
export function onlineOnlyAutoDownloadValue(serverValue: boolean | null | undefined): boolean {
  return serverValue === true;
}

export const ONLINE_ONLY_LABEL = "Online only";
export const ONLINE_ONLY_EXPLANATION =
  "Stored online only (OneDrive or SharePoint). CellXplorer does not read it until you preview or import it, because reading downloads the whole file.";

/** Review round 5 (L2): the download dialog's "Don't ask again" turns on the one server-wide
 * Download without asking, which folder tracking and the AI connection use too; it says so. */
export const ONLINE_ONLY_DONT_ASK_LABEL = "Don't ask again";
export const ONLINE_ONLY_DONT_ASK_DESCRIPTION =
  "Turns on Download without asking: folder tracking and the AI connection will also download online-only files without asking. You can change this in Settings → File search.";

/** Light blue for the online-only cloud icon (owner choice); blue-5 keeps 3:1 on white. */
export const ONLINE_ONLY_ICON_COLOR = "light-dark(var(--mantine-color-blue-5), var(--mantine-color-blue-3))";

/**
 * Spec 129 I: whether a preview must first check the file freshly. A listing
 * entry carries a fresh stat; a hint from the header-hints request is fresh;
 * an indexed result and a hint built from the catalog can be stale (freed up
 * after indexing), so they are checked before a preview may read the file.
 */
export function previewNeedsFreshCloudCheck(
  entry: { kind?: "file" | "folder"; online_only?: boolean } | null | undefined,
  hint: { from_index?: boolean } | null | undefined,
): boolean {
  if (!entry || entry.kind !== "file") return false;
  if (typeof entry.online_only === "boolean") return false;
  return !hint || hint.from_index === true;
}

/**
 * Spec 131 review round 2 (L3): an inspection asks the server to download an
 * online-only file only when the user agreed in the Spec 129 dialog for this
 * request, or Download without asking is on. A file the listing believed local
 * is inspected without that permission, so a stale listing is refused, not
 * downloaded silently.
 */
export function inspectionAllowsDownload(userAgreed: boolean, autoDownload: boolean): boolean {
  return userAgreed || autoDownload;
}

/**
 * Spec 131 review round 7 (L1): the files an inspection may download are named
 * one by one (`allow_online_only_paths`), so agreeing to the listed online-only
 * files never lets the server download another file the listing thought local.
 * These are the online-only files of a listing the user just agreed to.
 */
export function onlineOnlyPaths(
  entries: readonly OnlineOnlyCandidate[],
  hintFor: (path: string) => { online_only?: boolean } | undefined = () => undefined,
): string[] {
  return entries.filter((entry) => entry.path && isOnlineOnlyEntry(entry, hintFor(entry.path))).map((entry) => entry.path);
}

/** `onlineOnlyPaths` of a list-sources result (whose online-only flags come from a fresh stat). */
export function listedOnlineOnlyPaths(
  files: readonly { path?: string | null; size?: number | null; online_only?: boolean | null }[],
): string[] {
  return onlineOnlyPaths(files.map((file) => ({
    path: file.path ?? "",
    kind: "file" as const,
    size: file.size,
    online_only: file.online_only === true,
  })));
}

/** The agreed paths plus newly agreed ones, each once, in order. */
export function withAgreedPaths(agreed: readonly string[] | undefined, more: readonly string[]): string[] {
  return [...new Set([...(agreed ?? []), ...more])];
}

/** The server's failure kind for an online-only file it did not read. */
export const ONLINE_ONLY_REFUSAL_KIND = "online_only";

/** What a gate question decided: declined, nothing to download, or the user agreed to download. */
export type OnlineOnlyGateDecision = false | "local" | "download";

export interface InspectionFailureLike {
  path: string;
  source_error_kind?: string | null;
  size?: number | null;
}

/**
 * The online-only files an inspection refused (its listing said they were
 * local), with the download the Spec 129 question must name; null when none.
 */
export function onlineOnlyRefusals(
  failures: readonly InspectionFailureLike[] | null | undefined,
  agreedPaths: readonly string[] = [],
): { paths: string[]; count: number; bytes: number } | null {
  // Review round 7 (L1): a file already agreed to is never asked about again,
  // so a retry that adds the refused paths cannot loop.
  const agreed = new Set(agreedPaths);
  const refused = (failures ?? []).filter(
    (failure) => failure.source_error_kind === ONLINE_ONLY_REFUSAL_KIND && !agreed.has(failure.path),
  );
  if (refused.length === 0) return null;
  return {
    paths: refused.map((failure) => failure.path),
    count: refused.length,
    bytes: refused.reduce((total, failure) => total + Math.max(0, failure.size ?? 0), 0),
  };
}

/** A preview inspection refused an online-only file: show the ask-first notice, not an error. */
export class OnlineOnlyRefusedError extends Error {
  readonly size: number | null;

  constructor(message: string, size: number | null) {
    super(message);
    this.name = "OnlineOnlyRefusedError";
    this.size = size;
  }
}

/** The error a single-file preview inspection throws for a refusal, or null when it was not one. */
export function previewRefusal(failure: InspectionFailureLike & { error?: string } | undefined): OnlineOnlyRefusedError | null {
  if (!failure || failure.source_error_kind !== ONLINE_ONLY_REFUSAL_KIND) return null;
  return new OnlineOnlyRefusedError(failure.error ?? "This file is stored online only.", failure.size ?? null);
}

/** The size a preview's online-only notice names: the listing's, else the refusal's. */
export function onlineOnlyPreviewSize(listed: number | null | undefined, refused: number | null | undefined): number | null {
  if (listed !== null && listed !== undefined) return listed;
  return refused ?? null;
}
