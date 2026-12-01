import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

import type { AnalysisSpec } from "../src/api.ts";
import {
  deadGroupCleanup, editedSpec, persistableSpec,
} from "../src/features/analyses/editor/policies/analysisSpecLifecycle.ts";
import { buildStablePersistSpec, captureNormalWorkspace } from "../src/features/analyses/editor/policies/analysisDraftPolicy.ts";
import { specForSavedPlotView } from "../src/features/analyses/editor/policies/analysisPlotPolicy.ts";
import { effectiveColorSlots } from "../src/features/analyses/editor/plotting/colorSlots.ts";
import { cellEntry, groupEntry, makeSpec } from "./support/seriesColourCases.ts";

const entries = [cellEntry(1), groupEntry(7), cellEntry(2)];
const base = (color_slots?: Record<string, number>): AnalysisSpec => makeSpec("cycles", { entries, colorSlots: color_slots });
const remove = (kind: string, id: number) => (spec: AnalysisSpec) => {
  spec.selection.entries = spec.selection.entries.filter((entry) => !(entry.kind === kind && entry.ref_id === id));
};

test("an edit that removes a sample keeps the others' slots, with or without a stored map", () => {
  for (const slots of [undefined, { c1: 0, g7: 1, c2: 2 }]) {
    const spec = base(slots);
    const next = editedSpec(spec, remove("cell", 1));
    assert.deepEqual(next.color_slots, { g7: 1, c2: 2 });
    assert.equal(spec.selection.entries.length, 3, "the current spec is never modified");
  }
});

test("an added sample takes the freed slot, and unrelated edits write nothing", () => {
  const removed = editedSpec(base(), remove("cell", 1));
  const added = editedSpec(removed, (spec) => void spec.selection.entries.push(cellEntry(9)));
  assert.deepEqual(added.color_slots, { g7: 1, c2: 2, c9: 0 });
  const restyled = editedSpec(base(), (spec) => void (spec.presentation.legend = false));
  assert.equal("color_slots" in restyled, false);
});

test("every save stores the complete map the plots already use, in every persist mode", () => {
  const spec = base();
  const plot = { id: "p", tab: "cycles", name: "p", subtitle: "", description: null, created_at: "", modified_at: "",
    selection: spec.selection, computation: spec.computation, aggregation: spec.aggregation, presentation: spec.presentation } as any;
  const modes = [
    buildStablePersistSpec({ current: spec, mode: "stable" }),
    buildStablePersistSpec({ current: spec, mode: "edited_saved", savedPlot: plot }),
    buildStablePersistSpec({ current: spec, mode: "draft_session", normal: captureNormalWorkspace(spec, "cycles") }),
  ];
  for (const mode of modes) assert.deepEqual(persistableSpec(mode).color_slots, { c1: 0, g7: 1, c2: 2 });
  assert.equal("color_slots" in spec, false, "saving does not change the spec on screen");
  const stored = base({ c1: 4, g7: 1, c2: 0 });
  assert.equal(persistableSpec(stored), stored, "a complete map is sent as it is");
});

test("opening a saved plot, a new plot and discarding keep the analysis-wide map", () => {
  const slots = { c1: 4, g7: 1, c2: 0 };
  const spec = base(slots);
  const plot = { id: "p", tab: "cycles", selection: { entries: [] }, computation: {}, aggregation: {}, presentation: {} } as any;
  assert.deepEqual(specForSavedPlotView(spec, plot).color_slots, slots);
  const normal = captureNormalWorkspace(spec, "cycles");
  assert.deepEqual(buildStablePersistSpec({ current: spec, mode: "draft_session", normal }).color_slots, slots);
  const fresh = editedSpec(spec, (next) => {
    next.selection = { entries: next.selection.entries, exclusions: [], hidden_replicate_group_ids: [] };
    next.presentation = {} as AnalysisSpec["presentation"];
  });
  assert.deepEqual(fresh.color_slots, slots);
});

test("a group deleted elsewhere is found and removed without recolouring the rest", () => {
  const spec = base();
  spec.selection.hidden_replicate_group_ids = [7];
  spec.selection.exclusions = [
    { cell_id: 11, entry_kind: "replicate_group", entry_ref_id: 7 }, { cell_id: 1, entry_kind: "cell", entry_ref_id: 1 },
  ];
  spec.saved_plots = [{ id: "p", selection: {
    entries: [], exclusions: structuredClone(spec.selection.exclusions), hidden_replicate_group_ids: [7],
  } }] as any;
  assert.equal(deadGroupCleanup(spec, new Set([7]), null), null, "nothing is missing");
  assert.equal(deadGroupCleanup(spec, new Set([7]), base()), null, "whatever the server holds");
  for (const server of [null, base()]) {
    const { apply, dirty } = deadGroupCleanup(spec, new Set([8]), server)!;
    assert.equal(dirty, true, "the removal still has to be saved");
    const next = apply(spec);
    assert.deepEqual(next.selection.entries, [cellEntry(1), cellEntry(2)]);
    assert.deepEqual(next.color_slots, { c1: 0, c2: 2 });
    assert.deepEqual(next.selection.hidden_replicate_group_ids, []);
    assert.deepEqual(next.selection.exclusions.map((item) => item.cell_id), [1]);
    assert.deepEqual(next.saved_plots![0].selection.exclusions.map((item) => item.cell_id), [1]);
    assert.deepEqual(next.saved_plots![0].selection.hidden_replicate_group_ids, []);
  }
});

test("when the server already dropped the group, the editor shows exactly what a reload would", () => {
  for (const stored of [undefined, { c1: 5, g7: 1, c2: 3 }]) {
    const server = makeSpec("cycles", { entries: [cellEntry(1), cellEntry(2)], colorSlots: stored });
    const { apply, dirty } = deadGroupCleanup(base(), new Set(), server)!;
    assert.equal(dirty, false);
    const spec = apply(base());
    assert.deepEqual(effectiveColorSlots(spec), effectiveColorSlots(server));
    assert.deepEqual(spec.selection, server.selection);
  }
});

test("the editor has no other way to change or store membership", () => {
  const source = readFileSync(new URL("../src/features/analyses/editor/AnalysisEditor.tsx", import.meta.url), "utf8");
  assert.match(source, /setSpec\(\(s\) => \{\s*if \(!s\) return s;[\s\S]{0,220}?return editedSpec\(s, fn\);/);
  assert.match(source, /spec: persistableSpec\(persistSpec\),/);
  assert.match(source, new RegExp([
    "const cleanup = deadGroupCleanup\\(\\s*spec,\\s*new Set\\(groupsQuery\\.data\\.map\\(\\(group\\) => group\\.id\\)\\),",
    "\\s*analysis\\.data \\? normalizeSpec\\(analysis\\.data\\.spec\\) : null,\\s*\\);\\s*if \\(!cleanup\\) return;",
    "\\s*setSpec\\(\\(current\\) => \\(current \\? cleanup\\.apply\\(current\\) : current\\)\\);",
    "\\s*setDirty\\(cleanup\\.dirty\\);\\s*if \\(!cleanup\\.dirty\\) setSaveStatus\\(\"saved\"\\);",
  ].join("")));
  // One PUT of a spec, and it is the one above.
  assert.equal((source.match(/put<AnalysisFull>\(/g) ?? []).length, 2, "filing and persistAnalysisSpec");
  assert.equal((source.match(/\bspec: persist/g) ?? []).length, 1);
  // Entries change only inside update(), which is editedSpec.
  const writes = source.match(/\b(\w+)\.selection\.entries(?:\.push\(| = )/g) ?? [];
  assert.ok(writes.length >= 2);
  for (const write of writes) assert.match(write, /^s\./, write);
});
