import type { AnalysisSpec } from "../../../../../api";
import { effectiveColorSlots } from "../../plotting/colorSlots.ts";
import { currentPlotStyle } from "../../plotting/plotStyle.ts";

/**
 * The spec a retained or placeholder Time/Capacity result is drawn with.
 *
 * It keeps the request the result answers, so its computation may be older than the draft. Visibility,
 * membership and the slots that belong to that membership are local concerns and always live.
 */
function retainedRenderSpec(retained: AnalysisSpec, live: AnalysisSpec): AnalysisSpec {
  return {
    ...retained,
    selection: live.selection,
    color_slots: live.color_slots,
    presentation: { ...retained.presentation, hidden_series_ids: live.presentation.hidden_series_ids },
  };
}

/** The spec the figure on screen is drawn with. A live result already answers the live spec. */
export function timeCapacityRenderSpec(answered: AnalysisSpec, live: AnalysisSpec): AnalysisSpec {
  return answered === live ? live : retainedRenderSpec(answered, live);
}

/** Everything but the data that changes the drawn Time/Capacity figure. */
export function timeCapacityViewSignature(renderSpec: AnalysisSpec, config: unknown): string {
  return JSON.stringify({
    cfg: config,
    legend: renderSpec.presentation.legend,
    colorSlots: effectiveColorSlots(renderSpec),
    style: currentPlotStyle(renderSpec, "time_capacity"),
  });
}
