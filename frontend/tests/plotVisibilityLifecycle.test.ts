import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { setImmediate } from "node:timers/promises";
import { runInNewContext } from "node:vm";
import test from "node:test";
import { build } from "rolldown";
import * as referenceLines from "../src/features/analyses/editor/plotting/plotReferenceLines.ts";
import * as liveCycleShades from "../src/features/analyses/editor/families/time-capacity/liveCycleShades.ts";
import { normalizePlotStyle } from "../src/features/analyses/editor/plotting/plotStyle.ts";

type Props = Record<string, any>;

// Keep imports external for the per-mount VM spies. Only compile the wrapper once.
const { output: [compiled] } = await build({
  input: fileURLToPath(new URL("../src/components/Plot.tsx", import.meta.url)),
  external: (_, importer) => Boolean(importer),
  write: false, output: { format: "cjs", exports: "named" },
});

/** Run the production wrapper with hooks and Plotly's actual update-event contract. */
function makePlotHarness() {
  // Spec 122: the entrance runtime has its own tests; here it is a spy, so the wrapper's wiring
  // (hide before paint, start on the first draw, end on any change) is what is exercised.
  const entrance = {
    hidden: [] as Props[], started: [] as unknown[], revealed: 0, released: 0, cancelled: 0,
    opening: 0, openingEnded: 0,
    reducedMotion: false,
  };
  const surface: Props = { style: { opacity: "" } };
  let frames: Array<() => void> = [];
  const slots: any[] = [];
  let cursor = 0;
  let dirty = false;
  let effects: Array<() => void> = [];
  let layoutEffects: Array<() => void> = [];
  let props: Props;
  let figureProps: Props;
  let shadeCss = "";
  const reports: unknown[][] = [];
  const calls = { restyle: 0, relayout: 0, externalUpdates: 0 };
  let beforeRestyle: (() => Promise<void>) | undefined;
  const graph = {
    _fullLayout: {},
    data: [] as Props[],
    layout: {} as Props,
    querySelectorAll: () => [],
  };

  const changed = (previous: unknown[] | undefined, next: unknown[] | undefined) =>
    !previous || !next || next.length !== previous.length ||
    next.some((value, index) => !Object.is(value, previous[index]));
  const effect = (queue: Array<() => void>, callback: () => void, dependencies?: unknown[]) => {
    const index = cursor++;
    if (changed(slots[index], dependencies)) queue.push(callback);
    slots[index] = dependencies;
  };
  const previous = { current: null as Props | null };
  const react = {
    createContext: () => previous,
    useContext: (context: typeof previous) => context,
    useId: () => ":r1:",
    useRef(value: unknown) {
      const index = cursor++;
      if (!(index in slots)) slots[index] = { current: value };
      return slots[index];
    },
    useState(value: unknown) {
      const index = cursor++;
      // Like React, a function is a lazy initialiser, called once.
      if (!(index in slots)) slots[index] = typeof value === "function" ? (value as () => unknown)() : value;
      return [slots[index], (next: any) => {
        const value = typeof next === "function" ? next(slots[index]) : next;
        if (!Object.is(value, slots[index])) dirty = true;
        slots[index] = value;
      }];
    },
    useMemo(callback: () => unknown, dependencies: unknown[]) {
      const index = cursor++;
      if (!slots[index] || changed(slots[index].dependencies, dependencies)) {
        slots[index] = { dependencies, value: callback() };
      }
      return slots[index].value;
    },
    useEffect: (callback: () => void, dependencies?: unknown[]) => effect(effects, callback, dependencies),
    useLayoutEffect: (callback: () => void, dependencies?: unknown[]) => effect(layoutEffects, callback, dependencies),
  };
  const emitUpdate = () => figureProps.onUpdate({ data: graph.data, layout: graph.layout }, graph);
  const plotly = {
    async restyle(_graph: unknown, update: Props, indices: number[]) {
      calls.restyle++;
      assert.ok(calls.restyle <= 8, "visibility entered a redraw feedback loop");
      await beforeRestyle?.();
      indices.forEach((index, offset) => {
        graph.data[index].opacity = update.opacity[offset];
        graph.data[index].showlegend = update.showlegend[offset];
      });
      // react-plotly.js calls onUpdate for both restyle and relayout events,
      // before each corresponding Plotly promise resolves.
      emitUpdate();
    },
    async relayout(_graph: unknown, _update: Props) {
      calls.relayout++;
      figureProps.onRelayout?.(_update);
      emitUpdate();
    },
  };
  const stubs: Record<string, unknown> = {
    "../features/analyses/editor/families/time-capacity/liveCycleShades": liveCycleShades,
    "../features/analyses/editor/plotting/plotReferenceLines": referenceLines,
    "../features/analyses/editor/plotting/LiveLegend": {
      useMeasuredLegend(_graph: unknown, _data: unknown, layout: Props, style: unknown) {
        assert.equal(style, undefined);
        return { layout };
      },
    },
    react,
    "react/jsx-runtime": {
      jsx: (_component: unknown, props: Props) => props,
      jsxs: (_fragment: unknown, props: Props) => {
        const [legend, style, plot] = props.children;
        assert.ok(!legend);
        shadeCss = style?.children ?? "";
        return plot;
      },
    },
    "plotly.js-dist-min": plotly,
    "react-plotly.js/factory": () => () => null,
    "./plotFactory": { resolvePlotlyFactory: (module: any) => typeof module === "function" ? module : module.default },
    "../features/analyses/editor/plotting/plotRuntime": {
      installPlotlyCssZoomHoverCompensation() {},
      disposePlotlyCssZoomHoverCompensation() {},
      plotlyGuiRelayout: () => Promise.resolve(),
    },
    // Spec 133 C: navigation attaches only when a surface asks for it (tested in plotNavigation.test.ts).
    "../features/analyses/editor/plotting/plotNavigation": { settledRelayoutEvent: () => ({}) },
    "../features/analyses/editor/plotting/plotNavigationRuntime": { attachPlotNavigation: () => () => undefined },
    // Spec 133 D: editing attaches only when a card asks for it (tested in plotEditTargets.test.ts).
    "../features/analyses/editor/plotting/plotEditRuntime": { attachPlotEditing: () => ({ detach() {}, refresh() {} }) },
    "../features/analyses/editor/plotting/plotEntrance": {
      prefersReducedMotion: () => entrance.reducedMotion,
      holdPlotOpening() {
        entrance.opening++;
        let ended = false;
        return () => { if (!ended) { ended = true; entrance.openingEnded++; } };
      },
      hidePlotSurface(element: Props) {
        entrance.hidden.push(element);
        element.style.opacity = "0";
        return {
          reveal() { entrance.revealed++; element.style.opacity = ""; },
          release() { entrance.released++; },
        };
      },
      startPlotEntrance(graphDiv: unknown) {
        entrance.started.push(graphDiv);
        // Like the real entrance, which owns the hidden surface: ending it always shows the plot.
        return { cancel() { entrance.cancelled++; surface.style.opacity = ""; }, done: Promise.resolve() };
      },
    },
    "../features/analyses/editor/policies/analysisVisibility": {
      disablePlotlyLegendVisibility: (layout: unknown) => layout,
      blockPlotlyLegendVisibility: () => false,
    },
  };
  const module = { exports: {} as { default?: (props: Props) => Props } };
  runInNewContext(compiled.code, {
    exports: module.exports,
    requestAnimationFrame: (callback: () => void) => frames.push(callback),
    cancelAnimationFrame: () => { frames = []; },
    document: {
      getElementsByClassName: (name: string) => (String(figureProps?.className ?? "").split(" ").includes(name) ? [surface] : []),
    },
    console: { error: (...values: unknown[]) => reports.push(values) },
    require(id: string) {
      assert.ok(id in stubs, `unexpected dependency ${id}`);
      return stubs[id];
    },
  });
  const Plot = module.exports.default!;

  function render() {
    cursor = 0;
    dirty = false;
    effects = [];
    layoutEffects = [];
    figureProps = Plot(props);
    layoutEffects.forEach((callback) => callback());
    effects.forEach((callback) => callback());
  }
  async function settle() {
    // Let the serial visibility queue and React's requested rerenders settle.
    // Bound iterations so the old implementation fails instead of hanging.
    for (let tick = 0; tick < 12; tick++) {
      if (dirty) render();
      await setImmediate();
    }
  }

  return {
    calls,
    graph,
    previous,
    entrance,
    surface,
    purge() { figureProps.onPurge({ data: graph.data, layout: graph.layout }, graph); },
    /** Run one animation frame. */
    frame() { const run = frames; frames = []; run.forEach((callback) => callback()); },
    async mount(visibility: boolean[], data = [{ type: "scatter", opacity: 0.6, showlegend: true }, { type: "scatter" }], extra: Props = {}) {
      props = {
        data,
        layout: {},
        config: {},
        traceVisibility: visibility,
        traceVisibilityLayoutUpdate: { "xaxis.range": [0, 2] },
        traceVisibilityLayoutKey: JSON.stringify(visibility),
        onUpdate: () => calls.externalUpdates++,
        ...extra,
      };
      graph.data = data;
      graph.layout = props.layout;
      render();
      figureProps.onInitialized({ data, layout: graph.layout }, graph);
      await settle();
    },
    mountWithoutInitializing(visibility: boolean[], extra: Props = {}) {
      const data = [{ type: "scatter" }, { type: "scatter" }];
      props = { data, layout: {}, config: {}, traceVisibility: visibility, ...extra };
      graph.data = data;
      graph.layout = props.layout;
      render();
    },
    async initialize() {
      figureProps.onInitialized({ data: graph.data, layout: graph.layout }, graph);
      await settle();
    },
    async visibility(value: boolean[]) {
      props = { ...props, traceVisibility: value, traceVisibilityLayoutKey: JSON.stringify(value) };
      render();
      await settle();
    },
    queueFigure(data: Props[]) {
      props = { ...props, data, layout: {} };
      render();
    },
    completeFigure() {
      graph.data = props.data;
      graph.layout = props.layout;
      emitUpdate();
    },
    emitUpdate,
    readShadeStyle() { return { css: shadeCss, className: figureProps.className }; },
    emitRelayout(event: Props) { figureProps.onRelayout?.(event); },
    readConfig() { return figureProps.config; },
    reported: () => reports,
    failToDraw(error: Error) { figureProps.onError(error); },
    pauseRestyle(callback: () => Promise<void>) { beforeRestyle = callback; },
    settle,
  };
}

test("only a settled live plot can supply a read-only previous figure", async () => {
  const harness = makePlotHarness();
  await harness.mount([true, true], undefined, { entrance: true, allowPrevious: false });
  assert.equal(harness.previous.current, null);
  await harness.mount([true, false], undefined, { entrance: true, allowPrevious: true });
  const retained = harness.previous.current as Props | null;
  assert.ok(retained);
  assert.equal(retained.data, harness.graph.data);
  assert.deepEqual(retained.traceVisibility, [true, false]);
  assert.equal("onUpdate" in retained || "config" in retained, false);
  await harness.mount([true, true], undefined, { entrance: true, allowPrevious: false });
  assert.equal(harness.previous.current, retained);
});

test("cycle strokes stay scoped to the mounted plot across figure replacement and ordinary traces", async () => {
  const harness = makePlotHarness();
  const original = { type: "scatter", uid: "cxcycle0", cellxplorer_cycle_path_colors: ["#ee0011", "#1100ee"] };
  await harness.mount([true], [original]);
  const first = harness.readShadeStyle();
  assert.ok(first.css.includes(`.${first.className} .tracecxcycle0 .lines > .js-line:nth-of-type(2){stroke:#1100ee!important}`));
  harness.queueFigure([{ ...original, cellxplorer_cycle_path_colors: ["#11ff22", "#ff8822"] }]);
  harness.completeFigure();
  assert.ok(harness.readShadeStyle().css.includes("stroke:#11ff22!important"));
  assert.ok(!harness.readShadeStyle().css.includes("#1100ee"));
  harness.queueFigure([{ type: "scatter" }]);
  harness.completeFigure();
  assert.equal(harness.readShadeStyle().css, "");
});

test("a saved hidden sample settles after one restyle and one axis fit", async () => {
  const harness = makePlotHarness();
  await harness.mount([false, true]);
  assert.equal(harness.calls.restyle, 1);
  assert.equal(harness.calls.relayout, 1);
  assert.equal(harness.calls.externalUpdates, 0);
  assert.equal(harness.graph.data[0].opacity, 0);
});

test("owned label dragging composes relayout and stays outside visibility/figure updates", async () => {
  const axes = [referenceLines.referenceAxis("x", "cycle", "", "Cycle"), referenceLines.referenceAxis("y", "capacity", "mAh", "Capacity")];
  const line = referenceLines.createReferenceLine(axes[1], axes[0], "threshold");
  const layout = referenceLines.withReferenceLines({}, normalizePlotStyle({ reference_lines: [line] }), axes);
  const harness = makePlotHarness();
  let zoomCallbacks = 0;
  const moves: referenceLines.ReferenceLabelMove[][] = [];
  await harness.mount([true, true], undefined, {
    layout, config: { edits: { legendPosition: true } },
    onRelayout: () => zoomCallbacks++, onReferenceLabelMove: (value: referenceLines.ReferenceLabelMove[]) => moves.push(value),
  });
  (harness.graph as any)._fullLayout = { xaxis: { range: [1, 9], domain: [0, 1] }, yaxis: { range: [0, 100], domain: [0, 1] } };
  assert.equal(harness.readConfig().edits.annotationPosition, true);
  assert.equal(harness.readConfig().edits.legendPosition, true);
  harness.emitRelayout({ "annotations[0].x": 0.25, "annotations[0].y": 50 });
  assert.equal(zoomCallbacks, 1); assert.equal(moves.length, 1); assert.equal(moves[0][0].y, 0.5);
  harness.pauseRestyle(async () => { harness.emitRelayout({ "annotations[0].x": 0.75, "annotations[0].y": 60 }); });
  await harness.visibility([false, true]);
  assert.equal(moves.length, 1, "internal visibility work cannot persist label changes");
  assert.equal(harness.calls.restyle, 1); assert.equal(harness.calls.relayout, 1);
  harness.queueFigure([{ type: "scatter", opacity: 0.4 }, { type: "scatter" }]);
  harness.emitRelayout({ "annotations[0].x": 0.75, "annotations[0].y": 60 });
  assert.equal(moves.length, 1, "a pending replacement cannot persist a stale annotation index");
});

test("hide and show restore authored style without axis-update feedback", async () => {
  const harness = makePlotHarness();
  await harness.mount([true, true]);
  assert.equal(harness.calls.restyle, 0);
  assert.equal(harness.calls.relayout, 0);
  await harness.visibility([false, true]);
  await harness.visibility([true, true]);
  assert.equal(harness.calls.restyle, 2);
  assert.equal(harness.calls.relayout, 2);
  assert.equal(harness.calls.externalUpdates, 0);
  assert.equal(harness.graph.data[0].opacity, 0.6);
  assert.equal(harness.graph.data[0].showlegend, true);
});

test("a figure replacement during a visibility update still completes and reapplies visibility", async () => {
  const harness = makePlotHarness();
  await harness.mount([true, true]);
  let release!: () => void;
  const pending = new Promise<void>((resolve) => { release = resolve; });
  harness.pauseRestyle(() => pending);
  const hide = harness.visibility([false, true]);
  await setImmediate();
  harness.queueFigure([{ type: "scatter", opacity: 0.4 }, { type: "scatter" }]);
  harness.completeFigure();
  release();
  await hide;
  await harness.settle();
  assert.equal(harness.calls.externalUpdates, 1);
  assert.equal(harness.graph.data[0].opacity, 0);
  assert.equal(harness.calls.restyle, 2);
  assert.equal(harness.calls.relayout, 1);
});

test("an old restyle event cannot complete a queued replacement figure", async () => {
  const harness = makePlotHarness();
  await harness.mount([true, true]);
  let release!: () => void;
  const pending = new Promise<void>((resolve) => { release = resolve; });
  harness.pauseRestyle(() => pending);
  const hide = harness.visibility([false, true]);
  await setImmediate();
  harness.queueFigure([{ type: "scatter", opacity: 0.4 }, { type: "scatter" }]);
  release();
  await hide;
  assert.equal(harness.calls.externalUpdates, 0);
  assert.equal(harness.calls.relayout, 0);
  harness.completeFigure();
  await harness.settle();
  assert.equal(harness.calls.externalUpdates, 1);
  assert.equal(harness.graph.data[0].opacity, 0);
});

test("an undefined config value never replaces Plotly's default, and a complete config keeps its identity", async () => {
  const harness = makePlotHarness();
  const data = [{ type: "scatter", x: [1], y: [1] }];
  const complete = { displaylogo: false, modeBarButtonsToAdd: [], modeBarButtonsToRemove: [] };
  await harness.mount([true], data, { config: complete });
  assert.equal(harness.readConfig(), complete, "a new reference makes react-plotly.js redraw");

  const other = makePlotHarness();
  await other.mount([true], data, { config: { displaylogo: false, modeBarButtonsToRemove: undefined, modeBarButtonsToAdd: undefined } });
  assert.deepEqual(Object.keys(other.readConfig()), ["displaylogo"]);
});

test("a figure Plotly cannot draw is reported instead of staying silently blank", async () => {
  const harness = makePlotHarness();
  const seen: unknown[] = [];
  await harness.mount([true], undefined, { onError: (error: unknown) => seen.push(error) });
  const failure = new Error("*modeBarButtonsToRemove* configuration options must be an array.");
  harness.failToDraw(failure);
  assert.deepEqual(seen, [failure]);
  assert.equal(harness.reported().length, 1);
});

test("the Time/Capacity plot always gives Plotly lists of modebar buttons", () => {
  const source = readFileSync(
    new URL("../src/features/analyses/editor/families/time-capacity/TimeCapacityPlotCard.tsx", import.meta.url), "utf8",
  );
  // Spec 133 B: the buttons come from the shared toolbar, which always gives one explicit list
  // (plotToolbar.test.ts); the card's own buttons are a memoized list, never undefined.
  assert.match(source, /const plotConfig = usePlotToolbarConfig\(/);
  assert.doesNotMatch(source, /modeBarButtonsTo(?:Remove|Add)/);
  const family = source.match(/const familyModebarButtons = useMemo\(\s*\(\) => ([^\n]+)/);
  assert.ok(family, "family buttons are memoized");
  assert.doesNotMatch(family[1], /undefined|null/);
});

test("an entrance hides the surface before the first draw and starts only on it", async () => {
  const harness = makePlotHarness();
  await harness.mount([true, true], undefined, { entrance: true });
  assert.equal(harness.entrance.hidden.length, 1, "hidden once, on mount");
  assert.equal(harness.entrance.hidden[0], harness.surface);
  assert.deepEqual(harness.entrance.started, [harness.graph]);
  assert.equal(harness.entrance.released, 1, "the entrance takes over the hidden surface");
  assert.equal(harness.entrance.opening, 1, "background work is held while the plot opens");
  await harness.settle();
  assert.equal(harness.entrance.openingEnded, 1, "and released when the entrance is done");
  assert.equal(harness.entrance.revealed, 0, "and nothing shows it before the entrance does");

  // A replacement figure ends a running entrance before Plotly redraws, and never starts another.
  harness.queueFigure([{ type: "scatter" }]);
  assert.equal(harness.entrance.cancelled, 1);
  harness.completeFigure();
  await harness.settle();
  assert.equal(harness.entrance.started.length, 1);
  assert.equal(harness.entrance.hidden.length, 1);
});

test("a plot that never asked for an entrance, or prefers reduced motion, is never hidden", async () => {
  const plain = makePlotHarness();
  await plain.mount([true, true]);
  assert.deepEqual(plain.entrance.hidden, []);
  assert.deepEqual(plain.entrance.started, []);

  const reduced = makePlotHarness();
  reduced.entrance.reducedMotion = true;
  await reduced.mount([true, true], undefined, { entrance: true });
  assert.deepEqual(reduced.entrance.hidden, []);
  assert.deepEqual(reduced.entrance.started, []);
});

test("a draw error or a purge shows the surface at once", async () => {
  for (const end of ["error", "purge"] as const) {
    const harness = makePlotHarness();
    await harness.mount([true, true], undefined, { entrance: true });
    const before = harness.entrance.cancelled;
    if (end === "error") harness.failToDraw(new Error("broken figure"));
    else harness.purge();
    assert.equal(harness.entrance.cancelled, before + 1, end);
    assert.equal(harness.surface.style.opacity, "", end);
    assert.equal(harness.entrance.openingEnded, 1, `${end}: the hold is released exactly once`);
  }
});

test("the entrance begins in the first frame Plotly has drawn, not on its late initialized event", async () => {
  const harness = makePlotHarness();
  harness.mountWithoutInitializing([true, true], { entrance: true });
  assert.equal(harness.entrance.hidden.length, 1);
  harness.frame();
  assert.deepEqual(harness.entrance.started, [], "nothing drawn yet");
  harness.surface._fullLayout = {};
  harness.frame();
  assert.deepEqual(harness.entrance.started, [harness.surface], "began in the first drawn frame");
  assert.equal(harness.entrance.released, 1);
  await harness.initialize();
  assert.equal(harness.entrance.started.length, 1, "the initialized event does not start a second one");
});

test("Spec 123 review 1, F2: a user zoom with a hidden sample is not followed by another axis fit", async () => {
  const harness = makePlotHarness();
  const zooms: unknown[] = [];
  await harness.mount([false, true], undefined, { onRelayout: (event: unknown) => zooms.push(event) });
  assert.equal(harness.calls.relayout, 1);
  assert.equal(zooms.length, 0, "the wrapper's own fit is not reported as a zoom");
  // react-plotly reports the user's zoom as a relayout and then as an update.
  harness.emitRelayout({ "xaxis.range[0]": 0.5, "xaxis.range[1]": 1 });
  harness.emitUpdate();
  await harness.settle();
  assert.equal(harness.calls.relayout, 1, "the zoom must not snap back to the visible fit");
  assert.deepEqual(zooms, [{ "xaxis.range[0]": 0.5, "xaxis.range[1]": 1 }]);
});

test("Spec 123 D3: a new figure with a hidden sample refits the axes again", async () => {
  const harness = makePlotHarness();
  await harness.mount([false, true]);
  assert.equal(harness.calls.relayout, 1);
  harness.queueFigure([{ type: "scatter", opacity: 0.4 }, { type: "scatter" }]);
  harness.completeFigure();
  await harness.settle();
  assert.equal(harness.calls.relayout, 2);
  assert.equal(harness.graph.data[0].opacity, 0);
});

test("Spec 123 review 1, F3: only the wrapper's own fit is withheld from relayout listeners", async () => {
  const harness = makePlotHarness();
  const zooms: unknown[] = [];
  harness.pauseRestyle(async () => { harness.emitRelayout({ "xaxis.range": [3, 4] }); });
  await harness.mount([false, true], undefined, { onRelayout: (event: unknown) => zooms.push(event) });
  assert.deepEqual(zooms, [{ "xaxis.range": [3, 4] }], "a user zoom during the fit still reaches the card");
});
