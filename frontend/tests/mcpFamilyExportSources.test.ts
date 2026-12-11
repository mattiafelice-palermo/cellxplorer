import assert from "node:assert/strict";
import test from "node:test";

import type { AnalysisSpec } from "../src/api.ts";
import { BROWSER_STUBS, loadBundled } from "./support/testBundle.ts";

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
      const base = "src/features/analyses/editor/";
      const { source, steps, dcir, charge, rate } = await loadBundled({
        name: "mcp-family-export-sources",
        entries: {
          source: base + "artifacts/savedPlotExportSource.ts",
          steps: base + "families/steps/StepsPlotCard.tsx",
          dcir: base + "families/dcir/DcirPlotCard.tsx",
          charge: base + "families/chargeability/ChargeabilityPlotCard.tsx",
          rate: base + "families/rate-capability/RateCapabilityPlotCard.tsx",
        },
        ...BROWSER_STUBS,
      });
      return {
        steps: source.stepsExportSource,
        dcir: source.dcirExportSource,
        chargeability: source.chargeabilityExportSource,
        rateCapability: source.rateCapabilityExportSource,
        cards: { steps, dcir, charge, rate },
      };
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
