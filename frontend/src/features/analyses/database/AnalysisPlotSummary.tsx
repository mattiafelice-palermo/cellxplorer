import {
  Box,
  Group,
  Popover,
  Stack,
  Text,
  UnstyledButton,
} from "@mantine/core";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";

import { ApiError, get, post, type AnalysisSavedPlotSummary } from "../../../api";
import type { PortableFigure } from "../editor/artifacts/plotImages";
import { normalizeCachedPlotThumbnailResponse } from "../editor/policies/plotThumbnailResponsePolicy";

export type AnalysisPlotPreviewSource = {
  id: number;
  title: string;
  saved_plots: AnalysisSavedPlotSummary[];
  modified_at?: string | null;
  sources_changed?: boolean;
};

function humanize(value: string): string {
  if (!value) return "Unspecified";
  const words = value.replace(/_/g, " ");
  return `${words.charAt(0).toUpperCase()}${words.slice(1)}`;
}

function formatTab(value: string): string {
  if (value === "time_capacity") return "Time / capacity";
  if (value === "c_rate") return "C-rate";
  return humanize(value);
}

function plotArtifactUrl(analysisId: number, plotId: string, path: string): string {
  return `/api/analyses/${analysisId}/plot-artifacts/${encodeURIComponent(plotId)}/${path}`;
}

async function latestThumbnail(
  analysisId: number,
  plotId: string,
  variant: "saved" | "preview",
) {
  try {
    const response = await get<{
      thumbnail: string;
      data_signature?: string;
      plot_modified_at?: string | null;
    }>(plotArtifactUrl(analysisId, plotId, `thumbnail/latest?variant=${variant}`));
    return normalizeCachedPlotThumbnailResponse(response);
  } catch (error) {
    // A changed source or saved-plot revision makes the previous asset
    // unavailable. Resolve that state to null so React Query cannot keep
    // rendering the old image after the server returns 404.
    if (error instanceof ApiError && error.status === 404) {
      return normalizeCachedPlotThumbnailResponse(undefined, 404);
    }
    throw error;
  }
}

/**
 * Spec 132.6 D2: make a plot's hover thumbnail on first hover, from the
 * stored figure of its current data, and store it next to its row thumbnail.
 * Null when no figure is stored for the current data, or the data changed
 * while drawing.
 */
async function makeHoverThumbnail(analysisId: number, plotId: string): Promise<string | null> {
  let found: { record: string; data_signature: string; figure: PortableFigure };
  try {
    found = await get(plotArtifactUrl(analysisId, plotId, "figure/latest"));
  } catch (error) {
    if (error instanceof ApiError && error.status === 404) return null;
    throw error;
  }
  const { hoverPreviewThumbnail } = await import("../editor/artifacts/hoverThumbnail");
  const image = await hoverPreviewThumbnail(found.figure);
  try {
    await post(plotArtifactUrl(analysisId, plotId, "preview-thumbnail"), {
      record: found.record,
      data_signature: found.data_signature,
      preview_thumbnail: image,
    });
  } catch (error) {
    if (error instanceof ApiError && error.status === 409) return null;
    throw error;
  }
  return image;
}

function CachedPlotThumbnail({
  analysisId,
  plotId,
  analysisModifiedAt,
  sourcesChanged,
}: {
  analysisId: number;
  plotId: string;
  analysisModifiedAt?: string | null;
  sourcesChanged?: boolean;
}) {
  const qc = useQueryClient();
  const queryKey = [
    "analysis-database-thumbnail",
    analysisId,
    plotId,
    analysisModifiedAt ?? null,
    Boolean(sourcesChanged),
  ];
  const thumbnail = useQuery({
    queryKey,
    queryFn: () => latestThumbnail(analysisId, plotId, "preview"),
    staleTime: Infinity,
    retry: false,
    refetchInterval: (query) => query.state.data?.thumbnail ? false : 3_000,
  });
  const missing = thumbnail.isSuccess && !thumbnail.data?.thumbnail;
  const made = useQuery({
    queryKey: [...queryKey, "made"],
    queryFn: async () => {
      const image = await makeHoverThumbnail(analysisId, plotId);
      if (image) {
        // An in-flight poll must not overwrite the made image with its miss.
        await qc.cancelQueries({ queryKey, exact: true });
        qc.setQueryData(queryKey, { thumbnail: image });
      }
      return image;
    },
    enabled: missing,
    staleTime: Infinity,
    retry: false,
    // A failed drawing is not retried while the panel stays open (review M2).
    refetchInterval: (query) =>
      query.state.data || query.state.status === "error" ? false : 3_000,
  });
  // The row thumbnail: shown in the waiting look while the hover one is
  // drawn, and as the image itself when no figure is stored to draw from.
  const row = useQuery({
    queryKey: [...queryKey, "row"],
    queryFn: () => latestThumbnail(analysisId, plotId, "saved"),
    enabled: missing && !made.data,
    staleTime: Infinity,
    retry: false,
  });
  const image = thumbnail.data?.thumbnail ?? made.data ?? null;
  const drawing = missing && made.data === undefined && !made.isError;
  const fallback = image ? null : row.data?.thumbnail ?? null;
  if (image || fallback) {
    return (
      <Box
        className="cx-plot-thumbnail-frame"
        w="100%"
        h="100%"
        aria-busy={!image && drawing ? true : undefined}
        style={{ display: "grid", placeItems: "center" }}
      >
        <Box
          component="img"
          className={!image && drawing ? "cx-plot-thumbnail cx-plot-thumbnail-waiting" : "cx-plot-thumbnail"}
          src={image ?? fallback ?? undefined}
          alt="Cached plot preview"
          maw="100%"
          mah="100%"
          style={{ display: "block" }}
        />
      </Box>
    );
  }
  return (
    <Text size="xs" c="dimmed" ta="center">
      {thumbnail.isLoading || drawing ? "Loading preview..." : "Preview not cached"}
    </Text>
  );
}

const PLOT_HOVER_OPEN_DELAY_MS = 160;
const PLOT_HOVER_CLOSE_DELAY_MS = 120;

/**
 * Shared saved-plot count and hover preview used by the Analysis Database and
 * Projects explorer. Keep the two surfaces on this component so their plot
 * ordering, 4:3 preview asset, loading state, and open behavior cannot drift.
 */
export function AnalysisPlotSummary<T extends AnalysisPlotPreviewSource>({
  analysis,
  onOpenPlot,
}: {
  analysis: T;
  onOpenPlot: (analysis: T, plot: AnalysisSavedPlotSummary, background: boolean) => void;
}) {
  const plots = analysis.saved_plots ?? [];
  const count = plots.length;
  const [opened, setOpened] = useState(false);
  const [hoveredPlotId, setHoveredPlotId] = useState(plots[0]?.id ?? null);
  const timerRef = useRef<number | null>(null);

  const clearTimer = () => {
    if (timerRef.current !== null) {
      window.clearTimeout(timerRef.current);
      timerRef.current = null;
    }
  };

  useEffect(() => clearTimer, []);

  if (!count) return <Text size="sm" c="dimmed">No plots</Text>;

  const scheduleOpen = () => {
    clearTimer();
    if (opened) return;
    timerRef.current = window.setTimeout(() => {
      timerRef.current = null;
      setOpened(true);
    }, PLOT_HOVER_OPEN_DELAY_MS);
  };

  const cancelClose = () => {
    clearTimer();
  };

  const scheduleClose = () => {
    clearTimer();
    if (!opened) return;
    timerRef.current = window.setTimeout(() => {
      timerRef.current = null;
      setOpened(false);
    }, PLOT_HOVER_CLOSE_DELAY_MS);
  };

  const targetButton = (
    <UnstyledButton
      onClick={(event) => event.stopPropagation()}
      onMouseEnter={opened ? cancelClose : scheduleOpen}
      onMouseLeave={opened ? scheduleClose : clearTimer}
      onFocus={scheduleOpen}
      onBlur={scheduleClose}
    >
      <Text size="sm" td="underline" style={{ textDecorationStyle: "dotted" }}>
        {count} plot{count === 1 ? "" : "s"}
      </Text>
    </UnstyledButton>
  );

  if (!opened) return targetButton;

  const hoveredPlot = plots.find((plot) => plot.id === hoveredPlotId) ?? plots[0];
  return (
    <Popover
      opened={opened}
      onChange={setOpened}
      width={760}
      shadow="md"
      position="right"
      withinPortal
      trapFocus={false}
    >
      <Popover.Target>{targetButton}</Popover.Target>
      <Popover.Dropdown onMouseEnter={cancelClose} onMouseLeave={scheduleClose}>
        <Group align="stretch" gap="md" wrap="nowrap">
          <Stack gap={4} w={330} mah={330} style={{ overflowY: "auto" }}>
            {plots.map((plot) => (
              <UnstyledButton
                key={plot.id}
                p="xs"
                onMouseEnter={() => setHoveredPlotId(plot.id)}
                onFocus={() => setHoveredPlotId(plot.id)}
                onClick={(event) => {
                  event.stopPropagation();
                  onOpenPlot(analysis, plot, event.ctrlKey || event.metaKey);
                }}
                style={{
                  borderRadius: 5,
                  background:
                    hoveredPlot?.id === plot.id
                      ? "light-dark(var(--mantine-primary-color-0), var(--mantine-primary-color-9))"
                      : undefined,
                }}
              >
                <Text size="sm" fw={600}>{plot.name}</Text>
                <Text size="xs" c="dimmed">
                  {formatTab(plot.tab)} - {plot.subtitle || humanize(plot.quantity)}
                </Text>
              </UnstyledButton>
            ))}
          </Stack>
          <Box w={390} style={{ flexShrink: 0 }}>
            <Box
              bg="light-dark(var(--mantine-color-gray-0), var(--mantine-color-dark-6))"
              style={{
                aspectRatio: "4 / 3",
                display: "grid",
                placeItems: "center",
                overflow: "hidden",
              }}
            >
              {hoveredPlot ? (
                <CachedPlotThumbnail
                  analysisId={analysis.id}
                  plotId={hoveredPlot.id}
                  analysisModifiedAt={analysis.modified_at}
                  sourcesChanged={analysis.sources_changed}
                />
              ) : null}
            </Box>
            <Text size="xs" c="dimmed" mt={6} truncate>{hoveredPlot?.name}</Text>
          </Box>
        </Group>
      </Popover.Dropdown>
    </Popover>
  );
}
