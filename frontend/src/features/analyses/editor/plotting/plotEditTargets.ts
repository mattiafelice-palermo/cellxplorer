// Spec 133 Part D: double-click a plot element to edit it. Pure rules: what a target is, where
// its settings live, and when two presses make a double-click. The DOM reading is in
// plotEditRuntime.ts.

/** Something on a plot whose settings a double-click opens. */
export type PlotEditTarget =
  | { kind: "title" }
  | { kind: "axis"; axis: "x" | "y" | "y2" }
  | { kind: "legend" }
  /** `key` is the series' key into `series_overrides`; null when the trace has none. */
  | { kind: "series"; key: string | null }
  | { kind: "reference_line"; id: string };

/** One request to open a target's settings; `nonce` makes a repeat of the same target count. */
export type PlotEditRequest = { target: PlotEditTarget; nonce: number };

/** Plotly's own double-click window (`config.doubleClickDelay`, 300 ms by default). */
export const PLOT_EDIT_DOUBLE_CLICK_MS = 300;
/** How far apart the two presses of a double-click may be. */
export const PLOT_EDIT_DOUBLE_CLICK_SLOP_PX = 4;
/**
 * How far a press may be from the hovered data point to count as a press on its series, when
 * the layout does not set Plotly's own `hoverdistance` (20 px by default): wherever Plotly shows
 * a series' hover label, a double-click edits that series.
 */
export const PLOT_EDIT_SERIES_RADIUS_PX = 20;
/** How far a press may be from a reference line to count as a press on it. */
export const PLOT_EDIT_LINE_RADIUS_PX = 4;
/** Reference lines and their labels carry this name prefix (plotReferenceLines.ts). */
export const PLOT_EDIT_REFERENCE_PREFIX = "cellxplorer-reference:";

export function plotEditTargetKey(target: PlotEditTarget): string {
  switch (target.kind) {
    case "axis":
      return `axis:${target.axis}`;
    case "series":
      return `series:${target.key ?? ""}`;
    case "reference_line":
      return `reference_line:${target.id}`;
    default:
      return target.kind;
  }
}

export function samePlotEditTarget(a: PlotEditTarget | null | undefined, b: PlotEditTarget | null | undefined): boolean {
  return Boolean(a && b && plotEditTargetKey(a) === plotEditTargetKey(b));
}

/** A second press on the same target within the double-click window. */
export function isPlotEditDoubleClick(
  previous: { at: number; target: PlotEditTarget } | null,
  at: number,
  target: PlotEditTarget,
  delay = PLOT_EDIT_DOUBLE_CLICK_MS,
): boolean {
  return Boolean(previous && at - previous.at <= delay && samePlotEditTarget(previous.target, target));
}

export type PlotEditPress = { at: number; x: number; y: number; target: PlotEditTarget };

/**
 * The target of a press. Plotly clears its hover data when a press starts, so the second press
 * of a double-click on a data point often finds no series under it: a press that lands where
 * the previous one did, within the double-click window, keeps the previous press's target.
 */
export function plotEditPressTarget(
  found: PlotEditTarget | null,
  previous: PlotEditPress | null,
  at: number,
  x: number,
  y: number,
  delay = PLOT_EDIT_DOUBLE_CLICK_MS,
): PlotEditTarget | null {
  if (found) return found;
  if (!previous || at - previous.at > delay) return null;
  return Math.hypot(x - previous.x, y - previous.y) <= PLOT_EDIT_DOUBLE_CLICK_SLOP_PX ? previous.target : null;
}

/** Where a target's settings are: a section of the style panel, or one of its editors. */
export type PlotEditDestination =
  | { place: "section"; section: "axes" | "legend"; anchor: string }
  | { place: "series_editor"; key: string | null }
  | { place: "reference_lines"; id: string };

export function plotEditDestination(target: PlotEditTarget): PlotEditDestination {
  switch (target.kind) {
    case "title":
      return { place: "section", section: "axes", anchor: "plot_title" };
    case "axis":
      return { place: "section", section: "axes", anchor: `axis_${target.axis}` };
    case "legend":
      return { place: "section", section: "legend", anchor: "legend" };
    case "series":
      return { place: "series_editor", key: target.key };
    case "reference_line":
      return { place: "reference_lines", id: target.id };
  }
}

/** The style axis a Plotly axis belongs to: every x axis is "x"; y is "y"; any other y is "y2". */
export function plotEditAxisFor(plotlyAxis: string): "x" | "y" | "y2" | null {
  const match = /^(x|y)(\d*)$/.exec(plotlyAxis);
  if (!match) return null;
  if (match[1] === "x") return "x";
  return !match[2] || match[2] === "1" ? "y" : "y2";
}

/** The series key a drawn trace belongs to: its own tag, else a legend group that is a key. */
export function plotEditSeriesKey(
  trace: { cellxplorer_series?: unknown; legendgroup?: unknown } | null | undefined,
  knownKeys?: ReadonlySet<string>,
): string | null {
  if (!trace) return null;
  if (typeof trace.cellxplorer_series === "string" && trace.cellxplorer_series) return trace.cellxplorer_series;
  const group = typeof trace.legendgroup === "string" ? trace.legendgroup : "";
  if (!group) return null;
  return !knownKeys || knownKeys.has(group) ? group : null;
}

/** The reference line a shape or annotation name belongs to. */
export function plotEditReferenceId(name: unknown): string | null {
  return typeof name === "string" && name.startsWith(PLOT_EDIT_REFERENCE_PREFIX)
    ? name.slice(PLOT_EDIT_REFERENCE_PREFIX.length) || null
    : null;
}

export type EditRect = { left: number; top: number; width: number; height: number };

/** The smallest rectangle around every given one, or null. */
export function unionRect(rects: readonly (EditRect | null | undefined)[]): EditRect | null {
  let left = Infinity;
  let top = Infinity;
  let right = -Infinity;
  let bottom = -Infinity;
  for (const rect of rects) {
    if (!rect || !(rect.width >= 0) || !(rect.height >= 0)) continue;
    if (rect.width === 0 && rect.height === 0) continue;
    left = Math.min(left, rect.left);
    top = Math.min(top, rect.top);
    right = Math.max(right, rect.left + rect.width);
    bottom = Math.max(bottom, rect.top + rect.height);
  }
  return left <= right && top <= bottom ? { left, top, width: right - left, height: bottom - top } : null;
}

export function rectContains(rect: EditRect | null | undefined, x: number, y: number, slack = 0): boolean {
  return Boolean(
    rect &&
      x >= rect.left - slack &&
      x <= rect.left + rect.width + slack &&
      y >= rect.top - slack &&
      y <= rect.top + rect.height + slack,
  );
}
