// Spec 126.12: the live figure in the Watch panel, drawn with Plotly from the task's latest result by
// the same family builders as its saved-plot export. It never changes the task.
import { Alert, Text } from "@mantine/core";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { useMemo } from "react";

import { getMcpTaskFigure } from "../../api";
import Plot from "../../components/Plot";
import { specForSavedPlotView } from "../analyses/editor/policies/analysisPlotPolicy";
import { watchSourceFor } from "./mcpFamilySource";
import { watchFigureKey } from "./mcpVisibilityPolicy";

const FIGURE_HEIGHT = 340;

export default function WatchFigure({ taskId, plotKey, revision }: { taskId: string; plotKey: string; revision: number }) {
  // Keyed by revision: the figure is fetched and rebuilt only when the assistant changes the task.
  const figure = useQuery({
    queryKey: watchFigureKey(taskId, plotKey, revision),
    queryFn: () => getMcpTaskFigure(taskId, plotKey),
    staleTime: Number.POSITIVE_INFINITY,
    retry: false,
    placeholderData: keepPreviousData,
  });
  const built = useMemo(() => {
    const data = figure.data;
    if (!data || !data.figure_available || !data.spec || !data.plot) return null;
    try {
      const source = watchSourceFor(data.family, data.result, specForSavedPlotView(data.spec, data.plot));
      return { source, error: null as string | null };
    } catch (error) {
      return { source: null, error: error instanceof Error ? error.message : "The figure could not be drawn." };
    }
  }, [figure.data]);
  if (figure.isError && !figure.data) {
    return <Alert color="orange" p="xs">{figure.error instanceof Error ? figure.error.message : "The figure could not be drawn."}</Alert>;
  }
  if (!figure.data) return <Text size="xs" c="dimmed">Drawing the figure...</Text>;
  if (!figure.data.figure_available) return <Text size="xs" c="dimmed">{figure.data.reason ?? "No figure is available for this plot yet."}</Text>;
  if (built?.error) return <Alert color="orange" p="xs">{built.error}</Alert>;
  if (!built?.source || built.source.traces.length === 0) {
    return <Text size="xs" c="dimmed">{built?.source?.emptyReason ?? "There is nothing to draw for these settings."}</Text>;
  }
  return (
    <Plot
      data={built.source.traces}
      layout={{ ...built.source.layout, autosize: true, width: undefined, height: FIGURE_HEIGHT }}
      config={{ displaylogo: false, responsive: true, displayModeBar: false }}
      useResizeHandler
      style={{ width: "100%", height: FIGURE_HEIGHT }}
    />
  );
}
