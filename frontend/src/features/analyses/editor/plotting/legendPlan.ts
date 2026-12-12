import type { PlotStyle } from "../../../../api";

export type SeriesTrace = {
  cellxplorer_series?: string;
  legendgroup?: string;
  legendrank?: number;
  name?: string;
  visible?: boolean | "legendonly";
  showlegend?: boolean;
  type?: string;
  mode?: string;
  line?: { color?: string; width?: number; dash?: string };
  marker?: { pattern?: { shape?: string; fgcolor?: string }; line?: { color?: string; width?: number };
    color?: string | string[]; symbol?: string | string[]; size?: number | number[] };
  opacity?: number;
  yaxis?: string;
  xaxis?: string;
};

export function visibleTrace(t: SeriesTrace) {
  return t.visible !== false && t.visible !== "legendonly";
}

export function legendEntries(data: readonly SeriesTrace[], visibility?: readonly (boolean | "legendonly")[]) {
  return data.map((trace, index) => ({ trace, index }))
    .filter(({ trace, index }) => visibleTrace(trace) && trace.showlegend !== false &&
      (visibility?.[index] ?? true) === true)
    .sort((a,b) => (a.trace.legendrank ?? 1000) - (b.trace.legendrank ?? 1000));
}

export function flow(s: PlotStyle): "h" | "v" {
  if (s.legend_orientation === "v" || s.legend_orientation === "h") return s.legend_orientation;
  return (s.legend_mode === "outside" ? ["top", "bottom"].includes(s.legend_side)
    : s.legend_inside_position.includes("center") && !s.legend_inside_position.startsWith("center_")) ? "h" : "v";
}

export type Margin = { l: number; t: number; r: number; b: number };
export type Frame = { width: number; height: number; margin: Margin };
export const clamp = (x: number, min: number, max: number) => Math.max(min, Math.min(x, max));
const sideKey = { top: "t", bottom: "b", left: "l", right: "r" } as const;

export function wrapLegend(label: string, width: number, measure: (text: string) => number) {
  if (measure(label) <= width) return [label];
  const lines: string[] = [];
  let line = "";
  for (const word of label.split(/(?<=[\s_./-])/u)) {
    if (line && measure(line + word) > width) {
      lines.push(line.trimEnd());
      line = "";
    }
    if (measure(word) <= width) line += word;
    else for (const char of word) {
      if (line && measure(line + char) > width) {
        lines.push(line);
        line = "";
      }
      line += char;
    }
  }
  if (line || !lines.length) lines.push(line);
  return lines;
}

let context: CanvasRenderingContext2D | null = null;
export const legendFamily = '"Open Sans", Verdana, Arial, sans-serif';
function labelMeasure(size: number) {
  context ??= typeof document === "undefined" ? null : document.createElement("canvas").getContext("2d");
  if (context) context.font = size + "px " + legendFamily;
  const widths = new Map<string, number>();
  return (text: string) => {
    const known = widths.get(text);
    if (known !== undefined) return known;
    const px = Math.ceil(context?.measureText(text).width ?? text.length * size * 0.64);
    widths.set(text, px);
    return px;
  };
}

/** Remove the old fixed legend allowance before reserving exactly one measured box. */
export function axisMargins(layout: Partial<Plotly.Layout>, style: PlotStyle): Margin {
  const m = layout.margin;
  const outside = layout.showlegend !== false && style.legend_mode === "outside";
  const side = outside ? style.legend_side : null;
  const rightAxis = layout.yaxis2?.side === "right" || layout.yaxis3?.side === "right";
  const axis = style.axis_title_size + style.tick_font_size;
  const bottom = style.x_axis.title_standoff + style.x_axis.tick_label_standoff;
  const rightGap = Math.max(0, style.y2_axis.title_standoff + style.y2_axis.tick_label_standoff - 18);
  return {
    t: Math.max(12, (m?.t ?? 20) - (side === "top" ? 36 : 0)),
    b: Math.max(axis + bottom + 15, (m?.b ?? 58) - (side === "bottom" ? 54 : 0)),
    l: Math.max(axis + 38, (m?.l ?? 66) - (side === "left" ? 150 : 0)),
    r: Math.max(rightAxis ? axis + 44 + rightGap : 24, side === "right" ? 24 : m?.r ?? 24),
  };
}

export function planLegend(entries: ReturnType<typeof legendEntries>, s: PlotStyle, frame: Frame) {
  const { width, height } = frame;
  const margin = { ...frame.margin };
  const outside = s.legend_mode === "outside";
  const side = sideKey[s.legend_side];
  const lateral = side === "l" || side === "r";
  const gap = Math.max(8, s.legend_gap);
  const pad = s.legend_padding;
  const size = s.legend_font_size;
  const lineHeight = Math.ceil(size * 1.35);
  const measure = labelMeasure(size);
  const innerW = width - margin.l - margin.r;
  const innerH = height - margin.t - margin.b;
  const maxWidth = Math.max(1, outside && lateral ? Math.floor(innerW / 2) - gap : innerW - 8);
  const maxHeight = Math.max(1, outside && !lateral ? Math.floor(innerH * .42) - gap : innerH - 8);
  const available = Math.max(1, maxWidth - pad * 2);
  const horizontal = flow(s) === "h";
  const labels = entries.map(({trace,index}) => trace.name || "Series " + (index + 1));
  const longest = labels.reduce((w, text) => Math.max(w, measure(text)), 0);
  const symbol = 38;
  const gutter = 12;
  const minCell = symbol + Math.max(30, size * 2);
  const natural = Math.min(s.legend_entry_width || longest, longest) + symbol;
  const fit = Math.floor((available + gutter) / (natural + gutter));
  const desired = s.legend_columns || (horizontal ? Math.max(fit, s.legend_orientation === "h" ? 2 : 1) : 1);
  const cols = Math.max(1, Math.min(desired, entries.length, Math.floor((available + gutter) / (minCell + gutter))));
  const rows = Math.ceil(entries.length / cols);
  const slot = Math.max(minCell, Math.min(natural, Math.floor((available + gutter) / cols) - gutter));
  const labelWidth = Math.max(1, slot - symbol);
  const rowHeights = Array<number>(rows).fill(0);
  const cells = entries.map(({trace,index},i) => {
    const row = horizontal ? Math.floor(i / cols) : i % rows;
    const col = horizontal ? i % cols : Math.floor(i / rows);
    const lines = wrapLegend(labels[i], labelWidth, measure);
    rowHeights[row] = Math.max(rowHeights[row], lines.length * lineHeight);
    return { trace, index, row, col, lines, label: labels[i] };
  });
  let fullHeight = pad;
  const rowY = rowHeights.map(h => {
    const y = fullHeight;
    fullHeight += h + s.legend_row_gap;
    return y;
  });
  fullHeight += pad - (rows ? s.legend_row_gap : 0);
  const fullWidth = Math.max(1, cols * (slot + gutter) - gutter + 2 * pad);
  const w = Math.min(maxWidth, fullWidth);
  const h = Math.min(maxHeight, fullHeight);
  const overflow = fullHeight > h || fullWidth > w || slot < minCell;
  const items = cells.map(cell => ({...cell, x: pad + cell.col * (slot + gutter), y: rowY[cell.row],
    width: slot, height: rowHeights[cell.row]}));
  let x = 0, y = 0;
  if (outside) {
    const align = s.legend_align === "start" ? 0 : s.legend_align === "end" ? 1 : 0.5;
    x = lateral ? (side === "l" ? 0 : width - w) : margin.l + (innerW - w) * align;
    y = lateral ? margin.t + (innerH - h) * align : (side === "t" ? 0 : height - h);
    margin[side] += (lateral ? w : h) + gap;
  } else {
    const pos = s.legend_inside_position;
    const custom = pos === "custom" || s.legend_mode === "custom";
    const dx = custom ? innerW * s.legend_custom_x - w / 2
      : pos.endsWith("left") ? 4 : pos.endsWith("right") ? innerW - w - 4 : (innerW - w) / 2;
    const dy = custom ? innerH * (1 - s.legend_custom_y) - h / 2
      : pos.startsWith("top") ? 4 : pos.startsWith("bottom") ? innerH - h - 4 : (innerH - h) / 2;
    x = margin.l + clamp(dx, 0, innerW - w);
    y = margin.t + clamp(dy, 0, innerH - h);
  }
  return { items, margin, x: Math.round(x), y: Math.round(y), w, h, fullWidth, fullHeight,
    overflow, lineHeight, symbol, cols, rows, outside, lateral, side, gap, rowHeights, rowY };
}

export type LegendPlan = ReturnType<typeof planLegend>;
