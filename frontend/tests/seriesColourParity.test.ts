import assert from "node:assert/strict";
import { readdirSync, readFileSync } from "node:fs";
import test from "node:test";
import { fileURLToPath } from "node:url";

import type { AnalysisSpec, PlotStyle, SeriesStyleRule } from "../src/api.ts";
import { carryColorSlots, effectiveColorSlots } from "../src/features/analyses/editor/plotting/colorSlots.ts";
import { currentPlotStyle } from "../src/features/analyses/editor/plotting/plotStyle.ts";
import {
  lineBaseFor, rateCapabilityBaseFor, slotsWithKeys, timeCapacityBaseFor, type SeriesBaseFor,
} from "../src/features/analyses/editor/plotting/seriesBaseStyle.ts";
import {
  cyclesEditorBaseFor, cyclesEditorDescriptors, timeCapacityEditorBaseFor, timeCapacityEditorDescriptors,
} from "../src/features/analyses/editor/plotting/seriesEditorModel.ts";
import {
  resolveAllSeriesStyles, rowMatchingRules, rowResolvedStyles, type SeriesDescriptor,
} from "../src/features/analyses/editor/plotting/seriesStyling.ts";
import { savedPlotPreviewSignature, plotViewSignature } from "../src/features/analyses/editor/policies/analysisPlotPolicy.ts";
import { familyPlotViewSignature } from "../src/features/analyses/editor/policies/analysisFamilyRetention.ts";
import { loadFamilyRenderers, type FamilyRenderers } from "./support/familyTraceRenderers.ts";
import {
  CASES, TAB, cellEntry, groupEntry, makeResult, makeSpec, render, type CaseOptions, type Family,
} from "./support/seriesColourCases.ts";

type Row = { color: string; opacity: number; width: number; dash: string };

/** What the appearance editor shows for a case: the rows it lists and their resolved style. */
function editorRows(renderers: FamilyRenderers, family: Family, options: CaseOptions) {
  const spec = makeSpec(family, options);
  const style = currentPlotStyle(spec, TAB[family]);
  const result = makeResult(family, options) as any;
  let descriptors: SeriesDescriptor[];
  let baseFor: SeriesBaseFor;
  if (family === "cycles") {
    descriptors = cyclesEditorDescriptors(spec, result, Boolean(spec.presentation.ce_overlay));
    baseFor = cyclesEditorBaseFor(spec, result, style);
  } else if (family === "timeCapacity") {
    result.settings = spec.computation.time_capacity;
    descriptors = timeCapacityEditorDescriptors(spec, result);
    baseFor = timeCapacityEditorBaseFor(spec, result, style);
  } else {
    const editor = renderers.editor[family];
    descriptors = editor.descriptors(result, spec);
    baseFor = editor.baseFor(result, style);
  }
  const resolved = resolveAllSeriesStyles({
    descriptors, baseFor, rules: style.series_rules, overrides: style.series_overrides,
    linkSecondaryColors: style.link_secondary_colors ?? false, secondaryNameMode: style.secondary_name_mode ?? "independent",
  });
  return descriptors.map((descriptor) => ({ descriptor, style: resolved.get(descriptor.key)! }));
}

function drawn(traces: Record<string, any>[]): Map<string, Row[]> {
  const rows = new Map<string, Row[]>();
  for (const trace of traces) {
    if (!trace.line?.color || /band|below minimum/.test(trace.name ?? "")) continue;
    rows.set(trace.name, [...(rows.get(trace.name) ?? []),
      { color: trace.line.color, opacity: trace.opacity, width: trace.line.width, dash: trace.line.dash }]);
  }
  return rows;
}

const colours = (traces: Record<string, any>[]) =>
  new Map([...drawn(traces)].map(([name, rows]) => [name, rows[0].color]));

test("the editor shows the colour, opacity, width and dash the plot draws, in every case", async () => {
  const renderers = await loadFamilyRenderers();
  let compared = 0;
  for (const [name, item] of Object.entries(CASES)) {
    // Compact is the thumbnail's own reduction, and a Cell selected twice shares one key by design.
    if (/compact|alone and in a group/.test(name)) continue;
    const plot = drawn(render(renderers, item));
    for (const { descriptor, style } of editorRows(renderers, item.family, item.options)) {
      const rows = plot.get(style.name);
      if (!rows) continue;
      compared += 1;
      assert.deepEqual(
        { color: style.color, opacity: style.opacity, width: style.lineWidth, dash: style.lineDash },
        rows[0], name + " / " + descriptor.key,
      );
    }
  }
  assert.ok(compared > 250, "compared only " + compared + " rows");
});

const samples = [1, 2, 3];
const layouts: [string, Family, CaseOptions, unknown[]?][] = [
  ["cycles", "cycles", { presentation: { ce_overlay: true } }],
  ["time-capacity preview", "timeCapacity", {}],
  ["time-capacity live", "timeCapacity", {}, [false, true, false]],
  ["derivative", "timeCapacity", { computation: { view: "dqdv" } }],
  ["stacked current", "timeCapacity", { computation: { stacked: true } }],
  ["charge balance", "timeCapacity", { computation: { view: "charge_balance", stacked: true, balance: { unit: "mah", show_voltage: true } } }],
  ["steps", "steps", {}], ["dcir", "dcir", {}], ["chargeability", "chargeability", {}], ["c-rate", "crate", {}],
];

test("hiding any one Cell never recolours the lines that remain", async () => {
  const renderers = await loadFamilyRenderers();
  for (const [name, family, options, args] of layouts) {
    const before = colours(render(renderers, { family, options, args }));
    for (const hidden of samples) {
      const after = colours(render(renderers, { family, options: { ...options, hideCells: [hidden] }, args }));
      assert.ok(after.size > 0, name);
      for (const [line, color] of after) assert.equal(color, before.get(line), name + ": " + line + " after hiding " + hidden);
    }
  }
});

test("hiding a whole replicate group never recolours the rest", async () => {
  const renderers = await loadFamilyRenderers();
  const entries = [groupEntry(7), cellEntry(1), groupEntry(8), cellEntry(2)];
  for (const [name, family, base, args] of layouts) {
    const options = { ...base, entries };
    const before = colours(render(renderers, { family, options, args }));
    for (const [group, members] of [[7, [11, 12]], [8, [13, 14]]] as const) {
      const after = colours(render(renderers, {
        family, options: { ...options, hideGroups: [group], hideCells: [...members] }, args,
      }));
      for (const [line, color] of after) assert.equal(color, before.get(line), name + ": " + line);
    }
  }
});

test("hiding single series, or showing only one, never recolours the rest", async () => {
  const renderers = await loadFamilyRenderers();
  const keys: [Family, (id: number) => string][] = [
    ["cycles", (id) => "cycles:c" + id], ["timeCapacity", (id) => "time_capacity:c" + id],
    ["steps", (id) => "line-" + id], ["dcir", (id) => "line-" + id],
    ["chargeability", (id) => "chargeability-line-" + id], ["crate", (id) => "rate-capability-b" + id + "-charge"],
  ];
  for (const [family, key] of keys) {
    const before = colours(render(renderers, { family, options: {} }));
    for (const hidden of [[1], [2], [1, 2], [2, 3]]) {
      const after = colours(render(renderers, { family, options: { hideSeries: hidden.map(key) } }));
      assert.ok(after.size > 0);
      for (const [line, color] of after) assert.equal(color, before.get(line), family + ": " + line);
    }
  }
});

test("legend order, quantity and axis do not change default colours", async () => {
  const renderers = await loadFamilyRenderers();
  const cyclesBefore = colours(render(renderers, { family: "cycles", options: {} }));
  assert.deepEqual(colours(render(renderers, { family: "cycles", options: { style: { series_order: ["c3", "c1", "c2"] } } })), cyclesBefore);
  const before = colours(render(renderers, { family: "chargeability", options: {} }));
  // Line 1 has no SOC axis: it draws on time and is absent on SOC, and the others must not move.
  const soc = colours(render(renderers, { family: "chargeability", options: { emptyLines: ["line-1"] } }));
  assert.equal(soc.size, 2);
  for (const [line, color] of soc) assert.equal(color, before.get(line));
});

test("in Cycles and Time/Capacity, removing a sample does not recolour the rest", async () => {
  const renderers = await loadFamilyRenderers();
  const entries = [cellEntry(1), groupEntry(7), cellEntry(2)];
  for (const [family, computation] of [
    ["cycles", {}], ["timeCapacity", {}],
    ["timeCapacity", { view: "charge_balance", stacked: true, balance: { unit: "mah", show_voltage: true } }],
  ] as const) {
    const full = makeSpec(family, { entries });
    const before = colours(render(renderers, { family, options: { entries, computation } }));
    for (const removed of [0, 1]) {
      const left = entries.filter((_, index) => index !== removed);
      const next = makeSpec(family, { entries: left });
      carryColorSlots(full, next);
      const after = colours(render(renderers, { family, options: { entries: left, computation, colorSlots: next.color_slots } }));
      for (const [line, color] of after) assert.equal(color, before.get(line), family + ": " + line);
    }
  }
});

test("charge-balance roles never share a palette position, even with gaps in the slots", () => {
  const style = currentPlotStyle(makeSpec("timeCapacity", {
    style: { palette: "custom", palette_colors: Array.from({ length: 40 }, (_, i) => "#0000" + String(i + 10)) },
  }), "time_capacity");
  const baseFor = timeCapacityBaseFor(style, { c1: 0, c9: 6, g2: 3 });
  const seen = ["c1", "c9", "g2"].flatMap((key) => (["primary", "voltage", "current"] as const).map((balanceRole) =>
    baseFor({ key: key + balanceRole, sourceKey: key, kind: "cell", label: "", cellName: null, groupName: null, balanceRole }).color));
  assert.equal(new Set(seen).size, seen.length);
});

test("a CE series starts from its primary's colour, and an orphan has one of its own", () => {
  const spec = makeSpec("cycles", { entries: [cellEntry(1), cellEntry(2)], presentation: { ce_overlay: true } });
  const result = makeResult("cycles", { entries: [cellEntry(1), cellEntry(2), cellEntry(9)] }) as any;
  const baseFor = cyclesEditorBaseFor(spec, result, currentPlotStyle(spec, "cycles"));
  const ce = (id: number): SeriesDescriptor => ({
    key: "y2:coulombic_efficiency:c" + id, sourceKey: "c" + id, kind: "cell", label: "", cellName: null, groupName: null,
    axis: "y2", measure: "coulombic_efficiency",
  });
  const primary = (id: number): SeriesDescriptor => ({ key: "c" + id, kind: "cell", label: "", cellName: null, groupName: null });
  for (const id of [1, 2, 9]) assert.equal(baseFor(ce(id)).color, baseFor(primary(id)).color);
  assert.equal(new Set([1, 2, 9].map((id) => baseFor(ce(id)).color)).size, 3);
});

test("rows without a slot follow the live samples and take none of their colours", () => {
  const slots = { c1: 0, c2: 4 };
  assert.equal(slotsWithKeys(slots, ["c1", "c2"]), slots);
  assert.deepEqual(slotsWithKeys(slots, ["c9", "c1", "g3"]), { c1: 0, c2: 4, c9: 5, g3: 6 });
  assert.deepEqual(slotsWithKeys({}, ["c1", "c2"]), { c1: 0, c2: 1 });
});

test("slots reach the memo and thumbnail signatures but never the saved-plot dirty check", () => {
  const spec = makeSpec("cycles", {}) as AnalysisSpec;
  const moved = { ...spec, color_slots: { c1: 5, c2: 1, c3: 2 } };
  const plot = { id: "p", tab: "cycles", name: "p", modified_at: "now", ...spec } as any;
  assert.notEqual(familyPlotViewSignature(spec), familyPlotViewSignature(moved));
  assert.notEqual(savedPlotPreviewSignature(spec, plot), savedPlotPreviewSignature(moved, plot));
  assert.equal(plotViewSignature(spec), plotViewSignature(moved), "adding a sample must not mark a saved plot edited");
  // Storing the derived map is not a change: nothing may be rebuilt by the first save.
  const stored = { ...spec, color_slots: effectiveColorSlots(spec) };
  assert.equal(familyPlotViewSignature(spec), familyPlotViewSignature(stored));
  assert.equal(savedPlotPreviewSignature(spec, plot), savedPlotPreviewSignature(stored, plot));
});

test("only the shared resolver indexes the palette", () => {
  const root = fileURLToPath(new URL("../src", import.meta.url));
  const callers = readdirSync(root, { recursive: true, encoding: "utf8" })
    .filter((file) => /\.tsx?$/.test(file))
    .filter((file) => /\bpaletteColorAt\(/.test(readFileSync(root + "/" + file, "utf8")))
    .map((file) => file.replaceAll("\\", "/").split("/").pop());
  assert.deepEqual(callers.sort(), ["paletteDraft.ts", "seriesBaseStyle.ts"]);
});

test("C-rate lists exactly the lines each view draws", async () => {
  const renderers = await loadFamilyRenderers();
  for (const rate_capability_view of [
    {}, { y_axis: "asymmetry_ratio" }, { show_charge: false }, { show_discharge: false }, { y_axis: "retention_pct" },
  ]) {
    for (const hideCells of [[], [1]]) {
      const options = { presentation: { rate_capability_view }, hideCells };
      const rows = editorRows(renderers, "crate", options).map(({ style }) => style.name);
      const lines = render(renderers, { family: "crate", options }).map((trace) => trace.name);
      assert.deepEqual(rows, lines, JSON.stringify(options));
      assert.ok(rows.length > 0);
    }
  }
});

test("overrides of the C-rate rows a view does not list survive, and apply when it returns", async () => {
  const renderers = await loadFamilyRenderers();
  const style = { series_overrides: { "rate-capability-cell-1": { color: "#ff00ff" }, "rate-capability-b1-charge": { color: "#00ffff" } } };
  const at = (y_axis: string) => colours(render(renderers, {
    family: "crate", options: { style, presentation: { rate_capability_view: { y_axis } } },
  }));
  assert.equal(at("asymmetry_ratio").get("Cell 1"), "#ff00ff");
  assert.equal(at("capacity_mah").get("Cell 1 — Charge capability"), "#00ffff");
});

const RULE = [{ id: "r", enabled: true, field: "cell_name", operator: "equals", value: "Cell 12", style: { color: "#00ffff" } }] as SeriesStyleRule[];

test("a Time/Capacity group row is named after its group and carries every member", () => {
  const options: CaseOptions = { entries: [groupEntry(7), cellEntry(1)], computation: { stacked: true } };
  const spec = makeSpec("timeCapacity", options);
  const result = { ...(makeResult("timeCapacity", options) as object), settings: spec.computation.time_capacity } as any;
  const rows = timeCapacityEditorDescriptors(spec, result);
  const [voltage, current, cell] = rows;
  assert.equal(voltage.listLabel, "Group 7 (2 Cells)");
  assert.equal(current.listLabel, "Group 7 (2 Cells) Current (mA)");
  assert.deepEqual(voltage.members!.map((line) => line.cellName), ["Cell 11", "Cell 12"]);
  assert.deepEqual(current.members!.map((line) => line.key), [current.key, current.key]);
  // Legend, hover and rule text stay what the plot uses.
  assert.equal(voltage.label, "Cell 11 (Group 7)");
  assert.equal(cell.listLabel, undefined);
  assert.equal(cell.members, undefined);
  const oneHidden = makeSpec("timeCapacity", { ...options, hideCells: [11] });
  const [only] = timeCapacityEditorDescriptors(oneHidden, result);
  assert.equal(only.listLabel, "Group 7 (1 Cell)");
  assert.deepEqual(only.members!.map((line) => line.cellName), ["Cell 12"]);
});

test("every voltage channel of a group gets its own named row", () => {
  const options: CaseOptions = { entries: [groupEntry(7)], computation: { voltage_channels: ["voltage", "working_potential"] } };
  const spec = makeSpec("timeCapacity", options);
  const result = { ...(makeResult("timeCapacity", options) as object), settings: spec.computation.time_capacity } as any;
  const rows = timeCapacityEditorDescriptors(spec, result);
  assert.deepEqual(rows.map((row) => row.listLabel), ["Group 7 (2 Cells) — Cell voltage", "Group 7 (2 Cells) — Working potential"]);
});

test("a rule naming only a later member counts for its group, and the row resolves as mixed", async () => {
  const renderers = await loadFamilyRenderers();
  const options: CaseOptions = { entries: [groupEntry(7), cellEntry(1)], style: { series_rules: RULE } };
  const spec = makeSpec("timeCapacity", options);
  const result = { ...(makeResult("timeCapacity", options) as object), settings: spec.computation.time_capacity } as any;
  const style = currentPlotStyle(spec, "time_capacity");
  const [group, cell] = timeCapacityEditorDescriptors(spec, result);
  assert.equal(rowMatchingRules(group, RULE).length, 1);
  assert.equal(rowMatchingRules(cell, RULE).length, 0);
  const baseFor = timeCapacityEditorBaseFor(spec, result, style);
  const own = resolveAllSeriesStyles({ descriptors: [group], baseFor, rules: RULE }).get(group.key)!;
  const shown = rowResolvedStyles(group, own, baseFor, RULE, undefined).map((item) => item.color);
  const plot = colours(render(renderers, { family: "timeCapacity", options }));
  assert.deepEqual(shown, [plot.get("Cell 11 (Group 7)"), plot.get("Cell 12 (Group 7)")]);
  assert.equal(new Set(shown).size, 2);
  // A direct edit on the row is final for every member.
  const edited = rowResolvedStyles(group, own, baseFor, RULE, { g7: { color: "#123456" } }).map((item) => item.color);
  assert.deepEqual(edited, ["#123456", "#123456"]);
});

test("the simple resolvers prefer custom colours over palette positions", () => {
  const style = { ...currentPlotStyle(makeSpec("steps"), "steps"), custom_colors: { a: "#123456" } } as PlotStyle;
  const row = (key: string): SeriesDescriptor => ({ key, kind: "cell", label: key, cellName: null, groupName: null });
  assert.equal(lineBaseFor(style, ["a", "b"])(row("a")).color, "#123456");
  assert.equal(rateCapabilityBaseFor(style, ["a"])({ ...row("block"), colorKey: "a" }).color, "#123456");
});
