import type { AnalysisSpec, PlotStyle, ShadeScale, TimeCapacityTrace } from "../../../../api";
import tinycolor from "tinycolor2";

export const SHADE_LABELS: Record<string, string> = {
  cycle: "Cycle number",
  time_min: "Test time (min)", time_s: "Test time (s)", time_h: "Test time (h)", time_d: "Test time (d)",
  half_cycle_mah: "Half-cycle capacity (mAh)",
  charge_throughput_mah: "Total charge throughput (mAh)",
  charge_balance_mah: "Charge balance (mAh)", estimated_soc_pct: "Estimated SOC (%)",
  voltage: "Cell voltage (V)", working_potential: "Working-electrode potential (V)",
  counter_potential: "Counter-electrode potential (V)",
  current_ma: "Current (mA)", current_density: "Current density (mA/cm²)", c_rate: "C-rate (C)",
  capacity_mah: "Recorded phase capacity (mAh)", capacity_mah_g: "Specific capacity (mAh/g)",
  capacity_mah_cm2: "Areal capacity (mAh/cm²)",
  dqdv: "dQ/dV (mAh/V)", dvdq: "dV/dQ (V/mAh)",
  dqdv_specific: "Specific dQ/dV (mAh/g/V)", dvdq_specific: "Specific dV/dQ (V/(mAh/g))",
  source_cycle: "Source cycle number", source_position: "Source file number", step: "Step number",
};

export function shadeLabel(id: string): string {
  if (id.startsWith("coord:")) {
    const [, mode, axis] = id.split(":");
    const suffix = mode === "consecutive" ? "from test start" : mode === "overlap_mirror" ? "on mirrored half-cycles" : "on reset half-cycles";
    const unit = SHADE_LABELS[axis]?.match(/\((.+)\)/)?.[1] ?? "";
    return `${axis.startsWith("time_") ? "Time" : "Capacity"} ${suffix} (${unit})`;
  }
  return SHADE_LABELS[id] ?? id.replace(/^raw\./, "");
}

export function shadeCoordinate(spec: AnalysisSpec): string | undefined {
  const cfg = spec.computation.time_capacity;
  if (!cfg || cfg.view !== "voltage_current") return undefined;
  const axis = cfg.x_axis === "time" ? `time_${cfg.time_unit}` : cfg.x_axis;
  return cfg.display_mode === "consecutive" && cfg.x_axis === "time" ? undefined : `coord:${cfg.display_mode}:${axis}`;
}
export const isShadeCategory = (id: string) => ["cycle", "source_cycle", "source_position", "step"].includes(id);
export const isCycleQuantity = (id: string) => id === "cycle" || id === "source_cycle";
export function shadeMidpointFraction(scale: ShadeScale): number {
  if (scale.emphasis === "early") return 0.25;
  if (scale.emphasis === "late") return Math.SQRT1_2;
  const fraction = scale.midpoint_fraction;
  return scale.emphasis === "custom" && typeof fraction === "number" && fraction > 0 && fraction < 1 ? fraction : 0.5;
}

export type ShadePoint = "low" | "midpoint" | "high";
export type ShadeRange = [number, number];

export function shadeMidpoint(scale: ShadeScale, [low, high]: ShadeRange) {
  return low + (high - low) * shadeMidpointFraction(scale);
}

/** Endpoints set physical bounds. A midpoint edit changes the curve inside those bounds. */
export function editShadePoint(scale: ShadeScale, range: ShadeRange, point: ShadePoint, value: number): Partial<ShadeScale> | undefined {
  if (!Number.isFinite(value)) return;
  const [low, high] = range;
  if (point === "low") return value < high && value !== low ? { range: [value, high] } : undefined;
  if (point === "high") return value > low && value !== high ? { range: [low, value] } : undefined;
  if (value <= low || value >= high || value === shadeMidpoint(scale, range)) return;
  const fraction = (value - low) / (high - low);
  if (fraction > 0 && fraction < 1) return { emphasis: "custom", midpoint_fraction: fraction };
}

export function defaultShadeScale(quantity: string): ShadeScale {
  return {
    palette: isCycleQuantity(quantity) ? "series" : "custom", emphasis: "linear",
    low_color: "#228be6", high_color: "#f08c00", low_opacity: 1, high_opacity: 1,
    mode: isShadeCategory(quantity) ? "intervals" : "continuous", interval: 1,
  };
}

export function shadeDrivers(spec: Pick<AnalysisSpec, "presentation" | "selection" | "computation">): string[] {
  const style = spec.presentation?.plot_styles?.time_capacity ?? spec.presentation?.plot_style;
  const overrides = Object.entries(style?.series_overrides ?? {}).filter(([, s]) => s.shades?.enabled);
  if (!overrides.length) return [];
  const cfg = spec.computation?.time_capacity;
  const view = cfg?.view ?? "voltage_current", channels = cfg?.voltage_channels ?? [];
  const suffixes = new Set<string>(view === "voltage_current" && channels.length > 1 ? channels : [""]);
  if (view === "charge_balance" && cfg?.balance?.show_voltage) suffixes.add("balance_voltage");
  if (cfg?.stacked && (view === "voltage_current" || view === "charge_balance")) {
    suffixes.add("current_left|" + (view === "charge_balance" ? "current_ma" : cfg.current_left ?? "current_ma"));
    if (view === "voltage_current" && cfg.current_right && cfg.current_right !== "none") suffixes.add("current_right|" + cfg.current_right);
  }
  const selected = new Set((spec.selection?.entries ?? []).map(e => (e.kind === "replicate_group" ? "g" : "c") + e.ref_id));
  return [...new Set(overrides.flatMap(([key, s]) => {
    const [source, ...suffix] = key.split("|");
    return selected.has(source) && suffixes.has(suffix.join("|")) ? [s.shades!.quantity] : [];
  }))].sort();
}

export function sharedShadeDomains(traces: readonly TimeCapacityTrace[]) {
  const result: Record<string, [number, number]> = {};
  const include = (quantity: string, low: number, high: number) => {
    const domain = result[quantity];
    result[quantity] = domain ? [Math.min(low, domain[0]), Math.max(high, domain[1])] : [low, high];
  };
  for (const trace of traces) {
    for (const [quantity, [low, high]] of Object.entries(trace.shade_domains ?? {})) {
      include(quantity, low, high);
    }
    // Earlier results carry counted cycles and full-Cell segment bounds even
    // without a dedicated Shades projection. A window's sampled extrema are insufficient.
    if (!trace.shade_values?.cycle && !trace.shade_domains?.cycle) {
      for (const { cycle_start: low, cycle_end: high } of trace.segments ?? []) {
        if (low != null && high != null && low > 0 && high >= low) include("cycle", low, high);
      }
    }
  }
  return result;
}

export function seriesShadeScale(style: PlotStyle, quantity: string, override?: ShadeScale): ShadeScale {
  const defaults = defaultShadeScale(quantity);
  const saved = override ?? style.shade_scales?.[quantity];
  if (!saved) return defaults;
  const color = (v: string, fallback: string) => /^#[\da-f]{6}$/i.test(v) ? v : fallback;
  const opacity = (v: number) => Number.isFinite(v) ? Math.max(0, Math.min(1, v)) : 1;
  const range = saved.range;
  return {
    palette: saved.palette === "series" ? "series" : "custom",
    emphasis: saved.emphasis === "custom" || saved.emphasis === "early" || saved.emphasis === "late" ? saved.emphasis : "linear",
    ...(saved.emphasis === "custom" && { midpoint_fraction: shadeMidpointFraction(saved) }),
    low_color: color(saved.low_color, defaults.low_color), high_color: color(saved.high_color, defaults.high_color),
    low_opacity: opacity(saved.low_opacity), high_opacity: opacity(saved.high_opacity),
    mode: saved.mode === "intervals" || saved.mode === "continuous" ? saved.mode : defaults.mode,
    interval: Number.isFinite(saved.interval) && saved.interval > 0 ? saved.interval : 1,
    range: Array.isArray(range) && range.length === 2 && range.every(Number.isFinite) && range[1] > range[0] ? range : undefined,
  };
}

/** Resolve a tint against the plot paper, including when the application chrome is dark. */
export function shadeEndpoints(scale: ShadeScale, seriesColor: string, background: string) {
  if (scale.palette !== "series") return [scale.low_color, scale.high_color] as const;
  const high = tinycolor(seriesColor).toHexString();
  return [tinycolor.mix(background, high, 35).toHexString(), high] as const;
}

export function shadePainter(scale: ShadeScale, endpoints: readonly [string, string], exact = false) {
  const [first, last] = endpoints.map(hex => [1, 3, 5].map(i => parseInt(hex.slice(i, i + 2), 16)));
  const midpoint = shadeMidpointFraction(scale);
  const exponent = scale.emphasis === "custom" ? Math.log(0.5) / Math.log(midpoint) : 1;
  return (fraction: number) => {
    const t = fraction === midpoint ? 0.5 : scale.emphasis === "early" ? Math.sqrt(fraction)
      : scale.emphasis === "late" ? fraction * fraction : scale.emphasis === "custom" ? fraction ** exponent : fraction;
    // Preserve sub-channel differences on long cycle scales. The output device
    // determines the final display precision of an individual pixel.
    const channels = first.map((v, i) => {
      const value = v + t * (last[i] - v);
      return exact ? Number(value.toFixed(7)) : Math.round(value);
    });
    return `rgba(${channels.join(",")},${scale.low_opacity + t * (scale.high_opacity - scale.low_opacity)})`;
  };
}

/** CSS accepts fractional RGB channels on exact cycle scales; a six-digit hex uses the nearest byte. */
export function shadeReadout(rgba: string) {
  const [r, g, b, opacity] = rgba.slice(5, -1).split(",").map(Number);
  const hex = "#" + [r, g, b].map(v => Math.round(v).toString(16).padStart(2, "0")).join("").toUpperCase();
  return { hex, opacity };
}
