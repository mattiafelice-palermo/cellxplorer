import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { runInNewContext } from "node:vm";
import test from "node:test";
import ts from "typescript";
import * as plotStyle from "../src/features/analyses/editor/plotting/plotStyle.ts";
import * as plotExport from "../src/features/analyses/editor/plotting/plotExport.ts";
import * as plotLayout from "../src/features/analyses/editor/plotting/plotLayout.ts";
import * as axisLayout from "../src/features/analyses/editor/plotting/plotAxisLayout.ts";
import * as mprReadNotice from "../src/features/analyses/editor/plotting/mprReadNotice.ts";
import * as referenceLines from "../src/features/analyses/editor/plotting/plotReferenceLines.ts";
import * as cycleShading from "../src/features/analyses/editor/plotting/cycleShading.ts";
import * as timeCapacityShadeTraces from "../src/features/analyses/editor/families/time-capacity/timeCapacityShadeTraces.ts";
import * as cycleEnergyBasis from "../src/features/analyses/editor/families/cycles/cycleEnergyBasis.ts";
import * as voltage from "../src/features/analyses/editor/policies/voltageChannelPolicy.ts";
import * as timePolicy from "../src/features/analyses/editor/policies/timeCapacityQueryPolicy.ts";
import * as timeVisibility from "../src/features/analyses/editor/families/time-capacity/timeCapacityVisibility.ts";
import * as seriesStyling from "../src/features/analyses/editor/plotting/seriesStyling.ts";
import * as rateDisplayCategories from "../src/features/analyses/editor/families/rate-capability/rateDisplayCategories.ts";
import * as paletteDraft from "../src/features/analyses/editor/plotting/paletteDraft.ts";
import * as seriesBaseStyle from "../src/features/analyses/editor/plotting/seriesBaseStyle.ts";
import * as visibility from "../src/features/analyses/editor/policies/analysisVisibility.ts";
import * as dcirUnit from "../src/features/analyses/editor/families/dcir/dcirUnitPolicy.ts";

/** Evaluate the actual family module; UI/query hooks are not invoked by layout builders. */
function family(name: string, file: string): Record<string, any> {
  const source = readFileSync(new URL(`../src/features/analyses/editor/families/${name}/${file}.tsx`, import.meta.url), "utf8");
  const compiled = ts.transpileModule(source.replaceAll("import.meta.env.DEV", "false"), { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS, jsx: ts.JsxEmit.ReactJSX } }).outputText;
  const module = { exports: {} };
  const stubs = new Map<string, unknown>([
    ["timeCapacityShadeTraces", timeCapacityShadeTraces],
    ["mprReadNotice", mprReadNotice], ["plotStyle", plotStyle], ["plotLayout", plotLayout], ["plotAxisLayout", axisLayout], ["plotReferenceLines", referenceLines], ["cycleShading", cycleShading],
    ["voltageChannelPolicy", voltage], ["timeCapacityQueryPolicy", timePolicy], ["timeCapacityVisibility", timeVisibility], ["analysisVisibility", visibility], ["cycleEnergyBasis", cycleEnergyBasis],
    ["seriesStyling", seriesStyling], ["rateDisplayCategories", rateDisplayCategories], ["paletteDraft", paletteDraft], ["seriesBaseStyle", seriesBaseStyle],
    ["dcirUnitPolicy", dcirUnit],
  ]);
  runInNewContext(compiled, { exports: module.exports, require(id: string) {
    const base = id.split("/").pop()!.replace(/\.tsx?$/, "");
    if (stubs.has(base)) return stubs.get(base);
    if (id === "react") return { memo: (value: unknown) => value };
    return {};
  } });
  return module.exports;
}
const cycles = family("cycles", "CyclePlotCard");
const tc = family("time-capacity", "TimeCapacityPlotCard");
const dcir = family("dcir", "DcirPlotCard");
const steps = family("steps", "StepsPlotCard");
const chargeability = family("chargeability", "ChargeabilityPlotCard");
const crate = family("rate-capability", "RateCapabilityPlotCard");
const spec = () => ({ selection: { entries: [{ kind: "cell", ref_id: 1 }], exclusions: [] }, computation: {}, aggregation: {}, presentation: { legend: false, ce_overlay: true, quantity: "discharge_capacity", normalize_by_mass: false, plot_styles: {} } });
const traces = [{ type: "scatter", x: [1, 2], y: [4, 8] }, { type: "scatter", x: [1, 2], y: [80, 90], yaxis: "y2" }];
const tcResult = { cell_traces: [{ cell_id: 1, series_key: "c1", current_ma: [1], phase: ["charge"], nominal_capacity_mah: 1, electrode_area_cm2: 1 }] };

const builders: Array<[string, (s: any) => any]> = [
  ["cycles", (s) => cycles.cyclePlotLayout(undefined, s, traces)],
  ["time_capacity", (s) => tc.timeCapacityLayout(tcResult, s, traces)],
  ["dcir", (s) => dcir.dcirLayoutForSpec(s, traces)],
  ["steps", (s) => steps.stepsLayoutForSpec(s, traces)],
  ["chargeability", (s) => chargeability.chargeabilityLayoutForSpec(s, undefined, traces)],
  ["crate", (s) => crate.rateCapabilityLayoutForSpec(s, undefined, traces)],
];

test("every family's layout builder honours the plot title and a log axis (Spec 126.10)", () => {
  for (const [scope, build] of builders) {
    const plain: any = spec();
    const before = build(plain);
    assert.equal(before.title, undefined, `${scope}: no title by default`);
    assert.notEqual(before.xaxis?.type, "log", scope);
    const styled: any = spec();
    plotStyle.writeScopedStyle(styled, scope as any, (style) => {
      style.plot_title = "  Retention of WP7 ";
      style.y_axis = { ...style.y_axis, type: "log" };
    });
    const layout = build(styled);
    assert.equal(layout.title.text, "Retention of WP7", scope);
    assert.equal(layout.title.font.size, plotStyle.DEFAULT_PLOT_STYLE.axis_title_size + 3, scope);
    assert.equal(layout.yaxis.type, "log", scope);
    assert.ok(layout.margin.t >= before.margin.t + plotStyle.DEFAULT_PLOT_STYLE.axis_title_size, `${scope}: room for the title`);
    // A blank title and a linear axis leave the layout as it was.
    const blank: any = spec();
    plotStyle.writeScopedStyle(blank, scope as any, (style) => { style.plot_title = "   "; });
    assert.deepEqual(build(blank), before, `${scope}: blank title`);
  }
});

test("a log axis converts a manual range to powers of ten and skips tick steps", () => {
  const axis = { ...plotStyle.DEFAULT_PLOT_STYLE.y_axis, type: "log" as const, mode: "manual" as const, min: 0.1, max: 1000, tick_mode: "step" as const, dtick: 5 };
  const layout = axisLayout.axisLayout(axis, [0.5, 50]);
  assert.equal(layout.type, "log");
  assert.deepEqual(layout.range, [-1, 3]);
  assert.equal(layout.autorange, false);
  assert.equal(layout.dtick, undefined);
  assert.equal(layout.tickmode, undefined);
  // A bound at or below zero has no logarithm and is ignored.
  const invalid = axisLayout.axisLayout({ ...axis, min: 0 }, [0.5, 50]);
  assert.equal(invalid.type, "log");
  assert.equal(invalid.range, undefined);
  assert.deepEqual(invalid.autorangeoptions, { maxallowed: 3 });
  // A linear axis never carries a type, so saved plots draw as before.
  assert.equal("type" in axisLayout.axisLayout({ ...axis, type: undefined }, [0.5, 50]), false);
  assert.equal("type" in axisLayout.axisLayout({ ...axis, type: "linear" }, [0.5, 50]), false);
});

test("a log axis refuses zero and negative data with a reason", () => {
  const layout = { xaxis: { type: "log" }, yaxis: {}, yaxis2: { type: "log" } } as any;
  assert.equal(axisLayout.logAxisProblem([{ x: [1, 10], y: [-5, 5] }] as any, layout), null, "y is linear");
  assert.match(axisLayout.logAxisProblem([{ x: [0, 10], y: [1, 5] }] as any, layout)!, /x axis is logarithmic.*zero/);
  assert.match(axisLayout.logAxisProblem([{ x: [1, 10], y: [80, -1], yaxis: "y2" }] as any, layout)!, /secondary y axis.*negative/);
  assert.equal(axisLayout.logAxisProblem([{ x: [1, 10], y: [80, -1], yaxis: "y3" }] as any, layout), null);
  assert.equal(axisLayout.logAxisProblem([{ x: [1, 10], y: [3, 4] }] as any, layout), null);
  assert.equal(axisLayout.logAxisProblem([{ x: [0, 1] }] as any, {} as any), null, "no log axis, no problem");
});

test("the new style fields are optional and leave existing saved styles unchanged", () => {
  const defaults = plotStyle.DEFAULT_PLOT_STYLE as any;
  assert.equal("plot_title" in defaults, false);
  for (const axis of [defaults.x_axis, defaults.y_axis, defaults.y2_axis]) assert.equal("type" in axis, false);
  const saved = JSON.parse(JSON.stringify(plotStyle.normalizePlotStyle({ show_frame: true })));
  assert.equal("plot_title" in saved, false);
  assert.equal("type" in saved.y_axis, false);
  // Round trip: a style with both fields survives normalization and a JSON save/open.
  const styled = plotStyle.normalizePlotStyle({ plot_title: "Title", y_axis: { ...defaults.y_axis, type: "log" } } as any);
  const reopened = plotStyle.normalizePlotStyle(JSON.parse(JSON.stringify(styled)));
  assert.equal(reopened.plot_title, "Title");
  assert.equal(reopened.y_axis.type, "log");
  assert.deepEqual(reopened, styled);
});

test("style groups carry the title with Titles and the scale with Ranges", async () => {
  const groups = await import("../src/features/analyses/editor/plotting/plotStyleGroups.ts");
  const current: any = plotStyle.normalizePlotStyle({ plot_title: "Mine" } as any);
  const source: any = plotStyle.normalizePlotStyle({ plot_title: "Preset", y_axis: { ...plotStyle.DEFAULT_PLOT_STYLE.y_axis, type: "log" } } as any);
  const defaults = groups.applyPlotStyleGroups(current, source, groups.DEFAULT_PLOT_STYLE_GROUPS);
  assert.equal(defaults.plot_title, "Preset", "titles are in the default groups");
  assert.equal(defaults.y_axis.type, undefined, "the scale is a Ranges field, which presets do not apply by default");
  const ranges = groups.applyPlotStyleGroups(current, source, new Set(["ranges"] as const));
  assert.equal(ranges.y_axis.type, "log");
  assert.equal(ranges.plot_title, "Mine");
});

test("an exported figure draws the plot title in place of the plot name", () => {
  const layout: any = { margin: { l: 60, r: 20, t: 20, b: 50 } };
  const named = plotStyle.normalizePlotStyle({ export_include_title: true } as any);
  const custom = plotStyle.normalizePlotStyle({ export_include_title: true, plot_title: "My title" } as any);
  assert.equal(plotExport.exportFigure([], layout, named, "Saved name", plotExport.resolveExportPlan(named, null, layout)).layout.title.text, "Saved name");
  assert.equal(plotExport.exportFigure([], layout, custom, "Saved name", plotExport.resolveExportPlan(custom, null, layout)).layout.title.text, "My title");
});

test("a PNG is exactly the requested width, over a margin and aspect sweep", () => {
  const aspects = ["view", "square", "four_three", "sixteen_nine", "a4_landscape", "a4_portrait", "custom"] as const;
  let checked = 0;
  let heightFitted = 0;
  for (const aspect of aspects) {
    for (const width of [320, 777, 1000, 1234, 1600, 2000, 3001, 4000]) {
      for (const [l, r, t, b] of [[60, 30, 20, 55], [66, 24, 20, 58], [78, 28, 20, 58], [72, 140, 36, 70], [150, 20, 12, 56]]) {
        for (const height of aspect === "custom" ? [240, 500, 800, 1333, 4000] : [0]) {
          const style = { ...plotStyle.DEFAULT_PLOT_STYLE, export_aspect_ratio: aspect, export_width: width, export_height: height || 500 };
          const plan = plotExport.resolveExportPlan(style, { width: 1000, height: 500 }, { height: 500, margin: { l, r, t, b } });
          assert.equal(plotExport.rasterSide(plan.layoutWidth, plan.scale), plan.pixelWidth, `${aspect} ${width} ${l},${r}`);
          assert.ok(plan.layoutWidth * plan.scale >= plan.pixelWidth - 1e-9);
          assert.equal(plan.pixelWidth, width);
          if (aspect === "custom") {
            assert.equal(plan.pixelHeight, Math.max(240, height));
            if (plotExport.rasterSide(plan.layoutHeight, plan.scale) === plan.pixelHeight) heightFitted += 1;
          } else {
            assert.equal(plotExport.rasterSide(plan.layoutHeight, plan.scale), plan.pixelHeight, `${aspect} ${width} height`);
          }
          checked += 1;
        }
      }
    }
  }
  assert.ok(checked > 400);
  assert.ok(heightFitted > 150, "custom heights are exact where an integer layout allows it");
});

test("a 1000 by 500 request is exactly 1000 by 500 pixels", () => {
  const style = { ...plotStyle.DEFAULT_PLOT_STYLE, export_aspect_ratio: "custom" as const, export_width: 1000, export_height: 500 };
  const plan = plotExport.resolveExportPlan(style, { width: 1000, height: 500 }, { height: 500, margin: { l: 66, r: 24, t: 20, b: 58 } });
  assert.equal(plotExport.rasterSide(plan.layoutWidth, plan.scale), 1000);
  assert.equal(plotExport.rasterSide(plan.layoutHeight, plan.scale), 500);
});
