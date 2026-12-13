import assert from "node:assert/strict";
import { readdirSync, readFileSync } from "node:fs";
import test from "node:test";

import {
  zoomBox,
  axisValueAt,
  createFrameScheduler,
  panGestureFor,
  panLockDirection,
  panRanges,
  rangesRelayout,
  settledRelayoutEvent,
  subplotAt,
  wheelAction,
  wheelTargetAxes,
  wheelZoomFactor,
  wheelZoomRanges,
  type NavigationSubplot,
} from "../src/features/analyses/editor/plotting/plotNavigation.ts";
import {
  timeCapacityMarginServes,
  timeCapacityMarginViewport,
  timeCapacityMarginViewportWidth,
  timeCapacityPanMarginDecision,
  timeCapacityPanMarginEligible,
} from "../src/features/analyses/editor/families/time-capacity/timeCapacityPanMargin.ts";
import { createZoomArmLatch } from "../src/features/analyses/editor/plotting/zoomArmLatch.ts";
import { createZoomMemory, gestureBounds, manualBounds } from "../src/features/analyses/editor/plotting/zoomMemory.ts";

// A 400 x 300 px plot area at (60, 20), with a right-hand y2 axis.
const subplot: NavigationSubplot = {
  id: "xy",
  x: [{ name: "xaxis", letter: "x", range: [0, 100], offset: 60, length: 400, side: "bottom" }],
  y: [
    { name: "yaxis", letter: "y", range: [0, 3], offset: 20, length: 300, side: "left" },
    { name: "yaxis2", letter: "y", range: [90, 100], offset: 20, length: 300, side: "right" },
  ],
};

test("which presses become the app's pan", () => {
  const press = { button: 0, shiftKey: false, altKey: false, ctrlKey: false, metaKey: false };
  assert.equal(panGestureFor({ ...press, dragmode: "zoom" }), null, "a plain drag in Zoom stays a box zoom");
  assert.equal(panGestureFor({ ...press, dragmode: "zoom", shiftKey: true }), "pan");
  assert.equal(panGestureFor({ ...press, dragmode: "pan" }), "pan");
  assert.equal(panGestureFor({ ...press, dragmode: "pan", shiftKey: true }), null, "Pan tool + Shift swaps to box zoom");
  assert.equal(panGestureFor({ ...press, dragmode: "zoom", altKey: true }), "pan-locked");
  assert.equal(panGestureFor({ ...press, dragmode: "pan", altKey: true }), "pan-locked");
  assert.equal(panGestureFor({ ...press, dragmode: "zoom", shiftKey: true, ctrlKey: true }), null, "Ctrl is Cycles point selection");
  assert.equal(panGestureFor({ ...press, dragmode: "zoom", shiftKey: true, button: 2 }), null);
});

test("Alt + drag locks to the direction of the first movement", () => {
  assert.equal(panLockDirection(2, 1), null, "too small to tell");
  assert.equal(panLockDirection(10, 3), "x");
  assert.equal(panLockDirection(-2, -9), "y");
  const start = { xaxis: [0, 100] as [number, number], yaxis: [0, 3] as [number, number], yaxis2: [90, 100] as [number, number] };
  const locked = panRanges(subplot, start, 40, 30, "x");
  assert.deepEqual(locked, { xaxis: [-10, 90] }, "y does not move when locked to x");
  const lockedY = panRanges(subplot, start, 40, 30, "y");
  assert.deepEqual(Object.keys(lockedY).sort(), ["yaxis", "yaxis2"]);
});

test("a pan moves every axis of the plot with the pointer", () => {
  const start = { xaxis: [0, 100] as [number, number], yaxis: [0, 3] as [number, number], yaxis2: [90, 100] as [number, number] };
  const moved = panRanges(subplot, start, 40, 30);
  assert.deepEqual(moved.xaxis, [-10, 90], "dragging right shows earlier x");
  assert.deepEqual(moved.yaxis.map((v) => Math.round(v * 1000) / 1000), [0.3, 3.3], "dragging down shows higher y");
  assert.deepEqual(moved.yaxis2, [91, 101], "the right axis moves with it");
  // Frames are computed from the start of the drag, so they never accumulate rounding.
  assert.deepEqual(panRanges(subplot, start, 0, 0).xaxis, [0, 100]);
});

test("the wheel target: plot area, x tick labels, the left or right y axis", () => {
  const names = (px: number, py: number) => wheelTargetAxes(subplot, px, py).map((axis) => axis.name);
  assert.deepEqual(names(200, 100), ["xaxis", "yaxis", "yaxis2"], "plot area: x and both y axes");
  assert.deepEqual(names(200, 340), ["xaxis"], "below the plot: x only");
  assert.deepEqual(names(30, 100), ["yaxis"], "left of the plot: the left y axis only");
  assert.deepEqual(names(490, 100), ["yaxis2"], "right of the plot: the right y axis only");
  assert.deepEqual(names(200, 450), [], "far below (a legend): nothing");
  assert.equal(subplotAt([subplot], 200, 100)?.id, "xy");
  assert.equal(subplotAt([subplot], 5, 5), null);
});

test("wheel zoom is centred on the pointer", () => {
  assert.ok(wheelZoomFactor(-100) < 1, "wheel up zooms in");
  assert.ok(wheelZoomFactor(100) > 1, "wheel down zooms out");
  assert.equal(wheelZoomFactor(3, 1), wheelZoomFactor(48), "lines count as 16 px");
  const x = subplot.x[0];
  assert.equal(axisValueAt(x, [0, 100], 160), 25);
  const ranges = wheelZoomRanges(subplot.x, { xaxis: [0, 100] }, 160, 100, 0.5);
  assert.deepEqual(ranges.xaxis, [12.5, 62.5], "the value under the pointer stays put");
  const y = wheelZoomRanges([subplot.y[0]], { yaxis: [0, 3] }, 200, 20, 0.5);
  assert.deepEqual(y.yaxis, [1.5, 3], "the top of a y axis is its high end");
});

test("plain wheel zooms the main plot; small plots leave it to the page and hint at Ctrl", () => {
  assert.equal(wheelAction("plain", false, true), "zoom");
  assert.equal(wheelAction("ctrl", false, true), "hint");
  assert.equal(wheelAction("ctrl", true, true), "zoom");
  assert.equal(wheelAction("plain", false, false), "page");
  assert.equal(wheelAction("ctrl", true, false), "block", "Ctrl + wheel never zooms the app page");
});

test("a finished gesture reports as Plotly's own zoom and is remembered as the user's", () => {
  const ranges = { xaxis: [2, 4] as [number, number], yaxis: [1, 3] as [number, number] };
  assert.deepEqual(rangesRelayout(ranges), {
    "xaxis.range": [2, 4], "xaxis.autorange": false, "yaxis.range": [1, 3], "yaxis.autorange": false,
  });
  const event = settledRelayoutEvent(ranges);
  assert.deepEqual(event, { "xaxis.range[0]": 2, "xaxis.range[1]": 4, "yaxis.range[0]": 1, "yaxis.range[1]": 3 });
  const memory = createZoomMemory(createZoomArmLatch(undefined));
  // The wheel has no press: the wrapper arms the latch just before it reports.
  memory.armOnPointerDown();
  assert.equal(memory.onRelayout(event, "plot", true), true);
  assert.deepEqual(memory.held("plot", true), { x: true, y: true });
});

test("frames are latest-wins: one in flight, overtaken targets dropped, never queued", async () => {
  const frames: Array<() => void> = [];
  const applied: number[] = [];
  let release: (() => void) | null = null;
  const scheduler = createFrameScheduler<number>({
    requestFrame: (callback) => frames.push(callback),
    apply: (target) => {
      applied.push(target);
      return new Promise<void>((resolve) => { release = resolve; });
    },
  });
  scheduler.push(1);
  scheduler.push(2);
  assert.equal(frames.length, 1, "one frame requested for both");
  frames.shift()!();
  assert.deepEqual(applied, [2], "only the newest target is drawn");
  scheduler.push(3);
  scheduler.push(4);
  assert.equal(frames.length, 0, "nothing scheduled while a redraw is in flight");
  release!();
  await new Promise((resolve) => setTimeout(resolve, 0));
  assert.equal(frames.length, 1);
  frames.shift()!();
  assert.deepEqual(applied, [2, 4], "3 was overtaken and dropped");
  const flushed = scheduler.flush();
  release!();
  await flushed;
  assert.deepEqual(scheduler.stats(), { applied: 2, dropped: 2 });
});

const continuous = (overrides: Record<string, unknown> = {}) => ({
  computation: {
    time_capacity: {
      view: "voltage_current", x_axis: "time", display_mode: "consecutive", time_reference: "test_start", ...overrides,
    },
  },
}) as never;

test("only Continuous time keeps a loaded margin (decision 5)", () => {
  assert.equal(timeCapacityPanMarginEligible(continuous()), true);
  assert.equal(timeCapacityPanMarginEligible(continuous({ time_reference: "selected_range" })), false, "Cycle-aligned");
  assert.equal(timeCapacityPanMarginEligible(continuous({ x_axis: "capacity_mah" })), false, "Consecutive capacity");
  assert.equal(timeCapacityPanMarginEligible(continuous({ display_mode: "overlap_reset" })), false, "overlap modes");
});

test("the margin is one view width per side, inside the test, at the view's detail", () => {
  assert.deepEqual(timeCapacityMarginViewport({ min: 100, max: 200 }, { min: 0, max: 1000 }), { min: 0, max: 300 });
  assert.deepEqual(timeCapacityMarginViewport({ min: 900, max: 980 }, { min: 0, max: 1000 }), { min: 820, max: 1000 });
  assert.equal(timeCapacityMarginViewportWidth(1600, { min: 100, max: 200 }, { min: 0, max: 300 }), 4800);
  assert.equal(timeCapacityMarginViewportWidth(1600, { min: 900, max: 980 }, { min: 820, max: 1000 }), 3600);
});

test("a pan within the margin needs nothing; near its edge it asks again, latest-wins; past it the overview shows", () => {
  const overview = { min: 0, max: 1000 };
  const shown = { min: 0, max: 300, viewSpan: 100 };
  assert.equal(timeCapacityMarginServes(shown, { min: 120, max: 220 }, overview), true);
  assert.deepEqual(timeCapacityPanMarginDecision({ min: 120, max: 220 }, shown, null, overview), { showOverview: false, refill: false });
  // Within half a view of the loaded edge: ask for more, keep showing the detail.
  assert.deepEqual(timeCapacityPanMarginDecision({ min: 180, max: 280 }, shown, null, overview), { showOverview: false, refill: true });
  // A request already on its way that will hold the view: wait for it.
  const pending = { min: 80, max: 380, viewSpan: 100 };
  assert.deepEqual(timeCapacityPanMarginDecision({ min: 180, max: 280 }, shown, pending, overview), { showOverview: false, refill: false });
  // Past the loaded detail: the overview, never a gap.
  assert.deepEqual(timeCapacityPanMarginDecision({ min: 260, max: 360 }, shown, null, overview), { showOverview: true, refill: true });
  // The start of the test has nothing more to load.
  assert.equal(timeCapacityMarginServes(shown, { min: 0, max: 100 }, overview), true);
  // Zooming far in needs denser detail; zooming out past it shows the overview.
  assert.equal(timeCapacityMarginServes(shown, { min: 120, max: 150 }, overview), false);
  assert.equal(timeCapacityPanMarginDecision({ min: 0, max: 600 }, shown, null, overview).showOverview, true);
  // Only the overview is shown: it holds every region, so nothing to do mid-gesture.
  assert.deepEqual(timeCapacityPanMarginDecision({ min: 0, max: 100 }, null, null, overview), { showOverview: false, refill: false });
});

test("every analysis plot card navigates with the plain wheel; previews only with Ctrl", () => {
  const root = new URL("../src/features/analyses/editor/families/", import.meta.url);
  const cards = readdirSync(root, { recursive: true }).map(String).filter((path) => path.endsWith("PlotCard.tsx"));
  for (const card of cards) {
    const source = readFileSync(new URL(card.replaceAll("\\", "/"), root), "utf8");
    if (!/<Plot\b/.test(source)) continue;
    assert.match(source, /navigation=\{(?:\{ \.\.\.)?ANALYSIS_PLOT_NAVIGATION/, card);
  }
  for (const preview of ["CellPreviewPlot.tsx", "CellQuickPlot.tsx", "ReplicatePreviewPanel.tsx", "FilePreviewModal.tsx"]) {
    const source = readFileSync(new URL(`../src/components/${preview}`, import.meta.url), "utf8");
    assert.match(source, /navigation=\{PREVIEW_PLOT_NAVIGATION\}/, preview);
  }
  const zoomMemoryCards = ["cycles/CyclePlotCard.tsx", "time-capacity/TimeCapacityPlotCard.tsx"];
  for (const card of zoomMemoryCards) {
    const source = readFileSync(new URL(card, root), "utf8");
    assert.match(source, /armUserZoom: zoom\.armOnPointerDown/, `${card}: wheel zooms are remembered too`);
  }
});

test("the Continuous margin keeps the overview's identity and never shows a partial refill", () => {
  const source = readFileSync(
    new URL("../src/features/analyses/editor/families/time-capacity/TimeCapacityPlotCard.tsx", import.meta.url),
    "utf8",
  );
  // viewport_width identifies the overview a refinement belongs to; only the budget widens.
  assert.match(source, /viewport_width: viewportWidth,\s*\.\.\.\(requestWidth !== viewportWidth \? \{ detail_width: requestWidth \} : \{\}\)/);
  assert.doesNotMatch(source, /viewport_width: requestWidth/);
  // A refill during a pan, and every margin-widened request, is one request shown only when
  // complete: chunks run in cycle order, so a widened range's first chunk is the off-screen
  // left margin and would blank the view (review finding 1).
  assert.match(source, /const chunks = reveal && cfg.x_axis !== "time" \? timeCapacityRefinementChunks\(cycleRange\) : \[cycleRange\];/);
  // Coverage is recorded with each accepted response; one request means only once complete.
  assert.match(source, /setRefinedResult\(streamed\);\s*refinementCoverageRef\.current = coverage;/);
  // A refill landing during a gesture is held and shown when the gesture settles.
  assert.match(source, /if \(!reveal && navigationGestureRef\.current && generation === refinementLifecycle\.generation\) \{\s*heldRefillRef\.current = /);
  assert.match(source, /timeCapacityViewportContains\(held\.coverage, viewport\)/);
  // Stacked plots and held figures wait for the end of the gesture.
  assert.match(source, /if \(!x \|\| !panMarginEligible \|\| cfg\.stacked \|\| heldFigure\) return;/);
});


test("CSS zoom between screen and the plot's own pixels", async () => {
  const { cssZoomScale } = await import("../src/features/analyses/editor/plotting/plotNavigation.ts");
  assert.equal(cssZoomScale(550, 500), 1.1);
  assert.equal(cssZoomScale(500, 0), 1, "an unmeasured element is not scaled");
});

test("a wheel changes only the axes under the pointer, so other axes stay automatic", () => {
  const source = readFileSync(
    new URL("../src/features/analyses/editor/plotting/plotNavigationRuntime.ts", import.meta.url),
    "utf8",
  );
  const wheel = source.slice(source.indexOf("const onWheel"), source.indexOf('graphDiv.addEventListener("pointerdown"'));
  // Review finding 2: the target used to start from every axis's current range, so a wheel over
  // the x tick labels relaid y with autorange off and zoom memory then held y.
  assert.doesNotMatch(wheel, /currentRanges\(/);
  assert.match(wheel, /const base = wheelTarget \?\? \{\};/);
  assert.match(wheel, /if \(Object\.keys\(next\)\.length === 0\) return;/);
});

// A stub Plotly graph: x 50–450 px, y 20–320 px, a right axis overlaid on the same plot.
function stubGraph() {
  const handlers = new Map<string, (event: unknown) => void>();
  const axis = (name: string, offset: number, length: number, side?: string) =>
    ({ _name: name, _id: name.replace("axis", ""), type: "linear", range: [0, 100], _offset: offset, _length: length, side });
  const graph = {
    isConnected: true,
    offsetWidth: 500,
    getBoundingClientRect: () => ({ left: 0, top: 0, width: 500, height: 400 }),
    addEventListener: (type: string, handler: (event: unknown) => void) => handlers.set(type, handler),
    removeEventListener: () => {},
    querySelector: () => null,
    _fullLayout: {
      _plots: {
        xy: {
          xaxis: axis("xaxis", 50, 400),
          yaxis: axis("yaxis", 20, 300, "left"),
          overlays: [{ yaxis: axis("yaxis2", 20, 300, "right") }],
        },
      },
    },
  };
  return { graph, wheel: (clientX: number, clientY: number) => handlers.get("wheel")!({
    clientX, clientY, deltaY: -100, deltaMode: 0, ctrlKey: false, metaKey: false, target: null, preventDefault() {},
  }) };
}

function browserGlobals() {
  return ["window", "Element"].map((key) => [key, Object.getOwnPropertyDescriptor(globalThis, key)] as const);
}

async function settledWheel(clientX: number, clientY: number) {
  const { attachPlotNavigation } = await import("../src/features/analyses/editor/plotting/plotNavigationRuntime.ts");
  const { settledRelayoutEvent, WHEEL_SETTLE_MS } = await import("../src/features/analyses/editor/plotting/plotNavigation.ts");
  // Other test files in this Node process detect the browser via globalThis.window.
  const saved = browserGlobals();
  const { graph, wheel } = stubGraph();
  let settled: Record<string, unknown> | null = null;
  try {
    (globalThis as any).window ??= globalThis;
    (globalThis as any).Element ??= class {};
    const detach = attachPlotNavigation(graph as any, { wheel: "plain" }, {
      onGestureStart() {}, onAbandon() {},
      onSettle: (ranges) => { settled = settledRelayoutEvent(ranges); },
    }, { relayout: () => Promise.resolve(), requestFrame: (callback) => setTimeout(callback, 0) });
    try {
      wheel(clientX, clientY);
      await new Promise((resolve) => setTimeout(resolve, WHEEL_SETTLE_MS + 80));
    } finally {
      detach();
    }
  } finally {
    for (const [key, descriptor] of saved) {
      if (descriptor) Object.defineProperty(globalThis, key, descriptor);
      else Reflect.deleteProperty(globalThis, key);
    }
  }
  return Object.keys(settled ?? {}).map((key) => key.replace(/\.range\[\d\]$/, "")).filter((name, index, all) => all.indexOf(name) === index);
}

test("a wheel over the x tick labels settles x alone, so y stays automatic", async () => {
  const before = browserGlobals();
  assert.deepEqual(await settledWheel(250, 340), ["xaxis"]);
  assert.deepEqual(browserGlobals(), before);
});

test("a wheel over the right axis settles that axis alone", async () => {
  assert.deepEqual(await settledWheel(470, 150), ["yaxis2"]);
});

test("a wheel over the plot area settles every axis of the plot", async () => {
  assert.deepEqual((await settledWheel(250, 150)).sort(), ["xaxis", "yaxis", "yaxis2"]);
});

test("a pointer-armed event that moved only another axis closes the zoom latch", async () => {
  const { createZoomMemory } = await import("../src/features/analyses/editor/plotting/zoomMemory.ts");
  let armed = false;
  const latch = { arm: () => { armed = true; }, disarm: () => { armed = false; }, armed: () => armed, release() {} } as any;
  const memory = createZoomMemory(latch);
  memory.armOnPointerDown();
  assert.equal(memory.onRelayout({ "yaxis2.range[0]": 1, "yaxis2.range[1]": 2 }, "s", true), false);
  assert.equal(armed, false, "the latch closed");
  // A later programmatic relayout is not a user zoom.
  assert.equal(memory.onRelayout({ "xaxis.range[0]": 0, "xaxis.range[1]": 5 }, "s", true), false);
  assert.deepEqual(memory.held("s", true), { x: false, y: false });
});

test("a settle inside the margin of the request on its way does not restart it", () => {
  const source = readFileSync(
    new URL("../src/features/analyses/editor/families/time-capacity/TimeCapacityPlotCard.tsx", import.meta.url),
    "utf8",
  );
  assert.match(source, /timeCapacityMarginServes\(pendingCoverageRef\.current, viewport, overview\)/);
});

test("box zoom clamps to the starting panel and preserves narrow and reversed ranges", () => {
  const box = zoomBox(subplot, 160, 120, 100, 2)!;
  assert.deepEqual(box.ranges.xaxis, [25, 50]);
  assert.equal(box.height, 2);
  assert.ok(Math.abs(box.ranges.yaxis[0] - 1.98) < 1e-10);
  assert.ok(box.ranges.yaxis2[1] - box.ranges.yaxis2[0] < 0.07);
  assert.deepEqual(zoomBox(subplot, 260, 122, -100, -2), box);
  const reversed: NavigationSubplot = { ...subplot, x: [{ ...subplot.x[0], range: [2, -2] }] };
  const narrow = zoomBox(reversed, 160, 120, 2, 700)!;
  assert.deepEqual(narrow.ranges.xaxis, [1, 0.98]);
  assert.equal(narrow.ranges.yaxis[0], 0);
  assert.equal(narrow.height, 200);
  assert.equal(zoomBox(subplot, 160, 120, 0, 100), null);
  assert.equal(zoomBox(subplot, 160, 120, 100, 0), null);
});

test("Escape discards the whole drag, and a fresh press commits once without live frames", async () => {
  const { attachPlotNavigation } = await import("../src/features/analyses/editor/plotting/plotNavigationRuntime.ts");
  const saved = [...browserGlobals(), ["document", Object.getOwnPropertyDescriptor(globalThis, "document")] as const];
  const handlers = new Map<string, (event: any) => void>();
  const listeners = {
    addEventListener: (key: string, callback: (event: any) => void) => handlers.set(key, callback),
    removeEventListener: (key: string) => handlers.delete(key),
  };
  let preview = false, captures = 0, frames = 0, commits = 0, draws = 0;
  const graph = Object.assign(stubGraph().graph, listeners, {
    style: {}, closest: () => null, appendChild: () => { preview = true; },
    setPointerCapture: () => captures++, releasePointerCapture: () => captures--,
    getBoundingClientRect: () => ({ left: 10, top: 20, width: 625, height: 500 }),
  });
  class Target { closest() { return this; } }
  const fire = (key: string, x = 200, y = 100) => handlers.get(key)?.({
    key: "Escape", pointerId: 1, target: new Target(), button: 0,
    clientX: x * 1.25 + 10, clientY: y * 1.25 + 20, preventDefault() {}, stopImmediatePropagation() {},
  });
  try {
    Object.assign(globalThis, { Element: Target, window: listeners, document: {
      createElement: () => ({ style: {}, setAttribute() {}, remove() { preview = false; } }),
    } });
    let outcome: unknown;
    const detach = attachPlotNavigation(graph as any, { wheel: "plain" }, {
      onGestureStart() {}, onAbandon() {}, onFrame: () => frames++,
      onSettle: ranges => { commits++; outcome = ranges; },
    }, { requestFrame: cb => cb(), relayout: () => draws++ });
    for (const reason of ["keydown", "blur", "pointercancel", "lostpointercapture"]) {
      fire("pointerdown"); fire("pointermove", 300, 102);
      assert.equal(preview, true);
      fire(reason); fire("pointermove", 600, 500); fire("pointerup", 600, 500);
      assert.deepEqual([preview, captures, commits, frames, draws], [false, 0, 0, 0, 0]);
    }
    fire("pointerdown"); fire("pointermove", 300, 102); fire("pointerup", 300, 102);
    await new Promise(resolve => setImmediate(resolve));
    assert.deepEqual([preview, captures, commits, frames, draws], [false, 0, 1, 0, 1]);
    assert.deepEqual(outcome, { xaxis: [37.5, 62.5], yaxis: [100 * (1 - 82/300), 100 * (1 - 80/300)],
      yaxis2: [100 * (1 - 82/300), 100 * (1 - 80/300)] });
    fire("pointerdown"); fire("pointermove", 300, 102); detach();
    assert.deepEqual([preview, captures, handlers.size], [false, 0, 0]);
  } finally {
    for (const [key, descriptor] of saved) {
      if (descriptor) Object.defineProperty(globalThis, key, descriptor);
      else Reflect.deleteProperty(globalThis, key);
    }
  }
});

test("Cycles can restore both Y axes across a live update and forget the right zoom on reset", () => {
  const memory = createZoomMemory();
  memory.armOnPointerDown();
  memory.onRelayout({ "xaxis.range": [5, 20], "yaxis.range": [2, 4], "yaxis2.range": [96, 99] }, "ce", true, "right");
  const updated = memory.apply({ yaxis2: { side: "right" } }, "ce", true);
  assert.deepEqual(updated.yaxis2?.range, [96, 99]);
  memory.armOnPointerDown();
  memory.onRelayout({ "yaxis2.range[0]": 94, "yaxis2.range[1]": 98 }, "ce", true, "right");
  const right = memory.apply({ yaxis2: {} }, "ce", true);
  assert.deepEqual(right.yaxis2?.range, [94, 98]);
  assert.deepEqual(right.yaxis?.range, [2, 4]);
  memory.reset();
  assert.equal(memory.apply({ yaxis2: {} }, "ce", true).yaxis2?.autorange, true);
});

test("only zoomed numeric axes become manual, in data units, with one shared stacked X", () => {
  const axis = { mode: "auto" };
  const style = { x_axis: axis, y_axis: axis, y2_axis: axis } as any;
  const x = gestureBounds({ "xaxis2.range": [5, 15] }, {});
  const view = gestureBounds({ "yaxis2.range[0]": -1, "yaxis2.range[1]": 2, "yaxis3.range": [1, 4] }, x);
  const layout = { xaxis: {}, yaxis: {}, yaxis2: { type: "log" as const } };
  assert.deepEqual(manualBounds(view, style, layout), [
    { field: "x_axis", label: "X", min: 5, max: 15 },
    { field: "y2_axis", label: "Y2", min: 0.1, max: 100 },
  ]);
  assert.deepEqual(manualBounds(x, style, { xaxis: { type: "category" } }), []);
  assert.deepEqual(gestureBounds({ "xaxis.autorange": true, "yaxis.range": [4, NaN] }, x), {});
  style.x_axis = { mode: "manual", min: 5, max: 15 };
  assert.deepEqual(manualBounds(x, style, layout), []);
});
