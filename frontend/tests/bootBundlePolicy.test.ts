import assert from "node:assert/strict";
import test from "node:test";

import { BOOT_JS_LIMIT_BYTES, bootReferences, checkBootBundle } from "../src/bootBundlePolicy.ts";

const page = (preloads: string[]) => `<!doctype html><html><head>
<script>window.inline = true;</script>
<script type="module" crossorigin src="/assets/index-a1.js"></script>
${preloads.map((name) => `<link rel="modulepreload" crossorigin href="/assets/${name}">`).join("\n")}
<link rel="stylesheet" crossorigin href="/assets/index-a1.css">
<link rel="icon" href="/app-icon.png">
</head><body><div id="root"></div></body></html>`;

const sizes = (entries: Record<string, number>) => (reference: string) => entries[reference] ?? null;

test("only module scripts and module preloads count as the boot bundle", () => {
  assert.deepEqual(bootReferences(page(["react-b2.js"])), ["/assets/index-a1.js", "/assets/react-b2.js"]);
  assert.deepEqual(bootReferences(`<LINK REL='modulepreload' HREF='/x.js'><script src="/y.js">`), ["/x.js", "/y.js"]);
});

test("a lean page passes and reports its JavaScript bytes", () => {
  const report = checkBootBundle(page(["react-b2.js"]), sizes({ "/assets/index-a1.js": 200_000, "/assets/react-b2.js": 250_000 }));
  assert.deepEqual(report.problems, []);
  assert.equal(report.totalBytes, 450_000);
});

test("Plotly, plots, the editor and closed dialogs may not load before the first screen", () => {
  const lazy = ["plotly.min-x.js", "StepsPlotCard-x.js", "Plot-x.js", "AnalysisEditor-x.js", "DiagnosticsModal-x.js",
    "CommandPalette-x.js", "ActivityCenter-x.js", "AppUpdateModal-x.js", "BetaInstallModal-x.js"];
  const entries = Object.fromEntries([["/assets/index-a1.js", 1], ...lazy.map((name) => [`/assets/${name}`, 1])]);
  const report = checkBootBundle(page(lazy), sizes(entries));
  assert.equal(report.problems.length, lazy.length);
  // Names that only contain those words as a part stay allowed.
  assert.deepEqual(checkBootBundle(page(["PlotLegend-x.js"]), sizes({ "/assets/index-a1.js": 1, "/assets/PlotLegend-x.js": 1 })).problems, []);
});

test("the byte budget, a missing chunk and a page without scripts fail", () => {
  const over = checkBootBundle(page([]), sizes({ "/assets/index-a1.js": BOOT_JS_LIMIT_BYTES }));
  assert.match(over.problems.join(), /limit is 1,800,000/);
  assert.match(checkBootBundle(page(["gone.js"]), sizes({ "/assets/index-a1.js": 1 })).problems.join(), /gone\.js .* not built/);
  assert.match(checkBootBundle("<html></html>", sizes({})).problems.join(), /loads no script/);
});
