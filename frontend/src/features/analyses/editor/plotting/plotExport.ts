import { sourceNote } from "./presentationPlan.ts";
import { addVectorLegend, prepareImage, withLegend } from "./presentationImage.ts";
import type { OverflowChoice } from "./presentationPlan";
import type { LegendPlan } from "./legendPlan";
import { notifications } from "@mantine/notifications";
import type { PlotAspectRatioKey, PlotExportFormat, PlotStyle } from "../../../../api";
import type { SourceExportColumn, SourceExportValue } from "./sourceChainPlot";
import type { SourceNoteLayout } from "./mprReadNotice";
import {
  figureUsesWebgl,
  glPixelRatioForExport,
  isEmptyImageDataUrl,
  rasterSizeProblem,
} from "./imageSizeLimits.ts";
import { crc32 } from "./storedZip.ts";

export type DataColumn = SourceExportColumn;

export function slugFilename(value: string): string {
  return (
    value
      .replace(/[<>:"/\\|?*\u0000-\u001f]/g, " ")
      .replace(/\s+/g, " ")
      .trim()
      .replace(/[. ]+$/g, "")
      .slice(0, 180) || "analysis plot"
  );
}

function bytesFromDataUrl(dataUrl: string): Uint8Array {
  const base64 = dataUrl.split(",")[1] ?? "";
  const binary = atob(base64);
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i += 1) bytes[i] = binary.charCodeAt(i);
  return bytes;
}

export function blobFromDataUrl(dataUrl: string, fallbackType: string): Blob {
  const [metadata, payload = ""] = dataUrl.split(",");
  const mime = metadata.match(/^data:([^;,]+)/)?.[1] ?? fallbackType;
  const bytes = metadata.includes(";base64")
    ? bytesFromDataUrl(dataUrl)
    : new TextEncoder().encode(decodeURIComponent(payload));
  return new Blob([bytes as BlobPart], { type: mime });
}

export function textFromDataUrl(dataUrl: string): string {
  const [metadata, payload = ""] = dataUrl.split(",", 2);
  return metadata.includes(";base64")
    ? new TextDecoder().decode(bytesFromDataUrl(dataUrl))
    : decodeURIComponent(payload);
}

// ------------------------------------------------------ data export (CSV/XLSX/Parquet)

// Export exactly what is plotted: one x/y column pair per visible trace
// (works for any tab â€” traces need not share an x grid). Dispersion bands
// (fill traces) are skipped.
export type PlotDataXRange = readonly [number, number];

function valuesAtIndices<T>(values: readonly T[], indices: readonly number[] | null): T[] {
  // Export encoders only read column arrays. Reuse full-range arrays instead
  // of copying every value before formatting large scientific exports.
  return indices === null ? (values as T[]) : indices.map((index) => values[index]);
}

/**
 * Points per Cell for an image export (Spec 123 D8): about ten per output pixel
 * column, so the min/max envelope is visually identical to every row. Review 1,
 * F4: a shared total keeps an export of many Cells bounded; the server never
 * accepts fewer than 1 000 per Cell.
 */
export const TIME_CAPACITY_EXPORT_TOTAL_POINTS = 1_000_000;

export function timeCapacityExportPointBudget(pixelWidth: number, cellCount = 1): number {
  const width = Number.isFinite(pixelWidth) && pixelWidth > 0 ? pixelWidth : 1200;
  const perCell = Math.min(250_000, Math.max(20_000, Math.ceil(width * 10)));
  const cells = Number.isFinite(cellCount) && cellCount > 1 ? Math.floor(cellCount) : 1;
  return Math.max(1_000, Math.min(perCell, Math.floor(TIME_CAPACITY_EXPORT_TOTAL_POINTS / cells)));
}

/** Spec 123 D9: the export keeps every Nth row; anything invalid means every row. */
export function normalizedRowStride(value: unknown): number {
  const stride = Math.round(Number(value));
  return Number.isFinite(stride) ? Math.min(1000, Math.max(1, stride)) : 1;
}

/** Keep every Nth value of each column, always with its first and last value. */
export function strideColumns<T extends { values: unknown[] }>(columns: T[], stride: number): T[] {
  const step = normalizedRowStride(stride);
  if (step === 1) return columns;
  return columns.map((column) => {
    const count = column.values.length;
    if (count === 0) return column;
    const values = column.values.filter((_, index) => index % step === 0 || index === count - 1);
    return { ...column, values } as T;
  });
}

export function tracesToColumns(
  traces: Plotly.Data[],
  layout: Partial<Plotly.Layout>,
  xRange: PlotDataXRange | null = null,
): DataColumn[] {
  const axisTitle = (axis: unknown): string =>
    String((axis as { title?: { text?: string } })?.title?.text ?? "");
  const columns: DataColumn[] = [];
  for (const raw of traces) {
    const t = raw as Record<string, unknown>;
    if (t.fill === "toself" || t.cellxplorer_shade_drawing) continue;
    const exportXs = (
      t.meta as { cellxplorer_export_x?: (number | null)[] } | undefined
    )?.cellxplorer_export_x;
    const plottedXs = (t.x as (number | null)[]) ?? [];
    const normalizedRange = xRange
      ? [Math.min(xRange[0], xRange[1]), Math.max(xRange[0], xRange[1])] as const
      : null;
    const selectedIndices = normalizedRange
      ? plottedXs.flatMap((value, index) =>
          typeof value === "number" &&
          Number.isFinite(value) &&
          value >= normalizedRange[0] &&
          value <= normalizedRange[1]
            ? [index]
            : [],
        )
      : null;
    if (selectedIndices !== null && selectedIndices.length === 0) continue;
    const xs = valuesAtIndices(exportXs ?? plottedXs, selectedIndices);
    const ys = valuesAtIndices((t.y as (number | null)[]) ?? [], selectedIndices);
    if (!ys.length) continue;
    const exportColumns = t.cellxplorer_export_columns as DataColumn[] | undefined;
    if (Array.isArray(exportColumns)) {
      columns.push(
        ...exportColumns.map((column) => ({
          ...column,
          values: valuesAtIndices(column.values, selectedIndices),
        })),
      );
    }
    const name = String(t.name ?? "series");
    const layoutRec = layout as Record<string, unknown>;
    const yKey = t.yaxis === "y3" ? "yaxis3" : t.yaxis === "y2" ? "yaxis2" : "yaxis";
    const xKey = t.xaxis === "x2" ? "xaxis2" : "xaxis";
    const exportAxisLabels = t.cellxplorer_export_axis_labels as
      | { x?: string; y?: string }
      | undefined;
    const xLabel = exportAxisLabels?.x || axisTitle(layoutRec[xKey]) || "x";
    const yLabel = exportAxisLabels?.y || axisTitle(layoutRec[yKey]) || "y";
    columns.push({ header: `${name} | ${xLabel}`, values: xs });
    columns.push({ header: `${name} | ${yLabel}`, values: ys });
  }
  return columns;
}

export function exportDecimalPlaces(header: string): number {
  const value = header.toLowerCase();
  if (value.includes("fec") || value.includes("equivalent full")) return 6;
  if (value.includes("cycle")) return 0;
  if (value.includes("time")) return 3;
  if (value.includes("voltage") || value.includes("current")) return 5;
  if (value.includes("derivative") || value.includes("dq/dv") || value.includes("dv/dq")) return 7;
  return 6;
}

export function buildDelimitedText(
  columns: DataColumn[],
  precision: PlotStyle["data_precision"],
  decimal: PlotStyle["data_decimal_separator"],
  delimiter: PlotStyle["data_delimiter"],
): string {
  const sep = delimiter === "tab" ? "\t" : delimiter === "semicolon" ? ";" : ",";
  const formatters = columns.map((column) => {
    const decimalPlaces = exportDecimalPlaces(column.header);
    return (v: SourceExportValue | undefined) => {
      if (v === null || v === undefined || Number.isNaN(v)) return "";
      if (typeof v === "string") return v;
      const rounded =
        precision === "full"
          ? v
          : Number(v.toFixed(decimalPlaces));
      const s = String(rounded);
      return decimal === "comma" ? s.replace(".", ",") : s;
    };
  });
  const quote = (s: string) =>
    s.includes(sep) || s.includes('"') || s.includes("\n")
      ? `"${s.replace(/"/g, '""')}"`
      : s;
  const rowCount = columns.reduce((max, c) => Math.max(max, c.values.length), 0);
  const lines = [columns.map((c) => quote(c.header)).join(sep)];
  for (let i = 0; i < rowCount; i += 1) {
    lines.push(formatters.map((format, columnIndex) => format(columns[columnIndex].values[i])).join(sep));
  }
  // BOM so Excel detects UTF-8
  return "\uFEFF" + lines.join("\r\n");
}

const XLSX_MAX_ROWS_PER_SHEET = 1_048_576;
const XLSX_DATA_ROWS_PER_SHEET = XLSX_MAX_ROWS_PER_SHEET - 1;

export function xlsxDataRowRanges(rowCount: number): Array<{ start: number; end: number }> {
  const safeCount = Math.max(0, Math.floor(rowCount));
  if (safeCount === 0) return [{ start: 0, end: 0 }];
  const ranges: Array<{ start: number; end: number }> = [];
  for (let start = 0; start < safeCount; start += XLSX_DATA_ROWS_PER_SHEET) {
    ranges.push({ start, end: Math.min(safeCount, start + XLSX_DATA_ROWS_PER_SHEET) });
  }
  return ranges;
}

/**
 * Convert the shared column representation into the column source expected by
 * hyparquet-writer. Plotly/export metadata can contain nulls, so numeric
 * columns are explicitly nullable and non-numeric columns are normalized to
 * strings instead of relying on mixed-type inference.
 */
export function parquetColumnData(columns: DataColumn[]) {
  const rowCount = columns.reduce((max, column) => Math.max(max, column.values.length), 0);
  return columns.map((column) => {
    const values = [...column.values, ...Array<SourceExportValue>(rowCount - column.values.length).fill(null)];
    const numeric =
      values.some((value) => typeof value === "number") &&
      values.every((value) => value === null || typeof value === "number");
    return {
      name: column.header,
      data: numeric
        ? values.map((value) =>
            typeof value === "number" && !Number.isNaN(value) ? value : null,
          )
        : values.map((value) =>
            value === null || (typeof value === "number" && Number.isNaN(value))
              ? null
              : String(value),
          ),
      type: numeric ? ("DOUBLE" as const) : ("STRING" as const),
      nullable: true,
    };
  });
}

export type DataExportStage = "formatting" | "saving";

function yieldToBrowser(): Promise<void> {
  return new Promise((resolve) => {
    if (typeof requestAnimationFrame === "function") {
      requestAnimationFrame(() => resolve());
    } else {
      setTimeout(resolve, 0);
    }
  });
}

export async function downloadDataExport(
  columns: DataColumn[],
  style: PlotStyle,
  baseName: string,
  onStage?: (stage: DataExportStage) => void,
): Promise<void> {
  if (columns.length === 0) return;
  onStage?.("formatting");
  // Give React a chance to paint the formatting state before a large
  // synchronous CSV/XLSX/Parquet encoder occupies the main thread.
  await yieldToBrowser();
  if (style.data_export_format === "xlsx") {
    const XLSX = await import("xlsx");
    const rowCount = columns.reduce((max, c) => Math.max(max, c.values.length), 0);
    const valueReaders = columns.map((column) => {
      const decimalPlaces = exportDecimalPlaces(column.header);
      return (value: SourceExportValue | undefined): string | number | null => {
        if (value === null || value === undefined || (typeof value === "number" && Number.isNaN(value))) {
          return null;
        }
        if (typeof value === "string") return value;
        return style.data_precision === "full"
          ? value
          : Number(value.toFixed(decimalPlaces));
      };
    });
    const book = XLSX.utils.book_new();
    for (const [sheetIndex, range] of xlsxDataRowRanges(rowCount).entries()) {
      const aoa: (string | number | null)[][] = [columns.map((c) => c.header)];
      for (let i = range.start; i < range.end; i += 1) {
        aoa.push(
          valueReaders.map((read, columnIndex) => read(columns[columnIndex].values[i]))
        );
      }
      const sheet = XLSX.utils.aoa_to_sheet(aoa);
      XLSX.utils.book_append_sheet(book, sheet, sheetIndex === 0 ? "Data" : `Data ${sheetIndex + 1}`);
    }
    const bytes = XLSX.write(book, { bookType: "xlsx", type: "array" });
    onStage?.("saving");
    await downloadBlob(
      new Blob([bytes], {
        type: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
      }),
      `${baseName}.xlsx`
    );
    return;
  }
  if (style.data_export_format === "parquet") {
    const { parquetWriteBuffer } = await import("hyparquet-writer");
    const bytes = parquetWriteBuffer({ columnData: parquetColumnData(columns) });
    onStage?.("saving");
    await downloadBlob(
      new Blob([bytes], { type: "application/vnd.apache.parquet" }),
      `${baseName}.parquet`,
    );
    return;
  }
  const text = buildDelimitedText(
    columns,
    style.data_precision,
    style.data_decimal_separator,
    style.data_delimiter
  );
  onStage?.("saving");
  await downloadBlob(new Blob([text], { type: "text/csv;charset=utf-8" }), `${baseName}.csv`);
}

export async function downloadBlob(blob: Blob, filename: string): Promise<void> {
  const { saveDownload } = await import("../../../../downloads");
  const result = await saveDownload(blob, filename);
  if (result.usedDefaultFolder && result.path) {
    notifications.show({ message: `Saved to ${result.path}`, color: "teal" });
  }
}

async function plotlyToImage(figure: unknown, options: unknown): Promise<string> {
  const { default: PlotlyLib } = await import("plotly.js-dist-min");
  return (
    PlotlyLib as unknown as {
      toImage: (fig: unknown, imageOptions: unknown) => Promise<string>;
    }
  ).toImage(figure, options);
}

/**
 * Plotly's image renderer normalizes nested figure objects in place. Keep
 * those writes inside an export-only object graph: the live layout and trace
 * objects are derived from the editor's current view and must not be exposed
 * to an image renderer's mutations.
 */
function cloneExportInput<T>(value: T): T {
  if (typeof structuredClone === "function") {
    try {
      return structuredClone(value);
    } catch {
      // Plotly figures should be JSON-compatible. The fallback also keeps the
      // export usable in older WebViews without structuredClone.
    }
  }
  return JSON.parse(JSON.stringify(value)) as T;
}

function uint32Bytes(value: number): Uint8Array {
  return new Uint8Array([(value >>> 24) & 255, (value >>> 16) & 255, (value >>> 8) & 255, value & 255]);
}

export function pngWithPpi(dataUrl: string, ppi: number): Blob {
  const png = bytesFromDataUrl(dataUrl);
  if (png.length < 33) return blobFromDataUrl(dataUrl, "image/png");
  const ppm = Math.max(1, Math.round(ppi / 0.0254));
  const type = new TextEncoder().encode("pHYs");
  const data = new Uint8Array(9);
  data.set(uint32Bytes(ppm), 0);
  data.set(uint32Bytes(ppm), 4);
  data[8] = 1;
  const crcInput = new Uint8Array(type.length + data.length);
  crcInput.set(type, 0);
  crcInput.set(data, type.length);
  const chunk = new Uint8Array(4 + type.length + data.length + 4);
  chunk.set(uint32Bytes(data.length), 0);
  chunk.set(type, 4);
  chunk.set(data, 8);
  chunk.set(uint32Bytes(crc32(crcInput)), 17);
  return new Blob([png.slice(0, 33) as BlobPart, chunk as BlobPart, png.slice(33) as BlobPart], {
    type: "image/png",
  });
}

// Parse a Plotly SVG data URL into a live <svg> element for vector export.
function svgElementFromDataUrl(dataUrl: string): SVGSVGElement {
  const marker = "data:image/svg+xml,";
  const raw = dataUrl.startsWith(marker)
    ? decodeURIComponent(dataUrl.slice(marker.length))
    : dataUrl.includes(";base64,")
      ? new TextDecoder().decode(bytesFromDataUrl(dataUrl))
      : dataUrl;
  const doc = new DOMParser().parseFromString(raw, "image/svg+xml");
  return doc.documentElement as unknown as SVGSVGElement;
}

// Render a Plotly SVG into a real vector PDF (no rasterization) via
// jsPDF + svg2pdf. PDF is vector, so it uses a physical page size rather
// than borrowing the raster-only PPI setting.
export async function makeVectorPdf(
  svgDataUrl: string,
  ratio: number,
  aspect: PlotAspectRatioKey
): Promise<Blob> {
  const [{ jsPDF }] = await Promise.all([import("jspdf"), import("svg2pdf.js")]);
  const svg = svgElementFromDataUrl(svgDataUrl);
  const a4Long = 841.89;
  const a4Short = 595.28;
  const defaultLongEdge = 720;
  const [pageWidth, pageHeight] =
    aspect === "a4_landscape"
      ? [a4Long, a4Short]
      : aspect === "a4_portrait"
        ? [a4Short, a4Long]
        : ratio >= 1
          ? [defaultLongEdge, defaultLongEdge / ratio]
          : [defaultLongEdge * ratio, defaultLongEdge];
  const pdf = new jsPDF({
    orientation: pageWidth >= pageHeight ? "landscape" : "portrait",
    unit: "pt",
    format: [pageWidth, pageHeight],
  });
  await (
    pdf as unknown as {
      svg: (el: Element, opts: { x: number; y: number; width: number; height: number }) => Promise<void>;
    }
  ).svg(svg, { x: 0, y: 0, width: pageWidth, height: pageHeight });
  return pdf.output("blob");
}

function aspectRatioValue(aspect: PlotAspectRatioKey, fallback: number): number {
  if (aspect === "square") return 1;
  if (aspect === "four_three") return 4 / 3;
  if (aspect === "sixteen_nine") return 16 / 9;
  if (aspect === "a4_landscape") return Math.SQRT2;
  if (aspect === "a4_portrait") return 1 / Math.SQRT2;
  return fallback;
}

export type ExportPlan = {
  layoutWidth: number;
  layoutHeight: number;
  pixelWidth: number;
  pixelHeight: number;
  scale: number;
  innerRatio: number;
  margin: { l: number; r: number; t: number; b: number };
};

function layoutMargins(
  layout: Partial<Plotly.Layout>,
  style: PlotStyle
): ExportPlan["margin"] {
  const raw = (layout.margin ?? {}) as Partial<ExportPlan["margin"]>;
  const margin = {
    l: Number(raw.l ?? 60),
    r: Number(raw.r ?? 30),
    t: Number(raw.t ?? 20),
    b: Number(raw.b ?? 55),
  };
  if (style.export_include_title) {
    margin.t = Math.max(margin.t, style.axis_title_size + 34);
  }
  return margin;
}

/**
 * The scale that makes a layout side of `layoutSide` logical pixels come out
 * as exactly `pixelSide` raster pixels. Plotly's canvas truncates
 * `side x scale`, so an exactly divided scale that lands a rounding error
 * below the target would draw one pixel short; the relative 1e-12 keeps it
 * above without moving the result (Spec 126.10).
 */
export function exactExportScale(pixelSide: number, layoutSide: number): number {
  return (pixelSide / layoutSide) * (1 + 1e-12);
}

/** The raster side Plotly draws for a layout side at `scale` (it truncates). */
export function rasterSide(layoutSide: number, scale: number): number {
  return Math.floor(layoutSide * scale);
}

/**
 * For a custom width and height the logical layout is integer-sized, so the
 * height is only exact when a layout side times the scale lands in the
 * requested pixel. When the card's own layout does not, search the nearest
 * integer layouts (a few logical pixels wider and taller) that do. Returns
 * null when none is found; the width is exact either way.
 */
function fitCustomCanvas(
  pixelWidth: number,
  pixelHeight: number,
  layoutWidth: number,
  layoutHeight: number,
  minLayoutWidth: number,
): { layoutWidth: number; layoutHeight: number; scale: number } | null {
  let best: { layoutWidth: number; layoutHeight: number; scale: number; cost: number } | null = null;
  for (let dw = -8; dw <= 8; dw += 1) {
    const width = layoutWidth + dw;
    if (width < minLayoutWidth) continue;
    const scale = exactExportScale(pixelWidth, width);
    for (let dh = -3; dh <= 3; dh += 1) {
      const height = layoutHeight + dh;
      if (height < 120 || rasterSide(height, scale) !== pixelHeight) continue;
      const cost = Math.abs(dw) / layoutWidth + Math.abs(dh) / layoutHeight;
      if (!best || cost < best.cost) best = { layoutWidth: width, layoutHeight: height, scale, cost };
    }
  }
  return best;
}

export function resolveExportPlan(
  style: PlotStyle,
  viewSize: { width: number; height: number } | null,
  layout: Partial<Plotly.Layout>
): ExportPlan {
  const viewWidth = Math.max(320, Math.round(viewSize?.width || style.export_width));
  const viewHeight = Math.max(240, Math.round(viewSize?.height || Number(layout.height) || 500));
  const margin = layoutMargins(layout, style);
  const aspect = style.export_aspect_ratio ?? "view";
  const viewInnerWidth = Math.max(120, viewWidth - margin.l - margin.r);
  const viewInnerHeight = Math.max(120, viewHeight - margin.t - margin.b);
  const viewRatio = viewInnerWidth / viewInnerHeight;
  const pixelWidth = Math.max(320, Math.round(style.export_width || viewWidth));
  // The live plots have a fixed logical height. Keep that styling reference
  // for every aspect: changing height at a fixed width shrinks text, strokes
  // and markers relative to portrait/square figures. Resolution belongs only
  // in the raster scale, never in the font sizes or authored trace styles.
  let layoutHeight = viewInnerHeight + margin.t + margin.b;
  let layoutWidth: number;
  let requestedHeight: number | null = null;
  let innerRatio: number;
  if (aspect === "custom") {
    requestedHeight = Math.max(240, Math.round(style.export_height || viewHeight * pixelWidth / viewWidth));
    const outerRatio = pixelWidth / requestedHeight;
    // Extremely narrow custom canvases still need room for the axis margins.
    layoutHeight = Math.max(layoutHeight, (margin.l + margin.r + 120) / outerRatio);
    layoutWidth = layoutHeight * outerRatio;
    innerRatio = (layoutWidth - margin.l - margin.r) / (layoutHeight - margin.t - margin.b);
  } else if (aspect === "view") {
    // The original margins still include the old fixed legend allowance.
    // Do not widen a narrow live card before measuring the actual legend.
    layoutWidth = viewWidth;
    layoutHeight = viewHeight;
    innerRatio = viewRatio;
  } else {
    innerRatio = aspectRatioValue(aspect, viewRatio);
    layoutWidth = viewInnerHeight * innerRatio + margin.l + margin.r;
  }
  // The image is drawn from the rounded layout size, so the scale comes from
  // that size, not from the unrounded one (Spec 126.10).
  let roundedWidth = Math.round(layoutWidth);
  let roundedHeight = Math.round(layoutHeight);
  let scale = exactExportScale(pixelWidth, roundedWidth);
  let pixelHeight: number;
  if (requestedHeight !== null) {
    pixelHeight = requestedHeight;
    if (rasterSide(roundedHeight, scale) !== pixelHeight) {
      const fit = fitCustomCanvas(pixelWidth, pixelHeight, roundedWidth, roundedHeight, margin.l + margin.r + 120);
      if (fit) ({ layoutWidth: roundedWidth, layoutHeight: roundedHeight, scale } = fit);
    }
  } else {
    // The height the canvas really has, so the plan never claims more than is drawn.
    pixelHeight = Math.max(1, rasterSide(roundedHeight, scale));
  }
  return {
    layoutWidth: roundedWidth,
    layoutHeight: roundedHeight,
    pixelWidth,
    pixelHeight,
    scale,
    innerRatio,
    margin,
  };
}

export function exportFigure(
  traces: Plotly.Data[],
  layout: SourceNoteLayout,
  style: PlotStyle,
  plotName: string,
  plan: ExportPlan
) {
  const exportLayout = cloneExportInput<Partial<Plotly.Layout>>({
    ...layout,
    width: plan.layoutWidth,
    height: plan.layoutHeight,
    autosize: false,
    margin: { ...plan.margin },
  });
  if (style.export_include_title) {
    // A title the scientist wrote (Spec 126.10) replaces the plot's name.
    exportLayout.title = { text: style.plot_title?.trim() || plotName, font: { size: style.axis_title_size + 3 } };
  }
  const note = layout.meta?.cellxplorer_source_note;
  if (typeof note === "string" && note) {
    const { lines, height } = sourceNote(note, plan);
    const bottom = plan.margin.b + height;
    exportLayout.margin = { ...plan.margin, b: bottom };
    exportLayout.annotations = [...(exportLayout.annotations ?? []), {
      text: lines.map(line => line.replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;")).join("<br>"),
      xref: "paper", yref: "paper", x: 0, y: 0, yshift: 4 - bottom,
      xanchor: "left", yanchor: "bottom", align: "left", showarrow: false, font: { size: 11 },
    }];
  }
  return { data: cloneExportInput(traces), layout: exportLayout };
}

export async function styledPlotExportPreview(
  traces: Plotly.Data[],
  layout: Partial<Plotly.Layout>,
  style: PlotStyle,
  plotName: string,
  viewSize: { width: number; height: number } | null,
): Promise<string | null> {
  if (traces.length === 0) return null;
  const plan = resolveExportPlan(style, viewSize, layout);
  return previewImage(exportFigure(traces, layout, style, plotName, plan), plan, style);
}

export async function previewImage(figure: ReturnType<typeof exportFigure>, original: ExportPlan, style: PlotStyle, choice: OverflowChoice = "fit") {
  const resolved = prepareImage(figure, original, style, style.export_format === "png", choice);
  const { plan, legend } = resolved;
  const scale = Math.min(1, 520 / plan.layoutWidth, 460 / plan.layoutHeight);
  const url = await plotlyToImage(resolved.figure, { format: "png", width: plan.layoutWidth, height: plan.layoutHeight, scale });
  return legend ? withLegend(url, legend, { ...plan, scale, pixelWidth: rasterSide(plan.layoutWidth, scale),
    pixelHeight: rasterSide(plan.layoutHeight, scale) }, style) : url;
}

let glMaxSideMemo: number | null | undefined;

/** The GPU's largest WebGL drawing buffer side, or null when it cannot be read. */
export function webglMaxSide(): number | null {
  if (glMaxSideMemo !== undefined) return glMaxSideMemo;
  glMaxSideMemo = null;
  try {
    const canvas = document.createElement("canvas");
    const gl = (canvas.getContext("webgl2") ?? canvas.getContext("webgl")) as WebGLRenderingContext | null;
    if (gl) {
      const viewport = gl.getParameter(gl.MAX_VIEWPORT_DIMS) as Int32Array | number[] | null;
      const renderbuffer = Number(gl.getParameter(gl.MAX_RENDERBUFFER_SIZE));
      const sides = [renderbuffer, ...(viewport ? Array.from(viewport) : [])].filter(
        (value) => Number.isFinite(value) && value > 0,
      );
      glMaxSideMemo = sides.length ? Math.min(...sides) : null;
      gl.getExtension("WEBGL_lose_context")?.loseContext();
    }
  } catch {
    glMaxSideMemo = null;
  }
  return glMaxSideMemo;
}

/** Spec 125 D9: the reason this export cannot be drawn, before trying. */
export function plotExportSizeProblem(format: PlotExportFormat, plan: ExportPlan): string | null {
  return format === "png" ? rasterSizeProblem(plan.pixelWidth, plan.pixelHeight) : null;
}

/**
 * Draw one export figure as a file. Every image export, single or batch,
 * goes through here, so they share the size check, the WebGL resolution and
 * the empty-image guard.
 */
export async function renderPlotImage(
  figure: ReturnType<typeof exportFigure>,
  format: PlotExportFormat,
  plan: ExportPlan,
  style: PlotStyle,
): Promise<Blob> {
  const prepared = prepareImage(figure, plan, style, format === "png");
  return renderPreparedImage(prepared.figure, format, prepared.plan, style, prepared.legend);
}

export async function renderPreparedImage(
  figure: ReturnType<typeof exportFigure>, format: PlotExportFormat, plan: ExportPlan, style: PlotStyle,
  legend?: LegendPlan,
): Promise<Blob> {
  if (format !== "png") {
    let svgUrl = await plotlyToImage(figure, { format: "svg", width: plan.layoutWidth, height: plan.layoutHeight,
      scale: format === "pdf" ? 1 : plan.scale });
    if (legend) {
      const root = svgElementFromDataUrl(svgUrl);
      addVectorLegend(root, legend, style);
      svgUrl = "data:image/svg+xml," + encodeURIComponent(new XMLSerializer().serializeToString(root));
    }
    return format === "pdf" ? makeVectorPdf(svgUrl, plan.pixelWidth / plan.pixelHeight, style.export_aspect_ratio)
      : blobFromDataUrl(svgUrl, "image/svg+xml");
  }
  const problem = plotExportSizeProblem(format, plan);
  if (problem) throw new Error(`The image is too large to draw: ${problem}`);
  const rendered = figureUsesWebgl(figure.data as unknown[])
    ? {
        ...figure,
        config: {
          plotGlPixelRatio: glPixelRatioForExport(plan.scale, plan.layoutWidth, plan.layoutHeight, webglMaxSide()),
        },
      }
    : figure;
  const dataUrl = await plotlyToImage(rendered, {
    format: "png",
    width: plan.layoutWidth,
    height: plan.layoutHeight,
    scale: plan.scale,
  });
  if (isEmptyImageDataUrl(dataUrl)) {
    throw new Error(
      `The image could not be drawn at ${plan.pixelWidth} × ${plan.pixelHeight} px. Try a smaller width.`,
    );
  }
  return pngWithPpi(legend ? await withLegend(dataUrl, legend, plan, style) : dataUrl, Math.max(36, style.export_ppi ?? 96));
}

export async function downloadStyledPlotExport(
  traces: Plotly.Data[],
  layout: Partial<Plotly.Layout>,
  style: PlotStyle,
  plotName: string,
  format: PlotExportFormat,
  baseName: string,
  viewSize: { width: number; height: number } | null,
): Promise<void> {
  if (traces.length === 0) return;
  const plan = resolveExportPlan(style, viewSize, layout);
  const figure = exportFigure(traces, layout, style, plotName, plan);
  const blob = await renderPlotImage(figure, format, plan, style);
  await downloadBlob(blob, `${slugFilename(baseName)}.${format}`);
}
