/**
 * Spec 129 E and J: duplicates and Cell-name conflicts in the import review.
 *
 * Pure policy so the review, its banners and its bulk actions agree on which
 * staged file is a duplicate of which, and which file collides with which Cell.
 */
import { isRegisteredExactDuplicate, type ImportDraftLike } from "./importDraftPolicy.ts";

export type ReviewDraftLike = ImportDraftLike & {
  filename: string;
  cell_name: string;
  hash?: string | null;
  source_path?: string | null;
};

export interface StagedFileRef {
  staged_name: string;
  filename: string;
  source_path?: string | null;
}

/**
 * Exact copies inside the staged batch. The first copy in staging order is
 * kept; every later copy maps to it. Files that are already in the library
 * are reported as already imported instead, so they never count here.
 */
export function batchDuplicateOf<T extends ReviewDraftLike>(drafts: readonly T[]): Map<string, StagedFileRef> {
  const firstByHash = new Map<string, StagedFileRef>();
  const duplicates = new Map<string, StagedFileRef>();
  for (const draft of drafts) {
    const hash = draft.hash?.trim().toLowerCase();
    if (!hash || isRegisteredExactDuplicate(draft)) continue;
    const first = firstByHash.get(hash);
    if (first) duplicates.set(draft.staged_name, first);
    else firstByHash.set(hash, { staged_name: draft.staged_name, filename: draft.filename, source_path: draft.source_path ?? null });
  }
  return duplicates;
}

/**
 * Skipped copies that would take a removed file's place with the same Cell
 * name, and so the same conflict. A copy with its own name stays: once its
 * first copy is gone it imports normally.
 */
export function skippedCopiesWithSameName<T extends ReviewDraftLike>(drafts: readonly T[], names: readonly string[]): string[] {
  const removing = new Set(names);
  const nameOf = new Map(drafts.map((draft) => [draft.staged_name, draft.cell_name.trim()]));
  return [...batchDuplicateOf(drafts)]
    .filter(([copy, first]) => removing.has(first.staged_name) && !removing.has(copy)
      && nameOf.get(copy) === nameOf.get(first.staged_name))
    .map(([copy]) => copy);
}

/** Drafts that become Cells: not already imported and not an extra in-batch copy. */
export function includedReviewDrafts<T extends ReviewDraftLike>(drafts: readonly T[]): T[] {
  const duplicates = batchDuplicateOf(drafts);
  return drafts.filter((draft) => !isRegisteredExactDuplicate(draft) && !duplicates.has(draft.staged_name));
}

export interface DuplicateRemovalPlan {
  alreadyImported: string[];
  batchCopies: string[];
  /** Both lists, in staging order. */
  all: string[];
}

export function duplicateRemovalPlan<T extends ReviewDraftLike>(drafts: readonly T[]): DuplicateRemovalPlan {
  const duplicates = batchDuplicateOf(drafts);
  const alreadyImported: string[] = [];
  const batchCopies: string[] = [];
  const all: string[] = [];
  for (const draft of drafts) {
    if (isRegisteredExactDuplicate(draft)) alreadyImported.push(draft.staged_name);
    else if (duplicates.has(draft.staged_name)) batchCopies.push(draft.staged_name);
    else continue;
    all.push(draft.staged_name);
  }
  return { alreadyImported, batchCopies, all };
}

export function duplicateRemovalTooltip(plan: DuplicateRemovalPlan): string {
  const parts = [
    `${plan.alreadyImported.length} already imported`,
    `${plan.batchCopies.length} extra ${plan.batchCopies.length === 1 ? "copy" : "copies"} in this batch`,
  ];
  return `Removes ${parts.join(" and ")}. The first copy of each file stays.`;
}

export interface ExistingCellRef {
  id: number | null;
  name: string;
}

export type DraftNameConflict =
  | { kind: "existing"; cellName: string; cellId: number | null }
  | { kind: "batch"; cellName: string; others: StagedFileRef[] };

export interface NameConflictGroup {
  name: string;
  kind: "existing" | "batch";
  cellId: number | null;
  files: StagedFileRef[];
}

export interface ReviewNameConflicts {
  byStagedName: Map<string, DraftNameConflict>;
  groups: NameConflictGroup[];
  /** Files removed by "Remove conflicting files": every file that collides
   *  with an existing Cell, and every in-batch collision but the first. */
  removable: string[];
}

/**
 * Cell-name conflicts among the drafts that will be imported. `existing` maps a
 * trimmed Cell name to the library Cell that owns it; `serverConflicts` adds
 * names the backend reported in a 409 that the cached library list missed.
 */
export function reviewNameConflicts<T extends ReviewDraftLike>(
  included: readonly T[],
  existing: ReadonlyMap<string, ExistingCellRef>,
  serverConflicts: readonly { cell_name: string; cell_id?: number | null }[] = [],
): ReviewNameConflicts {
  const known = new Map(existing);
  for (const conflict of serverConflicts) {
    const name = conflict.cell_name.trim();
    if (name && !known.has(name)) known.set(name, { id: conflict.cell_id ?? null, name });
  }
  const grouped = new Map<string, T[]>();
  for (const draft of included) {
    const name = draft.cell_name.trim();
    if (!name) continue;
    grouped.set(name, [...(grouped.get(name) ?? []), draft]);
  }
  const byStagedName = new Map<string, DraftNameConflict>();
  const groups: NameConflictGroup[] = [];
  const removable: string[] = [];
  for (const [name, members] of grouped) {
    const files = members.map((draft) => ({ staged_name: draft.staged_name, filename: draft.filename, source_path: draft.source_path ?? null }));
    const owner = known.get(name);
    if (owner) {
      groups.push({ name, kind: "existing", cellId: owner.id, files });
      for (const file of files) {
        byStagedName.set(file.staged_name, { kind: "existing", cellName: owner.name, cellId: owner.id });
        removable.push(file.staged_name);
      }
    } else if (members.length > 1) {
      groups.push({ name, kind: "batch", cellId: null, files });
      files.forEach((file, index) => {
        byStagedName.set(file.staged_name, {
          kind: "batch",
          cellName: name,
          others: files.filter((other) => other.staged_name !== file.staged_name),
        });
        if (index > 0) removable.push(file.staged_name);
      });
    }
  }
  return { byStagedName, groups, removable };
}

// Card labels lead with the name they exist to show, so a narrow card keeps it.
export function draftConflictLabel(conflict: DraftNameConflict, ownFilename = ""): string {
  return conflict.kind === "existing"
    ? `Name in use: “${conflict.cellName}”`
    : `Same name as ${conflict.others.map((file) => stagedFileDisplayName(file, ownFilename)).join(", ")}`;
}

/**
 * Link text for files in the conflict banner: the file name, plus as many of
 * its folders as it takes to tell it apart from another listed file with the
 * same name, so two links never look alike.
 */
export function conflictFileLabels(files: readonly StagedFileRef[]): Map<string, string> {
  const parts = new Map(files.map((file) => [
    file.staged_name,
    (file.source_path ?? "").split(/[\\/]+/).filter(Boolean).slice(0, -1),
  ]));
  const label = (file: StagedFileRef, depth: number) => {
    const folders = parts.get(file.staged_name) ?? [];
    return [...folders.slice(Math.max(0, folders.length - depth)), file.filename].join("\\");
  };
  const depths = new Map(files.map((file) => [file.staged_name, 0]));
  for (let round = 0; round < 64; round += 1) {
    const byLabel = new Map<string, StagedFileRef[]>();
    for (const file of files) {
      const key = label(file, depths.get(file.staged_name) ?? 0).toLocaleLowerCase();
      byLabel.set(key, [...(byLabel.get(key) ?? []), file]);
    }
    let grew = false;
    for (const group of byLabel.values()) {
      if (group.length < 2) continue;
      for (const file of group) {
        const depth = depths.get(file.staged_name) ?? 0;
        if (depth < (parts.get(file.staged_name)?.length ?? 0)) {
          depths.set(file.staged_name, depth + 1);
          grew = true;
        }
      }
    }
    if (!grew) break;
  }
  return new Map(files.map((file) => [file.staged_name, label(file, depths.get(file.staged_name) ?? 0)]));
}

/**
 * Which file a copy duplicates. When both have the same file name, the kept
 * file's folder is named too, or the label would seem to point at itself.
 */
export function stagedFileDisplayName(ref: StagedFileRef, ownFilename: string): string {
  if (ref.filename.toLocaleLowerCase() !== ownFilename.toLocaleLowerCase() || !ref.source_path) return ref.filename;
  const parts = ref.source_path.split(/[\\/]+/).filter(Boolean);
  const folder = parts.length >= 2 ? parts[parts.length - 2] : null;
  return folder ? `${folder}\\${ref.filename}` : ref.filename;
}

export function existingCellNameIndex(cells: readonly { id: number; name: string }[] | undefined): Map<string, ExistingCellRef> {
  const index = new Map<string, ExistingCellRef>();
  for (const cell of cells ?? []) {
    const name = cell.name.trim();
    if (name && !index.has(name)) index.set(name, { id: cell.id, name: cell.name });
  }
  return index;
}

/** Undo for a bulk removal: put the removed drafts back at their old positions. */
export function restoreRemovedDrafts<T extends { staged_name: string }>(
  current: readonly T[],
  removed: readonly { draft: T; index: number }[],
): T[] {
  const present = new Set(current.map((draft) => draft.staged_name));
  const next = [...current];
  for (const item of [...removed].sort((a, b) => a.index - b.index)) {
    if (present.has(item.draft.staged_name)) continue;
    next.splice(Math.min(item.index, next.length), 0, item.draft);
    present.add(item.draft.staged_name);
  }
  return next;
}

/** Snapshot of the drafts a bulk removal will take out, for its Undo. */
export function removedDraftSnapshot<T extends { staged_name: string }>(
  drafts: readonly T[],
  names: readonly string[],
): { draft: T; index: number }[] {
  const wanted = new Set(names);
  return drafts.flatMap((draft, index) => (wanted.has(draft.staged_name) ? [{ draft, index }] : []));
}

/**
 * Server 409 bodies for name conflicts, read defensively. Accepts the whole
 * response body (`{detail: {...}}`, as `ApiError.detail` holds it) or its detail.
 */
export function serverNameConflicts(detail: unknown): { cell_name: string; cell_id: number | null; staged_names: string[] }[] {
  if (!detail || typeof detail !== "object") return [];
  const wrapped = (detail as { detail?: unknown }).detail;
  if (wrapped && typeof wrapped === "object" && !("code" in detail)) return serverNameConflicts(wrapped);
  const record = detail as { code?: unknown; conflicts?: unknown };
  if (record.code !== "cell_name_already_exists" || !Array.isArray(record.conflicts)) return [];
  return record.conflicts.flatMap((item) => {
    if (!item || typeof item !== "object") return [];
    const conflict = item as { cell_name?: unknown; cell_id?: unknown; staged_names?: unknown };
    if (typeof conflict.cell_name !== "string") return [];
    return [{
      cell_name: conflict.cell_name,
      cell_id: typeof conflict.cell_id === "number" ? conflict.cell_id : null,
      staged_names: Array.isArray(conflict.staged_names)
        ? conflict.staged_names.filter((name): name is string => typeof name === "string")
        : [],
    }];
  });
}
