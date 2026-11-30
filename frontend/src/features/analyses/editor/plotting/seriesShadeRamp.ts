import type { ShadeScale } from "../../../../api";
import { shadeMidpointFraction, shadePainter, type ShadeRange } from "./seriesShades.ts";

const clamp = (value: number) => Math.max(0, Math.min(1, value));

/** The editor and both plot renderers sample this same scale. Only measured line geometry is band-limited. */
export function shadeRamp(scale: ShadeScale, [lo, hi]: ShadeRange, category: boolean,
  exactCycles = false, endpoints: readonly [string, string] = [scale.low_color, scale.high_color]) {
  const stepped = scale.mode === "intervals";
  const width = scale.interval > 0 ? scale.interval : 1;
  const span = hi - lo;
  const paint = shadePainter(scale, endpoints, exactCycles);
  if (exactCycles) {
    // Sparse or wide cycle ranges must never allocate one colour per possible cycle.
    const grouped = stepped && width !== 1;
    const last = grouped && span > 0 ? Math.max(1, Math.floor(span / width)) : span;
    const band = (value: number) => {
      if (value >= hi) return last;
      const offset = Math.max(0, Math.min(hi, value) - lo);
      return grouped ? Math.floor(offset / width) : offset;
    };
    const colorAtBand = (index: number) => {
      if (last <= 0) return paint(0);
      const fraction = scale.emphasis === "custom" && grouped && index < last ? index * width / span : index / last;
      return paint(clamp(fraction));
    };
    const pointColor = (value: number) => colorAtBand(band(value));
    const colors = Array.from({ length: 9 }, (_, i) => pointColor(lo + span * i / 8));
    return { band, boundaries: [] as number[], colors, colorAtBand, pointColor, lineColor: pointColor };
  }

  const bins = category ? Math.floor(span / width) + 1 : Math.ceil(span / width);
  const levels = span === 0 ? 1 : stepped ? Math.max(2, Math.min(96, bins)) : 32;
  const midpoint = shadeMidpointFraction(scale);
  // Give each side of a custom midpoint drawing bands even if it occupies a very short interval.
  const fractions = Array.from({ length: levels }, (_, i) => {
    if (levels === 1) return 0;
    if (!stepped && scale.emphasis === "custom") {
      const half = Math.floor((levels - 1) / 2);
      return i <= half ? midpoint * i / half : midpoint + (1 - midpoint) * (i - half) / (levels - 1 - half);
    }
    return i / (levels - 1);
  });
  const boundaries = fractions.slice(1).map((next, i) => {
    if (stepped && bins === 1) return hi;
    const fraction = stepped ? (i + 0.5) / (levels - 1) : (fractions[i] + next) / 2;
    return lo + (stepped && Number.isSafeInteger(bins) ? Math.ceil(fraction * (bins - 1)) * width : fraction * span);
  });
  const colors = fractions.map((fraction, i) => {
    if (stepped && scale.emphasis === "custom" && i > 0 && i < levels - 1) return paint(clamp((boundaries[i - 1] - lo) / span));
    return paint(fraction);
  });
  function band(value: number) {
    let left = 0, right = boundaries.length;
    while (left < right) {
      const mid = (left + right) >>> 1;
      if (value < boundaries[mid]) right = mid;
      else left = mid + 1;
    }
    return left;
  }
  const lineColor = (value: number) => colors[band(value)];
  const pointColor = stepped || span === 0 ? lineColor : (value: number) => paint(clamp((value - lo) / span));
  return { band, boundaries, colors, colorAtBand: (index: number) => colors[index], pointColor, lineColor };
}
