/**
 * What the Series appearance editor lists for Cycles and Time/Capacity, and the default style each
 * row starts from (spec 120).
 *
 * Kept out of the panel so a test can compare these rows with the traces the plot really draws.
 * Pure by design — no React, no Plotly, no network.
 */
import type { AnalysisSpec, ComputeResult, PlotStyle, TimeCapacityResult } from "../../../../api";
import { isAnalysisSampleHidden } from "../policies/analysisVisibility.ts";
import { normalizeVoltageChannels } from "../policies/voltageChannelPolicy.ts";
import { cyclesBaseFor, sampleSlotsForResult, timeCapacityBaseFor, type SeriesBaseFor } from "./seriesBaseStyle.ts";
import { cyclesSeriesDescriptors, timeCapacitySeriesDescriptors, type SeriesDescriptor } from "./seriesStyling.ts";

/** Hidden samples are not listed. Their colours stay reserved: see the base resolvers below. */
export function cyclesEditorDescriptors(
  spec: AnalysisSpec,
  result: Pick<ComputeResult, "aggregates" | "cell_series">,
  includeCoulombicEfficiency: boolean,
  primaryMeasureLabel?: string,
): SeriesDescriptor[] {
  const hiddenGroups = new Set(spec.selection.hidden_replicate_group_ids ?? []);
  return cyclesSeriesDescriptors(
    result.aggregates.filter((aggregate) => !hiddenGroups.has(aggregate.group_id)),
    result.cell_series.filter((series) => !isAnalysisSampleHidden(spec, series)),
    spec.presentation.show_individual_cells,
    includeCoulombicEfficiency,
    primaryMeasureLabel,
  );
}

export function cyclesEditorBaseFor(
  spec: AnalysisSpec,
  result: Pick<ComputeResult, "aggregates" | "cell_series">,
  style: PlotStyle,
): SeriesBaseFor {
  return cyclesBaseFor(style, sampleSlotsForResult(spec, result.cell_series, result.aggregates));
}

function voltageChannels(result: Pick<TimeCapacityResult, "settings">) {
  return result.settings.view === "voltage_current"
    ? normalizeVoltageChannels(result.settings.voltage_channels, result.settings.voltage_channel)
    : [];
}

export function timeCapacityEditorDescriptors(spec: AnalysisSpec, result: TimeCapacityResult): SeriesDescriptor[] {
  return timeCapacitySeriesDescriptors(
    result.cell_traces.filter((trace) => !isAnalysisSampleHidden(spec, trace)),
    voltageChannels(result),
    { ...result.settings, ...spec.computation.time_capacity },
  );
}

export function timeCapacityEditorBaseFor(spec: AnalysisSpec, result: TimeCapacityResult, style: PlotStyle): SeriesBaseFor {
  return timeCapacityBaseFor(style, sampleSlotsForResult(spec, result.cell_traces), {
    multipleChannels: voltageChannels(result).length > 1,
  });
}
