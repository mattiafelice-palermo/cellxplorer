// Spec 133 Part D: find the plot element under the pointer, turn a double-click on it into an
// edit request, and draw the hover and selection outlines. The outlines are HTML drawn over
// the plot, never part of the figure, so no export, thumbnail or portable report has them.

import {
  isPlotEditDoubleClick,
  plotEditPressTarget,
  plotEditAxisFor,
  plotEditReferenceId,
  plotEditSeriesKey,
  rectContains,
  samePlotEditTarget,
  unionRect,
  PLOT_EDIT_LINE_RADIUS_PX,
  PLOT_EDIT_SERIES_RADIUS_PX,
  type EditRect,
  type PlotEditPress,
  type PlotEditTarget,
} from "./plotEditTargets";
import { cssZoomScale } from "./plotNavigation";

type PlotlyAxis = {
  _offset?: number;
  _length?: number;
  d2l?: (value: unknown) => number;
  l2p?: (value: number) => number;
};
type HoverPoint = { curveNumber?: number; x?: unknown; y?: unknown; xaxis?: PlotlyAxis; yaxis?: PlotlyAxis };
type EditGraph = HTMLElement & {
  data?: Array<Record<string, unknown>>;
  _hoverdata?: HoverPoint[];
  _fullLayout?: {
    shapes?: Array<{ name?: unknown }>;
    annotations?: Array<{ name?: unknown }>;
    hoverdistance?: number;
  };
  on?: (event: string, handler: () => void) => void;
  removeListener?: (event: string, handler: () => void) => void;
};

export type PlotEditingHooks = {
  /** A double-click on a target. */
  onEdit: (target: PlotEditTarget) => void;
  /** Escape, or a click on empty plot area while something is selected. */
  onClear: () => void;
  /** The target whose settings are open; drawn with a selection outline. */
  selected: () => PlotEditTarget | null;
};

/** Where positions are measured from: the graph's corner, and its CSS zoom (screen per own px). */
type Origin = { left: number; top: number; scale: number };

function graphOrigin(graph: HTMLElement): Origin {
  const rect = graph.getBoundingClientRect();
  return { left: rect.left, top: rect.top, scale: cssZoomScale(rect.width, graph.offsetWidth) };
}

/** An element's box in the graph's own pixels, the units of Plotly's axis offsets and of CSS. */
function relativeRect(element: Element | null, origin: Origin): EditRect | null {
  if (!element) return null;
  const rect = element.getBoundingClientRect();
  if (rect.width === 0 && rect.height === 0) return null;
  return {
    left: (rect.left - origin.left) / origin.scale,
    top: (rect.top - origin.top) / origin.scale,
    width: rect.width / origin.scale,
    height: rect.height / origin.scale,
  };
}

function axisRect(graph: HTMLElement, origin: Origin, axis: "x" | "y" | "y2"): EditRect | null {
  const rects: (EditRect | null)[] = [];
  for (const title of graph.querySelectorAll("text[class$='title']")) {
    const name = /^(x\d*|y\d*)title$/.exec(title.getAttribute("class") ?? "")?.[1];
    if (name && plotEditAxisFor(name) === axis && title.textContent?.trim()) rects.push(relativeRect(title, origin));
  }
  for (const tick of graph.querySelectorAll("g[class$='tick'] > text")) {
    const name = /^(x\d*|y\d*)tick$/.exec(tick.parentElement?.getAttribute("class") ?? "")?.[1];
    if (name && plotEditAxisFor(name) === axis && tick.textContent?.trim()) rects.push(relativeRect(tick, origin));
  }
  return unionRect(rects);
}

function legendEntries(graph: HTMLElement): Element[] {
  return [...graph.querySelectorAll(".legend .traces")];
}

function legendEntryTrace(graph: EditGraph, entry: Element): Record<string, unknown> | null {
  const datum = (entry as Element & { __data__?: Array<{ trace?: { index?: number } }> }).__data__;
  const index = entry.hasAttribute("data-trace-index")
    ? Number(entry.getAttribute("data-trace-index")) : datum?.[0]?.trace?.index;
  return typeof index === "number" ? graph.data?.[index] ?? null : null;
}

function referenceElements(graph: EditGraph): Array<{ id: string; element: Element; line: boolean }> {
  const found: Array<{ id: string; element: Element; line: boolean }> = [];
  const layout = graph._fullLayout;
  for (const element of graph.querySelectorAll(".shapelayer path[data-index]")) {
    const id = plotEditReferenceId(layout?.shapes?.[Number(element.getAttribute("data-index"))]?.name);
    if (id) found.push({ id, element, line: true });
  }
  for (const element of graph.querySelectorAll(".annotation[data-index]")) {
    const id = plotEditReferenceId(layout?.annotations?.[Number(element.getAttribute("data-index"))]?.name);
    if (id) found.push({ id, element, line: false });
  }
  return found;
}

function hoveredSeries(graph: EditGraph, x: number, y: number): PlotEditTarget | null {
  let best: { distance: number; curve: number } | null = null;
  for (const point of graph._hoverdata ?? []) {
    const { xaxis, yaxis, curveNumber } = point;
    if (typeof curveNumber !== "number" || !xaxis?.l2p || !yaxis?.l2p || !xaxis.d2l || !yaxis.d2l) continue;
    const px = xaxis.l2p(xaxis.d2l(point.x)) + (xaxis._offset ?? 0);
    const py = yaxis.l2p(yaxis.d2l(point.y)) + (yaxis._offset ?? 0);
    const distance = Math.hypot(px - x, py - y);
    if (Number.isFinite(distance) && (!best || distance < best.distance)) best = { distance, curve: curveNumber };
  }
  const hoverDistance = graph._fullLayout?.hoverdistance;
  const radius = typeof hoverDistance === "number" && hoverDistance > 0 ? hoverDistance : PLOT_EDIT_SERIES_RADIUS_PX;
  if (!best || best.distance > radius) return null;
  return { kind: "series", key: plotEditSeriesKey(graph.data?.[best.curve] as never) };
}

/** The target under a point in graph coordinates, most specific first. */
export function plotEditTargetAt(graph: EditGraph, x: number, y: number): PlotEditTarget | null {
  const origin = graphOrigin(graph);
  // Later shapes and labels are drawn on top: where they overlap, the one the user sees wins.
  const references = referenceElements(graph).reverse();
  for (const reference of references) {
    if (!reference.line && rectContains(relativeRect(reference.element, origin), x, y)) {
      return { kind: "reference_line", id: reference.id };
    }
  }
  const legend = graph.querySelector(".legend");
  // Scrolled entries retain their off-screen DOM rectangles.
  for (const entry of rectContains(relativeRect(legend, origin), x, y) ? legendEntries(graph) : []) {
    if (rectContains(relativeRect(entry, origin), x, y)) {
      return { kind: "series", key: plotEditSeriesKey(legendEntryTrace(graph, entry) as never) };
    }
  }
  if (rectContains(relativeRect(graph.querySelector(".legend"), origin), x, y)) return { kind: "legend" };
  const title = graph.querySelector(".gtitle");
  if (title?.textContent?.trim() && rectContains(relativeRect(title, origin), x, y, 2)) return { kind: "title" };
  for (const axis of ["x", "y", "y2"] as const) {
    if (rectContains(axisRect(graph, origin, axis), x, y, 2)) return { kind: "axis", axis };
  }
  for (const reference of references) {
    if (reference.line && rectContains(relativeRect(reference.element, origin), x, y, PLOT_EDIT_LINE_RADIUS_PX)) {
      return { kind: "reference_line", id: reference.id };
    }
  }
  return hoveredSeries(graph, x, y);
}

/** Where a target is drawn, for its outline. A series is shown by its legend entry. */
export function plotEditTargetRect(graph: EditGraph, target: PlotEditTarget): EditRect | null {
  const origin = graphOrigin(graph);
  switch (target.kind) {
    case "title":
      return relativeRect(graph.querySelector(".gtitle"), origin);
    case "axis":
      return axisRect(graph, origin, target.axis);
    case "legend":
      return relativeRect(graph.querySelector(".legend"), origin);
    case "series": {
      if (target.key === null) return null;
      const entry = legendEntries(graph).find((candidate) =>
        plotEditSeriesKey(legendEntryTrace(graph, candidate) as never) === target.key);
      return entry ? relativeRect(entry, origin) : null;
    }
    case "reference_line":
      return unionRect(referenceElements(graph)
        .filter((reference) => reference.id === target.id)
        .map((reference) => relativeRect(reference.element, origin)));
  }
}

const OUTLINE_PAD_PX = 3;

function placeOutline(outline: HTMLElement, rect: EditRect | null) {
  if (!rect) {
    outline.dataset.visible = "false";
    return;
  }
  outline.dataset.visible = "true";
  outline.style.left = `${rect.left - OUTLINE_PAD_PX}px`;
  outline.style.top = `${rect.top - OUTLINE_PAD_PX}px`;
  outline.style.width = `${rect.width + 2 * OUTLINE_PAD_PX}px`;
  outline.style.height = `${rect.height + 2 * OUTLINE_PAD_PX}px`;
}

/**
 * Attach double-click editing to a drawn graph. The press listener sits on the graph's parent
 * in the capture phase, so the second press of a double-click is taken before Plotly (its
 * zoom reset, axis autorange) and before the app's pan sees it. Returns the detach function.
 */
export function attachPlotEditing(graph: EditGraph, hooks: PlotEditingHooks): { detach: () => void; refresh: () => void } {
  const host = graph.parentElement ?? graph;
  const layer = document.createElement("div");
  layer.className = "cx-plot-edit-layer";
  layer.setAttribute("aria-hidden", "true");
  const hoverOutline = document.createElement("div");
  hoverOutline.className = "cx-plot-edit-outline";
  hoverOutline.dataset.kind = "hover";
  const selectedOutline = document.createElement("div");
  selectedOutline.className = "cx-plot-edit-outline";
  selectedOutline.dataset.kind = "selected";
  layer.append(hoverOutline, selectedOutline);
  const mount = () => {
    const container = graph.querySelector(".svg-container") ?? graph;
    if (layer.parentElement !== container) container.appendChild(layer);
  };
  mount();

  let previous: PlotEditPress | null = null;
  let hovered: PlotEditTarget | null = null;
  let frame: number | null = null;
  let lastPoint: { x: number; y: number } | null = null;

  const point = (event: { clientX: number; clientY: number }) => {
    const origin = graphOrigin(graph);
    return { x: (event.clientX - origin.left) / origin.scale, y: (event.clientY - origin.top) / origin.scale };
  };

  const refresh = () => {
    mount();
    const selected = hooks.selected();
    placeOutline(selectedOutline, selected ? plotEditTargetRect(graph, selected) : null);
    // A series hovered in the plot area is named by Plotly's own hover label.
    const hoverRect = hovered && !samePlotEditTarget(hovered, selected) ? plotEditTargetRect(graph, hovered) : null;
    placeOutline(hoverOutline, hovered?.kind === "series" && !lastPointInLegend() ? null : hoverRect);
  };
  const lastPointInLegend = () => {
    if (!lastPoint) return false;
    return rectContains(relativeRect(graph.querySelector(".legend"), graphOrigin(graph)), lastPoint.x, lastPoint.y);
  };

  const onPointerDown = (event: PointerEvent) => {
    if (event.button !== 0 || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) {
      previous = null;
      return;
    }
    if (!(event.target instanceof Node) || !graph.contains(event.target)) return;
    if (event.target instanceof Element && event.target.closest(".modebar")) return;
    const { x, y } = point(event);
    const now = performance.now();
    const target = plotEditPressTarget(plotEditTargetAt(graph, x, y), previous, now, x, y);
    if (target && isPlotEditDoubleClick(previous, now, target)) {
      previous = null;
      // Neither Plotly nor the app's pan sees this press: no zoom reset, no axis autorange.
      event.preventDefault();
      event.stopPropagation();
      hooks.onEdit(target);
      return;
    }
    if (!target && hooks.selected() && !(event.target instanceof Element && event.target.closest(".legend"))) {
      hooks.onClear();
    }
    previous = target ? { at: now, x, y, target } : null;
  };

  const onPointerMove = (event: PointerEvent) => {
    if (event.buttons !== 0) return;
    lastPoint = point(event);
    if (frame !== null) return;
    frame = window.requestAnimationFrame(() => {
      frame = null;
      const next = lastPoint ? plotEditTargetAt(graph, lastPoint.x, lastPoint.y) : null;
      if (samePlotEditTarget(next, hovered) || (!next && !hovered)) return;
      hovered = next;
      refresh();
    });
  };
  const onPointerLeave = () => {
    lastPoint = null;
    hovered = null;
    refresh();
  };
  const onKeyDown = (event: KeyboardEvent) => {
    if (event.key === "Escape" && hooks.selected()) hooks.onClear();
  };

  host.addEventListener("pointerdown", onPointerDown, true);
  graph.addEventListener("pointermove", onPointerMove);
  graph.addEventListener("pointerleave", onPointerLeave);
  window.addEventListener("keydown", onKeyDown);
  graph.on?.("plotly_afterplot", refresh);
  refresh();

  return {
    refresh,
    detach: () => {
      host.removeEventListener("pointerdown", onPointerDown, true);
      graph.removeEventListener("pointermove", onPointerMove);
      graph.removeEventListener("pointerleave", onPointerLeave);
      window.removeEventListener("keydown", onKeyDown);
      graph.removeListener?.("plotly_afterplot", refresh);
      if (frame !== null) window.cancelAnimationFrame(frame);
      layer.remove();
    },
  };
}
