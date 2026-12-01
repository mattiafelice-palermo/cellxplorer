import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { fileURLToPath } from "node:url";

import type { AnalysisSpec, PlotStyle, SeriesStyleRule } from "../src/api.ts";
import { cycleViewSignature } from "../src/features/analyses/editor/families/cycles/cycleViewSignature.ts";
import { timeCapacityRenderSpec, timeCapacityViewSignature } from "../src/features/analyses/editor/families/time-capacity/timeCapacityRenderSpec.ts";
import { defaultCycleShadingConfig } from "../src/features/analyses/editor/plotting/cycleShading.ts";
import { currentPlotStyle } from "../src/features/analyses/editor/plotting/plotStyle.ts";
import { timeCapacityEditorBaseFor, timeCapacityEditorDescriptors } from "../src/features/analyses/editor/plotting/seriesEditorModel.ts";
import type { SeriesBaseFor } from "../src/features/analyses/editor/plotting/seriesBaseStyle.ts";
import {
  editorRowStyles, fieldState, numberFieldState, resolveAllSeriesStyles, selectedRowsStyle,
  type ResolvedSeriesStyle, type SeriesDescriptor,
} from "../src/features/analyses/editor/plotting/seriesStyling.ts";
import { loadFamilyRenderers } from "./support/familyTraceRenderers.ts";
import { TAB, cellEntry, groupEntry, makeResult, makeSpec, render, type CaseOptions, type Family } from "./support/seriesColourCases.ts";

const source = (path: string) => readFileSync(new URL("../src/features/analyses/editor/" + path, import.meta.url), "utf8");

type Handed = { descriptors: SeriesDescriptor[]; baseFor: SeriesBaseFor };

/** Server-render the real style panel and return what it passes to Series appearance. */
let panel: Promise<(props: Record<string, unknown>) => Handed> | undefined;
function loadPanel() {
  panel ??= (async () => {
    const { createServer } = await import("vite");
    const stubs: Record<string, string> = {
      "virtual:wiring-plotly": "export default {};",
      "virtual:wiring-modal": "export const SeriesStyleModal=(props)=>{globalThis.__handed=props;return null;}; export const ALL_SERIES_KEY='x';",
    };
    const server = await createServer({
      root: fileURLToPath(new URL("../", import.meta.url)),
      configFile: false, logLevel: "error", appType: "custom",
      plugins: [{
        name: "wiring-stubs", enforce: "pre" as const,
        resolveId(id: string) {
          const path = id.replaceAll("\\", "/");
          if (path === "plotly.js-dist-min" || path.endsWith("/components/Plot")) return "virtual:wiring-plotly";
          return path.endsWith("/SeriesStyleModal") ? "virtual:wiring-modal" : undefined;
        },
        load: (id: string) => stubs[id],
      }],
      optimizeDeps: { noDiscovery: true, include: [] },
      ssr: { noExternal: ["plotly.js-dist-min"] },
      server: { middlewareMode: true, hmr: false, watch: null, ws: false },
    });
    try {
      const { PlotStylePanel } = await server.ssrLoadModule("/src/features/analyses/editor/plotting/PlotStylePanel.tsx");
      const React = (await import("react")).default;
      const { renderToString } = await import("react-dom/server");
      const { MantineProvider } = await import("@mantine/core");
      const { QueryClient, QueryClientProvider } = await import("@tanstack/react-query");
      return (props: Record<string, unknown>) => {
        (globalThis as any).__handed = undefined;
        renderToString(React.createElement(QueryClientProvider, { client: new QueryClient() },
          React.createElement(MantineProvider, null,
            React.createElement(PlotStylePanel as any, { opened: true, update() {}, onToggle() {}, buildSeriesPreview: () => ({ data: [], layout: {} }), ...props }))));
        return (globalThis as any).__handed as Handed;
      };
    } finally {
      await server.close();
    }
  })();
  return panel;
}

const drawnColour = (traces: Record<string, any>[], name: string) => traces.find((trace) => trace.name === name)?.line.color;

test("the style panel hands Series appearance the colours Cycles and Time/Capacity draw", async () => {
  const [show, renderers] = await Promise.all([loadPanel(), loadFamilyRenderers()]);
  for (const family of ["cycles", "timeCapacity"] as Family[]) {
    for (const hideCells of [[], [1]]) {
      const options: CaseOptions = { entries: [cellEntry(1), groupEntry(7), cellEntry(2)], hideCells, presentation: { ce_overlay: true } };
      const spec = makeSpec(family, options);
      const result = { ...(makeResult(family, options) as object), ...(family === "timeCapacity" ? { settings: spec.computation.time_capacity } : {}) };
      const { descriptors, baseFor } = show({ spec, result, axisScope: TAB[family], ceOverlayActive: true });
      const traces = render(renderers, { family, options });
      assert.ok(descriptors.length >= 2);
      for (const descriptor of descriptors) {
        const base = baseFor(descriptor);
        const trace = traces.find((item) => item.name === descriptor.label)!;
        assert.deepEqual([base.color, base.opacity, base.lineWidth], [trace.line.color, trace.opacity, trace.line.width], descriptor.key);
      }
      assert.equal(descriptors.some((descriptor) => descriptor.key === "c1"), hideCells.length === 0, "hidden samples are not listed");
    }
  }
});

test("the style panel uses the resolver a simple tab supplies", async () => {
  const show = await loadPanel();
  const row: SeriesDescriptor = { key: "steps-a", kind: "cell", label: "a", cellName: "a", groupName: null };
  const spec = makeSpec("steps", {});
  const seen: PlotStyle[] = [];
  const { descriptors, baseFor } = show({
    spec, result: undefined, axisScope: "steps", seriesDescriptors: [row],
    seriesBaseFor: (style: PlotStyle) => { seen.push(style); return () => ({ color: "#123456" }); },
  });
  assert.deepEqual(descriptors, [row]);
  assert.equal(baseFor(row).color, "#123456");
  assert.deepEqual(seen[0], currentPlotStyle(spec, "steps"));
});

test("each simple tab hands the panel the resolver its own traces use", async () => {
  const renderers = await loadFamilyRenderers();
  for (const [file, family, builder] of [
    ["steps/StepsPlotCard", "steps", "stepsEditorBaseFor"], ["dcir/DcirPlotCard", "dcir", "dcirEditorBaseFor"],
    ["chargeability/ChargeabilityPlotCard", "chargeability", "chargeabilityEditorBaseFor"],
    ["rate-capability/RateCapabilityPlotCard", "crate", "rateCapabilityEditorBaseFor"],
  ] as const) {
    const code = source("families/" + file + ".tsx");
    assert.match(code, new RegExp("const seriesBaseFor = useMemo\\(\\(\\) => " + builder + "\\((?:result\\.)?data\\), \\[(?:result\\.)?data\\]\\);"), file);
    assert.match(code, /seriesBaseFor=\{seriesBaseFor\}/, file);
    const options: CaseOptions = { hideCells: [1] };
    const spec = makeSpec(family, options);
    const result = makeResult(family, options);
    const baseFor = renderers.editor[family].baseFor(result, currentPlotStyle(spec, TAB[family]));
    const traces = render(renderers, { family, options });
    for (const row of renderers.editor[family].descriptors(result, spec)) {
      assert.equal(baseFor(row).color, drawnColour(traces, row.label), family + " " + row.key);
    }
    assert.equal(typeof renderers.editor[family].baseFor(undefined, currentPlotStyle(spec, TAB[family])), "function", "no result yet");
  }
});

test("Chargeability lists the matches its axes can draw, including single hidden lines", async () => {
  const { editor } = await loadFamilyRenderers();
  const options: CaseOptions = { emptyLines: ["line-1"], hideSeries: ["chargeability-line-2"] };
  const spec = makeSpec("chargeability", options);
  const keys = editor.chargeability.descriptors(makeResult("chargeability", options), spec).map((row) => row.key);
  assert.deepEqual(keys, ["chargeability-line-2", "chargeability-line-3"]);
});

test("every plot rebuilds when a slot moves, and only then", () => {
  const spec = makeSpec("cycles", {});
  const same = { ...spec, color_slots: { c1: 0, c2: 1, c3: 2 } } as AnalysisSpec;
  const moved = { ...spec, color_slots: { c1: 5, c2: 1, c3: 2 } } as AnalysisSpec;
  const config = spec.computation.time_capacity;
  for (const signature of [cycleViewSignature, (item: AnalysisSpec) => timeCapacityViewSignature(item, config)]) {
    assert.equal(signature(spec), signature(same), "storing the derived map rebuilds nothing");
    assert.notEqual(signature(spec), signature(moved));
  }
  assert.match(source("families/cycles/CyclePlotCard.tsx"), /const viewSignature = useMemo\(\s*\(\) => cycleViewSignature\(spec\),\s*\[spec\],/);
  assert.match(source("families/time-capacity/TimeCapacityPlotCard.tsx"),
    /const viewSignature = useMemo\(\s*\(\) =>\s*timeCapacityViewSignature\(renderSpec, renderCfg\),\s*\[renderSpec\],?\s*\);/);
});

test("a retained Time/Capacity result is drawn with the live membership, slots and visibility", () => {
  const old = makeSpec("timeCapacity", { entries: [cellEntry(1), cellEntry(2)], computation: { cycle_end: 5 } });
  const live = makeSpec("timeCapacity", {
    entries: [cellEntry(2)], colorSlots: { c2: 1 }, hideSeries: ["time_capacity:c2"], computation: { cycle_end: 9 },
  });
  assert.equal(timeCapacityRenderSpec(live, live), live, "a live result is drawn with the live spec itself");
  const spec = timeCapacityRenderSpec(old, live);
  assert.deepEqual(spec.color_slots, { c2: 1 });
  assert.equal(spec.selection, live.selection);
  assert.deepEqual(spec.presentation.hidden_series_ids, ["time_capacity:c2"]);
  assert.equal(spec.computation, old.computation, "the figure still answers the request it was made for");
  assert.deepEqual(timeCapacityRenderSpec({ ...old, color_slots: { c1: 0 } }, makeSpec("timeCapacity", {})).color_slots, undefined);
  assert.match(source("families/time-capacity/TimeCapacityPlotCard.tsx"), /const renderSpec = timeCapacityRenderSpec\(renderSpecBase, spec\);/);
});

test("Shades and Cycle shading start from the sample's own colour, whatever is hidden", async () => {
  const renderers = await loadFamilyRenderers();
  const strokes = (options: CaseOptions, cell: string) => [...new Set(
    render(renderers, { family: "timeCapacity", options }).filter((trace) => trace.cellxplorer_analysis_sample?.cell_id === Number(cell))
      .flatMap((trace) => [trace.line?.color, ...(Array.isArray(trace.marker?.color) ? trace.marker.color : [])]).filter(Boolean),
  )].sort();
  const shades = { series_overrides: { c2: { shades: { enabled: true, quantity: "voltage", scale: {
    palette: "series", emphasis: "linear", low_color: "#000000", high_color: "#ffffff", low_opacity: 1, high_opacity: 1, mode: "continuous", interval: 1, range: [3, 4],
  } } } } } as unknown as Partial<PlotStyle>;
  const shading = { cycle_shading: { defaults: { ...defaultCycleShadingConfig(10), enabled: true, range_confirmed: true, cycle_start: 1, cycle_end: 10 }, overrides: {} } } as unknown as Partial<PlotStyle>;
  for (const [style, computation] of [[shades, {}], [shading, { x_axis: "capacity_mah", display_mode: "overlap_reset" }]] as const) {
    const before = strokes({ style, computation }, "2");
    assert.ok(before.length > 0);
    assert.deepEqual(strokes({ style, computation, hideCells: [1] }, "2"), before);
    const recoloured = strokes({ style: { ...style, palette: "custom", palette_colors: ["#111111", "#22cc88", "#333333"] }, computation }, "2");
    assert.notDeepEqual(recoloured, before, "the base colour really drives the result");
  }
});

const line = (over: Partial<ResolvedSeriesStyle> = {}): ResolvedSeriesStyle => ({
  name: "n", color: "#111111", lineWidth: 2.5, lineDash: "solid", lineShape: "linear", markerMode: "none",
  markerSymbol: "circle", markerSize: 5, markerOpen: false, opacity: 1, showInLegend: true, hidden: false, ...over,
});

test("every field of a row summarises all the lines behind it", () => {
  const changes: Partial<ResolvedSeriesStyle> = {
    color: "#ff00ff", lineWidth: 6, lineDash: "dot", lineShape: "hv", markerMode: "points",
    markerSymbol: "square", markerSize: 9, markerOpen: true, opacity: 0.3, showInLegend: false,
  };
  const summary = (...styles: ResolvedSeriesStyle[]) => selectedRowsStyle(new Map([["a", styles]]), ["a"]);
  const same = summary(line(), line());
  for (const key of Object.keys(changes) as (keyof typeof same)[]) {
    assert.equal(same[key].mixed, false, key);
    const mixed = summary(line(), line({ [key]: changes[key] }));
    assert.equal(mixed[key].mixed, true, key);
    for (const other of Object.keys(changes) as (keyof typeof same)[]) if (other !== key) assert.equal(mixed[other].mixed, false);
  }
  assert.deepEqual(fieldState({ value: 0.3, mixed: false }, "", 1), { value: 0.3, placeholder: undefined });
  assert.deepEqual(fieldState({ value: undefined, mixed: true }, "", 1), { value: "", placeholder: "Mixed" });
  assert.deepEqual(fieldState({ value: undefined, mixed: false }, "", 1), { value: 1, placeholder: undefined });
});

test("a mixed number field steps from the first line, never from the minimum", () => {
  const rows = new Map([["a", [line({ opacity: 0.8, lineWidth: 4, markerSize: 7 }), line({ opacity: 0.3, lineWidth: 6, markerSize: 9 })]]]);
  const { opacity, lineWidth, markerSize } = selectedRowsStyle(rows, ["a"]);
  assert.deepEqual(numberFieldState(opacity, 1), { value: "", placeholder: "Mixed", startValue: 0.8 });
  assert.deepEqual(numberFieldState(lineWidth, 2.5), { value: "", placeholder: "Mixed", startValue: 4 });
  assert.deepEqual(numberFieldState(markerSize, 5), { value: "", placeholder: "Mixed", startValue: 7 });
  assert.deepEqual(numberFieldState(selectedRowsStyle(rows, []).opacity, 1), { value: 1, placeholder: undefined, startValue: 1 });
  const code = source("plotting/SeriesStyleModal.tsx");
  for (const field of ["opacity", "lineWidth", "markerSize"]) {
    assert.equal(code.split("numberFieldState(bulkResolved." + field + ", ").length - 1, 2, field + ": both forms");
  }
});

test("the form summarises every member of a group row, as the plot draws them", async () => {
  const rule = { color: "#ff00ff", line_dash: "dot", line_width: 6, opacity: 0.3 };
  const rules = [{ id: "r", enabled: true, field: "cell_name", operator: "equals", value: "Cell 12", style: rule }] as SeriesStyleRule[];
  const options: CaseOptions = { entries: [groupEntry(7), cellEntry(1)], style: { series_rules: rules } };
  const spec = makeSpec("timeCapacity", options);
  const result = { ...(makeResult("timeCapacity", options) as object), settings: spec.computation.time_capacity } as any;
  const descriptors = timeCapacityEditorDescriptors(spec, result);
  const baseFor = timeCapacityEditorBaseFor(spec, result, currentPlotStyle(spec, "time_capacity"));
  const resolved = resolveAllSeriesStyles({ descriptors, baseFor, rules });
  const rows = editorRowStyles(descriptors, resolved, baseFor, rules, undefined);
  const group = selectedRowsStyle(rows, ["g7"]);
  for (const field of ["color", "lineDash", "lineWidth", "opacity"] as const) assert.equal(group[field].mixed, true, field);
  assert.equal(selectedRowsStyle(rows, ["c1"]).opacity.mixed, false);
  const traces = render(await loadFamilyRenderers(), { family: "timeCapacity", options });
  assert.deepEqual(rows.get("g7")!.map((item) => [item.color, item.opacity, item.lineWidth, item.lineDash]),
    traces.filter((trace) => /Group 7/.test(trace.name)).map((trace) => [trace.line.color, trace.opacity, trace.line.width, trace.line.dash]));
  assert.deepEqual(editorRowStyles([...descriptors, { ...descriptors[0], key: "unknown" }], resolved, baseFor, rules, undefined).size, descriptors.length);
  const code = source("plotting/SeriesStyleModal.tsx");
  assert.match(code, /const rowStyles = useMemo\(\s*\(\) => editorRowStyles\(descriptors, resolvedByKey, baseFor, draftRules, draftOverrides\),\s*\[descriptors, resolvedByKey, baseFor, draftRules, draftOverrides\],/);
  assert.match(code, /const bulkResolved = useMemo\(\(\) => selectedRowsStyle\(rowStyles, bulkTargetKeys\), \[rowStyles, bulkTargetKeys\]\);/);
});

test("the panel and the rows recompute when what they depend on changes", () => {
  const panelCode = source("plotting/PlotStylePanel.tsx");
  assert.match(panelCode, /const style = useMemo\(\(\) => currentPlotStyle\(spec, axisScope\), \[spec, axisScope\]\);/);
  assert.match(panelCode, /\}, \[style, spec, seriesBaseForStyle, timeCapacityResult, computeResult\]\);/);
  assert.match(panelCode, /\}, \[timeCapacityResult, computeResult, spec, ceOverlayActive, yTitlePlaceholder\]\);/);
  assert.match(source("families/chargeability/ChargeabilityPlotCard.tsx"),
    /chargeabilityEditorMatches\(result\.data, spec\) : \[\]\),\s*\[result\.data, spec\],/);
});

test("the single-row form shows the summary in every field and cannot write a mixed colour on blur", () => {
  const form = source("plotting/SeriesStyleModal.tsx").split(") : !active ? (")[1].split("function MixedStateSwitch")[0];
  for (const field of ["color", "opacity", "markerMode", "lineDash", "lineWidth", "lineShape", "markerSymbol", "markerSize"]) {
    assert.match(form, new RegExp("(?:fieldState|numberFieldState)\\(bulkResolved\\." + field + ", "), field);
  }
  for (const field of ["markerOpen", "showInLegend"]) assert.match(form, new RegExp("mixed=\\{bulkResolved\\." + field + "\\.mixed\\}"), field);
  assert.match(form, /fixOnBlur=\{!bulkResolved\.color\.mixed\}/);
  assert.doesNotMatch(form, /activeResolved/, "the first member must not stand for the group");
});
