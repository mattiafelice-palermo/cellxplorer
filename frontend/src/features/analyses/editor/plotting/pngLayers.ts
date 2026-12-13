import type { PlotStyle } from "../../../../api";
import { renderPreparedImage, pngWithPpi, plotExportSizeProblem, slugFilename, type ExportPlan } from "./plotExport";
import { buildStoredZip, type ZipEntry } from "./storedZip";
import { clear, withLegend, type ExportFigure, type prepareImage } from "./presentationImage";
import { legendPages, seriesLayers } from "./presentationPlan";
import type { LegendPlan, SeriesTrace } from "./legendPlan";

type Resolved = ReturnType<typeof prepareImage>;
type Job = { signal: AbortSignal; progress: (done: number, total: number) => void };
type Axis = Partial<Plotly.LayoutAxis> & { _categories?: string[] };
type Axes = Record<string, Axis>;
type FullLayout = Axes & { _size: { t: number; b: number; l: number; r: number } };
const axisName = /^[xy]axis\d*$/;

/** Resolve autosizing once against every series, including aliases, bands and secondary axes. */
async function frozenLayout(figure: ExportFigure) {
  const { default: Plotly } = await import("plotly.js-dist-min");
  const host = document.createElement("div");
  host.style.cssText = "position:fixed;left:-100000px;top:0;pointer-events:none;visibility:hidden";
  document.body.append(host);
  try {
    await Plotly.newPlot(host, structuredClone(figure.data), structuredClone(figure.layout), { staticPlot: true });
    const full = (host as unknown as { _fullLayout: FullLayout })._fullLayout;
    const { l, r, t, b } = full._size;
    const result = { ...figure.layout, margin: { l, r, t, b, autoexpand: false } };
    const axes = result as unknown as Axes;
    for (const key of Object.keys(full).filter(key => axisName.test(key))) {
      const axis = full[key];
      if (!axis.range || !axis.domain) throw new Error("Cannot lock all axis ranges. Download the regular PNG instead.");
      axes[key] = { ...axes[key], range: [...axis.range], domain: [...axis.domain], type: axis.type,
        autorange: false, automargin: false,
        ...(axis.type === "category" && axis._categories ? { categoryorder: "array", categoryarray: [...axis._categories] } : {}) };
    }
    return result;
  } finally {
    try { Plotly.purge(host); } finally { host.remove(); }
  }
}

function bareLayout(layout: ExportFigure["layout"]) {
  const result = { ...layout, paper_bgcolor: clear, plot_bgcolor: clear, showlegend: false,
    title: { text: "" }, shapes: [], annotations: [], images: [] } as Partial<Plotly.Layout>;
  const axes = result as Axes;
  for (const key of Object.keys(result).filter(k => axisName.test(k))) {
    axes[key] = { ...axes[key], showgrid: false, showline: false, zeroline: false, showticklabels: false,
      ticks: "", title: { text: "" } };
  }
  return result;
}

function guard(plan: ExportPlan) {
  const problem = plotExportSizeProblem("png", plan);
  if (problem) throw new Error(problem);
  if (plan.pixelWidth * plan.pixelHeight > 32_000_000) throw new Error("For a ZIP, use at most 32 megapixels per layer.");
}

export async function buildPresentationZip(
  resolved: Resolved, style: PlotStyle, layers: boolean, reveal: boolean, job: Job,
) {
  const { plan, figure, legend, separate } = resolved;
  guard(plan);
  const traces = figure.data as SeriesTrace[];
  const groups = seriesLayers(traces);
  if (!groups.length) throw new Error("Show a series to export.");
  if (layers && (groups.length > 1000 || traces.some(t => t.type && !["scatter", "scattergl", "bar"].includes(t.type)))) {
    throw new Error("This figure cannot be split safely. Download a regular PNG or reduce the number of series.");
  }
  const pages = separate ? legendPages(separate, 1000, style.legend_padding) : [];
  const files: ZipEntry[] = [];
  let bytes = 0;
  const stack: string[] = [];
  const series: Array<{ file: string; label: string; axes: string[] }> = [];
  const pageFiles: string[] = [];
  const perKey = layers && reveal && legend?.outside;
  const shapes = figure.layout.shapes ?? [];
  const above = shapes.filter(shape => shape.layer !== "below");
  const annotations = figure.layout.annotations ?? [];
  const front = annotations.filter(a => (a as { name?: string }).name?.startsWith("cellxplorer-reference:"));
  const overlay = above.length > 0 || front.length > 0;
  const total = 1 + pages.length + (layers ? groups.length + 1 + Number(!!legend && !perKey) + Number(overlay) : 0);
  const report = () => {
    job.signal.throwIfAborted();
    job.progress(files.length, Math.max(total, files.length));
  };
  async function add(name: string, blob: Blob, stacked = false) {
    job.signal.throwIfAborted();
    bytes += blob.size;
    if (bytes > 384 * 1024 * 1024) throw new Error("ZIP exceeds 384 MiB. Reduce the resolution or number of series.");
    files.push({ name, data: new Uint8Array(await blob.arrayBuffer()) });
    if (stacked) stack.push(name);
    await new Promise(resolve => setTimeout(resolve, 0));
    report();
  }
  const ink = async (p: LegendPlan, size: ExportPlan, source: Blob | null = null, indices?: Set<number>) => {
    guard(size);
    return pngWithPpi(await withLegend(source, p, size, style, indices), style.export_ppi);
  };
  report();
  const draw = (data: Plotly.Data[], layout: ExportFigure["layout"], key?: LegendPlan) => {
    job.signal.throwIfAborted();
    return renderPreparedImage({ data: structuredClone(data), layout: structuredClone(layout) }, "png", plan, style, key);
  };
  const full = layers ? await frozenLayout(figure) : figure.layout;
  await add(layers ? "preview.png" : "figure.png", await draw(figure.data, full, legend));
  if (layers) {
    // Keep an invisible anchor per subplot so Plotly retains every stacked axis.
    const anchors = [...new Map(traces.map(t => [String(t.xaxis ?? "x") + "/" + String(t.yaxis ?? "y"), {
      type: "scatter" as const, xaxis: t.xaxis, yaxis: t.yaxis, x: [null], y: [null], showlegend: false, hoverinfo: "skip" as const,
    }])).values()] as Plotly.Data[];
    const groupedBars = traces.some(t => t.type === "bar");
    // A scatter anchor would also change Plotly's default categorical grid.
    const empty = groupedBars ? figure.data.map(t => ({ ...t, opacity: 0, showlegend: false })) : anchors;
    await add("00-base.png", await draw(empty, { ...full, shapes: shapes.filter(s => s.layer === "below"),
      annotations: annotations.filter(a => !front.includes(a)) }), true);
    const bare = bareLayout(full);
    const digits = Math.max(2, String(groups.length).length);
    for (const [i, group] of groups.entries()) {
      const name = String(i + 1).padStart(digits, "0") + "-" + Array.from(slugFilename(group.label)).slice(0, 72).join("") + ".png";
      // Plotly computes bar widths/offsets from every participating category and
      // offsetgroup. Invisible ink preserves slots, removing traces collapses them.
      const indices = new Set(group.indices);
      const data = groupedBars
        ? figure.data.map((trace, index) => indices.has(index) ? trace : { ...trace, opacity: 0, showlegend: false })
        : [...anchors, ...group.indices.map(index => figure.data[index])];
      const part = await draw(data, bare);
      await add(name, perKey && legend ? await ink(legend, plan, part, indices) : part, true);
      series.push({ file: name, label: group.label, axes: group.axes });
    }
    if (overlay) {
      await add("overlay.png", await draw(empty, { ...bare, shapes: above, annotations: front }), true);
    }
    if (legend && !perKey) await add("legend.png", await ink(legend, plan), true);
  }
  for (const [i, page] of pages.entries()) {
    const name = "legend-page-" + String(i + 1).padStart(2, "0") + ".png";
    pageFiles.push(name);
    await add(name, await ink(page, { ...plan, pixelWidth: Math.ceil(page.fullWidth * plan.scale),
      pixelHeight: Math.ceil(page.fullHeight * plan.scale) }));
  }
  if (layers) {
    const manifest = { width: plan.pixelWidth, height: plan.pixelHeight, ppi: style.export_ppi,
      order: "bottom to top", stack, series, legendPages: pageFiles };
    files.push({ name: "layers.json", data: new TextEncoder().encode(JSON.stringify(manifest, null, 2)) });
    const instructions = ["Insert each of these images at the same size, aligned centre and middle, in this order.",
      ...stack, "", "Set the numbered series to Appear on click. Keep the base visible.",
      "preview.png is a reference. Separate legend pages are standalone images.", ...pageFiles];
    files.push({ name: "README.txt", data: new TextEncoder().encode(instructions.join("\r\n")) });
  }
  job.signal.throwIfAborted();
  return buildStoredZip(files);
}
