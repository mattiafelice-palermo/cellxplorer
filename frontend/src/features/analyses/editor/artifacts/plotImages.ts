/**
 * Saved-plot images: the portable SVG and the two thumbnails (Spec 132.3 P4).
 *
 * The images come from one Plotly drawing. The fast path (``fastPlotImages``)
 * draws a frame with a few points per marker trace and places the remaining
 * points with Plotly's own mapping; anything it cannot prove identical falls
 * back to Plotly's full image export below.
 */
import PlotlyLib from "plotly.js-dist-min";

import { textFromDataUrl } from "../plotting/plotExport";

/** A saved plot's serialized Plotly figure (also re-exported by SavedPlotPreviews). */
export type PortableFigure = {
  data: unknown[];
  layout: Record<string, unknown>;
  config: Record<string, unknown>;
};

export const ROW_THUMBNAIL = { width: 480, height: 288, fontFloor: 28 } as const;
export const HOVER_THUMBNAIL = { width: 480, height: 360, fontFloor: 18 } as const;
export const PORTABLE_SIZE = { width: 1200, height: 720 } as const;
export const HOVER_SIZE = { width: 640, height: 480 } as const;

/** The figure as the hover preview draws it: 4:3, legend hidden. */
export function hoverFigure(figure: PortableFigure): PortableFigure {
  const sourceLayout = figure.layout as Record<string, unknown>;
  const sourceMargin = (sourceLayout.margin ?? {}) as Record<string, number>;
  return {
    ...figure,
    layout: {
      ...sourceLayout,
      autosize: false,
      width: HOVER_SIZE.width,
      height: HOVER_SIZE.height,
      showlegend: false,
      margin: {
        ...sourceMargin,
        l: Math.max(70, Math.min(sourceMargin.l ?? 80, 110)),
        r: Math.max(55, Math.min(sourceMargin.r ?? 70, 110)),
        t: Math.max(28, Math.min(sourceMargin.t ?? 40, 70)),
        b: Math.max(62, Math.min(sourceMargin.b ?? 75, 100)),
      },
    },
  };
}

export async function portableSvg(
  figure: PortableFigure,
  options: { width?: number; height?: number; hideLegend?: boolean } = {}
): Promise<string> {
  const width = options.width ?? PORTABLE_SIZE.width;
  const height = options.height ?? PORTABLE_SIZE.height;
  const renderFigure = options.hideLegend ? hoverFigure(figure) : figure;
  const toImage = (
    PlotlyLib as unknown as { toImage: (fig: unknown, options: unknown) => Promise<string> }
  ).toImage;
  const dataUrl = await toImage(renderFigure, {
    format: "svg",
    width,
    height,
  });
  return textFromDataUrl(dataUrl);
}

/** The thumbnail's changes to a plot SVG: no legend, larger text, bolder lines. */
export function applyThumbnailEdits(documentNode: Document, sourceFontFloor: number): void {
  documentNode.querySelectorAll("g.legend").forEach((node) => node.remove());
  documentNode.querySelectorAll("text").forEach((node) => {
    const current = Number.parseFloat(node.style.fontSize || node.getAttribute("font-size") || "12");
    node.style.fontSize = `${Math.max(sourceFontFloor, current * 1.5)}px`;
  });
  documentNode.querySelectorAll(".scatterlayer path.js-line").forEach((node) => {
    const path = node as SVGPathElement;
    const rawWidth = path.style.strokeWidth || path.getAttribute("stroke-width");
    const current = rawWidth ? Number.parseFloat(rawWidth) : Number.NaN;
    const rawOpacity = path.style.strokeOpacity || path.getAttribute("stroke-opacity");
    const opacity = rawOpacity ? Number.parseFloat(rawOpacity) : 1;
    if (
      !Number.isFinite(current) ||
      current <= 0 ||
      (Number.isFinite(opacity) && opacity <= 0) ||
      path.style.stroke === "none" ||
      path.getAttribute("stroke") === "none"
    ) {
      return;
    }
    path.style.strokeWidth = `${Math.max(2.5, current * 1.4)}px`;
  });
  documentNode
    .querySelectorAll("path.xlines-above, path.ylines-above, path.xlines-below, path.ylines-below")
    .forEach((node) => {
      (node as SVGPathElement).style.strokeWidth = "3.5px";
    });
}

/** A loaded SVG image; call ``release`` once it has been drawn. */
export async function loadSvgImage(svg: string): Promise<{ image: HTMLImageElement; release: () => void }> {
  const url = URL.createObjectURL(new Blob([svg], { type: "image/svg+xml;charset=utf-8" }));
  const release = () => URL.revokeObjectURL(url);
  try {
    const image = await new Promise<HTMLImageElement>((resolve, reject) => {
      const element = new Image();
      element.onload = () => resolve(element);
      element.onerror = () => reject(new Error("Could not render the cached SVG preview."));
      element.src = url;
    });
    return { image, release };
  } catch (error) {
    release();
    throw error;
  }
}

/** Where a source image of ``sourceWidth`` x ``sourceHeight`` sits in the thumbnail. */
export function fitInto(width: number, height: number, sourceWidth: number, sourceHeight: number) {
  const scale = Math.min(width / sourceWidth, height / sourceHeight);
  return {
    scale,
    x: (width - sourceWidth * scale) / 2,
    y: (height - sourceHeight * scale) / 2,
    width: sourceWidth * scale,
    height: sourceHeight * scale,
  };
}

export function whiteCanvas(width: number, height: number): {
  canvas: HTMLCanvasElement;
  context: CanvasRenderingContext2D;
} {
  const canvas = document.createElement("canvas");
  canvas.width = width;
  canvas.height = height;
  const context = canvas.getContext("2d");
  if (!context) throw new Error("Could not create the thumbnail canvas.");
  context.fillStyle = "#ffffff";
  context.fillRect(0, 0, width, height);
  return { canvas, context };
}

export function encodeThumbnail(canvas: HTMLCanvasElement): string {
  const webp = canvas.toDataURL("image/webp", 0.84);
  return webp.startsWith("data:image/webp;base64,") ? webp : canvas.toDataURL("image/png");
}

export async function rasterThumbnail(
  svg: string,
  width: number,
  height: number,
  sourceFontFloor: number,
): Promise<string> {
  const documentNode = new DOMParser().parseFromString(svg, "image/svg+xml");
  return rasterThumbnailOf(documentNode, width, height, sourceFontFloor);
}

/** The thumbnail of a parsed plot SVG (the document is edited in place). */
export async function rasterThumbnailOf(
  documentNode: Document,
  width: number,
  height: number,
  sourceFontFloor: number,
  options: { alreadyEdited?: boolean } = {},
): Promise<string> {
  if (!options.alreadyEdited) applyThumbnailEdits(documentNode, sourceFontFloor);
  const thumbnailSvg = new XMLSerializer().serializeToString(documentNode.documentElement);
  const { image, release } = await loadSvgImage(thumbnailSvg);
  try {
    const { canvas, context } = whiteCanvas(width, height);
    const fit = fitInto(width, height, image.naturalWidth || 1200, image.naturalHeight || 720);
    context.drawImage(image, fit.x, fit.y, fit.width, fit.height);
    return encodeThumbnail(canvas);
  } finally {
    release();
  }
}
