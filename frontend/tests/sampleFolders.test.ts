import assert from "node:assert/strict";
import test from "node:test";

import {
  createSampleFolder,
  deleteSampleFolder,
  folderVisibility,
  moveSampleItem,
  moveSamplesToFolder,
  nextFolderName,
  normalizeSampleFolders,
  pruneSampleFolders,
  renameSampleFolder,
  sampleFolderLayout,
  samplePanelPreview,
  type SamplePanelRow,
  setSampleFolderCollapsed,
  type SampleFolders,
} from "../src/features/analyses/editor/policies/sampleFolders.ts";

const cell = (ref_id: number) => ({ kind: "cell" as const, ref_id });
const group = (ref_id: number) => ({ kind: "replicate_group" as const, ref_id });
const entries = [cell(1), cell(2), group(3), cell(4)];
const ids = (...values: string[]) => {
  let i = 0;
  return () => values[i++] ?? `x${i}`;
};
const top = (value: SampleFolders) => sampleFolderLayout(entries, value).items.map((item) =>
  item.type === "folder" ? `${item.key}[${item.members.map((m) => `${m.kind === "cell" ? "c" : "g"}${m.ref_id}`).join(",")}]` : item.key);

test("without folders the panel is today's flat list in entry order", () => {
  assert.deepEqual(top(undefined as never), ["c1", "c2", "g3", "c4"]);
  assert.deepEqual(normalizeSampleFolders(entries, undefined), { folders: [], order: ["c1", "c2", "g3", "c4"] });
});

test("stale and duplicated keys are ignored, and unplaced samples land at the end", () => {
  const stored: SampleFolders = {
    folders: [
      { id: "a", name: "A", collapsed: false, members: ["c2", "c99", "c2"] },
      { id: "b", name: "B", collapsed: true, members: ["c2", "g3"] },
      { id: "a", name: "dup", collapsed: false, members: [] },
    ],
    order: ["c4", "f:b", "c2", "f:zz", "c4"],
  };
  assert.deepEqual(top(stored), ["c4", "f:b[g3]", "f:a[c2]", "c1"]);
});

test("create puts a new folder first and takes its samples from wherever they were", () => {
  const { value, id } = createSampleFolder(entries, undefined, "  ", ["c4", "c1"], ids("n1"));
  assert.equal(id, "n1");
  assert.equal(value.folders[0].name, "New folder");
  assert.deepEqual(top(value), ["f:n1[c1,c4]", "c2", "g3"], "panel order inside the folder");
  const second = createSampleFolder(entries, value, "", [], ids("n1", "n2"));
  assert.equal(second.id, "n2", "a taken id is not reused");
  assert.equal(nextFolderName(second.value), "New folder 3");
});

test("rename, collapse and delete; deleting returns samples to where the folder was", () => {
  let value = createSampleFolder(entries, { folders: [], order: ["c1", "c2", "g3", "c4"] }, "A", ["c2", "g3"], ids("a")).value;
  value = moveSampleItem(entries, value, "f:a", "c1", "after");
  assert.deepEqual(top(value), ["c1", "f:a[c2,g3]", "c4"]);
  value = renameSampleFolder(entries, value, "a", " NMC ");
  assert.equal(value.folders[0].name, "NMC");
  assert.equal(renameSampleFolder(entries, value, "a", "   ").folders[0].name, "NMC", "a blank name keeps the old one");
  value = setSampleFolderCollapsed(entries, value, "a", true);
  assert.equal(value.folders[0].collapsed, true);
  assert.deepEqual(top(deleteSampleFolder(entries, value, "a")), ["c1", "c2", "g3", "c4"]);
});

test("move to a folder and remove from folder", () => {
  let value = createSampleFolder(entries, undefined, "A", [], ids("a")).value;
  value = moveSamplesToFolder(entries, value, ["c4", "g3", "f:a"], "a");
  assert.deepEqual(top(value), ["f:a[g3,c4]", "c1", "c2"]);
  value = moveSamplesToFolder(entries, value, ["g3"], null);
  assert.deepEqual(top(value), ["f:a[c4]", "g3", "c1", "c2"], "back to the top level, right after its folder");
  assert.deepEqual(moveSamplesToFolder(entries, value, ["c1"], "missing"), value, "an unknown folder changes nothing");
});

test("drag: into a folder, between folders' members, and folders stay at the top level", () => {
  let value = createSampleFolder(entries, undefined, "A", ["c1"], ids("a")).value;
  value = moveSampleItem(entries, value, "c4", "f:a", "into");
  assert.deepEqual(top(value), ["f:a[c1,c4]", "c2", "g3"]);
  value = moveSampleItem(entries, value, "g3", "c1", "before");
  assert.deepEqual(top(value), ["f:a[g3,c1,c4]", "c2"], "a sample dropped on a member joins that folder");
  value = moveSampleItem(entries, value, "c1", "c2", "after");
  assert.deepEqual(top(value), ["f:a[g3,c4]", "c2", "c1"]);
  const b = createSampleFolder(entries, value, "B", [], ids("b")).value;
  assert.deepEqual(top(moveSampleItem(entries, b, "f:b", "c4", "after")), ["f:a[g3,c4]", "f:b[]", "c2", "c1"],
    "a folder dropped on a member goes after that member's folder");
  assert.deepEqual(top(moveSampleItem(entries, b, "f:b", "f:a", "into")), top(b), "folders never nest");
});

test("moves and reorders never touch the selection entries", () => {
  const frozen = structuredClone(entries);
  let value = createSampleFolder(frozen, undefined, "A", ["c4", "c1"], ids("a")).value;
  value = moveSampleItem(frozen, value, "c2", "c1", "before");
  value = moveSamplesToFolder(frozen, value, ["g3"], "a");
  deleteSampleFolder(frozen, value, "a");
  assert.deepEqual(frozen, entries);
});

test("removed samples leave folders and order; empty folders stay", () => {
  const value = createSampleFolder(entries, undefined, "A", ["c1"], ids("a")).value;
  const pruned = pruneSampleFolders(value, ["c1", "c2"])!;
  assert.deepEqual(pruned.folders[0].members, []);
  assert.deepEqual(pruned.order, ["f:a", "g3", "c4"]);
  assert.equal(pruneSampleFolders(undefined, ["c1"]), undefined);
});

test("a folder's eye: visible, hidden or mixed", () => {
  assert.equal(folderVisibility([true, true]), "visible");
  assert.equal(folderVisibility([false, false]), "hidden");
  assert.equal(folderVisibility([true, false]), "mixed");
  assert.equal(folderVisibility([]), "empty");
});

// --- Spec 133 E: the panel wiring and its display-only contract ---------------------------------

import { readFileSync } from "node:fs";
import { savedPlotPreviewSignature } from "../src/features/analyses/editor/policies/analysisPlotPolicy.ts";

const source = (path: string) => readFileSync(new URL(`../src/${path}`, import.meta.url), "utf8");
const editor = source("features/analyses/editor/AnalysisEditor.tsx");
const rows = source("features/analyses/editor/SampleFolderRows.tsx");

test("every folder move returns only a new sample_folders value, never the selection", () => {
  const before = structuredClone(entries);
  let value: SampleFolders = createSampleFolder(entries, undefined, "A", ["c1", "g3"], ids("a")).value;
  value = moveSampleItem(entries, value, "c4", "f:a", "into");
  value = moveSampleItem(entries, value, "f:a", "c2", "after");
  value = moveSamplesToFolder(entries, value, ["c1"], null);
  value = setSampleFolderCollapsed(entries, value, "a", true);
  value = renameSampleFolder(entries, value, "a", "B");
  value = deleteSampleFolder(entries, value, "a");
  assert.deepEqual(entries, before);
  assert.deepEqual(Object.keys(value as object).sort(), ["folders", "order"]);
});

test("folders and their order never change a saved plot's preview signature", () => {
  const spec = {
    selection: { entries: [cell(1), cell(2)], exclusions: [], hidden_replicate_group_ids: [] },
    computation: { cycle_range: { start: 1, end: null } },
    aggregation: { mode: "replicate_mean" },
    presentation: { quantity: "discharge_capacity" },
  } as any;
  const plot = {
    id: "p", tab: "cycles", name: "P", subtitle: "", description: null,
    selection: { entries: [], exclusions: [] },
    computation: structuredClone(spec.computation),
    aggregation: structuredClone(spec.aggregation),
    presentation: structuredClone(spec.presentation),
    created_at: "2026-01-01T00:00:00Z", modified_at: "2026-01-01T00:00:00Z",
  } as any;
  const before = savedPlotPreviewSignature(spec, plot);
  spec.sample_folders = createSampleFolder(spec.selection.entries, undefined, "A", ["c2"], ids("a")).value;
  assert.equal(savedPlotPreviewSignature(spec, plot), before);
});

test("the Cycles compute signature picks named fields, so sample_folders cannot recompute", () => {
  const card = source("features/analyses/editor/families/cycles/CyclePlotCard.tsx");
  const body = card.slice(card.indexOf("export function computeSignature"), card.indexOf("export type UseCyclesResultArgs"));
  assert.match(body, /selection: spec\.selection/);
  assert.doesNotMatch(body, /\.\.\.spec|sample_folders/);
});

test("the editor gives every tab search, selection, bulk actions and folders", () => {
  assert.match(editor, /\r?\n\s+bulkActionsEnabled\r?\n\s+onSetEntriesVisibility=\{setAnalysisEntriesVisibility\}/);
  assert.match(editor, /sampleFolders=\{spec\.sample_folders\}/);
  assert.match(editor, /onSampleFoldersChange=\{changeSampleFolders\}/);
  // Folder edits write sample_folders only.
  const change = editor.slice(editor.indexOf("const changeSampleFolders"), editor.indexOf("const removeAnalysisEntry ="));
  assert.match(change, /s\.sample_folders = next;/);
  assert.doesNotMatch(change, /selection/);
  // Removing samples prunes their keys from folders.
  assert.match(editor, /pruneSampleFolders\(s\.sample_folders, removed\.map\(sampleKey\)\)/);
  // Panel order is the default sort; drag only in panel order, with no search and no selection mode.
  assert.match(editor, /useState<DcirSampleSort>\("panel"\)/);
  assert.match(editor, /const dragEnabled = Boolean\(onSampleFoldersChange\) && sortMode === "panel" && !needle && !selectionMode;/);
});

test("panel rows are drawn lazily and the drag context never remounts them", () => {
  // Rows are passed as functions, so a row off the screen builds nothing.
  assert.equal((editor.match(/\{\(\) => renderEntry\(/g) ?? []).length, 2);
  assert.doesNotMatch(editor, /\{renderEntry\(/);
  // Turning dragging off must not swap DndContext for a fragment (a 500-row remount).
  assert.doesNotMatch(rows, /if \(!enabled\) return <>/);
  assert.match(rows, /sensors=\{enabled \? sensors : undefined\}/);
});

test("compact Samples counts visible entries in panel order without changing folder contents", () => {
  const members = Array.from({ length: 65 }, (_, i) => i + 1);
  const loose = members.map((item): SamplePanelRow<number> => ({ type: "sample", key: `c${item}`, item }));
  const folder = (key: string, items: number[], open: boolean): SamplePanelRow<number> => ({
    type: "folder", key, open, members: items, allMembers: items,
    folder: { id: key, name: key, members: items.map((n) => `c${n}`), collapsed: !open },
  });
  const compact = (rows: SamplePanelRow<number>[]) => samplePanelPreview(rows, false, false);
  assert.deepEqual(compact(loose), { rows: loose.slice(0, 10), more: 55 });
  assert.equal(compact(loose.slice(0, 10)).more, 0);
  assert.deepEqual(compact([]), { rows: [], more: 0 });
  const closed = folder("closed", [1, 2], false);
  const empty = folder("empty", [], true);
  const open = folder("open", members.slice(4, 20).reverse(), true);
  const mixed = [closed, empty, ...loose.slice(2, 4), open, ...loose.slice(20)];
  const preview = compact(mixed);
  assert.equal(preview.more, 53);
  assert.deepEqual(preview.rows.slice(0, 4), mixed.slice(0, 4));
  const last = preview.rows.at(-1);
  assert.ok(last?.type === "folder");
  assert.deepEqual(last.members, [20, 19, 18, 17, 16, 15, 14, 13]);
  assert.equal(last.allMembers.length, 16);
  assert.equal(compact([...loose.slice(0, 10), folder("later", [11], true)]).rows.length, 10);
  assert.equal(compact([closed, ...loose.slice(2, 12)]).more, 0);
  assert.deepEqual(samplePanelPreview(mixed, true, false), { rows: mixed, more: 53 });
  for (const expanded of [true, false]) {
    assert.deepEqual(samplePanelPreview(mixed, expanded, true), { rows: mixed, more: 0 });
  }
});
