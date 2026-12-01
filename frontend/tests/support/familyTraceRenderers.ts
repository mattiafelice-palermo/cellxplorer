/** Load the six production trace builders once, without a DOM or Plotly. */
import { fileURLToPath } from "node:url";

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

let loaded: Promise<FamilyRenderers> | undefined;

export function loadFamilyRenderers(): Promise<FamilyRenderers> {
  loaded ??= (async () => {
    const { createServer } = await import("vite");
    const stub = "virtual:family-renderers-stub";
    const server = await createServer({
      root: fileURLToPath(new URL("../../", import.meta.url)),
      configFile: false,
      logLevel: "error",
      plugins: [{
        name: "family-renderers-stubs",
        enforce: "pre" as const,
        resolveId(id: string) {
          const normalized = id.replaceAll("\\", "/");
          if (id === "plotly.js-dist-min" || normalized.endsWith("/components/Plot")) return stub;
          return undefined;
        },
        load: (id: string) => (id === stub ? "export default {};" : undefined),
      }],
      optimizeDeps: { noDiscovery: true, include: [] },
      ssr: { noExternal: ["plotly.js-dist-min"] },
      server: { middlewareMode: true },
      appType: "custom",
    });
    try {
      const load = (path: string) => server.ssrLoadModule(`/src/features/analyses/editor/families/${path}`);
      const cycles = await load("cycles/CyclePlotCard.tsx");
      const timeCapacity = await load("time-capacity/TimeCapacityPlotCard.tsx");
      const steps = await load("steps/StepsPlotCard.tsx");
      const dcir = await load("dcir/DcirPlotCard.tsx");
      const chargeability = await load("chargeability/ChargeabilityPlotCard.tsx");
      const crate = await load("rate-capability/RateCapabilityPlotCard.tsx");
      const base = await server.ssrLoadModule("/src/features/analyses/editor/plotting/seriesBaseStyle.ts");
      return {
        editor: {
          steps: {
            descriptors: (result, spec) => steps.stepsSeriesDescriptors(steps.stepsVisibleSeries(result, spec)),
            baseFor: (result, style) => base.lineBaseFor(style, steps.stepsLineKeys(result.cell_series)),
          },
          dcir: {
            descriptors: (result, spec) => dcir.dcirSeriesDescriptors(dcir.dcirVisibleSeries(result, spec)),
            baseFor: (result, style) => base.lineBaseFor(style, dcir.dcirLineKeys(result.cell_series)),
          },
          chargeability: {
            descriptors: (result) => chargeability.chargeabilitySeriesDescriptors(result.matches, result),
            baseFor: (result, style) => base.lineBaseFor(style, chargeability.chargeabilityLineKeys(result.matches)),
          },
          crate: {
            descriptors: (result, spec) => crate.rateCapabilitySeriesDescriptors(result, spec),
            baseFor: (result, style) => base.rateCapabilityBaseFor(style, crate.rateCapabilityCellKeys(result)),
          },
        },
        cycles: cycles.cycleTracesForResult,
        timeCapacity: timeCapacity.timeCapacityTracesForResult,
        steps: steps.stepsTracesForResult,
        dcir: dcir.dcirTracesForResult,
        chargeability: chargeability.chargeabilityTracesForResult,
        crate: crate.rateCapabilityTracesForResult,
      } as FamilyRenderers;
    } finally {
      await server.close();
    }
  })();
  return loaded;
}
