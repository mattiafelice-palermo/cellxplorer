// Spec 133 Part C: the rules of the app's own plot navigation, kept free of the DOM and
// of Plotly so they can be tested. plotNavigationRuntime.ts binds them to a graph.
//
// - Pan (the Pan tool, Shift + drag in Zoom mode, Alt + drag in either) moves the axes
//   with the pointer and redraws every frame.
// - Alt + drag pans along x or y only, chosen by the first few pixels of movement.
// - The wheel zooms around the pointer: over the plot area x and every y axis of that
//   plot, over the x tick labels only x, over a y axis only that axis.
// - Frames are applied latest-wins: one redraw in flight, the newest target waiting,
//   a target that is overtaken is dropped, never queued.

export type NavigationAxisLetter = "x" | "y";

/** The main analysis plot: the plain wheel zooms. */
export const ANALYSIS_PLOT_NAVIGATION = { wheel: "plain" } as const;
/** Small plots in scrolling lists and dialogs: the wheel scrolls the page; Ctrl + wheel zooms. */
export const PREVIEW_PLOT_NAVIGATION = { wheel: "ctrl" } as const;

/** One axis of the subplot under the pointer, read from Plotly's full layout. */
export type NavigationAxis = {
  /** Layout key: xaxis, yaxis2, ... */
  name: string;
  letter: NavigationAxisLetter;
  /** Current range in Plotly's axis units (log10 units on a log axis). */
  range: [number, number];
  /** Pixel offset of the axis from the graph's top-left (left edge for x, top edge for y). */
  offset: number;
  /** Pixel length of the axis. */
  length: number;
  /** Which side of the plot area the axis labels sit on. */
  side: "left" | "right" | "top" | "bottom";
};

/** A plot area: its x axes (the main one first, then any matched ones) and y axes. */
export type NavigationSubplot = {
  id: string;
  x: NavigationAxis[];
  y: NavigationAxis[];
};

export type NavigationRanges = Record<string, [number, number]>;

/** What a press on the plot area does, or null when Plotly keeps it. */
export type PanGestureKind = "pan" | "pan-locked";

/**
 * Decide whether a pointer press on the plot area becomes the app's pan.
 * Ctrl (Cycles point selection) and Meta stay with their owners; in the Pan tool,
 * Shift + drag swaps to box zoom.
 */
export function panGestureFor(input: {
  dragmode: unknown;
  button: number;
  shiftKey: boolean;
  altKey: boolean;
  ctrlKey: boolean;
  metaKey: boolean;
}): PanGestureKind | null {
  if (input.button !== 0 || input.ctrlKey || input.metaKey) return null;
  if (input.altKey) return "pan-locked";
  const panMode = input.dragmode === "pan";
  if (panMode && !input.shiftKey) return "pan";
  if (!panMode && input.shiftKey && (input.dragmode === "zoom" || input.dragmode === undefined)) return "pan";
  return null;
}

/** Pixels of movement before an Alt + drag picks its direction (and a press becomes a drag). */
export const PAN_LOCK_THRESHOLD_PX = 4;

/** The direction an Alt + drag locks to, once it has moved far enough. */
export function panLockDirection(dx: number, dy: number, threshold = PAN_LOCK_THRESHOLD_PX): NavigationAxisLetter | null {
  if (Math.hypot(dx, dy) < threshold) return null;
  return Math.abs(dx) >= Math.abs(dy) ? "x" : "y";
}

function shifted(range: [number, number], delta: number): [number, number] {
  return [range[0] + delta, range[1] + delta];
}

/**
 * The ranges a pan by (dx, dy) pixels gives, from the ranges at the start of the drag.
 * Dragging right shows earlier x; dragging down shows higher y.
 */
export function panRanges(
  subplot: NavigationSubplot,
  start: Readonly<NavigationRanges>,
  dx: number,
  dy: number,
  lock: NavigationAxisLetter | null = null,
): NavigationRanges {
  const out: NavigationRanges = {};
  if (lock !== "y") {
    for (const axis of subplot.x) {
      const range = start[axis.name] ?? axis.range;
      if (axis.length <= 0) continue;
      out[axis.name] = shifted(range, (-dx * (range[1] - range[0])) / axis.length);
    }
  }
  if (lock !== "x") {
    for (const axis of subplot.y) {
      const range = start[axis.name] ?? axis.range;
      if (axis.length <= 0) continue;
      out[axis.name] = shifted(range, (dy * (range[1] - range[0])) / axis.length);
    }
  }
  return out;
}

/** Pixels beyond the plot area that still count as an axis's tick labels. */
export const AXIS_LABEL_BAND_PX = 64;

/**
 * The axes a wheel at (px, py) zooms, in graph pixels: over the plot area, x and every
 * y axis of that plot; under it (the x tick labels), only x; beside it, only the y axis
 * whose labels are on that side. Anywhere else, nothing, and the page keeps the wheel.
 */
export function wheelTargetAxes(
  subplot: NavigationSubplot,
  px: number,
  py: number,
  band = AXIS_LABEL_BAND_PX,
): NavigationAxis[] {
  const x = subplot.x[0];
  const y = subplot.y[0];
  if (!x || !y) return [];
  const left = x.offset;
  const right = x.offset + x.length;
  const top = y.offset;
  const bottom = y.offset + y.length;
  const insideX = px >= left && px <= right;
  const insideY = py >= top && py <= bottom;
  if (insideX && insideY) return [...subplot.x, ...subplot.y];
  if (insideX && py > bottom && py <= bottom + band) return subplot.x.filter((axis) => axis.side !== "top");
  if (insideX && py < top && py >= top - band) return subplot.x.filter((axis) => axis.side === "top");
  if (insideY && px < left && px >= left - band) return subplot.y.filter((axis) => axis.side === "left");
  if (insideY && px > right && px <= right + band) return subplot.y.filter((axis) => axis.side === "right");
  return [];
}

/** The subplot whose plot area, or axis label band, holds (px, py). Plot areas win. */
export function subplotAt(
  subplots: readonly NavigationSubplot[],
  px: number,
  py: number,
  band = AXIS_LABEL_BAND_PX,
): NavigationSubplot | null {
  let nearBand: NavigationSubplot | null = null;
  for (const subplot of subplots) {
    const targets = wheelTargetAxes(subplot, px, py, band);
    if (!targets.length) continue;
    if (targets.length === subplot.x.length + subplot.y.length) return subplot;
    nearBand ??= subplot;
  }
  return nearBand;
}

/** Zoom factor of one wheel event: below 1 zooms in. Lines and pages are turned into pixels. */
export function wheelZoomFactor(deltaY: number, deltaMode = 0): number {
  const pixels = deltaMode === 1 ? deltaY * 16 : deltaMode === 2 ? deltaY * 400 : deltaY;
  const clamped = Math.max(-300, Math.min(300, pixels));
  return Math.exp(clamped * 0.0015);
}

/** The value under a pixel position along an axis. */
export function axisValueAt(axis: NavigationAxis, range: [number, number], pixel: number): number {
  const fraction = axis.length > 0 ? (pixel - axis.offset) / axis.length : 0.5;
  const along = axis.letter === "y" ? 1 - fraction : fraction;
  return range[0] + along * (range[1] - range[0]);
}

/** Spec 137. One clamped rectangle for the preview and the final relayout.
 * Plotly already gives us log axes in exponent space. Keep the drawn direction. */
export function zoomBox(plot: NavigationSubplot, x: number, y: number, dx: number, dy: number) {
  const edge = (axis: NavigationAxis, pixel: number) =>
    Math.min(axis.offset + axis.length, Math.max(axis.offset, pixel));
  const endX = edge(plot.x[0], x + dx);
  const endY = edge(plot.y[0], y + dy);
  const left = Math.min(x, endX), right = Math.max(x, endX);
  const top = Math.min(y, endY), bottom = Math.max(y, endY);
  if (left === right || top === bottom) return null;
  const ranges: NavigationRanges = {};
  for (const axis of [...plot.x, ...plot.y]) {
    const at = (pixel: number) => axisValueAt(axis, axis.range, pixel);
    const [a, b] = axis.letter === "x" ? [at(left), at(right)] : [at(bottom), at(top)];
    if (!Number.isFinite(a) || !Number.isFinite(b) || a === b) return null;
    ranges[axis.name] = [a, b];
  }
  return { left, top, width: right - left, height: bottom - top, ranges };
}

/** Scale a range around a fixed value (the one under the pointer). */
export function zoomRangeAround(range: [number, number], center: number, factor: number): [number, number] {
  return [center + (range[0] - center) * factor, center + (range[1] - center) * factor];
}

/** The ranges one wheel event gives, around the pointer, for the axes it targets. */
export function wheelZoomRanges(
  axes: readonly NavigationAxis[],
  current: Readonly<NavigationRanges>,
  px: number,
  py: number,
  factor: number,
): NavigationRanges {
  const out: NavigationRanges = {};
  for (const axis of axes) {
    const range = current[axis.name] ?? axis.range;
    const center = axisValueAt(axis, range, axis.letter === "x" ? px : py);
    const next = zoomRangeAround(range, center, factor);
    if (next.every(Number.isFinite) && next[1] !== next[0]) out[axis.name] = next;
  }
  return out;
}

/** Plotly relayout keys for a set of ranges. Each axis leaves autorange. */
export function rangesRelayout(ranges: Readonly<NavigationRanges>): Record<string, unknown> {
  const update: Record<string, unknown> = {};
  for (const [name, range] of Object.entries(ranges)) {
    update[`${name}.range`] = [range[0], range[1]];
    update[`${name}.autorange`] = false;
  }
  return update;
}

/**
 * The relayout event a finished gesture reports to the card, in the shape Plotly's own
 * zoom reports: the zoom memory and Time/Capacity's viewport handling read it as a
 * completed user zoom.
 */
export function settledRelayoutEvent(ranges: Readonly<NavigationRanges>): Record<string, unknown> {
  const event: Record<string, unknown> = {};
  for (const [name, range] of Object.entries(ranges)) {
    event[`${name}.range[0]`] = range[0];
    event[`${name}.range[1]`] = range[1];
  }
  return event;
}

export type FrameScheduler<T> = {
  /** Offer the newest target. It replaces any target not yet drawn. */
  push: (target: T) => void;
  /** Resolves once the newest target has been drawn (or there was none). */
  flush: () => Promise<void>;
  /** Drop any waiting target and stop. */
  cancel: () => void;
  stats: () => { applied: number; dropped: number };
};

/**
 * Latest-wins frame scheduling: at most one redraw in flight and one target waiting.
 * A target that a newer one overtakes before its frame is dropped, never queued.
 */
export function createFrameScheduler<T>(options: {
  requestFrame: (callback: () => void) => unknown;
  apply: (target: T) => unknown;
}): FrameScheduler<T> {
  let pending: { target: T } | null = null;
  let frameRequested = false;
  let inFlight = false;
  let cancelled = false;
  let applied = 0;
  let dropped = 0;
  let waiters: Array<() => void> = [];

  const settleWaiters = () => {
    if (pending || frameRequested || inFlight) return;
    const done = waiters;
    waiters = [];
    for (const resolve of done) resolve();
  };

  const run = () => {
    frameRequested = false;
    if (cancelled || !pending || inFlight) {
      settleWaiters();
      return;
    }
    const { target } = pending;
    pending = null;
    inFlight = true;
    let result: unknown;
    try {
      result = options.apply(target);
    } catch {
      result = undefined;
    }
    Promise.resolve(result)
      .catch(() => undefined)
      .then(() => {
        inFlight = false;
        applied += 1;
        if (pending && !cancelled) schedule();
        else settleWaiters();
      });
  };

  const schedule = () => {
    if (frameRequested || cancelled) return;
    frameRequested = true;
    options.requestFrame(run);
  };

  return {
    push: (target) => {
      if (cancelled) return;
      if (pending) dropped += 1;
      pending = { target };
      if (!inFlight) schedule();
    },
    flush: () =>
      new Promise<void>((resolve) => {
        waiters.push(resolve);
        settleWaiters();
      }),
    cancel: () => {
      cancelled = true;
      pending = null;
      settleWaiters();
    },
    stats: () => ({ applied, dropped }),
  };
}

/** How long after the last wheel event a wheel zoom counts as finished. */
export const WHEEL_SETTLE_MS = 220;
/** How long the "Ctrl + wheel to zoom" hint stays on a small plot. */
export const WHEEL_HINT_MS = 1_400;
export const WHEEL_HINT_TEXT = "Ctrl + wheel to zoom";

/**
 * What a wheel event over a plot does. The main analysis plot zooms on the plain wheel;
 * small plots in scrolling lists leave it to the page and zoom only with Ctrl. Ctrl +
 * wheel over any navigable plot never reaches the page (no app zoom).
 */
export function wheelAction(
  mode: "plain" | "ctrl",
  ctrlKey: boolean,
  overTarget: boolean,
): "zoom" | "hint" | "block" | "page" {
  if (!overTarget) return ctrlKey ? "block" : "page";
  if (ctrlKey || mode === "plain") return "zoom";
  return "hint";
}

/**
 * The CSS zoom between the screen and an element's own pixels (the app scales its surface
 * with CSS `zoom`). Plotly's axis offsets and lengths are in the element's own pixels, while
 * pointer and bounding-box positions are on screen.
 */
export function cssZoomScale(screenWidth: number, ownWidth: number): number {
  return screenWidth > 0 && ownWidth > 0 ? screenWidth / ownWidth : 1;
}

