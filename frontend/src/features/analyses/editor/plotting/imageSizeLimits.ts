// Spec 125 D9: what a raster export can draw, checked before rendering.
//
// Chromium (Chrome and WebView2) refuses canvases larger than 32 767 px on a
// side or 268 435 456 px in area. Plotly's toImage does not throw then: it
// resolves with an empty image, which used to be saved as a broken file.

export const CANVAS_MAX_SIDE = 32_767;
export const CANVAS_MAX_AREA = 268_435_456;

export interface RasterLimits {
  maxSide: number;
  maxArea: number;
}

export const BROWSER_RASTER_LIMITS: RasterLimits = { maxSide: CANVAS_MAX_SIDE, maxArea: CANVAS_MAX_AREA };

/** The largest width that keeps this height-to-width ratio inside the limits. */
export function largestRasterWidth(
  pixelWidth: number,
  pixelHeight: number,
  limits: RasterLimits = BROWSER_RASTER_LIMITS,
): number {
  const ratio = pixelHeight / Math.max(1, pixelWidth);
  return Math.max(
    1,
    Math.floor(Math.min(limits.maxSide, limits.maxSide / ratio, Math.sqrt(limits.maxArea / ratio))),
  );
}

/** A plain description of why a raster of this size cannot be drawn, or null. */
export function rasterSizeProblem(
  pixelWidth: number,
  pixelHeight: number,
  limits: RasterLimits = BROWSER_RASTER_LIMITS,
): string | null {
  const width = Math.round(pixelWidth);
  const height = Math.round(pixelHeight);
  const tooLong = width > limits.maxSide || height > limits.maxSide;
  const tooLarge = width * height > limits.maxArea;
  if (!tooLong && !tooLarge) return null;
  const largest = largestRasterWidth(width, height, limits);
  const megapixels = Math.round((width * height) / 1e6);
  const reason = tooLong
    ? `a side longer than ${limits.maxSide.toLocaleString("en-US")} px`
    : `${megapixels} million pixels, more than the ${Math.floor(limits.maxArea / 1e6)} million the app can draw`;
  return `${width.toLocaleString("en-US")} × ${height.toLocaleString("en-US")} px has ${reason}. ` +
    `The largest width at this shape is ${largest.toLocaleString("en-US")} px.`;
}

/**
 * The resolution at which WebGL traces are drawn into a PNG. Plotly draws
 * them at twice the layout size by default and then scales that bitmap up to
 * the export size, so large exports had soft lines. Draw them at the export
 * scale instead, within Plotly's 1–4 range and the GPU's largest drawing
 * buffer.
 */
export function glPixelRatioForExport(
  scale: number,
  layoutWidth: number,
  layoutHeight: number,
  glMaxSide: number | null,
): number {
  let ratio = Math.min(4, Math.max(2, scale));
  if (glMaxSide && glMaxSide > 0) {
    const fit = glMaxSide / Math.max(1, layoutWidth, layoutHeight);
    ratio = Math.min(ratio, fit);
  }
  return Math.max(1, Math.floor(ratio * 100) / 100);
}

/** True when the figure has a WebGL trace, which Plotly rasterises separately. */
export function figureUsesWebgl(data: readonly unknown[]): boolean {
  return data.some((trace) => {
    const type = (trace as { type?: unknown } | null)?.type;
    return typeof type === "string" && type.endsWith("gl");
  });
}

/** A data URL with no image in it, as toImage returns for an oversized canvas. */
export function isEmptyImageDataUrl(dataUrl: string | null | undefined): boolean {
  if (!dataUrl) return true;
  const comma = dataUrl.indexOf(",");
  return comma < 0 || dataUrl.length - comma - 1 < 16;
}
