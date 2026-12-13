import { Alert, Badge, Button, Group, Loader, Paper, Stack, Text } from "@mantine/core";
import { useReducedMotion } from "@mantine/hooks";
import { useQuery } from "@tanstack/react-query";
import { useMemo } from "react";
import { get, type AnalysisSpec, type TimeCapacityResult } from "../../../api";
import Plot, { type PreviousFigure } from "../../../components/Plot";
import { timeCapacityLayout, timeCapacityTracesForResult } from "./families/time-capacity/TimeCapacityPlotCard";

type Previous = { revision: string; svg?: string; overview?: TimeCapacityResult };

/** Separate read-only surface. No live queries, navigation, save or export handlers. */
export function PreviousAnalysisPlot({
  analysisId, plotId, title, name, spec, retained, failed, retry,
}: {
  analysisId: number;
  plotId?: string;
  title: string;
  name?: string;
  spec: AnalysisSpec;
  retained: PreviousFigure | null;
  failed: boolean;
  retry: () => void;
}) {
  const reducedMotion = useReducedMotion();
  const lookup = useQuery({
    queryKey: ["previous-plot", analysisId, plotId],
    queryFn: ({ signal }) => get<{ previous: Previous | null }>(
      `/api/analyses/${analysisId}/previous-plot/${encodeURIComponent(plotId!)}`, { signal }),
    enabled: !retained && Boolean(plotId),
    gcTime: 0,
    staleTime: Infinity,
    retry: false,
  });
  const previous = lookup.data?.previous;
  const figure = useMemo(() => {
    if (retained) return retained;
    if (!previous?.overview) return null;
    const data = timeCapacityTracesForResult(previous.overview, spec);
    return data.length ? { data, layout: timeCapacityLayout(previous.overview, spec, data) } : null;
  }, [retained, previous, spec]);
  const showing = Boolean(figure || previous?.svg);
  return (
    <Paper withBorder p="md" radius="sm" data-previous-results={showing || undefined}>
      <Stack gap="sm">
        <Group justify="space-between" gap="xs">
          <Text fw={600}>{title}{name ? ` · ${name}` : ""}</Text>
          <Group role="status" gap="xs">
            <Badge variant="light" color={failed ? "orange" : "blue"} size="lg"
              leftSection={!failed && !reducedMotion ? <Loader size={12} /> : undefined}>
              {failed ? "Update paused" : "Updating"}
            </Badge>
            <Text size="sm">{showing ? "Previous results · Read-only" :
              failed ? "No verified result available" : "Preparing updated source data…"}</Text>
          </Group>
        </Group>
        {failed && (
          <Alert color="orange" title="Source data could not be verified">
            <Group gap="sm">
              <Text size="sm">Check and update the affected sources in the Cell Database, then retry. Your edits are still here.</Text>
              <Button size="compact-sm" variant="light" onClick={retry}>Retry</Button>
            </Group>
          </Alert>
        )}
        {figure ? (
          <Plot {...figure} style={{ width: "100%" }} config={{ displayModeBar: false, staticPlot: true, responsive: true }} />
        ) : previous?.svg ? (
          <img alt="Previous complete plot" style={{ width: "100%", maxHeight: "70vh", objectFit: "contain" }}
            src={`data:image/svg+xml;charset=utf-8,${encodeURIComponent(previous.svg)}`} />
        ) : null}
      </Stack>
    </Paper>
  );
}
