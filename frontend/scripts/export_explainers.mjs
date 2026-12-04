// Exports the app's plot explainers as plain text for the MCP explain_quantity
// tool (Spec 126.7). The frontend explainer functions stay the single source:
// this script calls them for every quantity and option they branch on and writes
// backend/app/assets/mcp_explainers.json.
//
//   node frontend/scripts/export_explainers.mjs           write the JSON
//   node frontend/scripts/export_explainers.mjs --check   exit 1 when it is stale
//
// The explainer sources are plain TypeScript (erasable syntax only), which Node
// loads directly; no bundler is involved. Output is deterministic: fixed
// iteration order, no timestamps, LF line endings.
import { readFileSync, writeFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

import {
  CYCLE_EXPLAINER_QUANTITIES,
  getCycleQuantityExplainer,
  getDcirExplainer,
  getTimeCapacityExplainer,
} from "../src/features/analyses/editor/plotting/plotExplainers.ts";

const here = dirname(fileURLToPath(import.meta.url));
export const OUTPUT_PATH = resolve(here, "../../backend/app/assets/mcp_explainers.json");

// Stands in for the smoothing window so the text stays a template.
const WINDOW = "{smoothing_window}";

/** The explainer as plain text: formulas and equation readings, no markup tree. */
function plain(explainer) {
  const out = { title: explainer.title, formula: explainer.formula };
  if (explainer.equation) out.equation_reading = explainer.equation.label;
  if (explainer.formulaNote) out.formula_note = explainer.formulaNote;
  if (explainer.secondaryFormula) out.secondary_formula = explainer.secondaryFormula;
  if (explainer.secondaryEquation) out.secondary_equation_reading = explainer.secondaryEquation.label;
  if (explainer.secondaryFormulaNote) out.secondary_formula_note = explainer.secondaryFormulaNote;
  out.requires = [...explainer.requires];
  out.notes = [...explainer.notes];
  return out;
}

function same(a, b) {
  return JSON.stringify(a) === JSON.stringify(b);
}

function cycles() {
  const entries = {};
  for (const quantity of CYCLE_EXPLAINER_QUANTITIES) {
    const base = plain(getCycleQuantityExplainer(quantity, false));
    const variants = { default: base };
    const perGram = plain(getCycleQuantityExplainer(quantity, true));
    if (!same(perGram, base)) variants.per_gram = perGram;
    if (quantity === "fec") {
      variants.fec_discharge = plain(getCycleQuantityExplainer(quantity, false, "discharge"));
    }
    entries[quantity] = variants;
  }
  return {
    options: {
      normalize_by_mass: "true selects the per_gram variant where the quantity has one.",
      fec_convention: "combined_throughput (default) or discharge; only fec differs.",
    },
    quantities: entries,
  };
}

function timeCapacity() {
  const entries = {};
  const xAxes = ["time", "capacity_mah", "capacity_mah_g", "capacity_mah_cm2"];
  const currentAxes = ["none", "current_ma", "current_density", "c_rate"];
  for (const xAxis of xAxes) {
    for (const currentAxis of currentAxes) {
      entries[`voltage_current|${xAxis}|${currentAxis}`] = plain(
        getTimeCapacityExplainer(xAxis, currentAxis, "voltage_current"),
      );
    }
  }
  entries["charge_balance"] = plain(getTimeCapacityExplainer("time", "none", "charge_balance"));
  for (const view of ["dqdv", "dvdq"]) {
    for (const specific of [false, true]) {
      entries[`${view}|${specific ? "specific" : "absolute"}`] = plain(
        getTimeCapacityExplainer("time", "none", view, specific, WINDOW),
      );
    }
  }
  return {
    options: {
      key: "voltage_current|<x_axis>|<current_axis>, charge_balance, or dqdv|dvdq with absolute|specific.",
      smoothing_window: "Replaces {smoothing_window} in the derivative views.",
    },
    views: entries,
  };
}

function dcir() {
  const entries = {};
  for (const quantity of ["absolute", "relative"]) {
    for (const unit of ["mohm", "ohm"]) {
      entries[`${quantity}|${unit}`] = plain(getDcirExplainer(quantity, unit));
    }
  }
  return { options: { key: "<quantity>|<unit>" }, quantities: entries };
}

export function buildExplainers() {
  return {
    source: "frontend/src/features/analyses/editor/plotting/plotExplainers.ts",
    generator: "frontend/scripts/export_explainers.mjs",
    families: { cycles: cycles(), time_capacity: timeCapacity(), dcir: dcir() },
  };
}

export function renderExplainers() {
  return JSON.stringify(buildExplainers(), null, 2) + "\n";
}

const invoked = process.argv[1] && import.meta.url === pathToFileURL(resolve(process.argv[1])).href;
if (invoked) {
  const text = renderExplainers();
  if (process.argv.includes("--check")) {
    let current = "";
    try {
      current = readFileSync(OUTPUT_PATH, "utf8").replace(/\r\n/g, "\n");
    } catch {
      /* missing counts as stale */
    }
    if (current !== text) {
      console.error("backend/app/assets/mcp_explainers.json is stale; run: node frontend/scripts/export_explainers.mjs");
      process.exit(1);
    }
  } else {
    writeFileSync(OUTPUT_PATH, text, "utf8");
    console.log(`Wrote ${OUTPUT_PATH}`);
  }
}
