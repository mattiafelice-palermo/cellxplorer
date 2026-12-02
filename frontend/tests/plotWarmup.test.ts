import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

import { plotWebGlWarmupNeeded } from "../src/features/analyses/editor/plotting/plotWarmup.ts";

const doc = (hidden: boolean, glPlot: boolean) => ({
  hidden,
  querySelector: (selector: string) => (glPlot && selector === ".js-plotly-plot .gl-canvas" ? ({} as Element) : null),
});

test("the WebGL warm-up runs only when it can help", () => {
  assert.equal(plotWebGlWarmupNeeded(doc(false, false)), true);
  assert.equal(plotWebGlWarmupNeeded(doc(true, false)), false, "never in a background tab");
  assert.equal(plotWebGlWarmupNeeded(doc(false, true)), false, "a WebGL plot already compiled the shaders");
});

test("the warm-up is scheduled late and at low priority, and cancelled with the app", () => {
  const app = readFileSync(new URL("../src/App.tsx", import.meta.url), "utf8");
  assert.match(app, /const cancelWarmup = scheduleWebGlWarmup\(\);[\s\S]{0,260}cancelWarmup\(\);/);
  const warmup = readFileSync(new URL("../src/features/analyses/editor/plotting/plotWarmup.ts", import.meta.url), "utf8");
  assert.match(warmup, /export function scheduleWebGlWarmup\(delayMs = 5000\)/);
  assert.match(warmup, /requestIdleCallback\(run, \{ timeout: 5000 \}\)/);
  assert.match(warmup, /Plotly\.purge\(host\);[\s\S]{0,120}host\.remove\(\);/);
});
