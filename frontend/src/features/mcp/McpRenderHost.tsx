import { useQuery } from "@tanstack/react-query";
import { useEffect } from "react";

import {
  ApiError,
  failMcpRender,
  getMcpRenderFigureData,
  getMcpRenderResult,
  getMcpSettings,
  nextMcpRenderRequest,
  postBlob,
  uploadMcpRenderImage,
  type AnalysisSpec,
  type AnalysisTabKey,
  type ComputeResult,
  type McpRenderRequest,
  type McpTaskFamily,
  type TimeCapacityResult,
} from "../../api";
import { MCP_SETTINGS_QUERY_KEY } from "../../components/AiConnectionSettings";
import {
  chargeabilityExportSource,
  cyclesExportSource,
  dcirExportSource,
  buildSavedPlotExportSource,
  rateCapabilityExportSource,
  savedPlotEmptyReason,
  stepsExportSource,
  timeCapacityFigureBase,
  timeCapacityFigureRowBudget,
  timeCapacityFigureSource,
  type SavedPlotExportSource,
} from "../analyses/editor/artifacts/savedPlotExportSource";
import { exportFigure, plotExportSizeProblem, renderPlotImage, resolveExportPlan } from "../analyses/editor/plotting/plotExport";
import { normalizePlotStyle } from "../analyses/editor/plotting/plotStyle";
import { specForSavedPlotView } from "../analyses/editor/policies/analysisPlotPolicy";
import { savedPlotStyle } from "../analyses/editor/policies/savedPlotStyleBatch";
import {
  CARD_VIEW_SIZE,
  FIGURE_MIME,
  MODEL_MAX_SIDE,
  exportStyleForRequest,
  failureMessage,
  modelCopySize,
  pngDimensions,
} from "./mcpPolicy";
import { serveRenderQueue } from "./mcpRenderQueue";

const POLL_SECONDS = 25;

function sleep(ms: number, signal: AbortSignal): Promise<void> {
  return new Promise((resolve) => {
    const timer = window.setTimeout(resolve, ms);
    signal.addEventListener(
      "abort",
      () => {
        window.clearTimeout(timer);
        resolve();
      },
      { once: true },
    );
  });
}

/** A reduced PNG for the model, drawn from the full image. */
async function downscalePng(blob: Blob, size: { width: number; height: number }): Promise<Blob> {
  const bitmap = await createImageBitmap(blob);
  try {
    const canvas = document.createElement("canvas");
    canvas.width = size.width;
    canvas.height = size.height;
    const context = canvas.getContext("2d");
    if (!context) throw new Error("A canvas is not available to reduce the image.");
    context.imageSmoothingQuality = "high";
    context.drawImage(bitmap, 0, 0, size.width, size.height);
    return await new Promise<Blob>((resolve, reject) =>
      canvas.toBlob((out) => (out ? resolve(out) : reject(new Error("The reduced image could not be made."))), "image/png"),
    );
  } finally {
    bitmap.close();
  }
}

/** The saved-plot tab each family is drawn and styled under. */
const FAMILY_TAB: Record<McpTaskFamily, AnalysisTabKey> = {
  cycles: "cycles",
  steps: "steps",
  dcir: "dcir",
  chargeability: "chargeability",
  rate_capability: "crate",
  time_capacity: "time_capacity",
};

/** The family's figure, from the same builders as its saved-plot export (Spec 126.8). */
function sourceFor(family: McpTaskFamily, result: unknown, spec: AnalysisSpec): SavedPlotExportSource {
  switch (family) {
    case "steps":
      return stepsExportSource(result as Parameters<typeof stepsExportSource>[0], spec);
    case "dcir":
      return dcirExportSource(result as Parameters<typeof dcirExportSource>[0], spec);
    case "chargeability":
      return chargeabilityExportSource(result as Parameters<typeof chargeabilityExportSource>[0], spec);
    case "rate_capability":
      return rateCapabilityExportSource(result as Parameters<typeof rateCapabilityExportSource>[0], spec);
    case "time_capacity":
      throw new Error("Time/Capacity is drawn from its overview and full-detail rows.");
    default:
      return cyclesExportSource(result as ComputeResult, spec);
  }
}

/**
 * Build an analysis's portable report as the editor's export does (Spec 126.11): snapshot every saved
 * plot, post them to the portable-export route without any source files, and upload the HTML.
 */
async function buildPortableReport(request: McpRenderRequest): Promise<void> {
  try {
    if (typeof request.analysis_id !== "number") throw new Error("The report request names no analysis.");
    // Fetching the result tells the backend the window is working on the claim.
    await getMcpRenderResult<unknown>(request.id);
    const plotIds = (request.spec.saved_plots ?? []).map((plot) => plot.id);
    if (plotIds.length === 0) throw new Error("The analysis has no saved plots.");
    // Loaded on demand: the snapshot code is large and only a report request needs it.
    const { buildPortablePlotSnapshots } = await import("../analyses/editor/artifacts/SavedPlotPreviews");
    const views = await buildPortablePlotSnapshots(request.analysis_id, request.spec, request.spec.title ?? "", plotIds);
    const html = await postBlob(`/api/analyses/${request.analysis_id}/portable-export`, {
      include_original_files: false,
      views,
    });
    await uploadMcpRenderImage(request.id, html, { variant: "full", contentType: "text/html; charset=utf-8" });
  } catch (error) {
    if (error instanceof ApiError && (error.status === 409 || error.status === 404) && /no longer/.test(error.message)) return;
    const reason = error instanceof Error ? error.message.trim() : "";
    await failMcpRender(request.id, `CellXplorer could not build the report. ${reason}`.trim()).catch(() => undefined);
  }
}

/**
 * Draw one request exactly as exporting its saved plot from the Cycles card
 * does (same builders, plan, figure and image renderer), then upload it.
 * A "saved_plot" request (Spec 126.10) redraws an existing analysis's plot as
 * the app's batch export does: the plot's own style at the requested size.
 */
async function drawRequest(request: McpRenderRequest): Promise<void> {
  if (request.kind === "portable_report") return buildPortableReport(request);
  try {
    const savedPlot = request.kind === "saved_plot";
    const family = request.family ?? "cycles";
    const tab = savedPlot ? request.plot.tab : FAMILY_TAB[family];
    // Fetching the result also tells the backend the window is working on the claim.
    const result = await getMcpRenderResult<unknown>(request.id);
    const spec = specForSavedPlotView(request.spec, request.plot);
    const style = exportStyleForRequest(normalizePlotStyle(savedPlotStyle(request.plot, tab)), request);
    let source: SavedPlotExportSource;
    let plan: ReturnType<typeof resolveExportPlan>;
    if (savedPlot) {
      if (typeof request.analysis_id !== "number") throw new Error("The saved-plot request names no analysis.");
      source = await buildSavedPlotExportSource(request.analysis_id, request.spec, request.plot, style.export_width);
      plan = resolveExportPlan(style, CARD_VIEW_SIZE, source.layout);
    } else if (family === "time_capacity") {
      // Spec 126.9: the overview draws the layout, then the rows inside its x range at the image's
      // resolution come from the backend, as the saved-plot export gets them (Spec 123 D8).
      const overview = result as TimeCapacityResult;
      const base = timeCapacityFigureBase(overview, spec);
      plan = resolveExportPlan(style, CARD_VIEW_SIZE, base.layout);
      let detail: TimeCapacityResult | null = null;
      try {
        detail = await getMcpRenderFigureData(request.id, {
          x_range: base.xRange,
          max_points_per_cell: timeCapacityFigureRowBudget(plan.pixelWidth, overview),
        });
      } catch (error) {
        if (error instanceof ApiError && (error.status === 409 || error.status === 404)) throw error;
        detail = null;
      }
      source = timeCapacityFigureSource(overview, spec, base, detail);
    } else {
      source = sourceFor(family, result, spec);
      plan = resolveExportPlan(style, CARD_VIEW_SIZE, source.layout);
    }
    if (source.traces.length === 0) {
      const reason = savedPlotEmptyReason(spec, tab, source);
      throw new Error(reason.charAt(0).toUpperCase() + reason.slice(1));
    }
    const problem = plotExportSizeProblem(request.format, plan);
    if (problem) throw new Error(`The image is too large to draw: ${problem}`);
    const figureOf = (traces: Plotly.Data[]) => exportFigure(traces, source.layout, style, request.plot.name, plan);
    let blob: Blob;
    try {
      blob = await renderPlotImage(
        figureOf(request.format === "png" ? source.pngTraces : source.traces),
        request.format,
        plan,
        style,
      );
    } catch (error) {
      if (request.format !== "png" || source.pngTraces === source.traces) throw error;
      // WebGL could not draw this image; the vector traces draw the same figure.
      console.warn("AI figure: WebGL drawing failed, using vector traces.", error);
      blob = await renderPlotImage(figureOf(source.traces), request.format, plan, style);
    }
    const contentType = FIGURE_MIME[request.format];
    // A PNG reports the size it really has (the canvas may round a pixel off);
    // vector formats report their nominal size.
    let size = { width: plan.pixelWidth, height: plan.pixelHeight };
    if (request.format === "png") {
      size = pngDimensions(new Uint8Array(await blob.slice(0, 24).arrayBuffer())) ?? size;
      const reduced = modelCopySize(size.width, size.height, MODEL_MAX_SIDE);
      if (reduced) {
        await uploadMcpRenderImage(request.id, await downscalePng(blob, reduced), { variant: "model", contentType });
      }
    }
    await uploadMcpRenderImage(request.id, blob, {
      variant: "full",
      contentType,
      width: size.width,
      height: size.height,
    });
  } catch (error) {
    // A stale or withdrawn request (409/404 on upload) needs no report.
    if (error instanceof ApiError && (error.status === 409 || error.status === 404)) return;
    await failMcpRender(request.id, failureMessage(error)).catch(() => undefined);
  }
}

/**
 * Serves the AI figure queue while the AI connection is on. It draws in the
 * background with the production export path: no navigation, no dialogs and
 * no mounted editor. Only one request is drawn at a time.
 */
export function McpRenderHost() {
  const settings = useQuery({
    queryKey: MCP_SETTINGS_QUERY_KEY,
    queryFn: getMcpSettings,
    refetchInterval: 10_000,
  });
  const enabled = settings.data?.enabled === true;
  useEffect(() => {
    if (!enabled) return undefined;
    const controller = new AbortController();
    void serveRenderQueue<McpRenderRequest>(
      {
        next: (signal) => nextMcpRenderRequest(POLL_SECONDS, signal),
        draw: (request) => drawRequest(request),
        sleep,
        statusOf: (error) => (error instanceof ApiError ? error.status : null),
      },
      controller.signal,
    );
    return () => controller.abort();
  }, [enabled]);
  return null;
}
