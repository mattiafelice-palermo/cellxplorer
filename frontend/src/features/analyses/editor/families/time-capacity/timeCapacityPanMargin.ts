// Spec 133 Part C: the loaded margin of a Continuous Time/Capacity plot.
//
// Continuous time draws the whole test as an overview, and a zoomed view is refined to
// full detail for the cycles it shows. A refinement covers only what it was asked for,
// so panning past it would show nothing until the next one arrived. The detail request
// therefore asks for one view width more on each side (the margin), and asks again, latest
// wins, as the view comes within half a view of the edge of what is loaded. If the view
// leaves the loaded detail before more arrives, the plot falls back to the overview,
// which holds every region: coarser, never blank, never stale.
//
// Only Continuous time uses the margin. Cycle-aligned time and Consecutive capacity give
// each Cell its own origin at the first selected cycle, so data beyond the view would
// mean other cycles with a different shift per Cell (decision 5): they keep today's
// behaviour.

import type { AnalysisSpec } from "../../../../../api";
import { timeCapacityRefinementEligible, type TimeCapacityViewport } from "./timeCapacityRefinementPolicy.ts";

/** View widths of detail loaded on each side of the view. */
export const TIME_CAPACITY_PAN_MARGIN_VIEWS = 1;
/** Ask for more once the view is within this many view widths of the loaded edge. */
export const TIME_CAPACITY_PAN_REFILL_VIEWS = 0.5;
/**
 * A view this much narrower than the one the loaded detail was asked for needs a new
 * request: the loaded points would be too sparse for it.
 */
export const TIME_CAPACITY_PAN_MIN_SPAN_FRACTION = 0.75;

/** The detail loaded (or being loaded) around a view. */
export type TimeCapacityLoadedMargin = TimeCapacityViewport & {
  /** Width of the view the request was made for. */
  viewSpan: number;
};

export function timeCapacityPanMarginEligible(spec: AnalysisSpec): boolean {
  const cfg = spec.computation.time_capacity;
  return (
    timeCapacityRefinementEligible(spec) &&
    (cfg?.x_axis ?? "time") === "time" &&
    cfg?.time_reference === "test_start"
  );
}

function ordered(view: TimeCapacityViewport): TimeCapacityViewport {
  return view.min <= view.max ? view : { min: view.max, max: view.min };
}

/** The view widened by the margin on each side, kept within the whole test's extent. */
export function timeCapacityMarginViewport(
  view: TimeCapacityViewport,
  overview: TimeCapacityViewport | null,
  views = TIME_CAPACITY_PAN_MARGIN_VIEWS,
): TimeCapacityViewport {
  const { min, max } = ordered(view);
  const span = max - min;
  let low = min - span * views;
  let high = max + span * views;
  if (overview) {
    const extent = ordered(overview);
    low = Math.max(low, extent.min);
    high = Math.min(high, extent.max);
  }
  return { min: Math.min(low, min), max: Math.max(high, max) };
}

/**
 * The point budget's width for a widened request: as many pixels per unit of time as the
 * view itself gets, so the view stays as detailed as before.
 */
export function timeCapacityMarginViewportWidth(
  width: number,
  view: TimeCapacityViewport,
  request: TimeCapacityViewport,
): number {
  const viewSpan = Math.abs(view.max - view.min);
  const requestSpan = Math.abs(request.max - request.min);
  if (!(viewSpan > 0) || !(requestSpan > 0)) return width;
  const scale = Math.min(1 + 2 * TIME_CAPACITY_PAN_MARGIN_VIEWS, Math.max(1, requestSpan / viewSpan));
  return Math.round(width * scale);
}

function holds(loaded: TimeCapacityLoadedMargin, view: TimeCapacityViewport, edge: number): boolean {
  return view.min >= loaded.min + edge && view.max <= loaded.max - edge;
}

/**
 * Whether loaded detail serves a view as it is: it contains the view, the view is not
 * near its edge, and the view is not much narrower than the one it was loaded for.
 */
export function timeCapacityMarginServes(
  loaded: TimeCapacityLoadedMargin | null,
  view: TimeCapacityViewport,
  overview: TimeCapacityViewport | null = null,
): boolean {
  if (!loaded) return false;
  const next = ordered(view);
  const span = next.max - next.min;
  if (!(span > 0) || span < loaded.viewSpan * TIME_CAPACITY_PAN_MIN_SPAN_FRACTION) return false;
  // At the ends of the test there is nothing more to load.
  const extent = overview ? ordered(overview) : null;
  const edge = span * TIME_CAPACITY_PAN_REFILL_VIEWS;
  const low = extent && loaded.min <= extent.min ? -Infinity : loaded.min + edge;
  const high = extent && loaded.max >= extent.max ? Infinity : loaded.max - edge;
  return next.min >= Math.max(low, loaded.min) && next.max <= Math.min(high, loaded.max);
}

/**
 * What a frame of a pan or wheel zoom asks of the loaded detail:
 * - `showOverview`: the view has left the shown detail; show the overview, not a gap;
 * - `refill`: ask for detail around this view now (latest wins), unless the request
 *   already on its way will serve it.
 */
export function timeCapacityPanMarginDecision(
  view: TimeCapacityViewport,
  shown: TimeCapacityLoadedMargin | null,
  pending: TimeCapacityLoadedMargin | null,
  overview: TimeCapacityViewport | null = null,
): { showOverview: boolean; refill: boolean } {
  if (!shown) return { showOverview: false, refill: false };
  const next = ordered(view);
  const showOverview = !holds(shown, next, 0);
  const refill = !timeCapacityMarginServes(shown, next, overview) && !timeCapacityMarginServes(pending, next, overview);
  return { showOverview, refill };
}
