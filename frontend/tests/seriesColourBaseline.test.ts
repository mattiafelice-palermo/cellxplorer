import assert from "node:assert/strict";
import { readFileSync, writeFileSync } from "node:fs";
import test from "node:test";

import { loadFamilyRenderers } from "./support/familyTraceRenderers.ts";
import { CASES, appearance, render } from "./support/seriesColourCases.ts";

const FILE = new URL("./fixtures/seriesColourBaseline.json", import.meta.url);

/** Recorded as drawing nothing. The asymmetry rows are built from block points, which have no ratio. */
const KNOWN_EMPTY = new Set(["crate: asymmetry"]);

/**
 * Drawn colour, opacity, width, dash and marker of every line in every case (spec 120, T1).
 *
 * Re-record only for a reviewed change: run this file with UPDATE_SERIES_COLOURS=1, then read the
 * JSON diff line by line.
 */
test("every plot family draws its recorded series appearance", async () => {
  const renderers = await loadFamilyRenderers();
  const actual = Object.fromEntries(
    Object.entries(CASES).map(([name, item]) => [name, appearance(render(renderers, item))]),
  );
  // An empty case would pass forever without protecting anything.
  for (const [name, lines] of Object.entries(actual)) {
    assert.equal(lines.length === 0, KNOWN_EMPTY.has(name), name + " line count");
  }
  if (process.env.UPDATE_SERIES_COLOURS === "1") writeFileSync(FILE, JSON.stringify(actual, null, 2) + "\n");
  const expected = JSON.parse(readFileSync(FILE, "utf8"));
  assert.deepEqual(Object.keys(actual), Object.keys(expected));
  for (const name of Object.keys(actual)) assert.deepEqual(actual[name], expected[name], name);
});
