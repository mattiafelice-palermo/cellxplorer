import type { AnalysisSpec, AnalysisTabKey, PlotStyle, SavedAnalysisPlot } from "../../../../api";
import { currentPlotStyle } from "../plotting/plotStyle.ts";
import { applyPlotStyleGroups, type PlotStyleGroupId } from "../plotting/plotStyleGroups.ts";

// Spec 125 D6: copy chosen style groups into several saved plots, and undo it.

/**
 * What a batch changed in one saved plot: its style for one tab. Undo puts
 * back only that, so a later save of the plot's other tabs, or of anything
 * else, is not reverted with it.
 */
export interface SavedPlotStyleSnapshot {
  tab: AnalysisTabKey;
  tabStyle: Partial<PlotStyle> | undefined;
  hadTabStyle: boolean;
  hadPlotStyles: boolean;
  modifiedAt: string;
  appliedAt: string;
}

const clone = <T,>(value: T): T => (value === undefined ? value : structuredClone(value));

/** A saved plot's style for its tab, resolved the same way the open plot's is. */
export function savedPlotStyle(plot: SavedAnalysisPlot, tab: AnalysisTabKey): PlotStyle {
  return currentPlotStyle({ presentation: plot.presentation } as AnalysisSpec, tab);
}

export function applyStyleToSavedPlots(
  plots: readonly SavedAnalysisPlot[],
  targetIds: ReadonlySet<string>,
  tab: AnalysisTabKey,
  source: PlotStyle,
  groups: ReadonlySet<PlotStyleGroupId>,
  modifiedAt: string,
): { plots: SavedAnalysisPlot[]; previous: Record<string, SavedPlotStyleSnapshot> } {
  const previous: Record<string, SavedPlotStyleSnapshot> = {};
  const next = plots.map((plot) => {
    if (!targetIds.has(plot.id) || plot.tab !== tab) return plot;
    const styles = plot.presentation.plot_styles;
    previous[plot.id] = {
      tab,
      tabStyle: clone(styles?.[tab]),
      hadTabStyle: Boolean(styles && tab in styles),
      hadPlotStyles: "plot_styles" in plot.presentation,
      modifiedAt: plot.modified_at,
      appliedAt: modifiedAt,
    };
    const applied = applyPlotStyleGroups(savedPlotStyle(plot, tab), source, groups);
    return {
      ...plot,
      presentation: {
        ...plot.presentation,
        plot_styles: { ...(styles ?? {}), [tab]: applied },
      },
      modified_at: modifiedAt,
    };
  });
  return { plots: next, previous };
}

/** Put back what `applyStyleToSavedPlots` changed, for the plots that still exist. */
export function restoreSavedPlotStyles(
  plots: readonly SavedAnalysisPlot[],
  previous: Readonly<Record<string, SavedPlotStyleSnapshot>>,
): SavedAnalysisPlot[] {
  return plots.map((plot) => {
    const snapshot = previous[plot.id];
    if (!snapshot) return plot;
    const presentation = { ...plot.presentation };
    const styles = { ...(presentation.plot_styles ?? {}) } as Record<string, PlotStyle>;
    if (snapshot.hadTabStyle) styles[snapshot.tab] = clone(snapshot.tabStyle) as PlotStyle;
    else delete styles[snapshot.tab];
    if (!snapshot.hadPlotStyles && Object.keys(styles).length === 0) delete presentation.plot_styles;
    else presentation.plot_styles = styles as AnalysisSpec["presentation"]["plot_styles"];
    // A plot saved again after the batch keeps its newer time.
    const modified_at = plot.modified_at === snapshot.appliedAt ? snapshot.modifiedAt : plot.modified_at;
    return { ...plot, presentation, modified_at };
  });
}
