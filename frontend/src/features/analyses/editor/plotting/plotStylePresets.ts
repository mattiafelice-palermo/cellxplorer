import type { PlotStyle } from "../../../../api";
import { applyPlotStyleGroups, DEFAULT_PLOT_STYLE_GROUPS, type PlotStyleGroupId } from "./plotStyleGroups.ts";

/**
 * Apply a whole preset, optionally with its axis ranges and tick spacing.
 * Spec 125 D4: this is the default group choice of `applyPlotStyleGroups`.
 */
export function applyPlotStylePreset(
  current: PlotStyle,
  preset: PlotStyle,
  applyRanges: boolean,
  applyTicks: boolean,
): PlotStyle {
  const groups = new Set<PlotStyleGroupId>(DEFAULT_PLOT_STYLE_GROUPS);
  if (applyRanges) groups.add("ranges");
  if (applyTicks) groups.add("ticks");
  return applyPlotStyleGroups(current, preset, groups);
}
