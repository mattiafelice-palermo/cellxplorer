/**
 * Spec 139: a new analysis from another program's link. Pure policy, so the
 * dialog and its tests agree on what is imported, in which order the Cells go
 * into the analysis, and what a failed or cancelled step leaves behind.
 */
import type { BackgroundJob, ImportInspectResult, ImportPreview } from "./api.ts";
import { formatDownloadSize, ONLINE_ONLY_REFUSAL_KIND } from "./cloudFiles.ts";
import { isRegisteredExactDuplicate } from "./importDraftPolicy.ts";

export type LinkedCellStatus =
  | "in_library" | "will_import" | "online_only" | "not_found" | "ambiguous" | "searching";

export interface LinkedCell {
  index: number;
  sample: string;
  formulation: string | null;
  batch: string | null;
  file: string;
  status: LinkedCellStatus;
  reason: string | null;
  cell_id: number | null;
  cell_name: string | null;
  path: string | null;
  size: number | null;
  new_cell_name: string | null;
}

export interface LinkAnswer {
  /** The plugin's name for the program the link is from. */
  plugin: string;
  name: string;
  cells: LinkedCell[];
}

/** The window event a browser preview uses in place of the desktop shell's (development only). */
export const DEV_DEEP_LINK_EVENT = "cellxplorer:dev-deep-link";

/** What the desktop shell already accepted: only the part after the scheme decides. */
export function appLinkKind(link: string): "new-analysis" | "install-plugin" | null {
  const name = /^cellxplorer(?:-beta|-alpha)?:\/\/(new-analysis|install-plugin)(?=[/?#]|$)/i.exec(link.trim())?.[1];
  return (name?.toLowerCase() ?? null) as "new-analysis" | "install-plugin" | null;
}

export const LINKED_CELL_STATUS: Record<LinkedCellStatus, { label: string; color: string }> = {
  in_library: { label: "In library", color: "teal" },
  will_import: { label: "Will be imported", color: "gray" },
  online_only: { label: "Online only", color: "gray" },
  not_found: { label: "Not found", color: "red" },
  ambiguous: { label: "Ambiguous", color: "orange" },
  searching: { label: "Looking for the file", color: "gray" },
};

/** "ABC-LE-101, batch 01"; null when the link has neither. */
export function linkedCellDetails(cell: Pick<LinkedCell, "formulation" | "batch">): string | null {
  const parts = [cell.formulation, cell.batch && `batch ${cell.batch}`].filter(Boolean);
  return parts.length ? parts.join(", ") : null;
}

/** The new Cell's name, only where it could not keep the file's own name. */
export function changedCellName(cell: LinkedCell): string | null {
  const own = cell.file.replace(/\.[^.\\/]+$/, "");
  return cell.new_cell_name && cell.new_cell_name.toLowerCase() !== own.toLowerCase() ? cell.new_cell_name : null;
}

const pathKey = (path: string) => path.replaceAll("/", "\\").toLowerCase();

/** The file a cell would import, or null when it needs none or was not agreed to. */
function importPath(cell: LinkedCell, downloadOnline: boolean): string | null {
  return cell.path && (cell.status === "will_import" || (cell.status === "online_only" && downloadOnline))
    ? cell.path : null;
}

/** Files to import, each once, in the order of the link. */
export function pathsToImport(cells: readonly LinkedCell[], downloadOnline: boolean): string[] {
  const paths = new Map<string, string>();
  for (const cell of cells) {
    const path = importPath(cell, downloadOnline);
    if (path && !paths.has(pathKey(path))) paths.set(pathKey(path), path);
  }
  return [...paths.values()];
}

/** Online-only files in the list, each once. Agreeing to them names their total size. */
export function onlineOnlyFiles(cells: readonly LinkedCell[]): { paths: string[]; bytes: number } {
  const files = new Map<string, LinkedCell>();
  for (const cell of cells) if (cell.status === "online_only" && cell.path) files.set(pathKey(cell.path), cell);
  return {
    paths: [...files.values()].map((cell) => cell.path as string),
    bytes: [...files.values()].reduce((total, cell) => total + Math.max(0, cell.size ?? 0), 0),
  };
}

export function onlineOnlyChoiceLabel(files: { paths: readonly string[]; bytes: number }): string {
  const count = files.paths.length;
  return `Download and import ${count} online-only ${count === 1 ? "file" : "files"} (${formatDownloadSize(files.bytes)})`;
}

/** How many Cells the analysis would have now. The same Cell or file twice counts once. */
export function analysisCellCount(cells: readonly LinkedCell[], downloadOnline: boolean): number {
  const existing = new Set(cells.filter((cell) => cell.status === "in_library").map((cell) => cell.cell_id));
  return existing.size + pathsToImport(cells, downloadOnline).length;
}

/** Inspected files by path, kept so that a second try reads nothing again. */
export type InspectedFiles = ReadonlyMap<string, ImportPreview>;

export function withInspected(known: InspectedFiles, result: ImportInspectResult, requested: readonly string[]): InspectedFiles {
  const next = new Map(known);
  // One file asked for and one answered belong together even when the server rewrote the path.
  const only = requested.length === 1 && result.files.length === 1 ? requested[0] : null;
  for (const file of result.files) {
    const path = only ?? file.source_path;
    if (path) next.set(pathKey(path), file);
  }
  return next;
}

export function notYetInspected(paths: readonly string[], inspected: InspectedFiles): string[] {
  return paths.filter((path) => !inspected.has(pathKey(path)));
}

/**
 * Files an inspection could not read. The import dialog shows a header that
 * cannot be read as a warning on its card; here nobody reviews the file, and
 * a damaged one would only become a Cell without data.
 */
export function unreadableFiles(result: ImportInspectResult): ImportInspectResult["failures"] {
  const damaged = result.files.filter((file) => file.metadata_error && file.source_path);
  return [...result.failures, ...damaged.map((file) => ({
    path: file.source_path as string,
    filename: file.filename,
    error: `This file could not be read: ${file.metadata_error}.`.replace(/\.\.$/, "."),
  }))];
}

/** The list after an inspection: files that could not be read say why and no longer count. */
export function withUnreadableFiles(
  cells: readonly LinkedCell[],
  failures: ImportInspectResult["failures"],
): LinkedCell[] {
  const failed = new Map(failures.map((failure) => [pathKey(failure.path), failure]));
  return cells.map((cell) => {
    const failure = cell.path && cell.status !== "in_library" ? failed.get(pathKey(cell.path)) : undefined;
    if (!failure) return cell;
    // The file went online only after it was found: ask first, like any other.
    if (failure.source_error_kind === ONLINE_ONLY_REFUSAL_KIND) {
      return { ...cell, status: "online_only", size: failure.size ?? cell.size, reason: null };
    }
    return { ...cell, status: "not_found", reason: failure.error, path: null, new_cell_name: null };
  });
}

export interface LinkImportPlan {
  /** Rows for `/api/imports/cells`; each becomes one new Cell, in this order. */
  register: { file: ImportPreview; cell_name: string }[];
  /** Per analysis sample, in the order of the link: a Cell, or a position in `register`. */
  samples: ({ cell_id: number } | { registered: number })[];
}

/** Null while a file still needs an inspection. */
export function linkImportPlan(
  cells: readonly LinkedCell[],
  downloadOnline: boolean,
  inspected: InspectedFiles,
): LinkImportPlan | null {
  const plan: LinkImportPlan = { register: [], samples: [] };
  const usedCells = new Set<number>();
  const usedFiles = new Map<string, number>();
  const useCell = (id: number) => {
    if (!usedCells.has(id)) plan.samples.push({ cell_id: id });
    usedCells.add(id);
  };
  for (const cell of cells) {
    if (cell.status === "in_library" && cell.cell_id) useCell(cell.cell_id);
    const path = importPath(cell, downloadOnline);
    if (!path) continue;
    const file = inspected.get(pathKey(path));
    if (!file) return null;
    // The same content already is a Cell, only under another name or folder.
    if (isRegisteredExactDuplicate(file) && file.import_match?.cell_id) {
      useCell(file.import_match.cell_id);
      continue;
    }
    const content = file.hash.toLowerCase();
    if (usedFiles.has(content)) continue;
    usedFiles.set(content, plan.register.length);
    plan.samples.push({ registered: plan.register.length });
    plan.register.push({ file, cell_name: cell.new_cell_name ?? file.filename.replace(/\.[^.\\/]+$/, "") });
  }
  return plan;
}

/** The import dialog's own defaults for a file nobody edited. */
export function linkRegistrationCells(plan: LinkImportPlan) {
  return plan.register.map(({ file, cell_name }) => ({
    staged_name: file.staged_name,
    source_path: file.source_path,
    read_mode: file.read_mode,
    filename: file.filename,
    inspection: file.inspection,
    allow_metadata_only: file.metadata_only,
    cell_name,
    description: file.remarks || null,
    metadata: file.metadata,
  }));
}

/** Samples in the order of the link, or null when the import did not commit every Cell. */
export function linkAnalysisEntries(
  plan: LinkImportPlan,
  createdIds: readonly number[],
): { kind: "cell"; ref_id: number }[] | null {
  if (createdIds.length !== plan.register.length) return null;
  const ids = plan.samples.map((sample) => ("cell_id" in sample ? sample.cell_id : createdIds[sample.registered]));
  if (new Set(ids).size !== ids.length || ids.some((id) => !Number.isSafeInteger(id) || id <= 0)) return null;
  return ids.map((id) => ({ kind: "cell", ref_id: id }));
}

/**
 * Follow a registration job until its Cells are saved; preparing their data
 * goes on after that. Rejects when it failed and saved nothing.
 */
export async function committedCellIds(
  load: () => Promise<BackgroundJob | null>,
  wait: () => Promise<void>,
  onProgress: (job: BackgroundJob | null) => void = () => undefined,
): Promise<number[]> {
  for (let misses = 0; ;) {
    let job: BackgroundJob | null = null;
    try {
      job = await load();
      misses = 0;
    } catch (error) {
      // One lost answer must not hide an import that goes on.
      if (++misses >= 5) throw error;
    }
    if (job) onProgress(job);
    if (job?.registration_committed) return job.created_cell_ids ?? [];
    if (job && (job.status === "failed" || job.status === "cancelled")) {
      throw new Error(job.error || "The cells could not be imported.");
    }
    await wait();
  }
}
