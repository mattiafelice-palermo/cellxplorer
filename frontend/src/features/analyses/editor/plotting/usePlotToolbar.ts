import PlotlyLib from "plotly.js-dist-min";
import { useMemo, useRef } from "react";

import {
  BACK_TO_AXIS_RANGES_BUTTON,
  BACK_TO_AXIS_RANGES_TITLE,
  FIT_TO_DATA_BUTTON,
  FIT_TO_DATA_TITLE,
  plotToolbarConfig,
  plotToolbarGroups,
  runBackToAxisRanges,
  runFitToData,
  type AxisRangeSnapshot,
  type PlotToolbarButton,
  type PlotToolbarResetDeps,
} from "./plotToolbar";

type PlotlyInternals = {
  _guiRelayout?: (graphDiv: HTMLElement, update: Record<string, unknown>) => unknown;
  relayout: (graphDiv: HTMLElement, update: Record<string, unknown>) => unknown;
  Icons: Record<string, unknown>;
};

const plotly = PlotlyLib as unknown as PlotlyInternals;

/**
 * Plotly's own buttons relayout through `_guiRelayout`, which records the change as
 * the user's, so a later `Plotly.react` with an unchanged figure and `uirevision`
 * keeps the view. The resets do the same, falling back to a plain relayout.
 */
function guiRelayout(graphDiv: HTMLElement, update: Record<string, unknown>): unknown {
  const relayout = plotly._guiRelayout ?? plotly.relayout;
  try {
    return Promise.resolve(relayout(graphDiv, update)).catch(() => undefined);
  } catch {
    // The plot may be unmounting.
    return undefined;
  }
}

export type PlotToolbarOptions = {
  /** Show Back to my axis ranges: the style sets a manual range on a drawn axis. */
  manualRanges: boolean;
  /**
   * The card's axis ranges before any user zoom, read when the button is pressed. Take it
   * with `snapshotAxisRanges` while building the figure: Plotly writes zooms into the
   * layout object it is given.
   */
  homeAxes?: () => AxisRangeSnapshot | null | undefined;
  /** Explicit fits of Auto axes to the shown samples, when the card computes them. */
  visibleFit?: () => Readonly<Record<string, unknown>> | null | undefined;
  /** Forget the card's remembered zoom (and any retained viewport) before Back. */
  forgetZoom?: () => void;
  /** Family buttons, memoized by the caller: a new list rebuilds the plot. */
  familyButtons?: readonly PlotToolbarButton[];
  /** Cycles and Time/Capacity: the legend can be dragged when inside the plot. */
  legendEditable?: boolean;
};

/**
 * Spec 133 Part B: the Plotly config of every analysis plot. The returned object only
 * changes when the button set or legend editing changes: react-plotly.js treats a new
 * config as a full redraw, so the callbacks are read through refs.
 */
export function usePlotToolbarConfig(options: PlotToolbarOptions): Partial<Plotly.Config> {
  const deps = useRef<PlotToolbarResetDeps>({ relayout: guiRelayout });
  deps.current = {
    relayout: guiRelayout,
    home: options.homeAxes,
    visibleFit: options.visibleFit,
    forgetZoom: options.forgetZoom,
  };
  const { manualRanges, familyButtons, legendEditable } = options;
  return useMemo(() => {
    const fitToData: PlotToolbarButton = {
      name: FIT_TO_DATA_BUTTON,
      title: FIT_TO_DATA_TITLE,
      icon: plotly.Icons.autoscale,
      click: (graphDiv) => void runFitToData(graphDiv, deps.current),
    };
    const backToAxisRanges: PlotToolbarButton | null = manualRanges
      ? {
          name: BACK_TO_AXIS_RANGES_BUTTON,
          title: BACK_TO_AXIS_RANGES_TITLE,
          icon: plotly.Icons.home,
          click: (graphDiv) => void runBackToAxisRanges(graphDiv, deps.current),
        }
      : null;
    return plotToolbarConfig({
      groups: plotToolbarGroups({ fitToData, backToAxisRanges, familyButtons }),
      legendEditable,
    }) as Partial<Plotly.Config>;
  }, [manualRanges, familyButtons, legendEditable]);
}
