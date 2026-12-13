import type { PlotStyle } from "../../../../api";
import { clamp, legendFamily, type LegendPlan } from "./legendPlan.ts";

const ns = "http://www.w3.org/2000/svg";
function element<K extends keyof SVGElementTagNameMap>(tag: K, attrs: Record<string, string | number>) {
  const node = document.createElementNS(ns, tag);
  for (const [k,v] of Object.entries(attrs)) node.setAttribute(k, String(v));
  return node;
}
function color(value?: string) {
  return typeof value === "string" && CSS.supports("color", value) ? value : "#343a40";
}
export const dashes: Record<string,string> = { dash: "9 4", dot: "2 4", dashdot: "9 4 2 4", longdash: "14 5", longdashdot: "14 4 2 4" };
export const symbols: Record<string,string> = {
  square: "M-1,-1H1V1H-1Z", diamond: "M0,-1.3L1,0 0,1.3 -1,0Z",
  "triangle-up": "M0,-1.25L1.1,.85 -1.1,.85Z",
  cross: "M-.35,-1H.35V-.35H1V.35H.35V1H-.35V.35H-1V-.35H-.35Z",
  x: "M-1,-.65L-.65,-1 0,-.35 .65,-1 1,-.65 .35,0 1,.65 .65,1 0,.35 -.65,1 -1,.65 -.35,0Z",
};

/** One set of measured slots for the screen, static legend and reveal layers. */
export function legendSvg(plan: LegendPlan, style: PlotStyle, include?: ReadonlySet<number>) {
  const svg = element("svg", { width: plan.fullWidth, height: plan.fullHeight });
  svg.style.display = "block";
  if (!plan.outside) svg.append(element("rect", {
    x: .5, y: .5, width: plan.fullWidth - 1, height: plan.fullHeight - 1,
    fill: color(style.legend_bg), "fill-opacity": style.legend_opacity, stroke: style.legend_border ? "#ced4da" : "none",
  }));
  for (const item of plan.items) {
    if (include && !include.has(item.index)) continue;
    const t = item.trace;
    const group = element("g", { class: "traces", "data-trace-index": item.index, transform: "translate(" + item.x + "," + item.y + ")" });
    const title = element("title", {});
    title.textContent = item.label;
    group.append(title);
    const cy = item.height / 2;
    const ink = element("g", { opacity: t.opacity ?? 1 });
    const mode = t.type === "bar" ? "" : t.mode ?? "lines";
    if (t.type === "bar") {
      const m = t.marker;
      const fill = color(Array.isArray(m?.color) ? m.color[0] : m?.color);
      ink.append(element("rect", { x: 5, y: cy - 6, width: 22, height: 12, fill,
        stroke: color(m?.line?.color), "stroke-width": Math.min(2, m?.line?.width ?? 0) }));
      if (m?.pattern?.shape === "/") {
        ink.append(element("path", { d: "M5,-1l5,-5M5,5l11,-11M10,6l12,-12M16,6l11,-11M22,6l5,-5",
          transform: "translate(0," + cy + ")", stroke: color(m.pattern.fgcolor), "stroke-width": 1.4 }));
      }
    }
    if (mode.includes("lines")) ink.append(element("path", {
      d: "M1," + cy + "h30", stroke: color(t.line?.color), "stroke-width": clamp(t.line?.width ?? 2, 0, 8),
      "stroke-dasharray": dashes[t.line?.dash ?? ""] ?? "none",
    }));
    if (mode.includes("markers")) {
      const m = t.marker ?? {};
      const raw = String(Array.isArray(m.symbol) ? m.symbol[0] : m.symbol ?? "circle");
      const symbol = raw.replace("-open", "");
      const c = color((Array.isArray(m.color) ? m.color[0] : m.color) || t.line?.color);
      const r = clamp(Number(Array.isArray(m.size) ? m.size[0] : m.size) || 7, 4, 13) / 2;
      ink.append(element("path", { d: symbols[symbol] ?? "M-1,0A1,1 0 1,0 1,0A1,1 0 1,0 -1,0",
        transform: "translate(16," + cy + ") scale(" + r + ")", stroke: c, "stroke-width": 1 / r,
        fill: raw.includes("-open") ? "none" : c }));
    }
    group.append(ink);
    item.lines.forEach((line, i) => {
      const offset = (item.height - item.lines.length * plan.lineHeight) / 2;
      const text = element("text", { x: plan.symbol, y: offset + i * plan.lineHeight + Math.round(plan.lineHeight * .78),
        class: "legendtext", "font-size": style.legend_font_size, "font-family": legendFamily, fill: "#26364b" });
      text.textContent = line;
      group.append(text);
    });
    svg.append(group);
  }
  return svg;
}
