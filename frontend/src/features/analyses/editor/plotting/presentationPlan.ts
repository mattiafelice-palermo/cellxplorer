import type { PlotStyle } from "../../../../api";
import type { ExportPlan } from "./plotExport";
import { axisMargins, legendEntries, planLegend, visibleTrace, type SeriesTrace, type LegendPlan } from "./legendPlan.ts";

export type OverflowChoice = "fit" | "expand" | "separate";
export type LayerGroup = { label: string; indices: number[]; axes: string[] };

/** Legend participation, visibility and scientific identity are independent. */
export function seriesLayers(data: readonly SeriesTrace[]): LayerGroup[] {
  const groups = new Map<string, LayerGroup>();
  data.forEach((t, i) => {
    if (!visibleTrace(t)) return;
    const key = t.cellxplorer_series || t.legendgroup || "#" + i;
    const group = groups.get(key) ?? { label: "", indices: [], axes: [] };
    if (!group.label || t.showlegend !== false) group.label = t.name || "Series " + (i + 1);
    group.indices.push(i);
    const axes = (t.xaxis ?? "x") + "/" + (t.yaxis ?? "y");
    if (!group.axes.includes(axes)) group.axes.push(axes);
    groups.set(key, group);
  });
  return [...groups.values()];
}

export function sourceNote(note: string, plan: ExportPlan) {
    const charsPerLine = Math.max(16, Math.floor((plan.layoutWidth - plan.margin.l - plan.margin.r) / 6.5));
    const lines: string[] = [];
    for (const word of note.split(/\s+/)) {
      const last = lines.length - 1;
      if (last < 0 || lines[last].length + word.length + 1 > charsPerLine) lines.push(word);
      else lines[last] += " " + word;
    }
    return { lines, height: 14 * lines.length + 10 };
}

export function presentationPlan(
  traces: readonly Plotly.Data[], layout: Partial<Plotly.Layout>, style: PlotStyle, original: ExportPlan,
  choice: OverflowChoice = "fit",
) {
  const entries = layout.showlegend === false ? [] : legendEntries(traces as SeriesTrace[]);
  const margin = axisMargins({ ...layout, margin: original.margin }, style);
  const note = (layout as { meta?: { cellxplorer_source_note?: unknown } }).meta?.cellxplorer_source_note;
  const caption = typeof note === "string" && note ? sourceNote(note, original).height : 0;
  margin.b += caption;
  const title = style.export_include_title ? style.axis_title_size + 34 : 0;
  margin.t = Math.max(title, margin.t);
  const frame = { width: original.layoutWidth, height: original.layoutHeight, margin };
  const base = { ...original, margin };
  const initial = entries.length ? planLegend(entries, style, frame) : undefined;
  let legend = initial;
  let separate: LegendPlan | undefined;
  let issue = "";
  if (initial?.overflow && choice === "separate") {
    legend = undefined;
    separate = planLegend(entries, { ...style, legend_mode: "outside", legend_side: "bottom",
      legend_orientation: "h", legend_columns: 0 }, { ...frame, width: Math.max(640, frame.width) });
  } else if (initial?.overflow && choice === "expand" && initial.outside) {
    // Grow only the paper. Never stretch a requested pixel size without explicit approval.
    const extraH = initial.fullHeight - initial.h;
    const extraW = initial.fullWidth - initial.w;
    base.layoutWidth += extraW;
    base.layoutHeight += extraH;
    if (extraW) base.pixelWidth = Math.floor(base.layoutWidth * base.scale);
    if (extraH) base.pixelHeight = Math.floor(base.layoutHeight * base.scale);
    const next = { ...initial.margin };
    next[initial.side === "t" ? "t" : "b"] += extraH;
    next[initial.side === "l" ? "l" : "r"] += extraW;
    legend = { ...initial, margin: next, w: initial.fullWidth, h: initial.fullHeight,
      x: !initial.lateral && extraW ? margin.l + 4 : initial.x,
      y: initial.lateral && extraH ? margin.t + 4 : initial.y, overflow: false };
  } else if (initial?.overflow) {
    issue = entries.length + " legend entries exceed this canvas. " +
      (initial.outside ? "Expand the canvas, separate the legend or edit the layout." : "Separate the legend or move it outside.");
  }
  if (legend) {
    base.margin = { ...legend.margin };
    if (legend.side === "t" && legend.outside && title) legend = { ...legend, y: title };
    if (legend.side === "b" && legend.outside && caption) legend = { ...legend, y: legend.y - caption };
  }
  return { plan: base, legend, separate, issue, count: entries.length, crowded: !!initial?.overflow };
}

/** Split on whole rows. No clipped names at page boundaries. */
export function legendPages(plan: LegendPlan, height: number, pad: number): LegendPlan[] {
  const pages: LegendPlan[] = [];
  let start = 0;
  while (start < plan.rows) {
    const shift = plan.rowY[start] - pad;
    let stop = start + 1;
    while (stop < plan.rows && plan.rowY[stop] + plan.rowHeights[stop] + pad - shift <= height) stop++;
    const fullHeight = plan.rowY[stop - 1] + plan.rowHeights[stop - 1] + pad - shift;
    pages.push({ ...plan, x: 0, y: 0, fullHeight, h: fullHeight, overflow: false,
      items: plan.items.filter(item => item.row >= start && item.row < stop).map(item => ({ ...item, y: item.y - shift })) });
    start = stop;
  }
  return pages;
}
