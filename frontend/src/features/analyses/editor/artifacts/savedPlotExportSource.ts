import {
  post,
  postTimeCapacity,
  type AnalysisSpec,
  type BackgroundJob,
  type ComputeResult,
  type SavedAnalysisPlot,
  type TimeCapacityResult,
} from "../../../../api";
import { cyclePlotLayout, cycleTracesForResult } from "../families/cycles/CyclePlotCard";
import { withoutCyclePointSelectionMetadata } from "../families/cycles/cyclePointSelectionPolicy";
import { dcirLayoutForSpec, dcirTracesForResult, type DcirResult } from "../families/dcir/DcirPlotCard";
import {
  chargeabilityLayoutForSpec,
  chargeabilityTracesForResult,
  type ChargeabilityResult,
} from "../families/chargeability/ChargeabilityPlotCard";
import {
  rateCapabilityLayoutForSpec,
  rateCapabilityTracesForResult,
  type RateCapabilityResult,
} from "../families/rate-capability/RateCapabilityPlotCard";
import { stepsLayoutForSpec, stepsTracesForResult, type StepsResult } from "../families/steps/StepsPlotCard";
import {
  timeCapacityConfig,
  timeCapacityLayout,
  timeCapacityTracesForResult,
} from "../families/time-capacity/TimeCapacityPlotCard";
import { balanceStopShapes } from "../families/time-capacity/timeCapacityBalanceStop";
import { timeCapacityTraceIsHidden } from "../families/time-capacity/timeCapacityVisibility";
import { specForSavedPlotView } from "../policies/analysisPlotPolicy";
import { timeCapacityScientificRequestSpec } from "../policies/timeCapacityQueryPolicy";
import { timeCapacityExportPointBudget } from "../plotting/plotExport";
import { logAxisProblem } from "../plotting/plotAxisLayout";
import { interactivePlotTraces } from "../plotting/plotRuntime";

/**
 * Spec 125 D7: the figure a plot card exports, built for a saved plot that is
 * not open. Each family calls the same trace and layout builders, with the
 * same arguments, as its card's own image export, shown as saved: no
 * on-screen zoom, so Manual axis ranges or the full automatic extent.
 */
export interface SavedPlotExportSource {
  /** Vector traces, for SVG and PDF. */
  traces: Plotly.Data[];
  /** The traces drawn into a PNG: WebGL where the card's plot uses it. */
  pngTraces: Plotly.Data[];
  layout: Partial<Plotly.Layout>;
  /** Time/Capacity only: the full-detail data could not be loaded. */
  usedOverviewData?: boolean;
  /** Why the figure has no traces when it is not simply empty (a log axis with no room for the data). */
  emptyReason?: string;
}

/**
 * A figure whose logarithmic axis cannot show its data is not drawn: Plotly
 * would silently drop the zero and negative values (Spec 126.10). The empty
 * figure carries the reason through the app's empty-figure messages.
 */
function withLogAxisGuard(source: SavedPlotExportSource): SavedPlotExportSource {
  const problem = logAxisProblem(source.traces, source.layout);
  return problem ? { ...source, traces: [], pngTraces: [], emptyReason: problem } : source;
}

/** Why a saved plot's figure has no traces, in the words of the export dialog. */
export function savedPlotEmptyReason(spec: AnalysisSpec, tab: string, source?: SavedPlotExportSource): string {
  if (source?.emptyReason) return source.emptyReason;
  if (tab === "time_capacity") {
    const cfg = timeCapacityConfig(spec);
    if (cfg.view === "charge_balance" && cfg.balance?.unit === "soc") {
      return "no shown sample has an SOC calibration (starting SOC and reference capacity).";
    }
  }
  return "this plot has nothing to draw.";
}

async function compute<T>(analysisId: number, kind: string, path: string, spec: AnalysisSpec, signal?: AbortSignal) {
  const job = await post<BackgroundJob>(`/api/analyses/${analysisId}/compute-jobs`, { kind, spec });
  if (signal?.aborted) throw new DOMException("Cancelled", "AbortError");
  return post<T>(`/api/analyses/${analysisId}/${path}`, { spec, job_id: job.id });
}

function same(traces: Plotly.Data[], layout: Partial<Plotly.Layout>): SavedPlotExportSource {
  return withLogAxisGuard({ traces, pngTraces: traces, layout });
}

function manualXRange(layout: Partial<Plotly.Layout>, stacked: boolean): [number, number] | null {
  const axis = ((stacked ? layout.xaxis2 : layout.xaxis) ?? layout.xaxis) as
    | { range?: unknown[]; type?: string; autorange?: unknown }
    | undefined;
  if (!axis || axis.type === "log" || axis.autorange === true || !Array.isArray(axis.range)) return null;
  const [low, high] = axis.range;
  return typeof low === "number" && typeof high === "number" && Number.isFinite(low) && Number.isFinite(high)
    ? [low, high]
    : null;
}

/** What a Time/Capacity figure needs before its full-detail rows are asked for (Spec 123 D8). */
export interface TimeCapacityFigureBase {
  /** The spec the scientific request carries (sample visibility is a display filter). */
  scientific: AnalysisSpec;
  layout: Partial<Plotly.Layout>;
  /** The saved Manual x range, which bounds the full-detail rows; null for the full extent. */
  xRange: [number, number] | null;
}

/**
 * The layout of a Time/Capacity figure built from its overview result, with the card's
 * balance-end markers (Spec 123). Shared by the saved-plot export and the AI figure
 * renderer (Spec 126.9), so both draw the same layout.
 */
export function timeCapacityFigureBase(result: TimeCapacityResult, spec: AnalysisSpec): TimeCapacityFigureBase {
  const scientific = timeCapacityScientificRequestSpec(spec);
  const cfg = timeCapacityConfig(spec);
  const plotTraces = timeCapacityTracesForResult(result, scientific, false, true, false);
  let layout = timeCapacityLayout(result, scientific, plotTraces) as Partial<Plotly.Layout>;
  // The card's balance-end markers (Spec 123), for the visible samples.
  const balanceCells =
    cfg.view === "charge_balance" ? result.cell_traces.filter((trace) => !timeCapacityTraceIsHidden(trace, spec)) : [];
  const incomplete = (result.badges ?? []).filter(
    (badge) => badge.kind === "charge_balance_incomplete" && balanceCells.some((trace) => trace.cell_id === badge.cell_id),
  );
  const stops = balanceStopShapes(incomplete, (cellId) => {
    for (const trace of plotTraces as Array<Record<string, any>>) {
      if (trace.cellxplorer_analysis_sample?.cell_id === cellId && (trace.yaxis ?? "y") === "y") {
        return typeof trace.line?.color === "string" ? trace.line.color : undefined;
      }
    }
    return undefined;
  });
  if (stops.length) {
    layout = { ...layout, shapes: [...((layout as { shapes?: unknown[] }).shapes ?? []), ...stops] } as Partial<Plotly.Layout>;
  }
  return { scientific, layout, xRange: manualXRange(layout, cfg.stacked) };
}

/** The point budget per Cell for the full-detail rows of an image `pixelWidth` wide. */
export function timeCapacityFigureRowBudget(pixelWidth: number, result: TimeCapacityResult): number {
  return timeCapacityExportPointBudget(pixelWidth, result.cell_traces?.length ?? 1);
}

/**
 * The exported figure: the full-detail rows when they could be loaded and draw something,
 * otherwise the overview data (`usedOverviewData`). A preview passes no rows.
 */
export function timeCapacityFigureSource(
  result: TimeCapacityResult,
  spec: AnalysisSpec,
  base: TimeCapacityFigureBase,
  detail: TimeCapacityResult | null,
): SavedPlotExportSource {
  let detailTraces: Plotly.Data[] = [];
  try {
    detailTraces = detail ? timeCapacityTracesForResult(detail, spec) : [];
  } catch {
    detailTraces = [];
  }
  const traces = detailTraces.length ? detailTraces : timeCapacityTracesForResult(result, spec);
  return withLogAxisGuard({
    traces,
    pngTraces: interactivePlotTraces(traces),
    layout: base.layout,
    usedOverviewData: detailTraces.length === 0,
  });
}

async function timeCapacitySource(
  analysisId: number,
  spec: AnalysisSpec,
  pixelWidth: number | null,
  signal?: AbortSignal,
): Promise<SavedPlotExportSource> {
  const scientific = timeCapacityScientificRequestSpec(spec);
  const job = await post<BackgroundJob>(`/api/analyses/${analysisId}/compute-jobs`, {
    kind: "time_capacity",
    spec: scientific,
  });
  if (signal?.aborted) throw new DOMException("Cancelled", "AbortError");
  const result = await postTimeCapacity<TimeCapacityResult>(`/api/analyses/${analysisId}/time-capacity`, {
    spec: scientific,
    job_id: job.id,
    viewport_width: 1200,
    precision: "standard",
    compact: true,
  });
  const base = timeCapacityFigureBase(result, spec);
  // A preview, like the card's, draws the overview data.
  if (pixelWidth === null) {
    const traces = timeCapacityTracesForResult(result, spec);
    return withLogAxisGuard({ traces, pngTraces: interactivePlotTraces(traces), layout: base.layout });
  }
  // Spec 123 D8: redraw from the recorded rows at the image's resolution.
  let detail: TimeCapacityResult | null = null;
  try {
    detail = await postTimeCapacity<TimeCapacityResult>(`/api/analyses/${analysisId}/time-capacity/figure`, {
      spec: scientific,
      x_range: base.xRange,
      max_points_per_cell: timeCapacityFigureRowBudget(pixelWidth, result),
    });
  } catch (error) {
    if (signal?.aborted) throw error;
    detail = null;
  }
  return timeCapacityFigureSource(result, spec, base, detail);
}

/**
 * The Cycles figure of a result, built as a saved plot's export is. Shared by
 * the saved-plot export and the AI figure renderer (Spec 126.3), so both draw
 * the same traces and layout.
 */
export function cyclesExportSource(result: ComputeResult, spec: AnalysisSpec): SavedPlotExportSource {
  const traces = withoutCyclePointSelectionMetadata(cycleTracesForResult(result, spec, false, true));
  return withLogAxisGuard({ traces, pngTraces: interactivePlotTraces(traces), layout: cyclePlotLayout(result, spec, traces) });
}

/** The Steps figure of a result, built as the card's export is (Spec 126.8). */
export function stepsExportSource(result: StepsResult, spec: AnalysisSpec): SavedPlotExportSource {
  const traces = stepsTracesForResult(result, spec);
  return same(traces, stepsLayoutForSpec(spec, traces));
}

/** The DCIR figure of a result, built as the card's export is (Spec 126.8). */
export function dcirExportSource(result: DcirResult, spec: AnalysisSpec): SavedPlotExportSource {
  const traces = dcirTracesForResult(result, spec);
  return same(traces, dcirLayoutForSpec(spec, traces));
}

/** The Chargeability figure of a result, built as the card's export is (Spec 126.8). */
export function chargeabilityExportSource(result: ChargeabilityResult, spec: AnalysisSpec): SavedPlotExportSource {
  const traces = chargeabilityTracesForResult(result, spec);
  return same(traces, chargeabilityLayoutForSpec(spec, result, traces));
}

/** The Rate capability figure of a result, built as the card's export is (Spec 126.8). */
export function rateCapabilityExportSource(result: RateCapabilityResult, spec: AnalysisSpec): SavedPlotExportSource {
  const traces = rateCapabilityTracesForResult(result, spec);
  return same(traces, rateCapabilityLayoutForSpec(spec, result, traces));
}

/**
 * `pixelWidth` is the image's width; null builds a preview, which for
 * Time/Capacity skips the full-detail fetch.
 */
export async function buildSavedPlotExportSource(
  analysisId: number,
  baseSpec: AnalysisSpec,
  plot: SavedAnalysisPlot,
  pixelWidth: number | null,
  signal?: AbortSignal,
): Promise<SavedPlotExportSource> {
  const spec = specForSavedPlotView(baseSpec, plot);
  switch (plot.tab) {
    case "cycles": {
      const result = await compute<ComputeResult>(analysisId, "cycles", "compute", spec, signal);
      return cyclesExportSource(result, spec);
    }
    case "time_capacity":
      return timeCapacitySource(analysisId, spec, pixelWidth, signal);
    case "steps": {
      const result = await compute<StepsResult>(analysisId, "steps", "steps", spec, signal);
      return stepsExportSource(result, spec);
    }
    case "dcir": {
      const result = await compute<DcirResult>(analysisId, "dcir", "dcir", spec, signal);
      return dcirExportSource(result, spec);
    }
    case "chargeability": {
      const result = await compute<ChargeabilityResult>(analysisId, "chargeability", "chargeability", spec, signal);
      return chargeabilityExportSource(result, spec);
    }
    case "crate": {
      const result = await compute<RateCapabilityResult>(
        analysisId,
        "rate_capability",
        "rate-capability",
        spec,
        signal,
      );
      return rateCapabilityExportSource(result, spec);
    }
    default:
      throw new Error("This kind of plot cannot be exported as an image.");
  }
}
