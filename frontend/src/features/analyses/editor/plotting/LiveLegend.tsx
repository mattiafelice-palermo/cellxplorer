import { Button, Modal, Text } from "@mantine/core";
import { useLayoutEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import type { PlotStyle } from "../../../../api";
import { axisMargins, clamp, legendEntries, planLegend, type LegendPlan, type SeriesTrace } from "./legendPlan";
import { legendSvg } from "./legendSvg";

type Move = (x: number, y: number) => void;

export function useMeasuredLegend(
  graph: HTMLElement | null, data: Plotly.Data[], layout: Partial<Plotly.Layout>,
  style?: PlotStyle, visibility?: readonly (boolean | "legendonly")[],
) {
  const [width, setWidth] = useState(0);
  const [fonts, setFonts] = useState(0);
  const enabled = !!style && layout.showlegend !== false;
  useLayoutEffect(() => {
    if (!graph || !enabled) return;
    const resize = () => { if (graph.clientWidth > 0) setWidth(graph.clientWidth); };
    const refresh = () => setFonts(n => n + 1);
    resize();
    const observer = new ResizeObserver(resize);
    observer.observe(graph);
    document.fonts.addEventListener("loadingdone", refresh);
    return () => { observer.disconnect(); document.fonts.removeEventListener("loadingdone", refresh); };
  }, [graph, enabled]);
  // Plotly.restyle temporarily flips showlegend and opacity on resident Time/Capacity
  // traces. Snapshot only the legend fields before the first visibility change.
  const source = useMemo(() => (data as SeriesTrace[]).map(t => ({
    name: t.name, visible: t.visible, showlegend: t.showlegend, legendrank: t.legendrank,
    type: t.type, mode: t.mode, line: t.line, marker: t.marker, opacity: t.opacity,
  })), [data]);
  // Normalization creates a new style object on every card render.
  const signature = JSON.stringify(style, (key, value) =>
    !key || key.startsWith("legend_") || ["tick_font_size", "axis_title_size", "x_axis",
      "title_standoff", "tick_label_standoff"].includes(key) ? value : undefined);
  return useMemo(() => {
    if (!style || !enabled || !width) return { layout };
    const entries = legendEntries(source, visibility);
    const margin = axisMargins(layout, style);
    const plan = entries.length ? planLegend(entries, style, { width, height: layout.height ?? 500, margin }) : undefined;
    return { plan, layout: { ...layout, width, autosize: false, showlegend: false, margin: { ...layout.margin, ...(plan?.margin ?? margin) } } };
  }, [enabled, source, layout, signature, visibility, width, fonts]);
}

function Drawing({ plan, style }: { plan: LegendPlan; style: PlotStyle }) {
  const ref = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    ref.current?.replaceChildren(legendSvg(plan, style));
  }, [plan, style]);
  return <div ref={ref} />;
}

export function LiveLegend({ graph, plan, style, move }: {
  graph: HTMLElement; plan: LegendPlan; style: PlotStyle; move?: Move;
}) {
  const [open, setOpen] = useState(false);
  const drag = useRef<{ x: number; y: number; scale: number } | null>(null);
  const movable = !plan.outside && !!move;
  const { x, y, w, h, margin } = plan;
  const width = graph.clientWidth - margin.l - margin.r;
  const height = graph.clientHeight - margin.t - margin.b;
  return createPortal(<>
    <div className="legend cx-figure-legend" style={{ position: "absolute", left: x, top: y, width: w, height: h,
      zIndex: 2, display: "flex", flexDirection: "column", userSelect: "none", cursor: movable ? "move" : "default" }}
      onPointerDown={event => {
        if (!movable || event.button || (event.target as Element).closest("button")) return;
        drag.current = { x: event.clientX, y: event.clientY, scale: graph.getBoundingClientRect().width / graph.clientWidth };
        event.currentTarget.setPointerCapture(event.pointerId);
      }}
      onPointerMove={event => {
        const d = drag.current;
        if (!d) return;
        const dx = clamp((event.clientX - d.x) / d.scale, margin.l - x, margin.l + width - w - x);
        const dy = clamp((event.clientY - d.y) / d.scale, margin.t - y, margin.t + height - h - y);
        event.currentTarget.style.transform = "translate(" + dx + "px," + dy + "px)";
      }}
      onLostPointerCapture={event => { drag.current = null; event.currentTarget.style.transform = ""; }}
      onPointerUp={event => {
        const d = drag.current;
        if (!d) return;
        drag.current = null;
        const dx = (event.clientX - d.x) / d.scale;
        const dy = (event.clientY - d.y) / d.scale;
        event.currentTarget.style.transform = "";
        if (Math.hypot(dx, dy) < 3 || width <= 0 || height <= 0) return;
        move?.(clamp(x - margin.l + dx + w / 2, w / 2, width - w / 2) / width,
          1 - clamp(y - margin.t + dy + h / 2, h / 2, height - h / 2) / height);
      }}>
      <div style={{ overflow: plan.overflow ? "auto" : "hidden", overscrollBehavior: "contain" }}>
        <Drawing plan={plan} style={style} />
      </div>
      {plan.overflow && <Button variant="light" size="compact-xs" style={{ flexShrink: 0 }}
        onClick={() => setOpen(true)}>View all {plan.items.length}</Button>}
    </div>
    <Modal opened={open} onClose={() => setOpen(false)} title="Legend" size="lg">
      <Text size="sm" mb="sm">The legend exceeds the space available on this plot.</Text>
      <div style={{ background: style.paper_bgcolor, overflow: "auto", maxHeight: "65vh" }}>
        <Drawing plan={plan} style={style} />
      </div>
    </Modal>
  </>, graph);
}
