/**
 * Spec 133 C: live-pan frame-time benchmark, run in the app's own page.
 *
 * Start the dev server against a DISPOSABLE data folder (never the real
 * library), open an analysis with its plot drawn and the Browser pane visible
 * (hidden pages throttle animation frames), then in the console:
 *
 *   const bench = await import("/scripts/benchmark_plot_navigation.js");
 *   await bench.run({ zoomTo: 0.125, durationMs: 2000 });
 *
 * The largest plot on the page is first zoomed (optionally) to about `zoomTo` of
 * its span with the wheel over its centre and left to settle, so a Continuous
 * Time/Capacity plot loads its detail. A Shift + drag then pans it left at `pxPerFrame` for
 * `durationMs`, one pointer move per animation frame, as a hand would, turning
 * back after `travel` plot widths (beyond 1 it leaves a one-view margin).
 *
 * Returned, all in milliseconds: every frame interval's median, 95th percentile
 * and maximum, and "blank" time: frames where part of the view inside the
 * test's own extent has no drawn data (the longest such run and the total).
 * Only timings and counts are returned: no names, paths or values.
 */

const nextFrame = () => new Promise((resolve) => requestAnimationFrame(resolve));
const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

function largestPlot() {
  const plots = [...document.querySelectorAll(".js-plotly-plot")];
  return plots.sort((a, b) => b.clientWidth * b.clientHeight - a.clientWidth * a.clientHeight)[0] ?? null;
}

const extentCache = new WeakMap();
function traceExtent(trace) {
  const x = trace?.x;
  if (!x || typeof x.length !== "number" || x.length === 0) return null;
  if (extentCache.has(x)) return extentCache.get(x);
  let min = Infinity;
  let max = -Infinity;
  for (let index = 0; index < x.length; index += 1) {
    const value = Number(x[index]);
    if (!Number.isFinite(value)) continue;
    if (value < min) min = value;
    if (value > max) max = value;
  }
  const extent = min <= max ? [min, max] : null;
  extentCache.set(x, extent);
  return extent;
}

/** Union of the drawn traces' x extents on the main x axis. */
function drawnCoverage(gd) {
  const extents = (gd.data ?? [])
    .filter((trace) => trace.visible !== false && trace.visible !== "legendonly" && (trace.xaxis ?? "x") === "x")
    .map(traceExtent)
    .filter(Boolean)
    .sort((a, b) => a[0] - b[0]);
  const merged = [];
  for (const [low, high] of extents) {
    const last = merged[merged.length - 1];
    if (last && low <= last[1]) last[1] = Math.max(last[1], high);
    else merged.push([low, high]);
  }
  return merged;
}

function uncoveredFraction(view, coverage, extent) {
  const low = Math.max(view[0], extent[0]);
  const high = Math.min(view[1], extent[1]);
  if (!(high > low)) return 0;
  let covered = 0;
  for (const [a, b] of coverage) covered += Math.max(0, Math.min(b, high) - Math.max(a, low));
  return 1 - covered / (high - low);
}

function percentile(values, fraction) {
  if (values.length === 0) return null;
  const sorted = [...values].sort((a, b) => a - b);
  return sorted[Math.min(sorted.length - 1, Math.floor(fraction * sorted.length))];
}

const round = (value) => (value === null ? null : Math.round(value * 10) / 10);

export async function run({ zoomTo = null, durationMs = 2000, pxPerFrame = 6, travel = 0.6, settleMs = 6000, blankFraction = 0.01, afterMs = 3000 } = {}) {
  const gd = largestPlot();
  if (!gd) throw new Error("No plot on this page.");
  const range = () => gd._fullLayout.xaxis.range.map(Number);
  const extent = (() => {
    const coverage = drawnCoverage(gd);
    return coverage.length ? [coverage[0][0], coverage[coverage.length - 1][1]] : range();
  })();
  const drag = gd.querySelector(".nsewdrag");
  // Blank time while nothing moves: after a wheel zoom settles or a pan is released, the
  // detail that loads must never leave the view empty (review finding 1).
  const blankWhileStill = async (ms) => {
    let run = 0;
    let longest = 0;
    let last = await nextFrame();
    const until = last + ms;
    while (last < until) {
      const now = await nextFrame();
      const view = range();
      if (uncoveredFraction([Math.min(...view), Math.max(...view)], drawnCoverage(gd), extent) > blankFraction) {
        run += now - last;
        longest = Math.max(longest, run);
      } else {
        run = 0;
      }
      last = now;
    }
    return round(longest);
  };
  let blankAfterZoomMs = null;
  if (zoomTo) {
    // Wheel up over the plot's centre, as the user zooms: the card hears one completed
    // gesture and loads its detail (300 px of wheel is a factor of exp(-0.45)).
    const box = drag.getBoundingClientRect();
    const steps = Math.ceil(Math.log(1 / zoomTo) / 0.45);
    for (let index = 0; index < steps; index += 1) {
      drag.dispatchEvent(new WheelEvent("wheel", {
        bubbles: true, cancelable: true, composed: true, deltaY: -300, deltaMode: 0,
        clientX: box.left + box.width / 2, clientY: box.top + box.height / 2,
      }));
      await nextFrame();
    }
    blankAfterZoomMs = await blankWhileStill(settleMs);
  }
  const rect = drag.getBoundingClientRect();
  const x0 = rect.left + rect.width * 0.8;
  const y0 = rect.top + rect.height / 2;
  const pointer = (x, extra = {}) => ({
    bubbles: true, cancelable: true, composed: true, pointerId: 41, pointerType: "mouse",
    button: 0, buttons: 1, clientX: x, clientY: y0, shiftKey: true, ...extra,
  });
  const longTasks = [];
  const observer = typeof PerformanceObserver === "function" ? new PerformanceObserver((list) => {
    for (const entry of list.getEntries()) longTasks.push(entry);
  }) : null;
  observer?.observe({ type: "longtask" });
  const runStart = performance.now();
  drag.dispatchEvent(new PointerEvent("pointerdown", pointer(x0)));
  const intervals = [];
  let blankRun = 0;
  let blankLongest = 0;
  let blankTotal = 0;
  let figureSwaps = 0;
  const swapFrames = [];
  let lastData = gd.data;
  const points = () => (gd.data ?? []).reduce((sum, trace) => sum + (trace.x?.length ?? 0), 0);
  const pointsAtStart = points();
  let last = await nextFrame();
  const start = last;
  let step = 0;
  while (last - start < durationMs) {
    step += 1;
    // Pan right to left and back, so the view stays inside the test.
    const reach = rect.width * travel;
    const phase = (step * pxPerFrame) % (2 * reach);
    const offset = phase < reach ? phase : 2 * reach - phase;
    gd.dispatchEvent(new PointerEvent("pointermove", pointer(x0 - offset)));
    const now = await nextFrame();
    const interval = now - last;
    intervals.push(interval);
    last = now;
    if (gd.data !== lastData) {
      figureSwaps += 1;
      lastData = gd.data;
      swapFrames.push(interval);
    }
    const view = range();
    const blank = uncoveredFraction([Math.min(...view), Math.max(...view)], drawnCoverage(gd), extent) > blankFraction;
    if (blank) {
      blankRun += interval;
      blankTotal += interval;
      blankLongest = Math.max(blankLongest, blankRun);
    } else {
      blankRun = 0;
    }
  }
  gd.dispatchEvent(new PointerEvent("pointerup", pointer(x0, { buttons: 0 })));
  const runEnd = performance.now();
  observer?.disconnect();
  const blankAfterReleaseMs = await blankWhileStill(afterMs);
  // Detail responses that arrived during the pan (relative ms), to line up with long tasks.
  const arrivals = performance.getEntriesByType("resource")
    .filter((entry) => /time-capacity\/refine/.test(entry.name) && entry.responseEnd >= runStart && entry.responseEnd <= runEnd)
    .map((entry) => [round(entry.responseEnd - runStart), Math.round(entry.encodedBodySize / 1024)]);
  return {
    frames: intervals.length,
    medianMs: round(percentile(intervals, 0.5)),
    p95Ms: round(percentile(intervals, 0.95)),
    maxMs: round(Math.max(...intervals)),
    blankLongestMs: round(blankLongest),
    blankTotalMs: round(blankTotal),
    // Longest blank stretch while still: after the wheel zoom settled, and after release.
    blankAfterZoomMs,
    blankAfterReleaseMs,
    figureSwaps,
    // Frames in which a new figure (detail arriving, or the overview shown) was drawn.
    swapFramesMs: swapFrames.map(round),
    // Main-thread tasks over 50 ms during the pan: [start, duration], relative ms.
    longTasks: longTasks.filter((entry) => entry.startTime <= runEnd).map((entry) => [round(entry.startTime - runStart), round(entry.duration)]),
    // Detail responses that landed during the pan: [arrival, KiB on the wire].
    responses: arrivals,
    traces: gd.data.length,
    pointsAtStart,
    pointsAtEnd: points(),
  };
}
