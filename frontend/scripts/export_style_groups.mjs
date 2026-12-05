// Exports the app's plot-style model for the MCP figure-style tools (Spec 126.10): the style
// defaults after normalization, the style groups and the owner of every style field. The frontend
// (`plotStyle.ts`, `plotStyleGroups.ts`) stays the single source; the backend ports the group
// semantics to Python and a test compares the port with `--apply` below.
//
//   node frontend/scripts/export_style_groups.mjs            write backend/app/assets/mcp_style_groups.json
//   node frontend/scripts/export_style_groups.mjs --check    exit 1 when the committed file is stale
//   node frontend/scripts/export_style_groups.mjs --apply    stdin {cases:[{current, source, groups}]} -> applyPlotStyleGroups each
//   node frontend/scripts/export_style_groups.mjs --normalize  stdin {styles:[...]} -> normalizePlotStyle each
//   node frontend/scripts/export_style_groups.mjs --series     stdin {cases:[{style, cells, groups}]} -> the app's
//        key of every line and how the app's resolver styles a Cycles plot's lines with that style (Spec 126.18)
//
// Loaded directly by Node (erasable TypeScript only). Output is deterministic.
import { readFileSync, writeFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

import { normalizePlotStyle } from "../src/features/analyses/editor/plotting/plotStyle.ts";
import {
  DEFAULT_PLOT_STYLE_GROUPS,
  PLOT_AXIS_FIELD_GROUPS,
  PLOT_STYLE_FIELD_GROUPS,
  PLOT_STYLE_GROUPS,
  applyPlotStyleGroups,
} from "../src/features/analyses/editor/plotting/plotStyleGroups.ts";
import { cycleCeSeriesKey } from "../src/features/analyses/editor/families/cycles/cycleVisibility.ts";
import { cyclesBaseFor } from "../src/features/analyses/editor/plotting/seriesBaseStyle.ts";
import {
  cyclesSeriesDescriptors,
  resolveAllSeriesStyles,
  timeCapacitySeriesDescriptor,
  timeCapacityVoltageSeriesDescriptor,
} from "../src/features/analyses/editor/plotting/seriesStyling.ts";

const here = dirname(fileURLToPath(import.meta.url));
export const OUTPUT_PATH = resolve(here, "../../backend/app/assets/mcp_style_groups.json");

export function buildStyleGroups() {
  return {
    source: "frontend/src/features/analyses/editor/plotting/plotStyleGroups.ts",
    generator: "frontend/scripts/export_style_groups.mjs",
    groups: PLOT_STYLE_GROUPS.map(({ id, label, description }) => ({ id, label, description })),
    default_groups: PLOT_STYLE_GROUPS.map((group) => group.id).filter((id) => DEFAULT_PLOT_STYLE_GROUPS.has(id)),
    field_groups: { ...PLOT_STYLE_FIELD_GROUPS },
    axis_field_groups: { ...PLOT_AXIS_FIELD_GROUPS },
    // The style a plot with no stored style resolves to: normalizePlotStyle(undefined).
    defaults: normalizePlotStyle(undefined),
  };
}

export function renderStyleGroups() {
  return JSON.stringify(buildStyleGroups(), null, 2) + "\n";
}

const VOLTAGE_CHANNELS = ["voltage", "working_potential", "counter_potential"];

/**
 * The app's own key for every line of the given cells and groups, and the Cycles lines (CE overlay
 * included) resolved with ``style`` exactly as the plot card and the Series appearance editor do.
 */
export function seriesCase({ style, cells = [], groups = [] }) {
  const normalized = normalizePlotStyle(style);
  const ce = [99.5, 99.7];
  const aggregates = groups.map(({ group_id, group_name }) => ({
    group_id,
    group_name,
    quantities: { coulombic_efficiency_pct: { mean: ce } },
  }));
  const cellSeries = cells.map(({ cell_id, label }) => ({
    cell_id,
    label,
    cell_name: label,
    group_id: null,
    group_name: null,
    quantities: { coulombic_efficiency_pct: ce },
  }));
  const descriptors = cyclesSeriesDescriptors(aggregates, cellSeries, true, true);
  const slots = Object.fromEntries(
    [...groups.map((g) => `g${g.group_id}`), ...cells.map((c) => `c${c.cell_id}`)].map((key, index) => [key, index]),
  );
  const resolved = resolveAllSeriesStyles({
    descriptors,
    baseFor: cyclesBaseFor(normalized, slots),
    rules: normalized.series_rules,
    overrides: normalized.series_overrides,
    linkSecondaryColors: normalized.link_secondary_colors ?? false,
    secondaryNameMode: normalized.secondary_name_mode ?? "independent",
    secondaryNameSuffix: normalized.secondary_name_suffix ?? null,
  });
  const keys = {};
  const lines = [
    ...cells.map((c) => ({ kind: "cell", id: c.cell_id, trace: { cell_id: c.cell_id, group_id: null, label: c.label } })),
    ...groups.map((g) => ({ kind: "group", id: g.group_id, trace: { cell_id: 0, group_id: g.group_id, label: g.group_name, group_name: g.group_name } })),
  ];
  for (const { kind, id, trace } of lines) {
    const base = timeCapacitySeriesDescriptor(trace).key;
    keys[`${kind}:${id}:`] = base;
    keys[`${kind}:${id}:ce`] = cycleCeSeriesKey(base);
    for (const channel of VOLTAGE_CHANNELS) {
      keys[`${kind}:${id}:${channel}`] = timeCapacityVoltageSeriesDescriptor(trace, channel).key;
    }
  }
  const styled = {};
  for (const [key, value] of resolved) {
    styled[key] = { name: value.name, show_in_legend: value.showInLegend, hidden: value.hidden, color: value.color };
  }
  return { keys, resolved: styled };
}

function readStdin() {
  return JSON.parse(readFileSync(0, "utf8"));
}

const invoked = process.argv[1] && import.meta.url === pathToFileURL(resolve(process.argv[1])).href;
if (invoked) {
  if (process.argv.includes("--apply")) {
    // {cases: [{current, source, groups}, ...]} answers a list in one run (Node starts slowly).
    const { cases } = readStdin();
    process.stdout.write(
      JSON.stringify(cases.map(({ current, source, groups }) => applyPlotStyleGroups(current, source, new Set(groups)))),
    );
  } else if (process.argv.includes("--series")) {
    const { cases } = readStdin();
    process.stdout.write(JSON.stringify(cases.map(seriesCase)));
  } else if (process.argv.includes("--normalize")) {
    const { styles } = readStdin();
    process.stdout.write(JSON.stringify(styles.map((style) => normalizePlotStyle(style))));
  } else {
    const text = renderStyleGroups();
    if (process.argv.includes("--check")) {
      let current = "";
      try {
        current = readFileSync(OUTPUT_PATH, "utf8").replace(/\r\n/g, "\n");
      } catch {
        /* missing counts as stale */
      }
      if (current !== text) {
        console.error("backend/app/assets/mcp_style_groups.json is stale; run: node frontend/scripts/export_style_groups.mjs");
        process.exit(1);
      }
    } else {
      writeFileSync(OUTPUT_PATH, text, "utf8");
      console.log(`Wrote ${OUTPUT_PATH}`);
    }
  }
}
