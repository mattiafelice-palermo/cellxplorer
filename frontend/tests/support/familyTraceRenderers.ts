/** Load the six production trace builders once, without a DOM or Plotly. */
import { fileURLToPath } from "node:url";

import type { AnalysisSpec } from "../../src/api.ts";

type Build = (result: unknown, spec: AnalysisSpec, ...rest: unknown[]) => Record<string, any>[];

export interface FamilyRenderers {
  cycles: Build;
  timeCapacity: Build;
  steps: Build;
  dcir: Build;
  chargeability: Build;
  crate: Build;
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
      return {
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
