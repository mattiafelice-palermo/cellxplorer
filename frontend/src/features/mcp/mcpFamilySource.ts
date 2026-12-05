// The figure source of an AI task's plot, built by the same family builders as its saved-plot export
// (Specs 126.8, 126.12): shared by the figure render host and the Watch panel.
import type { AnalysisSpec, AnalysisTabKey, ComputeResult, McpTaskFamily, TimeCapacityResult } from "../../api";
import {
  chargeabilityExportSource,
  cyclesExportSource,
  dcirExportSource,
  rateCapabilityExportSource,
  stepsExportSource,
  timeCapacityFigureBase,
  timeCapacityFigureSource,
  type SavedPlotExportSource,
} from "../analyses/editor/artifacts/savedPlotExportSource";

/** The saved-plot tab each family is drawn and styled under. */
export const FAMILY_TAB: Record<McpTaskFamily, AnalysisTabKey> = {
  cycles: "cycles",
  steps: "steps",
  dcir: "dcir",
  chargeability: "chargeability",
  rate_capability: "crate",
  time_capacity: "time_capacity",
};

/** The family's figure, from the same builders as its saved-plot export (Spec 126.8). */
export function sourceFor(family: McpTaskFamily, result: unknown, spec: AnalysisSpec): SavedPlotExportSource {
  switch (family) {
    case "steps":
      return stepsExportSource(result as Parameters<typeof stepsExportSource>[0], spec);
    case "dcir":
      return dcirExportSource(result as Parameters<typeof dcirExportSource>[0], spec);
    case "chargeability":
      return chargeabilityExportSource(result as Parameters<typeof chargeabilityExportSource>[0], spec);
    case "rate_capability":
      return rateCapabilityExportSource(result as Parameters<typeof rateCapabilityExportSource>[0], spec);
    case "time_capacity":
      throw new Error("Time/Capacity is drawn from its overview and full-detail rows.");
    default:
      return cyclesExportSource(result as ComputeResult, spec);
  }
}

/** The Watch panel's source: Time/Capacity is drawn from its overview alone (no full-detail request). */
export function watchSourceFor(family: McpTaskFamily, result: unknown, spec: AnalysisSpec): SavedPlotExportSource {
  if (family !== "time_capacity") return sourceFor(family, result, spec);
  const overview = result as TimeCapacityResult;
  return timeCapacityFigureSource(overview, spec, timeCapacityFigureBase(overview, spec), null);
}
