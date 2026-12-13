import test from "node:test";
import assert from "node:assert/strict";
import { defaultPlotStyleForTab, normalizePlotStyle } from "../src/features/analyses/editor/plotting/plotStyle.ts";
import { axisMargins, expandOutsideLegend, flow, legendEntries, planLegend, wrapLegend } from "../src/features/analyses/editor/plotting/legendPlan.ts";
import { legendLayout } from "../src/features/analyses/editor/plotting/plotLayout.ts";
import { presentationPlan, legendPages, seriesLayers } from "../src/features/analyses/editor/plotting/presentationPlan.ts";
import { prepareImage } from "../src/features/analyses/editor/plotting/presentationImage.ts";
import { resolveExportPlan, exportFigure } from "../src/features/analyses/editor/plotting/plotExport.ts";

const style = defaultPlotStyleForTab("cycles");
const width = 494;
const height = 500;
const margin = { t: 20, b: 66, l: 70, r: 75 };
const layout = { margin, showlegend: true };
const size = { width, height };
const frame = { ...size, margin };
const data = Array.from({length: 48}, (_, i) => ({ name: "Trial_" + "long_label_".repeat(5) + i, x: [1,2], y: [3,4] }));

test("New text sizes leave existing saved styles and explicit preset values alone", () => {
  const fonts = (s: typeof style) => [s.tick_font_size, s.legend_font_size, s.axis_title_size];
  assert.deepEqual(fonts(style), [18,14,20]);
  assert.deepEqual([style.show_frame, style.frame_color, style.frame_width, style.show_grid], [true, "#616161", 2, false]);
  assert.equal(defaultPlotStyleForTab("dcir", { show_grid: true }).show_grid, true);
  assert.deepEqual(fonts(normalizePlotStyle({})), [12,12,14]);
  assert.deepEqual(fonts(defaultPlotStyleForTab("steps", { tick_font_size: 11 })), [11,14,20]);
});

test("Flow follows explicit orientation at every anchor and Outside ignores stale custom coordinates", () => {
  for (const pos of ["top_left","top_center","top_right","center_left","center","center_right","bottom_left","bottom_center","bottom_right","custom"] as const) {
    for (const legend_orientation of ["v", "h"] as const) {
      const s = { ...style, legend_mode: "inside" as const, legend_inside_position: pos, legend_orientation, legend_custom_x: 1, legend_custom_y: 1 };
      assert.equal(flow(s), legend_orientation);
      assert.equal(legendLayout(s)?.orientation, legend_orientation);
      const box = planLegend(legendEntries(data.slice(0,4)), s, frame);
      assert.ok(box.x >= margin.l && box.y >= margin.t && box.x + box.w <= width - margin.r && box.y + box.h <= height - margin.b);
    }
  }
  const right = { ...style, legend_side: "right" as const, legend_inside_position: "custom" as const };
  assert.ok(Number(legendLayout(right)?.x) > 1);
  const plan = planLegend(legendEntries(data), right, frame);
  assert.ok(plan.overflow);
  assert.ok(width - plan.margin.r - margin.l >= (width - margin.r - margin.l) / 2);
});

const samples = ["test",
  ...[1,2,3].map(i => "QA_LAB_RUN_AA_CC_10001_0" + i + "_LC_25C_10uL_Neware"),
  ...[1,2,3,4,5,6].map(i => "127.0.0.1_01_1_" + i + "_001")].map(name => ({ name }));

test("Auto uses two unequal columns for ten full names and matches Current view", () => {
  const view = { width: 860, height };
  const live = planLegend(legendEntries(samples), style, { ...view, margin: axisMargins(layout, style) });
  assert.deepEqual([live.cols, live.rows, live.overflow], [2,5,false]);
  assert.deepEqual(live.items.map(i => i.lines), samples.map(t => [t.name]));
  assert.deepEqual(presentationPlan(samples, layout, style, resolveExportPlan(style, view, layout)).legend, live);
});

test("Auto prefers fitting the canvas to saving a line break", () => {
  const entries = legendEntries(Array.from({ length: 11 }, (_, i) => i < 3 ? samples[3] : { name: "Trial" }));
  const box = { width: 592, height, margin: { ...margin, b:64 } };
  assert.equal(planLegend(entries, style, box).overflow, false);
});

test("Explicit columns, flow, wrapping and spacing are preserved when Current view grows", () => {
  const box = { ...size, margin: axisMargins(layout, style) };
  for (const legend_orientation of ["v", "h"] as const) {
    const s = { ...style, legend_orientation, legend_columns: 2, legend_entry_width: 140,
      legend_row_gap: 9, legend_font_size: 16, legend_align: "end" as const };
    const live = planLegend(legendEntries(samples), s, box);
    assert.ok(live.overflow);
    assert.equal(live.items[1].col, legend_orientation === "v" ? 0 : 1);
    assert.deepEqual(live.items.map(i => i.lines.join("")), samples.map(t => t.name));
    const { legend, extraH } = expandOutsideLegend(live, box);
    const output = presentationPlan(samples, layout, s, resolveExportPlan(s, size, layout));
    assert.equal(output.issue, "");
    assert.equal(output.plan.layoutHeight, height + extraH);
    assert.deepEqual(output.legend, legend);
  }
  const seven = planLegend(legendEntries(samples), { ...style, legend_orientation: "v", legend_columns: 7 }, { ...box, width: 1800 });
  assert.equal(new Set(seven.items.map(i => i.col)).size, 7);
});

test("A crowded fixed-size PNG requires a decision and separate pages retain 48 whole labels", () => {
  const style = { ...defaultPlotStyleForTab("cycles"), export_aspect_ratio:"custom" as const, export_width:1976, export_height:2000 };
  const original = resolveExportPlan(style, size, layout);
  const fit = presentationPlan(data, layout, style, original);
  assert.match(fit.issue, /48 legend entries/);
  const expanded = presentationPlan(data, layout, style, original, "expand");
  assert.ok(expanded.plan.pixelHeight > original.pixelHeight);
  assert.equal(expanded.plan.scale, original.scale);
  assert.equal(expanded.legend?.items.length, 48);
  assert.equal(expanded.legend!.y + expanded.legend!.fullHeight, expanded.plan.layoutHeight);
  const other = presentationPlan(data, layout, style, original, "separate");
  assert.equal(other.legend, undefined);
  const pages = legendPages(other.separate!, 300, style.legend_padding);
  assert.ok(pages.length > 1);
  assert.deepEqual(pages.flatMap(p => p.items.map(i => i.label)), data.map(t => t.name));
  for (const page of pages) for (const item of page.items) assert.ok(item.y + item.height <= page.h);
  assert.deepEqual(wrapLegend("ABC_123456", 4, s=>s.length), ["ABC_","1234","56"]);
});

test("Hidden series are excluded, auxiliary traces stay with their owner, equal labels never merge", () => {
  const input = [
    { name:"band", cellxplorer_series:"a", showlegend:false },
    { name:"One", cellxplorer_series:"a" }, { name:"One", cellxplorer_series:"b", showlegend:false },
    { name:"One", legendgroup:"c", yaxis:"y2" }, { name:"One", legendgroup:"c", showlegend:false },
    { visible:false }, { visible:"legendonly" as const },
  ];
  assert.deepEqual(seriesLayers(input), [
    {label:"One",indices:[0,1],axes:["x/y"]}, {label:"One",indices:[2],axes:["x/y"]},
    {label:"One",indices:[3,4],axes:["x/y2","x/y"]},
  ]);
  assert.deepEqual(legendEntries(input).map(i=>i.index), [1,3]);
  assert.equal(seriesLayers([]).length,0);
  assert.equal(seriesLayers(Array.from({length:101},()=>({name:"Same"}))).length,101);
});

test("Right-side legends keep the axis gap and grow in both directions when needed", () => {
  const s = { ...style, legend_side: "right" as const, legend_gap: 80, legend_padding: 20,
    y2_axis: { ...style.y2_axis, title_standoff: 80, tick_label_standoff: 40 } };
  const dual = { ...layout, yaxis2: {side:"right" as const}, margin: { ...margin, r: 180 } };
  assert.ok(axisMargins(dual, s).r >= 166);
  const original = resolveExportPlan(s, {width:400,height}, dual);
  const expanded = presentationPlan([{name:"Cell 1"}], dual, s, original, "expand");
  const key = expanded.legend!;
  assert.ok(key.w >= 2 * s.legend_padding + key.symbol + 30);
  assert.equal(key.x + key.w, expanded.plan.layoutWidth);
  assert.ok(expanded.plan.margin.r >= key.w + 166 + s.legend_gap);
});

test("The export menu and renderer reserve a source caption exactly once", () => {
  const source = { margin: {l:66,r:64,t:20,b:112}, meta:{ cellxplorer_source_note:"Repeated source name here. ".repeat(7) } };
  const s = { ...style, legend_columns: 1 };
  const traces = Array.from({length:6},(_,i)=>({name:"Cell "+i,x:[1],y:[2]}));
  const original = resolveExportPlan(s, {width:688,height},source);
  const menu = presentationPlan(traces, source, s, original);
  const choice = menu.crowded ? "expand" : "fit";
  const final = prepareImage(exportFigure(traces,source,s,"Trial",original),original,s,true,choice);
  assert.deepEqual(final.plan,presentationPlan(traces,source,s,original,choice).plan);
  assert.ok(final.legend!.y + final.legend!.h < final.plan.layoutHeight);
});

test("Transparency applies only to the cloned PNG, preserving custom size and vector paper", () => {
  const s = { ...style, export_aspect_ratio:"custom" as const, export_width:1201, export_height:757, export_transparent:true };
  const source = { ...layout, paper_bgcolor:"#ededed", plot_bgcolor:"#ffffff" };
  const original = resolveExportPlan(s, size, source);
  const figure = exportFigure(data.slice(0,1), source, s, "A", original);
  const png = prepareImage(figure, original, s, true);
  assert.equal(png.figure.layout.paper_bgcolor,"rgba(0,0,0,0)");
  assert.equal(png.figure.layout.plot_bgcolor,"rgba(0,0,0,0)");
  assert.equal(png.plan.pixelWidth,1201);
  assert.equal(png.plan.pixelHeight,757);
  assert.equal(prepareImage(figure, original, s, false).figure.layout.paper_bgcolor, "#ededed");
  assert.equal(figure.layout.plot_bgcolor, "#ffffff");
  assert.equal(source.showlegend, true);
});

test("Decimal concentrations stay together and an extended legend keeps the axis height", () => {
  assert.deepEqual(wrapLegend("Salt 1.2 M LiPF6", 7, s => s.length), ["Salt", "1.2 M", "LiPF6"]);
  const frame = { ...size, margin: axisMargins(layout, style) };
  const names = Array.from({ length: 69 }, (_, i) => ({ name: "Sample concentration " + i }));
  for (const legend_side of ["top", "bottom"] as const) {
    const plan = planLegend(legendEntries(names), { ...style, legend_side, legend_columns: 1 }, frame);
    const { legend, extraH } = expandOutsideLegend(plan, frame);
    assert.equal(height + extraH - legend.margin.t - legend.margin.b, height - frame.margin.t - frame.margin.b);
    assert.equal(legend.y + legend.h, legend_side === "bottom" ? height + extraH : legend.h);
  }
});
