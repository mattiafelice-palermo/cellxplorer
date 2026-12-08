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
 * server holds the setting (Spec 131 E); this browser copy of its last value
 * only answers until the server has.
 */
export const ONLINE_ONLY_AUTO_DOWNLOAD_KEY = "cellxplorer-online-only-auto-download";
type StorageLike = Pick<Storage, "getItem" | "setItem">;

export function loadOnlineOnlyAutoDownload(storage: StorageLike | null | undefined): boolean {
  try {
    return storage?.getItem(ONLINE_ONLY_AUTO_DOWNLOAD_KEY) === "1";
  } catch {
    return false;
  }
}

export function saveOnlineOnlyAutoDownload(storage: StorageLike, value: boolean): void {
  storage.setItem(ONLINE_ONLY_AUTO_DOWNLOAD_KEY, value ? "1" : "0");
}

export const ONLINE_ONLY_LABEL = "Online only";
export const ONLINE_ONLY_EXPLANATION =
  "Stored online only (OneDrive or SharePoint). CellXplorer does not read it until you preview or import it, because reading downloads the whole file.";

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
