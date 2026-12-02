/**
 * Spec 122: a plot's first appearance fades in.
 *
 * Only a newly mounted plot surface in the analysis family cards uses this. It never runs for
 * refreshes, navigation, zoom, refinement, thumbnails, exports or previews, and never with reduced
 * motion. Nothing here changes data, layout or the figure: the surface fades with the Web Animations
 * API, and anything unexpected ends it at full opacity at once. A per-series fade was tried and
 * removed (owner decision, 2026-12-02): it was not visible enough to be worth its complexity.
 */

export const PLOT_ENTRANCE_SURFACE_MS = 160;
/** A plot whose first draw does not arrive in time is shown at full opacity. */
export const PLOT_ENTRANCE_SAFETY_MS = 1500;
/**
 * Opacity of a hidden surface: invisible, but not 0. At 0 the browser skips painting the plot, so
 * its whole first paint (measured at 140-160 ms) landed on the fade's first frame and swallowed it.
 */
export const PLOT_ENTRANCE_HIDDEN_OPACITY = "0.01";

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

/**
 * Start the entrance on a graph Plotly has drawn. It begins at once, so a caller that starts it in
 * the first frame the plot is drawn never shows the plot later than without it. Waiting for a quiet
 * page, or for Plotly's initialized event, was measured to hold a drawn plot back by up to a second,
 * because the editor is busy right after a plot opens. This reveals the surface whatever happens.
 */
export function startPlotEntrance(graph: HTMLElement, reducedMotion = prefersReducedMotion()): PlotEntrance {
  let finished = false;
  let animation: Animation | null = null;
  let resolveDone!: () => void;
  const done = new Promise<void>((resolve) => { resolveDone = resolve; });
  const finish = () => {
    if (finished) return;
    finished = true;
    graph.removeEventListener("pointerdown", finish, true);
    graph.removeEventListener("wheel", finish, true);
    try { animation?.cancel(); } catch { /* already gone */ }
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
  try {
    graph.style.opacity = "";
    animation = graph.animate([{ opacity: Number(PLOT_ENTRANCE_HIDDEN_OPACITY) }, { opacity: 1 }],
      { duration: PLOT_ENTRANCE_SURFACE_MS, easing: "ease-out" });
    void animation.finished.then(finish, finish);
    // Belt and braces: whatever happens, the entrance ends at full opacity.
    window.setTimeout(finish, PLOT_ENTRANCE_SURFACE_MS + 200);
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
