/**
 * Deterministic inputs for the series-colour characterisation (spec 120, T1).
 *
 * Every case drives a production trace builder. Keep the cases small and explicit: the recorded
 * baseline is only useful if a reader can tell why a line has its colour.
 */
import type { AnalysisSpec, PlotStyle, SelectionEntry } from "../../src/api.ts";
import { normalizePlotStyle } from "../../src/features/analyses/editor/plotting/plotStyle.ts";
import type { FamilyRenderers } from "./familyTraceRenderers.ts";

export type Family = keyof FamilyRenderers;
type Sample = { cell: number; group?: number };

export const TAB = {
  cycles: "cycles", timeCapacity: "time_capacity", steps: "steps",
  dcir: "dcir", chargeability: "chargeability", crate: "crate",
} as const;

export const cellEntry = (id: number): SelectionEntry => ({ kind: "cell", ref_id: id });
export const groupEntry = (id: number): SelectionEntry => ({ kind: "replicate_group", ref_id: id });

/** Members of the two fixture groups, in replicate position order. */
export const GROUPS: Record<number, number[]> = { 7: [11, 12], 8: [13, 14] };

export function samplesFor(entries: readonly SelectionEntry[]): Sample[] {
  return entries.flatMap((entry): Sample[] => entry.kind === "cell"
    ? [{ cell: entry.ref_id }]
    : (GROUPS[entry.ref_id] ?? []).map((cell) => ({ cell, group: entry.ref_id })));
}

export interface CaseOptions {
  entries?: SelectionEntry[];
  style?: Partial<PlotStyle>;
  presentation?: Record<string, unknown>;
  computation?: Record<string, unknown>;
  hideCells?: number[];
  hideGroups?: number[];
  hideSeries?: string[];
  colorSlots?: Record<string, number>;
  /** Fixture switches. They shape the result and never reach the spec. */
  missing?: number[];
  unbalanced?: number[];
  lines?: [string, number][];
  emptyLines?: string[];
}

export function makeSpec(family: Family, options: CaseOptions = {}): AnalysisSpec {
  const entries = options.entries ?? [cellEntry(1), cellEntry(2), cellEntry(3)];
  return {
    selection: {
      entries,
      exclusions: (options.hideCells ?? []).map((cell) => {
        const group = samplesFor(entries).find((item) => item.cell === cell)?.group;
        return { cell_id: cell, entry_kind: group ? "replicate_group" : "cell", entry_ref_id: group ?? cell };
      }),
      hidden_replicate_group_ids: options.hideGroups ?? [],
    },
    ...(options.colorSlots ? { color_slots: options.colorSlots } : {}),
    protocol_segments: [],
    dcir_segments: [],
    computation: {
      formation_cycles: 0,
      steps: { series: linesFor(entries, options).map(([id, cell]) => ({ id, cell_id: cell, segment_id: "segment" })) },
      dcir: { series: linesFor(entries, options).map(([id, cell]) => ({ id, cell_id: cell, segment_id: "segment" })) },
      time_capacity: {
        x_axis: "time", time_unit: "s", display_mode: "consecutive", view: "voltage_current",
        voltage_channels: ["voltage"], stacked: false, current_left: "current_ma", current_right: "none",
        ...options.computation,
      },
    },
    aggregation: { mode: "replicate_mean", min_n_for_band: 2 },
    presentation: {
      quantity: "discharge_capacity", ce_overlay: false, show_individual_cells: true, legend: true,
      hide_diagnostic_cycles: false, reindex_diagnostic_cycles: false,
      ...options.presentation,
      hidden_series_ids: options.hideSeries ?? [],
      plot_styles: { [TAB[family]]: normalizePlotStyle(options.style) },
    },
  } as unknown as AnalysisSpec;
}

const label = (cell: number) => "Cell " + cell;

function linesFor(entries: readonly SelectionEntry[], options: CaseOptions): [string, number][] {
  return options.lines ?? samplesFor(entries).map(({ cell }): [string, number] => ["line-" + cell, cell]);
}

export function makeResult(family: Family, options: CaseOptions = {}): unknown {
  const missing = new Set(options.missing ?? []);
  const entries = (options.entries ?? [cellEntry(1), cellEntry(2), cellEntry(3)])
    .filter((entry) => !(entry.kind === "cell" && missing.has(entry.ref_id)));
  const samples = samplesFor(entries);
  if (family === "cycles") {
    return {
      quantities: [{ key: "discharge_capacity", column: "capacity", label: "Capacity" }],
      aggregates: entries.filter((entry) => entry.kind === "replicate_group").map(({ ref_id: id }) => ({
        group_id: id, group_name: "Group " + id, x: [1, 2],
        quantities: {
          capacity: { mean: [1, 2], band_low: [0.8, 1.8], band_high: [1.2, 2.2], n: [2, 2] },
          coulombic_efficiency_pct: { mean: [98, 99], band_low: [97, 98], band_high: [99, 100], n: [2, 2] },
        },
      })),
      cell_series: samples.map(({ cell, group }) => ({
        cell_id: cell, cell_name: label(cell), label: label(cell),
        group_id: group ?? null, group_name: group ? "Group " + group : null, excluded: false, x: [1, 2],
        quantities: { capacity: [1, 2], coulombic_efficiency_pct: [98, 99] },
      })),
    };
  }
  if (family === "timeCapacity") {
    const unbalanced = new Set(options.unbalanced ?? []);
    return {
      badges: [],
      settings: {},
      cell_traces: samples.map(({ cell, group }) => ({
        cell_id: cell, cell_name: label(cell), label: label(cell),
        group_id: group ?? null, group_name: group ? "Group " + group : null, excluded: false,
        active_mass_mg: 10, nominal_capacity_mah: 2, electrode_area_cm2: 4,
        cycle: [1, 1, 1, 1], time_s: [0, 10, 20, 30], display_x: [0, 10, 20, 30],
        capacity_mah: [0, 1, 0, 1], capacity_mah_g: [0, 100, 0, 100],
        voltage_v: [3, 4, 3.9, 3.2],
        voltage_v_by_channel: {
          voltage: [3, 4, 3.9, 3.2], working_potential: [3.2, 4.2, 4, 3.4], counter_potential: [0.2, 0.2, 0.1, 0.2],
        },
        current_ma: [2, 2, -2, -2], phase: ["charge", "charge", "discharge", "discharge"],
        status: [null, null, null, null],
        derivative_x: [3, 4, 4, 3], derivative_y: [1, 2, -2, -1],
        ...(unbalanced.has(cell) ? {} : { charge_balance_mah: [0, 1, 0, -1] }),
      })),
    };
  }
  const lines = linesFor(entries, options);
  const empty = new Set(options.emptyLines ?? []);
  if (family === "steps") {
    return {
      cell_series: lines.map(([id, cell]) => ({
        series_id: id, cell_id: cell, cell_name: label(cell), label: id, segment_id: "segment",
        n_blocks: empty.has(id) ? 0 : 2, x_occurrence: [1, 2], x_cycle: [1, 2], x_time: [1, 2],
        quantities: { charge_time_h: [1, 2] },
      })),
    };
  }
  if (family === "dcir") {
    return {
      cell_series: lines.map(([id, cell]) => ({
        series_id: id, cell_id: cell, cell_name: label(cell), label: id, segment_id: "segment",
        n_measurements: empty.has(id) ? 0 : 2, x_occurrence: [1, 2], x_cycle: [1, 2], x_time: [1, 2],
        direction: "charge", c_rate: 1, current_ma: 2,
        quantities: { dcir_mohm: [1, 2], dcir_change_pct: [0, 100] },
      })),
    };
  }
  if (family === "chargeability") {
    return {
      cells: [],
      matches: lines.map(([id, cell]) => ({
        id, cell_id: cell, cell_name: label(cell), label: id, cycle: 1,
        initial_soc_pct: 10, final_soc_pct: 80, observed_final_soc_pct: 80, current_ceiling_c: 1, current_ceiling_ma: 2,
        target_voltage_v: 4, mode: "cccv", occurrence: 1, step_index: 1, duration_s: 10, delivered_capacity_mah: 1,
        actual_peak_current_ma: 2, actual_peak_c_rate: 1, reference_capacity_mah: 2,
        x: {
          time_s: [1, 2], soc_pct: empty.has(id) ? [null, null] : [10, 80],
          capacity_mah: [1, 2], capacity_mah_g: [1, 2], capacity_mah_cm2: [1, 2],
        },
        y: { current_ma: [1, 2], c_rate: [1, 2], current_ma_g: [1, 2], current_ma_cm2: [1, 2] },
      })),
    };
  }
  const cells = [...new Set(samples.map(({ cell }) => cell))];
  return {
    cells: [],
    selection_contexts: samples.map(({ cell, group }) => ({
      cell_id: cell, entry_kind: group ? "replicate_group" : "cell", entry_ref_id: group ?? cell,
    })),
    blocks: cells.flatMap((cell) => (["charge", "discharge"] as const).map((direction) => ({
      id: "b" + cell + "-" + direction, family: direction, cell_id: cell, cell_name: label(cell), label: label(cell),
      points: [0.1, 1].map((rate_c) => ({ rate_c, capacity_mah: 2, retention_pct: 100 })),
    }))),
    comparison: {
      points: cells.flatMap((cell) => [0.1, 1].map((rate_c) => ({ cell_id: cell, rate_c, asymmetry_ratio: 1 }))),
    },
  };
}

const three = [cellEntry(1), cellEntry(2), cellEntry(3)];
const twelve = Array.from({ length: 12 }, (_, index) => cellEntry(index + 1));
const mixed = [groupEntry(7), groupEntry(8), cellEntry(1)];
const cellFirst = [cellEntry(1), groupEntry(7), cellEntry(2)];
const CE = { ce_overlay: true };
const CHANNELS = { voltage_channels: ["voltage", "working_potential", "counter_potential"] };
const BALANCE = { view: "charge_balance", stacked: true, balance: { unit: "mah", show_voltage: true } };
const secondary: Partial<PlotStyle> = { ce_palette_mode: "secondary", ce_palette_colors: ["#111111", "#222222", "#333333"] };
const generate: Partial<PlotStyle> = { palette_overflow_mode: "generate" };
const rule = (field: string, operator: string, value: string, style: object) =>
  ({ series_rules: [{ id: "r", enabled: true, field, operator, value, style }] }) as unknown as Partial<PlotStyle>;

type Case = { family: Family; options: CaseOptions; args?: unknown[] };
export const CASES: Record<string, Case> = {};
const add = (name: string, family: Family, options: CaseOptions, args?: unknown[]) => {
  CASES[name] = { family, options, ...(args ? { args } : {}) };
};

add("cycles: cells", "cycles", { entries: three });
add("cycles: cells, CE match", "cycles", { entries: three, presentation: CE });
add("cycles: cells, CE secondary", "cycles", { entries: three, presentation: CE, style: secondary });
add("cycles: cells, CE single", "cycles", { entries: three, presentation: CE, style: { ce_palette_mode: "single", ce_single_color: "#495057" } });
add("cycles: cells, CE linked", "cycles", { entries: three, presentation: CE, style: { link_secondary_colors: true, series_overrides: { c2: { color: "#ff00ff" } } } });
add("cycles: cells, CE custom", "cycles", { entries: three, presentation: CE, style: { ce_custom_colors: { c2: "#abcdef" } } });
add("cycles: cells, compact", "cycles", { entries: three, presentation: CE }, [true]);
add("cycles: groups", "cycles", { entries: [groupEntry(7), groupEntry(8)] });
add("cycles: groups, no members", "cycles", { entries: [groupEntry(7), groupEntry(8)], presentation: { show_individual_cells: false } });
add("cycles: groups then cell", "cycles", { entries: mixed });
add("cycles: groups then cell, compact", "cycles", { entries: mixed }, [true]);
add("cycles: groups then cell, CE match", "cycles", { entries: mixed, presentation: CE });
add("cycles: groups then cell, CE secondary", "cycles", { entries: mixed, presentation: CE, style: secondary });
add("cycles: cell before group", "cycles", { entries: cellFirst });
add("cycles: cell alone and in a group", "cycles", { entries: [groupEntry(7), cellEntry(11)], presentation: CE });
add("cycles: twelve, repeat", "cycles", { entries: twelve });
add("cycles: twelve, generate", "cycles", { entries: twelve, style: generate });
add("cycles: custom colours", "cycles", { entries: three, style: { custom_colors: { c2: "#abcdef" } } });
add("cycles: override beats rule", "cycles", { entries: three, style: { ...rule("label", "contains", "Cell", { color: "#00ffff", line_dash: "dash" }), series_overrides: { c1: { color: "#ff00ff", opacity: 0.5 } } } });
add("cycles: hidden first cell", "cycles", { entries: three, hideCells: [1], presentation: CE });
add("cycles: hidden first group", "cycles", { entries: mixed, hideGroups: [7] });
add("cycles: hidden series", "cycles", { entries: three, hideSeries: ["cycles:c1"] });
add("cycles: missing cell", "cycles", { entries: three, missing: [1] });

add("time-capacity: cells", "timeCapacity", { entries: three });
add("time-capacity: groups then cell", "timeCapacity", { entries: mixed });
add("time-capacity: cell before group", "timeCapacity", { entries: cellFirst });
add("time-capacity: twelve, repeat", "timeCapacity", { entries: twelve });
add("time-capacity: twelve, generate", "timeCapacity", { entries: twelve, style: generate });
add("time-capacity: three channels", "timeCapacity", { entries: three, computation: CHANNELS });
add("time-capacity: three channels, stacked", "timeCapacity", { entries: three, computation: { ...CHANNELS, stacked: true } });
add("time-capacity: three channels, custom sample", "timeCapacity", { entries: three, computation: CHANNELS, style: { custom_colors: { c2: "#abcdef" } } });
add("time-capacity: one channel, working", "timeCapacity", { entries: three, computation: { voltage_channels: ["working_potential"] } });
add("time-capacity: stacked, both axes", "timeCapacity", { entries: three, computation: { stacked: true, current_right: "c_rate" } });
add("time-capacity: stacked, overridden voltage", "timeCapacity", { entries: three, computation: { stacked: true }, style: { series_overrides: { c2: { color: "#ff00ff" } } } });
add("time-capacity: dQ/dV", "timeCapacity", { entries: three, computation: { view: "dqdv" } });
add("time-capacity: dV/dQ groups", "timeCapacity", { entries: mixed, computation: { view: "dvdq" } });
add("time-capacity: charge balance", "timeCapacity", { entries: three, computation: BALANCE });
add("time-capacity: charge balance, first unusable", "timeCapacity", { entries: three, computation: BALANCE, unbalanced: [1] });
add("time-capacity: rule on one group member", "timeCapacity", { entries: mixed, style: rule("cell_name", "equals", "Cell 12", { color: "#00ffff" }) });
add("time-capacity: custom colours", "timeCapacity", { entries: three, style: { custom_colors: { c2: "#abcdef" } } });
add("time-capacity: hidden first cell, live", "timeCapacity", { entries: three, hideCells: [1] }, [false, true, false]);
add("time-capacity: hidden first cell, preview", "timeCapacity", { entries: three, hideCells: [1] });
add("time-capacity: hidden first group, preview", "timeCapacity", { entries: mixed, hideCells: [11, 12], hideGroups: [7] });
add("time-capacity: hidden series", "timeCapacity", { entries: three, hideSeries: ["time_capacity:c1"] });
add("time-capacity: missing cell", "timeCapacity", { entries: three, missing: [1] });

for (const family of ["steps", "dcir", "chargeability", "crate"] as const) {
  add(family + ": cells", family, { entries: three });
  add(family + ": unsorted selection", family, { entries: [cellEntry(3), cellEntry(1), cellEntry(2)] });
  add(family + ": groups then cell", family, { entries: mixed });
  add(family + ": twelve, repeat", family, { entries: twelve });
  add(family + ": twelve, generate", family, { entries: twelve, style: generate });
  add(family + ": hidden first cell", family, { entries: three, hideCells: [1] });
  if (family === "crate") continue;
  add(family + ": several lines per cell", family, { entries: three, lines: [["a", 1], ["b", 1], ["c", 2], ["d", 3]] });
  add(family + ": custom colours", family, { entries: three, style: { custom_colors: { [family + "-line-2"]: "#abcdef" } } });
  add(family + ": hidden line", family, { entries: three, hideSeries: [family === "chargeability" ? "chargeability-line-1" : "line-1"] });
  add(family + ": first line empty", family, { entries: three, emptyLines: ["line-1"] });
}
add("crate: asymmetry", "crate", { entries: three, presentation: { rate_capability_view: { y_axis: "asymmetry_ratio" } } });
add("crate: charge only", "crate", { entries: three, presentation: { rate_capability_view: { show_charge: true, show_discharge: false } } });
add("crate: custom cell and block colours", "crate", { entries: three, style: { custom_colors: { "rate-capability-cell-1": "#abcdef", "rate-capability-b2-charge": "#fedcba" } } });
add("crate: hidden block", "crate", { entries: three, hideSeries: ["rate-capability-b1-charge"] });

export function render(renderers: FamilyRenderers, { family, options, args = [] }: Case) {
  return renderers[family](makeResult(family, options), makeSpec(family, options), ...args);
}

/** One line of appearance per distinct drawn stroke, in draw order. */
export function appearance(traces: Record<string, any>[]): string[] {
  const show = (value: unknown) => (value === undefined || value === null ? "-" : String(value));
  return [...new Set(traces.map((trace) => [
    show(trace.name),
    "axis=" + show(trace.yaxis ?? "y"),
    "colour=" + show(trace.line?.color),
    "fill=" + show(trace.fillcolor),
    "opacity=" + show(trace.opacity),
    "width=" + show(trace.line?.width),
    "dash=" + show(trace.line?.dash),
    "shape=" + show(trace.line?.shape),
    "mode=" + show(trace.mode),
    "marker=" + [trace.marker?.color, trace.marker?.size, trace.marker?.symbol].map(show).join("/"),
  ].join(" ")))];
}
