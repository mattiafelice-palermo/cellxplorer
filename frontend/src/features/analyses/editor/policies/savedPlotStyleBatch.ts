import type { AnalysisSpec, AnalysisTabKey, PlotStyle, SavedAnalysisPlot } from "../../../../api";
import { currentPlotStyle } from "../plotting/plotStyle.ts";
import { applyPlotStyleGroups, type PlotStyleGroupId } from "../plotting/plotStyleGroups.ts";

// Spec 125 D6: copy chosen style groups into several saved plots, and undo it.

/** What a batch changed in one saved plot, enough to restore it exactly. */
export interface SavedPlotStyleSnapshot {
  plotStyles: AnalysisSpec["presentation"]["plot_styles"];
  hadPlotStyles: boolean;
  modifiedAt: string;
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
    previous[plot.id] = {
      plotStyles: clone(plot.presentation.plot_styles),
      hadPlotStyles: "plot_styles" in plot.presentation,
      modifiedAt: plot.modified_at,
    };
    const applied = applyPlotStyleGroups(savedPlotStyle(plot, tab), source, groups);
    return {
      ...plot,
      presentation: {
        ...plot.presentation,
        plot_styles: { ...(plot.presentation.plot_styles ?? {}), [tab]: applied },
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
    if (snapshot.hadPlotStyles) presentation.plot_styles = clone(snapshot.plotStyles);
    else delete presentation.plot_styles;
    return { ...plot, presentation, modified_at: snapshot.modifiedAt };
  });
}
