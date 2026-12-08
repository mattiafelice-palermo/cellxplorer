import assert from "node:assert/strict";
import test from "node:test";
import { fileURLToPath } from "node:url";

import type { AnalysisSpec, TimeCapacityResult, TimeCapacityTrace } from "../src/api.ts";
import {
  DERIVED_CV_CURRENT_LABEL,
  convertDerivedCvCurrent,
  derivedCvCurrentLabel,
  derivedCvCurrentValues,
  traceHasDerivedCvCurrent,
} from "../src/features/analyses/editor/families/time-capacity/timeCapacityDerivedCurrent.ts";
import { consecutiveTimeCapacityExportColumns } from "../src/features/analyses/editor/families/time-capacity/timeCapacityDataExport.ts";
import { mergeTimeCapacityRefinementChunks } from "../src/features/analyses/editor/families/time-capacity/timeCapacityRefinementPolicy.ts";
import { timeCapacityCurrentSeriesDescriptors } from "../src/features/analyses/editor/plotting/seriesStyling.ts";
import { DEFAULT_PLOT_STYLE } from "../src/features/analyses/editor/plotting/plotStyle.ts";

// Spec 131 Part A: BioLogic CV current reconstructed from ΔQ/Δt is display and export only,
// carried beside the recorded current with its origin named wherever it appears.

const config = {
  view: "voltage_current",
  x_axis: "time",
  time_unit: "s",
  display_mode: "consecutive",
  stacked: true,
  current_left: "current_ma",
  current_right: "none",
  electrode_area_cm2: null,
  voltage_channel: "voltage",
  voltage_channels: ["voltage"],
} as const;

function makeSpec(): AnalysisSpec {
  return {
    selection: { entries: [{ kind: "cell", ref_id: 1 }], exclusions: [], hidden_replicate_group_ids: [] },
    computation: { time_capacity: config },
    presentation: { hidden_series_ids: [], show_individual_cells: true, plot_styles: { time_capacity: structuredClone(DEFAULT_PLOT_STYLE) } },
    aggregation: { min_n_for_band: 2 },
  } as unknown as AnalysisSpec;
}

// CC charge (recorded), the CC-to-CV transition, two derived CV intervals, a rest, then a second hold.
function makeTrace(): TimeCapacityTrace {
  return {
    cell_id: 1, cell_name: "Cell 217-like", label: "Cell 217-like", group_id: null, group_name: null,
    excluded: false, active_mass_mg: null, nominal_capacity_mah: 2, electrode_area_cm2: 4,
    cycle: [0, 0, 0, 0, 0, 0, 0, 0, 0],
    display_x: [0, 30, 60, 70, 76, 90, 120, 130, 130.0002],
    time_s: [0, 30, 60, 70, 76, 90, 120, 130, 130.0002],
    capacity_mah: [], capacity_mah_g: [],
    voltage_v: [1.6, 1.8, 1.9, 1.9, 1.9, 1.4, 1.9, 1.9, 1.9],
    current_ma: [1, 1, null, null, null, 0, null, null, null],
    derived_cv_current_ma: [null, null, null, 0.733, 0.49, null, null, 0.3, 0.187],
    phase: ["charge", "charge", "charge", "charge", "charge", "rest", "charge", "charge", "charge"],
    status: [], derivative_x: [], derivative_y: [],
    sources: [{ position: 1, filename: "a.mpr", hash: "h" }], source_index: [0, 0, 0, 0, 0, 0, 0, 0, 0],
    source_boundary_indices: [], display_sampled: false, display_break_before: [],
  } as unknown as TimeCapacityTrace;
}

function makeResult(trace = makeTrace()): TimeCapacityResult {
  return {
    computed_at: "2026-12-08T00:00:00Z", type: "time_capacity", parser_version: "test", calc_version: "test",
    current_parser_version: "test", current_calc_version: "test", settings: config, cell_traces: [trace], badges: [],
  } as unknown as TimeCapacityResult;
}

test("origin label and unit conversion match the recorded current's quantities", () => {
  assert.equal(DERIVED_CV_CURRENT_LABEL, "CV current, interval average from ΔQ/Δt");
  assert.equal(derivedCvCurrentLabel("current_ma"), "CV current, interval average from ΔQ/Δt (mA)");
  assert.equal(derivedCvCurrentLabel("current_density"), "CV current, interval average from ΔQ/Δt (mA/cm2)");
  assert.equal(convertDerivedCvCurrent(0.5, "current_density", 4, 2), 0.125);
  assert.equal(convertDerivedCvCurrent(0.5, "c_rate", 4, 2), 0.25);
  assert.equal(convertDerivedCvCurrent(0.5, "c_rate", 4, null), null);
  assert.equal(convertDerivedCvCurrent(null, "current_ma", 4, 2), null);
  assert.equal(traceHasDerivedCvCurrent(makeTrace()), true);
  assert.equal(traceHasDerivedCvCurrent(makeTrace(), [0, 1, 5]), false);
  assert.deepEqual(derivedCvCurrentValues(makeTrace(), "current_ma", null, [3, 4, 5]), [0.733, 0.49, null]);
});

test("a zoomed window inside one hold still gets its current-panel series", () => {
  const inside = { ...makeTrace(), current_ma: [null, null], derived_cv_current_ma: [0.733, 0.49], cycle: [0, 0], phase: ["charge", "charge"] };
  const descriptors = timeCapacityCurrentSeriesDescriptors(inside as never, config);
  assert.equal(descriptors.length, 1);
  assert.equal(descriptors[0].measure, "current_ma");
  const none = { ...inside, derived_cv_current_ma: undefined };
  assert.deepEqual(timeCapacityCurrentSeriesDescriptors(none as never, config), []);
});

test("data export puts the derived column beside the recorded one, never inside it", () => {
  const columns = consecutiveTimeCapacityExportColumns(makeResult(), makeSpec(), config as never, structuredClone(DEFAULT_PLOT_STYLE), null)!;
  const recorded = columns.find((column) => column.header.endsWith("| Current (mA)"))!;
  const derived = columns.find((column) => column.header.endsWith(`| ${DERIVED_CV_CURRENT_LABEL} (mA)`))!;
  assert.ok(recorded && derived);
  assert.deepEqual(recorded.values, [1, 1, null, null, null, 0, null, null, null]);
  assert.deepEqual(derived.values, [null, null, null, 0.733, 0.49, null, null, 0.3, 0.187]);
  // A range that excludes every hold exports no derived column.
  const outside = consecutiveTimeCapacityExportColumns(makeResult(), makeSpec(), config as never, structuredClone(DEFAULT_PLOT_STYLE), [0, 40])!;
  assert.equal(outside.some((column) => column.header.includes(DERIVED_CV_CURRENT_LABEL)), false);
});

test("refinement merges keep the optional derived array row-aligned", () => {
  const withDerived = makeResult();
  const withoutTrace = { ...makeTrace() } as Record<string, unknown>;
  delete withoutTrace.derived_cv_current_ma;
  const without = makeResult(withoutTrace as unknown as TimeCapacityTrace);
  const merged = mergeTimeCapacityRefinementChunks([without, withDerived] as never)!;
  const trace = merged.cell_traces[0];
  assert.equal(trace.derived_cv_current_ma!.length, trace.cycle.length);
  assert.deepEqual(trace.derived_cv_current_ma!.slice(0, 9), Array(9).fill(null));
  const reverse = mergeTimeCapacityRefinementChunks([withDerived, without] as never)!.cell_traces[0];
  assert.equal(reverse.derived_cv_current_ma!.length, reverse.cycle.length);
  assert.equal(reverse.derived_cv_current_ma![8], 0.187);
});

let card: Promise<Record<string, any>> | undefined;
function loadCard(): Promise<Record<string, any>> {
  card ??= (async () => {
    const { createServer } = await import("vite");
    const virtual = "virtual:spec-131-stub:";
    const server = await createServer({
      root: fileURLToPath(new URL("../", import.meta.url)),
      configFile: false,
      plugins: [{
        name: "spec-131-stubs",
        enforce: "pre" as const,
        resolveId(id: string) {
          if (id === "plotly.js-dist-min") return virtual + "plotly";
          if (id.replaceAll("\\", "/").endsWith("/components/Plot")) return virtual + "plot";
          return undefined;
        },
        load(id: string) {
          if (id === virtual + "plotly") return "export default {};";
          if (id === virtual + "plot") return "export default ()=>null;";
          return undefined;
        },
      }],
      optimizeDeps: { exclude: ["plotly.js-dist-min"] },
      ssr: { noExternal: ["plotly.js-dist-min"] },
      server: { middlewareMode: true },
      appType: "custom",
      logLevel: "error",
    });
    try {
      return await server.ssrLoadModule("/src/features/analyses/editor/families/time-capacity/TimeCapacityPlotCard.tsx");
    } finally {
      await server.close();
    }
  })();
  return card;
}

test("the current panel draws the derived current as its own labelled series at the right time", async () => {
  const { timeCapacityTracesForResult } = await loadCard();
  const traces = timeCapacityTracesForResult(makeResult(), makeSpec()) as (Plotly.Data & Record<string, any>)[];
  const derived = traces.filter((trace) => String(trace.name).includes(DERIVED_CV_CURRENT_LABEL));
  assert.equal(derived.length, 1);
  const [series] = derived;
  assert.equal(series.yaxis, "y2");
  assert.match(String(series.hovertemplate), /CV current, interval average from ΔQ\/Δt: %\{y:\.4f\} mA/);
  const recordedSeries = traces.find((trace) => trace.yaxis === "y2" && !String(trace.name).includes(DERIVED_CV_CURRENT_LABEL))!;
  // Review round 2 (L7): the sample's current appearance, not a fixed solid line with markers.
  assert.equal(series.mode, recordedSeries.mode);
  assert.equal(series.mode, "lines", "markers hidden by default, as the style guide sets");
  assert.deepEqual(series.line, recordedSeries.line);
  assert.deepEqual(series.marker, recordedSeries.marker);
  const points = (series.y as (number | null)[]).map((value, index) => [series.x[index], value]).filter(([, value]) => value !== null);
  assert.deepEqual(points, [[70, 0.733], [76, 0.49], [130, 0.3], [130.0002, 0.187]]);
  // The two holds are separated by a gap, and the recorded series keeps its own rows.
  const holdGap = (series.y as (number | null)[]).slice((series.x as number[]).indexOf(76) + 1, (series.x as number[]).indexOf(130));
  assert.ok(holdGap.some((value) => value === null));
  const recorded = traces.find((trace) => trace.yaxis === "y2" && !String(trace.name).includes(DERIVED_CV_CURRENT_LABEL))!;
  assert.deepEqual((recorded.y as (number | null)[]).filter((value) => value !== null), [1, 1, 0]);
});

test("review round 2 L7: the derived series follows the sample's Series appearance", async () => {
  const { timeCapacityTracesForResult } = await loadCard();
  const plain = timeCapacityTracesForResult(makeResult(), makeSpec()) as (Plotly.Data & Record<string, any>)[];
  const currentKey = plain.find((trace) => String(trace.name).includes(DERIVED_CV_CURRENT_LABEL))!.legendgroup as string;
  const spec = makeSpec() as any;
  spec.presentation.plot_styles.time_capacity.series_overrides = {
    [currentKey]: { line_dash: "longdash", line_width: 3, marker_mode: "lines_points", marker_size: 9 },
  };
  const traces = timeCapacityTracesForResult(makeResult(), spec) as (Plotly.Data & Record<string, any>)[];
  const derived = traces.find((trace) => String(trace.name).includes(DERIVED_CV_CURRENT_LABEL))!;
  const recorded = traces.find((trace) => trace.yaxis === "y2" && !String(trace.name).includes(DERIVED_CV_CURRENT_LABEL))!;
  assert.equal(derived.mode, "lines+markers");
  assert.equal(derived.line.dash, "longdash");
  assert.equal(derived.line.width, 3);
  assert.equal(derived.marker.size, 9);
  assert.deepEqual([derived.mode, derived.line, derived.marker], [recorded.mode, recorded.line, recorded.marker]);
});
