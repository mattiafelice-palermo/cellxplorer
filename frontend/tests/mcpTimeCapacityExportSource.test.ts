import assert from "node:assert/strict";
import test from "node:test";
import { fileURLToPath } from "node:url";

import type { AnalysisSpec } from "../src/api.ts";

// Spec 126.9: the AI figure renderer draws Time/Capacity from the same layout and traces as the
// saved-plot export: the overview result sets the layout, the full-detail rows (when the backend
// returns them) replace the overview traces. This loads the builders with the plot surfaces stubbed.

interface Loaded {
  source: Record<string, any>;
  card: Record<string, any>;
  plotExport: Record<string, any>;
}

let loading: Promise<Loaded> | undefined;

function load(): Promise<Loaded> {
  if (!loading) {
    loading = (async () => {
      const { createServer } = await import("vite");
      const virtual = "virtual:spec-126-9-stub:";
      const stubPlugin = {
        name: "spec-126-9-stubs",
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
        ssr: { noExternal: ["plotly.js-dist-min"] },
        server: { middlewareMode: true },
        appType: "custom",
        logLevel: "error",
      });
      try {
        const base = "/src/features/analyses/editor/";
        return {
          source: await server.ssrLoadModule(base + "artifacts/savedPlotExportSource.ts"),
          card: await server.ssrLoadModule(base + "families/time-capacity/TimeCapacityPlotCard.tsx"),
          plotExport: await server.ssrLoadModule(base + "plotting/plotExport.ts"),
        };
      } finally {
        await server.close();
      }
    })();
  }
  return loading;
}

const spec = (settings: Record<string, unknown> = {}, selection: Record<string, unknown> = {}) =>
  ({
    selection: { entries: [{ kind: "cell", ref_id: 1 }], exclusions: [], ...selection },
    presentation: { show_individual_cells: true, hidden_series_ids: [], plot_style: {} },
    computation: {
      time_capacity: {
        x_axis: "time", time_unit: "min", display_mode: "consecutive", view: "voltage_current",
        voltage_channels: ["voltage"], stacked: false, ...settings,
      },
    },
    aggregation: { min_n_for_band: 2 },
  }) as unknown as AnalysisSpec;

const result = (scale = 1) => ({
  cell_traces: [
    {
      cell_id: 1, cell_name: "Cell A", label: "Cell A", group_id: null, group_name: null, excluded: false,
      active_mass_mg: 10, nominal_capacity_mah: 2, electrode_area_cm2: 4,
      cycle: [1, 1, 1, 2, 2, 2],
      display_x: [0, 1, 2, 3, 4, 5].map((v) => v * scale),
      time_s: [], capacity_mah: [], capacity_mah_g: [], capacity_mah_cm2: [],
      voltage_v: [3, 3.5, 4, 3.9, 3.5, 3.1], current_ma: [2, 2, 0, -2, -2, 0],
      phase: ["charge", "charge", "rest", "discharge", "discharge", "rest"],
      status: [], derivative_x: [], derivative_y: [],
      segments: [], source_descriptors: [], sources: [], source_index: [0, 0, 0, 0, 0, 0],
      source_boundary_indices: [], display_sampled: false, display_break_before: [], display_cycle_spans: {},
    },
  ],
  badges: [],
  settings: {},
  voltage_channels: {},
  rendering: {},
});

test("the figure base is the card's layout and carries a Manual x range for the full-detail rows", async () => {
  const { source, card } = await load();
  const overview = result();
  const plain = spec();
  const base = source.timeCapacityFigureBase(overview, plain);
  const scientific = base.scientific;
  const traces = card.timeCapacityTracesForResult(overview, scientific, false, true, false);
  assert.deepEqual(base.layout, card.timeCapacityLayout(overview, scientific, traces));
  assert.equal(base.xRange, null, "an automatic x axis asks for the full extent");
  assert.deepEqual(scientific.selection.exclusions, [], "sample visibility is a display filter");
});

test("the exported figure uses the full-detail rows when they draw something, else the overview", async () => {
  const { source, card } = await load();
  const overview = result();
  const detail = result(2);
  const plain = spec();
  const base = source.timeCapacityFigureBase(overview, plain);

  const withRows = source.timeCapacityFigureSource(overview, plain, base, detail);
  assert.deepEqual(withRows.traces, card.timeCapacityTracesForResult(detail, plain));
  assert.equal(withRows.usedOverviewData, false);
  assert.equal(withRows.layout, base.layout);
  assert.ok(withRows.traces.length > 0, "a Time/Capacity curve is drawn");

  const missing = source.timeCapacityFigureSource(overview, plain, base, null);
  assert.deepEqual(missing.traces, card.timeCapacityTracesForResult(overview, plain));
  assert.equal(missing.usedOverviewData, true);

  const empty = source.timeCapacityFigureSource(overview, plain, base, { ...detail, cell_traces: [] });
  assert.deepEqual(empty.traces, missing.traces, "rows that draw nothing fall back to the overview");
  assert.equal(empty.usedOverviewData, true);
});

test("a hidden sample draws nothing, so the AI figure reports the empty reason instead of an empty image", async () => {
  const { source } = await load();
  const overview = result();
  const hidden = spec({}, { exclusions: [{ cell_id: 1, entry_kind: "cell", entry_ref_id: 1 }] });
  const base = source.timeCapacityFigureBase(overview, hidden);
  const built = source.timeCapacityFigureSource(overview, hidden, base, null);
  assert.equal(built.traces.length, 0);
});

test("the row budget follows the image width and the number of samples", async () => {
  const { source, plotExport } = await load();
  const overview = result();
  for (const width of [800, 1600, 4000]) {
    assert.equal(source.timeCapacityFigureRowBudget(width, overview), plotExport.timeCapacityExportPointBudget(width, 1));
  }
  const two = { ...overview, cell_traces: [overview.cell_traces[0], overview.cell_traces[0]] };
  assert.equal(source.timeCapacityFigureRowBudget(1600, two), plotExport.timeCapacityExportPointBudget(1600, 2));
});
