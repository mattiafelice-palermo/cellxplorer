import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

import {
  buildDelimitedText,
  exportDecimalPlaces,
  exportFigure,
  parquetColumnData,
  resolveExportPlan,
  slugFilename,
  tracesToColumns,
  xlsxDataRowRanges,
} from "../src/features/analyses/editor/plotting/plotExport.ts";
import { DEFAULT_PLOT_STYLE } from "../src/features/analyses/editor/plotting/plotStyle.ts";
import { plotViewSignature } from "../src/features/analyses/editor/policies/analysisPlotPolicy.ts";
import type { AnalysisSpec } from "../src/api.ts";

test("standard data precision preserves fractional equivalent full cycles", () => {
  assert.equal(exportDecimalPlaces("Cell | Equivalent full cycles (FEC)"), 6);
  assert.equal(exportDecimalPlaces("FEC"), 6);
  assert.equal(exportDecimalPlaces("Global cycle"), 0);
  const text = buildDelimitedText([{ header: "Equivalent full cycles (FEC)", values: [.1234567, 1.2345678] }], ",", "standard", "point");
  assert.ok(text.includes("0.123457"));
  assert.ok(text.includes("1.234568"));
});

test("source notes become a caption below the axes only on standalone exports", () => {
  const layout = { margin: { b: 64 }, meta: { cellxplorer_source_note: "Cycle numbers were unavailable in one file." } };
  const plan = resolveExportPlan(DEFAULT_PLOT_STYLE, null, layout);
  const figure = exportFigure([], layout, DEFAULT_PLOT_STYLE, "Cell", plan);
  const caption = figure.layout.annotations?.[0];
  assert.equal(caption?.y, 0);
  assert.ok(Number(caption?.yshift) < -64);
  assert.match(String(caption?.text), /Cycle numbers/);
  assert.equal(layout.margin.b, 64);
});

test("all export aspects preserve authored fonts and styling relative to plot height", () => {
  const layout: Partial<Plotly.Layout> = {
    height: 500,
    margin: { l: 80, r: 40, t: 30, b: 70 },
    font: { size: 22, family: "Arial", color: "#123456" },
    xaxis: { title: { text: "Cycle", font: { size: 32 }, standoff: 18 }, tickfont: { size: 22 } },
    yaxis2: { title: { text: "CE", font: { size: 28 } }, tickfont: { size: 20 } },
    legend: { font: { size: 26 } },
    annotations: [{ text: "Annotation", font: { size: 24 } }],
  };
  const traces: Plotly.Data[] = [{ x: [1, 2], y: [3, 4], line: { width: 4 }, marker: { size: [8, 12] } }];
  const before = structuredClone({ layout, traces });
  const aspects = ["view", "square", "four_three", "sixteen_nine", "a4_landscape", "a4_portrait", "custom"] as const;
  for (const export_aspect_ratio of aspects) {
    for (const export_width of [1200, 2400]) {
      const style = { ...DEFAULT_PLOT_STYLE, export_aspect_ratio, export_width, export_height: export_width * 1.25 };
      const plan = resolveExportPlan(style, { width: 1000, height: 500 }, layout);
      const figure = exportFigure(traces, layout, style, "Test", plan);
      assert.equal(plan.layoutHeight, 500, export_aspect_ratio);
      assert.deepEqual(figure.layout.font, layout.font);
      assert.deepEqual(figure.layout.xaxis, layout.xaxis);
      assert.deepEqual(figure.layout.yaxis2, layout.yaxis2);
      assert.deepEqual(figure.layout.legend, layout.legend);
      assert.deepEqual(figure.layout.annotations, layout.annotations);
      assert.deepEqual(figure.data, traces);
      // Rasterization scales the font and canvas together, independent of DPI.
      assert.ok(Math.abs(22 * plan.scale / plan.pixelHeight - 22 / 500) < 0.0001);
      if (export_aspect_ratio === "custom") assert.equal(plan.pixelHeight, style.export_height);
      if (export_aspect_ratio === "view") assert.equal(plan.layoutWidth, 1000);
      if (export_aspect_ratio === "square") assert.equal(plan.layoutWidth - 120, plan.layoutHeight - 100);
    }
  }
  assert.deepEqual({ layout, traces }, before);
});

test("CSV text starts with a UTF-8 BOM, not visible mojibake", () => {
  const text = buildDelimitedText(
    [{ header: "Voltage (V)", values: [3.1415926] }],
    "standard",
    "point",
    "comma",
  );

  assert.equal(text.charCodeAt(0), 0xfeff);
  assert.deepEqual(
    [...new TextEncoder().encode(text).slice(0, 3)],
    [0xef, 0xbb, 0xbf],
  );
  assert.equal(text.startsWith("ï»¿"), false);
  assert.equal(text.slice(1), "Voltage (V)\r\n3.14159");
});

test("scientific export keeps raw semantic axis labels after Plotly escaping", () => {
  const columns = tracesToColumns(
    [
      {
        x: [1],
        y: [3.5],
        name: "Cell A",
        cellxplorer_export_axis_labels: { y: "Working potential vs R&D %{y}<br> (V)" },
      } as any,
    ],
    {
      xaxis: { title: { text: "Time (min)" } },
      yaxis: { title: { text: "Working potential vs R&amp;D &#37;{y}&lt;br&gt; (V)" } },
    },
  );

  assert.equal(columns[0].header, "Cell A | Time (min)");
  assert.equal(columns[1].header, "Cell A | Working potential vs R&D %{y}<br> (V)");
});

test("plot-range export crops full-resolution values and provenance to the live x viewport", () => {
  const columns = tracesToColumns(
    [
      {
        x: [0, 1, 2, 3, 4],
        y: [10, 11, 12, 13, 14],
        name: "Cell A",
        cellxplorer_export_columns: [
          { header: "Cell A | Global cycle", values: [1, 1, 2, 2, 3] },
          { header: "Cell A | Source file", values: ["a", "a", "b", "b", "c"] },
        ],
      } as any,
    ],
    {
      xaxis: { title: { text: "Time (min)" } },
      yaxis: { title: { text: "Voltage (V)" } },
    },
    [1.25, 3.25],
  );

  assert.deepEqual(columns, [
    { header: "Cell A | Global cycle", values: [2, 2] },
    { header: "Cell A | Source file", values: ["b", "b"] },
    { header: "Cell A | Time (min)", values: [2, 3] },
    { header: "Cell A | Voltage (V)", values: [12, 13] },
  ]);
});

test("Excel data exports split at the worksheet row limit while retaining a header per sheet", () => {
  assert.deepEqual(xlsxDataRowRanges(0), [{ start: 0, end: 0 }]);
  assert.deepEqual(xlsxDataRowRanges(1_048_575), [{ start: 0, end: 1_048_575 }]);
  assert.deepEqual(xlsxDataRowRanges(1_048_576), [
    { start: 0, end: 1_048_575 },
    { start: 1_048_575, end: 1_048_576 },
  ]);
});

test("Parquet export columns preserve numeric values and nullable metadata columns", () => {
  assert.deepEqual(parquetColumnData([
    { header: "Time (min)", values: [0, 1.25, null] },
    { header: "Source", values: ["first", null] },
  ]), [
    {
      name: "Time (min)",
      data: [0, 1.25, null],
      type: "DOUBLE",
      nullable: true,
    },
    {
      name: "Source",
      data: ["first", null, null],
      type: "STRING",
      nullable: true,
    },
  ]);
});

test("export figures isolate nested live inputs from Plotly normalization", () => {
  const traces = [
    {
      x: [1, 2],
      y: [3, 4],
      name: "Cell A",
      type: "scatter",
      line: { color: "#12b886", width: 2.5 },
      marker: { color: "#12b886", size: 5 },
      customdata: [[1, "source-a"], [2, "source-a"]],
    },
  ] as Plotly.Data[];
  const layout: Partial<Plotly.Layout> = {
    width: 640,
    height: 480,
    margin: { l: 66, r: 24, t: 20, b: 58 },
    xaxis: { range: [0, 3], title: { text: "Cycle", font: { size: 14 } } },
    yaxis: { range: [0, 5], title: { text: "Capacity", font: { size: 14 } } },
    legend: { x: 0.5, y: -0.22, font: { size: 12 } },
  };
  const style = structuredClone(DEFAULT_PLOT_STYLE);
  const before = structuredClone({ traces, layout, style });
  const plan = resolveExportPlan(style, { width: 640, height: 480 }, layout);
  const figure = exportFigure(traces, layout, style, "Saved view", plan);

  assert.notStrictEqual(figure.data, traces);
  assert.notStrictEqual(figure.data[0], traces[0]);
  assert.notStrictEqual(figure.layout.xaxis, layout.xaxis);
  assert.notStrictEqual(figure.layout.yaxis, layout.yaxis);

  // Plotly's renderer adds inferred axis fields to the nested export layout.
  // This is the mutation observed during the 055.1 reproduction.
  (figure.layout.xaxis as Record<string, unknown>).type = "linear";
  (figure.layout.yaxis as Record<string, unknown>).type = "linear";
  (figure.data[0] as Record<string, unknown>).line = {
    ...(figure.data[0] as Record<string, unknown>).line as Record<string, unknown>,
    shape: "linear",
  };

  assert.deepEqual({ traces, layout, style }, before);
});

test("export settings do not dirty a saved-view signature", () => {
  const spec = {
    selection: { entries: [], exclusions: [], hidden_replicate_group_ids: [] },
    dcir_segments: [],
    computation: { formation_cycles: 3 },
    aggregation: { min_n_for_band: 2 },
    presentation: {
      plot_styles: { cycles: structuredClone(DEFAULT_PLOT_STYLE) },
    },
  } as AnalysisSpec;
  const baseline = plotViewSignature(spec);
  const before = structuredClone(spec);
  const traces = [
    {
      x: [1, 2],
      y: [3, 4],
      name: "Cell A",
      type: "scatter",
      line: { color: "#12b886", width: 2.5 },
    },
  ] as Plotly.Data[];
  const layout: Partial<Plotly.Layout> = {
    xaxis: { title: { text: "Cycle" } },
    yaxis: { title: { text: "Capacity" } },
  };
  const plan = resolveExportPlan(DEFAULT_PLOT_STYLE, { width: 640, height: 480 }, layout);

  // The former shallow export boundary could mutate this derived graph, but
  // those fields are not part of the saved-view signature and are not linked
  // back to the persisted spec. Keep that diagnosis explicit and verifiable.
  const legacyFigure = {
    data: traces,
    layout: {
      ...layout,
      width: plan.layoutWidth,
      height: plan.layoutHeight,
      margin: plan.margin,
    },
  };
  (legacyFigure.layout.xaxis as Record<string, unknown>).type = "linear";
  (legacyFigure.data[0] as Record<string, unknown>).line = {
    ...(legacyFigure.data[0] as Record<string, unknown>).line as Record<string, unknown>,
    shape: "linear",
  };
  assert.equal(plotViewSignature(spec), baseline);
  assert.deepEqual(spec, before);

  // The repaired boundary isolates the same renderer writes even when the
  // figure is built from the live derived inputs.
  const figure = exportFigure(traces, layout, DEFAULT_PLOT_STYLE, "Saved view", plan);
  (figure.layout.xaxis as Record<string, unknown>).type = "linear";
  (figure.data[0] as Record<string, unknown>).line = {
    ...(figure.data[0] as Record<string, unknown>).line as Record<string, unknown>,
    shape: "linear",
  };
  assert.equal(plotViewSignature(spec), baseline);
  assert.deepEqual(spec, before);

  // Advanced export settings are transient. PlotHeader passes the local style
  // to the export callbacks instead of writing it into the saved plot draft.
  const headerSource = readFileSync(
    new URL("../src/features/analyses/editor/plotting/PlotHeader.tsx", import.meta.url),
    "utf8",
  );
  assert.doesNotMatch(headerSource, /updateStyle/);
  assert.match(headerSource, /usePresentationExport\(\{ imageTraces, pngTraces, loadDetail \}, layout \?\? \{\}, exportStyle, plotName/);
  assert.match(headerSource, /image\.save\(renderedFilename, false,/);
  assert.match(headerSource, /image\.save\(renderedFilename, true,/);
  assert.match(headerSource, /onDataExport\?\.\(renderedFilename, exportStyle, dataExportScope\)/);
});

test("editable export filenames preserve readable casing and spaces", () => {
  assert.equal(slugFilename("Gen2H 6 bar retention"), "Gen2H 6 bar retention");
  assert.equal(slugFilename('LFP: "test" / plot.'), "LFP test plot");
});
