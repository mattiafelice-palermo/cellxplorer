import { referenceAxis, referenceUnits, applyReferenceLabelMoves } from "../../plotting/plotReferenceLines";
import { familyPlotViewSignature } from "../../policies/analysisFamilyRetention";
import { groupedDisplayRates } from "./rateDisplayCategories";
import { usePlotFamilyActivity, usePlotFamilyQuerySettled } from "../../plotting/plotFamilyActivity";
import {
  Accordion,
  Alert,
  Badge,
  Box,
  Button,
  Center,
  Divider,
  Group,
  Modal,
  MultiSelect,
  NumberInput,
  Paper,
  Select,
  Stack,
  Switch,
  Text,
} from "@mantine/core";
import { notifications } from "@mantine/notifications";
import { useQuery } from "@tanstack/react-query";
import { IconInfoCircle, IconListSearch } from "@tabler/icons-react";
import Plotly from "plotly.js-dist-min";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import {
  post,
  type AnalysisSpec,
  type PlotStyle,
  type RateCapabilityComputationSpec,
  type RateCapabilityFamilyPatternSpec,
  type RateCapabilityViewSpec,
  type SeriesStyleOverride,
  type SeriesStyleRule,
} from "../../../../../api";
import {
  hiddenSeriesIdsAfterShowAll,
  hiddenSeriesIdsAfterShowOnly,
  isCellHiddenInAnalysis,
  isSeriesHidden,
  plotSeriesVisibilityItems,
  type CellSelectionContext,
} from "../../policies/analysisVisibility";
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
  decimatePreviewTraces,
  resolveSeriesStyle,
  seriesLegendRanks,
  seriesPlotlyMode,
  seriesPlotlySymbol,
  type SeriesDescriptor,
} from "../../plotting/seriesStyling";
import { rateCapabilityBaseFor } from "../../plotting/seriesBaseStyle";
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
import {
  rateCapabilityEvidenceMessages,
  rateCapabilityLimits,
  rateCapabilityNoMatchGuidance,
  type RateCapabilityRecognitionEvidence,
} from "./rateCapabilityGuidance";

export interface RateCapabilityPoint {
  id: string;
  family: "charge" | "discharge";
  cell_id: number;
  cell_name: string;
  label: string;
  filename: string;
  source_hash: string;
  pair_ordinal: number;
  charge_structure: "cc_cv" | "cccv" | "cc";
  measurement_step_index: number;
  cycle: number | null;
  rate_c: number;
  fixed_rate_c: number;
  charge_rate_c: number;
  discharge_rate_c: number;
  upper_voltage_v: number;
  lower_voltage_v: number;
  capacity_mah: number | null;
  capacity_mah_g: number | null;
  capacity_mah_cm2: number | null;
  current_ma: number | null;
  current_ma_g: number | null;
  current_ma_cm2: number | null;
  observed_c_rate: number | null;
  retention_pct: number | null;
  retention_reference_rate_c: number | null;
}

export interface RateCapabilityBlock {
  id: string;
  family: "charge" | "discharge";
  cell_id: number;
  cell_name: string;
  label: string;
  filename: string;
  charge_structure: "cc_cv" | "cccv" | "cc";
  fixed_rate_c: number;
  rates_c: number[];
  upper_voltage_v: number;
  lower_voltage_v: number;
  monotonic: boolean;
  scaffold_consistency: number;
  fingerprint: string;
  points: RateCapabilityPoint[];
}

interface RateCapabilityCellResult {
  cell_id: number;
  cell_name: string;
  recognition_evidence?: RateCapabilityRecognitionEvidence;
  families: Record<
    "charge" | "discharge",
    {
      status: "matched" | "not_detected";
      block_id: string | null;
      point_count: number;
      rate_count: number;
    }
  >;
}

interface RateCapabilityComparisonPoint {
  id: string;
  cell_id: number;
  cell_name: string;
  label: string;
  rate_c: number;
  reference_rate_c: number;
  charge_capacity_mah: number;
  discharge_capacity_mah: number;
  charge_retention_pct: number;
  discharge_retention_pct: number;
  asymmetry_ratio: number | null;
}

export interface RateCapabilityResult {
  config?: RateCapabilityComputationSpec;
  blocks: RateCapabilityBlock[];
  detected_blocks: Omit<RateCapabilityBlock, "points">[];
  points: RateCapabilityPoint[];
  data_signature?: string;
  available: {
    charge_rates_c: number[];
    discharge_rates_c: number[];
    charge_fixed_rates_c: number[];
    discharge_fixed_rates_c: number[];
    charge_structures: ("cc_cv" | "cccv" | "cc")[];
  };
  invalid_execution_count: number;
  cells: RateCapabilityCellResult[];
  selection_contexts: CellSelectionContext[];
  comparison: {
    available: boolean;
    reason: string | null;
    reference_rate_c: number | null;
    common_rates_c: number[];
    points: RateCapabilityComparisonPoint[];
  };
  compatibility: Record<
    "charge" | "discharge",
    {
      compatible: boolean;
      complete: boolean;
      fingerprints: string[];
    }
  >;
  badges: {
    kind: string;
    family?: "charge" | "discharge";
    cell_id?: number;
    cell_name?: string;
    detail: string;
  }[];
}

const DEFAULT_FAMILY: RateCapabilityFamilyPatternSpec = {
  enabled: true,
  charge_structure: "auto",
  fixed_rate_c: null,
  selected_rates_c: [],
  monotonic: "prefer",
  scaffold: "prefer",
};

const DEFAULT_COMPUTATION: RateCapabilityComputationSpec = {
  min_points: 3,
  cutoff_tolerance_v: 0.03,
  rate_tolerance_fraction: 0.03,
  families: {
    charge: { ...DEFAULT_FAMILY },
    discharge: { ...DEFAULT_FAMILY },
  },
};

const DEFAULT_VIEW: RateCapabilityViewSpec = {
  x_axis: "c_rate",
  y_axis: "capacity_mah",
  show_charge: true,
  show_discharge: true,
  x_spacing: "equal",
  visualization: "line",
};

export function rateCapabilityComputationFor(
  spec: AnalysisSpec,
): RateCapabilityComputationSpec {
  const configured = spec.computation.rate_capability;
  return {
    ...DEFAULT_COMPUTATION,
    ...(configured ?? {}),
    families: {
      charge: {
        ...DEFAULT_FAMILY,
        ...(configured?.families?.charge ?? {}),
      },
      discharge: {
        ...DEFAULT_FAMILY,
        ...(configured?.families?.discharge ?? {}),
      },
    },
  };
}

export function rateCapabilityViewFor(
  spec: AnalysisSpec,
): RateCapabilityViewSpec {
  return {
    ...DEFAULT_VIEW,
    ...(spec.presentation.rate_capability_view ?? {}),
  };
}

function cRate(value: number) {
  if (value <= 0) return "0C";
  if (value >= 1) return `${Number(value.toFixed(3))}C`;
  const reciprocal = Math.round(1 / value);
  if (
    reciprocal >= 2 &&
    Math.abs(value - 1 / reciprocal) <= Math.max(0.005, value * 0.03)
  ) {
    return `C/${reciprocal}`;
  }
  return `${Number(value.toFixed(3))}C`;
}

function rateOptions(values: number[]) {
  return [...new Set(values.map((value) => Number(value.toFixed(6))))]
    .sort((a, b) => a - b)
    .map((value) => ({ value: String(value), label: cRate(value) }));
}

function selectedRateValues(values: number[]) {
  return values.map((value) => String(Number(value.toFixed(6))));
}

function structureLabel(structure: string) {
  if (structure === "cc_cv") return "CC → CV completion";
  if (structure === "cccv") return "Single CCCV step";
  if (structure === "cc") return "CC only";
  return "Automatically detected";
}

function familyLabel(family: "charge" | "discharge") {
  return family === "charge" ? "Charge capability" : "Discharge capability";
}

function effectiveXAxis(view: RateCapabilityViewSpec) {
  return view.y_axis === "asymmetry_ratio" ? "c_rate" : view.x_axis;
}

function xTitle(view: RateCapabilityViewSpec) {
  const axis = effectiveXAxis(view);
  if (axis === "current_ma") return "Current magnitude (mA)";
  if (axis === "current_ma_g") return "Specific current (mA/g)";
  if (axis === "current_ma_cm2") return "Areal current density (mA/cm²)";
  return "C-rate";
}

function yTitle(view: RateCapabilityViewSpec) {
  if (view.y_axis === "capacity_mah_g") return "CC capacity (mAh/g)";
  if (view.y_axis === "capacity_mah_cm2") return "CC areal capacity (mAh/cm²)";
  if (view.y_axis === "retention_pct") {
    return "Retention from lowest common rate (%)";
  }
  if (view.y_axis === "asymmetry_ratio") {
    return "Rate-capability asymmetry (discharge / charge)";
  }
  return "CC capacity (mAh)";
}

function finite(value: number | null | undefined): value is number {
  return value != null && Number.isFinite(value);
}

/**
 * The lines the current view draws: one per Cell for the asymmetry ratio, one per block otherwise.
 * Overrides stored for the other kind stay in the spec and apply again when that view returns.
 */
export function rateCapabilitySeriesDescriptors(
  result: RateCapabilityResult,
  spec: AnalysisSpec,
): SeriesDescriptor[] {
  const view = rateCapabilityViewFor(spec);
  if (view.y_axis === "asymmetry_ratio") {
    // The ratio compares two blocks, so it lives on the comparison points. Blocks have no Y here.
    const cellIds = new Set((result.comparison?.points ?? [])
      .filter((point) => finite(point.asymmetry_ratio) &&
        !isCellHiddenInAnalysis(spec, point.cell_id, result.selection_contexts))
      .map((point) => point.cell_id));
    return [...cellIds].sort((a, b) => a - b).map((cellId) => {
      const cellName = result.blocks.find((block) => block.cell_id === cellId)?.cell_name ?? `Cell ${cellId}`;
      return {
        sampleKey: "c" + cellId,
        key: `rate-capability-cell-${cellId}`,
        kind: "cell",
        label: cellName,
        cellName,
        groupName: null,
        visibilityKey: `rate-capability-cell-${cellId}`,
      };
    });
  }
  const visibleFamilies = new Set([
    ...(view.show_charge ? ["charge"] : []),
    ...(view.show_discharge ? ["discharge"] : []),
  ]);
  const visibleBlocks = result.blocks.filter(
    (block) =>
      visibleFamilies.has(block.family) &&
      !isCellHiddenInAnalysis(spec, block.cell_id, result.selection_contexts) &&
      block.points.some(
        (point) => finite(pointX(point, view)) && finite(pointY(point, view)),
      ),
  );

  const descriptors: SeriesDescriptor[] = [];

  // Add descriptors for each visible block
  const multipleCells = new Set(visibleBlocks.map((block) => block.cell_id)).size > 1;
  for (const block of visibleBlocks) {
    const name = multipleCells
      ? `${block.label} — ${familyLabel(block.family)}`
      : familyLabel(block.family);
    descriptors.push({
      sampleKey: "c" + block.cell_id,
      key: `rate-capability-${block.id}`,
      kind: "cell",
      label: name,
      cellName: block.cell_name,
      groupName: null,
      colorKey: `rate-capability-cell-${block.cell_id}`,
      visibilityKey: `rate-capability-${block.id}`,
    });
  }

  return descriptors;
}

function pointX(point: RateCapabilityPoint, view: RateCapabilityViewSpec) {
  const axis = effectiveXAxis(view);
  if (axis === "c_rate") return point.rate_c;
  return point[axis];
}

function pointY(point: RateCapabilityPoint, view: RateCapabilityViewSpec) {
  if (view.y_axis === "retention_pct") return point.retention_pct;
  if (view.y_axis === "asymmetry_ratio") return null;
  return point[view.y_axis];
}

function xCategory(value: number, view: RateCapabilityViewSpec) {
  if (effectiveXAxis(view) === "c_rate") return cRate(value);
  return String(Number(value.toPrecision(6)));
}

function xCategoryValues(
  result: RateCapabilityResult | undefined,
  view: RateCapabilityViewSpec,
) {
  const visibleFamilies = new Set([
    ...(view.show_charge ? ["charge"] : []),
    ...(view.show_discharge ? ["discharge"] : []),
  ]);
  return (
    view.y_axis === "asymmetry_ratio"
      ? (result?.comparison?.points ?? []).map((point) => point.rate_c)
      : (result?.blocks ?? [])
          .filter((block) => visibleFamilies.has(block.family))
          .flatMap((block) => block.points)
          .filter((point) => finite(pointY(point, view)))
          .map((point) => pointX(point, view))
          .filter(finite)
  );
}

function categoryLabels(result: RateCapabilityResult | undefined, view: RateCapabilityViewSpec) {
  const values = xCategoryValues(result, view);
  const grouped = effectiveXAxis(view) === "c_rate" ? groupedDisplayRates(values) : new Map<number, number>();
  const labels = new Map<string, Set<number>>();
  for (const representative of grouped.values()) {
    const formatted = cRate(representative);
    if (!labels.has(formatted)) labels.set(formatted, new Set());
    labels.get(formatted)!.add(representative);
  }
  const label = (value: number) => {
    const representative = grouped.get(value) ?? value;
    const formatted = xCategory(representative, view);
    return (labels.get(formatted)?.size ?? 0) > 1 ? `${representative}C` : formatted;
  };
  return { values, label };
}

function orderedXCategories(result: RateCapabilityResult | undefined, view: RateCapabilityViewSpec) {
  const categories = new Map<string, number>();
  const { values, label } = categoryLabels(result, view);
  for (const value of values) {
    if (!finite(value)) continue;
    const category = label(value);
    const current = categories.get(category);
    if (current === undefined || value < current) categories.set(category, value);
  }
  return [...categories.entries()]
    .sort((first, second) => first[1] - second[1])
    .map(([category]) => category);
}

export function useRateCapabilityResult(
  analysisId: number,
  spec: AnalysisSpec,
  enabled = true,
) {
  const familyActivity = usePlotFamilyActivity();
  const computation = rateCapabilityComputationFor(spec);
  const signature = useMemo(
    () =>
      JSON.stringify({
        // Only the sample set (not display-only exclusions) changes the data,
        // so hiding a cell filters client-side without a recompute.
        entries: spec.selection.entries,
        rate_capability: computation,
      }),
    [spec.selection.entries, computation],
  );
  const tokenKey = `rate-capability:${analysisId}:${signature}`;
  const result = useQuery({
    queryKey: ["rate-capability", analysisId, signature, familyActivity.sourceRevision],
    meta: { cacheOnly: familyActivity.cacheOnly },
    queryFn: async () => {
      const token = newRecognitionToken();
      setRecognitionToken(tokenKey, token);
      try {
        return await post<RateCapabilityResult>(
          `/api/analyses/${analysisId}/rate-capability`,
          { spec, display_available: true, expected_source_revision: familyActivity.sourceRevision, cache_only: familyActivity.cacheOnly, job_token: familyActivity.cacheOnly ? undefined : token },
        );
      } finally {
        window.setTimeout(() => {
          clearRecognitionToken(tokenKey, token);
        }, 300);
      }
    },
    retry: familyActivity.cacheOnly ? false : undefined,
    enabled: familyActivity.enabled && enabled && spec.selection.entries.length > 0,
    staleTime: 5 * 60_000,
    placeholderData: (previous) => previous,
  });
  usePlotFamilyQuerySettled(result);
  const computeToken = useSharedRecognitionToken(
    result.isLoading || result.isFetching ? tokenKey : null,
  );
  return { ...result, computeToken };
}

/**
 * Cells with a rate test, by Cell ID, before any visibility filter.
 *
 * These are positions rather than analysis-wide sample slots: most Cells may have no rate test, and
 * slots would leave gaps that let two of three drawn lines share a colour.
 */
export function rateCapabilityCellKeys(result: Pick<RateCapabilityResult, "blocks" | "comparison">): string[] {
  const ids = new Set([
    ...result.blocks.map((block) => block.cell_id),
    ...(result.comparison?.points ?? []).map((point) => point.cell_id),
  ]);
  return [...ids].sort((first, second) => first - second).map((id) => `rate-capability-cell-${id}`);
}

/** The default styles this tab hands to Series appearance. */
export const rateCapabilityEditorBaseFor = (result: RateCapabilityResult | undefined) => (style: PlotStyle) =>
  rateCapabilityBaseFor(style, result ? rateCapabilityCellKeys(result) : []);

export function rateCapabilityTracesForResult(
  result: RateCapabilityResult,
  spec: AnalysisSpec,
): Plotly.Data[] {
  const view = rateCapabilityViewFor(spec);
  const style = currentPlotStyle(spec, "crate");
  const baseFor = rateCapabilityBaseFor(style, rateCapabilityCellKeys(result));
  const comparisonPoints = result.comparison?.points ?? [];
  const descriptors = rateCapabilitySeriesDescriptors(result, spec);
  const legendRanks = seriesLegendRanks(descriptors, style.series_order);
  const cellIds = [
    ...new Set([
      ...result.blocks.map((block) => block.cell_id),
      ...comparisonPoints.map((point) => point.cell_id),
    ]),
  ]
    .sort((first, second) => first - second)
    // Respect the "Analysis samples" eye toggle: a hidden cell draws nothing.
    .filter(
      (cellId) =>
        !isCellHiddenInAnalysis(spec, cellId, result.selection_contexts),
    );
  const plottedX: (value: number) => string | number =
    view.x_spacing === "equal" ? categoryLabels(result, view).label : (value) => value;
  const isBar = view.visualization === "bar";

  if (view.y_axis === "asymmetry_ratio") {
    return cellIds.flatMap((cellId) => {
      const points = comparisonPoints
        .filter(
          (point) =>
            point.cell_id === cellId && finite(point.asymmetry_ratio),
        )
        .sort((first, second) => first.rate_c - second.rate_c);
      if (!points.length) return [];
      const descriptor = descriptors.find((d) => d.key === `rate-capability-cell-${cellId}`);
      if (!descriptor) return [];
      if (isSeriesHidden(spec, descriptor.visibilityKey ?? descriptor.key)) return [];
      const resolved = resolveSeriesStyle(
        baseFor(descriptor),
        descriptor,
        style.series_rules,
        style.series_overrides
      );
      if (resolved.hidden) return [];
      const actualX = points.map((point) => point.rate_c);
      const common = {
        name: resolved.name,
        // Spec 133 D: the series a double-click on this trace edits.
        cellxplorer_series: descriptor.key,
        showlegend: resolved.showInLegend,
        legendrank: legendRanks.get(descriptor.key),
        opacity: resolved.opacity,
        x: actualX.map(plottedX),
        y: points.map((point) => point.asymmetry_ratio),
        meta: { cellxplorer_export_x: actualX },
        legendgroup: `cell-${cellId}`,
        customdata: points.map((point) => [
          point.rate_c,
          point.reference_rate_c,
          point.charge_retention_pct,
          point.discharge_retention_pct,
          point.charge_capacity_mah,
          point.discharge_capacity_mah,
        ]),
        hovertemplate:
          "%{fullData.name}<br>" +
          "C-rate: %{customdata[0]:.4g}C<br>" +
          "Asymmetry: %{y:.4g}<br>" +
          "Charge retention: %{customdata[2]:.3g}%<br>" +
          "Discharge retention: %{customdata[3]:.3g}%<br>" +
          "Reference: %{customdata[1]:.4g}C<extra></extra>",
      };
      if (isBar) {
        return [
          {
            ...common,
            type: "bar",
            offsetgroup: `cell-${cellId}`,
            alignmentgroup: "rate-capability",
            marker: {
              color: resolved.color,
              line: { color: "#1f2937", width: resolved.lineWidth },
            },
          } as Plotly.Data,
        ];
      }
      return [
        {
          ...common,
          type: "scatter",
          mode: seriesPlotlyMode(resolved),
          line: {
            color: resolved.color,
            width: resolved.lineWidth,
            dash: resolved.lineDash,
            shape: resolved.lineShape,
          },
          marker: { color: resolved.color, size: resolved.markerSize, symbol: seriesPlotlySymbol(resolved) },
        } as Plotly.Data,
      ];
    });
  }

  const visibleFamilies = new Set([
    ...(view.show_charge ? ["charge"] : []),
    ...(view.show_discharge ? ["discharge"] : []),
  ]);
  const visibleBlocks = result.blocks.filter(
    (block) =>
      visibleFamilies.has(block.family) &&
      !isCellHiddenInAnalysis(
        spec,
        block.cell_id,
        result.selection_contexts,
      ) &&
      block.points.some(
        (point) => finite(pointX(point, view)) && finite(pointY(point, view)),
      ),
  );
  const multipleCells = new Set(visibleBlocks.map((block) => block.cell_id)).size > 1;
  return visibleBlocks
    .map((block) => {
      const descriptor = descriptors.find((d) => d.key === `rate-capability-${block.id}`);
      if (!descriptor) return null;
      if (isSeriesHidden(spec, descriptor.visibilityKey ?? descriptor.key)) return null;
      const points = [...block.points]
        .filter(
          (point) => finite(pointX(point, view)) && finite(pointY(point, view)),
        )
        .sort((first, second) => pointX(first, view)! - pointX(second, view)!);
      const resolved = resolveSeriesStyle(
        baseFor(descriptor),
        descriptor,
        style.series_rules,
        style.series_overrides
      );
      if (resolved.hidden) return null;
      const actualX = points.map((point) => pointX(point, view)!);
      const common = {
        name: resolved.name,
        // Spec 133 D: the series a double-click on this trace edits.
        cellxplorer_series: descriptor.key,
        showlegend: resolved.showInLegend,
        legendrank: legendRanks.get(descriptor.key),
        opacity: resolved.opacity,
        x: actualX.map(plottedX),
        y: points.map((point) => pointY(point, view)),
        meta: { cellxplorer_export_x: actualX },
        legendgroup: `cell-${block.cell_id}`,
        customdata: points.map((point) => [
          pointX(point, view),
          point.family,
          point.rate_c,
          point.current_ma,
          point.capacity_mah,
          point.fixed_rate_c,
          point.cycle,
          point.measurement_step_index,
        ]),
        hovertemplate:
          "%{fullData.name}<br>" +
          `${xTitle(view)}: %{customdata[0]:.4g}<br>` +
          `${yTitle(view)}: %{y:.4g}<br>` +
          "Sweep rate: %{customdata[2]:.4g}C<br>" +
          "Fixed complementary rate: %{customdata[5]:.4g}C<br>" +
          "Cycle: %{customdata[6]}<extra></extra>",
      };
      if (isBar) {
        return {
          ...common,
          type: "bar",
          offsetgroup: `cell-${block.cell_id}-${block.family}`,
          alignmentgroup: "rate-capability",
          marker: {
            color: resolved.color,
            line: { color: "#1f2937", width: resolved.lineWidth },
            pattern:
              block.family === "discharge"
                ? {
                    shape: "/",
                    fgcolor: "#1f2937",
                    fillmode: "overlay",
                    solidity: 0.22,
                  }
                : { shape: "" },
          },
        } as Plotly.Data;
      }
      return {
        ...common,
        type: "scatter",
        mode: seriesPlotlyMode(resolved),
        line: {
          color: resolved.color,
          width: resolved.lineWidth,
          dash: resolved.lineDash,
          shape: resolved.lineShape,
        },
        marker: {
          color: resolved.color,
          size: resolved.markerSize,
          symbol: seriesPlotlySymbol(resolved),
        },
      } as Plotly.Data;
    })
    .filter((trace): trace is Plotly.Data => trace !== null);
}

export function rateCapabilityLayoutForSpec(
  spec: AnalysisSpec,
  result?: RateCapabilityResult,
  traces: Plotly.Data[] = [],
): Partial<Plotly.Layout> {
  const view = rateCapabilityViewFor(spec);
  const style = currentPlotStyle(spec, "crate");
  const categories = orderedXCategories(result, view);
  const equalSpacing = view.x_spacing === "equal";
  const referenceLine =
    view.y_axis === "asymmetry_ratio"
      ? 1
      : view.y_axis === "retention_pct"
        ? 100
        : null;
  return simpleCartesianLayout(style, spec, {
    referenceAxes: [
      referenceAxis("x", `crate:${effectiveXAxis(view)}`, effectiveXAxis(view) === "c_rate" ? "C" : referenceUnits(xTitle(view)), xTitle(view), !equalSpacing),
      referenceAxis("y", `crate:${view.y_axis}`, view.y_axis === "asymmetry_ratio" ? "" : referenceUnits(yTitle(view)), yTitle(view)),
    ],
    traces,
    xTitle: xTitle(view),
    yTitle: yTitle(view),
    xAxis: {
      type: equalSpacing ? "category" : "linear",
      ...(equalSpacing
        ? {
            categoryorder: "array",
            categoryarray: categories,
          }
        : {}),
    },
    yAxis: view.visualization === "bar" ? { rangemode: "tozero" } : {},
    xAxisNumeric: !equalSpacing,
    baseMargin: { l: 76, r: 20, t: 12, b: 58 },
    extra: {
      barmode: "group",
      bargap: 0.16,
      bargroupgap: 0.06,
      shapes:
        referenceLine == null
          ? []
          : [
              {
                type: "line",
                xref: "paper",
                x0: 0,
                x1: 1,
                y0: referenceLine,
                y1: referenceLine,
                line: { color: "#868e96", width: 1, dash: "dot" },
              },
            ],
    },
  });
}

function compatibilityLabel(
  result: RateCapabilityResult,
  family: "charge" | "discharge",
) {
  const compatibility = result.compatibility[family];
  if (compatibility.compatible && compatibility.complete) return "Same protocol";
  if (!compatibility.complete) return "Incomplete match";
  return "Protocol mismatch";
}

function RateCapabilityHelp({ computation }: { computation: RateCapabilityComputationSpec }) {
  const [opened, setOpened] = useState(false);
  const { minimum, voltage, ratePercent } = rateCapabilityLimits(computation);
  return (
    <>
      <Button size="compact-xs" variant="subtle" leftSection={<IconInfoCircle size={14} />}
        onClick={() => setOpened(true)}>
        How rate capability works
      </Button>
      <Modal opened={opened} onClose={() => setOpened(false)} title="Rate capability" size="lg">
        <Stack gap="sm">
          <Text size="sm">
            Compare how much capacity a cell delivers at different charging or discharging speeds.
            For a charge sweep, charging speed varies and the following discharge speed stays fixed.
            For a discharge sweep, discharging speed varies and the preceding charge speed stays fixed.
          </Text>
          <Text size="sm">
            Your current rules require at least {minimum} distinct rates. A rate such as 1C expresses
            current relative to nominal capacity; 2C is twice that current and C/2 is half.
          </Text>
          <Accordion variant="separated">
            <Accordion.Item value="completion">
              <Accordion.Control>Completion and capacity details</Accordion.Control>
              <Accordion.Panel>
                <Stack gap="xs">
                  <Text size="sm">
                    Both the measurement and the opposite phase must reach their declared voltage
                    limits, using your {voltage} V cutoff tolerance. A timed step that ends before
                    its voltage limit is reached cannot supply a capability point.
                  </Text>
                  <Text size="sm">
                    Charge capacity comes from the constant-current (CC) portion only. A following
                    constant-voltage (CV) hold helps verify completion; its capacity is excluded.
                    Discharge capacity comes from the swept discharge step.
                  </Text>
                  <Text size="sm">
                    Declared protocol C-rates can be used directly. Nominal capacity is needed when
                    the app must convert programmed current to C-rate; it may also be reconstructed
                    from a protocol containing both current and C-rate. Missing nominal capacity
                    alone does not prevent a sweep with declared rates.
                  </Text>
                  <Text size="sm">
                    Rates are compared using your {ratePercent}% matching tolerance, with a minimum
                    difference allowance of 0.01C. Voltage limits and charge structure must also
                    agree within a sweep. Edit recognition rules to review rate order, fixed speed,
                    and repeated rests or controls. Show detected steps opens the protocol for inspection.
                  </Text>
                </Stack>
              </Accordion.Panel>
            </Accordion.Item>
          </Accordion>
        </Stack>
      </Modal>
    </>
  );
}

function RateCapabilityEvidenceDetails({ result, computation }: {
  result: RateCapabilityResult;
  computation: RateCapabilityComputationSpec;
}) {
  const messages = rateCapabilityEvidenceMessages(result.cells, result.config ?? computation);
  if (!messages.length) return null;
  return (
    <Accordion variant="separated" mt="xs" style={{ width: "100%" }}>
      <Accordion.Item value="evidence">
        <Accordion.Control><Text size="xs" fw={700}>What the data shows</Text></Accordion.Control>
        <Accordion.Panel>
          <Stack gap="xs">
            {messages.map((message) => <Text key={message} size="xs">{message}</Text>)}
          </Stack>
        </Accordion.Panel>
      </Accordion.Item>
    </Accordion>
  );
}

function FamilyRecognitionRules({
  family,
  computation,
  result,
  patch,
}: {
  family: "charge" | "discharge";
  computation: RateCapabilityComputationSpec;
  result?: RateCapabilityResult;
  patch: (patch: Partial<RateCapabilityFamilyPatternSpec>) => void;
}) {
  const pattern = computation.families[family];
  const fixedValues =
    family === "charge"
      ? result?.available.charge_fixed_rates_c ?? []
      : result?.available.discharge_fixed_rates_c ?? [];
  const structures = result?.available.charge_structures ?? [];
  return (
    <Stack gap="xs">
      <Switch
        size="sm"
        label={`Detect ${family}-rate capability`}
        checked={pattern.enabled}
        onChange={(event) => patch({ enabled: event.currentTarget.checked })}
      />
      <Select
        label="Charge-step structure"
        description={
          family === "charge"
            ? "The CC step supplies the plotted capacity; CV is completion evidence only."
            : "The fixed charge phase preceding each swept discharge."
        }
        value={pattern.charge_structure}
        data={[
          { value: "auto", label: "Automatically detected" },
          ...structures.map((structure) => ({
            value: structure,
            label: structureLabel(structure),
          })),
        ]}
        disabled={!pattern.enabled}
        onChange={(value) =>
          value &&
          patch({
            charge_structure:
              value as RateCapabilityFamilyPatternSpec["charge_structure"],
          })
        }
      />
      <Select
        label={`Fixed ${family === "charge" ? "discharge" : "charge"} rate`}
        value={
          pattern.fixed_rate_c == null
            ? "auto"
            : String(Number(pattern.fixed_rate_c.toFixed(6)))
        }
        data={[
          { value: "auto", label: "Automatically detected" },
          ...rateOptions(fixedValues),
        ]}
        disabled={!pattern.enabled}
        onChange={(value) =>
          value &&
          patch({ fixed_rate_c: value === "auto" ? null : Number(value) })
        }
      />
      <Select
        label="Rate progression"
        value={pattern.monotonic}
        data={[
          { value: "prefer", label: "Prefer monotonic sweeps" },
          { value: "require", label: "Require monotonic sweeps" },
          { value: "ignore", label: "Ignore rate order" },
        ]}
        disabled={!pattern.enabled}
        onChange={(value) =>
          value &&
          patch({
            monotonic: value as RateCapabilityFamilyPatternSpec["monotonic"],
          })
        }
      />
      <Select
        label="Rest/control scaffold"
        value={pattern.scaffold}
        data={[
          { value: "prefer", label: "Use as supporting evidence" },
          { value: "require", label: "Require repeated scaffold" },
          { value: "ignore", label: "Ignore rests and controls" },
        ]}
        disabled={!pattern.enabled}
        onChange={(value) =>
          value &&
          patch({
            scaffold: value as RateCapabilityFamilyPatternSpec["scaffold"],
          })
        }
      />
    </Stack>
  );
}

export function RateCapabilitySettings({
  analysisId,
  spec,
  update,
  recognitionEnabled = true,
}: {
  analysisId: number;
  spec: AnalysisSpec;
  update: (fn: (draft: AnalysisSpec) => void) => void;
  recognitionEnabled?: boolean;
}) {
  const result = useRateCapabilityResult(analysisId, spec, recognitionEnabled);
  const computation = rateCapabilityComputationFor(spec);
  const view = rateCapabilityViewFor(spec);

  const patchComputation = (patch: Partial<RateCapabilityComputationSpec>) =>
    update((draft) => {
      const current = rateCapabilityComputationFor(draft);
      draft.computation.rate_capability = {
        ...current,
        ...patch,
        families: patch.families ?? current.families,
      };
    });
  const patchFamily = (
    family: "charge" | "discharge",
    patch: Partial<RateCapabilityFamilyPatternSpec>,
  ) =>
    update((draft) => {
      const current = rateCapabilityComputationFor(draft);
      draft.computation.rate_capability = {
        ...current,
        families: {
          ...current.families,
          [family]: {
            ...current.families[family],
            ...patch,
          },
        },
      };
    });
  const patchView = (patch: Partial<RateCapabilityViewSpec>) =>
    update((draft) => {
      draft.presentation.rate_capability_view = {
        ...DEFAULT_VIEW,
        ...(draft.presentation.rate_capability_view ?? {}),
        ...patch,
      };
    });

  const blockFor = (family: "charge" | "discharge") =>
    result.data?.blocks.find((block) => block.family === family);
  const chargeBlock = blockFor("charge");
  const dischargeBlock = blockFor("discharge");
  const chargeRates = result.data?.available.charge_rates_c ?? [];
  const dischargeRates = result.data?.available.discharge_rates_c ?? [];
  const selectedCells = result.data?.cells.length ?? 0;
  const availablePoints = result.data?.points ?? [];
  const hasSpecificCurrent = availablePoints.some((point) =>
    finite(point.current_ma_g),
  );
  const hasArealCurrent = availablePoints.some((point) =>
    finite(point.current_ma_cm2),
  );
  const hasSpecificCapacity = availablePoints.some((point) =>
    finite(point.capacity_mah_g),
  );
  const hasArealCapacity = availablePoints.some((point) =>
    finite(point.capacity_mah_cm2),
  );
  const comparisonAvailable = Boolean(result.data?.comparison?.available);
  const comparisonReference = result.data?.comparison?.reference_rate_c;
  const asymmetrySelected = view.y_axis === "asymmetry_ratio";
  const [structureOpen, setStructureOpen] = useState(false);
  const highlightedByCell = useMemo(() => {
    const map = new Map<number, Set<number>>();
    for (const block of result.data?.blocks ?? []) {
      let steps = map.get(block.cell_id);
      if (!steps) {
        steps = new Set();
        map.set(block.cell_id, steps);
      }
      for (const point of block.points) steps.add(point.measurement_step_index);
    }
    return map;
  }, [result.data?.blocks]);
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
              Compares capacity as one direction changes speed and the opposite stays fixed.
            </Text>
          </div>
          <Group gap="xs">
            <RateCapabilityHelp computation={computation} />
            <Button
              size="compact-xs"
              variant="light"
              leftSection={<IconListSearch size={14} />}
              disabled={!structureCells.length}
              onClick={() => setStructureOpen(true)}
            >
              Show detected steps
            </Button>
            <Badge
              color={
                result.isLoading
                  ? "gray"
                  : chargeBlock || dischargeBlock
                    ? "teal"
                    : "gray"
              }
              variant="light"
            >
              {result.isLoading
                ? "Detecting"
                : !result.data && !recognitionEnabled
                  ? "Not started"
                : !spec.selection.entries.length
                  ? "No cells"
                : `${Number(Boolean(chargeBlock)) + Number(Boolean(dischargeBlock))} detected`}
            </Badge>
          </Group>
        </Group>
        <ProtocolStructureViewer
          opened={structureOpen}
          onClose={() => setStructureOpen(false)}
          cells={structureCells}
          highlightedByCell={highlightedByCell}
        />

        {(["charge", "discharge"] as const).map((family) => {
          const block = blockFor(family);
          const compatibility = result.data?.compatibility[family];
          return (
            <Box key={family} mb="xs">
              <Group justify="space-between" gap="xs">
                <Text size="xs" fw={700}>{familyLabel(family)}</Text>
                {selectedCells > 1 && compatibility && (
                  <Badge
                    size="xs"
                    color={
                      compatibility.compatible && compatibility.complete
                        ? "teal"
                        : "yellow"
                    }
                    variant="light"
                  >
                    {compatibilityLabel(result.data!, family)}
                  </Badge>
                )}
              </Group>
              <Text size="xs" c={block ? undefined : "dimmed"}>
                {block
                  ? `${structureLabel(block.charge_structure)} · ${block.rates_c
                      .map(cRate)
                      .join(", ")} · ${
                      family === "charge" ? "discharge" : "charge"
                    } fixed at ${cRate(block.fixed_rate_c)}`
                  : !computation.families[family].enabled
                    ? "Detection is turned off for this direction."
                    : !spec.selection.entries.length
                      ? "Add cells or replicates to identify a sweep."
                    : !result.data && !recognitionEnabled
                      ? "Start a plot to identify charge and discharge sweeps."
                    : result.isError
                      ? "Recognition failed. See the error in the plot."
                      : result.isLoading || result.isFetching
                        ? "Checking the protocol and completed steps…"
                        : !result.data
                          ? "Waiting to identify the protocol and completed steps."
                        : "No supported completed sweep matched. Review rules and inspect the steps."}
              </Text>
            </Box>
          );
        })}

        {result.data && !result.isFetching && !result.isError && (
          <RateCapabilityEvidenceDetails result={result.data} computation={computation} />
        )}

        {Boolean(result.data?.invalid_execution_count) && (
          <Text size="xs" c="orange">
            {result.data?.invalid_execution_count} incomplete candidate{" "}
            {result.data?.invalid_execution_count === 1 ? "pair was" : "pairs were"} excluded.
          </Text>
        )}
        {comparisonAvailable && finite(comparisonReference) && (
          <Text size="xs" c="dimmed">
            Shared charge/discharge reference: {cRate(comparisonReference)}
            {selectedCells > 1 ? " across all selected cells" : ""}
          </Text>
        )}
        <Divider my="xs" />
        <MultiSelect
          label="Charge rates to plot"
          data={rateOptions(chargeRates)}
          value={selectedRateValues(
            computation.families.charge.selected_rates_c,
          )}
          placeholder={chargeRates.length ? "All detected rates" : "No detected rates"}
          searchable
          clearable
          disabled={!chargeRates.length}
          onChange={(values) =>
            patchFamily("charge", {
              selected_rates_c: values.map(Number),
            })
          }
        />
        <MultiSelect
          mt="xs"
          label="Discharge rates to plot"
          data={rateOptions(dischargeRates)}
          value={selectedRateValues(
            computation.families.discharge.selected_rates_c,
          )}
          placeholder={
            dischargeRates.length ? "All detected rates" : "No detected rates"
          }
          searchable
          clearable
          disabled={!dischargeRates.length}
          onChange={(values) =>
            patchFamily("discharge", {
              selected_rates_c: values.map(Number),
            })
          }
        />

        <Accordion variant="contained" mt="xs">
          <Accordion.Item value="rules">
            <Accordion.Control>
              <Text size="xs" fw={700}>Edit recognition rules</Text>
            </Accordion.Control>
            <Accordion.Panel>
              <NumberInput
                label="Minimum distinct rates"
                min={2}
                max={20}
                value={computation.min_points}
                onChange={(value) =>
                  typeof value === "number" &&
                  patchComputation({ min_points: value })
                }
              />
              <NumberInput
                mt="xs"
                label="Cutoff tolerance"
                suffix=" V"
                min={0.001}
                max={0.2}
                decimalScale={3}
                value={computation.cutoff_tolerance_v}
                onChange={(value) =>
                  typeof value === "number" &&
                  patchComputation({ cutoff_tolerance_v: value })
                }
              />
              <NumberInput
                mt="xs"
                label="C-rate matching tolerance"
                suffix=" %"
                min={0.1}
                max={20}
                decimalScale={1}
                value={computation.rate_tolerance_fraction * 100}
                onChange={(value) =>
                  typeof value === "number" &&
                  patchComputation({
                    rate_tolerance_fraction: value / 100,
                  })
                }
              />
              <Accordion variant="separated" mt="xs">
                <Accordion.Item value="charge">
                  <Accordion.Control>
                    <Text size="xs" fw={700}>Charge pattern</Text>
                  </Accordion.Control>
                  <Accordion.Panel>
                    <FamilyRecognitionRules
                      family="charge"
                      computation={computation}
                      result={result.data}
                      patch={(patch) => patchFamily("charge", patch)}
                    />
                  </Accordion.Panel>
                </Accordion.Item>
                <Accordion.Item value="discharge">
                  <Accordion.Control>
                    <Text size="xs" fw={700}>Discharge pattern</Text>
                  </Accordion.Control>
                  <Accordion.Panel>
                    <FamilyRecognitionRules
                      family="discharge"
                      computation={computation}
                      result={result.data}
                      patch={(patch) => patchFamily("discharge", patch)}
                    />
                  </Accordion.Panel>
                </Accordion.Item>
              </Accordion>
            </Accordion.Panel>
          </Accordion.Item>
        </Accordion>
      </Paper>

      <Paper p="sm" withBorder>
        <Text size="sm" fw={700} mb="xs">Series and axes</Text>
        <Group gap="lg">
          <Switch
            size="sm"
            label="Charge"
            checked={view.show_charge}
            disabled={asymmetrySelected}
            onChange={(event) =>
              patchView({ show_charge: event.currentTarget.checked })
            }
          />
          <Switch
            size="sm"
            label="Discharge"
            checked={view.show_discharge}
            disabled={asymmetrySelected}
            onChange={(event) =>
              patchView({ show_discharge: event.currentTarget.checked })
            }
          />
        </Group>
        <Select
          mt="xs"
          label="Visualization"
          value={view.visualization}
          data={[
            { value: "line", label: "Line plot" },
            { value: "bar", label: "Grouped bars" },
          ]}
          onChange={(value) =>
            value &&
            patchView({
              visualization:
                value as RateCapabilityViewSpec["visualization"],
            })
          }
        />
        <Select
          mt="xs"
          label="X axis"
          description={
            asymmetrySelected
              ? "Asymmetry compares charge and discharge at the same C-rate."
              : undefined
          }
          value={asymmetrySelected ? "c_rate" : view.x_axis}
          disabled={asymmetrySelected}
          data={[
            { value: "c_rate", label: "C-rate" },
            { value: "current_ma", label: "Current magnitude" },
            {
              value: "current_ma_g",
              label: "Specific current",
              disabled: availablePoints.length > 0 && !hasSpecificCurrent,
            },
            {
              value: "current_ma_cm2",
              label: "Areal current density",
              disabled: availablePoints.length > 0 && !hasArealCurrent,
            },
          ]}
          onChange={(value) =>
            value &&
            patchView({ x_axis: value as RateCapabilityViewSpec["x_axis"] })
          }
        />
        <Select
          mt="xs"
          label="X-axis spacing"
          value={view.x_spacing}
          data={[
            {
              value: "equal",
              label: "Equal spacing between conditions",
            },
            {
              value: "proportional",
              label: "Proportional to numerical value",
            },
          ]}
          onChange={(value) =>
            value &&
            patchView({
              x_spacing: value as RateCapabilityViewSpec["x_spacing"],
            })
          }
        />
        <Select
          mt="xs"
          label="Y axis"
          value={view.y_axis}
          data={[
            { value: "capacity_mah", label: "CC capacity" },
            {
              value: "capacity_mah_g",
              label: "Specific CC capacity",
              disabled: availablePoints.length > 0 && !hasSpecificCapacity,
            },
            {
              value: "capacity_mah_cm2",
              label: "Areal CC capacity",
              disabled: availablePoints.length > 0 && !hasArealCapacity,
            },
            {
              value: "retention_pct",
              label: "Retention from lowest common rate",
              disabled: !comparisonAvailable,
            },
            {
              value: "asymmetry_ratio",
              label: "Rate-capability asymmetry",
              disabled: !comparisonAvailable,
            },
          ]}
          onChange={(value) =>
            value &&
            patchView({ y_axis: value as RateCapabilityViewSpec["y_axis"] })
          }
        />
        {view.visualization === "bar" &&
          view.y_axis !== "asymmetry_ratio" && (
            <Text size="xs" c="dimmed" mt="xs">
              Cell identity uses color. Charge bars are solid; discharge bars
              use diagonal hatching.
            </Text>
          )}
        {!comparisonAvailable && (
          <Text size="xs" c="dimmed" mt="xs">
            Normalized retention and asymmetry require charge and discharge
            sweeps with at least one shared rate for every selected cell.
          </Text>
        )}
      </Paper>
    </Stack>
  );
}

export function RateCapabilityPlotCard({
  analysisId,
  analysisTitle,
  plotName,
  plotKey,
  spec,
  update,
  recognitionEnabled = true,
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
  recognitionEnabled?: boolean;
  onReadyChange?: (ready: boolean) => void;
  edited?: boolean;
  onNewPlot?: () => void;
  newPlotEnabled?: boolean;
  onUpdatePlot?: () => void;
  updatePlotEnabled?: boolean;
  updatePlotLabel?: string;
}) {
  const [stylePanelOpen, setStylePanelOpen] = useState(false);
  const [plotSize, setPlotSize] = useState<{
    width: number;
    height: number;
  } | null>(null);
  const plotDivRef = useRef<HTMLElement | null>(null);
  const { containerRef, sync: syncPlotSize } = usePlotSizeSync(plotDivRef);
  const result = useRateCapabilityResult(analysisId, spec, recognitionEnabled);
  const view = rateCapabilityViewFor(spec);
  const computation = rateCapabilityComputationFor(spec);
  const style = currentPlotStyle(spec, "crate");
  const viewSignature = useMemo(() => familyPlotViewSignature(spec), [spec]);
  const traces = useMemo(
    () => (result.data ? rateCapabilityTracesForResult(result.data, spec) : []),
    [result.data, viewSignature],
  );
  const zoomSignature = JSON.stringify([plotKey ?? analysisId, view, style.x_axis, style.y_axis]);
  const zoom = useZoomMemory(zoomSignature);
  const homeLayout = useMemo(
    () => rateCapabilityLayoutForSpec(spec, result.data, traces),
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
      current &&
      current.width === next.width &&
      current.height === next.height
        ? current
        : next,
    );
  };

  const seriesDescriptors = useMemo(
    () =>
      result.data
        ? rateCapabilitySeriesDescriptors(result.data, spec)
        : [],
    [result.data, spec]
  );
  const seriesBaseFor = useMemo(() => rateCapabilityEditorBaseFor(result.data), [result.data]);
  const seriesVisibilityCandidates = useMemo(
    () =>
      seriesDescriptors
        .filter((descriptor) =>
          view.y_axis === "asymmetry_ratio"
            ? descriptor.key.startsWith("rate-capability-cell-")
            : descriptor.key.startsWith("rate-capability-") &&
              !descriptor.key.startsWith("rate-capability-cell-"),
        )
        .map(({ key, label, visibilityKey }) => ({
          key: visibilityKey ?? key,
          label,
        })),
    [seriesDescriptors, view.y_axis],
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
            crate: {
              ...currentPlotStyle(spec, "crate"),
              ...(draft.styleOverlay ?? {}),
              series_overrides: draft.overrides,
              series_rules: draft.rules,
            },
          },
        },
      };
      const data = decimatePreviewTraces(rateCapabilityTracesForResult(result.data, draftSpec));
      return { data, layout: rateCapabilityLayoutForSpec(draftSpec, result.data, data) };
    },
    [result.data, spec],
  );

  const dataExport = async (baseName: string, exportStyle: PlotStyle = style) => {
    try {
      await downloadDataExport(
        tracesToColumns(traces, layout),
        exportStyle,
        baseName,
      );
    } catch (error) {
      notifications.show({
        color: "red",
        message:
          error instanceof Error ? error.message : "Data export failed.",
      });
    }
  };
  const mismatch = result.data?.badges.some(
    (badge) => badge.kind === "rate_capability_protocol_mismatch",
  );
  const usesCommonReference =
    view.y_axis === "retention_pct" ||
    view.y_axis === "asymmetry_ratio";
  const comparison = result.data?.comparison;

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
          tabName="C-rate"
          plotName={plotName}
          subtitle={`${yTitle(view)} vs ${xTitle(view).toLowerCase()}`}
          quantityName={yTitle(view)}
          xAxisName={style.x_title ?? xTitle(view)}
          sampleSummary={`${traces.length} ${
            traces.length === 1 ? "series" : "series"
          }`}
          onEditLegend={() => plotEditing.plotEditing.onEdit({ kind: "legend" })}
          imageTraces={traces}
          onDataExport={dataExport}
          style={style}
          edited={edited}
          onNewPlot={onNewPlot}
          newPlotEnabled={newPlotEnabled}
          manualZoom={{ pending: zoom.pending, style, layout, reset: zoom.reset, setStyle: (fn) => update((draft) => writeScopedStyle(draft, "crate", fn)) }}
          onUpdatePlot={onUpdatePlot}
          updatePlotEnabled={updatePlotEnabled}
          updatePlotLabel={updatePlotLabel}
          layout={layout}
          viewSize={plotSize}
          canExport={traces.length > 0}
        />
        <Group justify="flex-end" mb="xs">
          <RateCapabilityHelp computation={computation} />
        </Group>
        {result.isError && (
          <Alert color="red">
            {(result.error as Error).message ||
              "Could not detect rate-capability sweeps."}
          </Alert>
        )}
        {mismatch && (
          <Alert color="yellow" py="xs" mb="xs">
            Selected cells resolved to different rate-capability patterns.
            Curves are shown for inspection but are not directly equivalent.
          </Alert>
        )}
        {!spec.selection.entries.length ? (
          <Center h={480}>
            <Text size="sm" c="dimmed" ta="center" maw={410}>
              Add cells or replicates to detect charge- and discharge-rate
              capability sweeps.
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
        ) : result.isError && !traces.length ? (
          <Center h={480}><Text size="sm" c="dimmed">Recognition could not finish. See the error above.</Text></Center>
        ) : result.isFetching && !traces.length ? (
          <Center h={480}><Text size="sm" c="dimmed">Checking the protocol and completed steps…</Text></Center>
        ) : !result.data ? (
          <Center h={480}>
            <Text size="sm" c="dimmed" ta="center">
              {recognitionEnabled
                ? "Waiting to identify the protocol and completed steps."
                : "Start a plot to identify charge and discharge sweeps."}
            </Text>
          </Center>
        ) : !traces.length ? (
          <Center h={480}>
            <Stack gap="xs" maw={480} style={{ maxHeight: 460, overflowY: "auto" }}>
              <Text size="sm" c="dimmed" ta="center">
                {usesCommonReference && comparison?.reason
                  ? comparison.reason
                  : result.data?.blocks.length
                    ? "A sweep matched, but no points are visible with these series, axes, and selected rates. Review those controls and series visibility."
                    : !computation.families.charge.enabled && !computation.families.discharge.enabled
                      ? "Rate-capability detection is turned off for both directions. Enable a direction in Edit recognition rules."
                      : rateCapabilityNoMatchGuidance(result.data?.config ?? computation)}
              </Text>
              {result.data && <RateCapabilityEvidenceDetails result={result.data} computation={computation} />}
            </Stack>
          </Center>
        ) : (
          <>
            <Text size="xs" c="dimmed" mb={4}>
              {usesCommonReference &&
              finite(comparison?.reference_rate_c)
                ? `Normalized to the lowest rate shared by charge, discharge, and all displayed cells: ${cRate(
                    comparison.reference_rate_c,
                  )}.`
                : "Charge curves use capacity from the CC step only. Following CV capacity is excluded."}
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
                onLegendMove={(x, y) => update((draft) => writeScopedStyle(draft, "crate", (next) => {
                  next.legend_mode = "inside";
                  next.legend_inside_position = "custom";
                  next.legend_custom_x = x;
                  next.legend_custom_y = y;
                }))}
                onReferenceLabelMove={(moves) => update((draft) => writeScopedStyle(draft, "crate", (next) => applyReferenceLabelMoves(next, moves)))}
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
        axisScope="crate"
        sampleBars={view.visualization === "bar"}
        plotKey={plotKey ?? `analysis:${analysisId}:crate`}
        xAxisNumeric={view.x_spacing !== "equal"}
        seriesDescriptors={seriesDescriptors}
        seriesBaseFor={seriesBaseFor}
        buildSeriesPreview={buildSeriesPreview}
      />
    </Group>
  );
}
