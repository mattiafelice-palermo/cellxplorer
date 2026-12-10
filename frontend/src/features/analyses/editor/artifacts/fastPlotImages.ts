/**
 * Spec 132.3 P4 and 132.5: saved-plot images in milliseconds, looking the same.
 *
 * Plotly's image export builds one SVG element per marker and lays each out;
 * for a plot of ten thousand points that is most of a second, twice per plot.
 * Here Plotly draws a frame (see fastPlotFrame.ts): every axis, tick, label,
 * legend and line exactly as it would, with a few points per marker trace,
 * one of each look. The remaining points are copies of Plotly's own point of
 * the same look, placed with Plotly's own data-to-pixel mapping (``c2p``),
 * rounded as Plotly rounds them, after checking that the frame's own points
 * sit exactly where that mapping says. A trace of lines and markers is drawn
 * by Plotly as its line and its points; the points are then put back into the
 * line's trace group, where Plotly draws them.
 *
 * - The portable SVG is the frame with the point elements added back.
 * - A thumbnail is painted on a canvas between the frame's background and
 *   foreground images: filled points directly, a trace's lines as its own
 *   small SVG image under its points; anything stroked or unusual among the
 *   points is rasterized from SVG instead, exactly as before.
 *
 * Any check that fails returns null and the caller uses Plotly's full export.
 */
import PlotlyLib from "plotly.js-dist-min";

import { isDrawnPoint, plotFrame, plotlyRound } from "./fastPlotFrame";
import {
  applyThumbnailEdits,
  encodeThumbnail,
  fitInto,
  loadSvgImage,
  rasterThumbnailOf,
  whiteCanvas,
  type PortableFigure,
} from "./plotImages";

type PlotlyInternals = {
  newPlot(root: HTMLElement, data: unknown[], layout: unknown, config: unknown): Promise<unknown>;
  purge(root: HTMLElement): void;
  Snapshot: { toSVG(root: HTMLElement, format: string, scale: number): string };
};

type FullTrace = {
  index: number;
  visible: unknown;
  type: string;
  xaxis: string;
  yaxis: string;
  cliponaxis?: boolean;
  fill?: string;
  stackgroup?: string;
  marker?: { maxdisplayed?: number };
  showlegend?: boolean;
};

/** Review L8: an axis declared log, date or category cannot use the frame. */
function declaresOtherAxisType(layout: Record<string, unknown> | undefined): boolean {
  return Object.entries(layout ?? {}).some(([key, value]) => {
    if (!/^[xy]axis\d*$/.test(key) || !value || typeof value !== "object") return false;
    const type = (value as { type?: unknown }).type;
    return type !== undefined && type !== "linear" && type !== "-";
  });
}
type Axis = { c2p(value: number): number; type?: string };
type Graph = HTMLElement & { _fullData?: FullTrace[]; _fullLayout?: Record<string, unknown> };

type PointGroup = {
  /** The ``g.points`` element of a reduced trace (in its line's trace group when split). */
  points: Element;
  /** Every drawn point's translate, in drawing order. */
  positions: string[];
  /** Every drawn point's look, in drawing order. */
  looks: number[];
  /** Per look: Plotly's own point of that look, without its translate. */
  templates: Map<number, Element>;
};

const PLOTLY = PlotlyLib as unknown as PlotlyInternals;

function axisLayoutName(axis: string): string {
  // "x" -> "xaxis", "x2" -> "xaxis2"
  return `${axis[0]}axis${axis.slice(1)}`;
}

function translate(x: number, y: number): string {
  return `translate(${x},${y})`;
}

function withoutTransform(element: Element): Element {
  const copy = element.cloneNode(false) as Element;
  copy.removeAttribute("transform");
  return copy;
}

/** Whether ``element`` holds nothing but empty groups. */
function holdsNothing(element: Element): boolean {
  return Array.from(element.querySelectorAll("*")).every(
    (child) => child.localName === "g" && child.children.length === 0,
  );
}

/**
 * Put the points of a split trace back into its line's trace group, where
 * Plotly draws a lines-and-markers trace's points, and drop the points
 * half's own group (it holds only the line Plotly drew through the kept
 * points). False when the two groups are not what Plotly draws for them.
 */
function joinSplitTrace(lineTrace: Element, pointsTrace: Element, points: Element): boolean {
  if (lineTrace.nextElementSibling !== pointsTrace) return false;
  if ((lineTrace.getAttribute("style") ?? "") !== (pointsTrace.getAttribute("style") ?? "")) return false;
  for (const name of ["opacity", "transform", "clip-path"]) {
    if (lineTrace.getAttribute(name) !== pointsTrace.getAttribute(name)) return false;
  }
  const linePoints = lineTrace.querySelector(":scope > g.points");
  if (!linePoints || linePoints.children.length > 0) return false;
  for (const child of Array.from(pointsTrace.children)) {
    if (child === points) continue;
    if (child.classList.contains("lines")) {
      if (!Array.from(child.children).every((path) => path.localName === "path" && path.classList.contains("js-line"))) {
        return false;
      }
      continue;
    }
    if (!holdsNothing(child)) return false;
  }
  lineTrace.replaceChild(points, linePoints);
  pointsTrace.remove();
  return true;
}

/**
 * The frame of ``figure`` at ``width`` x ``height``: its parsed SVG and, per
 * reduced trace, where every point goes. ``svgExact`` is false when the
 * frame's legend may differ from Plotly's (its thumbnail has no legend).
 * Null when the figure has nothing to gain or any check fails.
 */
async function drawFrame(
  figure: PortableFigure,
  width: number,
  height: number,
): Promise<{ doc: Document; groups: PointGroup[]; svgExact: boolean } | null> {
  const data = figure.data as unknown as Record<string, unknown>[];
  if (declaresOtherAxisType(figure.layout as Record<string, unknown> | undefined)) return null;
  const frame = plotFrame(data, (figure.layout ?? {}) as Record<string, unknown>);
  if (!frame) return null;
  const root = document.createElement("div") as Graph;
  root.style.cssText = `position:absolute;left:-100000px;top:0;width:${width}px;height:${height}px;`;
  document.body.appendChild(root);
  try {
    await PLOTLY.newPlot(
      root,
      frame.data,
      { ...(figure.layout as Record<string, unknown>), width, height },
      { staticPlot: true, displaylogo: false, showLink: false, showTips: false },
    );
    const svg = PLOTLY.Snapshot.toSVG(root, "svg", 1);
    const fullData = root._fullData;
    const fullLayout = root._fullLayout;
    if (!fullData || !fullLayout || fullData.length !== frame.data.length) return null;
    const doc = new DOMParser().parseFromString(svg, "image/svg+xml");
    if (doc.querySelector("parsererror")) return null;
    const overplot = doc.querySelector("g.overplot");
    if (!overplot) return null;

    let svgExact = true;
    const bySubplot = new Map<string, FullTrace[]>();
    for (const trace of fullData) {
      if (trace.visible !== true || trace.type !== "scatter") continue;
      // Review L8: with points not clipped to the axes Plotly hides those off
      // the axes one by one; the frame's placed points would not be hidden.
      if (trace.cliponaxis === false) return null;
      const reduction = frame.reduced[trace.index];
      if ((reduction || frame.lineHalf[trace.index]) && (
        (trace.fill !== undefined && trace.fill !== "none") ||
        trace.stackgroup ||
        (trace.marker?.maxdisplayed ?? 0) > 0
      )) {
        return null;
      }
      // Spec 132.5: a legend entry averaging per-point sizes would differ.
      if (reduction && !reduction.legendSame && trace.showlegend !== false && fullLayout.showlegend !== false) {
        svgExact = false;
      }
      const key = `${trace.xaxis}${trace.yaxis}`;
      bySubplot.set(key, [...(bySubplot.get(key) ?? []), trace]);
    }
    const groups: PointGroup[] = [];
    let reducedSeen = 0;
    for (const subplot of Array.from(overplot.children)) {
      const traceElements = Array.from(subplot.querySelectorAll("g.scatterlayer > g.trace"));
      const traces = bySubplot.get(subplot.classList[0] ?? "") ?? [];
      if (traceElements.length !== traces.length) return null;
      for (let position = 0; position < traces.length; position += 1) {
        const fullTrace = traces[position];
        const reduction = frame.reduced[fullTrace.index];
        if (!reduction) continue;
        reducedSeen += 1;
        const xAxis = fullLayout[axisLayoutName(fullTrace.xaxis)] as Axis | undefined;
        const yAxis = fullLayout[axisLayoutName(fullTrace.yaxis)] as Axis | undefined;
        if (!xAxis?.c2p || !yAxis?.c2p) return null;
        // On a log, date or category axis the extremes alone may not decide
        // the range (a log axis ignores values at or below zero).
        if (xAxis.type !== "linear" || yAxis.type !== "linear") return null;
        const traceElement = traceElements[position];
        const pointsElement = traceElement.querySelector(":scope > g.points");
        if (!pointsElement) return null;
        const drawnPoints = Array.from(pointsElement.children);
        const source = data[reduction.source];
        const xs = source.x as number[];
        const ys = source.y as number[];
        const keptDrawn = reduction.kept.filter((index) => isDrawnPoint(xs[index], ys[index]));
        if (drawnPoints.length !== keptDrawn.length || keptDrawn.length === 0) return null;
        const place = (index: number) =>
          translate(plotlyRound(xAxis.c2p(xs[index])), plotlyRound(yAxis.c2p(ys[index])));
        const templates = new Map<number, Element>();
        const serialized = new Map<number, string>();
        const serializer = new XMLSerializer();
        for (let k = 0; k < keptDrawn.length; k += 1) {
          const element = drawnPoints[k];
          // The mapping must reproduce Plotly's own placement, and every
          // point must look like the others of its look apart from where it is.
          if (element.localName !== "path" || !element.classList.contains("point")) return null;
          if (element.getAttribute("transform") !== place(keptDrawn[k])) return null;
          const look = reduction.looks[keptDrawn[k]];
          const clean = withoutTransform(element);
          const text = serializer.serializeToString(clean);
          const known = serialized.get(look);
          if (known === undefined) {
            serialized.set(look, text);
            templates.set(look, clean);
          } else if (known !== text) {
            return null;
          }
        }
        const looks = reduction.points.map((index) => reduction.looks[index]);
        if (looks.some((look) => !templates.has(look))) return null;
        if (reduction.split) {
          // The line half is the frame trace just before, in the same subplot.
          if (position === 0 || traces[position - 1].index !== fullTrace.index - 1) return null;
          if (!frame.lineHalf[fullTrace.index - 1]) return null;
          if (!joinSplitTrace(traceElements[position - 1], traceElement, pointsElement)) return null;
        }
        groups.push({ points: pointsElement, positions: reduction.points.map(place), looks, templates });
      }
    }
    if (reducedSeen !== frame.reduced.filter(Boolean).length) return null;
    return { doc, groups, svgExact };
  } finally {
    PLOTLY.purge(root);
    root.remove();
  }
}

/** Put every point element back into the frame (the document is changed). */
function fillPoints(groups: PointGroup[]): void {
  for (const group of groups) {
    const fragment = group.points.ownerDocument.createDocumentFragment();
    for (let index = 0; index < group.positions.length; index += 1) {
      const template = group.templates.get(group.looks[index]);
      if (!template) continue;
      const point = template.cloneNode(false) as Element;
      point.setAttribute("transform", group.positions[index]);
      fragment.appendChild(point);
    }
    group.points.replaceChildren(fragment);
  }
}

function numberOr(value: string | null | undefined, fallback: number): number {
  const parsed = Number.parseFloat(value ?? "");
  return Number.isFinite(parsed) ? parsed : fallback;
}

function styleOf(element: Element): CSSStyleDeclaration {
  return (element as SVGElement).style;
}

function strokeShows(element: Element): boolean {
  const style = styleOf(element);
  const stroke = style.stroke || element.getAttribute("stroke");
  if (!stroke || stroke === "none") return false;
  const width = numberOr(style.strokeWidth || element.getAttribute("stroke-width"), 1);
  const opacity = numberOr(style.strokeOpacity || element.getAttribute("stroke-opacity"), 1);
  return width > 0 && opacity > 0;
}

type CanvasItem =
  | { element: Element; group: null }
  /** A reduced trace's points: each drawn as Plotly's point of its look. */
  | { element: null; group: PointGroup };

type CanvasGroup = {
  offset: [number, number];
  clip: [number, number, number, number] | null;
  opacity: number;
  miterLimit: number;
  /** Paths in drawing order. */
  items: CanvasItem[];
  /**
   * A trace with stroked shapes, which a canvas does not stroke exactly as
   * the browser does, drawn as its own small SVG image: "whole" with its
   * points, or "under" its points when only its lines are stroked (Spec
   * 132.5); the points are then painted on top.
   */
  layer: Element | null;
  layerKind: "whole" | "under";
};

const TRANSLATE = /^\s*translate\(\s*([-\d.e]+)\s*,\s*([-\d.e]+)\s*\)\s*$/;

function translateOf(element: Element): [number, number] | null {
  const value = element.getAttribute("transform");
  if (!value) return [0, 0];
  const match = TRANSLATE.exec(value);
  return match ? [Number(match[1]), Number(match[2])] : null;
}

/** Whether every path of ``trace`` comes before its reduced ``points`` group. */
function pointsComeLast(trace: Element, points: Element): boolean {
  return Array.from(trace.querySelectorAll("path")).every(
    (path) =>
      points.contains(path) ||
      (points.compareDocumentPosition(path) & Node.DOCUMENT_POSITION_PRECEDING) !== 0,
  );
}

/**
 * The plot area as canvas work, or null when it holds anything a canvas would
 * not draw identically to the browser's SVG renderer (text, images, nested
 * transforms or clips).
 */
function canvasGroups(doc: Document, groups: PointGroup[]): CanvasGroup[] | null {
  const overplot = doc.querySelector("g.overplot");
  if (!overplot) return null;
  const reduced = new Map(groups.map((group) => [group.points, group]));
  const clipRect = (id: string): [number, number, number, number] | null => {
    const rect = doc.getElementById(id)?.querySelector("rect");
    if (!rect) return null;
    return [
      numberOr(rect.getAttribute("x"), 0),
      numberOr(rect.getAttribute("y"), 0),
      numberOr(rect.getAttribute("width"), 0),
      numberOr(rect.getAttribute("height"), 0),
    ];
  };
  const result: CanvasGroup[] = [];
  const strokedPoints = new Set<Element>();
  const strokedOther = new Set<Element>();
  for (const subplot of Array.from(overplot.children)) {
    const offset = translateOf(subplot);
    if (!offset) return null;
    const clipMatch = /url\(['"]?#([^'")]+)['"]?\)/.exec(subplot.getAttribute("clip-path") ?? "");
    const clip = clipMatch ? clipRect(clipMatch[1]) : null;
    if (clipMatch && !clip) return null;
    const traceSet = new Set(subplot.querySelectorAll("g.scatterlayer > g.trace"));
    // Everything drawn in the subplot must be a path inside a scatter trace.
    for (const element of Array.from(subplot.querySelectorAll("*"))) {
      if (element.localName === "g") {
        if (traceSet.has(element)) continue;
        const style = styleOf(element);
        if (
          element.getAttribute("transform") ||
          element.getAttribute("clip-path") ||
          element.getAttribute("opacity") ||
          (style.opacity && style.opacity !== "1") ||
          element.getAttribute("mask") ||
          element.getAttribute("filter")
        ) {
          return null;
        }
        continue;
      }
      if (element.localName !== "path") return null;
      const trace = element.closest("g.trace");
      if (!trace || !traceSet.has(trace)) return null;
      // Review L8: the canvas cannot paint a hidden element or a gradient or
      // pattern fill; such plots keep the exact SVG raster.
      if (element.getAttribute("display") || styleOf(element).display) return null;
      const fill = styleOf(element).fill || element.getAttribute("fill") || "";
      if (fill.includes("url(")) return null;
      if (strokeShows(element)) {
        const parent = element.parentElement;
        (parent && reduced.has(parent) ? strokedPoints : strokedOther).add(trace);
      }
      if (element.getAttribute("clip-path") || element.getAttribute("mask") || element.getAttribute("filter")) {
        return null;
      }
      const transform = element.getAttribute("transform");
      if (transform && !TRANSLATE.test(transform)) return null;
    }
    for (const trace of traceSet) {
      if (trace.getAttribute("transform") || trace.getAttribute("clip-path")) return null;
      const items: CanvasItem[] = [];
      const pointGroups: PointGroup[] = [];
      for (const element of Array.from(trace.querySelectorAll("path"))) {
        const parent = element.parentElement;
        const group = parent ? reduced.get(parent) : undefined;
        if (group) {
          if (!pointGroups.includes(group)) {
            pointGroups.push(group);
            items.push({ element: null, group });
          }
          continue;
        }
        items.push({ element, group: null });
      }
      // Only the lines stroked, under the points: an image of the lines,
      // the points painted on it.
      const under =
        !strokedPoints.has(trace) &&
        strokedOther.has(trace) &&
        pointGroups.length === 1 &&
        pointsComeLast(trace, pointGroups[0].points);
      const style = styleOf(trace);
      result.push({
        offset,
        clip,
        opacity: numberOr(style.opacity || trace.getAttribute("opacity"), 1),
        miterLimit: numberOr(style.strokeMiterlimit, 4),
        items: under ? items.filter((item) => item.group) : items,
        layer: strokedPoints.has(trace) || strokedOther.has(trace) ? trace : null,
        layerKind: under ? "under" : "whole",
      });
    }
  }
  return result;
}

function paintFill(context: CanvasRenderingContext2D, element: Element, path: Path2D): void {
  const style = styleOf(element);
  const fill = style.fill || element.getAttribute("fill");
  if (!fill || fill === "none") return;
  const opacity = numberOr(style.opacity || element.getAttribute("opacity"), 1);
  const fillOpacity = numberOr(style.fillOpacity || element.getAttribute("fill-opacity"), 1);
  context.globalAlpha = opacity * fillOpacity;
  context.fillStyle = fill;
  context.fill(path);
}

/** The frame split into what lies under the plot area and what lies over it. */
function splitAroundPlotArea(doc: Document): { below: string; above: string } | null {
  const serializer = new XMLSerializer();
  const below = doc.cloneNode(true) as Document;
  const belowPlot = below.querySelector("g.overplot");
  if (!belowPlot) return null;
  belowPlot.replaceChildren();
  for (let node: Node | null = belowPlot; node && node !== below.documentElement; node = node.parentNode) {
    while (node.nextSibling) node.nextSibling.remove();
  }
  const above = doc.cloneNode(true) as Document;
  const abovePlot = above.querySelector("g.overplot");
  if (!abovePlot) return null;
  for (let node: Node | null = abovePlot; node && node !== above.documentElement; node = node.parentNode) {
    let sibling = node.previousSibling;
    while (sibling) {
      const previous: ChildNode | null = sibling.previousSibling;
      if (sibling.nodeName !== "defs") sibling.remove();
      sibling = previous;
    }
  }
  abovePlot.remove();
  above.documentElement.querySelectorAll(":scope > rect").forEach((rect) => rect.remove());
  return {
    below: serializer.serializeToString(below.documentElement),
    above: serializer.serializeToString(above.documentElement),
  };
}

/**
 * One trace alone, in place: an SVG element the size of the plot. "whole"
 * draws it with its points; "under" without its points and without its group
 * opacity, which the canvas applies once the points are painted on it.
 */
function traceLayer(
  doc: Document,
  trace: Element,
  groups: PointGroup[],
  kind: CanvasGroup["layerKind"],
): Element | null {
  // Spec 132.5: built from the trace and the bare elements around it (with
  // every <defs>), not from a copy of the whole frame, so that a plot with
  // many traces stays cheap.
  const rootElement = doc.documentElement;
  const out = rootElement.cloneNode(false) as Element;
  const chain: Element[] = [];
  for (let node = trace.parentElement; node && node !== rootElement; node = node.parentElement) {
    chain.unshift(node);
  }
  if (!rootElement.contains(trace)) return null;
  let parent = out;
  const keepDefs = (from: Element, to: Element) => {
    for (const child of Array.from(from.children)) {
      if (child.localName === "defs") to.appendChild(child.cloneNode(true));
    }
  };
  keepDefs(rootElement, out);
  for (const node of chain) {
    const shallow = node.cloneNode(false) as Element;
    keepDefs(node, shallow);
    parent.appendChild(shallow);
    parent = shallow;
  }
  const target = trace.cloneNode(true) as Element;
  parent.appendChild(target);
  const sourcePoints = Array.from(trace.querySelectorAll("g.points"));
  const copyPoints = Array.from(target.querySelectorAll("g.points"));
  const own = groups
    .filter((group) => sourcePoints.includes(group.points))
    .map((group) => ({ ...group, points: copyPoints[sourcePoints.indexOf(group.points)] }));
  if (own.some((group) => !group.points)) return null;
  if (kind === "whole") {
    fillPoints(own);
  } else {
    own.forEach((group) => group.points.replaceChildren());
    (target as SVGElement).style.removeProperty("opacity");
    target.removeAttribute("opacity");
  }
  return out;
}

/** Layers per sheet image; keeps each image's raster a few megapixels. */
const LAYERS_PER_SHEET = 16;

type LayerImage = { image: HTMLImageElement; row: number };

/**
 * The trace layers as a few "sheet" images (Spec 132.5): each sheet stacks up
 * to ``LAYERS_PER_SHEET`` layers, one per row, each row the size the layer is
 * drawn at. Loading an image has a fixed cost, so one image per layer made
 * plots of many traces slow; a row of a sheet is rasterized exactly as the
 * layer alone would be at that size.
 */
async function loadLayerSheets(
  layers: (Element | null)[],
  sourceWidth: number,
  sourceHeight: number,
  cell: { width: number; height: number },
): Promise<{ images: (LayerImage | null)[]; release: () => void } | null> {
  const present = layers.flatMap((layer, index) => (layer ? [{ layer, index }] : []));
  const sheets: { layer: Element; index: number }[][] = [];
  for (let start = 0; start < present.length; start += LAYERS_PER_SHEET) {
    sheets.push(present.slice(start, start + LAYERS_PER_SHEET));
  }
  const serializer = new XMLSerializer();
  const texts = sheets.map((sheet) => {
    const root = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    root.setAttribute("xmlns", "http://www.w3.org/2000/svg");
    root.setAttribute("xmlns:xlink", "http://www.w3.org/1999/xlink");
    root.setAttribute("width", String(cell.width));
    root.setAttribute("height", String(cell.height * sheet.length));
    root.setAttribute("viewBox", `0 0 ${sourceWidth} ${sourceHeight * sheet.length}`);
    sheet.forEach(({ layer }, row) => {
      layer.setAttribute("x", "0");
      layer.setAttribute("y", String(sourceHeight * row));
      layer.setAttribute("width", String(sourceWidth));
      layer.setAttribute("height", String(sourceHeight));
      root.appendChild(layer);
    });
    return serializer.serializeToString(root);
  });
  // Review L9: every image that did load is released, also when another
  // failed to load.
  const settled = await Promise.allSettled(texts.map((text) => loadSvgImage(text)));
  const loaded = settled.map((result) => (result.status === "fulfilled" ? result.value : null));
  const release = () => loaded.forEach((image) => image?.release());
  if (loaded.some((image) => !image)) {
    release();
    return null;
  }
  const images: (LayerImage | null)[] = layers.map(() => null);
  sheets.forEach((sheet, sheetIndex) => {
    sheet.forEach(({ index }, row) => {
      images[index] = { image: loaded[sheetIndex]!.image, row };
    });
  });
  return { images, release };
}

async function canvasThumbnail(
  doc: Document,
  work: CanvasGroup[],
  groups: PointGroup[],
  sourceWidth: number,
  sourceHeight: number,
  width: number,
  height: number,
): Promise<string | null> {
  const parts = splitAroundPlotArea(doc);
  if (!parts) return null;
  const fit = fitInto(width, height, sourceWidth, sourceHeight);
  // A sheet's rows are whole pixels; any other fit keeps the exact raster.
  if (!Number.isInteger(fit.width) || !Number.isInteger(fit.height)) return null;
  const layerElements = work.map((group) =>
    group.layer ? traceLayer(doc, group.layer, groups, group.layerKind) : null,
  );
  if (work.some((group, index) => group.layer && !layerElements[index])) return null;
  const settled = await Promise.allSettled([
    loadSvgImage(parts.below),
    loadSvgImage(parts.above),
    loadLayerSheets(layerElements, sourceWidth, sourceHeight, fit),
  ]);
  const [belowResult, aboveResult, sheetResult] = settled;
  const below = belowResult.status === "fulfilled" ? belowResult.value : null;
  const above = aboveResult.status === "fulfilled" ? aboveResult.value : null;
  const sheets = sheetResult.status === "fulfilled" ? sheetResult.value : null;
  if (!below || !above || !sheets) {
    below?.release();
    above?.release();
    sheets?.release();
    return null;
  }
  const layers = sheets.images;
  try {
    const { canvas, context } = whiteCanvas(width, height);
    const drawLayer = (target: CanvasRenderingContext2D, layerImage: LayerImage) =>
      target.drawImage(
        layerImage.image,
        0, layerImage.row * fit.height, fit.width, fit.height,
        fit.x, fit.y, fit.width, fit.height,
      );
    context.drawImage(below.image, fit.x, fit.y, fit.width, fit.height);
    const layer = document.createElement("canvas");
    layer.width = width;
    layer.height = height;
    const layerContext = layer.getContext("2d");
    if (!layerContext) return null;
    const pathCache = new Map<string, Path2D>();
    const pathOf = (d: string) => {
      let path = pathCache.get(d);
      if (!path) {
        path = new Path2D(d);
        pathCache.set(d, path);
      }
      return path;
    };
    for (const [groupIndex, group] of work.entries()) {
      const layerImage = layers[groupIndex];
      if (layerImage && group.layerKind === "whole") {
        drawLayer(context, layerImage);
        continue;
      }
      const translucent = group.opacity < 1;
      const target = translucent ? layerContext : context;
      if (translucent) {
        layerContext.setTransform(1, 0, 0, 1, 0, 0);
        layerContext.clearRect(0, 0, width, height);
      }
      if (layerImage) {
        target.save();
        target.setTransform(1, 0, 0, 1, 0, 0);
        target.globalAlpha = 1;
        drawLayer(target, layerImage);
        target.restore();
      }
      target.save();
      target.setTransform(fit.scale, 0, 0, fit.scale, fit.x, fit.y);
      target.miterLimit = group.miterLimit;
      // SVG applies a group's clip in the group's own coordinates.
      target.translate(group.offset[0], group.offset[1]);
      if (group.clip) {
        target.beginPath();
        target.rect(group.clip[0], group.clip[1], group.clip[2], group.clip[3]);
        target.clip();
      }
      for (const item of group.items) {
        if (item.group) {
          const { positions, looks, templates } = item.group;
          for (let index = 0; index < positions.length; index += 1) {
            const template = templates.get(looks[index]);
            const d = template?.getAttribute("d");
            const match = TRANSLATE.exec(positions[index]);
            if (!template || !d || !match) continue;
            target.save();
            target.translate(Number(match[1]), Number(match[2]));
            paintFill(target, template, pathOf(d));
            target.restore();
          }
          continue;
        }
        const d = item.element.getAttribute("d");
        if (!d) continue;
        target.save();
        const offset = translateOf(item.element) ?? [0, 0];
        target.translate(offset[0], offset[1]);
        paintFill(target, item.element, pathOf(d));
        target.restore();
      }
      target.restore();
      if (translucent) {
        context.save();
        context.globalAlpha = group.opacity;
        context.drawImage(layer, 0, 0);
        context.restore();
      }
    }
    context.drawImage(above.image, fit.x, fit.y, fit.width, fit.height);
    return encodeThumbnail(canvas);
  } finally {
    below.release();
    above.release();
    sheets.release();
  }
}

/** The same groups in a copy of their document. */
function groupsIn(groups: PointGroup[], from: Document, to: Document): PointGroup[] {
  const original = Array.from(from.querySelectorAll("g.points"));
  const copy = Array.from(to.querySelectorAll("g.points"));
  return groups.map((group) => ({ ...group, points: copy[original.indexOf(group.points)] }));
}

/**
 * One drawing's images: the thumbnail and, with ``withSvg``, the portable SVG
 * (null when the frame's legend could differ from Plotly's; the caller then
 * uses Plotly's export for it). Null when the fast path does not apply.
 */
export async function fastPlotImages(
  figure: PortableFigure,
  size: { width: number; height: number },
  thumbnail: { width: number; height: number; fontFloor: number },
  withSvg: boolean,
): Promise<{ svg: string | null; thumbnail: string } | null> {
  const frame = await drawFrame(figure, size.width, size.height);
  if (!frame) return null;
  const thumbnailDoc = frame.doc.cloneNode(true) as Document;
  const thumbnailGroups = groupsIn(frame.groups, frame.doc, thumbnailDoc);
  if (thumbnailGroups.some((group) => !group.points)) return null;
  applyThumbnailEdits(thumbnailDoc, thumbnail.fontFloor);
  let image: string | null = null;
  const work = canvasGroups(thumbnailDoc, thumbnailGroups);
  if (work) {
    image = await canvasThumbnail(
      thumbnailDoc, work, thumbnailGroups, size.width, size.height, thumbnail.width, thumbnail.height,
    );
  }
  if (!image) {
    fillPoints(thumbnailGroups);
    image = await rasterThumbnailOf(
      thumbnailDoc, thumbnail.width, thumbnail.height, thumbnail.fontFloor, { alreadyEdited: true },
    );
  }
  let svg: string | null = null;
  if (withSvg && frame.svgExact) {
    fillPoints(frame.groups);
    svg = new XMLSerializer().serializeToString(frame.doc.documentElement);
  }
  return { svg, thumbnail: image };
}
