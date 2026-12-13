import assert from "node:assert/strict";
import test from "node:test";

import type { AnalysisSpec, TimeCapacityResult, TimeCapacityTrace } from "../src/api.ts";
import { cycleShadedColor, defaultCycleShadingConfig } from "../src/features/analyses/editor/plotting/cycleShading.ts";
import { defaultShadeScale, editShadePoint, seriesShadeScale, shadeDrivers, shadeEndpoints, shadeMidpoint, shadePainter, shadeReadout, sharedShadeDomains } from "../src/features/analyses/editor/plotting/seriesShades.ts";
import { shadeRamp, timeCapacityShadeRenderer, withSeriesShadeKeys } from "../src/features/analyses/editor/families/time-capacity/timeCapacityShadeTraces.ts";
import { liveCycleShadeTraces } from "../src/features/analyses/editor/families/time-capacity/liveCycleShades.ts";
import { loadBundled } from "./support/testBundle.ts";

type RenderedTrace = Plotly.Data & {
  cellxplorer_shade_drawing?: boolean;
  cellxplorer_export_columns?: { header: string; values: unknown[] }[];
  cellxplorer_analysis_sample?: { cell_id: number; group_id: number | null; excluded: boolean };
};

test("cycle scales address all 216 values, clamp bounds and preserve saved two-colour endpoints", () => {
  const style = makeSpec().presentation.plot_style!;
  const scale = seriesShadeScale(style, "cycle");
  assert.equal(scale.palette, "series");
  assert.equal(scale.emphasis, "linear");
  assert.deepEqual(shadeEndpoints(scale, "#006699", "white"), ["#a6c9db", "#006699"]);
  assert.deepEqual(shadeEndpoints(scale, "#006699", "black"), ["#002436", "#006699"]);
  const saved = { low_color: "#ffffff", high_color: "#000000", low_opacity: 0, high_opacity: 1, mode: "intervals", interval: 1 } as const;
  const old = seriesShadeScale(style, "cycle", saved);
  assert.equal(old.palette, "custom");
  assert.deepEqual(shadeEndpoints(old, "red", "white"), ["#ffffff", "#000000"]);
  for (const emphasis of ["linear", "early", "late"] as const) {
    const ramp = shadeRamp({ ...scale, emphasis }, [1, 216], true, true, shadeEndpoints(scale, "#006699", "white"));
    const colours = Array.from({ length: 216 }, (_, i) => ramp.pointColor(i + 1));
    assert.equal(new Set(colours).size, 216);
    assert.equal(ramp.pointColor(-10), colours[0]);
    assert.equal(ramp.pointColor(600), colours.at(-1));
    const midpoint = shadeRamp({ ...old, emphasis }, [1, 51], true, true).pointColor(26);
    const opacity = Number(midpoint.slice(midpoint.lastIndexOf(",") + 1, -1));
    assert.equal(opacity, emphasis === "early" ? Math.SQRT1_2 : emphasis === "late" ? 0.25 : 0.5);
  }
  const sparse = shadeRamp(scale, [1, 1_000_000_000], true, true);
  assert.equal(sparse.colors.length, 9);
  assert.equal(sparse.band(500_001), 500_000);
  const grouped = shadeRamp({ ...old, interval: 10 }, [1, 216], true, true);
  assert.equal(grouped.pointColor(11), grouped.pointColor(20));
  assert.notEqual(grouped.pointColor(20), grouped.pointColor(21));
});

test("three handles compress the shared colour and opacity curve and keep the preview value in physical units", () => {
  const scale = { ...defaultShadeScale("cycle"), palette: "custom" as const, low_color: "#000000", high_color: "#ffffff",
    low_opacity: 0.2, high_opacity: 0.8 };
  const full: [number, number] = [1, 51];
  const low = { ...scale, ...editShadePoint(scale, full, "low", 6) };
  const clipped = { ...low, ...editShadePoint(low, low.range!, "high", 27) };
  assert.equal(clipped.emphasis, "linear");
  assert.deepEqual(clipped.range, [6, 27]);
  const custom = { ...clipped, ...editShadePoint(clipped, clipped.range!, "midpoint", 13) };
  assert.equal(custom.emphasis, "custom");
  assert.equal(custom.midpoint_fraction, 1 / 3);
  assert.equal(shadeMidpoint(custom, custom.range!), 13);
  const style = makeSpec().presentation.plot_style!;
  const saved = JSON.parse(JSON.stringify(custom));
  assert.deepEqual(seriesShadeScale({ ...style, shade_scales: { cycle: saved } }, "cycle"), custom);
  const ramp = shadeRamp(custom, custom.range!, true, true);
  assert.equal(ramp.lineColor(1), "rgba(0,0,0,0.2)");
  assert.equal(ramp.lineColor(13), "rgba(127.5,127.5,127.5,0.5)");
  assert.equal(ramp.lineColor(51), "rgba(255,255,255,0.8)");
  assert.deepEqual(shadeReadout(ramp.lineColor(13)), { hex: "#808080", opacity: 0.5 });
  assert.deepEqual(shadeReadout("rgba(1e-7,127.5,255,2e-7)"), { hex: "#0080FF", opacity: 2e-7 });
  const fractionalBounds = shadeRamp({ ...custom, midpoint_fraction: 0.25 }, [1.5, 3.5], true, true);
  assert.deepEqual(shadeReadout(fractionalBounds.pointColor(2)), { hex: "#808080", opacity: 0.5 });
  const probe = ramp.lineColor(22);
  const shifted = { ...custom, ...editShadePoint(custom, custom.range!, "midpoint", 22) };
  assert.equal(shadeRamp(shifted, custom.range!, true, true).lineColor(22), ramp.lineColor(13));
  assert.notEqual(probe, ramp.lineColor(13));
  assert.deepEqual(editShadePoint(custom, custom.range!, "high", 48), { range: [6, 48] });
  assert.equal(shadeMidpoint(custom, [6, 48]), 20);
  assert.equal(editShadePoint(custom, custom.range!, "midpoint", 27), undefined);
  assert.equal(editShadePoint(custom, custom.range!, "low", 35), undefined);
  assert.equal(editShadePoint(custom, custom.range!, "high", NaN), undefined);
  for (const [emphasis, mid] of [["linear", 10], ["early", 0], ["late", -10 + 40 * Math.SQRT1_2]] as const) {
    const preset = { ...custom, emphasis };
    assert.equal(shadeMidpoint(preset, [-10, 30]), mid);
  }
  for (const bad of [0, 1, NaN, -20]) assert.equal(shadeMidpoint({ ...custom, midpoint_fraction: bad }, full), 26);
});

test("a narrow custom midpoint is represented in continuous strokes, markers, plot keys and grouped previews", () => {
  const style = makeSpec().presentation.plot_style!;
  const scale = { ...defaultShadeScale("voltage"), emphasis: "custom" as const, midpoint_fraction: 0.001,
    low_color: "#000000", high_color: "#ffffff", low_opacity: 0, high_opacity: 1, range: [-1, 3] as [number, number] };
  const mid = shadeMidpoint(scale, scale.range);
  const ramp = shadeRamp(scale, scale.range, false);
  assert.equal(ramp.colors.length, 32);
  assert.equal(ramp.lineColor(mid), "rgba(128,128,128,0.5)");
  assert.equal(ramp.lineColor(-2), "rgba(0,0,0,0)");
  assert.equal(ramp.lineColor(5), "rgba(255,255,255,1)");
  const grouped = shadeRamp({ ...scale, mode: "intervals", interval: 1 }, scale.range, false);
  assert.equal(grouped.lineColor(-0.2), grouped.pointColor(-1));
  assert.notEqual(grouped.pointColor(-0.2), grouped.pointColor(0));
  for (const exact of [false, true]) {
    const narrow = shadeRamp({ ...scale, mode: "intervals", interval: 10 }, [3, 5], exact, exact);
    assert.equal(narrow.lineColor(4), "rgba(0,0,0,0)");
    assert.equal(narrow.lineColor(5), "rgba(255,255,255,1)");
    assert.equal(narrow.lineColor(15), narrow.lineColor(5));
  }
  const constant = shadeRamp(scale, [2, 2], false);
  assert.equal(constant.lineColor(2), constant.pointColor(3));
  style.series_overrides = { c1: { shades: { enabled: true, quantity: "voltage" } } };
  style.shade_scales = { voltage: scale };
  const sample = makeResult().cell_traces[0];
  sample.shade_domains = { voltage: [-5, 5] };
  sample.shade_values = { voltage: [-2, mid, 2, 5] };
  function renderFrom(start: number) {
    const renderer = timeCapacityShadeRenderer(style, [sample], true);
    const x = [0, 1, 2, 3].slice(start);
    renderer.add({ mode: "lines+markers", x, y: x, line: { color: "red" } }, sample, "c1", start);
    return renderer.finish();
  }
  const all = renderFrom(0), part = renderFrom(1);
  assert.deepEqual(part[0].marker!.color, (all[0].marker!.color as string[]).slice(1));
  assert.deepEqual(all[0].marker!.color, sample.shade_values.voltage.map(v => ramp.pointColor(v!)));
  assert.ok(all.some(t => t.line?.color === ramp.lineColor(mid)));
  const exported = (all[0] as RenderedTrace).cellxplorer_export_columns!;
  assert.deepEqual(exported.at(-1)!.values, sample.shade_values.voltage);
  assert.match(String(withSeriesShadeKeys({}, all).annotations![0].text), /-0\.996/);
  assert.equal(shadePainter(scale, ["#000000", "#ffffff"])(scale.midpoint_fraction), ramp.lineColor(mid));
});

test("216-cycle timeline batching retains every coloured edge, gap and measured hover row", () => {
  const style = makeSpec().presentation.plot_style!;
  style.series_overrides = { c1: { shades: { enabled: true, quantity: "cycle" } } };
  style.plot_bgcolor = "#ffffff";
  const sample = makeResult().cell_traces[0];
  const cycles = Array.from({ length: 648 }, (_, i) => 1 + Math.floor(i / 3));
  sample.shade_values = { cycle: cycles };
  sample.shade_domains = { cycle: [1, 216] };
  sample.source_boundary_indices = [600];
  const endpoints = shadeEndpoints(defaultShadeScale("cycle"), "#006699", style.plot_bgcolor);
  const ramp = shadeRamp(defaultShadeScale("cycle"), [1, 216], true, true, endpoints);
  function render(start: number, end: number) {
    const x = Array.from({ length: end - start }, (_, i) => i + start);
    const renderer = timeCapacityShadeRenderer(style, [sample], true);
    renderer.add({ type: "scatter", mode: "lines+markers", x, y: x, showlegend: true, name: "Cell",
      hovertemplate: "%{x}<extra></extra>", line: { color: "#006699", width: 2 } }, sample, "c1", start);
    return renderer.finish() as RenderedTrace[];
  }
  const native = render(0, cycles.length);
  const live = liveCycleShadeTraces(native) as (RenderedTrace & {cellxplorer_cycle_path_colors?: string[]})[];
  assert.equal(live.length, 3);
  const batch = live.find(t => t.cellxplorer_cycle_path_colors)!;
  assert.equal(batch.cellxplorer_cycle_path_colors!.length, 216);
  let run = -1;
  const x = batch.x as (number | null)[];
  let edges = 0;
  for (let i = 0; i < x.length; i++) {
    if (x[i] == null) continue;
    if (i === 0 || x[i - 1] == null) { run++; continue; }
    edges++;
    assert.equal(x[i], x[i - 1]! + 1);
    assert.notEqual(x[i], 600);
    assert.equal(batch.cellxplorer_cycle_path_colors![run], ramp.pointColor(cycles[x[i - 1]!]));
  }
  assert.equal(edges, cycles.length - 2);
  const measured = native.find(t => !t.cellxplorer_shade_drawing)!;
  assert.deepEqual(measured.cellxplorer_export_columns!.at(-1)!.values, cycles);
  assert.deepEqual(measured.marker!.color, cycles.map(ramp.pointColor));
  const window = render(621, 644).find(t => !t.cellxplorer_shade_drawing)!;
  assert.deepEqual(window.marker!.color, (measured.marker!.color as string[]).slice(621, 644));
  assert.equal(withSeriesShadeKeys({}, native).annotations?.length, 1);
});

test("fixed intervals have physical boundaries and both opacity endpoints include zero", () => {
  const config = { ...defaultShadeScale("cycle"), low_color: "#000000", high_color: "#ffffff",
    low_opacity: 0, high_opacity: 1, interval: 10 };
  const ramp = shadeRamp(config, [0, 30], false);
  assert.deepEqual(ramp.boundaries, [10, 20]);
  assert.deepEqual([-10, 0, 9.99, 10, 29.99, 30, 45].map(ramp.band), [0, 0, 0, 1, 2, 2, 2]);
  assert.deepEqual(ramp.colors, ["rgba(0,0,0,0)", "rgba(128,128,128,0.5)", "rgba(255,255,255,1)"]);
  const cycles = shadeRamp(defaultShadeScale("cycle"), [1, 51], true);
  assert.equal(cycles.band(51), 50);
  assert.equal(cycles.band(22), 21);
  assert.equal(shadeRamp(config, [5, 5], false).band(5), 0);
});

test("SOC can shade voltage across gaps with exact export rows, a shared key and a current override", async () => {
  const render = await loadRenderer();
  const result = makeResult();
  const sample = result.cell_traces[0];
  const values = [0, 100, null, 25, 75, 0, 100, 20];
  sample.shade_values = { estimated_soc_pct: values };
  sample.shade_domains = { estimated_soc_pct: [0, 100] };
  const spec = makeSpec({ stacked: true, current_left: "current_ma", current_right: "none" });
  const base = spec.presentation.plot_style!;
  const choice = { enabled: true, quantity: "estimated_soc_pct" };
  const currentKey = "c1|current_left|current_ma";
  base.series_overrides = { c1: { shades: choice }, [currentKey]: { shades: choice, show_in_legend: true } };
  const shared = { ...defaultShadeScale(choice.quantity), low_opacity: 0.2, high_opacity: 0.8 };
  base.shade_scales = { estimated_soc_pct: shared };
  const traces = render(result, spec);
  const measured = traces.filter(t => !t.cellxplorer_shade_drawing);
  assert.equal(measured.length, 2);
  assert.deepEqual(measured[0].y, sample.voltage_v);
  assert.deepEqual(measured[0].cellxplorer_export_columns?.at(-1)?.values, values);
  assert.deepEqual(measured[1].cellxplorer_export_columns?.at(-1)?.values, values);
  assert.equal(traces.filter(t => t.showlegend).length, 2);
  const lines = traces.filter(t => t.cellxplorer_shade_drawing && !t.showlegend);
  assert.ok(lines.length > 2 && lines.length <= 66);
  assert.ok(lines.every(t => t.hoverinfo === "skip"));
  assert.ok(lines.filter(t => t.legendgroup === "c1").every(t =>
    !(t.x as (number | null)[]).some(x => x !== null && x > 10 && x < 30)));
  assert.equal(withSeriesShadeKeys({}, traces).annotations?.length, 1);
  base.series_overrides[currentKey].shades = { ...choice, scale: { ...shared, range: [20, 70] } };
  assert.equal(withSeriesShadeKeys({}, render(result, spec)).annotations?.length, 2);
  assert.deepEqual(shadeDrivers(spec), ["estimated_soc_pct"]);
  base.series_overrides.c1.shades = { ...choice, enabled: false };
  assert.deepEqual(render(result, spec)[0].y, measured[0].y);
});

test("Cycle number shades legacy SOC and overlap traces using counted rows and full source bounds", async () => {
  const render = await loadRenderer();
  const result = makeResult();
  const sample = result.cell_traces[0];
  sample.segments = [
    { file_hash: "a", segment: 0, cycle_start: null, cycle_end: null },
    { file_hash: "b", segment: 1, cycle_start: 1, cycle_end: 51 },
  ];
  sample.cycle = [0, 1, 22, 22, 23, 23, 23, 23];
  sample.display_only_cycle = [true, true, false, false, false, false, false, false];
  sample.display_x = sample.time_s;
  sample.charge_balance_mah = sample.capacity_mah;
  sample.estimated_soc_pct = [80, 80, 79, 78, 78, 79, 78, 77];
  assert.deepEqual(sharedShadeDomains([sample]), { cycle: [1, 51] });
  const spec = makeSpec({ view: "charge_balance", balance: { unit: "soc", references: { 1: { start_soc_pct: 80, capacity_mah: 100 } } } });
  spec.presentation.plot_style!.series_overrides = { c1: { shades: { enabled: true, quantity: "cycle" } } };
  const soc = render(result, spec);
  assert.equal(withSeriesShadeKeys({}, soc).annotations?.length, 1);
  const measured = soc.filter(t => !t.cellxplorer_shade_drawing);
  assert.deepEqual(measured.flatMap(t => t.cellxplorer_export_columns!.at(-1)!.values), [null, null, 22, 22, 23, 23, 23, 23]);

  spec.computation.time_capacity = { ...spec.computation.time_capacity!, view: "voltage_current", display_mode: "overlap_reset" };
  const overlay = render(result, spec);
  const voltages = overlay.filter(t => !t.cellxplorer_shade_drawing);
  assert.ok(voltages.some(t => t.cellxplorer_export_columns!.at(-1)!.values.includes(23)));
  for (const line of voltages) {
    const values = line.cellxplorer_export_columns!.at(-1)!.values;
    const expected = (line.customdata as unknown[][]).map(point => typeof point[0] === "number" ? point[0] : null);
    assert.deepEqual(values, expected);
  }
  assert.deepEqual(sharedShadeDomains([{ ...sample, shade_values: { cycle: Array(8).fill(null) } }]), {});
  assert.deepEqual(sharedShadeDomains([{ ...sample, segments: [] }]), {});
});
type Renderer = (
  result: TimeCapacityResult,
  spec: AnalysisSpec,
  interactiveWebGl?: boolean,
  preserveAnalysisSampleVisibility?: boolean,
  includeExportColumns?: boolean,
) => RenderedTrace[];

import { currentPlotStyle, writeScopedStyle, changeTimeAxes } from "../src/features/analyses/editor/plotting/plotStyle.ts";
let axesLayout: (result: TimeCapacityResult, spec: AnalysisSpec, traces: Plotly.Data[]) => Partial<Plotly.Layout>;
let rendererPromise: Promise<Renderer> | undefined;

async function loadRenderer(): Promise<Renderer> {
  if (!rendererPromise) {
    rendererPromise = (async () => {
      // Stub component dependencies only; trace, style, provenance and export
      // helpers are the actual production modules, as in cycleTraceRenderer.
      const stubs: Record<string, string> = {
        react:
          "export const memo=(fn)=>fn; export const useCallback=(fn)=>fn; export const useMemo=(fn)=>fn(); " +
          "export const useRef=(value)=>({current:value}); export const useState=(value)=>[value,()=>{}]; " +
          "export const useEffect=()=>{}; export const useLayoutEffect=()=>{}; " +
          "export const createContext=(value)=>({_currentValue:value}); " +
          "export const useContext=(context)=>context._currentValue; export default {createElement:()=>null};",
        "react/jsx-runtime": "export const jsx=()=>null; export const jsxs=()=>null; export const Fragment={};",
        "react/jsx-dev-runtime": "export const jsxDEV=()=>null; export const Fragment={};",
        "@mantine/core": [
          "ActionIcon", "Accordion", "Alert", "Badge", "Box", "Button", "Center", "Checkbox",
          "Combobox", "Group", "InputBase", "LoadingOverlay", "NumberInput", "Paper", "Select",
          "SegmentedControl", "Stack", "Switch", "Text", "Tooltip", "useCombobox",
        ].map((name) => `export const ${name}=()=>null;`).join(" "),
        "@mantine/notifications": "export const notifications={show(){},hide(){}};",
        "@tanstack/react-query": "export const useQuery=()=>({data:undefined}); export const useQueryClient=()=>({});",
        "@tabler/icons-react": "export const IconInfoCircle=()=>null;",
        "plotly.js-dist-min": "export default {};",
        "__debounced": "export const DebouncedNumberInput=()=>null;",
        "__plot": "export default ()=>null;",
        "__header": "export const PlotHeader=()=>null; export const ComputeProgress=()=>null;",
        "__stylepanel": "export const PlotStylePanel=()=>null;",
        "__navigation": "export const TimeCapacityCycleNavigation=()=>null;",
        "__warmup": "export const useTimeCapacityProgressiveWarmup=()=>{};",
        "__runtime":
          "export const interactivePlotTraces=()=>[]; export const newComputeToken=()=>42; " +
          "export const useDelayedFlag=()=>false; export const usePlotSizeSync=()=>{}; " +
          "export const useZoomMemory=()=>({apply:(value)=>value,reset:()=>{}});",
      };
      const suffixStubs: Record<string, string> = {
        "/components/DebouncedInputs": "__debounced",
        "/components/Plot": "__plot",
        "/plotting/PlotHeader": "__header",
        "/plotting/PlotStylePanel": "__stylepanel",
        "/plotting/plotRuntime": "__runtime",
        "/TimeCapacityCycleNavigation": "__navigation",
        "/useTimeCapacityProgressiveWarmup": "__warmup",
      };
      const { card } = await loadBundled({
        name: "time-capacity-trace-renderer",
        entries: { card: "src/features/analyses/editor/families/time-capacity/TimeCapacityPlotCard.tsx" },
        stubs: Object.fromEntries(Object.entries(stubs).filter(([key]) => !key.startsWith("__"))),
        suffixStubs: Object.fromEntries(Object.entries(suffixStubs).map(([suffix, key]) => [suffix, stubs[key]])),
      });
      axesLayout = card.timeCapacityLayout;
      return card.timeCapacityTracesForResult as Renderer;
    })();
  }
  return rendererPromise;
}

type Settings = NonNullable<AnalysisSpec["computation"]["time_capacity"]>;

function makeSpec(settings: Partial<Settings> = {}): AnalysisSpec {
  return {
    selection: { entries: [{ kind: "cell", ref_id: 1 }], exclusions: [] },
    presentation: { show_individual_cells: true, hidden_series_ids: [], plot_style: {} },
    computation: { time_capacity: {
      x_axis: "time", time_unit: "s", display_mode: "consecutive",
      view: "voltage_current", voltage_channels: ["voltage"], stacked: false, ...settings,
    } },
    aggregation: { min_n_for_band: 2 },
  } as unknown as AnalysisSpec;
}

function makeResult(compactSources = false): TimeCapacityResult {
  const trace: TimeCapacityTrace = {
    cell_id: 1, cell_name: "Cell A", label: "Cell A", group_id: null, group_name: null,
    excluded: false, active_mass_mg: 10, nominal_capacity_mah: 2, electrode_area_cm2: 4,
    cycle: [1, 1, 1, 1, 2, 2, 2, 2],
    time_s: [0, 10, 20, 30, 40, 50, 60, 70],
    capacity_mah: [0, 1, 0, 1, 0, 1, 0, 1], capacity_mah_g: [0, 100, 0, 100, 0, 100, 0, 100],
    voltage_v: [3, 4, null, 3.2, 3.1, 4.1, 3.9, 3.2],
    voltage_v_by_channel: {
      voltage: [3, 4, null, 3.2, 3.1, 4.1, 3.9, 3.2],
      working_potential: [3.2, 4.2, null, 3.4, 3.3, 4.3, 4.1, 3.4],
    },
    current_ma: [2, 2, null, -2, 2, 2, -2, -2],
    phase: ["charge", "charge", "discharge", "discharge", "charge", "charge", "discharge", "discharge"],
    status: Array(8).fill(null),
    derivative_x: [3, 4, 4, 3, 3, 4, 4, 3], derivative_y: [1, 2, null, -2, 2, 3, -3, -2],
    source_cycle: [1, 1, 1, 1, 1, 1, 1, 1],
    source_position: [1, 1, 1, 1, 2, 2, 2, 2],
    source_filename: ["a.nda", "a.nda", "a.nda", "a.nda", "b.nda", "b.nda", "b.nda", "b.nda"],
    source_hash: ["a", "a", "a", "a", "b", "b", "b", "b"],
    source_descriptors: [{ source_position: 2, status: "available", filename: "b.nda", file_hash: "b" }],
  } as TimeCapacityTrace;
  if (compactSources) {
    trace.sources = [{ position: 1, filename: "a.nda", hash: "a" }, { position: 2, filename: "b.nda", hash: "b" }];
    trace.source_index = [0, 0, 0, 0, 1, 1, 1, 1];
    delete trace.source_position;
    delete trace.source_filename;
    delete trace.source_hash;
  }
  return { cell_traces: [trace], badges: [], settings: {} } as unknown as TimeCapacityResult;
}

function withoutExportColumns(traces: RenderedTrace[]) {
  return traces.map(({ cellxplorer_export_columns: _columns, ...trace }) => trace);
}

test("a late SOC window and its current share absolute coordinates and source gaps", async () => {
  const result = makeResult();
  const sample = result.cell_traces[0];
  sample.display_x = [200, 210, 220, 230, 800, 810, 820, 830];
  sample.charge_balance_mah = [-15, -14, -13, -14, -41, -40, -41, -42];
  sample.estimated_soc_pct = sample.charge_balance_mah.map(v => 80 + v! / 10);
  sample.source_boundary_indices = [4];
  const render = await loadRenderer();
  for (const unit of ["mah", "soc"] as const) {
    const spec = makeSpec({ view: "charge_balance", stacked: true,
      balance: { unit, show_voltage: true, references: { 1: { start_soc_pct: 80, capacity_mah: 1000 } } } });
    spec.presentation.plot_style.series_overrides = { "c1|current_left|current_ma": { show_in_legend: true } };
    const plotted = render(result, spec);
    const primary = plotted.filter(t => !t.yaxis);
    const current = plotted.filter(t => t.yaxis === "y2");
    const voltage = plotted.filter(t => t.yaxis === "y3");
    assert.deepEqual(primary.flatMap(t => t.y), unit === "soc" ? sample.estimated_soc_pct : sample.charge_balance_mah);
    assert.deepEqual(current.map(t => t.x), primary.map(t => t.x));
    assert.deepEqual(voltage.map(t => t.x), primary.map(t => t.x));
    assert.deepEqual(current.map(t => t.y), [sample.current_ma.slice(0, 4), sample.current_ma.slice(4)]);
    assert.ok(current.every(t => t.xaxis === "x2" && t.connectgaps === false));
    assert.equal(current.filter(t => t.showlegend).length, 1);
    spec.computation.time_capacity!.stacked = false;
    assert.deepEqual(render(result, spec).filter(t => !t.yaxis).map(t => t.y), primary.map(t => t.y));
    assert.equal(render(result, spec).some(t => t.xaxis === "x2"), false);
  }
});

test("SOC calibration gates every trace per Cell and each enabled quantity owns its style and visibility", async () => {
  const result = makeResult();
  const cell = result.cell_traces[0];
  cell.display_x = cell.time_s;
  cell.charge_balance_mah = cell.time_s;
  cell.estimated_soc_pct = [0, 1, 2, 3, 4, 5, 6, 7];
  result.cell_traces.push({ ...cell, cell_id: 2, cell_name: "Cell B", label: "Cell B" });
  const spec = makeSpec({ view: "charge_balance", stacked: true, balance: { unit: "soc", show_voltage: true } });
  spec.selection.entries.push({ kind: "cell", ref_id: 2 });
  const balance = spec.computation.time_capacity!.balance!;
  const render = await loadRenderer();
  for (const entry of [{}, { start_soc_pct: 0 }, { capacity_mah: 100 },
    { start_soc_pct: 80, basis: "mass" as const, mass_mg: 100, specific_capacity_mah_g: null }]) {
    balance.references = { 1: entry };
    assert.deepEqual(render(result, spec), []);
  }
  balance.references = { 1: { start_soc_pct: 0, capacity_mah: 100 } };
  spec.presentation.plot_style.series_overrides = {
    c1: { color: "#123456", name: "SOC", line_width: 5 },
    "c1|balance_voltage": { color: "#abcdef", name: "Voltage", line_dash: "longdash", line_width: 4, marker_mode: "points" },
    "c1|current_left|current_ma": { color: "#654321", name: "Current", line_width: 3 },
  };
  const plots = () => render(result, spec) as (RenderedTrace & { yaxis?: string; line: { color: string; width: number; dash: string }; mode: string })[];
  const lines = plots();
  assert.deepEqual(lines.map(t => t.name).sort(), ["Current", "SOC", "Voltage"]);
  const voltage = lines.find(t => t.name === "Voltage")!;
  assert.deepEqual([voltage.yaxis, voltage.line.color, voltage.line.width, voltage.line.dash, voltage.mode], ["y3", "#abcdef", 4, "longdash", "markers"]);
  assert.equal(lines.find(t => t.name === "SOC")!.line.color, "#123456");
  assert.equal(lines.find(t => t.name === "Current")!.line.color, "#654321");
  for (const [key, remaining] of [
    ["c1", ["Current", "Voltage"]], ["c1|balance_voltage", ["Current", "SOC"]], ["c1|current_left|current_ma", ["SOC", "Voltage"]],
  ] as const) {
    spec.presentation.hidden_series_ids = [`time_capacity:${key}`];
    assert.deepEqual(plots().map(t => t.name).sort(), remaining);
  }
  spec.presentation.hidden_series_ids = [];
  spec.computation.time_capacity!.stacked = false;
  assert.equal(plots().find(t => t.name === "Voltage")?.yaxis, "y2");
  balance.references = { 1: { start_soc_pct: 80, basis: "mass", mass_mg: 100 } };
  assert.equal(plots().length, 2);
  cell.estimated_soc_pct = cell.time_s.map(() => null);
  assert.deepEqual(plots(), []);
});

test("stacked current has an independent style and visibility alongside three electrodes", async () => {
  const result = makeResult();
  result.cell_traces[0].voltage_v_by_channel!.counter_potential = Array(8).fill(0.5);
  const spec = makeSpec({
    stacked: true, current_left: "current_ma", current_right: "c_rate",
    voltage_channels: ["voltage", "working_potential", "counter_potential"],
  });
  spec.presentation.plot_style.series_overrides = {
    "c1|current_left|current_ma": { name: "Measured current", marker_mode: "lines_points", line_dash: "solid", line_width: 4 },
    "c1|current_right|c_rate": { marker_mode: "points" },
  };
  const render = await loadRenderer();
  const traces = render(result, spec) as (RenderedTrace & { yaxis?: string; mode: string; line: { width: number; dash: string } })[];
  const current = traces.find((trace) => trace.yaxis === "y2")!;
  assert.equal(current.name, "Measured current");
  assert.equal(current.mode, "lines+markers");
  assert.equal(current.line.width, 4);
  assert.equal(current.line.dash, "solid");
  assert.equal(traces.find((trace) => trace.yaxis === "y3")?.mode, "markers");
  assert.equal(traces.filter((trace) => !trace.yaxis).length, 3);
  spec.presentation.hidden_series_ids = ["time_capacity:c1|current_left|current_ma"];
  assert.equal(render(result, spec).some((trace) => trace.name === "Measured current"), false);
});

async function assertParity(result: TimeCapacityResult, spec: AnalysisSpec, webGl = false, preserve = false) {
  const render = await loadRenderer();
  const before = structuredClone({ result, spec });
  const defaults = render(result, spec, webGl, preserve);
  const exported = render(result, spec, webGl, preserve, true);
  const interactive = render(result, spec, webGl, preserve, false);
  assert.deepEqual(defaults, exported, "the omitted fifth argument retains export columns");
  assert.deepEqual(withoutExportColumns(interactive), withoutExportColumns(exported));
  for (const trace of interactive) assert.equal(trace.cellxplorer_export_columns, undefined);
  if (exported.length) {
    assert.ok(exported.some((trace) => (trace.cellxplorer_export_columns?.length ?? 0) > 0));
  }
  assert.deepEqual({ result, spec }, before, "rendering must not mutate either input");
  return { exported, interactive };
}

test("voltage/time consecutive preserves source provenance without boundary markers", async () => {
  for (const compactSources of [false, true]) {
    const { exported, interactive } = await assertParity(makeResult(compactSources), makeSpec());
    assert.equal(interactive.length, 1);
    assert.deepEqual(interactive[0].x, [0, 10, 20, 30, 40, 50, 60, 70]);
    assert.deepEqual(interactive[0].customdata, [[1, 1], [1, 1], [1, 1], [1, 1], [2, 1], [2, 1], [2, 1], [2, 1]]);
    assert.match(interactive[0].hovertemplate as string, /customdata\[1\]/);
    assert.equal(interactive.some((trace) => trace.name === "Source boundary"), false);
    assert.deepEqual(exported[0].cellxplorer_export_columns?.find((column) => column.header === "Source file")?.values,
      ["a.nda", "a.nda", "a.nda", "a.nda", "b.nda", "b.nda", "b.nda", "b.nda"]);
  }
});

test("disjoint specific cycles keep exact time but do not draw across omitted cycles", async () => {
  const result = makeResult();
  const source = result.cell_traces[0];
  source.cycle = [161, 161, 161, 161, 263, 263, 263, 263];
  source.display_x = [0, 10, 20, 30, 26000, 26010, 26020, 26030];
  const { interactive } = await assertParity(result, makeSpec({
    cycles: [263, 161], stacked: true, current_left: "current_ma",
    voltage_channels: ["voltage", "working_potential"],
  }), true);
  assert.equal(interactive.length, 3, "a gap must not multiply voltage/current traces");
  for (const trace of interactive) {
    assert.deepEqual(trace.x, [0, 10, 20, 30, null, 26000, 26010, 26020, 26030]);
    assert.equal((trace.y as unknown[])[4], null);
    assert.equal(trace.connectgaps, false);
    assert.equal(trace.type, "scattergl");
  }
});

test("decimation and Continuous time do not invent gaps from skipped cycle labels", async () => {
  const result = makeResult();
  const source = result.cell_traces[0];
  source.cycle = [1, 1, 1, 1, 3, 3, 3, 3];
  source.display_sampled = true;
  source.display_x = [0, 10, 20, 30, 60, 70, 80, 90];
  for (const settings of [
    { cycles: [] },
    { cycles: [1, 2, 3] },
    { cycles: [1, 3], time_reference: "test_start" },
  ] as Partial<Settings>[]) {
    const { interactive } = await assertParity(result, makeSpec(settings));
    assert.deepEqual(interactive[0].x, source.display_x);
  }
});

test("consecutive capacity omits rest rows and does not connect separate cycles", async () => {
  const result = makeResult();
  const trace = result.cell_traces[0];
  trace.cycle = [1, 1, 1, 2, 2, 2, 2, 2];
  trace.display_x = [0, 1, 1, 1, 2, 2, 3, 3];
  trace.phase = ["discharge", "discharge", "rest", "charge", "charge", "discharge", "discharge", "rest"];
  trace.voltage_v = [1, 0.8, 0.9, 1.2, 0.7, 0.9, 0.6, 0.5];
  trace.voltage_v_by_channel = { voltage: trace.voltage_v };

  const { interactive } = await assertParity(result, makeSpec({ x_axis: "capacity_mah" }));
  assert.equal(interactive.length, 3);
  assert.deepEqual(interactive.map((series) => series.x), [[0, 1], [1, 2], [2, 3]]);
  assert.deepEqual(interactive.map((series) => series.y), [[1, 0.8], [1.2, 0.7], [0.9, 0.6]]);
  assert.equal(interactive.filter((series) => series.showlegend).length, 1);
});

test("curve-only sources stay separate and are omitted when capacity is unavailable", async () => {
  const timeResult = makeResult();
  const trace = timeResult.cell_traces[0];
  trace.cycle = [...trace.cycle, 0, 0, 0, 0];
  trace.time_s = [...trace.time_s, 80, 90, 100, 110];
  trace.capacity_mah = [...trace.capacity_mah, 0, 0, 0, 0];
  trace.capacity_mah_g = [...trace.capacity_mah_g, 0, 0, 0, 0];
  trace.capacity_mah_cm2 = [...(trace.capacity_mah_cm2 ?? Array(8).fill(null)), 0, 0, 0, 0];
  trace.voltage_v = [...trace.voltage_v, 3.2, 3.3, 3.4, 3.5];
  trace.voltage_v_by_channel = {
    voltage: trace.voltage_v,
    working_potential: [...(trace.voltage_v_by_channel?.working_potential ?? []), 3.2, 3.3, 3.4, 3.5],
  };
  trace.current_ma = [...trace.current_ma, 0, 0, 0, 0];
  trace.phase = [...trace.phase, "rest", "rest", "rest", "rest"];
  trace.status = [...trace.status, null, null, null, null];
  trace.derivative_x = [...trace.derivative_x, 0, 0, 0, 0];
  trace.derivative_y = [...trace.derivative_y, null, null, null, null];
  trace.source_cycle = [...(trace.source_cycle ?? Array(8).fill(1)), 1, 1, 1, 1];
  trace.source_position = [...(trace.source_position ?? Array(8).fill(1)), 3, 3, 4, 4];
  trace.source_filename = [...(trace.source_filename ?? Array(8).fill("a.nda")), "c.mpr", "c.mpr", "d.mpr", "d.mpr"];
  trace.source_hash = [...(trace.source_hash ?? Array(8).fill("a")), "c", "c", "d", "d"];
  trace.display_only_cycle = [...Array(8).fill(false), true, true, true, true];

  const timeTraces = (await assertParity(timeResult, makeSpec())).interactive;
  const curveTraces = timeTraces.filter((series) =>
    Array.isArray(series.customdata)
      && (series.customdata as unknown[][]).some((point) => point[0] === "curve only (not a counted cycle)"),
  );
  assert.equal(curveTraces.length, 2);
  assert.deepEqual(curveTraces.map((series) => series.x), [[80, 90], [100, 110]]);

  const capacityResult = makeResult();
  const capacityTrace = capacityResult.cell_traces[0];
  capacityTrace.cycle = [...capacityTrace.cycle, 0, 0];
  capacityTrace.display_only_cycle = [...Array(8).fill(false), true, true];
  capacityTrace.display_x = [...Array.from({ length: 8 }, (_, index) => index), 0, 0];
  capacityTrace.capacity_mah = [...capacityTrace.capacity_mah, 0, 0];
  capacityTrace.capacity_mah_g = [...capacityTrace.capacity_mah_g, 0, 0];
  capacityTrace.time_s = [...capacityTrace.time_s, 80, 90];
  capacityTrace.voltage_v = [...capacityTrace.voltage_v, 3.2, 3.3];
  capacityTrace.voltage_v_by_channel = { voltage: capacityTrace.voltage_v };
  capacityTrace.current_ma = [...capacityTrace.current_ma, 0, 0];
  capacityTrace.phase = [...capacityTrace.phase, "rest", "rest"];
  capacityTrace.status = [...capacityTrace.status, null, null];
  capacityTrace.source_hash = [...(capacityTrace.source_hash ?? Array(8).fill("a")), "ocv", "ocv"];
  capacityTrace.derivative_x = [...capacityTrace.derivative_x, 0, 0];
  capacityTrace.derivative_y = [...capacityTrace.derivative_y, null, null];
  const capacityTraces = (await assertParity(capacityResult, makeSpec({ x_axis: "capacity_mah" }))).interactive;
  assert.equal(capacityTraces.some((series) =>
    Array.isArray(series.customdata)
      && (series.customdata as unknown[][]).some((point) => point[0] === "curve only (not a counted cycle)"),
  ), false);
});

test("phase-aligned reset and mirrored voltage/time retain segmentation and gaps", async () => {
  for (const display_mode of ["overlap_reset", "overlap_mirror"] as const) {
    const { interactive } = await assertParity(makeResult(), makeSpec({ display_mode }));
    const primary = interactive;
    assert.equal(primary.length, 4);
    assert.deepEqual(primary[0].x, [0, 10]);
    assert.deepEqual(primary[1].x, display_mode === "overlap_mirror" ? [10, 0] : [0, 10]);
    assert.deepEqual(primary[1].y, [null, 3.2]);
    for (const trace of primary) assert.equal(trace.connectgaps, false);
  }
});

test("older traces mirror against the paired charge on either axis and in either acquisition order", async () => {
  for (const x_axis of ["time", "capacity_mah"] as const) {
    const result = makeResult();
    const sample = result.cell_traces[0];
    sample.phase = ["charge", "charge", "discharge", "discharge", "discharge", "discharge", "charge", "charge"];
    sample.time_s = [3, 7, 10, 16, 19, 27, 28, 31];
    sample.capacity_mah = [1, 5, 2, 8, 3, 11, 2, 5];
    const { interactive } = await assertParity(result, makeSpec({display_mode: "overlap_mirror", x_axis}));
    assert.deepEqual(interactive.map(t => t.x), [[0, 4], [4, -2], [3, -5], [0, 3]]);
    sample.display_only_cycle = [false, false, false, false, true, true, false, false];
    const { interactive: unmatched } = await assertParity(result, makeSpec({display_mode: "overlap_mirror", x_axis}));
    assert.ok(unmatched.every(t => !t.x.includes(-5)), "Uncounted discharge cannot borrow a positive cycle label");
  }
});

test("stacked current keeps both axes, conversions, styles and WebGL trace types", async () => {
  const { interactive } = await assertParity(makeResult(), makeSpec({
    stacked: true, current_left: "current_density", current_right: "c_rate",
  }), true);
  assert.deepEqual(interactive.find((trace) => trace.yaxis === "y2")?.y, [.5, .5, null, -.5, .5, .5, -.5, -.5]);
  assert.deepEqual(interactive.find((trace) => trace.yaxis === "y3")?.y, [1, 1, null, -1, 1, 1, -1, -1]);
  for (const trace of interactive) assert.equal(trace.type, "scattergl");
});

test("automatic voltage names never relabel stacked current", async () => {
  const spec = makeSpec({ stacked: true, current_left: "current_ma", voltage_channels: ["working_potential"] });
  spec.presentation.plot_style.series_overrides = { c1: { channel_naming: {
    enabled: true, base_name: "Specimen", labels: { voltage: "Cell", working_potential: "Cathode", counter_potential: "Anode" }, invert_electrode_labels: true,
  } } };
  const { interactive } = await assertParity(makeResult(), spec);
  assert.equal(interactive.find(trace => !trace.yaxis || trace.yaxis === "y")?.name, "Specimen — Anode");
  assert.equal(interactive.find(trace => trace.yaxis === "y2")?.name, "Cell A Current (mA)");
});

test("derivative views retain cycle/phase splits, legend, metadata and nulls", async () => {
  for (const view of ["dqdv", "dvdq"] as const) {
    const { interactive } = await assertParity(makeResult(), makeSpec({ view }));
    assert.equal(interactive.length, 4);
    assert.equal(interactive[0].meta, "charge, cycle 1");
    assert.equal(interactive[1].meta, "discharge, cycle 1");
    assert.deepEqual(interactive[1].y, [null, -2]);
    assert.equal(interactive.filter((trace) => trace.showlegend).length, 1);
  }
});

test("derivative traces split at omitted MB EIS intervals in interactive and exported plots", async () => {
  const result = makeResult();
  result.cell_traces[0].display_break_before = [1];
  const { interactive } = await assertParity(result, makeSpec({ view: "dqdv" }));
  assert.equal(interactive.length, 5);
  assert.equal(interactive[0].x.length, 1);
  assert.equal(interactive[1].x.length, 1);
  assert.equal(interactive.filter(trace => trace.showlegend).length, 1);
});

test("series/channel and analysis-sample visibility do not depend on export metadata", async () => {
  const result = makeResult();
  const hidden = makeSpec();
  hidden.presentation.hidden_series_ids = ["time_capacity:c1"];
  assert.equal((await assertParity(result, hidden)).interactive.length, 0);
  const channels = makeSpec({ voltage_channels: ["voltage", "working_potential"] });
  channels.presentation.hidden_series_ids = ["time_capacity:c1|working_potential"];
  assert.equal((await assertParity(result, channels)).interactive.length, 1);
  const unselected = makeSpec();
  unselected.selection.entries = [];
  assert.equal((await assertParity(result, unselected)).interactive.length, 0);
  const retained = await assertParity(result, unselected, false, true);
  assert.equal(retained.interactive.length, 1);
  assert.deepEqual(retained.interactive[0].cellxplorer_analysis_sample, { cell_id: 1, group_id: null, excluded: false });
});

function shadedSpec(settings: Partial<Settings> = {}) {
  const spec = makeSpec({ x_axis: "capacity_mah", ...settings });
  spec.presentation.plot_styles = { time_capacity: {
    custom_colors: { c1: "#2e86ab" },
    cycle_shading: { defaults: { ...defaultCycleShadingConfig(193), enabled: true } },
  } } as never;
  return spec;
}

test("cycle shading reuses capacity traces, shares phase colors and preserves scientific export columns", async () => {
  const spec = shadedSpec();
  const { exported, interactive } = await assertParity(makeResult(), spec);
  const baseSpec = structuredClone(spec);
  delete baseSpec.presentation.plot_styles!.time_capacity!.cycle_shading;
  const base = await assertParity(makeResult(), baseSpec);
  assert.equal(interactive.length, base.interactive.length);
  assert.equal(interactive.length, 4);
  const colors = interactive.map((trace) => trace.line!.color);
  assert.equal(colors[0], colors[1]);
  assert.equal(colors[2], colors[3]);
  assert.notEqual(colors[0], colors[2]);
  assert.deepEqual(interactive.map((trace) => trace.showlegend), base.interactive.map((trace) => trace.showlegend));
  assert.deepEqual(exported.map((trace) => trace.cellxplorer_export_columns), base.exported.map((trace) => trace.cellxplorer_export_columns));
  assert.deepEqual(interactive.map((trace) => trace.customdata), base.interactive.map((trace) => trace.customdata));
  const frozen = spec.presentation.plot_styles!.time_capacity!.cycle_shading!.defaults!;
  assert.equal(colors[2], cycleShadedColor("#2e86ab", 2, frozen));
  // Source-local cycle 1 repeats, but canonical cycle 2 receives its own shade.
  assert.equal(colors[0], cycleShadedColor("#2e86ab", 1, frozen));
});

test("navigation does not recolor a canonical cycle and palette/channel overrides regenerate shades", async () => {
  const render = await loadRenderer();
  const result = makeResult();
  const spec = shadedSpec();
  const full = render(result, spec);
  const window = structuredClone(result);
  for (const [key, value] of Object.entries(window.cell_traces[0])) {
    if (Array.isArray(value) && value.length === 8) (window.cell_traces[0] as unknown as Record<string, unknown>)[key] = value.slice(4);
  }
  const channels = window.cell_traces[0].voltage_v_by_channel!;
  for (const key of Object.keys(channels)) channels[key] = channels[key].slice(4);
  assert.deepEqual(render(window, spec).map((trace) => trace.line!.color), full.slice(2).map((trace) => trace.line!.color));
  const multi = shadedSpec({ voltage_channels: ["voltage", "working_potential"] });
  multi.presentation.plot_styles!.time_capacity!.custom_colors = { "c1|voltage": "red", "c1|working_potential": "blue" };
  const configs = multi.presentation.plot_styles!.time_capacity!.cycle_shading!;
  configs.samples = { c1: { ...configs.defaults!, reverse: true } };
  const traces = render(result, multi);
  assert.equal(traces[0].line!.color, cycleShadedColor("red", 1, configs.samples.c1));
  assert.equal(traces[1].line!.color, cycleShadedColor("blue", 1, configs.samples.c1));
  const paletteSpec = shadedSpec();
  const style = paletteSpec.presentation.plot_styles!.time_capacity!;
  style.custom_colors = {}; style.palette = "custom"; style.palette_colors = ["red"];
  const red = render(result, paletteSpec)[0].line!.color;
  style.palette_colors = ["blue"];
  assert.notEqual(render(result, paletteSpec)[0].line!.color, red);
});

test("time/current/derivative traces keep base colors; unknown and display-only cycles remain unshaded", async () => {
  const render = await loadRenderer();
  for (const settings of [{ x_axis: "time" }, { view: "dqdv" }, { view: "dvdq" }] as Partial<Settings>[]) {
    const spec = shadedSpec(settings);
    const base = structuredClone(spec);
    delete base.presentation.plot_styles!.time_capacity!.cycle_shading;
    assert.deepEqual(render(makeResult(), spec), render(makeResult(), base));
  }
  const stacked = shadedSpec({ stacked: true, current_left: "current_ma", current_right: "c_rate" });
  const baseStacked = structuredClone(stacked);
  delete baseStacked.presentation.plot_styles!.time_capacity!.cycle_shading;
  const current = (traces: RenderedTrace[]) => traces.filter((trace) => trace.yaxis === "y2" || trace.yaxis === "y3");
  assert.deepEqual(current(render(makeResult(), stacked)), current(render(makeResult(), baseStacked)));
  const unknown = makeResult();
  unknown.cell_traces[0].cycle = Array(8).fill(null);
  const unknownTraces = render(unknown, shadedSpec());
  assert.ok(unknownTraces.length > 0);
  for (const trace of unknownTraces) assert.equal(trace.line!.color, "#2e86ab");
  const displayOnly = makeResult();
  displayOnly.cell_traces[0].display_only_cycle = Array(8).fill(true);
  const displayTraces = render(displayOnly, shadedSpec());
  assert.ok(displayTraces.length > 0);
  for (const trace of displayTraces) assert.equal(trace.line!.color, "#2e86ab");
});

test("replicate-group shading resolves the group sample key and ignores inserted null break rows", async () => {
  const result = makeResult();
  const source = result.cell_traces[0];
  source.group_id = 2; source.group_name = "Group B";
  source.display_break_before = [1];
  const spec = shadedSpec();
  spec.selection.entries = [{ kind: "replicate_group", ref_id: 2 }];
  const style = spec.presentation.plot_styles!.time_capacity!;
  style.custom_colors = { g2: "red" };
  style.cycle_shading!.samples = { g2: { ...style.cycle_shading!.defaults!, reverse: true } };
  const { interactive } = await assertParity(result, spec);
  assert.equal(interactive.length, 4);
  assert.deepEqual(interactive[0].x, [0, null, 1]);
  assert.equal(interactive[0].line!.color, cycleShadedColor("red", 1, style.cycle_shading!.samples.g2));
  assert.equal(interactive[0].line!.color, interactive[1].line!.color);
});


test("exploratory voltage curves retain native backward clocks and gaps without invented cycles or current", async () => {
  const result = makeResult();
  const trace = result.cell_traces[0];
  trace.cycle = [0, 0, 0, 0];
  trace.time_s = [20, 30, 10, 20];
  trace.display_x = [20, 30, 10, 20];
  trace.display_break_before = [2];
  trace.display_only_cycle = [true, true, true, true];
  trace.voltage_v = [3, 3.1, 3.2, 3.3];
  trace.voltage_v_by_channel = { voltage: trace.voltage_v };
  trace.current_ma = [null, null, null, null];
  trace.capacity_mah = [null, null, null, null];
  trace.capacity_mah_g = [null, null, null, null];
  // The standard compact consecutive-Time response deliberately omits phase.
  trace.phase = [];
  trace.status = ["Unverified", "Unverified", "Unverified", "Unverified"];
  trace.derivative_x = [null, null, null, null];
  trace.derivative_y = [null, null, null, null];
  trace.source_cycle = [1, 1, 2, 2];
  trace.source_position = [1, 1, 1, 1];
  trace.source_filename = ["exploratory.mpr", "exploratory.mpr", "exploratory.mpr", "exploratory.mpr"];
  trace.source_hash = ["explore", "explore", "explore", "explore"];
  const { interactive, exported } = await assertParity(result, makeSpec());
  assert.equal(interactive.length, 1);
  assert.deepEqual(interactive[0].x, [20, 30, null, 10, 20]);
  assert.deepEqual(interactive[0].y, [3, 3.1, null, 3.2, 3.3]);
  assert.ok((interactive[0].customdata as unknown[][]).filter((_item, index) => (interactive[0].y as unknown[])[index] != null).every((item) => item[0] === "curve only (not a counted cycle)"));
  const current = exported[0].cellxplorer_export_columns?.find((column) => column.header === "Current (mA)");
  assert.ok(!current || current.values.every((value) => value == null));
});

test("overlap excludes an unverified native clock and a discharge without a measured origin", async () => {
  const result = makeResult();
  const trace = result.cell_traces[0];
  trace.display_only_cycle = trace.cycle.map(() => true);
  trace.phase = trace.cycle.map(() => "unverified");
  trace.display_x = trace.time_s;
  for (const display_mode of ["overlap_reset", "overlap_mirror"] as const) {
    const { interactive } = await assertParity(result, makeSpec({ display_mode, stacked: true }));
    assert.equal(interactive.length, 0);
  }
  trace.phase.fill("discharge");
  trace.display_x = trace.cycle.map(() => null);
  const { interactive } = await assertParity(result, makeSpec({ display_mode: "overlap_mirror", stacked: true }));
  assert.equal(interactive.length, 0);
});

test("declared CP loop breaks reach all three interactive and exported voltage channels", async () => {
  const result = makeResult();
  const trace = result.cell_traces[0];
  trace.cycle = Array(8).fill(1);
  trace.time_s = [0, 1, 1000, 1001, 1002, 1003, 1004, 1005];
  trace.display_x = trace.time_s;
  // A long interval inside a loop stays connected; the ordinary interval
  // at the explicit source loop boundary is disconnected.
  trace.display_break_before = [4];
  trace.voltage_v = [3, 3.1, 3.2, 3.3, 3.4, 3.5, 3.6, 3.7];
  trace.voltage_v_by_channel = {
    voltage: trace.voltage_v,
    working_potential: trace.voltage_v.map(v => (v as number) - 1),
    counter_potential: Array(8).fill(-1),
  };
  trace.current_ma = Array(8).fill(2);
  trace.phase = Array(8).fill("charge");
  trace.status = Array(8).fill("CC_Chg");
  trace.source_position = Array(8).fill(1);
  trace.source_filename = Array(8).fill("cp.mpr");
  trace.source_hash = Array(8).fill("cp");
  const { interactive } = await assertParity(result, makeSpec({
    voltage_channels: ["voltage", "working_potential", "counter_potential"],
  }));
  assert.equal(interactive.length, 3);
  for (const rendered of interactive) {
    assert.deepEqual(rendered.x, [0, 1, 1000, 1001, null, 1002, 1003, 1004, 1005]);
    assert.equal((rendered.y as unknown[]).filter(v => v != null).length, 8);
  }
});

test("current scales follow each plot and quantity through save, reset and unstacking", async () => {
  const render = await loadRenderer();
  let spec = makeSpec({ current_left: "current_ma", current_right: "c_rate" });
  for (const tab of ["cycles", "time_capacity"] as const) writeScopedStyle(spec, tab, style => {
    Object.assign(style.y2_axis, { mode: "manual", min: 86, max: 101 });
  });
  const result = makeResult();
  result.cell_traces[0].current_ma = [100, 0, null, -100, 100, 0, -100, -100];
  const change = (patch: Partial<Settings>) => {
    const old = spec.computation.time_capacity!, next = { ...old, ...patch };
    changeTimeAxes(spec, old, next);
    spec.computation.time_capacity = next;
  };
  const layout = (live = false) => axesLayout(result, spec, render(result, spec, live, live, !live));
  const style = () => currentPlotStyle(spec, "time_capacity");
  change({ stacked: true });
  assert.equal(style().y2_axis.mode, "auto");
  assert.deepEqual(layout(true).yaxis2?.range, [-108, 108]);
  assert.deepEqual(layout().yaxis3?.range, [-54, 54]);
  writeScopedStyle(spec, "time_capacity", s => Object.assign(s.y2_axis, { mode: "manual", min: -5, max: 20 }));
  spec = JSON.parse(JSON.stringify(spec));
  assert.deepEqual(layout().yaxis2?.range, [-5, 20]);
  assert.deepEqual(layout().yaxis3?.range, [-54, 54]);
  change({ current_left: "current_density" });
  assert.deepEqual(layout().yaxis2?.range, [-27, 27]);
  change({ current_left: "current_ma" });
  assert.deepEqual(layout().yaxis2?.range, [-5, 20]);
  change({ stacked: false });
  assert.deepEqual(style().y2_axis, currentPlotStyle(spec, "cycles").y2_axis);
  change({ stacked: true });
  assert.deepEqual(layout().yaxis2?.range, [-5, 20]);
  change({ view: "charge_balance" });
  assert.equal(style().y2_axis.mode, "auto");
  const current = [{ yaxis: "y2", x: [1, 2, 3], y: [-100, 0, 100] }];
  assert.deepEqual(axesLayout(result, spec, current).yaxis2?.range, [-108, 108]);
  writeScopedStyle(spec, "time_capacity", s => Object.assign(s.x_axis, { mode: "manual", min: 1.5, max: 2.5 }));
  assert.deepEqual(axesLayout(result, spec, current).yaxis2?.range, [-0.01, 0.01]);
  assert.equal(axesLayout(result, spec, []).yaxis2?.range, undefined);
});
