// Remembered user zoom for one analysis plot (Spec 123 D3), as a plain object so
// its rules can be tested without React. `useZoomMemory` in plotRuntime.ts keeps
// one per plot card and binds the card's current signature.
//
// Plotly also emits relayout events with range keys on PROGRAMMATIC paths (an
// autosize echo after Plots.resize once recorded the plain autorange as if it
// were a zoom; every later rebuild then pinned it and other quantities rendered
// "empty"). Only pointer-armed events are recorded. Omitting previously injected
// ranges from the next layout is NOT enough to bring autorange back (Plotly keeps
// the last explicit range), so withdrawal must set autorange:true exactly once.

import { createZoomArmLatch, type ZoomArmLatch } from "./zoomArmLatch.ts";

export type ZoomMemoryCore = {
  /** Returns true when the relayout originated from a pointer interaction. */
  onRelayout: (event: Readonly<Record<string, unknown>>, signature: string, enabled: boolean, secondary?: boolean | "right") => boolean;
  apply: (layout: Partial<Plotly.Layout>, signature: string, enabled: boolean) => Partial<Plotly.Layout>;
  /** A real pointer press on the plot: the next relayout may be the user's gesture. */
  armOnPointerDown: () => void;
  disarm: () => void;
  /**
   * Forget the remembered zoom and close the pointer latch. Used before application-owned
   * navigation and before the toolbar's resets (Spec 133 B), so neither is recorded as a zoom.
   */
  reset: () => void;
  /** Which axes hold a remembered user zoom for this signature. */
  held: (signature: string, enabled: boolean) => { x: boolean; y: boolean };
};

const AUTORANGE_KEYS = ["xaxis.autorange", "xaxis2.autorange", "yaxis.autorange", "yaxis2.autorange"];

export function createZoomMemory(latch: ZoomArmLatch = createZoomArmLatch()): ZoomMemoryCore {
  let stored: { signature: string; x?: [number, number]; y?: [number, number]; y2?: [number, number] } | null = null;
  let injected = false;
  let injectedRight = false;

  const reset = () => {
    stored = null;
    latch.disarm();
  };

  const onRelayout = (event: Readonly<Record<string, unknown>>, signature: string, enabled: boolean, secondary: boolean | "right" = false) => {
    const pointerDriven = latch.armed();
    if (AUTORANGE_KEYS.some((key) => event[key] === true)) {
      stored = null; // double-click / modebar Fit to data
      latch.disarm();
      return pointerDriven;
    }
    if (!pointerDriven) return false; // programmatic echo: never record
    const xRange = Array.isArray(event["xaxis.range"]) ? event["xaxis.range"] as unknown[] : [];
    const yRange = Array.isArray(event["yaxis.range"]) ? event["yaxis.range"] as unknown[] : [];
    const xr0 = event["xaxis.range[0]"] ?? xRange[0];
    const xr1 = event["xaxis.range[1]"] ?? xRange[1];
    const yr0 = event["yaxis.range[0]"] ?? yRange[0];
    const yr1 = event["yaxis.range[1]"] ?? yRange[1];
    const hasX = typeof xr0 === "number" && typeof xr1 === "number";
    const hasY = typeof yr0 === "number" && typeof yr1 === "number";
    const right = Array.isArray(event["yaxis2.range"]) ? event["yaxis2.range"] : [];
    const lo = event["yaxis2.range[0]"] ?? right[0];
    const hi = event["yaxis2.range[1]"] ?? right[1];
    // Stacked Time/Capacity owns its second and third ranges separately.
    const hasRight = secondary === "right" && typeof lo === "number" && typeof hi === "number";
    if (!hasX && !hasY && !hasRight) {
      // A user gesture that moved only another axis (the right axis, a lower stacked panel)
      // records nothing, but it is the armed event: close the latch, or a later programmatic
      // relayout would count as a user zoom (Spec 133 review round 2).
      if (Object.keys(event).some((key) => /^[xy]axis\d*\.range/.test(key))) {
        latch.disarm();
        return Boolean(secondary);
      }
      return false;
    }
    latch.disarm();
    if (!enabled) return true;
    const prev = stored?.signature === signature ? stored : null;
    stored = {
      signature,
      y2: hasRight ? [lo, hi] : prev?.y2,
      x: hasX ? [xr0 as number, xr1 as number] : prev?.x,
      y: hasY ? [yr0 as number, yr1 as number] : prev?.y,
    };
    return true;
  };

  const apply = (layout: Partial<Plotly.Layout>, signature: string, enabled: boolean): Partial<Plotly.Layout> => {
    if (!enabled) return layout;
    const mem = stored;
    if (mem && mem.signature === signature) {
      const out = { ...layout } as Record<string, unknown>;
      if (mem.y2 && layout.yaxis2) {
        injectedRight = true;
        out.yaxis2 = { ...layout.yaxis2, range: [...mem.y2], autorange: false };
      }
      if (mem.x) out.xaxis = { ...(layout.xaxis ?? {}), range: [...mem.x], autorange: false };
      if (mem.y) out.yaxis = { ...(layout.yaxis ?? {}), range: [...mem.y], autorange: false };
      injected = true;
      return out as Partial<Plotly.Layout>;
    }
    if (injected) {
      // The previous build carried injected ranges: restore autorange once. An axis
      // the figure itself pins (a manual range, autorange false) keeps that range:
      // Plotly applies it because it differs from the injected one (Spec 133 B).
      injected = false;
      stored = null;
      const out = { ...layout } as Record<string, unknown>;
      for (const name of ["xaxis", "yaxis", "yaxis2"] as const) {
        if (name === "yaxis2" && (!injectedRight || !layout.yaxis2)) continue;
        const axis = (layout[name] ?? {}) as { autorange?: unknown };
        if (axis.autorange !== false) out[name] = { ...axis, autorange: true };
      }
      injectedRight = false;
      return out as Partial<Plotly.Layout>;
    }
    return layout;
  };

  const held = (signature: string, enabled: boolean) => {
    const mem = enabled && stored?.signature === signature ? stored : null;
    return { x: Boolean(mem?.x), y: Boolean(mem?.y) };
  };

  return { onRelayout, apply, disarm: latch.disarm, armOnPointerDown: () => latch.arm(), reset, held };
}
