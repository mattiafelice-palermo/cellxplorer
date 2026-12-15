import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

const host = readFileSync(new URL("../src/features/mcp/McpRenderRuntime.ts", import.meta.url), "utf8");

test("the window builds an AI-requested report without source files and without navigating", () => {
  const start = host.indexOf("async function buildPortableReport");
  const body = host.slice(start, host.indexOf("async function drawRequest", start));
  assert.match(body, /include_original_files: false/);
  assert.match(body, /buildPortablePlotSnapshots\(request\.analysis_id/);
  assert.match(body, /portable-export/);
  assert.match(body, /text\/html/);
  assert.match(body, /failMcpRender\(/);
  assert.doesNotMatch(body, /navigate|window\.location|saveDownload/);
});

test("the report kind is dispatched before any figure is drawn", () => {
  const draw = host.slice(host.indexOf("async function drawRequest"));
  assert.ok(draw.indexOf('request.kind === "portable_report"') < draw.indexOf("getMcpRenderResult"));
});
