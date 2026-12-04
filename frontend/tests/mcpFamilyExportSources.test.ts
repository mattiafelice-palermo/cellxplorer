import assert from "node:assert/strict";
import test from "node:test";
import { fileURLToPath } from "node:url";

import type { AnalysisSpec } from "../src/api.ts";

// Spec 126.8: the AI figure renderer draws every family through the saved-plot
// export builders. This loads them with the plot surfaces stubbed, then checks
// that each family's source is its card's traces and layout for the same inputs.

type Source = { traces: any[]; pngTraces: any[]; layout: Record<string, any> };
interface Sources {
  steps: (result: any, spec: AnalysisSpec) => Source;
  dcir: (result: any, spec: AnalysisSpec) => Source;
  chargeability: (result: any, spec: AnalysisSpec) => Source;
  rateCapability: (result: any, spec: AnalysisSpec) => Source;
  cards: Record<string, any>;
}

let loading: Promise<Sources> | undefined;

function load(): Promise<Sources> {
  if (!loading) {
    loading = (async () => {
      const { createServer } = await import("vite");
      const virtual = "virtual:spec-126-8-stub:";
      const stubPlugin = {
        name: "spec-126-8-stubs",
        enforce: "pre" as const,
        resolveId(id: string) {
          const normalized = id.replaceAll("\\", "/");
          if (id === "plotly.js-dist-min") return virtual + "plotly";
          if (normalized.endsWith("/components/Plot")) return virtual + "plot";
          return undefined;
        },
        load(id: string) {
          if (id === virtual + "plotly") return "export default {};";
          if (id === virtual + "plot") return "export default ()=>null;";
          return undefined;
        },
      };
      const server = await createServer({
        root: fileURLToPath(new URL("../", import.meta.url)),
        configFile: false,
        plugins: [stubPlugin],
        optimizeDeps: { exclude: ["plotly.js-dist-min"] },
        // Not externalized, so the stub below stands in for the browser-only build.
        ssr: { noExternal: ["plotly.js-dist-min"] },
        server: { middlewareMode: true },
        appType: "custom",
        logLevel: "error",
      });
      try {
        const base = "/src/features/analyses/editor/";
        const source = await server.ssrLoadModule(base + "artifacts/savedPlotExportSource.ts");
        const steps = await server.ssrLoadModule(base + "families/steps/StepsPlotCard.tsx");
        const dcir = await server.ssrLoadModule(base + "families/dcir/DcirPlotCard.tsx");
        const charge = await server.ssrLoadModule(base + "families/chargeability/ChargeabilityPlotCard.tsx");
        const rate = await server.ssrLoadModule(base + "families/rate-capability/RateCapabilityPlotCard.tsx");
        return {
          steps: source.stepsExportSource,
          dcir: source.dcirExportSource,
          chargeability: source.chargeabilityExportSource,
          rateCapability: source.rateCapabilityExportSource,
          cards: { steps, dcir, charge, rate },
        };
      } finally {
        await server.close();
      }
    })();
  }
  return loading;
}

const spec = (extra: Record<string, unknown> = {}) =>
  ({
    selection: { entries: [], exclusions: [] },
    presentation: { hidden_series_ids: [], plot_style: {} },
    computation: {},
    aggregation: {},
    ...extra,
  }) as unknown as AnalysisSpec;

const stepsResult = {
  cell_series: [
    {
      series_id: "s1", cell_id: 1, cell_name: "Cell A", segment_id: "seg", segment_name: "Charge", label: "Cell A",
      x_occurrence: [1, 2, 3], x_cycle: [1, 2, 3], x_time: [0, 1, 2],
      quantities: { time: [10, 11, 12] }, n_blocks: 3,
    },
  ],
  steps: { series: [], mode: "union" },
  badges: [],
};
const dcirResult = {
  cell_series: [
    {
      series_id: "d1", cell_id: 1, cell_name: "Cell A", segment_id: "seg", segment_name: "Pulse", label: "Cell A",
      direction: "discharge", c_rate: 1, current_ma: 100,
      x_occurrence: [1, 2], x_cycle: [1, 2], x_time: [0, 1],
      quantities: { dcir_mohm: [100, 110], dcir_change_pct: [0, 10] }, n_measurements: 2,
    },
  ],
  badges: [],
};
const chargeabilityResult = {
  matches: [], candidates: [], cells: [],
  available_filters: { initial_soc_pct: [], final_soc_pct: [], current_ceiling_c: [], target_voltage_v: [] },
  compatibility: { compatible: true },
};
const rateResult = {
  blocks: [], detected_blocks: [], points: [],
  available: { charge_rates_c: [], discharge_rates_c: [], charge_fixed_rates_c: [], discharge_fixed_rates_c: [], charge_structures: [] },
};

test("each family's export source is its card's traces and layout", async () => {
  const sources = await load();
  const { steps, dcir, charge, rate } = sources.cards;
  const cases: Array<[string, Source, any[], (traces: any[]) => unknown]> = [
    ["steps", sources.steps(stepsResult, spec()), steps.stepsTracesForResult(stepsResult, spec()),
      (t) => steps.stepsLayoutForSpec(spec(), t)],
    ["dcir", sources.dcir(dcirResult as any, spec()), dcir.dcirTracesForResult(dcirResult, spec()),
      (t) => dcir.dcirLayoutForSpec(spec(), t)],
    ["chargeability", sources.chargeability(chargeabilityResult, spec()),
      charge.chargeabilityTracesForResult(chargeabilityResult, spec()),
      (t) => charge.chargeabilityLayoutForSpec(spec(), chargeabilityResult, t)],
    ["rate capability", sources.rateCapability(rateResult, spec()),
      rate.rateCapabilityTracesForResult(rateResult, spec()),
      (t) => rate.rateCapabilityLayoutForSpec(spec(), rateResult, t)],
  ];
  for (const [name, built, traces, layoutOf] of cases) {
    assert.deepEqual(built.traces, traces, `${name} traces`);
    assert.equal(built.pngTraces, built.traces, `${name} draws the same traces into a PNG`);
    assert.deepEqual(built.layout, layoutOf(traces), `${name} layout`);
  }
  assert.ok(cases[0][1].traces.length > 0, "a Steps series is drawn");
  assert.ok(cases[1][1].traces.length > 0, "a DCIR series is drawn");
});
