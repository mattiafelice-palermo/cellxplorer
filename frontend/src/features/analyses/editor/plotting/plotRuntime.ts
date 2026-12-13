import PlotlyLib from "plotly.js-dist-min";
import { useEffect, useRef, useState } from "react";

import { createZoomMemory, gestureBounds, type ZoomBounds, type ZoomMemoryCore } from "./zoomMemory";

export function useDelayedFlag(active: boolean, delay = 250, minimum = 400): boolean {
  const [visible, setVisible] = useState(false);
  const shownAt = useRef(0);
  useEffect(() => {
    let timer: number | undefined;
    if (active && !visible) {
      timer = window.setTimeout(() => {
        shownAt.current = Date.now();
        setVisible(true);
      }, delay);
    } else if (!active && visible) {
      const remaining = Math.max(0, minimum - (Date.now() - shownAt.current));
      if (remaining === 0) setVisible(false);
      else timer = window.setTimeout(() => setVisible(false), remaining);
    }
    return () => {
      if (timer !== undefined) window.clearTimeout(timer);
    };
  }, [active, visible, delay, minimum]);
  return visible;
}

let webGlSupport: boolean | null = null;



export function supportsWebGl(): boolean {
  if (webGlSupport !== null) return webGlSupport;
  if (typeof document === "undefined") return false;
  try {
    const canvas = document.createElement("canvas");
    webGlSupport = Boolean(
      canvas.getContext("webgl2", { failIfMajorPerformanceCaveat: true }) ||
      canvas.getContext("webgl", { failIfMajorPerformanceCaveat: true })
    );
  } catch {
    webGlSupport = false;
  }
  return webGlSupport;
}

export function interactivePlotTraces(traces: Plotly.Data[]): Plotly.Data[] {
  if (!supportsWebGl()) return traces;
  return traces.map((trace) => {
    const value = trace as Record<string, unknown>;
    // Plotly's SVG renderer remains the reliable fallback for filled bands.
    // Every ordinary line/marker series uses WebGL in the interactive view.
    if ((value.type ?? "scatter") !== "scatter" || value.fill) return trace;
    return { ...trace, type: "scattergl" } as Plotly.Data;
  });
}

type PlotlyZoomLayout = {
  _invScaleX?: number;
  _invScaleY?: number;
  _invTransform?: number[][];
  _calcInverseTransform?: (graphDiv: HTMLElement) => unknown;
};

type PlotlyZoomScaleState = {
  baseX: number;
  baseY: number;
  appliedX: number;
  appliedY: number;
  baseTransform?: number[][];
  appliedTransform?: number[][];
  originalCalculate?: PlotlyZoomLayout["_calcInverseTransform"];
  patchedCalculate?: PlotlyZoomLayout["_calcInverseTransform"];
};

const plotlyZoomScaleStates = new WeakMap<HTMLElement, PlotlyZoomScaleState>();
const plotlyHoverRefreshers = new WeakMap<HTMLElement, () => void>();

function cssZoomScale(target: Element): { x: number; y: number } {
  let x = 1;
  let y = 1;
  let current: Element | null = target;
  while (current) {
    const style = window.getComputedStyle(current) as CSSStyleDeclaration & { zoom?: string };
    const zoom = Number.parseFloat(style.zoom ?? "1");
    if (Number.isFinite(zoom) && zoom > 0) {
      x *= zoom;
      y *= zoom;
    }
    current = current.parentElement;
  }
  return { x, y };
}

function applyPlotlyCssZoomInteractionScale(graphDiv: HTMLElement): void {
  const layout = (graphDiv as HTMLElement & { _fullLayout?: PlotlyZoomLayout })._fullLayout;
  if (!layout || typeof layout._invScaleX !== "number" || typeof layout._invScaleY !== "number") return;

  const scale = cssZoomScale(graphDiv);
  const currentX = layout._invScaleX;
  const currentY = layout._invScaleY;
  const previous = plotlyZoomScaleStates.get(graphDiv);
  // Plotly may recalculate its inverse transform after a resize. Preserve the
  // unzoomed transform as the new base only when the current values are not
  // the values that this adapter applied on the previous refresh.
  const baseX = previous && Math.abs(currentX - previous.appliedX) < 0.0001
    ? previous.baseX
    : currentX;
  const baseY = previous && Math.abs(currentY - previous.appliedY) < 0.0001
    ? previous.baseY
    : currentY;
  const currentTransform = layout._invTransform;
  const transformIsApplied = Boolean(
    previous?.appliedTransform &&
    currentTransform &&
    currentTransform.length === previous.appliedTransform.length &&
    currentTransform.every((row, index) =>
      row.length === previous.appliedTransform?.[index]?.length &&
      row.every((value, column) => Math.abs(value - (previous.appliedTransform?.[index]?.[column] ?? Number.NaN)) < 0.0001),
    ),
  );
  const baseTransform = transformIsApplied
    ? previous?.baseTransform
    : currentTransform?.map((row) => [...row]);
  const appliedTransform = baseTransform?.map((row) => row.map((value, column) => {
    if (column === 0) return value / scale.x;
    if (column === 1) return value / scale.y;
    return value;
  }));
  const appliedX = baseX / scale.x;
  const appliedY = baseY / scale.y;
  layout._invScaleX = appliedX;
  layout._invScaleY = appliedY;
  if (appliedTransform) layout._invTransform = appliedTransform;
  plotlyZoomScaleStates.set(graphDiv, {
    baseX,
    baseY,
    appliedX,
    appliedY,
    baseTransform,
    appliedTransform,
    originalCalculate: previous?.originalCalculate,
    patchedCalculate: previous?.patchedCalculate,
  });
}

function patchPlotlyInverseTransformCalculation(graphDiv: HTMLElement): void {
  const layout = (graphDiv as HTMLElement & { _fullLayout?: PlotlyZoomLayout })._fullLayout;
  const originalCalculate = layout?._calcInverseTransform;
  if (!layout || typeof originalCalculate !== "function") return;
  const existing = plotlyZoomScaleStates.get(graphDiv);
  if (existing?.patchedCalculate === originalCalculate) return;

  const patchedCalculate = function (this: unknown, target: HTMLElement) {
    const result = originalCalculate.call(this, target);
    applyPlotlyCssZoomInteractionScale(graphDiv);
    return result;
  };
  layout._calcInverseTransform = patchedCalculate;
  plotlyZoomScaleStates.set(graphDiv, {
    ...(existing ?? { baseX: 0, baseY: 0, appliedX: 0, appliedY: 0 }),
    originalCalculate,
    patchedCalculate,
  });
}

function refreshPlotlyCssZoomHoverCompensation(graphDiv: HTMLElement): void {
  patchPlotlyInverseTransformCalculation(graphDiv);
  applyPlotlyCssZoomInteractionScale(graphDiv);
}

/**
 * Plotly understands CSS transforms when converting pointer coordinates, but
 * not the CSS `zoom` used by the app's compact UI scaling. Under a zoomed
 * surface, the drag layer receives physical pixels while Plotly searches in
 * its unzoomed axis dimensions; hover labels and zoom/selection rectangles
 * then drift. Correct Plotly's inverse transform and scale in one place while
 * leaving application-owned plot state untouched.
 */
export function installPlotlyCssZoomHoverCompensation(graphDiv: HTMLElement): void {
  if (typeof window === "undefined") return;
  refreshPlotlyCssZoomHoverCompensation(graphDiv);
  if (!plotlyHoverRefreshers.has(graphDiv)) {
    const refresh = () => refreshPlotlyCssZoomHoverCompensation(graphDiv);
    plotlyHoverRefreshers.set(graphDiv, refresh);
    window.addEventListener("resize", refresh, { passive: true });
  }
}

export function disposePlotlyCssZoomHoverCompensation(graphDiv: HTMLElement): void {
  if (typeof window === "undefined") return;
  const refresh = plotlyHoverRefreshers.get(graphDiv);
  if (!refresh) return;
  window.removeEventListener("resize", refresh);
  plotlyHoverRefreshers.delete(graphDiv);
  const zoomState = plotlyZoomScaleStates.get(graphDiv);
  const layout = (graphDiv as HTMLElement & { _fullLayout?: PlotlyZoomLayout })._fullLayout;
  if (zoomState && layout) {
    if (Math.abs((layout._invScaleX ?? Number.NaN) - zoomState.appliedX) < 0.0001) {
      layout._invScaleX = zoomState.baseX;
    }
    if (Math.abs((layout._invScaleY ?? Number.NaN) - zoomState.appliedY) < 0.0001) {
      layout._invScaleY = zoomState.baseY;
    }
    if (zoomState.appliedTransform && zoomState.baseTransform) {
      const transformIsApplied = layout._invTransform?.length === zoomState.appliedTransform.length &&
        layout._invTransform.every((row, index) =>
          row.length === zoomState.appliedTransform?.[index]?.length &&
          row.every((value, column) => Math.abs(value - (zoomState.appliedTransform?.[index]?.[column] ?? Number.NaN)) < 0.0001),
        );
      if (transformIsApplied) {
        layout._invTransform = zoomState.baseTransform.map((row) => [...row]);
      }
    }
    if (layout._calcInverseTransform === zoomState.patchedCalculate) {
      layout._calcInverseTransform = zoomState.originalCalculate;
    }
  }
  plotlyZoomScaleStates.delete(graphDiv);
}



export function newComputeToken(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return crypto.randomUUID();
  }
  return `${Date.now()}-${Math.random().toString(36).slice(2)}`;
}

// Plotly image export is synchronous-heavy even though it returns a promise.
// Serializing thumbnail work prevents several saved plots from blocking the UI


export function afterPaint(): Promise<void> {
  return new Promise((resolve) => {
    const start = () => {
      if (typeof requestIdleCallback === "function") {
        requestIdleCallback(() => resolve(), { timeout: 500 });
      } else {
        window.setTimeout(resolve, 32);
      }
    };
    requestAnimationFrame(() => requestAnimationFrame(start));
  });
}


type PlotlyGuiInternals = {
  _guiRelayout?: (graphDiv: HTMLElement, update: Record<string, unknown>) => unknown;
  relayout: (graphDiv: HTMLElement, update: Record<string, unknown>) => unknown;
};

/**
 * Relayout as Plotly's own buttons and drags do (`_guiRelayout`), which records the change as
 * the user's: a later `Plotly.react` with an unchanged figure and `uirevision` keeps the view.
 * Falls back to a plain relayout; a plot that is unmounting is ignored.
 */
export function plotlyGuiRelayout(graphDiv: HTMLElement, update: Record<string, unknown>): Promise<unknown> {
  const plotly = PlotlyLib as unknown as PlotlyGuiInternals;
  try {
    if (plotly._guiRelayout) return Promise.resolve(plotly._guiRelayout(graphDiv, update)).catch(() => undefined);
    // The minified bundle does not export _guiRelayout. It is relayout with
    // `_fullLayout._guiEditing` set while the call stores the previous values (synchronously).
    const fullLayout = (graphDiv as HTMLElement & { _fullLayout?: { _guiEditing?: boolean } })._fullLayout;
    if (fullLayout) fullLayout._guiEditing = true;
    try {
      return Promise.resolve(plotly.relayout(graphDiv, update)).catch(() => undefined);
    } finally {
      if (fullLayout) fullLayout._guiEditing = false;
    }
  } catch {
    return Promise.resolve(undefined);
  }
}

type ZoomMemory = {
  pending: ZoomBounds;
  /** Returns true when the relayout originated from a pointer interaction. */
  onRelayout: (event: Readonly<Plotly.PlotRelayoutEvent>) => boolean;
  apply: (layout: Partial<Plotly.Layout>) => Partial<Plotly.Layout>;
  /** Attach to the plot wrapper's onPointerDownCapture so only relayouts
   *  triggered by real pointer interaction are ever recorded. */
  armOnPointerDown: () => void;
  disarm: () => void;
  /** Forget a user viewport before application-owned navigation or a toolbar reset. */
  reset: () => void;
  /** Which axes hold a remembered user zoom for the current signature. */
  held: () => { x: boolean; y: boolean };
};

/** One remembered user zoom per plot card; the rules live in zoomMemory.ts. */
export function useZoomMemory(signature: string, enabled = true, secondary: boolean | "right" = false): ZoomMemory {
  const core = useRef<ZoomMemoryCore | null>(null);
  core.current ??= createZoomMemory();
  const memory = core.current;
  const [gesture, setGesture] = useState<{ signature: string; bounds: ZoomBounds } | null>(null);
  useEffect(() => {
    setGesture(prev => enabled && prev?.signature === signature ? prev : null);
  }, [enabled, signature]);
  return {
    pending: enabled && gesture?.signature === signature ? gesture.bounds : {},
    onRelayout: (event) => {
      const data = event as Record<string, unknown>;
      const user = memory.onRelayout(data, signature, enabled, secondary);
      if (enabled && user) {
        setGesture(prev => ({ signature, bounds: gestureBounds(data, prev?.signature === signature ? prev.bounds : {}) }));
      } else if (Object.entries(data).some(([key, value]) => key.endsWith(".autorange") && value === true)) {
        setGesture(null);
      }
      return user;
    },
    apply: (layout) => memory.apply(layout, signature, enabled),
    armOnPointerDown: memory.armOnPointerDown,
    disarm: memory.disarm,
    reset: () => { memory.reset(); setGesture(null); },
    held: () => memory.held(signature, enabled),
  };
}

export function usePlotSizeSync(plotDivRef: { current: HTMLElement | null }) {
  const boxRef = useRef<HTMLDivElement | null>(null);
  const observerRef = useRef<ResizeObserver | null>(null);
  const frameRef = useRef<number | null>(null);

  const sync = () => {
    if (frameRef.current !== null) return; // coalesce bursts into one frame
    frameRef.current = requestAnimationFrame(() => {
      frameRef.current = null;
      const gd = plotDivRef.current;
      const box = boxRef.current;
      if (!gd || !box || !gd.isConnected) return;
      const target = Math.round(box.clientWidth);
      if (target < 10) return; // hidden/degenerate â€” never resize into 0
      const full = (gd as unknown as { _fullLayout?: { width?: number } })._fullLayout;
      const current = Math.round(full?.width ?? gd.clientWidth);
      if (Math.abs(current - target) <= 1) return; // converged
      try {
        (PlotlyLib as unknown as { Plots: { resize: (gd: HTMLElement) => void } }).Plots.resize(gd);
      } catch {
        // plot may be mid-unmount; ignore
      }
    });
  };

  // Callback ref, NOT a mount-time effect: the plot container only renders
  // once data arrives, so an effect that ran at mount observed nothing and
  // window resizes were never seen. This attaches the ResizeObserver the
  // moment the container element actually appears (and re-attaches after
  // remounts), so window/panel/tab-driven size changes all reach the plot.
  const containerRef = (node: HTMLDivElement | null) => {
    if (observerRef.current) {
      observerRef.current.disconnect();
      observerRef.current = null;
    }
    boxRef.current = node;
    if (node) {
      const observer = new ResizeObserver(() => sync());
      observer.observe(node);
      observerRef.current = observer;
      sync();
    }
  };

  useEffect(
    () => () => {
      observerRef.current?.disconnect();
      observerRef.current = null;
      if (frameRef.current !== null) cancelAnimationFrame(frameRef.current);
      frameRef.current = null;
    },
    []
  );

  return { containerRef, sync };
}
