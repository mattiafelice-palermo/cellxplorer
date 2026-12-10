import { postTimeCapacity } from "../../../../api";
import { Center, Loader, Text } from "@mantine/core";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useMemo, useRef, useState } from "react";
import PlotlyLib from "plotly.js-dist-min";

import {
  ApiError,
  get,
  post,
  type AnalysisSpec,
  type AnalysisTabKey,
  type BackgroundJob,
  type CacheWarmupTask,
  type ComputeResult,
  type SavedAnalysisPlot,
  type TimeCapacityResult,
} from "../../../../api";
import {
  cyclePlotLayout,
  cycleTracesForResult,
} from "../families/cycles/CyclePlotCard";
import { withoutCyclePointSelectionMetadata } from "../families/cycles/cyclePointSelectionPolicy";
import {
  dcirLayoutForSpec,
  dcirTracesForResult,
  type DcirResult,
} from "../families/dcir/DcirPlotCard";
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
import {
  stepsLayoutForSpec,
  stepsTracesForResult,
  type StepsResult,
} from "../families/steps/StepsPlotCard";
import {
  timeCapacityConfig,
  timeCapacityLayout,
  timeCapacityTracesForResult,
} from "../families/time-capacity/TimeCapacityPlotCard";
import {
  savedPlotPreviewSignature,
  specForSavedPlotView,
} from "../policies/analysisPlotPolicy";
import {
  voltageChannelsUnavailable,
  voltageChannelsUnavailableMessage,
} from "../policies/voltageChannelPolicy";
import { timeCapacityPreviewResult } from "../policies/timeCapacityPreviewPolicy";
import {
  artifactDataSignatureForWrite,
  portableResultDataSignature,
  previewQueryRootForPlot,
  serverArtifactMatchesExpectedData,
} from "../policies/plotArtifactPolicy";
import { isDraftPreviewPlotId } from "../policies/analysisDraftPolicy";
import {
  afterPaint,
  useDelayedFlag,
} from "../plotting/plotRuntime";
import { fastPlotImages } from "./fastPlotImages";
import {
  PORTABLE_SIZE,
  ROW_THUMBNAIL,
  portableSvg,
  rasterThumbnail,
  type PortableFigure,
} from "./plotImages";
import { resolveWarmup } from "./warmupCompletion";
import { lastThumbnail, rememberThumbnail, thumbnailMemoryKey } from "./thumbnailMemory";
import { whenPlotOpeningsSettle } from "../plotting/plotEntrance";

function clone<T>(value: T): T {
  if (typeof structuredClone === "function") return structuredClone(value);
  return JSON.parse(JSON.stringify(value)) as T;
}

export type { PortableFigure };

type PortableSummaryRow = { label: string; cycles: number | null; status: string };

export type PlotArtifact = {
  signature: string;
  data_signature?: string;
  svg: string;
  thumbnail?: string | null;
  preview_thumbnail?: string | null;
  figure: PortableFigure;
  summary: PortableSummaryRow[];
};

type PlotThumbnail = {
  signature: string;
  thumbnail: string;
  preview_thumbnail?: string | null;
};

function invalidateFailedArtifactQueries(
  qc: ReturnType<typeof useQueryClient>,
  analysisId: number,
  plotId: string,
  previewSignature: string,
  previewRoot: ReturnType<typeof previewQueryRootForPlot>,
) {
  // A server-side 409 means the figure was rendered from an obsolete source
  // identity. Remove every local artifact variant, including warmup-scoped
  // keys, so stale content cannot suppress the next current render.
  qc.removeQueries({
    queryKey: ["plot-thumbnail", analysisId, plotId, previewSignature],
  });
  qc.removeQueries({
    queryKey: ["plot-artifact", analysisId, plotId, previewSignature],
  });
  const previewQueryKey = [previewRoot, analysisId, plotId, previewSignature] as const;
  qc.removeQueries({ queryKey: previewQueryKey });
  void qc.invalidateQueries({
    queryKey: previewQueryKey,
  });
}

function warmupQueryScope(
  warmup: boolean,
  warmupTask?: CacheWarmupTask,
): string | undefined {
  if (!warmup) return undefined;
  return `warmup:${warmupTask?.id ?? "pending"}:${warmupTask?.expected_data_signature ?? ""}`;
}

function scopedQueryKey(
  base: readonly unknown[],
  scope: string | undefined,
): readonly unknown[] {
  return scope ? [...base, scope] : base;
}

async function lookupPlotThumbnail(
  analysisId: number,
  plotId: string,
  signature: string
): Promise<PlotThumbnail | null> {
  // Draft previews are session-only; never hit the saved-plot artifact API.
  if (isDraftPreviewPlotId(plotId)) return null;
  try {
    return await post<PlotThumbnail>(
      `/api/analyses/${analysisId}/plot-artifacts/${encodeURIComponent(plotId)}/thumbnail/lookup`,
      { signature }
    );
  } catch (error) {
    if (error instanceof ApiError && error.status === 404) return null;
    throw error;
  }
}

async function lookupPlotArtifact(
  analysisId: number,
  plotId: string,
  signature: string,
): Promise<PlotArtifact | null> {
  if (isDraftPreviewPlotId(plotId)) return null;
  try {
    return await post<PlotArtifact>(
      `/api/analyses/${analysisId}/plot-artifacts/${encodeURIComponent(plotId)}/lookup`,
      { signature },
    );
  } catch (error) {
    if (error instanceof ApiError && error.status === 404) return null;
    throw error;
  }
}

/** Spec 132.6 D3: the newest stored thumbnail of a plot, also for older data. */
async function latestStaleThumbnail(analysisId: number, plotId: string): Promise<string | null> {
  if (isDraftPreviewPlotId(plotId)) return null;
  try {
    const response = await get<{ thumbnail: string }>(
      `/api/analyses/${analysisId}/plot-artifacts/${encodeURIComponent(plotId)}/thumbnail/latest?stale=true`,
    );
    return response.thumbnail ?? null;
  } catch (error) {
    if (error instanceof ApiError && error.status === 404) return null;
    throw error;
  }
}

/**
 * Spec 132.6 D3: the image a card keeps, in the waiting look, while its new
 * thumbnail is drawn: the last one it showed this session, else (after a
 * reload) the newest stored one. Never returned once the current image exists.
 */
function useWaitingThumbnail({
  analysisId,
  plotId,
  image,
  pending,
  lookupMissed,
  active,
}: {
  analysisId: number;
  plotId: string;
  image: string | null;
  pending: boolean;
  lookupMissed: boolean;
  active: boolean;
}): string | null {
  const key = thumbnailMemoryKey(analysisId, plotId);
  useEffect(() => {
    if (image && active) rememberThumbnail(key, image);
  }, [active, image, key]);
  const remembered = image || !active ? null : lastThumbnail(key);
  const stored = useQuery({
    queryKey: ["plot-thumbnail-stale", analysisId, plotId],
    queryFn: () => latestStaleThumbnail(analysisId, plotId),
    enabled: active && !image && pending && lookupMissed && !remembered,
    staleTime: Infinity,
    retry: false,
  });
  if (image || !pending || !active) return null;
  return remembered ?? stored.data ?? null;
}

/**
 * One element for the current and the waiting image, so React keeps the same
 * <img> and the colour fades back in when the new thumbnail replaces the old.
 */
function PlotThumbnailImage({ src, waiting }: { src: string; waiting: boolean }) {
  return (
    <Center className="cx-plot-thumbnail-frame" h={130} aria-busy={waiting || undefined}>
      <img
        className={waiting ? "cx-plot-thumbnail cx-plot-thumbnail-waiting" : "cx-plot-thumbnail"}
        src={src}
        alt=""
        style={{ maxWidth: "100%", maxHeight: 130, display: "block" }}
      />
    </Center>
  );
}

function svgDataUrl(svg: string): string {
  return `data:image/svg+xml;charset=utf-8,${encodeURIComponent(svg)}`;
}

export function SavedPlotPreview({
  analysisId,
  baseSpec,
  plot,
  warmup = false,
  warmupTask,
  onWarmupComplete,
  allowGeneration = true,
}: {
  analysisId: number;
  baseSpec: AnalysisSpec;
  plot: SavedAnalysisPlot;
  warmup?: boolean;
  warmupTask?: CacheWarmupTask;
  onWarmupComplete?: (
    error?: string,
    detail?: string,
    disposition?: "ready" | "skipped",
  ) => void;
  allowGeneration?: boolean;
}) {
  const previewSpec = useMemo(() => specForSavedPlotView(baseSpec, plot), [baseSpec, plot]);
  const previewSignature = useMemo(() => savedPlotPreviewSignature(baseSpec, plot), [baseSpec, plot]);
  const qc = useQueryClient();
  const draftPreview = isDraftPreviewPlotId(plot.id);
  const [generationFailed, setGenerationFailed] = useState(false);
  const warmupReported = useRef(false);
  const renderedFresh = useRef(false);
  const rebuiltThumbnail = useRef(false);
  const queryScope = warmupQueryScope(warmup, warmupTask);
  const thumbnailQueryKey = scopedQueryKey(
    ["plot-thumbnail", analysisId, plot.id, previewSignature],
    queryScope,
  );
  const artifactQueryKey = scopedQueryKey(
    ["plot-artifact", analysisId, plot.id, previewSignature],
    queryScope,
  );
  const previewQueryKey = scopedQueryKey(
    ["saved-plot-preview", analysisId, plot.id, previewSignature, warmup ? "warmup" : "visible"],
    queryScope,
  );
  const thumbnail = useQuery({
    queryKey: thumbnailQueryKey,
    queryFn: async () => {
      if (draftPreview) {
        // Keep any client-rendered draft thumbnail; never ask the server.
        return (
          qc.getQueryData<PlotThumbnail>([
            ...thumbnailQueryKey,
          ]) ?? null
        );
      }
      return lookupPlotThumbnail(analysisId, plot.id, previewSignature);
    },
    staleTime: draftPreview ? Infinity : 60 * 60_000,
    refetchOnWindowFocus: !draftPreview,
    refetchOnReconnect: !draftPreview,
    retry: draftPreview ? false : 1,
  });
  // Spec 132.6 D2: the row thumbnail alone makes the plot prepared.
  const thumbnailReady = Boolean(thumbnail.data?.thumbnail);
  const artifact = useQuery({
    queryKey: artifactQueryKey,
    queryFn: async () => {
      if (draftPreview) {
        return (
          qc.getQueryData<PlotArtifact>([
            ...artifactQueryKey,
          ]) ?? null
        );
      }
      return lookupPlotArtifact(analysisId, plot.id, previewSignature);
    },
    enabled:
      thumbnail.isSuccess &&
      (thumbnail.data === null || (warmup && !thumbnailReady)),
    staleTime: draftPreview ? Infinity : 5 * 60_000,
    refetchOnWindowFocus: !draftPreview,
    refetchOnReconnect: !draftPreview,
    retry: draftPreview ? false : 1,
  });
  const preview = useQuery<
    | ComputeResult
    | DcirResult
    | StepsResult
    | ChargeabilityResult
    | RateCapabilityResult
  >({
    queryKey: previewQueryKey,
    queryFn: () =>
      plot.tab === "steps"
        ? post<StepsResult>(`/api/analyses/${analysisId}/steps`, {
            spec: previewSpec,
            background: warmup,
          })
        : plot.tab === "dcir"
        ? post<DcirResult>(`/api/analyses/${analysisId}/dcir`, {
            spec: previewSpec,
            background: warmup,
          })
        : plot.tab === "chargeability"
        ? post<ChargeabilityResult>(
            `/api/analyses/${analysisId}/chargeability`,
            {
              spec: previewSpec,
              background: warmup,
            }
          )
        : plot.tab === "crate"
        ? post<RateCapabilityResult>(
            `/api/analyses/${analysisId}/rate-capability`,
            {
              spec: previewSpec,
              background: warmup,
            }
          )
        : post<ComputeResult>(`/api/analyses/${analysisId}/compute`, {
            spec: previewSpec,
            background: warmup,
          }),
    // Warmup must not recompute plots that are already cached: the compute
    // only runs when neither a thumbnail nor a full artifact exists, exactly
    // like the visible path.
    enabled:
      (warmup || allowGeneration) &&
      thumbnail.isSuccess &&
      (thumbnail.data === null || (warmup && !thumbnailReady)) &&
      artifact.isSuccess &&
      artifact.data === null,
    staleTime: 5 * 60_000,
  });
  const traces = useMemo(
    () =>
      preview.data
        ? plot.tab === "steps"
          ? stepsTracesForResult(preview.data as StepsResult, previewSpec)
          : plot.tab === "dcir"
          ? dcirTracesForResult(preview.data as DcirResult, previewSpec)
          : plot.tab === "chargeability"
          ? chargeabilityTracesForResult(
              preview.data as ChargeabilityResult,
              previewSpec
            )
          : plot.tab === "crate"
          ? rateCapabilityTracesForResult(
              preview.data as RateCapabilityResult,
              previewSpec
            )
          : cycleTracesForResult(preview.data as ComputeResult, previewSpec)
        : [],
    [plot.tab, preview.data, previewSpec]
  );

  useEffect(() => {
    if (
      thumbnailReady ||
      artifact.data ||
      !preview.data ||
      traces.length === 0
    ) return;
    let cancelled = false;
    setGenerationFailed(false);
    const layout =
      plot.tab === "steps"
        ? stepsLayoutForSpec(previewSpec, traces)
        : plot.tab === "dcir"
        ? dcirLayoutForSpec(previewSpec, traces)
        : plot.tab === "chargeability"
        ? chargeabilityLayoutForSpec(
            previewSpec,
            preview.data as ChargeabilityResult,
            traces,
          )
        : plot.tab === "crate"
        ? rateCapabilityLayoutForSpec(
            previewSpec,
            preview.data as RateCapabilityResult,
            traces,
          )
        : cyclePlotLayout(preview.data as ComputeResult, previewSpec, traces);
    const figure = portableFigure(traces, layout);
    if (!figure) return;
    const summary =
      plot.tab === "steps"
        ? (preview.data as StepsResult).cell_series.map((series) => ({
            label: series.label,
            cycles: series.n_blocks,
            status: series.n_blocks > 0 ? "Visible" : "No matching blocks",
          }))
        : plot.tab === "dcir"
        ? (preview.data as DcirResult).cell_series.map((series) => ({
            label: series.label,
            cycles: series.n_measurements,
            status: series.n_measurements > 0 ? "Visible" : "No measurements",
          }))
        : plot.tab === "chargeability"
        ? (preview.data as ChargeabilityResult).cells.map((cell) => ({
            label: cell.cell_name,
            cycles: cell.match_count,
            status:
              cell.match_count > 0
                ? "Matched"
                : cell.status === "no_candidates"
                  ? "No candidates"
                  : "No matching event",
          }))
        : plot.tab === "crate"
        ? (preview.data as RateCapabilityResult).cells.map((cell) => {
            const points =
              cell.families.charge.point_count +
              cell.families.discharge.point_count;
            return {
              label: cell.cell_name,
              cycles: points,
              status: points > 0 ? "Matched" : "No sweep detected",
            };
          })
        : (preview.data as ComputeResult).cell_series.map((series) => ({
            label: series.label,
            cycles: series.metrics?.n_cycles ?? series.x.length,
            status: series.excluded ? "Hidden" : "Visible",
          }));
    queuedPortableArtifactImages(figure)
      .then(({ svg, thumbnail }) => {
        const generated: PlotArtifact = {
          signature: previewSignature,
          data_signature: preview.data?.data_signature,
          svg,
          thumbnail,
          figure,
          summary,
        };
        renderedFresh.current = true;
        return storePlotArtifactWithRetry(analysisId, plot.id, generated, warmupTask);
      })
      .then((stored) => {
        if (!cancelled) {
          if (stored.thumbnail) {
            qc.setQueryData(thumbnailQueryKey, {
              signature: previewSignature,
              thumbnail: stored.thumbnail,
              preview_thumbnail: stored.preview_thumbnail,
            });
          }
          qc.setQueryData(artifactQueryKey, stored);
        }
      })
      .catch((error) => {
        if (!cancelled) {
          setGenerationFailed(true);
          invalidateFailedArtifactQueries(
            qc,
            analysisId,
            plot.id,
            previewSignature,
            previewQueryRootForPlot(plot.tab),
          );
        }
        console.warn("Could not persist the saved plot preview", error);
      });
    return () => {
      cancelled = true;
    };
  }, [analysisId, artifact.data, plot.id, plot.tab, preview.data, previewSignature, previewSpec, qc, thumbnail.data, thumbnailReady, traces, warmup, warmupTask]);

  useEffect(() => {
    const current = artifact.data;
    if (thumbnailReady || !current) return;
    let cancelled = false;
    // The thumbnail embedded in an older full artifact belongs to that
    // artifact's renderer generation. A miss in the dedicated versioned
    // thumbnail cache means it must be rebuilt from the canonical SVG even
    // when the legacy artifact happens to contain an image.
    queuedPortableThumbnails(current.svg)
      .then(({ thumbnail }) => {
        const enriched = { ...current, thumbnail };
        rebuiltThumbnail.current = true;
        return storePlotArtifactWithRetry(analysisId, plot.id, enriched, warmupTask);
      })
      .then((stored) => {
        if (!cancelled && stored.thumbnail) {
          qc.setQueryData(thumbnailQueryKey, {
            signature: previewSignature,
            thumbnail: stored.thumbnail,
            preview_thumbnail: stored.preview_thumbnail,
          });
          qc.setQueryData(artifactQueryKey, stored);
        }
      })
      .catch((error) => {
        if (!cancelled) {
          setGenerationFailed(true);
          invalidateFailedArtifactQueries(
            qc,
            analysisId,
            plot.id,
            previewSignature,
            previewQueryRootForPlot(plot.tab),
          );
        }
        console.warn("Could not cache the plot thumbnail", error);
      });
    return () => {
      cancelled = true;
    };
  }, [analysisId, artifact.data, plot.id, previewSignature, qc, thumbnail.data, thumbnailReady, warmup, warmupTask]);

  const previewImage = thumbnail.data?.thumbnail ?? artifact.data?.thumbnail ??
    (artifact.data ? svgDataUrl(artifact.data.svg) : null);
  const generationDeferred =
    !warmup &&
    !allowGeneration &&
    thumbnail.isSuccess &&
    thumbnail.data === null &&
    artifact.isSuccess &&
    artifact.data === null;
  const previewPending =
    thumbnail.isLoading ||
    artifact.isLoading ||
    preview.isLoading ||
    generationDeferred ||
    (traces.length > 0 && !generationFailed);
  const showPreviewLoader = useDelayedFlag(previewPending);
  const waitingImage = useWaitingThumbnail({
    analysisId,
    plotId: plot.id,
    image: previewImage,
    pending: previewPending,
    lookupMissed: thumbnail.isSuccess && thumbnail.data === null,
    active: !warmup,
  });
  useEffect(() => {
    if (!warmup || warmupReported.current || !onWarmupComplete) return;
    // Shared resolver: a failed thumbnail/artifact lookup leaves the compute
    // query disabled, so without an explicit terminal state for it the task
    // never reports and stalls the whole warmup queue. See warmupCompletion.ts.
    const resolution = resolveWarmup({
      generationFailed,
      thumbnailReady,
      thumbnailErrored: thumbnail.isError,
      thumbnailError: thumbnail.error,
      artifactErrored: artifact.isError,
      artifactError: artifact.error,
      previewErrored: preview.isError,
      previewError: preview.error,
      previewSucceeded: preview.isSuccess,
      traceCount: traces.length,
      renderedFresh: renderedFresh.current,
      rebuiltThumbnail: rebuiltThumbnail.current,
    });
    if (resolution.status !== "done") return;
    warmupReported.current = true;
    onWarmupComplete(
      resolution.error,
      resolution.detail,
      resolution.disposition,
    );
  }, [
    artifact.error,
    artifact.isError,
    generationFailed,
    onWarmupComplete,
    preview.error,
    preview.isError,
    preview.isSuccess,
    thumbnail.error,
    thumbnail.isError,
    thumbnailReady,
    traces.length,
    warmup,
  ]);
  if (previewImage) return <PlotThumbnailImage src={previewImage} waiting={false} />;
  if (previewPending && waitingImage) return <PlotThumbnailImage src={waitingImage} waiting />;

  if (previewPending) {
    // A grid of saved plots would otherwise flash twenty loaders at once on a
    // warm cache. Hold the row height; only admit to loading if it drags.
    return <Center h={120}>{showPreviewLoader ? <Loader size={18} /> : null}</Center>;
  }
  if (traces.length === 0 || generationFailed) {
    return (
      <Center h={120}>
        <Text size="xs" c="dimmed">
          Preview unavailable
        </Text>
      </Center>
    );
  }
  return null;
}

export function SavedTimeCapacityPreview({
  analysisId,
  baseSpec,
  plot,
  warmup = false,
  warmupTask,
  onWarmupComplete,
  allowGeneration = true,
}: {
  analysisId: number;
  baseSpec: AnalysisSpec;
  plot: SavedAnalysisPlot;
  warmup?: boolean;
  warmupTask?: CacheWarmupTask;
  onWarmupComplete?: (
    error?: string,
    detail?: string,
    disposition?: "ready" | "skipped",
  ) => void;
  allowGeneration?: boolean;
}) {
  const previewSpec = useMemo(() => specForSavedPlotView(baseSpec, plot), [baseSpec, plot]);
  const previewSignature = useMemo(() => savedPlotPreviewSignature(baseSpec, plot), [baseSpec, plot]);
  const qc = useQueryClient();
  const draftPreview = isDraftPreviewPlotId(plot.id);
  const [generationFailed, setGenerationFailed] = useState(false);
  const warmupReported = useRef(false);
  const renderedFresh = useRef(false);
  const rebuiltThumbnail = useRef(false);
  const queryScope = warmupQueryScope(warmup, warmupTask);
  const thumbnailQueryKey = scopedQueryKey(
    ["plot-thumbnail", analysisId, plot.id, previewSignature],
    queryScope,
  );
  const artifactQueryKey = scopedQueryKey(
    ["plot-artifact", analysisId, plot.id, previewSignature],
    queryScope,
  );
  const previewQueryKey = scopedQueryKey(
    ["saved-time-preview", analysisId, plot.id, previewSignature, warmup ? "warmup" : "visible"],
    queryScope,
  );
  const thumbnail = useQuery({
    queryKey: thumbnailQueryKey,
    queryFn: async () => {
      if (draftPreview) {
        return (
          qc.getQueryData<PlotThumbnail>([
            ...thumbnailQueryKey,
          ]) ?? null
        );
      }
      return lookupPlotThumbnail(analysisId, plot.id, previewSignature);
    },
    staleTime: draftPreview ? Infinity : 60 * 60_000,
    refetchOnWindowFocus: !draftPreview,
    refetchOnReconnect: !draftPreview,
    retry: draftPreview ? false : 1,
  });
  // Spec 132.6 D2: the row thumbnail alone makes the plot prepared.
  const thumbnailReady = Boolean(thumbnail.data?.thumbnail);
  const artifact = useQuery({
    queryKey: artifactQueryKey,
    queryFn: async () => {
      if (draftPreview) {
        return (
          qc.getQueryData<PlotArtifact>([
            ...artifactQueryKey,
          ]) ?? null
        );
      }
      return lookupPlotArtifact(analysisId, plot.id, previewSignature);
    },
    enabled:
      thumbnail.isSuccess &&
      (thumbnail.data === null || (warmup && !thumbnailReady)),
    staleTime: draftPreview ? Infinity : 5 * 60_000,
    refetchOnWindowFocus: !draftPreview,
    refetchOnReconnect: !draftPreview,
    retry: draftPreview ? false : 1,
  });
  const preview = useQuery({
    queryKey: previewQueryKey,
    queryFn: ({ signal }) =>
      postTimeCapacity<TimeCapacityResult>(`/api/analyses/${analysisId}/time-capacity`, {
        spec: previewSpec,
        viewport_width: 1200,
        precision: "standard",
        compact: true,
        background: warmup,
      }, { signal }),
    // Warmup must not recompute plots that are already cached: the compute
    // only runs when neither a thumbnail nor a full artifact exists, exactly
    // like the visible path.
    enabled:
      (warmup || allowGeneration) &&
      thumbnail.isSuccess &&
      (thumbnail.data === null || (warmup && !thumbnailReady)) &&
      artifact.isSuccess &&
      artifact.data === null,
    staleTime: 5 * 60_000,
  });
  const previewVoltageChannels = timeCapacityConfig(previewSpec).voltage_channels;
  const previewResult = timeCapacityPreviewResult(preview.data, previewSpec);
  const selectedVoltageUnavailable = previewSpec.computation.time_capacity?.view !== "charge_balance" && voltageChannelsUnavailable(
    previewVoltageChannels,
    preview.data?.voltage_channels,
  );
  const traces = useMemo(
    () =>
      previewResult
        ? timeCapacityTracesForResult(previewResult, previewSpec)
        : [],
    [previewResult, previewSpec]
  );

  useEffect(() => {
    if (
      thumbnailReady ||
      artifact.data ||
      !preview.data ||
      traces.length === 0
    ) return;
    let cancelled = false;
    setGenerationFailed(false);
    const layout = timeCapacityLayout(preview.data, previewSpec, traces);
    const figure = portableFigure(traces, layout);
    if (!figure) return;
    const summary = preview.data.cell_traces.map((trace) => ({
      label: trace.label,
      cycles: new Set(trace.cycle.filter((cycle) => cycle !== null)).size,
      status: trace.excluded ? "Hidden" : "Visible",
    }));
    queuedPortableArtifactImages(figure)
      .then(({ svg, thumbnail }) => {
        const generated: PlotArtifact = {
          signature: previewSignature,
          data_signature: preview.data?.data_signature,
          svg,
          thumbnail,
          figure,
          summary,
        };
        renderedFresh.current = true;
        return storePlotArtifactWithRetry(analysisId, plot.id, generated, warmupTask);
      })
      .then((stored) => {
        if (!cancelled) {
          if (stored.thumbnail) {
            qc.setQueryData(thumbnailQueryKey, {
              signature: previewSignature,
              thumbnail: stored.thumbnail,
              preview_thumbnail: stored.preview_thumbnail,
            });
          }
          qc.setQueryData(artifactQueryKey, stored);
        }
      })
      .catch((error) => {
        if (!cancelled) {
          setGenerationFailed(true);
          invalidateFailedArtifactQueries(
            qc,
            analysisId,
            plot.id,
            previewSignature,
            previewQueryRootForPlot(plot.tab),
          );
        }
        console.warn("Could not persist the saved time/capacity preview", error);
      });
    return () => {
      cancelled = true;
    };
  }, [analysisId, artifact.data, plot.id, preview.data, previewSignature, previewSpec, qc, thumbnail.data, thumbnailReady, traces, warmup, warmupTask]);

  useEffect(() => {
    const current = artifact.data;
    if (thumbnailReady || !current) return;
    let cancelled = false;
    // See SavedPlotPreview: an artifact thumbnail is not proof that the
    // current dedicated thumbnail generation has been persisted.
    queuedPortableThumbnails(current.svg)
      .then(({ thumbnail }) => {
        const enriched = { ...current, thumbnail };
        rebuiltThumbnail.current = true;
        return storePlotArtifactWithRetry(analysisId, plot.id, enriched, warmupTask);
      })
      .then((stored) => {
        if (!cancelled && stored.thumbnail) {
          qc.setQueryData(thumbnailQueryKey, {
            signature: previewSignature,
            thumbnail: stored.thumbnail,
            preview_thumbnail: stored.preview_thumbnail,
          });
          qc.setQueryData(artifactQueryKey, stored);
        }
      })
      .catch((error) => {
        if (!cancelled) {
          setGenerationFailed(true);
          invalidateFailedArtifactQueries(
            qc,
            analysisId,
            plot.id,
            previewSignature,
            previewQueryRootForPlot(plot.tab),
          );
        }
        console.warn("Could not cache the time/capacity thumbnail", error);
      });
    return () => {
      cancelled = true;
    };
  }, [analysisId, artifact.data, plot.id, previewSignature, qc, thumbnail.data, thumbnailReady, warmup, warmupTask]);

  const previewImage = thumbnail.data?.thumbnail ?? artifact.data?.thumbnail ??
    (artifact.data ? svgDataUrl(artifact.data.svg) : null);
  const generationDeferred =
    !warmup &&
    !allowGeneration &&
    thumbnail.isSuccess &&
    thumbnail.data === null &&
    artifact.isSuccess &&
    artifact.data === null;
  const previewPending =
    thumbnail.isLoading ||
    artifact.isLoading ||
    preview.isLoading ||
    generationDeferred ||
    (traces.length > 0 && !generationFailed);
  const showPreviewLoader = useDelayedFlag(previewPending);
  const waitingImage = useWaitingThumbnail({
    analysisId,
    plotId: plot.id,
    image: previewImage,
    pending: previewPending,
    lookupMissed: thumbnail.isSuccess && thumbnail.data === null,
    active: !warmup,
  });
  useEffect(() => {
    if (!warmup || warmupReported.current || !onWarmupComplete) return;
    // Shared resolver: a failed thumbnail/artifact lookup leaves the compute
    // query disabled, so without an explicit terminal state for it the task
    // never reports and stalls the whole warmup queue. See warmupCompletion.ts.
    const resolution = resolveWarmup({
      generationFailed,
      thumbnailReady,
      thumbnailErrored: thumbnail.isError,
      thumbnailError: thumbnail.error,
      artifactErrored: artifact.isError,
      artifactError: artifact.error,
      previewErrored: preview.isError,
      previewError: preview.error,
      previewSucceeded: preview.isSuccess,
      traceCount: traces.length,
      renderedFresh: renderedFresh.current,
      rebuiltThumbnail: rebuiltThumbnail.current,
    });
     if (resolution.status !== "done") return;
     warmupReported.current = true;
     onWarmupComplete(
       resolution.error,
       selectedVoltageUnavailable
         ? voltageChannelsUnavailableMessage(previewVoltageChannels, preview.data?.voltage_channels)
         : resolution.detail,
       selectedVoltageUnavailable ? "skipped" : resolution.disposition,
     );
  }, [
    artifact.error,
    artifact.isError,
    generationFailed,
    onWarmupComplete,
    preview.error,
    preview.isError,
    preview.isSuccess,
    previewVoltageChannels,
    selectedVoltageUnavailable,
    thumbnail.error,
    thumbnail.isError,
    thumbnailReady,
    traces.length,
    warmup,
  ]);
  if (previewImage) return <PlotThumbnailImage src={previewImage} waiting={false} />;
  if (previewPending && waitingImage) return <PlotThumbnailImage src={waitingImage} waiting />;

  if (previewPending) {
    // A grid of saved plots would otherwise flash twenty loaders at once on a
    // warm cache. Hold the row height; only admit to loading if it drags.
    return <Center h={120}>{showPreviewLoader ? <Loader size={18} /> : null}</Center>;
  }
  if (traces.length === 0 || generationFailed) {
    return (
      <Center h={120}>
        <Text size="xs" c="dimmed">
          {selectedVoltageUnavailable
            ? voltageChannelsUnavailableMessage(previewVoltageChannels, preview.data?.voltage_channels)
            : "Preview unavailable"}
        </Text>
      </Center>
    );
  }
  return null;
}

export function CachedSavedPlotPreview({
  analysisId,
  baseSpec,
  plot,
}: {
  analysisId: number;
  baseSpec: AnalysisSpec;
  plot: SavedAnalysisPlot;
}) {
  const previewSignature = useMemo(
    () => savedPlotPreviewSignature(baseSpec, plot),
    [baseSpec, plot]
  );
  const thumbnail = useQuery({
    queryKey: ["plot-thumbnail", analysisId, plot.id, previewSignature],
    queryFn: () => lookupPlotThumbnail(analysisId, plot.id, previewSignature),
    staleTime: 60 * 60_000,
    retry: false,
  });

  if (thumbnail.data) {
    return (
      <Center className="cx-plot-thumbnail-frame" h={130}>
        <img
          className="cx-plot-thumbnail"
          src={thumbnail.data.thumbnail}
          alt=""
          style={{ maxWidth: "100%", maxHeight: 130, display: "block" }}
        />
      </Center>
    );
  }
  return (
    <Center h={120}>
      {thumbnail.isLoading ? (
        <Loader size={18} />
      ) : (
        <Text size="xs" c="dimmed">
          Preview will be prepared on export
        </Text>
      )}
    </Center>
  );
}

type PortablePlotSnapshot = {
  id: string;
  name: string;
  subtitle: string;
  description: string | null;
  tab: AnalysisTabKey;
  figure: PortableFigure | null;
  svg: string | null;
  summary: PortableSummaryRow[];
  /** Server-owned identity of the exact scientific data in this snapshot. */
  data_signature: string | null;
  /** Saved-plot revision used to bind the snapshot to the requested view. */
  plot_revision: string | null;
};

function requireDataSignature(result: { data_signature?: string }): string {
  return portableResultDataSignature(result.data_signature);
}

function snapshotPlotRevision(
  view: { modified_at?: string } | Record<string, unknown>,
): string | null {
  return typeof view.modified_at === "string" ? view.modified_at : null;
}

function portableFigure(
  traces: Plotly.Data[],
  layout: Partial<Plotly.Layout>
): PortablePlotSnapshot["figure"] {
  const responsiveLayout = { ...layout, autosize: true } as Record<string, unknown>;
  delete responsiveLayout.width;
  return JSON.parse(
    JSON.stringify({
      data: withoutCyclePointSelectionMetadata(traces),
      layout: responsiveLayout,
      config: { displaylogo: false, responsive: true },
    })
  ) as NonNullable<PortablePlotSnapshot["figure"]>;
}

async function savedRowThumbnail(svg: string): Promise<string> {
  // The saved-plot list is deliberately compact and wide. It is derived from
  // the canonical portable SVG, so this path is cheap when only the small
  // row image needs rebuilding.
  return rasterThumbnail(svg, ROW_THUMBNAIL.width, ROW_THUMBNAIL.height, ROW_THUMBNAIL.fontFloor);
}

/** The portable SVG and row thumbnail, fast when exact (Spec 132.3 P4). */
async function portableSvgAndRowThumbnail(
  figure: NonNullable<PortablePlotSnapshot["figure"]>
): Promise<{ svg: string; thumbnail: string }> {
  const fast = await fastPlotImages(figure, PORTABLE_SIZE, ROW_THUMBNAIL, true).catch(() => null);
  if (fast?.svg) return { svg: fast.svg, thumbnail: fast.thumbnail };
  const svg = await portableSvg(figure);
  // Spec 132.5: a fast thumbnail without a portable SVG (its legend could
  // differ) is still exact, because thumbnails have no legend.
  return { svg, thumbnail: fast?.thumbnail ?? (await savedRowThumbnail(svg)) };
}

// Plotly image export is synchronous-heavy even though it returns a promise.
// Serializing thumbnail work prevents several saved plots from blocking the UI
// at the same time when a tab is opened for the first time.
let portableSvgQueue: Promise<void> = Promise.resolve();

function queuedPortableArtifactImages(
  figure: NonNullable<PortablePlotSnapshot["figure"]>
): Promise<{ svg: string; thumbnail: string }> {
  const task = portableSvgQueue.then(async () => {
    // Spec 122: a plot that is opening gets its frames first; this runs once it is on screen.
    await whenPlotOpeningsSettle();
    await afterPaint();
    // Spec 132.6 D2: the hover thumbnail is made on first hover, not here.
    return portableSvgAndRowThumbnail(figure);
  });
  portableSvgQueue = task.then(
    () => undefined,
    () => undefined
  );
  return task;
}

function queuedPortableThumbnails(svg: string): Promise<{ thumbnail: string }> {
  const task = portableSvgQueue.then(async () => {
    await whenPlotOpeningsSettle();
    await afterPaint();
    return { thumbnail: await savedRowThumbnail(svg) };
  });
  portableSvgQueue = task.then(
    () => undefined,
    () => undefined
  );
  return task;
}

async function storePlotArtifactWithRetry(
  analysisId: number,
  plotId: string,
  artifact: PlotArtifact,
  warmupTask?: CacheWarmupTask,
): Promise<PlotArtifact> {
  // Draft cards keep thumbnails in React Query only; posting `__draft__:*`
  // always 404s (not in saved_plots) and previously retry-stormed the API.
  if (isDraftPreviewPlotId(plotId)) return artifact;
  const expectedDataSignature = artifactDataSignatureForWrite(
    artifact.data_signature,
    warmupTask?.expected_data_signature,
  );
  const delays = [0, 800, 1600, 2600];
  let lastError: unknown = null;
  for (const delay of delays) {
    if (delay > 0) await new Promise((resolve) => window.setTimeout(resolve, delay));
    try {
      const stored = await post<PlotArtifact>(
        `/api/analyses/${analysisId}/plot-artifacts/${encodeURIComponent(plotId)}`,
        {
          ...artifact,
          warmup_task_id: warmupTask?.id,
          expected_data_signature: expectedDataSignature,
          expected_analysis_modified_at: warmupTask?.analysis_modified_at,
        }
      );
      if (!serverArtifactMatchesExpectedData(expectedDataSignature, stored.data_signature)) {
        throw new Error("The server returned a mismatched scientific artifact identity.");
      }
      return stored;
    } catch (error) {
      lastError = error;
      if (!(error instanceof ApiError) || error.status !== 404) throw error;
    }
  }
  throw lastError;
}

export async function buildPortablePlotSnapshots(
  analysisId: number,
  baseSpec: AnalysisSpec,
  analysisTitle: string,
  selectedPlotIds: string[],
  onProgress?: (completed: number, total: number, stage: string) => void,
): Promise<PortablePlotSnapshot[]> {
  const saved = baseSpec.saved_plots ?? [];
  const views =
    saved.length > 0
      ? saved.filter((plot) => selectedPlotIds.includes(plot.id))
      : [
          {
            id: "current",
            tab: "cycles" as AnalysisTabKey,
            name: analysisTitle,
            subtitle: "Current analysis view",
            description: null,
          },
        ].filter((plot) => selectedPlotIds.includes(plot.id));

  const snapshots: PortablePlotSnapshot[] = [];
  for (let index = 0; index < views.length; index += 1) {
      const view = views[index];
      onProgress?.(index, views.length, `Preparing ${view.name}`);
      const viewSpec =
        "selection" in view
          ? specForSavedPlotView(baseSpec, view as SavedAnalysisPlot)
          : clone(baseSpec);
      const artifactSignature =
        "selection" in view
          ? savedPlotPreviewSignature(baseSpec, view as SavedAnalysisPlot)
          : null;
      let cachedArtifact: PlotArtifact | null = null;
      if (artifactSignature) {
        try {
          cachedArtifact = await post<PlotArtifact>(
            `/api/analyses/${analysisId}/plot-artifacts/${encodeURIComponent(view.id)}/lookup`,
            { signature: artifactSignature }
          );
        } catch (error) {
          if (!(error instanceof ApiError) || error.status !== 404) throw error;
        }
      }
      if (cachedArtifact) {
        snapshots.push({
          id: view.id,
          name: view.name,
          subtitle: view.subtitle,
          description: view.description,
          tab: view.tab,
          figure: cachedArtifact.figure,
          svg: cachedArtifact.svg,
          summary: cachedArtifact.summary,
          data_signature: cachedArtifact.data_signature ?? null,
          plot_revision: snapshotPlotRevision(view),
        });
        onProgress?.(index + 1, views.length, `Prepared ${view.name}`);
        continue;
      }
      if (view.tab === "time_capacity") {
        const job = await post<BackgroundJob>(`/api/analyses/${analysisId}/compute-jobs`, {
          kind: "time_capacity",
          spec: viewSpec,
        });
        const result = await postTimeCapacity<TimeCapacityResult>(
          `/api/analyses/${analysisId}/time-capacity`,
          {
            spec: viewSpec,
            job_id: job.id,
            viewport_width: 1200,
            precision: "standard",
            compact: true,
          }
        );
        const previewResult = timeCapacityPreviewResult(result, viewSpec);
        const traces = previewResult
          ? timeCapacityTracesForResult(previewResult, viewSpec)
          : [];
        const layout = timeCapacityLayout(result, viewSpec, traces);
        const figure = traces.length ? portableFigure(traces, layout) : null;
        const images = figure ? await queuedPortableArtifactImages(figure) : null;
        const svg = images?.svg ?? null;
        const summary = result.cell_traces.map((trace) => ({
          label: trace.label,
          cycles: new Set(trace.cycle.filter((cycle) => cycle !== null)).size,
          status: trace.excluded ? "Hidden" : "Visible",
        }));
        if (svg && figure && artifactSignature) {
          try {
            await post<PlotArtifact>(
              `/api/analyses/${analysisId}/plot-artifacts/${encodeURIComponent(view.id)}`,
              {
                signature: artifactSignature,
                expected_data_signature: requireDataSignature(result),
                svg,
                thumbnail: images?.thumbnail ?? null,
                figure,
                summary,
              }
            );
          } catch (error) {
            throw error;
          }
        }
        snapshots.push({
          id: view.id,
          name: view.name,
          subtitle: view.subtitle,
          description: view.description,
          tab: view.tab,
          figure,
          svg,
          summary,
          data_signature: requireDataSignature(result),
          plot_revision: snapshotPlotRevision(view),
        });
        onProgress?.(index + 1, views.length, `Prepared ${view.name}`);
        continue;
      }
      if (view.tab === "cycles") {
        const job = await post<BackgroundJob>(`/api/analyses/${analysisId}/compute-jobs`, {
          kind: "cycles",
          spec: viewSpec,
        });
        const result = await post<ComputeResult>(
          `/api/analyses/${analysisId}/compute`,
          { spec: viewSpec, job_id: job.id }
        );
        const traces = cycleTracesForResult(result, viewSpec);
        const layout = cyclePlotLayout(result, viewSpec, traces);
        const figure = traces.length ? portableFigure(traces, layout) : null;
        const images = figure ? await queuedPortableArtifactImages(figure) : null;
        const svg = images?.svg ?? null;
        const summary = result.cell_series.map((series) => ({
          label: series.label,
          cycles: series.metrics?.n_cycles ?? series.x.length,
          status: series.excluded ? "Hidden" : "Visible",
        }));
        if (svg && figure && artifactSignature) {
          try {
            await post<PlotArtifact>(
              `/api/analyses/${analysisId}/plot-artifacts/${encodeURIComponent(view.id)}`,
              {
                signature: artifactSignature,
                expected_data_signature: requireDataSignature(result),
                svg,
                thumbnail: images?.thumbnail ?? null,
                figure,
                summary,
              }
            );
          } catch (error) {
            throw error;
          }
        }
        snapshots.push({
          id: view.id,
          name: view.name,
          subtitle: view.subtitle,
          description: view.description,
          tab: view.tab,
          figure,
          svg,
          summary,
          data_signature: requireDataSignature(result),
          plot_revision: snapshotPlotRevision(view),
        });
        onProgress?.(index + 1, views.length, `Prepared ${view.name}`);
        continue;
      }
      if (view.tab === "steps") {
        const job = await post<BackgroundJob>(`/api/analyses/${analysisId}/compute-jobs`, {
          kind: "steps",
          spec: viewSpec,
        });
        const result = await post<StepsResult>(
          `/api/analyses/${analysisId}/steps`,
          { spec: viewSpec, job_id: job.id }
        );
        const traces = stepsTracesForResult(result, viewSpec);
        const layout = stepsLayoutForSpec(viewSpec, traces);
        const figure = traces.length ? portableFigure(traces, layout) : null;
        const images = figure ? await queuedPortableArtifactImages(figure) : null;
        const svg = images?.svg ?? null;
        const summary = result.cell_series.map((series) => ({
          label: series.label,
          cycles: series.n_blocks,
          status: series.n_blocks > 0 ? "Visible" : "No matching blocks",
        }));
        if (svg && figure && artifactSignature) {
          try {
            await post<PlotArtifact>(
              `/api/analyses/${analysisId}/plot-artifacts/${encodeURIComponent(view.id)}`,
              {
                signature: artifactSignature,
                expected_data_signature: requireDataSignature(result),
                svg,
                thumbnail: images?.thumbnail ?? null,
                figure,
                summary,
              }
            );
          } catch (error) {
            throw error;
          }
        }
        snapshots.push({
          id: view.id,
          name: view.name,
          subtitle: view.subtitle,
          description: view.description,
          tab: view.tab,
          figure,
          svg,
          summary,
          data_signature: requireDataSignature(result),
          plot_revision: snapshotPlotRevision(view),
        });
        onProgress?.(index + 1, views.length, `Prepared ${view.name}`);
        continue;
      }
      if (view.tab === "dcir") {
        const job = await post<BackgroundJob>(`/api/analyses/${analysisId}/compute-jobs`, {
          kind: "dcir",
          spec: viewSpec,
        });
        const result = await post<DcirResult>(
          `/api/analyses/${analysisId}/dcir`,
          { spec: viewSpec, job_id: job.id }
        );
        const traces = dcirTracesForResult(result, viewSpec);
        const layout = dcirLayoutForSpec(viewSpec, traces);
        const figure = traces.length ? portableFigure(traces, layout) : null;
        const images = figure ? await queuedPortableArtifactImages(figure) : null;
        const svg = images?.svg ?? null;
        const summary = result.cell_series.map((series) => ({
          label: series.label,
          cycles: series.n_measurements,
          status: series.n_measurements > 0 ? "Visible" : "No measurements",
        }));
        if (svg && figure && artifactSignature) {
          try {
            await post<PlotArtifact>(
              `/api/analyses/${analysisId}/plot-artifacts/${encodeURIComponent(view.id)}`,
              {
                signature: artifactSignature,
                expected_data_signature: requireDataSignature(result),
                svg,
                thumbnail: images?.thumbnail ?? null,
                figure,
                summary,
              }
            );
          } catch (error) {
            throw error;
          }
        }
        snapshots.push({
          id: view.id,
          name: view.name,
          subtitle: view.subtitle,
          description: view.description,
          tab: view.tab,
          figure,
          svg,
          summary,
          data_signature: requireDataSignature(result),
          plot_revision: snapshotPlotRevision(view),
        });
        onProgress?.(index + 1, views.length, `Prepared ${view.name}`);
        continue;
      }
      if (view.tab === "chargeability") {
        const job = await post<BackgroundJob>(
          `/api/analyses/${analysisId}/compute-jobs`,
          {
            kind: "chargeability",
            spec: viewSpec,
          }
        );
        const result = await post<ChargeabilityResult>(
          `/api/analyses/${analysisId}/chargeability`,
          { spec: viewSpec, job_id: job.id }
        );
        const traces = chargeabilityTracesForResult(result, viewSpec);
        const layout = chargeabilityLayoutForSpec(viewSpec, result, traces);
        const figure = traces.length ? portableFigure(traces, layout) : null;
        const images = figure ? await queuedPortableArtifactImages(figure) : null;
        const svg = images?.svg ?? null;
        const summary = result.cells.map((cell) => ({
          label: cell.cell_name,
          cycles: cell.match_count,
          status:
            cell.match_count > 0
              ? "Matched"
              : cell.status === "no_candidates"
                ? "No candidates"
                : "No matching event",
        }));
        if (svg && figure && artifactSignature) {
          try {
            await post<PlotArtifact>(
              `/api/analyses/${analysisId}/plot-artifacts/${encodeURIComponent(view.id)}`,
              {
                signature: artifactSignature,
                expected_data_signature: requireDataSignature(result),
                svg,
                thumbnail: images?.thumbnail ?? null,
                figure,
                summary,
              }
            );
          } catch (error) {
            throw error;
          }
        }
        snapshots.push({
          id: view.id,
          name: view.name,
          subtitle: view.subtitle,
          description: view.description,
          tab: view.tab,
          figure,
          svg,
          summary,
          data_signature: requireDataSignature(result),
          plot_revision: snapshotPlotRevision(view),
        });
        onProgress?.(index + 1, views.length, `Prepared ${view.name}`);
        continue;
      }
      if (view.tab === "crate") {
        const job = await post<BackgroundJob>(
          `/api/analyses/${analysisId}/compute-jobs`,
          {
            kind: "rate_capability",
            spec: viewSpec,
          }
        );
        const result = await post<RateCapabilityResult>(
          `/api/analyses/${analysisId}/rate-capability`,
          { spec: viewSpec, job_id: job.id }
        );
        const traces = rateCapabilityTracesForResult(result, viewSpec);
        const layout = rateCapabilityLayoutForSpec(viewSpec, result, traces);
        const figure = traces.length ? portableFigure(traces, layout) : null;
        const images = figure ? await queuedPortableArtifactImages(figure) : null;
        const svg = images?.svg ?? null;
        const summary = result.cells.map((cell) => {
          const points =
            cell.families.charge.point_count +
            cell.families.discharge.point_count;
          return {
            label: cell.cell_name,
            cycles: points,
            status: points > 0 ? "Matched" : "No sweep detected",
          };
        });
        if (svg && figure && artifactSignature) {
          try {
            await post<PlotArtifact>(
              `/api/analyses/${analysisId}/plot-artifacts/${encodeURIComponent(view.id)}`,
              {
                signature: artifactSignature,
                expected_data_signature: requireDataSignature(result),
                svg,
                thumbnail: images?.thumbnail ?? null,
                figure,
                summary,
              }
            );
          } catch (error) {
            throw error;
          }
        }
        snapshots.push({
          id: view.id,
          name: view.name,
          subtitle: view.subtitle,
          description: view.description,
          tab: view.tab,
          figure,
          svg,
          summary,
          data_signature: requireDataSignature(result),
          plot_revision: snapshotPlotRevision(view),
        });
        onProgress?.(index + 1, views.length, `Prepared ${view.name}`);
        continue;
      }
      snapshots.push({
        id: view.id,
        name: view.name,
        subtitle: view.subtitle,
        description: view.description,
        tab: view.tab,
        figure: null,
        svg: null,
        summary: [],
        data_signature: null,
        plot_revision: snapshotPlotRevision(view),
      });
      onProgress?.(index + 1, views.length, `Prepared ${view.name}`);
  }
  return snapshots;
}
