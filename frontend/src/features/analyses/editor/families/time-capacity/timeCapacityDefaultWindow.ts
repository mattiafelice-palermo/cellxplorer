/**
 * Spec 122: a new Time/Capacity plot asks the server for its default window in one request.
 *
 * A declined default can return rows for the stored range. Use that response to learn the
 * paired extent, but never render or seed those rows as the final window of a longer run.
 */
import type { TimeCapacityResult } from "../../../../../api";
import { DEFAULT_ANALYSIS_VOLTAGE_CYCLES } from "../../../../../analysisCellPreviewPolicy.ts";
import { timeCapacityVirginCycleRange, type TimeCapacityCycleRange } from "./timeCapacityCycleNavigationPolicy.ts";

export interface TimeCapacityDefaultWindowRequest {
  latest: number;
  maximum: number;
}

export interface TimeCapacityDefaultWindowInput {
  /** The plot is new and untouched in this navigation session (052.2's virgin state). */
  virgin: boolean;
  /** This session already received an answer, or the user moved the range themselves. */
  settled: boolean;
  /** Specific cycles never take a default window. */
  specificCycles: boolean;
  /** Continuous test time has no cycle window. */
  continuousTime: boolean;
  /** Previews, buffered panning and committed navigation each own their own range. */
  rangeOwnedElsewhere: boolean;
  /** The library's recorded maximum for the selection, the extent the client would otherwise use. */
  recordedMaximum: number | null | undefined;
}

/** The request field for this render, or `null` when the request goes out exactly as stored. */
export function timeCapacityDefaultWindowRequest(
  input: TimeCapacityDefaultWindowInput,
  latest = DEFAULT_ANALYSIS_VOLTAGE_CYCLES,
): TimeCapacityDefaultWindowRequest | null {
  const maximum = Number(input.recordedMaximum);
  if (!input.virgin || input.settled || input.specificCycles || input.continuousTime ||
      input.rangeOwnedElsewhere || !Number.isFinite(maximum) || maximum < 1) return null;
  return { latest, maximum: Math.floor(maximum) };
}

/**
 * Extra query-key part for a default-window request. Its response describes the resolved window,
 * not the stored range, so it must never share a cache entry with an ordinary request for 1-3.
 */
export function timeCapacityDefaultWindowKey(request: TimeCapacityDefaultWindowRequest | null): string[] {
  return request ? [`default-window:${request.latest}:${request.maximum}`] : [];
}

/** The window the server chose, if it is a usable range. */
export function timeCapacityResolvedWindow(
  result: Pick<TimeCapacityResult, "resolved_window"> | null | undefined,
): TimeCapacityCycleRange | null {
  const window = result?.resolved_window;
  if (!window) return null;
  const start = Number(window.start);
  const end = Number(window.end);
  return Number.isInteger(start) && Number.isInteger(end) && start >= 1 && end >= start
    ? { start, end }
    : null;
}

/**
 * Whether an answer may still be adopted: only over the range that was asked about. A user who
 * moved the range while the request was in flight keeps their choice.
 */
export function timeCapacityDefaultWindowStillApplies(
  config: { cycle_start?: number | null; cycle_end?: number | null; cycles?: readonly number[] | null },
  asked: { start: number | null; end: number | null },
): boolean {
  return (config.cycles?.length ?? 0) === 0 && config.cycle_start === asked.start && config.cycle_end === asked.end;
}

/** Only seed a result that actually describes the adopted range. */
export function timeCapacityOpeningWindow(
  result: Pick<TimeCapacityResult, "resolved_window" | "paired_cycle_max">,
  recorded: number | null,
  asked: { start: number | null; end: number | null },
  programmed: boolean,
) {
  const resolved = timeCapacityResolvedWindow(result);
  const maximum = result.paired_cycle_max ?? (programmed ? recorded : null);
  const window = resolved ?? timeCapacityVirginCycleRange(maximum);
  const seed = resolved !== null || !window || (window.start === asked.start && window.end === asked.end);
  return { window, seed };
}
