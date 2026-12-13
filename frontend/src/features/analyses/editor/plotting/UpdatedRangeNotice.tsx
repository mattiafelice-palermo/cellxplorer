import { ActionIcon, Button, Group, Popover, Text } from "@mantine/core";
import { IconChevronRight } from "@tabler/icons-react";
import PlotlyLib from "plotly.js-dist-min";
import { useEffect, useRef, useState } from "react";
import type { PlotAxisStyle } from "../../../../api";
import { extendZoom, hiddenGrowth, seriesEnds, type RangeSnapshot } from "./updatedRange";

type Options = {
  scope: string;
  revision?: string;
  pending: boolean;
  settled: boolean;
  overview?: boolean;
  traces: readonly Plotly.Data[];
  axis: PlotAxisStyle;
  layout: Partial<Plotly.Layout>;
  div: { current: HTMLElement | null };
  zoomed: boolean;
  armZoom: () => void;
  stacked?: boolean;
  unit: string;
  setMaximum: (maximum: number) => void;
};

type Notice = { scope: string; revision: string; target: number; limit: number; open: boolean };

function label(value: number, unit: string) {
  if (unit === "cycle") return `cycle ${Math.floor(value).toLocaleString()}`;
  return `${value.toLocaleString(undefined, { maximumSignificantDigits: 6 })} ${unit}`;
}

// Lives with the plot card, outside Plotly's mount/unmount and refinement cycle.
// No file access, and no new comparison on tab focus, pan or plot redraw.
export function useUpdatedRangeNotice({
  scope, revision, pending, settled, overview = true, traces, axis, layout, div, zoomed, armZoom, stacked, unit, setMaximum,
}: Options) {
  const baseline = useRef<RangeSnapshot>();
  const [notice, setNotice] = useState<Notice | null>(null);
  const manual = axis.mode === "manual" ? axis.max : null;
  const log = axis.type === "log";
  const fromPlot = (n: number) => log ? 10 ** n : n;
  const upper = layout.xaxis?.range?.[1];
  const limit = zoomed && typeof upper === "number" ? fromPlot(upper) : manual;

  useEffect(() => {
    if (!settled || !overview || !revision) return;
    const previous = baseline.current;
    // A cold open during adoption may seed the last complete overview.
    // Never consume an update or signal growth while publication is pending.
    if (previous?.scope === scope && (pending || previous.revision === revision)) return;
    const next = { scope, revision, ends: seriesEnds(traces as Parameters<typeof seriesEnds>[0]) };
    baseline.current = next;
    const target = hiddenGrowth(previous, next, limit);
    setNotice(target !== null && limit !== null ? { scope, revision, target, limit, open: true } : null);
  }, [scope, revision, pending, settled, overview, traces, limit]);

  const current = notice?.scope === scope && notice.revision === revision ? notice : null;
  useEffect(() => {
    if (!current || zoomed) return;
    if (manual === null || manual >= current.target) setNotice(null);
    else if (manual !== current.limit) setNotice({ ...current, limit: manual });
  }, [current, zoomed, manual]);

  const onRelayout = (event: Readonly<Plotly.PlotRelayoutEvent>) => {
    if (!current) return;
    const change = event as Record<string, unknown>;
    for (const key of ["xaxis", "xaxis2"]) {
      if (change[key + ".autorange"] === true) {
        setNotice(null);
        return;
      }
      const range = change[key + ".range"];
      const end = Array.isArray(range) ? range[1] : change[key + ".range[1]"];
      if (typeof end !== "number") continue;
      const limit = fromPlot(end);
      if (limit >= current.target) setNotice(null);
      else if (limit !== current.limit) setNotice({ ...current, limit });
      return;
    }
  };

  if (pending || !settled || !current) return { notice: null, onRelayout };
  const graph = div.current as (HTMLElement & {
    _fullLayout?: { xaxis?: { range?: number[] }; _size?: { r: number; b: number } };
  }) | null;
  const margin = graph?._fullLayout?._size ?? layout.margin;
  const extend = () => {
    if (zoomed) {
      if (!graph || graph !== div.current) return;
      const range = extendZoom(graph._fullLayout?.xaxis?.range ?? [], current.target, log);
      if (range) {
        armZoom();
        // The normal relayout handler records the new zoom and refreshes detail.
        void PlotlyLib.relayout(graph as never, {
          "xaxis.range": range, ...(stacked ? { "xaxis2.range": range } : {}),
        } as never);
      }
    }
    if (manual !== null && manual < current.target) setMaximum(current.target);
    setNotice(null);
  };
  const toggle = (open: boolean) => setNotice({ ...current, open });
  const panel = (
    <Popover position="top-end" withArrow arrowSize={10} width={288} shadow="md" opened={current.open}
      onChange={toggle} trapFocus={false} returnFocus={false}>
      <Popover.Target>
        <ActionIcon data-updated-range="" size="sm" color="yellow" variant="light"
          aria-label="Show new data beyond X range" onClick={() => toggle(!current.open)}
          style={{ position: "absolute", right: Math.max(4, (margin?.r ?? 24) - 32),
            bottom: Math.max(4, (margin?.b ?? 30) - 19), zIndex: 4 }}>
          <IconChevronRight size={16} />
        </ActionIcon>
      </Popover.Target>
      <Popover.Dropdown data-updated-range="">
        <Text fw={600} size="sm" role="status">New data beyond the X range</Text>
        <Text size="sm" mt={4}>The view ends at {label(current.limit, unit)}. New data reaches {label(current.target, unit)}.</Text>
        <Group gap="xs" mt="sm">
          <Button size="compact-sm" onClick={extend}>Extend range</Button>
          <Button size="compact-sm" variant="subtle" onClick={() => toggle(false)}>Keep current</Button>
        </Group>
      </Popover.Dropdown>
    </Popover>
  );
  return { notice: panel, onRelayout };
}
