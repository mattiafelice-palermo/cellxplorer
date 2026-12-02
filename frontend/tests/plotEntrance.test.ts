import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

import {
  PLOT_ENTRANCE_MAX_SPREAD_MS,
  PLOT_ENTRANCE_HIDDEN_OPACITY,
  PLOT_ENTRANCE_SAFETY_MS,
  PLOT_ENTRANCE_SERIES_FADE_MS,
  PLOT_ENTRANCE_SURFACE_MS,
  hidePlotSurface,
  holdPlotOpening,
  whenPlotOpeningsSettle,
  PLOT_ENTRANCE_SETTLE_LIMIT_MS,
  plotEntranceDuration,
  plotEntranceOrder,
  plotEntranceSeriesFactor,
  plotEntranceStagger,
  startPlotEntrance,
} from "../src/features/analyses/editor/plotting/plotEntrance.ts";

test("series start 60 ms apart, and a long legend is compressed to finish within 0.55 s", () => {
  assert.equal(plotEntranceStagger(1), 0);
  assert.equal(plotEntranceStagger(3), 60);
  assert.equal(plotEntranceStagger(7), 60);
  assert.ok(plotEntranceStagger(14) < 30, "14 series share the same 360 ms spread");
  for (const count of [1, 3, 14, 60, 500]) {
    const spread = (count - 1) * plotEntranceStagger(count);
    assert.ok(spread <= PLOT_ENTRANCE_MAX_SPREAD_MS + 1e-9, `${count}: ${spread}`);
    assert.ok(plotEntranceDuration(count) <= 550, `${count}: ${plotEntranceDuration(count)}`);
  }
  assert.equal(plotEntranceDuration(1), Math.max(PLOT_ENTRANCE_SURFACE_MS, PLOT_ENTRANCE_SERIES_FADE_MS));
});

test("each series fades from 0 to 1 after its own delay, and the order follows the legend", () => {
  assert.equal(plotEntranceSeriesFactor(0, 0, 60), 0);
  assert.equal(plotEntranceSeriesFactor(59, 1, 60), 0);
  assert.ok(plotEntranceSeriesFactor(60 + 90, 1, 60) > 0.5);
  assert.equal(plotEntranceSeriesFactor(60 + PLOT_ENTRANCE_SERIES_FADE_MS, 1, 60), 1);
  for (let t = 0; t < 700; t += 7) {
    const value = plotEntranceSeriesFactor(t, 2, 60);
    assert.ok(value >= 0 && value <= 1);
    assert.ok(plotEntranceSeriesFactor(t + 7, 2, 60) >= value, "never fades back out");
  }
  assert.deepEqual(plotEntranceOrder([2, undefined, 0, 1]), [2, 3, 0, 1]);
  assert.deepEqual(plotEntranceOrder([undefined, undefined]), [0, 1]);
});

type Listener = () => void;
function fakeEnvironment() {
  let now = 0;
  let frames: Array<(time: number) => void> = [];
  const timers: Array<{ at: number; fn: () => void; cleared: boolean }> = [];
  const g = globalThis as Record<string, unknown>;
  const saved = { raf: g.requestAnimationFrame, caf: g.cancelAnimationFrame, window: g.window, performance: g.performance };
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
    g.requestAnimationFrame = saved.raf; g.cancelAnimationFrame = saved.caf; g.window = saved.window;
    Object.defineProperty(g, "performance", { value: saved.performance, configurable: true, writable: true });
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

function fakeGraph(options: { lineOpacity?: number[]; svgTraces?: number; brokenScene?: boolean } = {}) {
  const lineOpacity = options.lineOpacity ?? [1, 0.5, 1];
  const updates: number[][] = [];
  let draws = 0;
  const animations: Array<{ keyframes: unknown; options: { delay?: number }; cancelled: boolean }> = [];
  const animate = (keyframes: unknown, opts: { delay?: number }) => {
    const record = { keyframes, options: opts, cancelled: false };
    animations.push(record);
    return { cancel: () => { record.cancelled = true; }, finished: new Promise(() => {}) };
  };
  const scene = {
    lineOptions: lineOpacity.map((opacity) => ({ opacity })),
    markerOptions: lineOpacity.map(() => null),
    line2d: options.brokenScene ? undefined : {
      update: (next: Array<{ opacity: number } | null>) => updates.push(next.map((item) => item?.opacity ?? Number.NaN)),
    },
    draw: () => { draws++; },
  };
  const listeners: Record<string, Listener[]> = {};
  const svg = Array.from({ length: options.svgTraces ?? 0 }, () => ({ animate }));
  const graph = {
    style: { opacity: "0" },
    animate,
    addEventListener: (type: string, fn: Listener) => { (listeners[type] ??= []).push(fn); },
    removeEventListener: (type: string, fn: Listener) => { listeners[type] = (listeners[type] ?? []).filter((f) => f !== fn); },
    querySelectorAll: () => svg,
    _fullLayout: { _plots: { xy: { _scene: lineOpacity.length ? scene : null } } },
    calcdata: lineOpacity.map((_, index) => [{ trace: { type: "scattergl", legendrank: lineOpacity.length - index }, t: { index } }]),
  };
  const fire = (type: string) => (listeners[type] ?? []).slice().forEach((fn) => fn());
  return { graph: graph as unknown as HTMLElement, scene, updates, draws: () => draws, animations, fire, listeners };
}

test("WebGL lines fade in legend order and end at exactly the opacity Plotly asked for", () => {
  const env = fakeEnvironment();
  try {
    const fake = fakeGraph({ lineOpacity: [1, 0.5, 1] });
    startPlotEntrance(fake.graph, false);
    assert.equal(fake.graph.style.opacity, "", "begins at once: the surface itself is animated, never left hidden");
    assert.deepEqual(fake.animations[0].keyframes, [{ opacity: 0.01 }, { opacity: 1 }]);
    assert.equal(fake.updates.length, 0, "lines stay whole until the next frame");
    env.advance(16);
    // Legend ranks are 3, 2, 1: the last trace starts first.
    const first = fake.updates[0];
    assert.ok(first[2] > 0 && first[1] === 0 && first[0] === 0, `${first}`);
    env.advance(30);
    const early = fake.updates.at(-1)!;
    assert.ok(early[2] > early[1] && early[1] >= early[0], `ordered by legend: ${early}`);
    env.advance(800);
    assert.deepEqual(fake.updates.at(-1), [1, 0.5, 1], "restores each line's requested opacity");
    assert.equal(env.pendingFrames(), 0, "stops redrawing once done");
    assert.ok(fake.draws() > 5 && fake.draws() < 60, `${fake.draws()} redraws`);
    assert.deepEqual(fake.listeners.pointerdown, [], "listeners are removed");
  } finally {
    env.restore();
  }
});

test("interaction, a missing scene API or reduced motion end the entrance at full opacity", () => {
  const env = fakeEnvironment();
  try {
    const interrupted = fakeGraph();
    startPlotEntrance(interrupted.graph, false);
    env.advance(32);
    interrupted.scene.lineOptions[1].opacity = 0.25; // Plotly replaced the figure meanwhile.
    interrupted.fire("pointerdown");
    assert.deepEqual(interrupted.updates.at(-1), [1, 0.25, 1], "restores from what Plotly holds now");
    assert.ok(interrupted.animations.every((animation) => animation.cancelled));
    const drawsAfterCancel = interrupted.draws();
    env.advance(500);
    assert.equal(interrupted.draws(), drawsAfterCancel, "nothing runs after cancellation");

    // A late frame means a busy main thread: the sequence pauses for that time, then continues.
    const stalled = fakeGraph({ lineOpacity: [1, 0.5, 1] });
    startPlotEntrance(stalled.graph, false);
    env.advance(32);
    const before = stalled.updates.at(-1)!;
    assert.ok(before.some((value, index) => value < [1, 0.5, 1][index]), "fading");
    env.stall(300);
    env.advance(16);
    const after = stalled.updates.at(-1)!;
    assert.ok(after.some((value, index) => value < [1, 0.5, 1][index]), "still fading after the pause");
    assert.ok(after.every((value, index) => value >= before[index]), "and never fades back");
    env.advance(800);
    assert.deepEqual(stalled.updates.at(-1), [1, 0.5, 1]);
    assert.equal(env.pendingFrames(), 0);

    // However busy the page, every line is whole within PLOT_ENTRANCE_MAX_MS.
    const busy = fakeGraph({ lineOpacity: [1, 1, 1] });
    startPlotEntrance(busy.graph, false);
    for (let i = 0; i < 12; i++) { env.stall(150); env.advance(16); }
    assert.deepEqual(busy.updates.at(-1), [1, 1, 1]);
    assert.equal(env.pendingFrames(), 0);

    const broken = fakeGraph({ brokenScene: true, svgTraces: 2 });
    assert.doesNotThrow(() => startPlotEntrance(broken.graph, false));
    assert.equal(broken.updates.length, 0, "an unknown scene keeps only the surface fade");
    assert.equal(broken.animations.length, 3, "surface plus the two SVG traces");
    assert.deepEqual(broken.animations.slice(1).map((animation) => animation.options.delay), [0, 60]);

    const reduced = fakeGraph();
    reduced.graph.style.opacity = "0";
    startPlotEntrance(reduced.graph, true);
    assert.equal(reduced.graph.style.opacity, "");
    assert.equal(reduced.animations.length, 0);
    assert.equal(reduced.updates.length, 0);
  } finally {
    env.restore();
  }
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
