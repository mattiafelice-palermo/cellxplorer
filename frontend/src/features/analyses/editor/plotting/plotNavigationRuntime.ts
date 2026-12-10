// Spec 133 Part C: binds the navigation rules of plotNavigation.ts to one Plotly graph.
// components/Plot.tsx attaches it when a surface asks for navigation.
//
// Pan: a press on the plot area that should pan (the Pan tool, Shift + drag in Zoom
// mode, Alt + drag) is taken from Plotly by cancelling its pointerdown, which stops the
// browser's compatibility mouse events Plotly's drag listens to. The axes then follow
// the pointer, redrawn once per display frame, latest-wins. A press that never moves is
// handed back to Plotly as a click, so clicks and double-click reset keep working.
//
// Wheel: zooms around the pointer on the targeted axes, through the same frames.
//
// Every frame relayouts through Plotly's GUI path, so a figure update that lands during
// a gesture keeps the view (uirevision). The card hears one relayout when the gesture
// ends, in the shape of Plotly's own zoom, and records it as the user's zoom.

import {
  createFrameScheduler,
  cssZoomScale,
  panGestureFor,
  panLockDirection,
  panRanges,
  PAN_LOCK_THRESHOLD_PX,
  rangesRelayout,
  subplotAt,
  wheelAction,
  wheelTargetAxes,
  wheelZoomFactor,
  wheelZoomRanges,
  WHEEL_HINT_MS,
  WHEEL_HINT_TEXT,
  WHEEL_SETTLE_MS,
  type NavigationAxis,
  type NavigationAxisLetter,
  type NavigationRanges,
  type NavigationSubplot,
  type PanGestureKind,
} from "./plotNavigation.ts";

export type PlotNavigationOptions = {
  /** "plain": the wheel zooms (the main analysis plot). "ctrl": only Ctrl + wheel zooms. */
  wheel: "plain" | "ctrl";
};

export type PlotNavigationHooks = {
  /** A gesture began moving the axes: Plotly's relayout events are withheld until it ends. */
  onGestureStart: () => void;
  /** The ranges of each drawn frame (Time/Capacity loads more data as the view moves). */
  onFrame?: (ranges: NavigationRanges) => void;
  /** The gesture ended and its last frame is drawn. */
  onSettle: (ranges: NavigationRanges) => void;
  /** The gesture ended without moving anything (cancelled). */
  onAbandon: () => void;
};

type PlotlyAxis = {
  _name?: string;
  _id?: string;
  _offset?: number;
  _length?: number;
  range?: unknown[];
  type?: string;
  side?: string;
  fixedrange?: boolean;
};

type PlotInfo = {
  xaxis?: PlotlyAxis;
  yaxis?: PlotlyAxis;
  mainplot?: string;
  overlays?: PlotInfo[];
};

type FullLayout = {
  dragmode?: unknown;
  _plots?: Record<string, PlotInfo>;
  _axisMatchGroups?: Array<Record<string, unknown>>;
  [key: string]: unknown;
};

type GraphDiv = HTMLElement & { _fullLayout?: FullLayout };

type GuiRelayout = (graphDiv: HTMLElement, update: Record<string, unknown>) => unknown;

function navigationAxis(axis: PlotlyAxis | undefined, letter: NavigationAxisLetter): NavigationAxis | null {
  if (!axis || axis.fixedrange || !axis._name) return null;
  if (axis.type !== "linear" && axis.type !== "log" && axis.type !== "-" && axis.type !== undefined) return null;
  const range = axis.range;
  if (!Array.isArray(range) || range.length < 2) return null;
  const low = Number(range[0]);
  const high = Number(range[1]);
  if (!Number.isFinite(low) || !Number.isFinite(high) || low === high) return null;
  const offset = Number(axis._offset);
  const length = Number(axis._length);
  if (!Number.isFinite(offset) || !Number.isFinite(length) || length <= 0) return null;
  const side = axis.side === "right" || axis.side === "top" || axis.side === "bottom" || axis.side === "left"
    ? axis.side
    : letter === "x" ? "bottom" : "left";
  return { name: axis._name, letter, range: [low, high], offset, length, side };
}

/** The navigable plot areas of a drawn graph, from Plotly's full layout. */
export function readNavigationSubplots(graphDiv: HTMLElement): NavigationSubplot[] {
  const fullLayout = (graphDiv as GraphDiv)._fullLayout;
  const plots = fullLayout?._plots ?? {};
  const subplots: NavigationSubplot[] = [];
  for (const [id, plot] of Object.entries(plots)) {
    if (plot.mainplot) continue; // overlays join their main plot
    const x = navigationAxis(plot.xaxis, "x");
    const y = navigationAxis(plot.yaxis, "y");
    if (!x || !y) continue;
    const ys = [y];
    const xs = [x];
    for (const overlay of plot.overlays ?? []) {
      const overlayY = navigationAxis(overlay.yaxis, "y");
      if (overlayY && !ys.some((axis) => axis.name === overlayY.name)) ys.push(overlayY);
      const overlayX = navigationAxis(overlay.xaxis, "x");
      if (overlayX && !xs.some((axis) => axis.name === overlayX.name)) xs.push(overlayX);
    }
    subplots.push({ id, x: xs, y: ys });
  }
  return subplots;
}

/** Add every axis that `matches` one being moved, so matched panels move together. */
function withMatchedAxes(graphDiv: HTMLElement, ranges: NavigationRanges): NavigationRanges {
  const fullLayout = (graphDiv as GraphDiv)._fullLayout;
  const groups = fullLayout?._axisMatchGroups ?? [];
  if (!groups.length) return ranges;
  const out = { ...ranges };
  for (const [name, range] of Object.entries(ranges)) {
    const id = (fullLayout?.[name] as PlotlyAxis | undefined)?._id;
    const group = groups.find((candidate) => id && id in candidate);
    if (!group) continue;
    for (const memberId of Object.keys(group)) {
      const memberName = `${memberId.charAt(0)}axis${memberId.slice(1)}`;
      if (!(memberName in out)) out[memberName] = [range[0], range[1]];
    }
  }
  return out;
}

function currentRanges(subplot: NavigationSubplot): NavigationRanges {
  const out: NavigationRanges = {};
  for (const axis of [...subplot.x, ...subplot.y]) out[axis.name] = [axis.range[0], axis.range[1]];
  return out;
}

/** A pointer position in the graph's own pixels, the units of Plotly's axis offsets. */
function graphPoint(graphDiv: HTMLElement, event: { clientX: number; clientY: number }) {
  const rect = graphDiv.getBoundingClientRect();
  const scale = cssZoomScale(rect.width, graphDiv.offsetWidth);
  return { px: (event.clientX - rect.left) / scale, py: (event.clientY - rect.top) / scale };
}

function showWheelHint(graphDiv: HTMLElement, previous: HTMLElement | null): HTMLElement {
  const hint = previous ?? document.createElement("div");
  hint.className = "cx-plot-wheel-hint";
  hint.setAttribute("role", "status");
  hint.textContent = WHEEL_HINT_TEXT;
  // Plotly's svg-container is positioned, so the hint centres on the drawn plot.
  if (!hint.isConnected) (graphDiv.querySelector(".svg-container") ?? graphDiv).appendChild(hint);
  return hint;
}

/**
 * Attach the app's pan and wheel zoom to a drawn graph. Returns the detach function.
 * `relayout` is Plotly's GUI relayout; `requestFrame` defaults to requestAnimationFrame.
 */
export function attachPlotNavigation(
  graphDiv: HTMLElement,
  options: PlotNavigationOptions,
  hooks: PlotNavigationHooks,
  deps: { relayout: GuiRelayout; requestFrame?: (callback: () => void) => unknown },
): () => void {
  const requestFrame = deps.requestFrame ?? ((callback: () => void) => window.requestAnimationFrame(callback));
  let lastDrawn: NavigationRanges = {};
  const scheduler = createFrameScheduler<NavigationRanges>({
    requestFrame,
    apply: (ranges) => {
      if (!graphDiv.isConnected) return undefined;
      const all = withMatchedAxes(graphDiv, ranges);
      lastDrawn = ranges;
      const result = deps.relayout(graphDiv, rangesRelayout(all));
      hooks.onFrame?.(ranges);
      return result;
    },
  });

  // ---- pan -------------------------------------------------------------------------
  type Pan = {
    pointerId: number;
    kind: PanGestureKind;
    subplot: NavigationSubplot;
    start: NavigationRanges;
    startX: number;
    startY: number;
    moved: boolean;
    lock: NavigationAxisLetter | null;
    target: Element;
    latest: NavigationRanges;
  };
  let pan: Pan | null = null;
  let gestureActive = false;

  // Bumped by every gesture that starts moving: a gesture still finishing its last frame
  // when the next one starts leaves the report to the newer one.
  let gestureToken = 0;

  const beginGesture = () => {
    gestureToken += 1;
    if (gestureActive) return;
    gestureActive = true;
    hooks.onGestureStart();
  };

  const endGesture = (ranges: NavigationRanges | null) => {
    if (!gestureActive) return;
    const token = gestureToken;
    if (!ranges) {
      gestureActive = false;
      hooks.onAbandon();
      return;
    }
    scheduler.push(ranges);
    void scheduler.flush().then(() => {
      if (token !== gestureToken || !gestureActive) return;
      gestureActive = false;
      hooks.onSettle(withMatchedAxes(graphDiv, lastDrawn));
    });
  };

  const forwardClick = (state: Pan, event: PointerEvent) => {
    // The press never moved: give Plotly its click, so double-click reset still works.
    const init: MouseEventInit = {
      bubbles: true,
      cancelable: true,
      clientX: state.startX,
      clientY: state.startY,
      button: 0,
      buttons: 1,
      shiftKey: event.shiftKey,
      altKey: event.altKey,
      view: window,
    };
    state.target.dispatchEvent(new MouseEvent("mousedown", init));
    document.dispatchEvent(new MouseEvent("mouseup", { ...init, buttons: 0, clientX: event.clientX, clientY: event.clientY }));
  };

  const onPointerDown = (event: PointerEvent) => {
    if (event.defaultPrevented || event.pointerType === "touch") return;
    const target = event.target instanceof Element ? event.target.closest(".nsewdrag") : null;
    if (!target) return;
    const kind = panGestureFor({
      dragmode: (graphDiv as GraphDiv)._fullLayout?.dragmode,
      button: event.button,
      shiftKey: event.shiftKey,
      altKey: event.altKey,
      ctrlKey: event.ctrlKey,
      metaKey: event.metaKey,
    });
    if (!kind) return;
    const { px, py } = graphPoint(graphDiv, event);
    const subplot = subplotAt(readNavigationSubplots(graphDiv), px, py);
    if (!subplot || wheelTargetAxes(subplot, px, py).length !== subplot.x.length + subplot.y.length) return;
    // Cancelling the press keeps Plotly's own drag (it listens to mouse events) out of it.
    event.preventDefault();
    settleWheel();
    const start = currentRanges(subplot);
    pan = {
      pointerId: event.pointerId,
      kind,
      subplot,
      start,
      startX: event.clientX,
      startY: event.clientY,
      moved: false,
      lock: null,
      target,
      latest: start,
    };
    try {
      graphDiv.setPointerCapture(event.pointerId);
    } catch {
      // The release below still ends the gesture when capture is refused.
    }
    graphDiv.style.cursor = "move";
  };

  const onPointerMove = (event: PointerEvent) => {
    if (!pan || event.pointerId !== pan.pointerId) return;
    // Screen pixels to the graph's own (CSS zoom), so the data follows the pointer exactly.
    const scale = cssZoomScale(graphDiv.getBoundingClientRect().width, graphDiv.offsetWidth);
    const dx = (event.clientX - pan.startX) / scale;
    const dy = (event.clientY - pan.startY) / scale;
    if (!pan.moved) {
      if (Math.hypot(dx, dy) < PAN_LOCK_THRESHOLD_PX) return;
      pan.moved = true;
      if (pan.kind === "pan-locked") pan.lock = panLockDirection(dx, dy);
      beginGesture();
    }
    event.preventDefault();
    pan.latest = panRanges(pan.subplot, pan.start, dx, dy, pan.lock);
    scheduler.push(pan.latest);
  };

  const finishPan = (event: PointerEvent, cancelled: boolean) => {
    if (!pan || event.pointerId !== pan.pointerId) return;
    const state = pan;
    pan = null;
    graphDiv.style.cursor = "";
    try {
      graphDiv.releasePointerCapture(event.pointerId);
    } catch {
      // Already released.
    }
    if (!state.moved) {
      if (!cancelled) forwardClick(state, event);
      return;
    }
    // A cancelled drag (the window lost the pointer) keeps where it got to.
    endGesture(state.latest);
  };
  const onPointerUp = (event: PointerEvent) => finishPan(event, false);
  const onPointerCancel = (event: PointerEvent) => finishPan(event, true);

  // ---- wheel -----------------------------------------------------------------------
  let wheelTarget: NavigationRanges | null = null;
  let wheelTimer: number | null = null;
  let hint: HTMLElement | null = null;
  let hintTimer: number | null = null;

  const settleWheel = () => {
    if (wheelTimer === null) return;
    window.clearTimeout(wheelTimer);
    wheelTimer = null;
    const settled = wheelTarget;
    wheelTarget = null;
    endGesture(settled);
  };

  const onWheel = (event: WheelEvent) => {
    if (pan) return;
    const { px, py } = graphPoint(graphDiv, event);
    const overLegend = event.target instanceof Element && Boolean(event.target.closest(".legend"));
    const subplot = overLegend ? null : subplotAt(readNavigationSubplots(graphDiv), px, py);
    const axes = subplot ? wheelTargetAxes(subplot, px, py) : [];
    const action = wheelAction(options.wheel, event.ctrlKey || event.metaKey, axes.length > 0);
    if (action === "page") return;
    if (action === "block") {
      event.preventDefault();
      return;
    }
    if (action === "hint") {
      hint = showWheelHint(graphDiv, hint);
      hint.dataset.visible = "true";
      if (hintTimer !== null) window.clearTimeout(hintTimer);
      hintTimer = window.setTimeout(() => {
        if (hint) hint.dataset.visible = "false";
        hintTimer = null;
      }, WHEEL_HINT_MS);
      return;
    }
    event.preventDefault();
    if (event.deltaY === 0) return;
    // Only the axes under the pointer (and those this gesture already zoomed) change: a wheel
    // over the x tick labels must not pin y in zoom memory. Untouched axes read their drawn range.
    const base = wheelTarget ?? {};
    const next = { ...base, ...wheelZoomRanges(axes, base, px, py, wheelZoomFactor(event.deltaY, event.deltaMode)) };
    if (Object.keys(next).length === 0) return;
    beginGesture();
    wheelTarget = next;
    scheduler.push(wheelTarget);
    if (wheelTimer !== null) window.clearTimeout(wheelTimer);
    wheelTimer = window.setTimeout(settleWheel, WHEEL_SETTLE_MS);
  };

  graphDiv.addEventListener("pointerdown", onPointerDown, true);
  graphDiv.addEventListener("pointermove", onPointerMove, true);
  graphDiv.addEventListener("pointerup", onPointerUp, true);
  graphDiv.addEventListener("pointercancel", onPointerCancel, true);
  graphDiv.addEventListener("wheel", onWheel, { capture: true, passive: false });

  return () => {
    graphDiv.removeEventListener("pointerdown", onPointerDown, true);
    graphDiv.removeEventListener("pointermove", onPointerMove, true);
    graphDiv.removeEventListener("pointerup", onPointerUp, true);
    graphDiv.removeEventListener("pointercancel", onPointerCancel, true);
    graphDiv.removeEventListener("wheel", onWheel, true);
    if (wheelTimer !== null) window.clearTimeout(wheelTimer);
    if (hintTimer !== null) window.clearTimeout(hintTimer);
    hint?.remove();
    scheduler.cancel();
    pan = null;
    if (gestureActive) {
      gestureActive = false;
      hooks.onAbandon();
    }
  };
}
