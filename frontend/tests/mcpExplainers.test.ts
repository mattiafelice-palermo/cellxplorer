import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

import { OUTPUT_PATH, renderExplainers } from "../scripts/export_explainers.mjs";

test("the committed MCP explainer JSON matches the frontend explainers", () => {
  const committed = readFileSync(OUTPUT_PATH, "utf8").replace(/\r\n/g, "\n");
  assert.equal(
    committed,
    renderExplainers(),
    "backend/app/assets/mcp_explainers.json is stale; run: node frontend/scripts/export_explainers.mjs",
  );
});

test("the explainer export is deterministic", () => {
  assert.equal(renderExplainers(), renderExplainers());
});

test("the export carries the fec convention and per-gram variants", () => {
  const data = JSON.parse(renderExplainers());
  const fec = data.families.cycles.quantities.fec;
  assert.match(fec.default.formula, /2 × effective nominal capacity/);
  assert.match(fec.fec_discharge.formula, /cumulative discharge capacity/);
  assert.match(data.families.cycles.quantities.discharge_capacity.per_gram.formula, /mAh\/g/);
  assert.match(data.families.time_capacity.views["dqdv|absolute"].notes[0], /\{smoothing_window\}/);
});
