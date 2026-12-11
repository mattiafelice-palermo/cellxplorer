/** Load the six production trace builders once, without a DOM or Plotly. */
import { loadBundled } from "./testBundle.ts";

import type { AnalysisSpec, PlotStyle } from "../../src/api.ts";
import type { SeriesBaseFor } from "../../src/features/analyses/editor/plotting/seriesBaseStyle.ts";
import type { SeriesDescriptor } from "../../src/features/analyses/editor/plotting/seriesStyling.ts";

type Build = (result: unknown, spec: AnalysisSpec, ...rest: unknown[]) => Record<string, any>[];

export interface FamilyRenderers {
  cycles: Build;
  timeCapacity: Build;
  steps: Build;
  dcir: Build;
  chargeability: Build;
  crate: Build;
  /** The rows and default styles these tabs hand to the appearance editor. */
  editor: Record<string, {
    descriptors: (result: any, spec: AnalysisSpec) => SeriesDescriptor[];
    baseFor: (result: any, style: PlotStyle) => SeriesBaseFor;
  }>;
}

const FAMILIES = "src/features/analyses/editor/families/";
let loaded: Promise<FamilyRenderers> | undefined;

export function loadFamilyRenderers(): Promise<FamilyRenderers> {
  loaded ??= (async () => {
    const { cycles, timeCapacity, steps, dcir, chargeability, crate } = await loadBundled({
      name: "family-renderers",
      entries: {
        cycles: `${FAMILIES}cycles/CyclePlotCard.tsx`,
        timeCapacity: `${FAMILIES}time-capacity/TimeCapacityPlotCard.tsx`,
        steps: `${FAMILIES}steps/StepsPlotCard.tsx`,
        dcir: `${FAMILIES}dcir/DcirPlotCard.tsx`,
        chargeability: `${FAMILIES}chargeability/ChargeabilityPlotCard.tsx`,
        crate: `${FAMILIES}rate-capability/RateCapabilityPlotCard.tsx`,
      },
      stubs: { "plotly.js-dist-min": "export default {};" },
      suffixStubs: { "/components/Plot": "export default {};" },
    });
    {
      return {
        editor: {
          steps: {
            descriptors: (result, spec) => steps.stepsSeriesDescriptors(steps.stepsVisibleSeries(result, spec)),
            baseFor: (result, style) => steps.stepsEditorBaseFor(result)(style),
          },
          dcir: {
            descriptors: (result, spec) => dcir.dcirSeriesDescriptors(dcir.dcirVisibleSeries(result, spec)),
            baseFor: (result, style) => dcir.dcirEditorBaseFor(result)(style),
          },
          chargeability: {
            descriptors: (result, spec) => chargeability.chargeabilitySeriesDescriptors(
              chargeability.chargeabilityEditorMatches(result, spec), result),
            baseFor: (result, style) => chargeability.chargeabilityEditorBaseFor(result)(style),
          },
          crate: {
            descriptors: (result, spec) => crate.rateCapabilitySeriesDescriptors(result, spec),
            baseFor: (result, style) => crate.rateCapabilityEditorBaseFor(result)(style),
          },
        },
        cycles: cycles.cycleTracesForResult,
        timeCapacity: timeCapacity.timeCapacityTracesForResult,
        steps: steps.stepsTracesForResult,
        dcir: dcir.dcirTracesForResult,
        chargeability: chargeability.chargeabilityTracesForResult,
        crate: crate.rateCapabilityTracesForResult,
      } as FamilyRenderers;
    }
  })();
  return loaded;
}
