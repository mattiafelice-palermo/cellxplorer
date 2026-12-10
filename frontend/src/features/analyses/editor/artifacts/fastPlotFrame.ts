/**
 * Spec 132.3 P4: the "frame" of a saved plot's image.
 *
 * A marker trace drawn by Plotly as one SVG element per point costs Plotly
 * most of an image's time. The frame keeps, of each such trace, only the
 * points that decide the axes (its smallest and largest x and y), so Plotly
 * lays out exactly the same axes, ticks, legend and margins; the remaining
 * points are then placed with Plotly's own coordinate mapping. Only traces
 * whose points all look the same qualify; every other trace stays whole.
 */

type Trace = Record<string, unknown>;

const PER_POINT_MARKER_KEYS = ["color", "size", "symbol", "opacity", "angle"] as const;
// Text is not drawn in "markers" mode; these change how single points look.
const PER_POINT_TRACE_KEYS = ["selectedpoints", "error_x", "error_y", "transforms"] as const;
const PER_POINT_ARRAYS = ["x", "y", "customdata", "hovertext", "text", "ids"] as const;

function isNumberOrMissing(value: unknown): boolean {
  return value === null || value === undefined || typeof value === "number";
}

/** A scatter trace drawn as identical markers at numeric positions. */
export function isUniformMarkerTrace(trace: Trace): boolean {
  if ((trace.type ?? "scatter") !== "scatter" || trace.mode !== "markers") return false;
  if (trace.visible !== undefined && trace.visible !== true) return false;
  if (trace.fill !== undefined && trace.fill !== "none") return false;
  // Review L8: a stack group is filled by Plotly even without "fill", and
  // clipping off the axes hides points the frame cannot know about.
  if (trace.stackgroup !== undefined && trace.stackgroup !== null && trace.stackgroup !== "") return false;
  if (trace.cliponaxis === false) return false;
  const { x, y } = trace;
  if (!Array.isArray(x) || !Array.isArray(y)) return false;
  // Plotly sizes the axes over the shorter of the two; keep to the plain case.
  if (x.length !== y.length) return false;
  if (!x.every(isNumberOrMissing) || !y.every(isNumberOrMissing)) return false;
  const marker = (trace.marker ?? {}) as Record<string, unknown>;
  if (PER_POINT_MARKER_KEYS.some((key) => Array.isArray(marker[key]))) return false;
  if (marker.colorscale !== undefined || marker.gradient !== undefined) return false;
  if (marker.maxdisplayed !== undefined && marker.maxdisplayed !== 0) return false;
  const line = (marker.line ?? {}) as Record<string, unknown>;
  if (Array.isArray(line.color) || Array.isArray(line.width)) return false;
  if (PER_POINT_TRACE_KEYS.some((key) => trace[key] !== undefined && trace[key] !== null)) return false;
  return true;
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
 * The indices that decide the axes: the smallest and largest x, and the
 * smallest and largest y, in order. Plotly sizes each axis from all of its
 * values, also those of points not drawn because the other value is missing,
 * so each axis is taken on its own.
 */
export function extremeIndices(x: unknown[], y: unknown[]): number[] {
  const ends = (values: unknown[]): number[] => {
    let low = -1;
    let high = -1;
    for (let index = 0; index < values.length; index += 1) {
      const value = values[index];
      if (!finite(value)) continue;
      if (low < 0 || value < (values[low] as number)) low = index;
      if (high < 0 || value > (values[high] as number)) high = index;
    }
    return low < 0 ? [] : [low, high];
  };
  return [...new Set([...ends(x), ...ends(y)])].sort((a, b) => a - b);
}

export type PlotFrame = {
  /** The traces Plotly draws: reduced marker traces, every other trace whole. */
  data: Trace[];
  /** Per trace: the kept indices of a reduced trace, or null for a whole one. */
  kept: (number[] | null)[];
  /** Per trace: every drawn point's index for a reduced trace, or null. */
  points: (number[] | null)[];
};

/** Worth it only when the reduced traces drop at least this many points. */
export const MIN_POINTS_SAVED = 200;

export function plotFrame(data: Trace[]): PlotFrame | null {
  const kept: (number[] | null)[] = [];
  const points: (number[] | null)[] = [];
  let saved = 0;
  const frameData = data.map((trace) => {
    if (!isUniformMarkerTrace(trace)) {
      kept.push(null);
      points.push(null);
      return trace;
    }
    const x = trace.x as unknown[];
    const y = trace.y as unknown[];
    const all = drawnIndices(x, y);
    const keep = extremeIndices(x, y);
    if (all.length <= keep.length) {
      kept.push(null);
      points.push(null);
      return trace;
    }
    kept.push(keep);
    points.push(all);
    saved += all.length - keep.length;
    const reduced: Trace = { ...trace };
    for (const key of PER_POINT_ARRAYS) {
      const value = trace[key];
      if (Array.isArray(value)) reduced[key] = keep.map((index) => value[index]);
    }
    return reduced;
  });
  if (saved < MIN_POINTS_SAVED) return null;
  return { data: frameData, kept, points };
}

/** Plotly writes a point's translate rounded to two decimals. */
export function plotlyRound(value: number): number {
  return Math.round(value * 100) / 100;
}
