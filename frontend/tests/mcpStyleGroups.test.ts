import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

import { OUTPUT_PATH, buildStyleGroups, renderStyleGroups } from "../scripts/export_style_groups.mjs";

test("the committed MCP style-group JSON matches the frontend style model", () => {
  const committed = readFileSync(OUTPUT_PATH, "utf8").replace(/\r\n/g, "\n");
  assert.equal(
    committed,
    renderStyleGroups(),
    "backend/app/assets/mcp_style_groups.json is stale; run: node frontend/scripts/export_style_groups.mjs",
  );
});

test("the style-group export is deterministic and names every field's owner", () => {
  assert.equal(renderStyleGroups(), renderStyleGroups());
  const data = buildStyleGroups();
  for (const field of Object.keys(data.defaults)) {
    assert.ok(field in data.field_groups, `${field} has a style group`);
  }
  assert.equal(data.field_groups.plot_title, "titles");
  assert.equal(data.axis_field_groups.type, "ranges");
  assert.equal(data.defaults.export_settings_version, 4);
  assert.ok(!data.default_groups.includes("ranges"));
});
