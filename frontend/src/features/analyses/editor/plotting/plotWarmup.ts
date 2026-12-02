/**
 * Spec 122: compile Plotly's WebGL shaders once, at low priority, before the first plot opens.
 *
 * Measured on the owner's laptop: the first WebGL plot of a session spends about 90 ms compiling
 * shaders and creating a context (about 250 ms on a first run, before the browser's on-disk shader
 * cache is filled). Later plots reuse the compiled shaders. Drawing one tiny line-and-marker plot off
 * screen while the app is idle moves that cost out of the first opening. Nothing is shown, nothing
 * is stored, and every failure is ignored: the first real plot then simply pays the cost as before.
 *
 * Review 1 (F3): the warm-up itself is one main-thread task (about 350 ms measured on an empty browser
 * profile), so it runs only when the browser reports idle time, never on a timeout, and it releases
 * its WebGL contexts at once instead of leaving them to garbage collection.
 */

let warmed = false;

export function plotWebGlWarmupNeeded(doc: Pick<Document, "hidden" | "querySelector">): boolean {
  // A WebGL plot already on screen has compiled the shaders.
  return !warmed && !doc.hidden && !doc.querySelector(".js-plotly-plot .gl-canvas");
}

export async function warmPlotlyWebGl(): Promise<void> {
  if (!plotWebGlWarmupNeeded(document)) return;
  warmed = true;
  const host = document.createElement("div");
  host.setAttribute("aria-hidden", "true");
  host.style.cssText = "position:fixed;left:-10000px;top:0;width:64px;height:64px;pointer-events:none;";
  document.body.appendChild(host);
  try {
    const { default: Plotly } = await import("plotly.js-dist-min");
    await Plotly.newPlot(host, [
      // Lines and markers: the two WebGL programs ordinary analysis plots use.
      { type: "scattergl", mode: "lines+markers", x: [0, 1, 2], y: [0, 1, 0] } as Plotly.Data,
    ], { width: 64, height: 64, margin: { l: 0, r: 0, t: 0, b: 0 }, showlegend: false }, {
      staticPlot: true, displayModeBar: false,
    });
    const canvases = Array.from(host.querySelectorAll("canvas"));
    Plotly.purge(host);
    for (const canvas of canvases) {
      try {
        (canvas.getContext("webgl") ?? canvas.getContext("webgl2"))?.getExtension("WEBGL_lose_context")?.loseContext();
      } catch {
        // Already released.
      }
    }
  } catch {
    // Best effort only.
  } finally {
    host.remove();
  }
}

/**
 * Run the warm-up a few seconds after startup, only once the browser reports idle time. Without
 * `requestIdleCallback` it does not run at all. Returns a canceller.
 */
export function scheduleWebGlWarmup(delayMs = 5000): () => void {
  let idle: number | null = null;
  const timer = window.setTimeout(() => {
    const run = () => { void warmPlotlyWebGl(); };
    if ("requestIdleCallback" in window) idle = window.requestIdleCallback(run);
  }, delayMs);
  return () => {
    window.clearTimeout(timer);
    if (idle !== null && "cancelIdleCallback" in window) window.cancelIdleCallback(idle);
  };
}
