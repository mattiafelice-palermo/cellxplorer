/**
 * Spec 122: a plot's first appearance fades in and its series appear one after another.
 *
 * Only a newly mounted plot surface in the analysis family cards uses this. It never runs for
 * refreshes, navigation, zoom, refinement, thumbnails, exports or previews, and never with reduced
 * motion. Nothing here changes data, layout or the figure: the surface fades with the Web Animations
 * API, SVG traces fade the same way, and WebGL lines are faded by redrawing the already-built Plotly
 * scene with per-line opacity. If any part is unavailable the entrance falls back to the surface
 * fade, and anything unexpected ends it at full opacity at once.
 */

export const PLOT_ENTRANCE_SURFACE_MS = 160;
// Owner feedback (2026-12-02): 18 ms apart was not perceptible. Fast, but visibly one after another.
export const PLOT_ENTRANCE_SERIES_FADE_MS = 180;
export const PLOT_ENTRANCE_MAX_STAGGER_MS = 60;
/** The last series starts fading no later than this, whatever the series count. */
export const PLOT_ENTRANCE_MAX_SPREAD_MS = 360;
/** Whatever happens, every line is whole this long after the entrance began. */
export const PLOT_ENTRANCE_MAX_MS = 1000;
/** A plot whose first draw does not arrive in time is shown at full opacity. */
export const PLOT_ENTRANCE_SAFETY_MS = 1500;
/** A frame this late means the main thread was busy: the series fade pauses for that time. */
export const PLOT_ENTRANCE_STALL_MS = 100;
/**
 * Opacity of a hidden surface: invisible, but not 0. At 0 the browser skips painting the plot, so
 * its whole first paint (measured at 140-160 ms) landed on the fade's first frame and swallowed it.
 */
export const PLOT_ENTRANCE_HIDDEN_OPACITY = "0.01";

/** Delay before each series (in reveal order) starts to fade in. */
export function plotEntranceStagger(count: number): number {
  if (!Number.isFinite(count) || count <= 1) return 0;
  return Math.min(PLOT_ENTRANCE_MAX_STAGGER_MS, PLOT_ENTRANCE_MAX_SPREAD_MS / (count - 1));
}

/** Opacity factor (0-1) of the series at reveal position `position` after `elapsedMs`. */
export function plotEntranceSeriesFactor(elapsedMs: number, position: number, stagger: number): number {
  const t = (elapsedMs - position * stagger) / PLOT_ENTRANCE_SERIES_FADE_MS;
  if (!(t > 0)) return 0;
  if (t >= 1) return 1;
  return 1 - (1 - t) ** 2; // ease-out
}

/** Total entrance length for `count` series. Never above the surface fade plus the spread. */
export function plotEntranceDuration(count: number): number {
  return Math.max(PLOT_ENTRANCE_SURFACE_MS,
    Math.max(0, count - 1) * plotEntranceStagger(count) + PLOT_ENTRANCE_SERIES_FADE_MS);
}

/** Reveal order: legend rank first, then trace order. Missing ranks keep their trace position. */
export function plotEntranceOrder(ranks: readonly (number | null | undefined)[]): number[] {
  return ranks
    .map((rank, index) => ({ index, rank: Number.isFinite(rank) ? Number(rank) : Number.POSITIVE_INFINITY }))
    .sort((a, b) => a.rank - b.rank || a.index - b.index)
    .map(({ index }) => index);
}

export function prefersReducedMotion(): boolean {
  try {
    return window.matchMedia?.("(prefers-reduced-motion: reduce)").matches ?? false;
  } catch {
    return false;
  }
}

export interface PlotEntrance {
  /** End now at full opacity. Safe to call repeatedly. */
  cancel(): void;
  readonly done: Promise<void>;
}

type GlScene = {
  line2d?: { update(options: unknown[]): void } | null;
  scatter2d?: { update(options: unknown[]): void } | null;
  fill2d?: unknown;
  error2d?: unknown;
  lineOptions?: Array<{ opacity?: number } | null>;
  markerOptions?: Array<{ opacity?: number } | null>;
  draw(): void;
};

type GraphDiv = HTMLElement & {
  _fullLayout?: { _plots?: Record<string, { _scene?: GlScene | null }> };
  calcdata?: Array<Array<{ trace?: { type?: string; legendrank?: number; xaxis?: string; yaxis?: string }; t?: { index?: number } }>>;
};

type SceneSeries = { scene: GlScene; index: number; rank: number | undefined };

/**
 * The WebGL lines and markers each scene draws, with the opacity Plotly was asked for. `null` when
 * the scene does not have the shape this module knows, so the caller keeps the surface fade only.
 */
function glSeries(graph: GraphDiv): SceneSeries[] | null {
  const plots = graph._fullLayout?._plots;
  const calcdata = graph.calcdata;
  if (!plots || !Array.isArray(calcdata)) return null;
  const scenes = new Set<GlScene>();
  for (const subplot of Object.values(plots)) if (subplot?._scene) scenes.add(subplot._scene);
  if (!scenes.size) return [];
  const series: SceneSeries[] = [];
  for (const scene of scenes) {
    if (typeof scene.draw !== "function" || scene.fill2d || scene.error2d) return null;
    const lines = scene.lineOptions ?? [];
    const markers = scene.markerOptions ?? [];
    if ((lines.some(Boolean) && typeof scene.line2d?.update !== "function") ||
        (markers.some(Boolean) && typeof scene.scatter2d?.update !== "function")) return null;
    const subplotKey = Object.entries(plots).find(([, subplot]) => subplot?._scene === scene)?.[0] ?? "xy";
    for (const entry of calcdata) {
      const first = entry?.[0];
      const trace = first?.trace;
      const index = first?.t?.index;
      if (trace?.type !== "scattergl" || typeof index !== "number") continue;
      if (`${trace.xaxis ?? "x"}${trace.yaxis ?? "y"}` !== subplotKey) continue;
      if (lines[index] || markers[index]) series.push({ scene, index, rank: trace.legendrank });
    }
  }
  return series;
}

const baseOpacity = (option: { opacity?: number } | null | undefined) =>
  Number.isFinite(option?.opacity) ? Number(option!.opacity) : 1;

/**
 * Draw each scene with its lines and markers at `factor` times the opacity Plotly asked for. The
 * requested opacity is read afresh every time, so a figure Plotly replaced meanwhile is never given
 * stale values.
 */
function applyGlFactors(series: SceneSeries[], factors: number[]) {
  const scenes = new Map<GlScene, { lines: unknown[]; markers: unknown[] }>();
  series.forEach((item, position) => {
    let options = scenes.get(item.scene);
    if (!options) {
      options = {
        lines: (item.scene.lineOptions ?? []).map(() => null),
        markers: (item.scene.markerOptions ?? []).map(() => null),
      };
      scenes.set(item.scene, options);
    }
    const factor = factors[position];
    const line = item.scene.lineOptions?.[item.index];
    const marker = item.scene.markerOptions?.[item.index];
    if (line) options.lines[item.index] = { opacity: baseOpacity(line) * factor };
    if (marker) options.markers[item.index] = { opacity: baseOpacity(marker) * factor };
  });
  for (const [scene, options] of scenes) {
    if (options.lines.some(Boolean)) scene.line2d!.update(options.lines);
    if (options.markers.some(Boolean)) scene.scatter2d!.update(options.markers);
    scene.draw();
  }
}

/**
 * Start the entrance on a graph Plotly has drawn. It begins at once, so a caller that starts it in
 * the first frame the plot is drawn never shows the plot later than without it. Waiting for a quiet
 * page, or for Plotly's initialized event, was measured to hold a drawn plot back by up to a second,
 * because the editor is busy right after a plot opens. This reveals the surface whatever happens.
 */
export function startPlotEntrance(graph: HTMLElement, reducedMotion = prefersReducedMotion()): PlotEntrance {
  let finished = false;
  let frame = 0;
  const animations: Animation[] = [];
  let restoreGl: (() => void) | null = null;
  let resolveDone!: () => void;
  const done = new Promise<void>((resolve) => { resolveDone = resolve; });
  const finish = () => {
    if (finished) return;
    finished = true;
    graph.removeEventListener("pointerdown", finish, true);
    graph.removeEventListener("wheel", finish, true);
    if (frame) cancelAnimationFrame(frame);
    for (const animation of animations) {
      try { animation.cancel(); } catch { /* already gone */ }
    }
    try { restoreGl?.(); } catch { /* the scene was replaced or purged */ }
    graph.style.opacity = "";
    resolveDone();
  };
  if (reducedMotion || typeof graph.animate !== "function") {
    finish();
    return { cancel: finish, done };
  }
  // Any interaction ends the entrance at once; the plot is never waiting on it.
  graph.addEventListener("pointerdown", finish, true);
  graph.addEventListener("wheel", finish, true);
  graph.style.opacity = PLOT_ENTRANCE_HIDDEN_OPACITY;
  try {
    graph.style.opacity = "";
    animations.push(graph.animate([{ opacity: Number(PLOT_ENTRANCE_HIDDEN_OPACITY) }, { opacity: 1 }],
      { duration: PLOT_ENTRANCE_SURFACE_MS, easing: "ease-out" }));

    const gd = graph as GraphDiv;
    const gl = glSeries(gd) ?? [];
    const svg = Array.from(graph.querySelectorAll<SVGGElement>(".scatterlayer .trace"))
      .filter((element) => typeof element.animate === "function");
    const count = gl.length + svg.length;
    const stagger = plotEntranceStagger(count);
    // One reveal order across both kinds: WebGL series by legend rank, then SVG traces.
    const glOrder = plotEntranceOrder(gl.map((item) => item.rank));
    svg.forEach((element, position) => {
      animations.push(element.animate([{ opacity: 0 }, { opacity: 1 }], {
        duration: PLOT_ENTRANCE_SERIES_FADE_MS, delay: (gl.length + position) * stagger,
        easing: "ease-out", fill: "backwards",
      }));
    });
    if (gl.length) {
      const ordered = glOrder.map((index) => gl[index]);
      restoreGl = () => applyGlFactors(ordered, ordered.map(() => 1));
      const wallStart = performance.now();
      let started = wallStart;
      let previousFrame = wallStart;
      const step = () => {
        frame = 0;
        if (finished) return;
        const now = performance.now();
        // Measured: the editor is busy for hundreds of milliseconds right after a plot opens. A late
        // frame pauses the sequence instead of skipping it, so the series still appear one after
        // another once the page paints again. The cap keeps lines from waiting long.
        if (now - wallStart > PLOT_ENTRANCE_MAX_MS) {
          finish();
          return;
        }
        if (now - previousFrame > PLOT_ENTRANCE_STALL_MS) started += now - previousFrame - 16;
        previousFrame = now;
        const elapsed = now - started;
        const factors = ordered.map((_, position) => plotEntranceSeriesFactor(elapsed, position, stagger));
        try {
          applyGlFactors(ordered, factors);
        } catch {
          finish();
          return;
        }
        if (factors.every((factor) => factor >= 1) && elapsed >= PLOT_ENTRANCE_SURFACE_MS) {
          restoreGl = null;
          finish();
          return;
        }
        frame = requestAnimationFrame(step);
      };
      // Not synchronously: until the next frame the lines stay whole under a surface that is still
      // nearly transparent, so a long task right after the first draw cannot hide them.
      frame = requestAnimationFrame(step);
    }
    if (!gl.length) void Promise.all(animations.map((animation) => animation.finished)).then(finish, finish);
    // Belt and braces: whatever happens, the entrance ends with every line whole.
    window.setTimeout(finish, PLOT_ENTRANCE_MAX_MS + 100);
  } catch {
    finish();
  }
  return { cancel: finish, done };
}

/**
 * Hide a surface until its first draw. `reveal` shows it now; `release` hands it to an entrance,
 * which then owns the opacity. Both stop the safety timer and are safe to call more than once.
 */
export function hidePlotSurface(element: HTMLElement): { reveal(): void; release(): void } {
  const previous = element.style.opacity;
  element.style.opacity = PLOT_ENTRANCE_HIDDEN_OPACITY;
  const timer = window.setTimeout(() => reveal(), PLOT_ENTRANCE_SAFETY_MS);
  let revealed = false;
  function reveal() {
    if (revealed) return;
    revealed = true;
    window.clearTimeout(timer);
    element.style.opacity = previous;
  }
  function release() {
    if (revealed) return;
    revealed = true;
    window.clearTimeout(timer);
  }
  return { reveal, release };
}

/** Longest that background work waits for plot entrances before running anyway. */
export const PLOT_ENTRANCE_SETTLE_LIMIT_MS = 2000;
let openingPlots = 0;
let settleWaiters: Array<() => void> = [];

/**
 * Mark a plot as opening until the returned function is called (safe to call more than once).
 * Spec 122: heavy background work such as building thumbnails waits for this, so it never takes
 * the frames a newly opened plot needs to appear and fade in.
 */
export function holdPlotOpening(): () => void {
  openingPlots++;
  let released = false;
  return () => {
    if (released) return;
    released = true;
    openingPlots = Math.max(0, openingPlots - 1);
    if (openingPlots === 0) {
      const waiters = settleWaiters;
      settleWaiters = [];
      waiters.forEach((resolve) => resolve());
    }
  };
}

/** Resolves when no plot is opening, or after `PLOT_ENTRANCE_SETTLE_LIMIT_MS` at the latest. */
export function whenPlotOpeningsSettle(): Promise<void> {
  if (openingPlots === 0) return Promise.resolve();
  return new Promise((resolve) => {
    let done = false;
    const finish = () => {
      if (done) return;
      done = true;
      resolve();
    };
    settleWaiters.push(finish);
    window.setTimeout(finish, PLOT_ENTRANCE_SETTLE_LIMIT_MS);
  });
}
