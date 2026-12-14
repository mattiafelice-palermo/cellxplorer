/**
 * Folders in the Analysis samples panel (Spec 133 Part E). Display only.
 *
 * `spec.sample_folders` organises one analysis's sample list. It lives beside `color_slots`,
 * outside `selection` (part of every scientific cache identity), so creating, moving or reordering
 * never changes `selection.entries`, results, caches or colours. Sample keys are the `c<id>` /
 * `g<id>` keys of `colorSlots.ts`; a folder's key in `order` is `f:<id>`. `order` is the top
 * level's display order and each folder lists its members in order. One level only.
 *
 * Every operation takes the stored value (possibly missing or stale) and the live entries and
 * returns a clean value: keys of samples no longer in the analysis are dropped, each sample sits
 * in at most one place, and samples placed nowhere land at the end of the top level.
 *
 * Pure by design: no React, no network.
 */
import type { SelectionEntry } from "../../../../api";
import { sampleSlotKey } from "../plotting/colorSlots.ts";

export type SampleFolder = { id: string; name: string; collapsed: boolean; members: string[] };
export type SampleFolders = { folders: SampleFolder[]; order: string[] };
type Entry = Pick<SelectionEntry, "kind" | "ref_id">;

export const sampleKey = sampleSlotKey;
export const folderKey = (id: string) => `f:${id}`;
export const isFolderKey = (key: string) => key.startsWith("f:");
export const folderIdOf = (key: string) => key.slice(2);

export type SampleLayoutItem<E extends Entry = SelectionEntry> =
  | { type: "folder"; key: string; folder: SampleFolder; members: E[] }
  | { type: "sample"; key: string; entry: E };

export type SampleLayout<E extends Entry = SelectionEntry> = {
  items: SampleLayoutItem<E>[];
  /** The folder id of each sample in a folder. */
  folderOf: Map<string, string>;
};

function storedFolders(value: SampleFolders | null | undefined): SampleFolder[] {
  if (!value || typeof value !== "object" || !Array.isArray(value.folders)) return [];
  const seen = new Set<string>();
  const folders: SampleFolder[] = [];
  for (const folder of value.folders) {
    if (!folder || typeof folder.id !== "string" || !folder.id || seen.has(folder.id)) continue;
    seen.add(folder.id);
    folders.push({
      id: folder.id,
      name: typeof folder.name === "string" ? folder.name : "",
      collapsed: Boolean(folder.collapsed),
      members: Array.isArray(folder.members) ? folder.members.filter((key) => typeof key === "string") : [],
    });
  }
  return folders;
}

/** The panel's top level, in display order, with each folder's live members. */
export function sampleFolderLayout<E extends Entry>(
  entries: readonly E[],
  value: SampleFolders | null | undefined,
): SampleLayout<E> {
  const live = new Map<string, E>();
  for (const entry of entries) {
    const key = sampleKey(entry);
    if (!live.has(key)) live.set(key, entry);
  }
  const folders = storedFolders(value);
  const folderById = new Map(folders.map((folder) => [folder.id, folder]));
  const folderOf = new Map<string, string>();
  const membersById = new Map<string, E[]>();
  for (const folder of folders) {
    const members: E[] = [];
    for (const key of folder.members) {
      const entry = live.get(key);
      if (!entry || folderOf.has(key)) continue;
      folderOf.set(key, folder.id);
      members.push(entry);
    }
    membersById.set(folder.id, members);
  }
  const items: SampleLayoutItem<E>[] = [];
  const placed = new Set<string>();
  const placeFolder = (id: string) => {
    const folder = folderById.get(id);
    const key = folderKey(id);
    if (!folder || placed.has(key)) return;
    placed.add(key);
    items.push({ type: "folder", key, folder, members: membersById.get(id) ?? [] });
  };
  const placeSample = (key: string) => {
    const entry = live.get(key);
    if (!entry || placed.has(key) || folderOf.has(key)) return;
    placed.add(key);
    items.push({ type: "sample", key, entry });
  };
  const order = value && Array.isArray(value.order) ? value.order : [];
  for (const key of order) {
    if (typeof key !== "string") continue;
    if (isFolderKey(key)) placeFolder(folderIdOf(key));
    else placeSample(key);
  }
  for (const folder of folders) placeFolder(folder.id);
  for (const key of live.keys()) placeSample(key);
  return { items, folderOf };
}

/** The clean stored form of a layout. */
function fromLayout(layout: SampleLayout<Entry>): SampleFolders {
  return {
    folders: layout.items.flatMap((item) =>
      item.type === "folder" ? [{ ...item.folder, members: item.members.map(sampleKey) }] : []),
    order: layout.items.map((item) => item.key),
  };
}

export function normalizeSampleFolders(entries: readonly Entry[], value: SampleFolders | null | undefined): SampleFolders {
  return fromLayout(sampleFolderLayout(entries, value));
}

/** "New folder", or "New folder 2", … : a name no folder has yet. */
export function nextFolderName(value: SampleFolders | null | undefined, base = "New folder"): string {
  const names = new Set(storedFolders(value).map((folder) => folder.name.trim().toLocaleLowerCase()));
  if (!names.has(base.toLocaleLowerCase())) return base;
  for (let n = 2; ; n += 1) if (!names.has(`${base} ${n}`.toLocaleLowerCase())) return `${base} ${n}`;
}

function newFolderId(value: SampleFolders | null | undefined, makeId: () => string): string {
  const taken = new Set(storedFolders(value).map((folder) => folder.id));
  for (let attempt = 0; attempt < 100; attempt += 1) {
    const id = makeId();
    if (id && !taken.has(id)) return id;
  }
  let n = taken.size + 1;
  while (taken.has(`folder${n}`)) n += 1;
  return `folder${n}`;
}

export const randomFolderId = () => Math.random().toString(36).slice(2, 10);

/** A new folder at the top of the panel, holding `keys` (taken from wherever they were). */
export function createSampleFolder(
  entries: readonly Entry[],
  value: SampleFolders | null | undefined,
  name: string,
  keys: readonly string[] = [],
  makeId: () => string = randomFolderId,
): { value: SampleFolders; id: string } {
  const id = newFolderId(value, makeId);
  const clean = normalizeSampleFolders(entries, value);
  const created: SampleFolders = {
    folders: [{ id, name: name.trim() || nextFolderName(value), collapsed: false, members: [] }, ...clean.folders],
    order: [folderKey(id), ...clean.order],
  };
  return { value: moveSamplesToFolder(entries, created, keys, id), id };
}

export function renameSampleFolder(
  entries: readonly Entry[],
  value: SampleFolders | null | undefined,
  id: string,
  name: string,
): SampleFolders {
  const clean = normalizeSampleFolders(entries, value);
  const trimmed = name.trim();
  if (!trimmed) return clean;
  return { ...clean, folders: clean.folders.map((folder) => (folder.id === id ? { ...folder, name: trimmed } : folder)) };
}

export function setSampleFolderCollapsed(
  entries: readonly Entry[],
  value: SampleFolders | null | undefined,
  id: string,
  collapsed: boolean,
): SampleFolders {
  const clean = normalizeSampleFolders(entries, value);
  return { ...clean, folders: clean.folders.map((folder) => (folder.id === id ? { ...folder, collapsed } : folder)) };
}

/** Delete a folder: its samples return to the top level where the folder was. */
export function deleteSampleFolder(
  entries: readonly Entry[],
  value: SampleFolders | null | undefined,
  id: string,
): SampleFolders {
  const clean = normalizeSampleFolders(entries, value);
  const folder = clean.folders.find((candidate) => candidate.id === id);
  if (!folder) return clean;
  return {
    folders: clean.folders.filter((candidate) => candidate.id !== id),
    order: clean.order.flatMap((key) => (key === folderKey(id) ? folder.members : [key])),
  };
}

/**
 * Move samples into a folder (appended, in panel order), or with `folderId` null back to the top
 * level, right after the folder each came from. Keys of folders are ignored.
 */
export function moveSamplesToFolder(
  entries: readonly Entry[],
  value: SampleFolders | null | undefined,
  keys: readonly string[],
  folderId: string | null,
): SampleFolders {
  const clean = normalizeSampleFolders(entries, value);
  const moving = new Set(keys.filter((key) => !isFolderKey(key)));
  if (moving.size === 0) return clean;
  if (folderId !== null && !clean.folders.some((folder) => folder.id === folderId)) return clean;
  // Panel order of the moving samples, so a multi-selection keeps its order.
  const panelOrder = clean.order.flatMap((key) =>
    isFolderKey(key) ? clean.folders.find((folder) => folderKey(folder.id) === key)?.members ?? [] : [key]);
  const ordered = panelOrder.filter((key) => moving.has(key));
  if (ordered.length === 0) return clean;
  if (folderId !== null) {
    return {
      folders: clean.folders.map((folder) => {
        const kept = folder.members.filter((key) => !moving.has(key));
        return folder.id === folderId ? { ...folder, members: [...kept, ...ordered] } : { ...folder, members: kept };
      }),
      order: clean.order.filter((key) => !moving.has(key)),
    };
  }
  const leaving = new Map<string, string[]>();
  for (const folder of clean.folders) {
    const out = folder.members.filter((key) => moving.has(key));
    if (out.length) leaving.set(folderKey(folder.id), out);
  }
  return {
    folders: clean.folders.map((folder) => ({ ...folder, members: folder.members.filter((key) => !moving.has(key)) })),
    order: clean.order.flatMap((key) => (leaving.has(key) ? [key, ...leaving.get(key)!] : [key])),
  };
}

export type SampleDropPlacement = "before" | "after" | "into";

/**
 * Drag `activeKey` onto `overKey`. A sample dropped `into` a folder joins it at the end; otherwise
 * it goes before or after `overKey`, in the container `overKey` is in. A folder only moves within
 * the top level: dropped on a folder's member, it goes before or after that folder.
 */
export function moveSampleItem(
  entries: readonly Entry[],
  value: SampleFolders | null | undefined,
  activeKey: string,
  overKey: string,
  placement: SampleDropPlacement,
): SampleFolders {
  const clean = normalizeSampleFolders(entries, value);
  if (activeKey === overKey) return clean;
  const containerOf = (key: string) => clean.folders.find((folder) => folder.members.includes(key))?.id ?? null;
  const known = (key: string) => clean.order.includes(key) || containerOf(key) !== null;
  if (!known(activeKey) || !known(overKey)) return clean;
  const insert = (list: string[], key: string, anchor: string, after: boolean) => {
    const without = list.filter((candidate) => candidate !== key);
    const at = without.indexOf(anchor);
    if (at < 0) return [...without, key];
    without.splice(after ? at + 1 : at, 0, key);
    return without;
  };
  if (isFolderKey(activeKey)) {
    const overFolder = containerOf(overKey);
    const anchor = overFolder !== null ? folderKey(overFolder) : overKey;
    if (anchor === activeKey) return clean;
    return { ...clean, order: insert(clean.order, activeKey, anchor, placement === "after") };
  }
  if (placement === "into" && isFolderKey(overKey)) {
    return moveSamplesToFolder(entries, clean, [activeKey], folderIdOf(overKey));
  }
  const target = containerOf(overKey);
  const removed: SampleFolders = {
    folders: clean.folders.map((folder) => ({ ...folder, members: folder.members.filter((key) => key !== activeKey) })),
    order: clean.order.filter((key) => key !== activeKey),
  };
  const after = placement !== "before";
  if (target === null) return { ...removed, order: insert(removed.order, activeKey, overKey, after) };
  return {
    ...removed,
    folders: removed.folders.map((folder) =>
      folder.id === target ? { ...folder, members: insert(folder.members, activeKey, overKey, after) } : folder),
  };
}

/** Remove samples from folders and order (they left the analysis). Empty folders stay. */
export function pruneSampleFolders(
  value: SampleFolders | null | undefined,
  removedKeys: readonly string[],
): SampleFolders | undefined {
  if (!value) return value ?? undefined;
  const removed = new Set(removedKeys);
  return {
    folders: storedFolders(value).map((folder) => ({ ...folder, members: folder.members.filter((key) => !removed.has(key)) })),
    order: (Array.isArray(value.order) ? value.order : []).filter((key) => !removed.has(key)),
  };
}

export type FolderVisibility = "visible" | "hidden" | "mixed" | "empty";

/** A folder's eye: every member shown, every member hidden, or some of each. */
export function folderVisibility(memberVisible: readonly boolean[]): FolderVisibility {
  if (memberVisible.length === 0) return "empty";
  const shown = memberVisible.filter(Boolean).length;
  return shown === memberVisible.length ? "visible" : shown === 0 ? "hidden" : "mixed";
}

/** A folder's eye shows everything unless every member is already shown. */
export function folderEyeShows(state: FolderVisibility): boolean {
  return state !== "visible";
}

export const COMPACT_SAMPLE_COUNT = 10;

/** One analysis sample (including a whole replicate) or a folder in display order. */
export type SamplePanelRow<T> =
  | { type: "sample"; key: string; item: T }
  | {
      type: "folder";
      key: string;
      folder: SampleFolder;
      allMembers: T[];
      members: T[];
      open: boolean;
    };

/** Apply the limit after sorting. Folder headers never consume a sample slot.
 * Keep the full folder for its eye and count, even when only part of it fits. */
export function samplePanelPreview<T>(
  rows: SamplePanelRow<T>[],
  expanded: boolean,
  showMatchesOrSelection: boolean,
) {
  if (showMatchesOrSelection) return { rows, more: 0 };
  let count = 0;
  let preview: SamplePanelRow<T>[] | undefined;
  for (const [index, row] of rows.entries()) {
    const slots = COMPACT_SAMPLE_COUNT - count;
    count += row.type === "sample" ? 1 : row.open ? row.members.length : 0;
    if (!expanded && !preview && count > COMPACT_SAMPLE_COUNT) {
      preview = rows.slice(0, index);
      if (slots > 0 && row.type === "folder") {
        preview.push({ ...row, members: row.members.slice(0, slots) });
      }
    }
  }
  return { rows: preview ?? rows, more: Math.max(0, count - COMPACT_SAMPLE_COUNT) };
}
