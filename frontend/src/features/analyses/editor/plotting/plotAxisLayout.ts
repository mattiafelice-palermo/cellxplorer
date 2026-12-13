import type { PlotAxisStyle, PlotStyle } from "../../../../api";

export type AxisOverrides = {
  type?: "log";
  autorange?: boolean;
  range?: [number, number];
  tickmode?: "linear" | "array";
  tick0?: number;
  dtick?: number;
  tickvals?: number[];
  autorangeoptions?: { minallowed?: number; maxallowed?: number };
};

/** True when at least one finite trace value would appear inside a manual axis window. */
export function axisManualRangeShowsData(
  axis: PlotAxisStyle,
  observedRange?: [number, number],
): boolean {
  if (axis.mode !== "manual") return true;
  if (!observedRange) return false;
  const [d0, d1] =
    observedRange[0] <= observedRange[1]
      ? observedRange
      : [observedRange[1], observedRange[0]];
  const hasMin = axis.min !== null && axis.min !== undefined;
  const hasMax = axis.max !== null && axis.max !== undefined;
  if (hasMin && hasMax && axis.min! < axis.max!) {
    return d1 >= axis.min! && d0 <= axis.max!;
  }
  if (hasMin && !hasMax) return d1 >= axis.min!;
  if (!hasMin && hasMax) return d0 <= axis.max!;
  return true;
}

export function numericTraceExtent(
  traces: Plotly.Data[],
  coordinate: "x" | "y",
  axisNames: string[],
  domain?: { min: number | null; max: number | null },
): [number, number] | undefined {
  let min = Number.POSITIVE_INFINITY;
  let max = Number.NEGATIVE_INFINITY;
  for (const raw of traces) {
    const trace = raw as Record<string, unknown>;
    const axisName = String(trace[coordinate === "x" ? "xaxis" : "yaxis"] ?? coordinate);
    if (!axisNames.includes(axisName)) continue;
    const values = trace[coordinate];
    if (!values || typeof (values as { [Symbol.iterator]?: unknown })[Symbol.iterator] !== "function") {
      continue;
    }
    const xs = trace.x as ArrayLike<number> | undefined;
    let index = 0;
    for (const rawValue of values as Iterable<unknown>) {
      if (domain && xs) {
        const x = xs[index++];
        if (!Number.isFinite(x) || (domain.min != null && x < domain.min) ||
            (domain.max != null && x > domain.max)) continue;
      }
      if (rawValue == null || rawValue === "") continue;
      const value = typeof rawValue === "number" ? rawValue : Number(rawValue);
      if (!Number.isFinite(value)) continue;
      min = Math.min(min, value);
      max = Math.max(max, value);
    }
  }
  return Number.isFinite(min) && Number.isFinite(max) ? [min, max] : undefined;
}

/** Keep sub-second timing jitter in perspective. Never round the trace or the export. */
export function timeAxisRange(quantity: string, axis: PlotAxisStyle, extent?: [number, number]): AxisOverrides {
  if (!extent || axis.mode !== "auto" || axis.type === "log" || axis.tick_mode !== "auto" ||
      !["cycle_duration", "charge_time", "discharge_time", "cv_charge_time"].includes(quantity)) return {};
  const [lo, hi] = extent;
  if (lo < 0 || hi <= 0 || (hi - lo) * 3600 >= 1) return {};
  const mid = (lo + hi) / 2;
  const pad = Math.max(mid * 0.01, 1 / 3600);
  return { autorange: false, range: [Math.max(0, mid - pad), mid + pad] };
}

/** Give an explicit auto-fit range a small margin around visible trace data. */
export function paddedAutoRange(
  extent: [number, number] | undefined,
  paddingFraction = 0.04,
): [number, number] | undefined {
  if (!extent || !extent.every(Number.isFinite)) return undefined;
  const [min, max] = extent[0] <= extent[1] ? extent : [extent[1], extent[0]];
  const span = max - min;
  const padding = span > 0
    ? span * Math.max(0, paddingFraction)
    : Math.max(Math.abs(min) * Math.max(0, paddingFraction), 0.01);
  return [min - padding, max + padding];
}

// Returns ONLY the keys that should override Plotly's defaults. In auto mode
// this is empty on purpose: passing `range: undefined, autorange: true` on a
// layout-only re-render (grid/zero-line/border toggles) made Plotly.react
// fall back to its empty-plot ranges (x [-1, 6], y [-1, 4]) without
// recomputing from data. One-sided manual bounds clamp the autorange.
export function axisLayout(
  axis: PlotAxisStyle,
  observedRange?: [number, number],
  options: { preserveManualRange?: boolean } = {},
): AxisOverrides {
  const axisForLayout =
    !options.preserveManualRange && axis.mode === "manual" && !axisManualRangeShowsData(axis, observedRange)
      ? {
          ...axis,
          mode: "auto" as const,
          min: null,
          max: null,
          tick_mode: "auto" as const,
          dtick: null,
          tick_count: null,
        }
      : axis;
  const out: AxisOverrides = {};
  const log = axisForLayout.type === "log";
  // Plotly gives a log axis its range in powers of ten; a bound at or below
  // zero has no logarithm and is ignored (Spec 126.10).
  const bound = (value: number | null | undefined): number | null =>
    value === null || value === undefined ? null : log ? (value > 0 ? Math.log10(value) : null) : value;
  const lowBound = bound(axisForLayout.min);
  const highBound = bound(axisForLayout.max);
  const hasMin = lowBound !== null;
  const hasMax = highBound !== null;
  const validManualRange = hasMin && hasMax && lowBound < highBound;
  if (log) out.type = "log";
  if (axisForLayout.mode === "manual" && validManualRange) {
    out.autorange = false;
    out.range = [lowBound, highBound];
  } else if (axisForLayout.mode === "manual" && hasMin !== hasMax) {
    out.autorange = true;
    out.autorangeoptions = {
      ...(hasMin ? { minallowed: lowBound } : {}),
      ...(hasMax ? { maxallowed: highBound } : {}),
    };
  }
  // Tick steps are in axis units, which a log axis does not share.
  if (log) return out;
  if (axisForLayout.tick_mode === "step" && axisForLayout.dtick !== null && axisForLayout.dtick > 0) {
    out.tickmode = "linear";
    out.dtick = axisForLayout.dtick;
    const start = validManualRange ? axisForLayout.min! : observedRange?.[0];
    if (start !== undefined) out.tick0 = start;
  } else if (axisForLayout.tick_mode === "count" && axisForLayout.tick_count !== null && axisForLayout.tick_count >= 2) {
    const start = validManualRange ? axisForLayout.min! : hasMin ? axisForLayout.min! : observedRange?.[0];
    const end = validManualRange ? axisForLayout.max! : hasMax ? axisForLayout.max! : observedRange?.[1];
    if (start !== undefined && end !== undefined && start < end) {
      const steps = axisForLayout.tick_count - 1;
      out.tickmode = "array";
      out.tickvals = Array.from(
        { length: axisForLayout.tick_count },
        (_, index) => start + ((end - start) * index) / steps,
      );
    }
  }
  return out;
}

const AXIS_LETTER: Record<string, "x" | "y"> = { x: "x", y: "y" };

/**
 * Why a figure cannot be drawn on its logarithmic axes: a log axis has no
 * place for zero or negative values, and Plotly silently drops them. Returns
 * null when no axis is logarithmic or all of its values are positive.
 */
export function logAxisProblem(traces: Plotly.Data[], layout: Partial<Plotly.Layout>): string | null {
  const axes = layout as unknown as Record<string, { type?: string } | undefined>;
  for (const key of Object.keys(axes)) {
    const match = /^([xy])axis(\d*)$/.exec(key);
    if (!match || axes[key]?.type !== "log") continue;
    const letter = AXIS_LETTER[match[1]];
    const traceAxis = `${letter}${match[2]}`;
    let lowest = Number.POSITIVE_INFINITY;
    for (const raw of traces) {
      const trace = raw as Record<string, unknown>;
      if (String(trace[`${letter}axis`] ?? letter) !== traceAxis) continue;
      const values = trace[letter];
      if (!values || typeof (values as { [Symbol.iterator]?: unknown })[Symbol.iterator] !== "function") continue;
      for (const item of values as Iterable<unknown>) {
        const value = typeof item === "number" ? item : Number(item);
        if (Number.isFinite(value) && value < lowest) lowest = value;
      }
    }
    if (lowest <= 0) {
      const name = match[1] === "x" ? "x" : match[2] === "2" ? "secondary y" : "y";
      return (
        `the ${name} axis is logarithmic but its data includes ${lowest === 0 ? "zero" : "negative values"} ` +
        `(lowest ${lowest}); a log axis cannot show them. Use a linear axis or a range of positive values.`
      );
    }
  }
  return null;
}

/**
 * The plot title above the figure: `style.plot_title`, in the axis-title font a
 * little larger, with the top margin it needs. Absent or blank returns the
 * layout unchanged, so plots without a title look as before (Spec 126.10).
 */
export function withPlotTitle(layout: Partial<Plotly.Layout>, style: PlotStyle): Partial<Plotly.Layout> {
  const text = typeof style.plot_title === "string" ? style.plot_title.trim() : "";
  if (!text) return layout;
  const margin = (layout.margin ?? {}) as Partial<Record<"l" | "r" | "t" | "b", number>>;
  return {
    ...layout,
    title: { text, font: { size: style.axis_title_size + 3 } },
    margin: { ...margin, t: Number(margin.t ?? 20) + style.axis_title_size + 22 },
  };
}

/** Current uses one extent per representation. The optional right scale is independent. */
export function currentAxisLayout(axis: PlotAxisStyle, extent?: [number, number]): AxisOverrides {
  const layout = axisLayout(axis, extent, { preserveManualRange: true });
  const range = paddedAutoRange(extent);
  return axis.mode === "auto" && axis.type !== "log" && range
    ? { ...layout, range, autorange: false }
    : layout;
}
