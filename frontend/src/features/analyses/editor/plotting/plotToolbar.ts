// Spec 133 Part B: the one plot toolbar every analysis plot uses.
//
// Kept: Zoom (the default drag), Pan, Zoom in, Zoom out, and the family's own
// buttons. Removed: box select, lasso select and Plotly's PNG download (the app's
// own image export stays). Plotly's Home and Autoscale are replaced by:
//   - Fit to data: autoscale every axis to the data, ignoring manual bounds for
//     this view only; the saved ranges are not touched.
//   - Back to my axis ranges: shown only when the style sets manual ranges;
//     returns to them (and autoscales the other axes).
// Neither is a user zoom to remember (Spec 123 zoom memory). This file is pure;
// usePlotToolbar.ts binds it to Plotly and to a card's callbacks.

import type { PlotAxisStyle, PlotStyle } from "../../../../api";

export const FIT_TO_DATA_BUTTON = "cellxplorer-fit-to-data";
export const BACK_TO_AXIS_RANGES_BUTTON = "cellxplorer-back-to-axis-ranges";
export const FIT_TO_DATA_TITLE = "Fit to data";
export const BACK_TO_AXIS_RANGES_TITLE = "Back to my axis ranges";

/** Plotly's own buttons the toolbar keeps, in toolbar order. */
export const PLOT_TOOLBAR_BUILT_INS = ["zoom2d", "pan2d", "zoomIn2d", "zoomOut2d"] as const;
/** Plotly's buttons that never appear on an analysis plot. */
export const PLOT_TOOLBAR_REMOVED = ["select2d", "lasso2d", "toImage", "autoScale2d", "resetScale2d"] as const;

/**
 * Tooltips for Plotly's built-in buttons, given through its translation table
 * (`config.locales`) so the buttons themselves stay Plotly's. The keys are the
 * English titles Plotly asks to translate.
 */
export const PLOT_TOOLBAR_TOOLTIPS: Readonly<Record<string, string>> = {
  Zoom: "Zoom — drag a box",
  Pan: "Pan — or Shift + drag (Alt + drag: one direction)",
  "Zoom in": "Zoom in — or wheel up",
  "Zoom out": "Zoom out — or wheel down",
};

export type PlotToolbarButton = {
  name: string;
  title: string;
  icon: unknown;
  click: (graphDiv: HTMLElement, event?: unknown) => void;
};

export type PlotToolbarGroups = Array<Array<string | PlotToolbarButton>>;

/** The toolbar's button groups, left to right. */
export function plotToolbarGroups(options: {
  fitToData: PlotToolbarButton;
  backToAxisRanges: PlotToolbarButton | null;
  familyButtons?: readonly PlotToolbarButton[];
}): PlotToolbarGroups {
  const groups: PlotToolbarGroups = [
    ["zoom2d", "pan2d"],
    [
      "zoomIn2d",
      "zoomOut2d",
      options.fitToData,
      ...(options.backToAxisRanges ? [options.backToAxisRanges] : []),
    ],
  ];
  if (options.familyButtons?.length) groups.push([...options.familyButtons]);
  return groups;
}

/** The Plotly config of an analysis plot. Every list is explicit: Plotly throws on undefined. */
export function plotToolbarConfig(options: {
  groups: PlotToolbarGroups;
  /** Cycles and Time/Capacity let the legend be dragged when it sits inside the plot. */
  legendEditable?: boolean;
  /**
   * Plotly's responsive mode (default on). Its plot fills the graph div, so it suits only a
   * plot whose graph div has a CSS height. Time/Capacity sizes itself from its layout and must
   * turn it off: in responsive mode a resize sizes the plot to a div whose only height is the
   * plot, and it collapses to nothing.
   */
  responsive?: boolean;
}): Record<string, unknown> {
  return {
    displaylogo: false,
    responsive: options.responsive ?? true,
    displayModeBar: "hover",
    modeBarButtons: options.groups,
    locales: { "en-US": { dictionary: { ...PLOT_TOOLBAR_TOOLTIPS } } },
    ...(options.legendEditable === undefined ? {} : { edits: { legendPosition: options.legendEditable } }),
  };
}

function axisHasManualRange(axis: PlotAxisStyle | undefined): boolean {
  if (!axis || axis.mode !== "manual") return false;
  const hasMin = axis.min !== null && axis.min !== undefined && Number.isFinite(axis.min);
  const hasMax = axis.max !== null && axis.max !== undefined && Number.isFinite(axis.max);
  return hasMin || hasMax;
}

/**
 * Whether the plot's style sets a manual range (one or both bounds) on an axis the
 * plot draws. The right y axis counts only when the figure has one.
 */
export function hasManualAxisRanges(
  style: Pick<PlotStyle, "x_axis" | "y_axis" | "y2_axis">,
  layout?: Readonly<Record<string, unknown>> | null,
): boolean {
  if (axisHasManualRange(style.x_axis) || axisHasManualRange(style.y_axis)) return true;
  return axisHasManualRange(style.y2_axis) && Boolean(layout && layout.yaxis2);
}

const AXIS_KEY = /^[xy]axis\d*$/;

/** The cartesian axes a Plotly layout (full or partial) holds, such as xaxis, yaxis2. */
export function cartesianAxisNames(layout: Readonly<Record<string, unknown>> | null | undefined): string[] {
  if (!layout) return [];
  return Object.keys(layout).filter((key) => AXIS_KEY.test(key) && layout[key] && typeof layout[key] === "object").sort();
}

export type AxisRangeSnapshot = Record<string, {
  autorange?: unknown;
  range?: [number, number];
  autorangeoptions?: { minallowed?: number; maxallowed?: number };
}>;

/**
 * Copy the range settings of a card's figure before Plotly sees it. Plotly writes every
 * later zoom into the layout object it was given (and its axis objects), so a reference
 * to the figure would no longer hold the card's own ranges when Back is pressed.
 */
export function snapshotAxisRanges(layout: Readonly<Record<string, unknown>> | null | undefined): AxisRangeSnapshot {
  const snapshot: AxisRangeSnapshot = {};
  for (const name of cartesianAxisNames(layout)) {
    const axis = layout![name] as { autorange?: unknown; range?: unknown; autorangeoptions?: Record<string, unknown> };
    const range = finiteRange(axis.range);
    const bounds = axis.autorangeoptions ?? {};
    snapshot[name] = {
      ...(axis.autorange === undefined ? {} : { autorange: axis.autorange }),
      ...(range ? { range } : {}),
      autorangeoptions: {
        ...(typeof bounds.minallowed === "number" ? { minallowed: bounds.minallowed } : {}),
        ...(typeof bounds.maxallowed === "number" ? { maxallowed: bounds.maxallowed } : {}),
      },
    };
  }
  return snapshot;
}

/** Fit to data: autoscale every axis, without the one-sided manual bounds, for this view only. */
export function fitToDataUpdate(axes: readonly string[]): Record<string, unknown> {
  const update: Record<string, unknown> = {};
  for (const axis of axes) {
    update[`${axis}.autorange`] = true;
    update[`${axis}.autorangeoptions.minallowed`] = null;
    update[`${axis}.autorangeoptions.maxallowed`] = null;
  }
  return update;
}

type HomeAxis = {
  autorange?: unknown;
  range?: unknown;
  autorangeoptions?: { minallowed?: unknown; maxallowed?: unknown };
};

function finiteRange(value: unknown): [number, number] | null {
  if (!Array.isArray(value) || value.length < 2) return null;
  const [low, high] = value;
  return typeof low === "number" && typeof high === "number" && Number.isFinite(low) && Number.isFinite(high)
    ? [low, high]
    : null;
}

/**
 * Back to my axis ranges: each axis returns to what the card's own layout sets, before
 * any user zoom. A manual range comes back exactly; any other axis fits the data, to the
 * shown samples when the card gives that fit (`visibleFit`, flat `axis.range` keys), and
 * keeps a one-sided manual bound.
 */
export function backToAxisRangesUpdate(
  axes: readonly string[],
  home: Readonly<Record<string, unknown>> | null | undefined,
  visibleFit?: Readonly<Record<string, unknown>> | null,
): Record<string, unknown> {
  const update: Record<string, unknown> = {};
  for (const axis of axes) {
    const homeAxis = (home?.[axis] ?? {}) as HomeAxis;
    const manual = homeAxis.autorange === false ? finiteRange(homeAxis.range) : null;
    const fit = manual ? null : finiteRange(visibleFit?.[`${axis}.range`]);
    if (manual || fit) {
      update[`${axis}.autorange`] = false;
      update[`${axis}.range`] = [...(manual ?? fit)!];
    } else {
      update[`${axis}.autorange`] = true;
    }
    const bounds = homeAxis.autorangeoptions ?? {};
    update[`${axis}.autorangeoptions.minallowed`] = typeof bounds.minallowed === "number" ? bounds.minallowed : null;
    update[`${axis}.autorangeoptions.maxallowed`] = typeof bounds.maxallowed === "number" ? bounds.maxallowed : null;
  }
  return update;
}

export type PlotToolbarResetDeps = {
  /** Plotly's GUI relayout, so a later redraw with the same figure keeps the view. */
  relayout: (graphDiv: HTMLElement, update: Record<string, unknown>) => unknown;
  /** The card's axis ranges before any user zoom (`snapshotAxisRanges`). */
  home?: () => Readonly<Record<string, unknown>> | null | undefined;
  /** Explicit fits of Auto axes to the shown samples, when the card computes them. */
  visibleFit?: () => Readonly<Record<string, unknown>> | null | undefined;
  /** Forget the remembered zoom and close its pointer latch before the reset. */
  forgetZoom?: () => void;
};

function graphLayout(graphDiv: HTMLElement): Record<string, unknown> | null {
  const div = graphDiv as HTMLElement & { _fullLayout?: Record<string, unknown>; layout?: Record<string, unknown> };
  return div._fullLayout ?? div.layout ?? null;
}

/**
 * Fit to data. The remembered zoom is cleared by the autorange event itself (as a
 * double-click is), so a card's own autoscale handling still runs for it.
 */
export function runFitToData(graphDiv: HTMLElement, deps: PlotToolbarResetDeps): unknown {
  return deps.relayout(graphDiv, fitToDataUpdate(cartesianAxisNames(graphLayout(graphDiv))));
}

/**
 * Back to my axis ranges. The zoom memory is cleared first, with its pointer latch
 * closed, so the ranges this sets are never recorded as the user's zoom.
 */
export function runBackToAxisRanges(graphDiv: HTMLElement, deps: PlotToolbarResetDeps): unknown {
  deps.forgetZoom?.();
  const update = backToAxisRangesUpdate(
    cartesianAxisNames(graphLayout(graphDiv)),
    deps.home?.() ?? null,
    deps.visibleFit?.() ?? null,
  );
  return deps.relayout(graphDiv, update);
}
