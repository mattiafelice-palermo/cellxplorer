import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

import {
  PLOT_ENTRANCE_HIDDEN_OPACITY,
  PLOT_ENTRANCE_SAFETY_MS,
  PLOT_ENTRANCE_SETTLE_LIMIT_MS,
  PLOT_ENTRANCE_SURFACE_MS,
  hidePlotSurface,
  holdPlotOpening,
  startPlotEntrance,
  whenPlotOpeningsSettle,
} from "../src/features/analyses/editor/plotting/plotEntrance.ts";

type Listener = () => void;
function fakeEnvironment() {
  let now = 0;
  let frames: Array<(time: number) => void> = [];
  const timers: Array<{ at: number; fn: () => void; cleared: boolean }> = [];
  const g = globalThis as Record<string, unknown>;
  // Shards share globals. A window property set to undefined still passes "window" in globalThis.
  const saved = ["requestAnimationFrame", "cancelAnimationFrame", "window", "performance"]
    .map(key => [key, Object.getOwnPropertyDescriptor(g, key)] as const);
  g.requestAnimationFrame = (fn: (time: number) => void) => { frames.push(fn); return frames.length; };
  g.cancelAnimationFrame = () => { frames = []; };
  g.window = {
    setTimeout: (fn: () => void, ms: number) => { timers.push({ at: now + ms, fn, cleared: false }); return timers.length; },
    clearTimeout: (id: number) => { if (timers[id - 1]) timers[id - 1].cleared = true; },
    matchMedia: () => ({ matches: false }),
  };
  Object.defineProperty(g, "performance", { value: { now: () => now }, configurable: true, writable: true });
  const advance = (ms: number) => {
    const end = now + ms;
    while (now < end) {
      now = Math.min(end, now + 16);
      const run = frames; frames = [];
      for (const frame of run) frame(now);
      for (const timer of timers) if (!timer.cleared && timer.at <= now) { timer.cleared = true; timer.fn(); }
    }
  };
  const restore = () => {
    for (const [key, descriptor] of saved) {
      if (descriptor) Object.defineProperty(g, key, descriptor);
      else Reflect.deleteProperty(g, key);
    }
  };
  // The main thread is busy: time passes with no frame.
  const stall = (ms: number) => { now += ms; };
  // No frame is ever produced, but timers still run (a background tab).
  const advanceTimersOnly = (ms: number) => {
    now += ms;
    for (const timer of timers) if (!timer.cleared && timer.at <= now) { timer.cleared = true; timer.fn(); }
  };
  return { advance, stall, advanceTimersOnly, restore, pendingFrames: () => frames.length };
}

function fakeGraph() {
  const animations: Array<{ keyframes: unknown; options: { duration?: number }; cancelled: boolean; end(): void }> = [];
  const animate = (keyframes: unknown, opts: { duration?: number }) => {
    let end!: () => void;
    const finished = new Promise<void>((resolve) => { end = resolve; });
    const record = { keyframes, options: opts, cancelled: false, end };
    animations.push(record);
    return { cancel: () => { record.cancelled = true; }, finished };
  };
  const listeners: Record<string, Listener[]> = {};
  const graph = {
    style: { opacity: PLOT_ENTRANCE_HIDDEN_OPACITY },
    animate,
    addEventListener: (type: string, fn: Listener) => { (listeners[type] ??= []).push(fn); },
    removeEventListener: (type: string, fn: Listener) => { listeners[type] = (listeners[type] ?? []).filter((f) => f !== fn); },
  };
  const fire = (type: string) => (listeners[type] ?? []).slice().forEach((fn) => fn());
  return { graph: graph as unknown as HTMLElement, animations, fire, listeners };
}

test("the surface fades in once, from the hidden opacity, and ends at full opacity", async () => {
  const env = fakeEnvironment();
  try {
    const fake = fakeGraph();
    const entrance = startPlotEntrance(fake.graph, false);
    assert.equal(fake.graph.style.opacity, "", "begins at once: the surface itself is animated, never left hidden");
    assert.equal(fake.animations.length, 1, "one animation: the surface");
    assert.deepEqual(fake.animations[0].keyframes, [{ opacity: Number(PLOT_ENTRANCE_HIDDEN_OPACITY) }, { opacity: 1 }]);
    assert.equal(fake.animations[0].options.duration, PLOT_ENTRANCE_SURFACE_MS);
    let ended = false;
    void entrance.done.then(() => { ended = true; });
    fake.animations[0].end();
    await new Promise((resolve) => setImmediate(resolve));
    assert.equal(ended, true, "done when the fade finishes");
    assert.deepEqual(fake.listeners.pointerdown, [], "listeners are removed");
    assert.equal(fake.animations[0].cancelled, true, "the finished animation is released");

    // If the animation never reports its end, a timer still ends the entrance.
    const silent = fakeGraph();
    const stuck = startPlotEntrance(silent.graph, false);
    let stuckEnded = false;
    void stuck.done.then(() => { stuckEnded = true; });
    env.advance(PLOT_ENTRANCE_SURFACE_MS + 250);
    await new Promise((resolve) => setImmediate(resolve));
    assert.equal(stuckEnded, true);
    assert.equal(silent.graph.style.opacity, "");
  } finally {
    env.restore();
  }
});

test("interaction or reduced motion end the entrance at full opacity", () => {
  const env = fakeEnvironment();
  try {
    const interrupted = fakeGraph();
    startPlotEntrance(interrupted.graph, false);
    interrupted.fire("pointerdown");
    assert.equal(interrupted.animations[0].cancelled, true);
    assert.equal(interrupted.graph.style.opacity, "");
    assert.deepEqual(interrupted.listeners.wheel, []);

    const reduced = fakeGraph();
    startPlotEntrance(reduced.graph, true);
    assert.equal(reduced.graph.style.opacity, "");
    assert.equal(reduced.animations.length, 0);
  } finally {
    env.restore();
  }
});

test("the per-series fade is gone: the entrance touches neither the Plotly scene nor the traces", () => {
  const source = read("../src/features/analyses/editor/plotting/plotEntrance.ts");
  assert.doesNotMatch(source, /line2d|scatter2d|_scene|scatterlayer|requestAnimationFrame/);
});

test("a hidden surface is shown after the safety delay even if Plotly never draws", () => {
  const env = fakeEnvironment();
  try {
    const element = { style: { opacity: "" } } as unknown as HTMLElement;
    const hidden = hidePlotSurface(element);
    assert.equal(element.style.opacity, PLOT_ENTRANCE_HIDDEN_OPACITY);
    env.advance(PLOT_ENTRANCE_SAFETY_MS - 20);
    assert.equal(element.style.opacity, PLOT_ENTRANCE_HIDDEN_OPACITY);
    env.advance(40);
    assert.equal(element.style.opacity, "");
    hidden.reveal();
    assert.equal(element.style.opacity, "");

    const handed = { style: { opacity: "" } } as unknown as HTMLElement;
    const held = hidePlotSurface(handed);
    held.release();
    env.advance(PLOT_ENTRANCE_SAFETY_MS + 50);
    assert.equal(handed.style.opacity, PLOT_ENTRANCE_HIDDEN_OPACITY, "after release the entrance owns the opacity");
  } finally {
    env.restore();
  }
});

const read = (path: string) => readFileSync(new URL(path, import.meta.url), "utf8");

test("the wrapper hides only opted-in surfaces before paint and ends the entrance on any change", () => {
  const plot = read("../src/components/Plot.tsx");
  assert.match(plot, /const \[entranceOnMount\] = useState\(\(\) => Boolean\(entrance\) && !prefersReducedMotion\(\)\);/);
  assert.match(plot, /useLayoutEffect\(\(\) => \{\s*if \(!entranceOnMount\) return;[\s\S]{0,260}hiddenSurfaceRef\.current = hidePlotSurface\(surface\);/);
  assert.match(plot, /return \(\) => \{\s*if \(frame\) cancelAnimationFrame\(frame\);\s*endEntrance\(\);\s*\};/);
  assert.match(plot, /previous\.config !== referenceConfig\)\s*\) \{\s*\/\/ A new figure[^\n]*\n\s*endEntrance\(\);/);
  assert.match(plot, /const handlePlotPurged = [^\n]*\n\s*endEntrance\(\);/);
  assert.match(plot, /console\.error\("Plotly could not draw this figure\.", error\);\s*endEntrance\(\);/);
  assert.match(plot, /const beginEntrance = \(graph: HTMLElement\) => \{\s*if \(!hiddenSurfaceRef\.current\) return;[\s\S]{0,120}const entrance = startPlotEntrance\(graph\);\s*entranceRef\.current = entrance;\s*hiddenSurfaceRef\.current\.release\(\);/);
  // Started in the first frame Plotly has drawn into the surface, not on its late initialized event.
  assert.match(plot, /if \(\(surface as PlotlyGraphDiv\)\._fullLayout\) beginEntrance\(surface\);\s*else frame = requestAnimationFrame\(whenDrawn\);/);
  assert.match(plot, /installPlotlyCssZoomHoverCompensation\(graphDiv as HTMLElement\);\s*beginEntrance\(graphDiv as HTMLElement\);/);
});

test("only the six family cards' live plots use the entrance", () => {
  const cards = ["chargeability/ChargeabilityPlotCard", "cycles/CyclePlotCard", "dcir/DcirPlotCard",
    "rate-capability/RateCapabilityPlotCard", "steps/StepsPlotCard", "time-capacity/TimeCapacityPlotCard"];
  for (const card of cards) {
    const source = read(`../src/features/analyses/editor/families/${card}.tsx`);
    assert.equal((source.match(/<Plot\s+entrance\s/g) ?? []).length, 1, card);
  }
  for (const other of ["../src/features/analyses/editor/families/cycles/CyclePointInspector.tsx",
    "../src/features/analyses/editor/plotting/SeriesStyleModal.tsx",
    "../src/features/analyses/editor/plotting/ReferenceLinesEditor.tsx",
    "../src/features/analyses/editor/artifacts/SavedPlotPreviews.tsx",
    "../src/components/CellPreviewPlot.tsx", "../src/components/CellQuickPlot.tsx"]) {
    assert.doesNotMatch(read(other), /\bentrance\b/, other);
  }
});

test("background work waits while a plot opens, and never longer than the limit", async () => {
  const env = fakeEnvironment();
  try {
    let ran = false;
    await whenPlotOpeningsSettle();
    const release = holdPlotOpening();
    const second = holdPlotOpening();
    void whenPlotOpeningsSettle().then(() => { ran = true; });
    release();
    release();
    await Promise.resolve();
    assert.equal(ran, false, "one plot is still opening");
    second();
    await Promise.resolve();
    assert.equal(ran, true, "runs once every opening plot is on screen");

    let late = false;
    const stuck = holdPlotOpening();
    void whenPlotOpeningsSettle().then(() => { late = true; });
    env.advance(PLOT_ENTRANCE_SETTLE_LIMIT_MS - 50);
    await Promise.resolve();
    assert.equal(late, false);
    env.advance(100);
    await Promise.resolve();
    assert.equal(late, true, "a plot that never finishes opening cannot hold thumbnails back");
    stuck();
  } finally {
    env.restore();
  }
});

test("thumbnail work waits for opening plots before it starts", () => {
  const previews = read("../src/features/analyses/editor/artifacts/SavedPlotPreviews.tsx");
  assert.equal((previews.match(/await whenPlotOpeningsSettle\(\);\s*await afterPaint\(\);/g) ?? []).length, 2);
});
