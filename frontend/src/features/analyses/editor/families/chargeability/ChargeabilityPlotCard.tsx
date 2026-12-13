import { referenceAxis, referenceUnits, applyReferenceLabelMoves } from "../../plotting/plotReferenceLines";
import { familyPlotViewSignature } from "../../policies/analysisFamilyRetention";
import { PLOT_TIME_UNITS, secondsPerPlotTimeUnit } from "../../../../../plotTimeUnits";
import { usePlotFamilyActivity, usePlotFamilyQuerySettled } from "../../plotting/plotFamilyActivity";
import {
  Alert,
  Badge,
  Box,
  Button,
  Center,
  Divider,
  Group,
  NumberInput,
  Paper,
  Select,
  Stack,
  Text,
} from "@mantine/core";
import { notifications } from "@mantine/notifications";
import { useQuery } from "@tanstack/react-query";
import { IconListSearch } from "@tabler/icons-react";
import Plotly from "plotly.js-dist-min";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import {
  post,
  type AnalysisSpec,
  type ChargeabilityComputationSpec,
  type ChargeabilityViewSpec,
  type PlotStyle,
  type SeriesStyleOverride,
  type SeriesStyleRule,
} from "../../../../../api";
import { simpleCartesianLayout } from "../../plotting/plotLayout";
import {
  downloadDataExport,
  tracesToColumns,
} from "../../plotting/plotExport";
import { PlotHeader } from "../../plotting/PlotHeader";
import { PlotStylePanel } from "../../plotting/PlotStylePanel";
import { hasManualAxisRanges, snapshotAxisRanges } from "../../plotting/plotToolbar";
import { ANALYSIS_PLOT_NAVIGATION, usePlotToolbarConfig } from "../../plotting/usePlotToolbar";
import { usePlotEditing } from "../../plotting/usePlotEditing";
import { usePlotSizeSync, useZoomMemory } from "../../plotting/plotRuntime";
import {
  currentPlotStyle,
  writeScopedStyle,
  markerSymbol,
} from "../../plotting/plotStyle";
import {
  hiddenSeriesIdsAfterShowAll,
  hiddenSeriesIdsAfterShowOnly,
  isCellHiddenInAnalysis,
  isSeriesHidden,
  plotSeriesVisibilityItems,
} from "../../policies/analysisVisibility";
import { lineBaseFor } from "../../plotting/seriesBaseStyle";
import {
  decimatePreviewTraces,
  resolveSeriesStyle,
  seriesLegendRanks,
  seriesPlotlyMode,
  seriesPlotlySymbol,
  type SeriesDescriptor,
} from "../../plotting/seriesStyling";
import {
  clearRecognitionToken,
  newRecognitionToken,
  setRecognitionToken,
  useDelayedRecognitionProgress,
  useSharedRecognitionToken,
} from "../../recognition/recognitionProgress";
import Plot from "../../../../../components/Plot";
import { ProtocolStructureViewer } from "../../protocol/ProtocolStructureViewer";
import { RecognitionProgress } from "../../recognition/RecognitionProgress.tsx";

export interface ChargeabilityMatch {
  id: string;
  cell_id: number;
  cell_name: string;
  label: string;
  filename: string;
  source_hash: string;
  protocol_signature: string;
  step_index: number;
  occurrence: number;
  cycle: number | null;
  initial_soc_pct: number;
  final_soc_pct: number;
  observed_final_soc_pct: number | null;
  current_ceiling_c: number;
  current_ceiling_ma: number | null;
  target_voltage_v: number | null;
  mode: string;
  fingerprint: string;
  reference_capacity_mah: number | null;
  duration_s: number | null;
  delivered_capacity_mah: number | null;
  actual_peak_current_ma: number | null;
  actual_peak_c_rate: number | null;
  x: {
    time_s: (number | null)[];
    soc_pct: (number | null)[];
    capacity_mah: (number | null)[];
    capacity_mah_g: (number | null)[];
    capacity_mah_cm2: (number | null)[];
  };
  y: {
    current_ma: (number | null)[];
    c_rate: (number | null)[];
    current_ma_g: (number | null)[];
    current_ma_cm2: (number | null)[];
  };
}

interface ChargeabilityCandidate {
  cell_id: number;
  cell_name: string;
  filename: string;
  step_index: number;
  initial_soc_pct: number;
  final_soc_pct: number;
  current_ceiling_c: number;
  target_voltage_v: number | null;
  matches_filters: boolean;
}

interface ChargeabilityCellResult {
  cell_id: number;
  cell_name: string;
  candidate_count: number;
  match_count: number;
  status: "matched" | "no_match" | "no_candidates";
}

export interface ChargeabilityResult {
  matches: ChargeabilityMatch[];
  candidates: ChargeabilityCandidate[];
  cells: ChargeabilityCellResult[];
  data_signature?: string;
  available_filters: {
    initial_soc_pct: number[];
    final_soc_pct: number[];
    current_ceiling_c: number[];
    target_voltage_v: number[];
  };
  compatibility: {
    compatible: boolean;
    complete: boolean;
    fingerprints: string[];
  };
  badges: { kind: string; cell_id?: number; cell_name?: string; detail: string }[];
}

const DEFAULT_COMPUTATION: ChargeabilityComputationSpec = {
  initial_soc_max_pct: 20,
  final_soc_min_pct: 80,
  min_current_ceiling_c: 7,
  soc_tolerance_pct: 2,
};

const DEFAULT_VIEW: ChargeabilityViewSpec = {
  x_axis: "soc_pct",
  y_axis: "c_rate",
  time_unit: "min",
};

export function chargeabilityComputationFor(
  spec: AnalysisSpec,
): ChargeabilityComputationSpec {
  return {
    ...DEFAULT_COMPUTATION,
    ...(spec.computation.chargeability ?? {}),
  };
}

export function chargeabilityViewFor(spec: AnalysisSpec): ChargeabilityViewSpec {
  return {
    ...DEFAULT_VIEW,
    ...(spec.presentation.chargeability_view ?? {}),
  };
}

function percent(value: number) {
  return `${Number(value.toFixed(3))}%`;
}

function cRate(value: number) {
  if (value <= 0) return "0C";
  if (value >= 1) return `${Number(value.toFixed(3))}C`;
  const reciprocal = Math.round(1 / value);
  if (reciprocal >= 2 && Math.abs(value - 1 / reciprocal) <= 0.015) {
    return `C/${reciprocal}`;
  }
  return `${Number(value.toFixed(3))}C`;
}

function detectedOptions(values: number[], suffix: "%" | "C") {
  return [...new Set(values.map((value) => Number(value.toFixed(6))))]
    .sort((a, b) => a - b)
    .map((value) => ({
      value: String(value),
      label: suffix === "%" ? percent(value) : cRate(value),
    }));
}

function detectedValue(values: number[], configured: number) {
  const match = values.find((value) => Math.abs(value - configured) < 1e-6);
  return match == null ? null : String(Number(match.toFixed(6)));
}

export function useChargeabilityResult(
  analysisId: number,
  spec: AnalysisSpec,
) {
  const familyActivity = usePlotFamilyActivity();
  const computation = chargeabilityComputationFor(spec);
  const signature = useMemo(
    () =>
      JSON.stringify({
        // Only the sample set (not display-only exclusions) changes the data,
        // so hiding a cell filters client-side without a recompute.
        entries: spec.selection.entries,
        chargeability: computation,
      }),
    [spec.selection.entries, computation],
  );
  const tokenKey = `chargeability:${analysisId}:${signature}`;
  const result = useQuery({
    queryKey: ["chargeability", analysisId, signature, familyActivity.sourceRevision],
    meta: { cacheOnly: familyActivity.cacheOnly },
    queryFn: async () => {
      const token = newRecognitionToken();
      setRecognitionToken(tokenKey, token);
      try {
        return await post<ChargeabilityResult>(
          `/api/analyses/${analysisId}/chargeability`,
          { spec, display_available: true, expected_source_revision: familyActivity.sourceRevision, cache_only: familyActivity.cacheOnly, job_token: familyActivity.cacheOnly ? undefined : token },
        );
      } finally {
        window.setTimeout(() => {
          clearRecognitionToken(tokenKey, token);
        }, 300);
      }
    },
    retry: familyActivity.cacheOnly ? false : undefined,
    enabled: familyActivity.enabled && spec.selection.entries.length > 0,
    staleTime: 5 * 60_000,
    placeholderData: (previous) => previous,
  });
  usePlotFamilyQuerySettled(result);
  const computeToken = useSharedRecognitionToken(
    result.isLoading || result.isFetching ? tokenKey : null,
  );
  return { ...result, computeToken };
}

function xTitle(view: ChargeabilityViewSpec) {
  if (view.x_axis === "soc_pct") return "Capacity-based SoC (%)";
  if (view.x_axis === "capacity_mah") return "Added capacity (mAh)";
  if (view.x_axis === "capacity_mah_g") return "Specific added capacity (mAh/g)";
  if (view.x_axis === "capacity_mah_cm2") return "Areal added capacity (mAh/cm²)";
  return `Elapsed time (${view.time_unit})`;
}

function yTitle(view: ChargeabilityViewSpec) {
  if (view.y_axis === "current_ma") return "Current (mA)";
  if (view.y_axis === "current_ma_g") return "Specific current (mA/g)";
  if (view.y_axis === "current_ma_cm2") return "Areal current density (mA/cm²)";
  return "C-rate";
}

function xValues(match: ChargeabilityMatch, view: ChargeabilityViewSpec) {
  if (view.x_axis === "time") {
    const factor = secondsPerPlotTimeUnit(view.time_unit);
    return match.x.time_s.map((value) => (value == null ? null : value / factor));
  }
  return match.x[view.x_axis];
}

function hasFinite(values: (number | null)[]) {
  return values.some((value) => value != null && Number.isFinite(value));
}

/**
 * Per-series appearance descriptors for the style editor. Maps Chargeability result
 * matches to their stable keys and display labels.
 */
export function chargeabilitySeriesDescriptors(
  matches: ChargeabilityMatch[],
  result: ChargeabilityResult,
): SeriesDescriptor[] {
  return matches.map((match) => {
    const name =
      result.matches.filter((other) => other.cell_id === match.cell_id).length > 1
        ? `${match.label} — cycle ${match.cycle ?? "—"}`
        : match.label;
    return {
      sampleKey: "c" + match.cell_id,
      key: `chargeability-${match.id}`,
      kind: "cell",
      label: name,
      cellName: match.cell_name,
      groupName: null,
      visibilityKey: `chargeability-${match.id}`,
    };
  });
}

/** Every match of the result, so hidden matches and other axes keep their palette position. */
export const chargeabilityLineKeys = (matches: readonly ChargeabilityMatch[]) =>
  matches.map((match) => `chargeability-${match.id}`);

/** Matches the current axes can draw, whose Cell is shown. Single hidden lines stay listed. */
export function chargeabilityEditorMatches(result: ChargeabilityResult, spec: AnalysisSpec): ChargeabilityMatch[] {
  const view = chargeabilityViewFor(spec);
  return (result.matches ?? []).filter((match) =>
    hasFinite(xValues(match, view)) &&
    hasFinite(match.y[view.y_axis]) &&
    !isCellHiddenInAnalysis(spec, match.cell_id));
}

/** The default styles this tab hands to Series appearance. */
export const chargeabilityEditorBaseFor = (result: ChargeabilityResult | undefined) => (style: PlotStyle) =>
  lineBaseFor(style, chargeabilityLineKeys(result?.matches ?? []));

export function chargeabilityTracesForResult(
  result: ChargeabilityResult,
  spec: AnalysisSpec,
): Plotly.Data[] {
  const view = chargeabilityViewFor(spec);
  const style = currentPlotStyle(spec, "chargeability");
  const baseFor = lineBaseFor(style, chargeabilityLineKeys(result.matches ?? []));
  const visibleMatches = (result.matches ?? []).filter((match) => {
    const x = xValues(match, view);
    return (
      hasFinite(x) &&
      hasFinite(match.y[view.y_axis]) &&
      // Respect the "Analysis samples" eye toggle: a hidden cell draws nothing.
      !isCellHiddenInAnalysis(spec, match.cell_id) &&
      !isSeriesHidden(spec, `chargeability-${match.id}`)
    );
  });
  const descriptors = chargeabilitySeriesDescriptors(visibleMatches, result);
  const legendRanks = seriesLegendRanks(descriptors, style.series_order);
  return visibleMatches
    .map((match, index) => {
      const descriptor = descriptors[index];
      const resolved = resolveSeriesStyle(
        baseFor(descriptor),
        descriptor,
        style.series_rules,
        style.series_overrides
      );
      if (resolved.hidden) return null;
      return {
        type: "scatter",
        mode: seriesPlotlyMode(resolved),
        x: xValues(match, view),
        y: match.y[view.y_axis],
        name: resolved.name,
        // Spec 133 D: the series a double-click on this trace edits.
        cellxplorer_series: descriptor.key,
        showlegend: resolved.showInLegend,
        legendrank: legendRanks.get(descriptor.key),
        opacity: resolved.opacity,
        line: { color: resolved.color, width: resolved.lineWidth, dash: resolved.lineDash, shape: resolved.lineShape },
        marker: { color: resolved.color, size: resolved.markerSize, symbol: seriesPlotlySymbol(resolved) },
        customdata: (match.y[view.y_axis] ?? []).map(() => [
          match.initial_soc_pct,
          match.final_soc_pct,
          match.current_ceiling_c,
          match.target_voltage_v,
          match.duration_s,
        ]),
        hovertemplate:
          "%{fullData.name}<br>" +
          `${xTitle(view)}: %{x:.4g}<br>` +
          `${yTitle(view)}: %{y:.4g}<br>` +
          `Window: ${percent(match.initial_soc_pct)} → ${percent(match.final_soc_pct)}<br>` +
          `Ceiling: ${cRate(match.current_ceiling_c)}` +
          "<extra></extra>",
      } as Plotly.Data;
    })
    .filter((trace): trace is Plotly.Data => trace !== null);
}

function cRateTicks(result?: ChargeabilityResult) {
  let maximum = 1;
  for (const match of result?.matches ?? []) {
    for (const value of match.y.c_rate) {
      if (value != null && Number.isFinite(value)) maximum = Math.max(maximum, value);
    }
  }
  const common = [0, 0.05, 0.1, 0.2, 1 / 3, 0.5, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 12, 15, 20];
  const tickvals = common.filter((value) => value <= maximum * 1.05);
  return { tickvals, ticktext: tickvals.map(cRate) };
}

export function chargeabilityLayoutForSpec(
  spec: AnalysisSpec,
  result?: ChargeabilityResult,
  traces: Plotly.Data[] = [],
): Partial<Plotly.Layout> {
  const view = chargeabilityViewFor(spec);
  const style = currentPlotStyle(spec, "chargeability");
  // Keep the compact C-rate labels for the automatic mode only. Manual step
  // and count settings must be allowed to reach Plotly through axisLayout.
  const rateTicks =
    view.y_axis === "c_rate" && style.y_axis.tick_mode === "auto"
      ? cRateTicks(result)
      : null;
  return simpleCartesianLayout(style, spec, {
    referenceAxes: [
      referenceAxis("x", `chargeability:${view.x_axis}`, referenceUnits(xTitle(view)), xTitle(view)),
      referenceAxis("y", `chargeability:${view.y_axis}`, view.y_axis === "c_rate" ? "C" : referenceUnits(yTitle(view)), yTitle(view)),
    ],
    traces,
    xTitle: xTitle(view),
    yTitle: yTitle(view),
    yAxis: rateTicks
      ? { tickmode: "array", tickvals: rateTicks.tickvals, ticktext: rateTicks.ticktext }
      : {},
    baseMargin: { l: 76, r: 20, t: 12, b: 58 },
  });
}

export function ChargeabilitySettings({
  analysisId,
  spec,
  update,
}: {
  analysisId: number;
  spec: AnalysisSpec;
  update: (fn: (draft: AnalysisSpec) => void) => void;
}) {
  const result = useChargeabilityResult(analysisId, spec);
  const computation = chargeabilityComputationFor(spec);
  const view = chargeabilityViewFor(spec);
  const available = result.data?.available_filters;
  const initialValues = available?.initial_soc_pct ?? [];
  const finalValues = available?.final_soc_pct ?? [];
  const currentValues = available?.current_ceiling_c ?? [];

  const patchComputation = (patch: Partial<ChargeabilityComputationSpec>) =>
    update((draft) => {
      draft.computation.chargeability = {
        ...DEFAULT_COMPUTATION,
        ...(draft.computation.chargeability ?? {}),
        ...patch,
      };
    });
  const patchView = (patch: Partial<ChargeabilityViewSpec>) =>
    update((draft) => {
      draft.presentation.chargeability_view = {
        ...DEFAULT_VIEW,
        ...(draft.presentation.chargeability_view ?? {}),
        ...patch,
      };
    });

  const hasMatches = Boolean(result.data?.matches.length);
  const hasSoc = Boolean(
    result.data?.matches.some((match) => hasFinite(match.x.soc_pct)),
  );
  const hasSpecificCapacity = Boolean(
    result.data?.matches.some((match) => hasFinite(match.x.capacity_mah_g)),
  );
  const hasArealCapacity = Boolean(
    result.data?.matches.some((match) => hasFinite(match.x.capacity_mah_cm2)),
  );
  const hasSpecificCurrent = Boolean(
    result.data?.matches.some((match) => hasFinite(match.y.current_ma_g)),
  );
  const hasArealCurrent = Boolean(
    result.data?.matches.some((match) => hasFinite(match.y.current_ma_cm2)),
  );
  const [structureOpen, setStructureOpen] = useState(false);
  const highlightedByCell = useMemo(() => {
    const map = new Map<number, Set<number>>();
    for (const match of result.data?.matches ?? []) {
      let steps = map.get(match.cell_id);
      if (!steps) {
        steps = new Set();
        map.set(match.cell_id, steps);
      }
      steps.add(match.step_index);
    }
    return map;
  }, [result.data?.matches]);
  const structureCells = useMemo(
    () =>
      (result.data?.cells ?? []).map((cell) => ({
        id: cell.cell_id,
        name: cell.cell_name,
      })),
    [result.data?.cells],
  );

  return (
    <Stack gap="xs">
      <Paper p="sm" withBorder>
        <Group justify="space-between" mb="xs" align="flex-start">
          <div>
            <Text size="sm" fw={700}>Automatic identification</Text>
            <Text size="xs" c="dimmed">
              Capacity formulas are resolved by relationship, not variable name.
            </Text>
          </div>
          <Group gap="xs">
            <Button
              size="compact-xs"
              variant="light"
              leftSection={<IconListSearch size={14} />}
              disabled={!structureCells.length}
              onClick={() => setStructureOpen(true)}
            >
              Show detected steps
            </Button>
            {result.isLoading ? (
              <Badge color="gray" variant="light">Detecting</Badge>
            ) : hasMatches ? (
              <Badge color="teal" variant="light">
                {result.data?.matches.length} matched
              </Badge>
            ) : (
              <Badge color="gray" variant="light">No match</Badge>
            )}
          </Group>
        </Group>
        <ProtocolStructureViewer
          opened={structureOpen}
          onClose={() => setStructureOpen(false)}
          cells={structureCells}
          highlightedByCell={highlightedByCell}
        />
        <Stack gap="xs">
          <Select
            label="Initial SoC at or below"
            data={detectedOptions(initialValues, "%")}
            value={detectedValue(initialValues, computation.initial_soc_max_pct)}
            placeholder={
              result.isLoading
                ? "Detecting…"
                : initialValues.length
                  ? `Current bound: ${percent(computation.initial_soc_max_pct)}`
                  : "No detected values"
            }
            disabled={!initialValues.length}
            onChange={(value) =>
              value != null &&
              patchComputation({ initial_soc_max_pct: Number(value) })
            }
          />
          <Select
            label="Final SoC at or above"
            data={detectedOptions(finalValues, "%")}
            value={detectedValue(finalValues, computation.final_soc_min_pct)}
            placeholder={
              result.isLoading
                ? "Detecting…"
                : finalValues.length
                  ? `Current bound: ${percent(computation.final_soc_min_pct)}`
                  : "No detected values"
            }
            disabled={!finalValues.length}
            onChange={(value) =>
              value != null &&
              patchComputation({ final_soc_min_pct: Number(value) })
            }
          />
          <Select
            label="Minimum current ceiling"
            data={detectedOptions(currentValues, "C")}
            value={detectedValue(currentValues, computation.min_current_ceiling_c)}
            placeholder={
              result.isLoading
                ? "Detecting…"
                : currentValues.length
                  ? `Current bound: ${cRate(computation.min_current_ceiling_c)}`
                  : "No detected values"
            }
            disabled={!currentValues.length}
            description={
              "Uses the current limit declared by the voltage-controlled step."
            }
            onChange={(value) =>
              value != null &&
              patchComputation({ min_current_ceiling_c: Number(value) })
            }
          />
          <NumberInput
            label="SoC matching tolerance"
            suffix=" %"
            min={0}
            max={20}
            value={computation.soc_tolerance_pct}
            onChange={(value) =>
              typeof value === "number" &&
              patchComputation({ soc_tolerance_pct: value })
            }
          />
        </Stack>
        {result.data && result.data.cells.length > 1 && (
          <>
            <Divider my="xs" />
            <Group justify="space-between">
              <Text size="xs" c="dimmed">Across selected cells</Text>
              <Badge
                size="sm"
                color={
                  result.data.compatibility.compatible &&
                  result.data.compatibility.complete
                    ? "teal"
                    : "yellow"
                }
                variant="light"
              >
                {result.data.compatibility.compatible &&
                result.data.compatibility.complete
                  ? "Same protocol"
                  : !result.data.compatibility.complete
                    ? "Incomplete match"
                    : "Protocol mismatch"}
              </Badge>
            </Group>
          </>
        )}
      </Paper>

      <Paper p="sm" withBorder>
        <Text size="sm" fw={700} mb="xs">Axes</Text>
        <Stack gap="xs">
          <Select
            label="X axis"
            value={view.x_axis}
            data={[
              { value: "time", label: "Elapsed time" },
              { value: "soc_pct", label: "Capacity-based SoC", disabled: hasMatches && !hasSoc },
              { value: "capacity_mah", label: "Added capacity" },
              { value: "capacity_mah_g", label: "Specific capacity", disabled: hasMatches && !hasSpecificCapacity },
              { value: "capacity_mah_cm2", label: "Areal capacity", disabled: hasMatches && !hasArealCapacity },
            ]}
            onChange={(value) =>
              value && patchView({ x_axis: value as ChargeabilityViewSpec["x_axis"] })
            }
          />
          {view.x_axis === "time" && (
            <Select
              label="Time unit"
              value={view.time_unit}
              data={PLOT_TIME_UNITS}
              onChange={(value) =>
                value && patchView({ time_unit: value as ChargeabilityViewSpec["time_unit"] })
              }
            />
          )}
          <Select
            label="Y axis"
            value={view.y_axis}
            data={[
              { value: "c_rate", label: "C-rate" },
              { value: "current_ma", label: "Current" },
              { value: "current_ma_g", label: "Specific current", disabled: hasMatches && !hasSpecificCurrent },
              { value: "current_ma_cm2", label: "Areal current density", disabled: hasMatches && !hasArealCurrent },
            ]}
            onChange={(value) =>
              value && patchView({ y_axis: value as ChargeabilityViewSpec["y_axis"] })
            }
          />
        </Stack>
      </Paper>
    </Stack>
  );
}

export function ChargeabilityPlotCard({
  analysisId,
  analysisTitle,
  plotName,
  plotKey,
  spec,
  update,
  onReadyChange,
  edited = false,
  onNewPlot,
  newPlotEnabled = false,
  onUpdatePlot,
  updatePlotEnabled = false,
  updatePlotLabel = "Update",
}: {
  analysisId: number;
  analysisTitle: string;
  plotName: string;
  /** Stable identity for per-plot style-panel UI state. */
  plotKey?: string;
  spec: AnalysisSpec;
  update: (fn: (draft: AnalysisSpec) => void) => void;
  onReadyChange?: (ready: boolean) => void;
  edited?: boolean;
  onNewPlot?: () => void;
  newPlotEnabled?: boolean;
  onUpdatePlot?: () => void;
  updatePlotEnabled?: boolean;
  updatePlotLabel?: string;
}) {
  const [stylePanelOpen, setStylePanelOpen] = useState(false);
  const [plotSize, setPlotSize] = useState<{ width: number; height: number } | null>(null);
  const plotDivRef = useRef<HTMLElement | null>(null);
  const { containerRef, sync: syncPlotSize } = usePlotSizeSync(plotDivRef);
  const result = useChargeabilityResult(analysisId, spec);
  const view = chargeabilityViewFor(spec);
  const style = currentPlotStyle(spec, "chargeability");
  const viewSignature = useMemo(() => familyPlotViewSignature(spec), [spec]);
  const traces = useMemo(
    () => (result.data ? chargeabilityTracesForResult(result.data, spec) : []),
    [result.data, viewSignature],
  );
  const zoomSignature = JSON.stringify([plotKey ?? analysisId, view, style.x_axis, style.y_axis]);
  const zoom = useZoomMemory(zoomSignature);
  const homeLayout = useMemo(
    () => chargeabilityLayoutForSpec(spec, result.data, traces),
    [viewSignature, result.data, traces],
  );
  const layout = useMemo(() => zoom.apply(homeLayout), [homeLayout, zoomSignature]);
  // Spec 133 B: the shared toolbar; Back to my axis ranges returns to this figure.
  // Copied before Plotly sees the figure: Plotly writes later zooms into it.
  const homeAxes = useMemo(() => snapshotAxisRanges(homeLayout as Record<string, unknown>), [homeLayout]);
  // Spec 133 D: double-click a plot element to open its settings.
  const plotEditing = usePlotEditing();
  const plotConfig = usePlotToolbarConfig({
    manualRanges: hasManualAxisRanges(style, homeAxes),
    homeAxes: () => homeAxes,
    forgetZoom: zoom.reset,
  });
  const recognitionProgress = useDelayedRecognitionProgress(
    result.computeToken,
    result.isLoading,
  );
  const plotUpdating = result.isFetching && traces.length > 0;
  useEffect(() => {
    onReadyChange?.(
      spec.selection.entries.length === 0 ||
        Boolean(result.data) ||
        result.isError,
    );
  }, [
    onReadyChange,
    result.data,
    result.isError,
    spec.selection.entries.length,
  ]);
  const rememberPlotDiv = (graphDiv: unknown) => {
    const element = graphDiv as HTMLElement;
    plotDivRef.current = element;
    const next = { width: element.clientWidth, height: layout.height ?? element.clientHeight };
    setPlotSize((current) =>
      current && current.width === next.width && current.height === next.height
        ? current
        : next,
    );
  };

  const visibleSeriesItems = useMemo(
    () => (result.data ? chargeabilityEditorMatches(result.data, spec) : []),
    [result.data, spec],
  );
  const seriesDescriptors = useMemo(
    () =>
      result.data
        ? chargeabilitySeriesDescriptors(visibleSeriesItems, result.data)
        : [],
    [visibleSeriesItems, result.data]
  );
  const seriesBaseFor = useMemo(() => chargeabilityEditorBaseFor(result.data), [result.data]);
  const seriesVisibilityCandidates = useMemo(
    () => seriesDescriptors.map(({ key, label }) => ({ key, label })),
    [seriesDescriptors],
  );
  const seriesVisibilityItems = useMemo(
    () => plotSeriesVisibilityItems(seriesVisibilityCandidates, spec),
    [seriesVisibilityCandidates, spec],
  );
  const showOnlySeries = useCallback(
    (key: string) =>
      update((draft) => {
        draft.presentation.hidden_series_ids = hiddenSeriesIdsAfterShowOnly(
          draft.presentation.hidden_series_ids,
          seriesVisibilityCandidates,
          key,
        );
      }),
    [seriesVisibilityCandidates, update],
  );
  const showAllSeries = useCallback(
    () =>
      update((draft) => {
        draft.presentation.hidden_series_ids = hiddenSeriesIdsAfterShowAll(
          draft.presentation.hidden_series_ids,
          seriesVisibilityCandidates,
        );
      }),
    [seriesVisibilityCandidates, update],
  );

  const buildSeriesPreview = useCallback(
    (draft: { overrides: Record<string, SeriesStyleOverride>; rules: SeriesStyleRule[]; styleOverlay?: Partial<PlotStyle> }) => {
      if (!result.data) return { data: [] as Plotly.Data[], layout: {} as Partial<Plotly.Layout> };
      const draftSpec: AnalysisSpec = {
        ...spec,
        presentation: {
          ...spec.presentation,
          plot_styles: {
            ...(spec.presentation.plot_styles ?? {}),
            chargeability: {
              ...currentPlotStyle(spec, "chargeability"),
              ...(draft.styleOverlay ?? {}),
              series_overrides: draft.overrides,
              series_rules: draft.rules,
            },
          },
        },
      };
      const data = decimatePreviewTraces(chargeabilityTracesForResult(result.data, draftSpec));
      return { data, layout: chargeabilityLayoutForSpec(draftSpec, result.data, data) };
    },
    [result.data, spec],
  );

  const dataExport = async (baseName: string, exportStyle: PlotStyle = style) => {
    try {
      await downloadDataExport(tracesToColumns(traces, layout), exportStyle, baseName);
    } catch (error) {
      notifications.show({
        color: "red",
        message: error instanceof Error ? error.message : "Data export failed.",
      });
    }
  };

  const mismatch = result.data?.badges.some(
    (badge) => badge.kind === "chargeability_protocol_mismatch",
  );
  return (
    <Group align="stretch" wrap="nowrap">
      <Paper
        p="sm"
        withBorder
        style={{
          minHeight: 590,
          position: "relative",
          flex: 1,
          minWidth: 520,
          overflow: "hidden",
        }}
      >
        <PlotHeader
          analysisTitle={analysisTitle}
          tabName="Chargeability"
          plotName={plotName}
          subtitle={`${yTitle(view)} vs ${xTitle(view).toLowerCase()}`}
          quantityName={yTitle(view)}
          xAxisName={style.x_title ?? xTitle(view)}
          sampleSummary={`${traces.length} ${traces.length === 1 ? "match" : "matches"}`}
          onEditLegend={() => plotEditing.plotEditing.onEdit({ kind: "legend" })}
          imageTraces={traces}
          onDataExport={dataExport}
          style={style}
          edited={edited}
          onNewPlot={onNewPlot}
          newPlotEnabled={newPlotEnabled}
          manualZoom={{ pending: zoom.pending, style, layout, reset: zoom.reset, setStyle: (fn) => update((draft) => writeScopedStyle(draft, "chargeability", fn)) }}
          onUpdatePlot={onUpdatePlot}
          updatePlotEnabled={updatePlotEnabled}
          updatePlotLabel={updatePlotLabel}
          layout={layout}
          viewSize={plotSize}
          canExport={traces.length > 0}
        />
        {result.isError && (
          <Alert color="red">
            {(result.error as Error).message || "Could not compute chargeability."}
          </Alert>
        )}
        {mismatch && (
          <Alert color="yellow" py="xs" mb="xs">
            Selected cells resolved to different chargeability protocols. Curves are
            shown for inspection but are not directly equivalent.
          </Alert>
        )}
        {!spec.selection.entries.length ? (
          <Center h={480}>
            <Text size="sm" c="dimmed" ta="center" maw={390}>
              Add cells or replicates to identify voltage-controlled chargeability
              events automatically.
            </Text>
          </Center>
        ) : result.isLoading ? (
          <Center h={480}>
            {recognitionProgress.show ? (
              <RecognitionProgress
                percent={recognitionProgress.percent}
                label={recognitionProgress.label}
                waiting={recognitionProgress.active && !recognitionProgress.job}
              />
            ) : null}
          </Center>
        ) : !traces.length ? (
          <Center h={480}>
            <Text size="sm" c="dimmed" ta="center" maw={420}>
              No executed voltage-controlled charge step satisfies the selected SoC
              window and current ceiling.
            </Text>
          </Center>
        ) : (
          <>
            <Text size="xs" c="dimmed" mb={4}>
              {result.data?.matches
                .map(
                  (match) =>
                    `${match.cell_name}: ${percent(match.initial_soc_pct)}→${percent(match.final_soc_pct)} in ${
                      match.duration_s == null
                        ? "—"
                        : `${Number((match.duration_s / 60).toFixed(2))} min`
                    }`,
                )
                .join(" · ")}
            </Text>
            <Box
              ref={containerRef}
              onPointerDownCapture={zoom.armOnPointerDown}
              style={{
                width: "100%",
                minWidth: 0,
                opacity: plotUpdating ? 0.42 : 1,
                transition: "opacity 160ms ease",
              }}
            >
              <Plot
                entrance
                navigation={{ ...ANALYSIS_PLOT_NAVIGATION, armUserZoom: zoom.armOnPointerDown, onBoxCancel: zoom.disarm }}
                onRelayout={zoom.onRelayout}
                editing={plotEditing.plotEditing}
                data={traces}
                layout={layout}
                config={plotConfig}
                legendStyle={style}
                onLegendMove={(x, y) => update((draft) => writeScopedStyle(draft, "chargeability", (next) => {
                  next.legend_mode = "inside";
                  next.legend_inside_position = "custom";
                  next.legend_custom_x = x;
                  next.legend_custom_y = y;
                }))}
                onReferenceLabelMove={(moves) => update((draft) => writeScopedStyle(draft, "chargeability", (next) => applyReferenceLabelMoves(next, moves)))}
                style={{ width: "100%", height: 470 }}
                useResizeHandler
                onInitialized={(_, graphDiv) => {
                  rememberPlotDiv(graphDiv);
                  syncPlotSize();
                }}
                onUpdate={(_, graphDiv) => {
                  rememberPlotDiv(graphDiv);
                  syncPlotSize();
                }}
              />
            </Box>
          </>
        )}
      </Paper>
      <PlotStylePanel
        editRequest={plotEditing.editRequest}
        onEditSelectionEnd={plotEditing.clearEditSelection}
        opened={stylePanelOpen}
        spec={spec}
        result={undefined}
        update={update}
        onToggle={() => setStylePanelOpen((open) => !open)}
        axisScope="chargeability"
        plotKey={plotKey ?? `analysis:${analysisId}:chargeability`}
        seriesDescriptors={seriesDescriptors}
        seriesBaseFor={seriesBaseFor}
        buildSeriesPreview={buildSeriesPreview}
      />
    </Group>
  );
}
