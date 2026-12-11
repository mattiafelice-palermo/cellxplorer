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
import { plotlyGuiRelayout } from "./plotRuntime";

const plotlyIcons = (PlotlyLib as unknown as { Icons: Record<string, unknown> }).Icons;

/** Spec 133 C: the main analysis plot zooms on the plain wheel. */
export { ANALYSIS_PLOT_NAVIGATION } from "./plotNavigation";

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
  /** Plotly's responsive mode; off for a plot without a CSS height (see `plotToolbarConfig`). */
  responsive?: boolean;
};

/**
 * Spec 133 Part B: the Plotly config of every analysis plot. The returned object only
 * changes when the button set or legend editing changes: react-plotly.js treats a new
 * config as a full redraw, so the callbacks are read through refs.
 */
export function usePlotToolbarConfig(options: PlotToolbarOptions): Partial<Plotly.Config> {
  const deps = useRef<PlotToolbarResetDeps>({ relayout: plotlyGuiRelayout });
  deps.current = {
    relayout: plotlyGuiRelayout,
    home: options.homeAxes,
    visibleFit: options.visibleFit,
    forgetZoom: options.forgetZoom,
  };
  const { manualRanges, familyButtons, legendEditable, responsive } = options;
  return useMemo(() => {
    const fitToData: PlotToolbarButton = {
      name: FIT_TO_DATA_BUTTON,
      title: FIT_TO_DATA_TITLE,
      icon: plotlyIcons.autoscale,
      click: (graphDiv) => void runFitToData(graphDiv, deps.current),
    };
    const backToAxisRanges: PlotToolbarButton | null = manualRanges
      ? {
          name: BACK_TO_AXIS_RANGES_BUTTON,
          title: BACK_TO_AXIS_RANGES_TITLE,
          icon: plotlyIcons.home,
          click: (graphDiv) => void runBackToAxisRanges(graphDiv, deps.current),
        }
      : null;
    return plotToolbarConfig({
      groups: plotToolbarGroups({ fitToData, backToAxisRanges, familyButtons }),
      legendEditable,
      responsive,
    }) as Partial<Plotly.Config>;
  }, [manualRanges, familyButtons, legendEditable, responsive]);
}
