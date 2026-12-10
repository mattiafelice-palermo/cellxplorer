/**
 * Spec 132.3 P4: saved-plot images in milliseconds, looking the same.
 *
 * Plotly's image export builds one SVG element per marker and lays each out;
 * for a plot of ten thousand points that is most of a second, twice per plot.
 * Here Plotly draws only a frame (see fastPlotFrame.ts): every axis, tick,
 * label, legend and line exactly as it would, with a few points per marker
 * trace. The remaining points are placed with Plotly's own data-to-pixel
 * mapping (``c2p``), rounded as Plotly rounds them, after checking that the
 * frame's own points sit exactly where that mapping says.
 *
 * - The portable SVG is the frame with the point elements added back.
 * - A thumbnail whose plot area holds only filled shapes is painted on a
 *   canvas between the frame's background and foreground images; anything
 *   stroked or unusual is rasterized from the full SVG instead, exactly as
 *   before.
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
  /** The frame's ``g.points`` element of a reduced trace. */
  points: Element;
  /** Every drawn point's translate, in drawing order. */
  positions: string[];
};

const PLOTLY = PlotlyLib as unknown as PlotlyInternals;

function axisLayoutName(axis: string): string {
  // "x" -> "xaxis", "x2" -> "xaxis2"
  return `${axis[0]}axis${axis.slice(1)}`;
}

function translate(x: number, y: number): string {
  return `translate(${x},${y})`;
}

function cleanPoint(element: Element): string {
  const copy = element.cloneNode(false) as Element;
  copy.removeAttribute("transform");
  return new XMLSerializer().serializeToString(copy);
}

/**
 * The frame of ``figure`` at ``width`` x ``height``: its parsed SVG and, per
 * reduced trace, where every point goes. Null when the figure has nothing to
 * gain or any check fails.
 */
async function drawFrame(
  figure: PortableFigure,
  width: number,
  height: number,
): Promise<{ doc: Document; groups: PointGroup[] } | null> {
  const data = figure.data as unknown as Record<string, unknown>[];
  if (declaresOtherAxisType(figure.layout as Record<string, unknown> | undefined)) return null;
  const frame = plotFrame(data);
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
    if (!fullData || !fullLayout) return null;
    const doc = new DOMParser().parseFromString(svg, "image/svg+xml");
    if (doc.querySelector("parsererror")) return null;
    const overplot = doc.querySelector("g.overplot");
    if (!overplot) return null;

    const bySubplot = new Map<string, FullTrace[]>();
    for (const trace of fullData) {
      if (trace.visible !== true || trace.type !== "scatter") continue;
      // Review L8: with points not clipped to the axes Plotly hides those off
      // the axes one by one; the frame's placed points would not be hidden.
      if (trace.cliponaxis === false) return null;
      if (frame.kept[trace.index] && (
        (trace.fill !== undefined && trace.fill !== "none") ||
        trace.stackgroup ||
        (trace.marker?.maxdisplayed ?? 0) > 0
      )) {
        return null;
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
        const kept = frame.kept[fullTrace.index];
        const all = frame.points[fullTrace.index];
        if (!kept || !all) continue;
        reducedSeen += 1;
        const xAxis = fullLayout[axisLayoutName(fullTrace.xaxis)] as Axis | undefined;
        const yAxis = fullLayout[axisLayoutName(fullTrace.yaxis)] as Axis | undefined;
        if (!xAxis?.c2p || !yAxis?.c2p) return null;
        // On a log, date or category axis the extremes alone may not decide
        // the range (a log axis ignores values at or below zero).
        if (xAxis.type !== "linear" || yAxis.type !== "linear") return null;
        const pointsElement = traceElements[position].querySelector(":scope > g.points");
        if (!pointsElement) return null;
        const drawnPoints = Array.from(pointsElement.children);
        const source = data[fullTrace.index];
        const xs = source.x as number[];
        const ys = source.y as number[];
        const keptDrawn = kept.filter((index) => isDrawnPoint(xs[index], ys[index]));
        if (drawnPoints.length !== keptDrawn.length || keptDrawn.length === 0) return null;
        const place = (index: number) =>
          translate(plotlyRound(xAxis.c2p(xs[index])), plotlyRound(yAxis.c2p(ys[index])));
        const template = cleanPoint(drawnPoints[0]);
        for (let k = 0; k < keptDrawn.length; k += 1) {
          const element = drawnPoints[k];
          // The mapping must reproduce Plotly's own placement, and every
          // point must look the same apart from where it is.
          if (element.localName !== "path" || !element.classList.contains("point")) return null;
          if (element.getAttribute("transform") !== place(keptDrawn[k])) return null;
          if (cleanPoint(element) !== template) return null;
        }
        groups.push({ points: pointsElement, positions: all.map(place) });
      }
    }
    if (reducedSeen !== frame.kept.filter(Boolean).length) return null;
    return { doc, groups };
  } finally {
    PLOTLY.purge(root);
    root.remove();
  }
}

/** Put every point element back into the frame (the document is changed). */
function fillPoints(groups: PointGroup[]): void {
  for (const group of groups) {
    const template = group.points.firstElementChild;
    if (!template) continue;
    const fragment = group.points.ownerDocument.createDocumentFragment();
    for (const position of group.positions) {
      const point = template.cloneNode(false) as Element;
      point.setAttribute("transform", position);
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

type CanvasGroup = {
  offset: [number, number];
  clip: [number, number, number, number] | null;
  opacity: number;
  miterLimit: number;
  /** Paths in drawing order; a reduced trace's points are drawn at each of ``positions``. */
  items: { element: Element; positions: [number, number][] | null }[];
  /**
   * A trace with stroked shapes, which a canvas does not stroke exactly as
   * the browser does: drawn as its own small SVG image instead.
   */
  layer: Element | null;
};

const TRANSLATE = /^\s*translate\(\s*([-\d.e]+)\s*,\s*([-\d.e]+)\s*\)\s*$/;

function translateOf(element: Element): [number, number] | null {
  const value = element.getAttribute("transform");
  if (!value) return [0, 0];
  const match = TRANSLATE.exec(value);
  return match ? [Number(match[1]), Number(match[2])] : null;
}

/**
 * The plot area as canvas work, or null when it holds anything a canvas would
 * not draw identically to the browser's SVG renderer (strokes, text, images,
 * nested transforms or clips).
 */
function canvasGroups(doc: Document, groups: PointGroup[]): CanvasGroup[] | null {
  const overplot = doc.querySelector("g.overplot");
  if (!overplot) return null;
  const reduced = new Map(groups.map((group) => [group.points, group.positions]));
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
  const stroked = new Set<Element>();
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
      if (strokeShows(element)) stroked.add(trace);
      if (element.getAttribute("clip-path") || element.getAttribute("mask") || element.getAttribute("filter")) {
        return null;
      }
      const transform = element.getAttribute("transform");
      if (transform && !TRANSLATE.test(transform)) return null;
    }
    for (const trace of traceSet) {
      if (trace.getAttribute("transform") || trace.getAttribute("clip-path")) return null;
      const items: CanvasGroup["items"] = [];
      const drawnGroups = new Set<Element>();
      for (const element of Array.from(trace.querySelectorAll("path"))) {
        const parent = element.parentElement;
        const positions = parent ? reduced.get(parent) : undefined;
        if (positions && parent) {
          if (drawnGroups.has(parent)) continue;
          drawnGroups.add(parent);
          items.push({
            element,
            positions: positions.map((value) => {
              const match = TRANSLATE.exec(value);
              return match ? [Number(match[1]), Number(match[2])] : [0, 0];
            }),
          });
          continue;
        }
        items.push({ element, positions: null });
      }
      const style = styleOf(trace);
      result.push({
        offset,
        clip,
        opacity: numberOr(style.opacity || trace.getAttribute("opacity"), 1),
        miterLimit: numberOr(style.strokeMiterlimit, 4),
        items,
        layer: stroked.has(trace) ? trace : null,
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

/** One trace alone, in place, with its points: an SVG the size of the plot. */
function traceLayerSvg(doc: Document, trace: Element, groups: PointGroup[]): string | null {
  const traces = Array.from(doc.querySelectorAll("g.trace"));
  const index = traces.indexOf(trace);
  const copy = doc.cloneNode(true) as Document;
  const target = Array.from(copy.querySelectorAll("g.trace"))[index];
  if (!target) return null;
  // Matched while the copy still has every point group.
  const own = groupsIn(groups, doc, copy).filter((group) => group.points && target.contains(group.points));
  for (let node: Element = target; node !== copy.documentElement; ) {
    const parent = node.parentElement;
    if (!parent) return null;
    for (const sibling of Array.from(parent.children)) {
      if (sibling !== node && sibling.localName !== "defs") sibling.remove();
    }
    node = parent;
  }
  fillPoints(own);
  return new XMLSerializer().serializeToString(copy.documentElement);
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
  const layerSvgs = work.map((group) => (group.layer ? traceLayerSvg(doc, group.layer, groups) : null));
  if (work.some((group, index) => group.layer && !layerSvgs[index])) return null;
  // Review L9: every image that did load is released, also when another
  // failed to load.
  const settled = await Promise.allSettled([
    loadSvgImage(parts.below),
    loadSvgImage(parts.above),
    ...layerSvgs.map((svg) => (svg ? loadSvgImage(svg) : Promise.resolve(null))),
  ]);
  const loaded = settled.map((result) => (result.status === "fulfilled" ? result.value : null));
  if (settled.some((result) => result.status === "rejected")) {
    loaded.forEach((image) => image?.release());
    return null;
  }
  const [below, above, ...layers] = loaded as [
    NonNullable<(typeof loaded)[number]>,
    NonNullable<(typeof loaded)[number]>,
    ...(typeof loaded)[number][],
  ];
  try {
    const { canvas, context } = whiteCanvas(width, height);
    const fit = fitInto(width, height, sourceWidth, sourceHeight);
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
      if (layerImage) {
        context.drawImage(layerImage.image, fit.x, fit.y, fit.width, fit.height);
        continue;
      }
      const translucent = group.opacity < 1;
      const target = translucent ? layerContext : context;
      if (translucent) {
        layerContext.setTransform(1, 0, 0, 1, 0, 0);
        layerContext.clearRect(0, 0, width, height);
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
        const d = item.element.getAttribute("d");
        if (!d) continue;
        const path = pathOf(d);
        if (item.positions) {
          for (const [x, y] of item.positions) {
            target.save();
            target.translate(x, y);
            paintFill(target, item.element, path);
            target.restore();
          }
          continue;
        }
        target.save();
        const offset = translateOf(item.element) ?? [0, 0];
        target.translate(offset[0], offset[1]);
        paintFill(target, item.element, path);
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
    layers.forEach((layer) => layer?.release());
  }
}

/** The same groups in a copy of their document. */
function groupsIn(groups: PointGroup[], from: Document, to: Document): PointGroup[] {
  const original = Array.from(from.querySelectorAll("g.points"));
  const copy = Array.from(to.querySelectorAll("g.points"));
  return groups.map((group) => ({ ...group, points: copy[original.indexOf(group.points)] }));
}

/**
 * One drawing's images: the thumbnail and, with ``withSvg``, the portable SVG.
 * Null when the fast path does not apply; the caller then uses Plotly's export.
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
  if (withSvg) {
    fillPoints(frame.groups);
    svg = new XMLSerializer().serializeToString(frame.doc.documentElement);
  }
  return { svg, thumbnail: image };
}
