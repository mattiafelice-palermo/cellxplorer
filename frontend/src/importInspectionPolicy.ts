import type { ImportPreview, ImportSkippedSummary } from "./api";

export type ImportInspectionFailure = {
  path: string;
  filename: string;
  error: string;
};

type ImportInspectionIdentity = Pick<ImportPreview, "hash" | "source_path" | "import_match">;

function normalizeInspectionPath(path: string): string {
  return path.replaceAll("/", "\\").replace(/\\+$/, "").toLocaleLowerCase();
}

/** Count only eligible identities introduced by this inspection batch. */
export function countNewImportableInspectionFiles(
  files: readonly ImportInspectionIdentity[],
  existing: readonly ImportInspectionIdentity[],
  append: boolean,
): number {
  const existingHashes = new Set(
    (append ? existing : []).map((file) => file.hash.toLowerCase()).filter(Boolean),
  );
  const existingPaths = new Set(
    (append ? existing : [])
      .map((file) => file.source_path?.trim())
      .filter((path): path is string => Boolean(path))
      .map(normalizeInspectionPath)
  );
  const batchHashes = new Set<string>();
  const batchPaths = new Set<string>();
  let count = 0;

  for (const file of files) {
    const hash = file.hash.toLowerCase();
    const path = file.source_path?.trim() ? normalizeInspectionPath(file.source_path.trim()) : "";
    if (
      (hash && (existingHashes.has(hash) || batchHashes.has(hash)))
      || (path && (existingPaths.has(path) || batchPaths.has(path)))
    ) continue;

    if (hash) batchHashes.add(hash);
    if (path) batchPaths.add(path);
    if (!(file.import_match?.kind === "exact_duplicate" && file.import_match.registered === true)) {
      count += 1;
    }
  }

  return count;
}

export function importInspectionFailurePathSet(
  failures: readonly ImportInspectionFailure[],
): Set<string> {
  return new Set(failures.map((failure) => failure.path.toLocaleLowerCase()));
}

export function importSelectableInspectionPaths(
  paths: readonly string[],
  failures: readonly ImportInspectionFailure[],
): string[] {
  const failed = importInspectionFailurePathSet(failures);
  return paths.filter((path) => !failed.has(path.toLocaleLowerCase()));
}

export function mergeImportInspectionFailures(
  existing: readonly ImportInspectionFailure[],
  incoming: readonly ImportInspectionFailure[],
): ImportInspectionFailure[] {
  const merged = new Map<string, ImportInspectionFailure>();
  for (const failure of [...existing, ...incoming]) {
    const key = failure.path.toLocaleLowerCase();
    if (!merged.has(key)) merged.set(key, failure);
  }
  return [...merged.values()];
}

export function importInspectionCandidateMatchesSearch(
  filename: string,
  relativePath: string,
  query: string,
): boolean {
  const normalized = query.trim().toLocaleLowerCase();
  if (!normalized) return true;
  return filename.toLocaleLowerCase().includes(normalized)
    || relativePath.toLocaleLowerCase().includes(normalized);
}

export function formatSkippedFolderSourcesSummary(
  skipped: Pick<ImportSkippedSummary, "registered" | "unsupported"> | null | undefined,
): string | null {
  if (!skipped) return null;
  const registered = Math.max(0, Math.floor(skipped.registered || 0));
  const unsupported = Math.max(0, Math.floor(skipped.unsupported || 0));
  const total = registered + unsupported;
  if (total === 0) return null;
  if (registered > 0 && unsupported > 0) {
    return `Skipped ${total} file${total === 1 ? "" : "s"} (${unsupported} unsupported, ${registered} already imported)`;
  }
  if (unsupported > 0) {
    return `Skipped ${unsupported} unsupported file${unsupported === 1 ? "" : "s"}`;
  }
  return `Skipped ${registered} already-imported file${registered === 1 ? "" : "s"}`;
}

/**
 * Spec 129.2 B: when an inspection leaves some files out, the files it read
 * are kept, so Continue on the remaining selection does not read them again.
 * Returns the kept results for the selected paths, in selection order, and
 * the paths that still need an inspection.
 */
export function reuseImportInspection<T extends Pick<ImportPreview, "source_path">>(
  paths: readonly string[],
  kept: readonly T[],
): { reused: T[]; toInspect: string[] } {
  const byPath = new Map<string, T>();
  for (const file of kept) {
    const path = file.source_path?.trim();
    if (path) byPath.set(normalizeInspectionPath(path), file);
  }
  const reused: T[] = [];
  const toInspect: string[] = [];
  const seen = new Set<string>();
  for (const path of paths) {
    const key = normalizeInspectionPath(path.trim());
    if (seen.has(key)) continue;
    seen.add(key);
    const file = byPath.get(key);
    if (file) reused.push(file);
    else toInspect.push(path);
  }
  return { reused, toInspect };
}

/** Inspected files in the order their paths were selected; unmatched files keep their place at the end. */
export function orderInspectedFiles<T extends Pick<ImportPreview, "source_path">>(
  paths: readonly string[],
  files: readonly T[],
): T[] {
  const rank = new Map<string, number>();
  paths.forEach((path, index) => {
    const key = normalizeInspectionPath(path.trim());
    if (!rank.has(key)) rank.set(key, index);
  });
  const position = (file: T) => {
    const path = file.source_path?.trim();
    return path ? rank.get(normalizeInspectionPath(path)) ?? paths.length : paths.length;
  };
  return files.map((file, index) => ({ file, index }))
    .sort((left, right) => position(left.file) - position(right.file) || left.index - right.index)
    .map(({ file }) => file);
}
