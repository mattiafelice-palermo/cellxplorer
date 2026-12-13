import assert from "node:assert/strict";
import test from "node:test";
import { defaultAnalysisTitle } from "../src/features/analyses/database/defaultAnalysisTitle.ts";

const base = "Untitled analysis";
const root = (title: string) => ({ title, folder: null });

test("untitled suggestions use the first available number in the selected folder", () => {
  const rows = [root("untitled ANALYSIS"), root(`${base} (2)`), { title: base, folder: { id: 8 } }];
  assert.equal(defaultAnalysisTitle([], null), base);
  assert.equal(defaultAnalysisTitle(rows, null), `${base} (1)`);
  rows.push(root(`${base} (1)`));
  assert.equal(defaultAnalysisTitle(rows, null), `${base} (3)`);
  assert.equal(defaultAnalysisTitle(rows, 8), `${base} (1)`);
  assert.equal(defaultAnalysisTitle(rows, 9), base);
});

test("numbered names do not reserve a deleted base, and the search spans pages", () => {
  const numbered = Array.from({ length: 60 }, (_, i) => root(`${base} (${i + 1})`));
  assert.equal(defaultAnalysisTitle(numbered, null), base);
  assert.equal(defaultAnalysisTitle([...numbered, root(base)], null), `${base} (61)`);
});
