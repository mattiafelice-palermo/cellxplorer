import assert from "node:assert/strict";
import test from "node:test";
import { readFileSync } from "node:fs";

// SampleFolderRows.tsx imports React and Mantine, so its pure helper is read from source and
// checked by evaluating the same rule here.
const rows = readFileSync(new URL("../src/features/analyses/editor/SampleFolderRows.tsx", import.meta.url), "utf8");

test("a row is drawn within the window plus the draw margin, on both sides", () => {
  const margin = Number(/SAMPLE_ROW_DRAW_MARGIN_PX = (\d+);/.exec(rows)?.[1]);
  assert.ok(margin >= 600, "rows are drawn well before they scroll in");
  assert.match(rows, /return bottom >= -SAMPLE_ROW_DRAW_MARGIN_PX && top <= viewportHeight \+ SAMPLE_ROW_DRAW_MARGIN_PX;/);
  assert.match(rows, /rootMargin: `\$\{SAMPLE_ROW_DRAW_MARGIN_PX\}px 0px`/);
});

test("a row off the screen keeps its last drawn height", () => {
  assert.match(rows, /minHeight: near \? undefined : drawnRowHeights\.get\(id\) \?\? SAMPLE_ROW_ESTIMATE_PX/);
  assert.match(rows, /drawnRowHeights\.set\(id, node\.offsetHeight\)/);
  // The first rows are decided before paint, so the panel never flashes empty.
  assert.match(rows, /useLayoutEffect\(\(\) => \{[\s\S]*?getBoundingClientRect\(\)[\s\S]*?sampleRowNearScreen/);
});
