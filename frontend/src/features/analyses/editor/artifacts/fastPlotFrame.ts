/**
 * Spec 132.3 P4 and 132.5: the "frame" of a saved plot's image.
 *
 * Plotly draws one SVG element per marker; for plots with many points that is
 * most of an image's time, and it does not depend on what the points mean.
 * The frame is the figure as Plotly draws it with, of each marker trace, only
 * the points that decide the axes (each look's smallest and largest x and y)
 * and one point of each look. Plotly therefore lays out exactly the same axes,
 * ticks, legend and margins, and draws every line from all of its data. The
 * remaining points are copies of Plotly's own drawn point of the same look,
 * placed with Plotly's own coordinate mapping.
 *
 * A "look" is a combination of per-point marker values (colour, size, symbol,
 * opacity, outline colour and width); a trace without per-point values has
 * one. A trace drawn as lines and markers is drawn by Plotly in two halves:
 * the line from all points, and the reduced points (Spec 132.5).
 */

type Trace = Record<string, unknown>;

// Review M2: a per-point standoff moves a marker along its angle, so it is part of a look.
const MARKER_ARRAYS = ["color", "size", "symbol", "opacity", "standoff"] as const;
const MARKER_LINE_ARRAYS = ["color", "width"] as const;
// Text is not drawn in "markers" mode; these change how single points look.
const PER_POINT_TRACE_KEYS = ["selectedpoints", "error_x", "error_y", "transforms"] as const;
const PER_POINT_ARRAYS = ["x", "y", "customdata", "hovertext", "text", "ids"] as const;

function isNumberOrMissing(value: unknown): boolean {
  return value === null || value === undefined || typeof value === "number";
}

function present(value: unknown): boolean {
  return value !== undefined && value !== null && value !== "";
}

/** The drawn flags of a scatter mode with markers: null for any other mode. */
function markerModeFlags(mode: unknown): { lines: boolean } | null {
  if (typeof mode !== "string") return null;
  const flags = mode.split("+");
  if (!flags.includes("markers")) return null;
  if (flags.some((flag) => flag !== "markers" && flag !== "lines")) return null;
  return { lines: flags.includes("lines") };
}

/** The per-point arrays that decide a point's look, or null when one is unsupported. */
function lookArrays(trace: Trace, length: number): unknown[][] | null {
  const marker = (trace.marker ?? {}) as Record<string, unknown>;
  const line = (marker.line ?? {}) as Record<string, unknown>;
  const arrays: unknown[][] = [];
  const take = (owner: Record<string, unknown>, key: string): boolean => {
    const value = owner[key];
    if (ArrayBuffer.isView(value)) return false;
    if (!Array.isArray(value)) return true;
    // Plotly reads a value per point; a shorter array is not the plain case.
    if (value.length < length) return false;
    const colour = key === "color";
    for (const item of value) {
      // A number in a colour array goes through a colour scale.
      if (colour ? typeof item !== "string" : typeof item !== "string" && typeof item !== "number") {
        return false;
      }
      if (typeof item === "number" && !Number.isFinite(item)) return false;
    }
    arrays.push(value);
    return true;
  };
  for (const key of MARKER_ARRAYS) if (!take(marker, key)) return null;
  for (const key of MARKER_LINE_ARRAYS) if (!take(line, key)) return null;
  return arrays;
}

/**
 * A scatter trace whose points are markers at numeric positions, each looking
 * like every other point of its look; with ``lines``, a line through them.
 */
export function frameableTrace(trace: Trace): { lines: boolean } | null {
  if ((trace.type ?? "scatter") !== "scatter") return null;
  const flags = markerModeFlags(trace.mode);
  if (!flags) return null;
  if (trace.visible !== undefined && trace.visible !== true) return null;
  if (trace.fill !== undefined && trace.fill !== "none") return null;
  // Review L8: a stack group is filled by Plotly even without "fill", and
  // clipping off the axes hides points the frame cannot know about.
  if (present(trace.stackgroup)) return null;
  if (trace.cliponaxis === false) return null;
  const { x, y } = trace;
  if (!Array.isArray(x) || !Array.isArray(y)) return null;
  // Plotly sizes the axes over the shorter of the two; keep to the plain case.
  if (x.length !== y.length) return null;
  if (!x.every(isNumberOrMissing) || !y.every(isNumberOrMissing)) return null;
  const marker = (trace.marker ?? {}) as Record<string, unknown>;
  if (marker.colorscale !== undefined || marker.gradient !== undefined) return null;
  if (marker.maxdisplayed !== undefined && marker.maxdisplayed !== 0) return null;
  if (Array.isArray(marker.angle)) return null;
  if (PER_POINT_TRACE_KEYS.some((key) => present(trace[key]))) return null;
  if (!lookArrays(trace, x.length)) return null;
  if (flags.lines) {
    // A line backed off from its markers depends on them: explicitly, or by
    // default ("auto") at every arrow symbol (review M1).
    const line = (trace.line ?? {}) as Record<string, unknown>;
    if (present(line.backoff) || present(marker.standoff) || present(marker.angleref)) return null;
    const symbols = Array.isArray(marker.symbol) ? marker.symbol : [marker.symbol];
    if (symbols.some(isArrowSymbol)) return null;
  }
  return flags;
}

/** Plotly's arrow symbols (numbers 45-54, also open or dotted) back a line off. */
function isArrowSymbol(symbol: unknown): boolean {
  if (typeof symbol === "number") return symbol % 100 >= 45 && symbol % 100 <= 54;
  return typeof symbol === "string" && symbol.includes("arrow");
}

/** A trace drawn as identical markers only (Spec 132.3). */
export function isUniformMarkerTrace(trace: Trace): boolean {
  const flags = frameableTrace(trace);
  if (!flags || flags.lines) return false;
  return (lookArrays(trace, (trace.x as unknown[]).length) ?? [null]).length === 0;
}

/** Per point: the index of its look (0 when the trace has no per-point values). */
export function pointLooks(trace: Trace): number[] {
  const length = (trace.x as unknown[]).length;
  const arrays = lookArrays(trace, length) ?? [];
  const looks = new Array<number>(length).fill(0);
  if (!arrays.length) return looks;
  const ids = new Map<string, number>();
  for (let index = 0; index < length; index += 1) {
    let key = "";
    for (const values of arrays) key += `${typeof values[index]}:${String(values[index])}\u0001`;
    let id = ids.get(key);
    if (id === undefined) {
      id = ids.size;
      ids.set(key, id);
    }
    looks[index] = id;
  }
  return looks;
}

function drawn(x: unknown, y: unknown): boolean {
  return typeof x === "number" && Number.isFinite(x) && typeof y === "number" && Number.isFinite(y);
}

/** The drawn points' indices, in drawing order. */
export function drawnIndices(x: unknown[], y: unknown[]): number[] {
  const indices: number[] = [];
  const length = Math.min(x.length, y.length);
  for (let index = 0; index < length; index += 1) {
    if (drawn(x[index], y[index])) indices.push(index);
  }
  return indices;
}

/** Plotly draws a point only when both of its values are numbers. */
export function isDrawnPoint(x: unknown, y: unknown): boolean {
  return drawn(x, y);
}

function finite(value: unknown): value is number {
  return typeof value === "number" && Number.isFinite(value);
}

/**
 * The indices that decide the axes: of each look, the smallest and largest x
 * and the smallest and largest y, in order. Plotly widens each axis around a
 * point by a margin that depends on the point's size, so points of one look
 * are decided by that look's extremes. Plotly sizes each axis from all of its
 * values, also those of points not drawn because the other value is missing,
 * so each axis is taken on its own.
 */
export function extremeIndices(x: unknown[], y: unknown[], looks?: number[]): number[] {
  const keep = new Set<number>();
  const ends = (values: unknown[]) => {
    const low = new Map<number, number>();
    const high = new Map<number, number>();
    for (let index = 0; index < values.length; index += 1) {
      const value = values[index];
      if (!finite(value)) continue;
      const look = looks?.[index] ?? 0;
      const lowIndex = low.get(look);
      const highIndex = high.get(look);
      if (lowIndex === undefined || value < (values[lowIndex] as number)) low.set(look, index);
      if (highIndex === undefined || value > (values[highIndex] as number)) high.set(look, index);
    }
    for (const index of low.values()) keep.add(index);
    for (const index of high.values()) keep.add(index);
  };
  ends(x);
  ends(y);
  return [...keep].sort((a, b) => a - b);
}

/** One reduced trace: which of its points Plotly draws and where the rest go. */
export type ReducedTrace = {
  /** The trace's index in the figure. */
  source: number;
  /** The kept indices, in order. */
  kept: number[];
  /** Every drawn point's index, in drawing order. */
  points: number[];
  /** Per index of the trace: its look. */
  looks: number[];
  /** The trace's line is drawn by the frame trace just before this one. */
  split: boolean;
  /** Plotly's legend entry for the reduced points equals the full trace's. */
  legendSame: boolean;
};

export type PlotFrame = {
  /** The traces Plotly draws: reduced marker traces, line halves, every other trace whole. */
  data: Trace[];
  /** Per frame trace: its reduction, or null when Plotly draws it whole. */
  reduced: (ReducedTrace | null)[];
  /** Per frame trace: it is the line half of the reduced trace that follows. */
  lineHalf: boolean[];
};

/** Worth it only when the reduced traces drop at least this many points. */
export const MIN_POINTS_SAVED = 200;

/** Whether Plotly's colours of a trace do not depend on the trace's position. */
function coloursExplicit(trace: Trace): boolean {
  if ((trace.type ?? "scatter") !== "scatter") return false;
  // Plotly's default mode: lines and markers below 20 points, else lines.
  const length = Array.isArray(trace.x) ? trace.x.length : 0;
  const modeText = typeof trace.mode === "string" ? trace.mode : length < 20 ? "lines+markers" : "lines";
  const mode = modeText.split("+");
  const line = (trace.line ?? {}) as Record<string, unknown>;
  const marker = (trace.marker ?? {}) as Record<string, unknown>;
  const filled = trace.fill !== undefined && trace.fill !== "none";
  // A line of width 0 is not drawn, whatever its colour.
  const lineDrawn = line.width !== 0;
  if (mode.includes("lines") && lineDrawn && typeof line.color !== "string") return false;
  if (mode.includes("markers") && !(typeof marker.color === "string" || Array.isArray(marker.color))) {
    return false;
  }
  if (filled && typeof trace.fillcolor !== "string") return false;
  for (const key of ["error_x", "error_y"]) {
    const bars = trace[key] as Record<string, unknown> | undefined;
    if (bars && bars.visible !== false && typeof bars.color !== "string") return false;
  }
  return !present(trace.stackgroup);
}

const LEGEND_MEANS: [string, string | null, number, number][] = [
  ["size", null, 2, 16],
  ["opacity", null, 0.2, 1],
  ["width", "line", 0, 5],
];

function mean(values: number[]): number {
  return values.reduce((sum, value) => sum + value, 0) / values.length;
}

/**
 * Plotly's legend shows the first value of a per-point colour or symbol (the
 * first point is always kept) and the bounded mean of a per-point size,
 * opacity or outline width.
 */
function legendValuesSame(trace: Trace, kept: number[]): boolean {
  const marker = (trace.marker ?? {}) as Record<string, unknown>;
  for (const [key, owner, low, high] of LEGEND_MEANS) {
    const source = owner ? ((marker[owner] ?? {}) as Record<string, unknown>) : marker;
    const values = source[key];
    if (!Array.isArray(values)) continue;
    const bound = (value: number) => Math.min(high, Math.max(low, value));
    if (bound(mean(values as number[])) !== bound(mean(kept.map((index) => values[index] as number)))) {
      return false;
    }
  }
  return true;
}

function reducedCopy(trace: Trace, keep: number[]): Trace {
  const pick = (value: unknown[]) => keep.map((index) => value[index]);
  const reduced: Trace = { ...trace };
  for (const key of PER_POINT_ARRAYS) {
    const value = trace[key];
    if (Array.isArray(value)) reduced[key] = pick(value);
  }
  const marker = trace.marker as Record<string, unknown> | undefined;
  if (marker) {
    const nextMarker: Record<string, unknown> = { ...marker };
    for (const key of MARKER_ARRAYS) {
      const value = marker[key];
      if (Array.isArray(value)) nextMarker[key] = pick(value);
    }
    const line = marker.line as Record<string, unknown> | undefined;
    if (line) {
      const nextLine: Record<string, unknown> = { ...line };
      for (const key of MARKER_LINE_ARRAYS) {
        const value = line[key];
        if (Array.isArray(value)) nextLine[key] = pick(value);
      }
      nextMarker.line = nextLine;
    }
    reduced.marker = nextMarker;
  }
  return reduced;
}

export function plotFrame(data: Trace[], layout: Record<string, unknown> = {}): PlotFrame | null {
  // Splitting a trace moves the ones after it, which only matters for a
  // colour Plotly picks by position. Review H1: without a set
  // ``layout.showlegend`` Plotly shows a legend once two traces could have
  // one, and a line half counts, so a split needs it set.
  const canSplit = typeof layout.showlegend === "boolean" && data.every(coloursExplicit);
  const frameData: Trace[] = [];
  const reduced: (ReducedTrace | null)[] = [];
  const lineHalf: boolean[] = [];
  const whole = (trace: Trace) => {
    frameData.push(trace);
    reduced.push(null);
    lineHalf.push(false);
  };
  let saved = 0;
  data.forEach((trace, source) => {
    const flags = frameableTrace(trace);
    if (!flags || (flags.lines && !canSplit)) {
      whole(trace);
      return;
    }
    const x = trace.x as unknown[];
    const y = trace.y as unknown[];
    const looks = pointLooks(trace);
    const all = drawnIndices(x, y);
    const keepSet = new Set(extremeIndices(x, y, looks));
    // One drawn point of each look, to copy.
    const seen = new Set<number>();
    for (const index of all) {
      if (seen.has(looks[index])) continue;
      seen.add(looks[index]);
      keepSet.add(index);
    }
    const perPoint = (lookArrays(trace, x.length) ?? []).length > 0;
    if (perPoint && x.length > 0) keepSet.add(0);
    const keep = [...keepSet].sort((a, b) => a - b);
    const keptDrawn = keep.filter((index) => drawn(x[index], y[index])).length;
    if (all.length <= keptDrawn) {
      whole(trace);
      return;
    }
    saved += all.length - keptDrawn;
    if (flags.lines) {
      frameData.push({ ...trace, mode: "lines", showlegend: false });
      reduced.push(null);
      lineHalf.push(true);
    }
    frameData.push(reducedCopy(trace, keep));
    reduced.push({
      source,
      kept: keep,
      points: all,
      looks,
      split: flags.lines,
      legendSame: !perPoint || legendValuesSame(trace, keep),
    });
    lineHalf.push(false);
  });
  if (saved < MIN_POINTS_SAVED) return null;
  return { data: frameData, reduced, lineHalf };
}

/** Plotly writes a point's translate rounded to two decimals. */
export function plotlyRound(value: number): number {
  return Math.round(value * 100) / 100;
}
