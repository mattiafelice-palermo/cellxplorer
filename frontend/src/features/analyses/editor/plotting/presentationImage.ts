import type { PlotStyle } from "../../../../api";
import type { ExportPlan, exportFigure } from "./plotExport";
import { legendSvg } from "./legendSvg.ts";
import type { LegendPlan } from "./legendPlan";
import { presentationPlan, type OverflowChoice } from "./presentationPlan.ts";

export type ExportFigure = ReturnType<typeof exportFigure>;
export const clear = "rgba(0,0,0,0)";

export function prepareImage(figure: ExportFigure, original: ExportPlan, style: PlotStyle, png: boolean,
  choice: OverflowChoice = "fit") {
  const resolved = presentationPlan(figure.data, figure.layout, style, original, choice);
  if (resolved.issue) throw new Error(resolved.issue);
  const { plan } = resolved;
  const margin = { ...plan.margin };
  // A source note is anchored to the bottom of the paper, below any outside legend.
  const note = Math.max(0, (figure.layout.margin?.b ?? original.margin.b) - original.margin.b);
  const annotations = [...(figure.layout.annotations ?? [])];
  if (note && annotations.length) {
    annotations[annotations.length - 1] = { ...annotations[annotations.length - 1], yshift: 4 - margin.b };
  }
  const layout = { ...figure.layout, annotations, margin, width: plan.layoutWidth, height: plan.layoutHeight,
    showlegend: false, ...(png && style.export_transparent ? { paper_bgcolor: clear, plot_bgcolor: clear } : {}) };
  // Plotly.cleanLayout assumes every enumerated axis exists, even unused optional ones.
  for (const [key, axis] of Object.entries(layout)) {
    if (/^[xy]axis\d*$/.test(key) && axis == null) Reflect.deleteProperty(layout, key);
  }
  return { ...resolved, figure: { data: figure.data, layout } };
}

export function addVectorLegend(root: SVGSVGElement, legend: LegendPlan, style: PlotStyle) {
  const group = document.createElementNS("http://www.w3.org/2000/svg", "g");
  group.setAttribute("transform", "translate(" + legend.x + " " + legend.y + ")");
  group.append(...legendSvg(legend, style).childNodes);
  root.append(group);
}

export async function drawImage(ctx: CanvasRenderingContext2D, src: Blob | string, x: number, y: number, w: number, h: number) {
  const url = typeof src === "string" ? src : URL.createObjectURL(src);
  try {
    const image = new Image();
    image.src = url;
    await image.decode();
    ctx.drawImage(image, x, y, w, h);
  } finally {
    if (typeof src !== "string") URL.revokeObjectURL(url);
  }
}

export async function withLegend(source: Blob | string | null, legend: LegendPlan, plan: ExportPlan,
  style: PlotStyle, indices?: ReadonlySet<number>) {
  const canvas = document.createElement("canvas");
  canvas.width = plan.pixelWidth;
  canvas.height = plan.pixelHeight;
  try {
    const ctx = canvas.getContext("2d");
    if (!ctx) throw new Error("Cannot allocate the image canvas. Try a smaller size.");
    if (source) await drawImage(ctx, source, 0, 0, canvas.width, canvas.height);
    const svg = legendSvg(legend, style, indices);
    const w = Math.ceil(legend.fullWidth * plan.scale);
    const h = Math.ceil(legend.fullHeight * plan.scale);
    svg.setAttribute("viewBox", [0, 0, legend.fullWidth, legend.fullHeight].join(" "));
    svg.setAttribute("width", String(w));
    svg.setAttribute("height", String(h));
    const blob = new Blob([new XMLSerializer().serializeToString(svg)], { type: "image/svg+xml" });
    await drawImage(ctx, blob, Math.floor(legend.x * plan.scale), Math.floor(legend.y * plan.scale), w, h);
    const url = canvas.toDataURL();
    if (url === "data:,") throw new Error("Could not encode the legend. Try a smaller canvas.");
    return url;
  } finally { canvas.width = canvas.height = 0; }
}
