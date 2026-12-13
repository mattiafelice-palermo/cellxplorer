import { armTimeZoom } from "./timeZoomMotion";
import { setDisplayQuality, useDisplayQuality, useTimeDisplayPlan } from "./useDisplayQuality";
import type { DisplayQuality } from "./displayQuality";
import { postTimeCapacity, supportsDayCoordinates } from "../../../../../api";
import { withMprReadNotice } from "../../plotting/mprReadNotice";
import { PLOT_TIME_UNITS, secondsPerPlotTimeUnit } from "../../../../../plotTimeUnits";
import { NegativeTimeNotice } from "./NegativeTimeNotice";
import { BalanceEndNotice } from "./BalanceEndNotice";
import { balanceStopShapes } from "./timeCapacityBalanceStop";
import { ChargeBalanceControls } from "./ChargeBalanceControls";
import { timeCapacityShadeRenderer, withSeriesShadeKeys } from "./timeCapacityShadeTraces";
import { liveCycleShadeTraces } from "./liveCycleShades";
import { shadeDrivers } from "../../plotting/seriesShades";
import { balanceAxisTitle, chargeBalanceTraces, type BalanceLines } from "./chargeBalancePlot";
import { hasSocCalibration } from "./chargeBalanceCalibration";
import { OutOfWindowCellsNotice } from "./OutOfWindowCellsNotice";
import {
  computeTimeCapacityOutOfWindowNotice,
  type SelectedCellCycleSummary,
} from "./timeCapacityOutOfWindowNoticePolicy";
import { usePlotFamilyActivity, usePlotFamilyQuerySettled } from "../../plotting/plotFamilyActivity";
import { referenceAxis, referenceUnits, withReferenceLines, applyReferenceLabelMoves } from "../../plotting/plotReferenceLines";
import {
  Accordion,
  Alert,
  Button,
  Box,
  Center,
  Checkbox,
  Combobox,
  Group,
  Badge,
  InputBase,
  LoadingOverlay,
  Paper,
  Select,
  SegmentedControl,
  Stack,
  Switch,
  Text,
  useCombobox,
} from "@mantine/core";
import { notifications } from "@mantine/notifications";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import PlotlyLib from "plotly.js-dist-min";
import { memo, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";

import {
  get,
  post,
  postBlob,
  type AnalysisSpec,
  type BackgroundJob,
  type PlotStyle,
  type SeriesStyleOverride,
  type SeriesStyleRule,
  type TimeCapacityResult,
  type TimeCapacityRefinementResult,
  type TimeCapacityTrace,
} from "../../../../../api";
import { DebouncedNumberInput } from "../../../../../components/DebouncedInputs";
import {
  shouldShowVoltageChannelSelector,
  ensureVoltageChannelSelection,
  plotlySafeText,
  timeCapacityExportOptions,
  timeCapacityExportMatchesRequest,
  voltageChannelAvailabilityPublication,
  voltageChannelAvailabilitySignature,
  voltageChannelDataIdentity,
  voltageChannelUnavailableMessage,
  voltageChannelLabel,
  voltageChannelSelectionLabel,
  voltageChannelSelectionSummary,
  voltageChannelSelectorOptions,
  voltageChannelsUnavailable,
  voltageChannelsUnavailableMessage,
  timeCapacityResultMatchesVoltageChannels,
  type VoltageChannel,
} from "../../policies/voltageChannelPolicy";
import {
  timeCapacityCompatibilitySignature,
  timeCapacityDataExportSpec,
  timeCapacityDataSignature,
  timeCapacityPlotExportReady,
  timeCapacityPlaceholderData,
  timeCapacityRetainedPanResult,
  timeCapacityScientificRequestSpec,
  timeCapacityDisplayChoice,
  timeCapacityUsesContinuousTime,
  negativeTimeOriginCycle,
  timeCapacityWithDisplayChoice,
} from "../../policies/timeCapacityQueryPolicy";
import {
  hiddenSeriesIdsAfterShowAll,
  hiddenSeriesIdsAfterShowOnly,
  isSeriesHidden,
  plotSeriesVisibilityItems,
} from "../../policies/analysisVisibility";
import Plot from "../../../../../components/Plot";
import { getTimeCapacityExplainer } from "../../plotting/plotExplainers";
import {
  axisLayout,
  currentAxisLayout,
  numericTraceExtent,
  paddedAutoRange,
} from "../../plotting/plotAxisLayout";
import {
  downloadBlob,
  downloadDataExport,
  normalizedRowStride,
  strideColumns,
  timeCapacityExportPointBudget,
  tracesToColumns,
} from "../../plotting/plotExport";
import { autoFitForUnheldAxes, sampleMembershipSignature as membershipSignature } from "./timeCapacityZoomScope";
import {
  axisGapDelta,
  draggedLegendPoint,
  hoverLabelLayout,
  legendLayout,
  legendMargins,
  tickLayout,
} from "../../plotting/plotLayout";
import {
  interactivePlotTraces,
  newComputeToken,
  useDelayedFlag,
  usePlotSizeSync,
  useZoomMemory,
} from "../../plotting/plotRuntime";
import { useUpdatedRangeNotice } from "../../plotting/UpdatedRangeNotice";
import {
  currentPlotStyle,
  changeTimeAxes,
  writeScopedStyle,
} from "../../plotting/plotStyle";
import { timeCapacityRenderSpec, timeCapacityViewSignature } from "./timeCapacityRenderSpec";
import { sampleSlotsForResult, timeCapacityBaseFor, type SeriesBaseFor } from "../../plotting/seriesBaseStyle";
import { cycleShadedColor, cycleShadingSupported, resolvedCycleShading, withCycleShadingKey } from "../../plotting/cycleShading";
import {
  decimatePreviewTraces,
  resolveSeriesStyle,
  seriesLegendRanks,
  seriesPlotlyMode,
  seriesPlotlySymbol,
  compactHoverName,
  timeCapacitySeriesDescriptors,
  timeCapacitySeriesDescriptor,
  timeCapacityVoltageSeriesDescriptor,
  timeCapacityCurrentSeriesDescriptors,
  chargeBalanceSeriesDescriptors,
  timeCapacityCurrentAxisLabel as currentAxisLabel,
  type TimeCapacityCurrentQuantity as CurrentQuantity,
  type SeriesDescriptor,
} from "../../plotting/seriesStyling";
import { sourceExportColumns, sourceExportColumnsFromPoints } from "../../plotting/sourceChainPlot";
import {
  timeCapacitySourceAt,
  type TimeCapacitySourcePoint,
} from "./timeCapacityProvenance";
import {
  timeCapacitySeriesVisibilityCandidatesForConfig,
  timeCapacityTraceIsHidden,
  timeCapacityVisibilityKey,
  timeCapacityVisibleVoltageChannels,
  timeCapacityVoltageVisibilityKey,
} from "./timeCapacityVisibility";
import {
  consecutiveTimeCapacityExportColumns,
  timeCapacityNativeExportPlan,
} from "./timeCapacityDataExport";
import {
  timeCapacityRefinementChunks,
  TimeCapacityDetailCache,
  timeCapacityBufferedRefinementViewport,
  loadTimeCapacityRefinement,
  includeOffscreenLegendRows,
  timeCapacityRefinementCanSchedule,
  timeCapacityRefinementDisplayIsCurrent,
  timeCapacityRefinementWorthwhile,
  buildTimeCapacityViewportIndex,
  timeCapacityViewportSummaryFromIndex,
  timeCapacityViewportContains,
  type TimeCapacityViewport,
} from "./timeCapacityRefinementPolicy";
import {
  timeCapacityMarginServes,
  timeCapacityMarginViewport,
  timeCapacityMarginViewportWidth,
  timeCapacityPanMarginDecision,
  timeCapacityPanMarginEligible,
  type TimeCapacityLoadedMargin,
} from "./timeCapacityPanMargin";
import type { NavigationRanges } from "../../plotting/plotNavigation";
import { TimeCapacityRefinementLifecycle } from "./timeCapacityRefinementLifecycle";
import { captureTimeCapacityRefinement, type TimeCapacityRefinementCrossfade } from "./timeCapacityRefinementReveal";
import { TimeCapacityCycleNavigation } from "./TimeCapacityCycleNavigation";
import { useTimeCapacityProgressiveWarmup } from "./useTimeCapacityProgressiveWarmup";
import { timeCapacityRangeSpec, TIME_CAPACITY_COMMITTED_VIEWPORT_WIDTH } from "./timeCapacityWarmupPolicy";
import {
  timeCapacityPreviewCancel,
  timeCapacityPreviewMaxPoints,
  timeCapacityPreviewFlushMoving,
  timeCapacityPreviewOnMove,
  timeCapacityPreviewOnMovingRequestComplete,
  timeCapacityPreviewPromoteOnIdle,
  timeCapacityPreviewRequestIsCurrent,
  timeCapacityPreviewSchedulerInitialState,
  timeCapacityCommittedNavigationCancel,
  timeCapacityCommittedNavigationOnRange,
  timeCapacityCommittedNavigationOnRequestSettled,
  timeCapacityCommittedNavigationRequestIsCurrent,
  timeCapacityCommittedNavigationSchedulerInitialState,
  TIME_CAPACITY_PREVIEW_IDLE_MS,
  TIME_CAPACITY_PREVIEW_MOVING_INTERVAL_MS,
  type TimeCapacityCycleRange,
  type TimeCapacityCommittedNavigationRequest,
  type TimeCapacityCommittedNavigationSchedulerState,
  type TimeCapacityPreviewRequest,
  type TimeCapacityPreviewSchedulerState,
} from "./timeCapacityCycleNavigationPolicy";
import {
  timeCapacityDefaultWindowKey,
  timeCapacityDefaultWindowRequest,
  timeCapacityDefaultWindowStillApplies,
  timeCapacityOpeningWindow,
} from "./timeCapacityDefaultWindow";
import {
  buildTimeCapacityCycleXIndex,
  interpolatedXRangeForCycleIndex,
  nextTimeCapacityPanMotion,
  timeCapacityBufferCancel,
  timeCapacityBufferOnFailed,
  timeCapacityBufferOnMove,
  timeCapacityBufferOnRendered,
  timeCapacityBufferOnResponseReady,
  timeCapacityBufferPlanForWindow,
  timeCapacityBufferSchedulerInitialState,
  timeCapacityPanningEnabled,
  yDataOutsideRange,
  TIME_CAPACITY_BUFFER_VIEWPORT_WIDTH,
  type TimeCapacityBufferRequest,
  type TimeCapacityBufferSchedulerDecision,
  type TimeCapacityBufferSchedulerState,
  type TimeCapacityPanMotion,
} from "./timeCapacityViewportBuffer";
import {
  ComputeProgress,
  PlotHeader,
  type PlotDataExportScope,
} from "../../plotting/PlotHeader";
import { PlotStylePanel } from "../../plotting/PlotStylePanel";
import { hasManualAxisRanges, snapshotAxisRanges, type AxisRangeSnapshot, type PlotToolbarButton } from "../../plotting/plotToolbar";
import { ANALYSIS_PLOT_NAVIGATION, usePlotToolbarConfig } from "../../plotting/usePlotToolbar";
import { usePlotEditing } from "../../plotting/usePlotEditing";
import {
  DERIVED_CV_CURRENT_LABEL,
  convertDerivedCvCurrent,
  derivedCvCurrentLabel,
  derivedCvCurrentUnit,
} from "./timeCapacityDerivedCurrent";
import {
  newTimeCapacityProfileRequestId,
  timeCapacityPerformanceNow,
  timeCapacityPerformanceProfiler,
  timeCapacityProfileResultIsCurrent,
  timeCapacityResolvedCellCount,
  type TimeCapacityPerformanceContext,
} from "../../performance/timeCapacityPerformanceProfile";

export type TimeCapacityConfig = Omit<
  NonNullable<AnalysisSpec["computation"]["time_capacity"]>,
  "voltage_channels"
> & {
  voltage_channels: VoltageChannel[];
};
type TimeCapacityCurrentQuantity = TimeCapacityConfig["current_left"];
type TimeCapacityCurrentAxis = TimeCapacityConfig["current_right"];
export type TimeCapacityVoltageChannel = VoltageChannel;

// Vertical double-headed arrow: "expand the y axis to fit".
const TIME_CAPACITY_FIT_Y_MODEBAR_ICON = {
  width: 512,
  height: 512,
  path: "M256 24 L336 128 H288 V384 H336 L256 488 L176 384 H224 V128 H176 Z",
};

const TIME_CAPACITY_GRID_MODEBAR_ICON = {
  width: 512,
  height: 512,
  path: "M64 64h144v144H64zM304 64h144v144H304zM64 304h144v144H64zM304 304h144v144H304z",
};

function timeCapacitySpecWithPreview(
  spec: AnalysisSpec,
  range: TimeCapacityCycleRange,
  resolution: TimeCapacityPreviewRequest["resolution"],
  maxPointsOverride?: number,
): AnalysisSpec {
  return timeCapacityRangeSpec(spec, timeCapacityConfig(spec), range, resolution, maxPointsOverride);
}

function timeCapacitySpecWithCycleRange(
  spec: AnalysisSpec,
  range: TimeCapacityCycleRange,
): AnalysisSpec {
  const config = timeCapacityConfig(spec);
  return {
    ...spec,
    computation: {
      ...spec.computation,
      time_capacity: {
        ...config,
        cycle_start: range.start,
        cycle_end: range.end,
      },
    },
  };
}

const CURRENT_AXIS_OPTIONS: { value: TimeCapacityCurrentQuantity; label: string }[] = [
  { value: "current_ma", label: "Current (mA)" },
  { value: "current_density", label: "Current density (mA/cm2)" },
  { value: "c_rate", label: "C-rate (C)" },
];

const CURRENT_RIGHT_AXIS_OPTIONS: { value: TimeCapacityCurrentAxis; label: string }[] = [
  { value: "none", label: "None" },
  ...CURRENT_AXIS_OPTIONS,
];

export const DEFAULT_TIME_CAPACITY: TimeCapacityConfig = {
  x_axis: "time",
  time_unit: "min",
  display_mode: "consecutive",
  time_reference: "selected_range",
  stacked: false,
  current_left: "current_ma",
  current_right: "none",
  electrode_area_cm2: null,
  view: "voltage_current",
  derivative_phase: "both",
  derivative_specific: false,
  derivative_absolute_discharge: true,
  smoothing_window: 7,
  cycle_start: 1,
  cycle_end: 3,
  cycles: [],
  max_points_per_cell: 4000,
  voltage_channel: "voltage",
  voltage_channels: ["voltage"],
};


export function timeCapacityConfig(spec: AnalysisSpec): TimeCapacityConfig {
  const saved = spec.computation.time_capacity as
    | NonNullable<AnalysisSpec["computation"]["time_capacity"]>
    | undefined;
  const legacyChannel =
    saved?.voltage_channel === "working_potential" || saved?.voltage_channel === "counter_potential"
      ? saved.voltage_channel
      : "voltage";
  const selectedChannels = ensureVoltageChannelSelection(
    saved?.voltage_channels,
    saved?.voltage_channels === undefined ? legacyChannel : "voltage",
  );
  return {
    ...DEFAULT_TIME_CAPACITY,
    ...saved,
    voltage_channel: selectedChannels[0] ?? legacyChannel,
    voltage_channels: selectedChannels,
  } as TimeCapacityConfig;
}


function numeric(values: (number | null)[]): number[] {
  return values.map((value) => (value === null || Number.isNaN(value) ? NaN : value));
}

function consecutiveX(values: number[]): number[] {
  const out: number[] = [];
  let offset = 0;
  let last = values.find((value) => !Number.isNaN(value)) ?? 0;
  for (const value of values) {
    if (Number.isNaN(value)) {
      out.push(NaN);
      continue;
    }
    if (value < last) offset += last;
    out.push(offset + value);
    last = value;
  }
  const first = out.find((value) => !Number.isNaN(value)) ?? 0;
  return out.map((value) => (Number.isNaN(value) ? value : value - first));
}

function overlapX(values: number[], trace: TimeCapacityTrace, mirrored: boolean): number[] {
  // Older saved responses lack display_x. Respect their counted pair labels and
  // keep unidentified runs local even if several files use cycle zero.
  const breaks = new Set([...(trace.source_boundary_indices ?? []), ...(trace.display_break_before ?? [])]);
  const chargeEnds = new Map<number, number>();
  const pairs = new Int32Array(mirrored ? values.length : 0);
  let half = 0;
  let firstHalf = 0;
  let start = NaN;
  let previousPhase = "";
  let previousCycle = -1;
  let acquisitionBreak = false;
  const reset = values.map((value, index) => {
    const phase = trace.phase[index];
    if (breaks.has(index) || phase === "unverified") acquisitionBreak = true;
    if (phase !== "charge" && phase !== "discharge") return NaN;
    const cycle = trace.display_only_cycle?.[index] ? 0 : Math.max(0, trace.cycle[index] ?? 0);
    const newBlock = previousCycle !== cycle || (cycle === 0 && acquisitionBreak);
    if (newBlock || previousPhase !== phase) {
      half++;
      start = NaN;
      if (newBlock) firstHalf = half;
    }
    previousPhase = phase;
    previousCycle = cycle;
    acquisitionBreak = false;
    const pair = half - (half - firstHalf) % 2;
    if (mirrored && phase === "discharge") pairs[index] = pair;
    if (!Number.isFinite(value)) return NaN;
    if (!Number.isFinite(start)) start = value;
    const elapsed = value - start;
    if (mirrored && cycle > 0 && phase === "charge") chargeEnds.set(pair, elapsed);
    return elapsed;
  });
  if (!mirrored) return reset;
  return reset.map((elapsed, index) => {
    if (trace.phase[index] !== "discharge") return elapsed;
    return (chargeEnds.get(pairs[index]) ?? NaN) - elapsed;
  });
}

function timeCapacityXAxisTitle(cfg: TimeCapacityConfig): string {
  if (cfg.view === "charge_balance") return cfg.x_axis === "capacity_mah"
    ? "Charge throughput (mAh)" : `Test time (${cfg.time_unit})`;
  return cfg.x_axis === "capacity_mah_g"
    ? "Specific capacity (mAh/g)"
    : cfg.x_axis === "capacity_mah_cm2"
    ? "Areal capacity (mAh/cm²)"
    : cfg.x_axis === "capacity_mah"
    ? "Capacity (mAh)"
    : cfg.display_mode !== "consecutive" ? `Time (${cfg.time_unit})`
    : timeCapacityUsesContinuousTime(cfg) ? `Test time (${cfg.time_unit})`
    : `Time from cycle range start (${cfg.time_unit})`;
}

function timeCapacityX(trace: TimeCapacityTrace, spec: AnalysisSpec): { x: number[]; title: string } {
  const cfg = timeCapacityConfig(spec);
  const title = timeCapacityXAxisTitle(cfg);

  // Compact ordinary responses make display_x authoritative and may omit the
  // redundant raw time array. Check it before touching any alternate x source
  // so rendering, hover and export do not depend on time_s being populated.
  if (trace.display_x?.length === trace.cycle.length) {
    return { x: numeric(trace.display_x), title };
  }

  let raw: number[];
  if (cfg.x_axis === "capacity_mah_g") {
    raw = numeric(trace.capacity_mah_g);
  } else if (cfg.x_axis === "capacity_mah_cm2") {
    raw = numeric(trace.capacity_mah_cm2 ?? []);
  } else if (cfg.x_axis === "capacity_mah") {
    raw = numeric(trace.capacity_mah);
  } else {
    const factor = secondsPerPlotTimeUnit(cfg.time_unit);
    raw = numeric(trace.time_s).map((value) => value / factor);
  }

  if (cfg.display_mode === "overlap_reset") {
    return { x: overlapX(raw, trace, false), title };
  }
  if (cfg.display_mode === "overlap_mirror") {
    return { x: overlapX(raw, trace, true), title };
  }
  return { x: consecutiveX(raw), title };
}

type TimeCapacitySegment = {
  rows?: (number | null)[];
  key: string;
  phase: string;
  x: (number | null)[];
  cycle: (number | null)[];
  sourceCycle: (number | null)[];
  displayOnlyCycle: boolean[];
  sources: TimeCapacitySourcePoint[];
  voltage: (number | null)[];
  voltageByChannel: Partial<Record<VoltageChannel, (number | null)[]>>;
  current: (number | null)[];
  /** Display-only CV interval-average current, row-aligned with `current` (Spec 131 Part A). */
  derivedCurrent: (number | null)[];
};

function traceVoltageValues(
  trace: TimeCapacityTrace,
  channel: VoltageChannel,
  fallbackChannel: VoltageChannel,
): (number | null)[] {
  const values = trace.voltage_v_by_channel?.[channel];
  if (Array.isArray(values)) return values;
  return channel === fallbackChannel ? trace.voltage_v : [];
}

function timeCapacitySegments(
  trace: TimeCapacityTrace,
  spec: AnalysisSpec,
  xOverride?: number[],
  includeExportColumns = true,
): TimeCapacitySegment[] {
  const cfg = timeCapacityConfig(spec);
  const selectedChannels = cfg.voltage_channels;
  const voltageValues = new Map(
    selectedChannels.map((channel) => [
      channel,
      traceVoltageValues(trace, channel, cfg.voltage_channel),
    ] as const),
  );
  const x = xOverride ?? timeCapacityX(trace, spec).x;
  const trackShadeRows = Boolean(trace.shade_values) || shadeDrivers(spec).includes("cycle");
  const segments: TimeCapacitySegment[] = [];
  const displayBreaks = new Set(trace.display_break_before ?? []);
  const selectedCycleRuns = new Map<number, number>();
  if (cfg.x_axis === "time" && cfg.display_mode === "consecutive" && !timeCapacityUsesContinuousTime(cfg)) {
    // Specific-cycle selection can remove real intervals (e.g. 161, 263).
    // Preserve their elapsed-time coordinates, but do not draw an invented
    // connecting line. Build runs from the selection, never from sampled
    // cycle labels: an overview may legitimately decimate entire cycles.
    const selected = [...new Set(cfg.cycles ?? [])].sort((a, b) => a - b);
    let run = 0;
    selected.forEach((cycle, index) => {
      if (index > 0 && cycle !== selected[index - 1] + 1) run++;
      selectedCycleRuns.set(cycle, run);
    });
  }
  let current: TimeCapacitySegment | null = null;
  const consecutiveCapacity =
    cfg.display_mode === "consecutive" && cfg.x_axis !== "time";
  const capacityDisplayOnlySources = new Set<string>();
  if (cfg.x_axis !== "time" && trace.display_only_cycle?.some(Boolean)) {
    const boundsBySource = new Map<string, { min: number; max: number }>();
    trace.display_only_cycle.forEach((isDisplayOnly, index) => {
      if (!isDisplayOnly || !Number.isFinite(x[index])) return;
      const sourceKey = trace.source_hash?.[index]
        ?? (trace.source_index?.[index] == null ? "unknown" : String(trace.source_index[index]));
      const value = x[index]!;
      const bounds = boundsBySource.get(sourceKey);
      if (bounds) {
        bounds.min = Math.min(bounds.min, value);
        bounds.max = Math.max(bounds.max, value);
      } else {
        boundsBySource.set(sourceKey, { min: value, max: value });
      }
    });
    for (const [sourceKey, bounds] of boundsBySource) {
      if (bounds.max - bounds.min > 1e-9) capacityDisplayOnlySources.add(sourceKey);
    }
  }

  const flush = () => {
    if (current && current.x.length && (cfg.display_mode === "consecutive" || hasFinitePoint(current.x))) segments.push(current);
    current = null;
  };

  for (let index = 0; index < x.length; index += 1) {
    const displayOnlyCycle = trace.display_only_cycle?.[index] === true;
    const sourceKey = trace.source_hash?.[index]
      ?? (trace.source_index?.[index] == null ? "unknown" : String(trace.source_index[index]));
    if (displayOnlyCycle && cfg.x_axis !== "time" && !capacityDisplayOnlySources.has(sourceKey)) {
      flush();
      continue;
    }
    const sourcePhase = trace.phase[index] ?? (displayOnlyCycle ? "unverified" : "rest");
    const phase = cfg.display_mode === "consecutive" && !consecutiveCapacity
      ? "consecutive"
      : sourcePhase;
    if (
      (cfg.display_mode !== "consecutive" || (consecutiveCapacity && !displayOnlyCycle)) &&
      sourcePhase !== "charge" && sourcePhase !== "discharge"
    ) {
      flush();
      continue;
    }

    const key = displayOnlyCycle
      ? `display-only:${sourceKey}:${phase}`
      : cfg.display_mode === "consecutive"
        ? consecutiveCapacity
          ? `cycle:${trace.cycle[index] ?? "unknown"}:phase:${phase}`
          : "consecutive"
        : `${trace.cycle[index] ?? "unknown"}:${phase}`;
    if (!current || current.key !== key) {
      flush();
      current = {
        key,
        rows: trackShadeRows ? [] : undefined,
        phase,
        x: [],
        cycle: [],
        sourceCycle: [],
        displayOnlyCycle: [],
        sources: [],
        voltage: [],
        voltageByChannel: Object.fromEntries(
          selectedChannels.map((channel) => [channel, []]),
        ) as Partial<Record<VoltageChannel, (number | null)[]>>,
        current: [],
        derivedCurrent: [],
      };
    }
    const previousRun = selectedCycleRuns.get(current.cycle[current.cycle.length - 1] ?? NaN);
    const nextRun = selectedCycleRuns.get(trace.cycle[index] ?? NaN);
    const selectedIntervalOmitted = previousRun !== undefined && nextRun !== undefined && previousRun !== nextRun;
    if ((displayBreaks.has(index) || selectedIntervalOmitted) && current.x.length) {
      current.x.push(null);
      current.rows?.push(null);
      current.cycle.push(null);
      current.sourceCycle.push(null);
      current.displayOnlyCycle.push(false);
      if (includeExportColumns) current.sources.push(timeCapacitySourceAt(trace, index));
      current.voltage.push(null);
      for (const channel of selectedChannels) current.voltageByChannel[channel]?.push(null);
      current.current.push(null);
      current.derivedCurrent.push(null);
    }
    current.x.push(x[index]);
    current.rows?.push(index);
    current.cycle.push(trace.cycle[index] ?? null);
    current.sourceCycle.push(trace.source_cycle?.[index] ?? null);
    current.displayOnlyCycle.push(displayOnlyCycle);
    if (includeExportColumns) current.sources.push(timeCapacitySourceAt(trace, index));
    const firstChannel = selectedChannels[0];
    current.voltage.push(
      firstChannel ? voltageValues.get(firstChannel)?.[index] ?? null : null,
    );
    for (const channel of selectedChannels) {
      current.voltageByChannel[channel]?.push(voltageValues.get(channel)?.[index] ?? null);
    }
    current.current.push(trace.current_ma[index] ?? null);
    current.derivedCurrent.push(trace.derived_cv_current_ma?.[index] ?? null);
  }
  flush();
  return segments;
}

function currentAxisValues(
  segment: TimeCapacitySegment,
  trace: TimeCapacityTrace,
  quantity: TimeCapacityCurrentAxis,
  cfg: TimeCapacityConfig
): (number | null)[] {
  const area = cfg.electrode_area_cm2 ?? trace.electrode_area_cm2 ?? null;
  const nominal = trace.nominal_capacity_mah ?? null;
  return segment.current.map((value) => {
    if (value === null || !Number.isFinite(value)) return null;
    if (quantity === "current_density") return area && area > 0 ? value / area : null;
    if (quantity === "c_rate") return nominal && nominal > 0 ? value / nominal : null;
    if (quantity === "current_ma") return value;
    return null;
  });
}

function hasFinitePoint(values: (number | null)[]): boolean {
  return values.some((value) => value !== null && Number.isFinite(value));
}

function overlapEmptyMessage(result: TimeCapacityResult | undefined, spec: AnalysisSpec, cfg: TimeCapacityConfig) {
  if (cfg.view !== "voltage_current" || cfg.display_mode === "consecutive") return null;
  const visible = result?.cell_traces.filter(trace => trace.cycle.length && !timeCapacityTraceIsHidden(trace, spec));
  if (!visible?.length) return null;
  if (!visible.some(trace => trace.phase.some(phase => phase === "charge" || phase === "discharge"))) {
    return "No charge or discharge phase was identified. Choose Continuous time to see the recorded voltage.";
  }
  return cfg.display_mode === "overlap_mirror"
    ? "No charge or paired discharge can be plotted on this axis. Try Reset each half-cycle for an unpaired discharge."
    : "No measured half-cycle can be plotted on this axis. Choose Continuous time to see the recorded voltage.";
}

/** Primary CellXplorer visibility targets for the current Time/capacity plot. */
export function timeCapacitySeriesVisibilityCandidates(
  result: TimeCapacityResult,
  spec: AnalysisSpec,
): { key: string; label: string }[] {
  const cfg = timeCapacityConfig(spec);
  return timeCapacitySeriesVisibilityCandidatesForConfig(result, spec, cfg);
}

function hasRightCurrentValues(result: TimeCapacityResult | undefined, spec: AnalysisSpec): boolean {
  if (!result) return false;
  const cfg = timeCapacityConfig(spec);
  if (!cfg.stacked || !cfg.current_right || cfg.current_right === "none") return false;
  return result.cell_traces.some((trace) => {
    if (timeCapacityTraceIsHidden(trace, spec)) return false;
    const area = cfg.electrode_area_cm2 ?? trace.electrode_area_cm2 ?? null;
    const nominal = trace.nominal_capacity_mah ?? null;
    const hasValue = (index: number) => {
      const value = trace.current_ma[index] ?? trace.derived_cv_current_ma?.[index] ?? null;
      return value !== null && Number.isFinite(value);
    };
    return trace.cycle.some((_, index) => {
      if (!hasValue(index)) return false;
      if (
        cfg.display_mode !== "consecutive" &&
        trace.phase[index] !== "charge" &&
        trace.phase[index] !== "discharge"
      ) {
        return false;
      }
      if (cfg.current_right === "current_density") return Boolean(area && area > 0);
      if (cfg.current_right === "c_rate") return Boolean(nominal && nominal > 0);
      return true;
    });
  });
}

export function timeCapacityTracesForResult(
  result: TimeCapacityResult,
  spec: AnalysisSpec,
  interactiveWebGl = false,
  preserveAnalysisSampleVisibility = false,
  includeExportColumns = true,
  dataOnly = false,
): Plotly.Data[] {
  const style = currentPlotStyle(spec, "time_capacity");
  const cfg = timeCapacityConfig(spec);
  const selectedVoltageChannels = cfg.voltage_channels;
  const shades = timeCapacityShadeRenderer(style, result.cell_traces, includeExportColumns, dataOnly);
  const legendShown = new Set<string>();
  const descriptors = timeCapacitySeriesDescriptors(result.cell_traces, cfg.view === "voltage_current" ? selectedVoltageChannels : [], cfg);
  const legendRanks = seriesLegendRanks(descriptors, style.series_order);
  const multipleVoltageChannels =
    cfg.view === "voltage_current" && selectedVoltageChannels.length > 1;
  const traceType = interactiveWebGl ? "scattergl" : "scatter";
  // Slots come from the whole result, so a hidden or undrawn sample keeps its place and the live
  // plot, the editor preview, thumbnails and exports agree whatever they were asked to skip.
  const slots = sampleSlotsForResult(spec, result.cell_traces);
  const baseForPhase = new Map<string | null, SeriesBaseFor>();
  const baseFor = (descriptor: SeriesDescriptor, phase: string | null = null) => {
    let resolve = baseForPhase.get(phase);
    if (!resolve) {
      resolve = timeCapacityBaseFor(style, slots, { multipleChannels: multipleVoltageChannels, phase });
      baseForPhase.set(phase, resolve);
    }
    return resolve(descriptor);
  };
  const resolveTrace = (descriptor: SeriesDescriptor, phase: string | null = null) =>
    resolveSeriesStyle(baseFor(descriptor, phase), descriptor, style.series_rules, style.series_overrides);

  if (cfg.view === "dqdv" || cfg.view === "dvdq") {
    for (const trace of result.cell_traces) {
      const analysisSampleHidden = timeCapacityTraceIsHidden(trace, spec);
      if (analysisSampleHidden && !preserveAnalysisSampleVisibility) continue;
      const seriesKey = trace.group_id ? `g${trace.group_id}` : `c${trace.cell_id}`;
      if (isSeriesHidden(spec, timeCapacityVisibilityKey(seriesKey))) continue;
      const analysisSample = {
        cell_id: trace.cell_id,
        group_id: trace.group_id,
        excluded: trace.excluded,
      };
      const baseName = trace.group_name ? `${trace.label} (${trace.group_name})` : trace.label;
      const descriptor = timeCapacitySeriesDescriptor(trace);
      const resolvedByPhase = new Map<string | null, ReturnType<typeof resolveTrace>>();
      const displayBreaks = new Set(trace.display_break_before ?? []);
      let start = 0;
      while (start < trace.derivative_x.length) {
        const cycle = trace.cycle[start];
        const phase = trace.phase[start];
        let end = start + 1;
        while (end < trace.derivative_x.length && trace.cycle[end] === cycle && trace.phase[end] === phase && !displayBreaks.has(end)) end += 1;
        const x = trace.derivative_x.slice(start, end);
        const y = trace.derivative_y.slice(start, end);
        if (hasFinitePoint(x) && hasFinitePoint(y)) {
          const cycles = trace.cycle.slice(start, end);
          const sourceCycle = includeExportColumns ? trace.source_cycle?.slice(start, end) : undefined;
          const sourcePosition = includeExportColumns ? trace.source_position?.slice(start, end) : undefined;
          const sourceFilename = includeExportColumns ? trace.source_filename?.slice(start, end) : undefined;
          const sourceHash = includeExportColumns ? trace.source_hash?.slice(start, end) : undefined;
          let resolved = resolvedByPhase.get(phase);
          if (!resolved) {
            resolved = resolveTrace(descriptor, phase);
            resolvedByPhase.set(phase, resolved);
          }
          if (resolved.hidden) {
            start = end;
            continue;
          }
          const showlegend = !legendShown.has(seriesKey);
          legendShown.add(seriesKey);
          shades.add({
            x,
            y,
            name: resolved.name,
            legendgroup: seriesKey,
            showlegend: showlegend && resolved.showInLegend,
            legendrank: legendRanks.get(seriesKey),
            opacity: resolved.opacity,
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
            mode: seriesPlotlyMode(resolved),
            type: traceType,
            connectgaps: false,
            cellxplorer_analysis_sample: analysisSample,
            meta: `${phase}, cycle ${cycle ?? "?"}`,
            cellxplorer_export_columns: includeExportColumns ? sourceExportColumns(
              baseName,
              cycles,
              sourceCycle,
              sourcePosition,
              sourceFilename,
              sourceHash,
            ) : undefined,
            hovertemplate:
              `<b>${compactHoverName(resolved.name)}</b><br>` +
              "value %{y:.5g}<br>x %{x:.5g}<br>%{meta}<extra></extra>",
          } as Plotly.Data, trace, seriesKey, start);
        }
        start = end;
      }
    }
    return shades.finish();
  }

  for (const trace of result.cell_traces) {
    const analysisSampleHidden = timeCapacityTraceIsHidden(trace, spec);
    if (analysisSampleHidden && !preserveAnalysisSampleVisibility) continue;
    if (cfg.view === "charge_balance") {
      const lines: BalanceLines = {};
      for (const descriptor of chargeBalanceSeriesDescriptors(trace, cfg)) {
        if (isSeriesHidden(spec, descriptor.visibilityKey!)) continue;
        const resolved = resolveTrace(descriptor);
        if (!resolved.hidden) lines[descriptor.balanceRole!] = { key: descriptor.key, style: resolved, rank: legendRanks.get(descriptor.key) };
      }
      for (const line of chargeBalanceTraces(trace, cfg.balance ?? {}, lines, legendShown, interactiveWebGl, includeExportColumns, cfg.stacked)) {
        shades.add(line, trace, String(line.legendgroup), line.cellxplorer_row_start);
      }
      continue;
    }
    const seriesKey = trace.group_id ? `g${trace.group_id}` : `c${trace.cell_id}`;
    if (!multipleVoltageChannels && isSeriesHidden(spec, timeCapacityVisibilityKey(seriesKey))) {
      continue;
    }
    const analysisSample = {
      cell_id: trace.cell_id,
      group_id: trace.group_id,
      excluded: trace.excluded,
    };
    const descriptor = timeCapacitySeriesDescriptor(trace);
    const resolved = resolveTrace(descriptor);
    if (resolved.hidden) continue;
    const name = resolved.name;
    const currentStyles = timeCapacityCurrentSeriesDescriptors(trace, cfg, name).flatMap((current) => {
      if (isSeriesHidden(spec, current.visibilityKey!)) return [];
      const currentStyle = resolveTrace(current);
      return currentStyle.hidden ? [] : [{ descriptor: current, resolved: currentStyle }];
    });
    const fullX = timeCapacityX(trace, spec).x;
    const channelStyles = selectedVoltageChannels.map((channel) => {
      const channelKey = `${seriesKey}|${channel}`;
      const channelDescriptor = multipleVoltageChannels
        ? timeCapacityVoltageSeriesDescriptor(trace, channel)
        : timeCapacitySeriesDescriptor(trace, channel);
      const channelResolved = resolveTrace(channelDescriptor);
      return {
        channel,
        channelLabel: voltageChannelLabel(channel, result.voltage_channels),
        channelKey,
        channelResolved,
        legendKey: multipleVoltageChannels ? channelKey : seriesKey,
        visibilityKey: multipleVoltageChannels
          ? timeCapacityVoltageVisibilityKey(seriesKey, channel)
          : timeCapacityVisibilityKey(seriesKey),
      };
    });
    const visibleVoltageChannels = new Set(
      timeCapacityVisibleVoltageChannels(
        spec,
        seriesKey,
        selectedVoltageChannels,
        multipleVoltageChannels,
      ),
    );
    for (const segment of timeCapacitySegments(trace, spec, fullX, includeExportColumns)) {
      const visibleChannelStyles = channelStyles.filter(
        (channelStyle) =>
          visibleVoltageChannels.has(channelStyle.channel) &&
          hasFinitePoint(segment.voltageByChannel[channelStyle.channel] ?? []),
      );
      if (!visibleChannelStyles.length && !currentStyles.length) continue;
      const segmentCustomdata = segment.x.map((_, index) => [
        segment.displayOnlyCycle[index]
          ? "curve only (not a counted cycle)"
          : segment.cycle[index] ?? "unknown",
        segment.sourceCycle[index] ?? "",
      ]);
      for (const channelStyle of visibleChannelStyles) {
        const voltage = segment.voltageByChannel[channelStyle.channel] ?? [];
        const { channelLabel, channelKey, channelResolved, legendKey } = channelStyle;
        if (channelResolved.hidden) continue;
        const channelName = channelResolved.name;
        const shadeConfig = cycleShadingSupported(cfg.view, cfg.x_axis)
          ? resolvedCycleShading(style.cycle_shading, seriesKey) : undefined;
        // Capacity segments have one canonical cycle. Ignore null gap rows and
        // leave display-only/unknown-cycle curves in their original color.
        const shadeCycle = segment.displayOnlyCycle.some(Boolean)
          ? null : segment.cycle.find((cycle) => cycle != null && Number.isFinite(cycle) && cycle >= 1);
        const voltageColor = style.series_overrides?.[legendKey]?.shades?.enabled
          ? channelResolved.color : cycleShadedColor(channelResolved.color, shadeCycle, shadeConfig);
        const showlegend = !legendShown.has(legendKey) && channelResolved.showInLegend;
        legendShown.add(legendKey);
        shades.add({
          x: segment.x,
          y: voltage,
          name: channelName,
          cellxplorer_series: legendKey,
          legendgroup: seriesKey,
          showlegend,
          legendrank: legendRanks.get(legendKey),
          opacity: channelResolved.opacity,
          line: {
            color: voltageColor,
            width: channelResolved.lineWidth,
            dash: channelResolved.lineDash,
            shape: channelResolved.lineShape,
          },
          marker: {
            color: voltageColor,
            size: channelResolved.markerSize,
            symbol: seriesPlotlySymbol(channelResolved),
          },
          mode: seriesPlotlyMode(channelResolved),
          type: traceType,
          connectgaps: false,
          cellxplorer_cycle_shading: shadeConfig?.enabled && shadeCycle != null ? shadeConfig : undefined,
          cellxplorer_analysis_sample: analysisSample,
          customdata: segmentCustomdata,
          cellxplorer_export_columns: includeExportColumns ? sourceExportColumnsFromPoints(
            channelName,
            segment.cycle,
            segment.sourceCycle,
            segment.sources,
          ) : undefined,
          meta: channelLabel.replace(/\s*\(V\)$/, ""),
          cellxplorer_export_axis_labels: {
            y: style.y_title ?? channelLabel,
          },
          hovertemplate:
            `<b>${compactHoverName(channelName)}</b><br>` +
            `${plotlySafeText(channelLabel.replace(/\s*\(V\)$/, ""))}: %{y:.4f} V<br>` +
            "time: %{x:.4f}<br>cycle %{customdata[0]} · source label %{customdata[1]}<extra></extra>",
        } as Plotly.Data, trace, legendKey, segment.rows ?? 0);
      }
      for (const { descriptor: current, resolved: appearance } of currentStyles) {
        const quantity = current.measure as CurrentQuantity;
        const area = cfg.electrode_area_cm2 ?? trace.electrode_area_cm2 ?? null;
        const derived = segment.derivedCurrent.map((value) =>
          convertDerivedCvCurrent(value, quantity, area, trace.nominal_capacity_mah ?? null));
        if (hasFinitePoint(derived)) {
          // Spec 131 Part A: the CV interval average is its own series, named by its origin
          // (legend and hover). Review round 2 (L7): it is drawn with the sample's resolved
          // current appearance (dash, width, markers), exactly like the recorded current.
          const derivedKey = `${current.key}|derived_cv`;
          const showDerivedLegend = !legendShown.has(derivedKey) && appearance.showInLegend;
          legendShown.add(derivedKey);
          const derivedName = `${appearance.name} · ${DERIVED_CV_CURRENT_LABEL}`;
          shades.add({
            x: segment.x,
            y: derived,
            name: derivedName,
            cellxplorer_series: derivedKey,
            xaxis: "x2",
            yaxis: current.axis,
            legendgroup: current.key,
            legendrank: legendRanks.get(current.key),
            line: { color: appearance.color, width: appearance.lineWidth, dash: appearance.lineDash, shape: appearance.lineShape },
            marker: { color: appearance.color, size: appearance.markerSize, symbol: seriesPlotlySymbol(appearance) },
            mode: seriesPlotlyMode(appearance),
            type: traceType,
            connectgaps: false,
            cellxplorer_analysis_sample: analysisSample,
            cellxplorer_export_axis_labels: { y: derivedCvCurrentLabel(quantity) },
            showlegend: showDerivedLegend,
            opacity: appearance.opacity,
            meta: `cycle ${segment.cycle.find((cycle) => cycle !== null) ?? "?"}`,
            hovertemplate:
              `<b>${compactHoverName(appearance.name)}</b><br>` +
              `${plotlySafeText(DERIVED_CV_CURRENT_LABEL)}: %{y:.4f} ${plotlySafeText(derivedCvCurrentUnit(quantity))}<br>` +
              "time: %{x:.4f}<br>%{meta}<extra></extra>",
          } as Plotly.Data, trace, current.key, segment.rows ?? 0);
        }
        const values = currentAxisValues(segment, trace, quantity, cfg);
        if (!hasFinitePoint(values)) continue;
        const showlegend = !legendShown.has(current.key) && appearance.showInLegend;
        legendShown.add(current.key);
        shades.add({
          x: segment.x,
          y: values,
          name: appearance.name,
          xaxis: "x2",
          yaxis: current.axis,
          legendgroup: current.key,
          legendrank: legendRanks.get(current.key),
          line: { color: appearance.color, width: appearance.lineWidth, dash: appearance.lineDash, shape: appearance.lineShape },
          marker: { color: appearance.color, size: appearance.markerSize, symbol: seriesPlotlySymbol(appearance) },
          mode: seriesPlotlyMode(appearance),
          type: traceType,
          connectgaps: false,
          cellxplorer_analysis_sample: analysisSample,
          cellxplorer_export_axis_labels: { y: currentAxisLabel(quantity) },
          showlegend,
          opacity: appearance.opacity,
          meta: `cycle ${segment.cycle.find((cycle) => cycle !== null) ?? "?"}`,
          hovertemplate:
            `<b>${compactHoverName(appearance.name)}</b><br>` +
            `${plotlySafeText(currentAxisLabel(quantity))}: %{y:.4f}<br>` +
            "time: %{x:.4f}<br>%{meta}<extra></extra>",
        } as Plotly.Data, trace, current.key, segment.rows ?? 0);
      }
    }
  }
  return shades.finish();
}

type TimeCapacityAnalysisSampleReference = Pick<
  TimeCapacityTrace,
  "cell_id" | "group_id" | "excluded"
>;

function timeCapacityTraceVisibleForSpec(trace: Plotly.Data, spec: AnalysisSpec): boolean {
  const sample = (trace as Plotly.Data & {
    cellxplorer_analysis_sample?: TimeCapacityAnalysisSampleReference;
  }).cellxplorer_analysis_sample;
  return sample ? !timeCapacityTraceIsHidden(sample, spec) : true;
}

function textSignature(text: string): string {
  let hash = 5381;
  for (let index = 0; index < text.length; index += 1) hash = ((hash * 33) ^ text.charCodeAt(index)) >>> 0;
  return hash.toString(36);
}

export function timeCapacityLayout(
  result: TimeCapacityResult | undefined, spec: AnalysisSpec, traces: Plotly.Data[] = [],
): Partial<Plotly.Layout> {
  return withSeriesShadeKeys(timeCapacityAxesLayout(result, spec, traces), traces);
}

function timeCapacityAxesLayout(
  result: TimeCapacityResult | undefined,
  spec: AnalysisSpec,
  traces: Plotly.Data[] = []
): Partial<Plotly.Layout> {
  const style = currentPlotStyle(spec, "time_capacity");
  const cfg = timeCapacityConfig(spec);
  const visibleKeys = result ? timeCapacitySeriesVisibilityCandidates(result, spec).filter((candidate) => !isSeriesHidden(spec, candidate.key)).map((candidate) => candidate.key) : [];
  const limitationContext = { cellIds: (result?.cell_traces ?? []).filter((s) => {
    const key = timeCapacityVisibilityKey(s.group_id ? `g${s.group_id}` : `c${s.cell_id}`);
    return !timeCapacityTraceIsHidden(s, spec) && visibleKeys.some((visible) => visible === key || visible.startsWith(key + "|"));
  }).map((s) => s.cell_id), cycleBased: cfg.x_axis !== "time" || cfg.view !== "voltage_current" };
  const balance = cfg.view === "charge_balance";
  const voltageOverlay = balance && cfg.balance?.show_voltage;
  const xTitle = balance || result?.cell_traces[0] ? timeCapacityXAxisTitle(cfg) : "Time (min)";
  const leftCurrentQuantity = balance ? "current_ma" : cfg.current_left ?? "current_ma";
  const leftCurrentLabel = currentAxisLabel(leftCurrentQuantity);
  const rightCurrentLabel = currentAxisLabel(cfg.current_right ?? "none");
  const hasRightCurrent = !balance && (traces.length
    ? traces.some((trace) => (trace as Partial<Plotly.ScatterData>).yaxis === "y3")
    : hasRightCurrentValues(result, spec));
  const rightAxisVisible = hasRightCurrent || voltageOverlay;
  const lm = legendMargins(style, spec.presentation.legend);
  const leftGap = axisGapDelta(style.y_axis);
  const bottomGap = axisGapDelta(style.x_axis);
  const rightGap = rightAxisVisible ? axisGapDelta(style.y2_axis) : 0;
  const rightMargin = Math.max(
    (rightAxisVisible ? 84 : 28) + rightGap,
    lm.r ? lm.r + 24 : 0
  );
  const baseAxis = (axis: PlotStyle["x_axis"]) => ({
    showgrid: style.show_grid,
    gridcolor: "#e9ecef",
    zeroline: style.show_zero_line,
    showline: style.show_frame,
    mirror: style.show_frame,
    linecolor: style.frame_color,
    linewidth: style.frame_width,
    ...tickLayout(style, axis),
  });
  const titleFont = { size: style.axis_title_size };
  const xRange = numericTraceExtent(traces, "x", ["x", "x2"]);
  const xAxisOptions = {
    preserveManualRange: cfg.view === "voltage_current" && cfg.x_axis === "time" &&
      cfg.display_mode === "consecutive" && !timeCapacityUsesContinuousTime(cfg),
  };
  const yRange = numericTraceExtent(traces, "y", ["y"]);
  const domain = style.x_axis.mode === "manual" ? style.x_axis : undefined;
  const y2Range = numericTraceExtent(traces, "y", ["y2"], domain);
  const rightAxis = { ...style.y2_axis, type: "linear" as const, mode: "auto" as const,
    min: null, max: null, tick_mode: "auto" as const };
  if (cfg.view !== "voltage_current" && !(balance && cfg.stacked)) {
    const specific = cfg.derivative_specific;
    const xTitle = balance ? timeCapacityXAxisTitle(cfg) : cfg.view === "dqdv" ? "Voltage (V)" : specific ? "Specific capacity (mAh/g)" : "Capacity (mAh)";
    const yTitle = balance ? balanceAxisTitle(cfg.balance) :
      cfg.view === "dqdv"
        ? specific ? "dQ/dV (mAh/g/V)" : "dQ/dV (mAh/V)"
        : specific ? "dV/dQ (V/(mAh/g))" : "dV/dQ (V/mAh)";
    return withMprReadNotice(withReferenceLines({
      height: 560,
      hovermode: "closest",
      // Search the whole plot in the cross-axis direction. The old 20 px
      // radius made hover disappear whenever the pointer was between lines or
      // below the lowest series, even though the x position was meaningful.
      hoverdistance: -1,
      hoverlabel: hoverLabelLayout(style),
      margin: {
        l: 78 + lm.l + leftGap,
        r: Math.max(voltageOverlay ? 76 + axisGapDelta(style.y2_axis) : 28, lm.r ? lm.r + 24 : 0),
        t: 20 + lm.t,
        b: 58 + lm.b + bottomGap,
      },
      paper_bgcolor: style.paper_bgcolor,
      plot_bgcolor: style.plot_bgcolor,
      font: { size: style.tick_font_size },
      showlegend: spec.presentation.legend,
      legend: { ...legendLayout(style), font: { size: style.legend_font_size } },
      xaxis: {
        ...baseAxis(style.x_axis),
        title: { text: style.x_title ?? xTitle, font: titleFont, standoff: style.x_axis.title_standoff },
        ...axisLayout(style.x_axis, xRange, xAxisOptions),
      },
      yaxis: {
        ...baseAxis(style.y_axis),
        title: { text: style.y_title ?? yTitle, font: titleFont, standoff: style.y_axis.title_standoff },
        ...axisLayout(style.y_axis, yRange),
      },
      ...(voltageOverlay ? { yaxis2: {
        ...baseAxis(style.y2_axis), overlaying: "y" as const, side: "right" as const, showgrid: false,
        title: { text: style.y2_title ?? "Voltage (V)", font: titleFont, standoff: style.y2_axis.title_standoff },
        ...axisLayout(style.y2_axis, y2Range),
      }} : {}),
    }, style, [
      referenceAxis("x", `time_capacity:${cfg.view}:x:${balance ? xTitle : specific ? "specific" : "absolute"}`, referenceUnits(xTitle), xTitle),
      referenceAxis("y", `time_capacity:${cfg.view}:y:${balance ? cfg.balance?.unit ?? "mah" : specific ? "specific" : "absolute"}`, referenceUnits(yTitle), yTitle),
      ...(voltageOverlay ? [referenceAxis("y2", "time_capacity:charge_balance:voltage", "V", "Voltage (V)")] : []),
    ]), result?.badges, limitationContext);
  }
  return withMprReadNotice(withCycleShadingKey(withReferenceLines({
    height: cfg.stacked ? 620 : 560,
    hovermode: "closest",
    // Keep one compact nearest-point label while allowing the pointer to
    // land anywhere in the plot, including the lower half away from a line.
    hoverdistance: -1,
    margin: {
      l: 70 + lm.l + leftGap,
      r: rightMargin,
      t: 20 + lm.t,
      b: 58 + lm.b + bottomGap,
    },
    paper_bgcolor: style.paper_bgcolor,
    plot_bgcolor: style.plot_bgcolor,
    font: { size: style.tick_font_size },
    hoverlabel: hoverLabelLayout(style),
    // uirevision together with `matches` axes is a documented plotly.js
    // infinite-relayout trap — stacked refinement restores its accepted
    // viewport explicitly below. In flat mode, key the revision to the
    // x-axis semantics so changing the x quantity/unit/display resets the
    // view instead of keeping stale ranges.
    ...(cfg.stacked
      ? {}
      : {
          // A refreshed/cached result must not reset a user's local zoom.
          // X semantics or an explicit cycle-navigation commit do start a new
          // automatic viewport.
          uirevision: `${cfg.x_axis}|${cfg.time_unit}|${cfg.display_mode}|${cfg.time_reference ?? "selected_range"}|${cfg.cycle_start ?? ""}|${
            cfg.cycle_end ?? ""
          }|${(cfg.cycles ?? []).join(",")}`,
        }),
    showlegend: spec.presentation.legend,
    legend: { ...legendLayout(style), font: { size: style.legend_font_size } },
    xaxis: {
      ...baseAxis(style.x_axis),
      title: {
        text: cfg.stacked ? "" : style.x_title ?? xTitle,
        font: titleFont,
        standoff: style.x_axis.title_standoff,
      },
      domain: [0, 1],
      anchor: "y",
      showticklabels: !cfg.stacked,
      ticks: cfg.stacked ? "" : tickLayout(style, style.x_axis).ticks,
      // same vertical grid as the bottom subplot so the gridlines run
      // contiguously through both (they align because the axes match)
      showgrid: style.show_grid,
      zeroline: cfg.stacked ? false : style.show_zero_line,
      // in stacked mode all per-axis frame lines are OFF; one rect shape
      // draws a single contiguous border around both subplots instead
      // (per-axis mirrors drew a spurious line at the subplot boundary
      // and left the top edge open)
      showline: cfg.stacked ? false : style.show_frame,
      mirror: cfg.stacked ? false : style.show_frame,
      ...(cfg.stacked ? { matches: "x2" as const } : {}),
      ...(cfg.stacked ? {} : axisLayout(style.x_axis, xRange, xAxisOptions)),
    },
    yaxis: {
      ...baseAxis(style.y_axis),
      title: {
        // Keep the shared voltage axis compact when several independent
        // voltage channels are selected. Channel identity remains visible in
        // the legend, hover card, and export labels.
        text: plotlySafeText(style.y_title ?? (balance ? balanceAxisTitle(cfg.balance) : "Voltage (V)")),
        font: titleFont,
        standoff: style.y_axis.title_standoff,
      },
      domain: cfg.stacked ? [0.39, 1] : [0, 1],
      ...(cfg.stacked ? { showline: false, mirror: false } : {}),
      ...axisLayout(style.y_axis, yRange),
    },
    ...(cfg.stacked
      ? {
          xaxis2: {
            ...baseAxis(style.x_axis),
            title: {
              text: style.x_title ?? xTitle,
              font: titleFont,
              standoff: style.x_axis.title_standoff,
            },
            domain: [0, 1],
            anchor: "y2",
            showline: false,
            mirror: false,
            ...axisLayout(style.x_axis, xRange, xAxisOptions),
          },
          yaxis2: {
            ...baseAxis(style.y2_axis),
            title: {
              text: style.y2_title ?? leftCurrentLabel,
              font: titleFont,
              standoff: style.y2_axis.title_standoff,
            },
            domain: [0, 0.39],
            anchor: "x2",
            showline: false,
            mirror: false,
            ...currentAxisLayout(style.y2_axis, y2Range),
          },
          ...(voltageOverlay ? {
            yaxis3: {
              ...baseAxis(style.y2_axis), overlaying: "y" as const, anchor: "x", side: "right" as const,
              title: { text: "Voltage (V)", font: titleFont, standoff: style.y2_axis.title_standoff },
              showgrid: false, showline: false, mirror: false, zeroline: false, autorange: true,
            },
          } : {}),
          ...(hasRightCurrent
            ? {
                yaxis3: {
                  ...baseAxis(rightAxis),
                  title: {
                    text: rightCurrentLabel,
                    font: titleFont,
                    standoff: style.y2_axis.title_standoff,
                  },
                  overlaying: "y2" as const,
                  side: "right" as const,
                  anchor: "x2",
                  showgrid: false,
                  showline: false,
                  mirror: false,
                  ...currentAxisLayout(rightAxis, numericTraceExtent(traces, "y", ["y3"], domain)),
                },
              }
            : {}),
          ...(style.show_frame
            ? {
                shapes: [
                  {
                    type: "rect" as const,
                    xref: "paper" as const,
                    yref: "paper" as const,
                    x0: 0,
                    x1: 1,
                    y0: 0,
                    y1: 1,
                    line: { color: style.frame_color, width: style.frame_width },
                    fillcolor: "rgba(0,0,0,0)",
                    layer: "above" as const,
                  },
                ],
              }
            : {}),
        }
      : {}),
  }, style, [
    referenceAxis("x", balance ? `time_capacity:charge_balance:x:${xTitle}` : `time_capacity:${cfg.x_axis}:${cfg.display_mode}:${cfg.x_axis === "time" ? cfg.time_reference ?? "selected_range" : "capacity"}`, cfg.x_axis === "time" ? cfg.time_unit : referenceUnits(xTitle), xTitle),
    balance
      ? referenceAxis("y", `time_capacity:charge_balance:y:${cfg.balance?.unit ?? "mah"}`, referenceUnits(balanceAxisTitle(cfg.balance)), balanceAxisTitle(cfg.balance))
      : referenceAxis("y", `time_capacity:voltage:${[...cfg.voltage_channels].sort().join(",")}`, "V", `Voltage (${voltageChannelSelectionLabel(cfg.voltage_channels, result?.voltage_channels)}) (V)`),
    ...(cfg.stacked ? [referenceAxis("y2", `time_capacity:left:${leftCurrentQuantity}`, referenceUnits(leftCurrentLabel), leftCurrentLabel)] : []),
    ...(voltageOverlay ? [referenceAxis("y3", "time_capacity:charge_balance:voltage", "V", "Voltage (V)")] : []),
    ...(hasRightCurrent ? [referenceAxis(cfg.stacked ? "y3" : "y2", `time_capacity:right:${cfg.current_right}`, referenceUnits(rightCurrentLabel), rightCurrentLabel)] : []),
  ]), traces), result?.badges, limitationContext);
}

function TimeCapacityVoltageChannelSelector({
  options,
  value,
  voltageChannels,
  onChange,
}: {
  options: { value: VoltageChannel; label: string }[];
  value: VoltageChannel[];
  voltageChannels?: TimeCapacityResult["voltage_channels"];
  effectiveLimit?: number;
  onChange: (value: VoltageChannel[]) => void;
}) {
  const combobox = useCombobox({
    onDropdownClose: () => combobox.resetSelectedOption(),
  });
  const allSelected = options.length > 0 && options.every((option) => value.includes(option.value));
  const resetChannel = options.some((option) => option.value === "voltage")
    ? "voltage"
    : options[0]?.value ?? "voltage";
  const toggleChannel = (channel: VoltageChannel) => {
    const next = value.includes(channel)
      ? value.filter((selected) => selected !== channel)
      : [...value, channel];
    onChange(ensureVoltageChannelSelection(next));
  };

  return (
    <Combobox
      store={combobox}
      withinPortal
      onOptionSubmit={(channel) => toggleChannel(channel as VoltageChannel)}
    >
      <Combobox.Target targetType="button" withExpandedAttribute>
        <InputBase
          component="button"
          type="button"
          label="Voltage quantities"
          pointer
          rightSection={<Combobox.Chevron />}
          onClick={() => combobox.toggleDropdown()}
          style={{ minWidth: 0 }}
        >
          <Text size="sm" truncate title={voltageChannelSelectionSummary(value, voltageChannels)}>
            {voltageChannelSelectionSummary(value, voltageChannels)}
          </Text>
        </InputBase>
      </Combobox.Target>
      <Combobox.Dropdown>
        <Combobox.Header>
          <Group justify="space-between" gap="xs" wrap="nowrap">
            <Text size="xs" c="dimmed">
              {value.length} selected
            </Text>
            <Button
              size="compact-xs"
              variant="subtle"
              onClick={(event) => {
                event.stopPropagation();
                onChange(
                  ensureVoltageChannelSelection(
                    allSelected ? [resetChannel] : options.map((option) => option.value),
                    resetChannel,
                  ),
                );
              }}
            >
              {allSelected ? "Cell voltage only" : "Select all"}
            </Button>
          </Group>
        </Combobox.Header>
        <Combobox.Options>
          {options.map((option) => {
            const checked = value.includes(option.value);
            return (
              <Combobox.Option
                key={option.value}
                value={option.value}
                active={checked}
                aria-selected={checked}
              >
                <Group gap="xs" wrap="nowrap">
                  <Checkbox checked={checked} readOnly tabIndex={-1} size="xs" />
                  <Text size="sm" truncate title={option.label} style={{ minWidth: 0 }}>
                    {option.label}
                  </Text>
                </Group>
              </Combobox.Option>
            );
          })}
        </Combobox.Options>
      </Combobox.Dropdown>
    </Combobox>
  );
}


// Only the request and its matching refinement get the device budget.
function withDisplayLimit(spec: AnalysisSpec, limit?: number): AnalysisSpec {
  if (!limit || spec.computation.time_capacity?.max_points_per_cell === limit) return spec;
  return { ...spec, computation: { ...spec.computation,
    time_capacity: { ...timeCapacityConfig(spec), max_points_per_cell: limit } } };
}

function supportsAdaptiveDisplay(cfg: TimeCapacityConfig) {
  return cfg.x_axis === "time" && cfg.display_mode === "consecutive" &&
    !cfg.cycles.length && (cfg.view === "voltage_current" || cfg.view === "charge_balance");
}

export const TimeCapacitySettings = memo(function TimeCapacitySettings({
  spec,
  update,
  resetAxis,
  voltageChannels,
  effectiveLimit,
  selectedCells,
}: {
  spec: AnalysisSpec;
  update: (fn: (s: AnalysisSpec) => void) => void;
  resetAxis: (spec: AnalysisSpec, axis: "x_axis" | "y_axis") => void;
  /** Live per-selection availability from the current Time/Capacity result. */
  voltageChannels?: TimeCapacityResult["voltage_channels"];
  effectiveLimit?: number;
  selectedCells: SelectedCellCycleSummary[];
}) {
  const cfg = timeCapacityConfig(spec);
  const quality = useDisplayQuality(cfg.max_points_per_cell);
  // Only offer electrode potentials that actually have data for the current
  // selection — never a disabled/greyed entry that merely advertises a
  // feature no selected source has (spec 040.4). An ordinary two-electrode
  // selection therefore renders no extra option and this control does not
  // appear at all, matching pre-040.4 behavior exactly. The decision itself
  // is a pure, independently-tested function (voltageChannelPolicy.ts) —
  // see frontend/tests/voltageChannelPolicy.test.ts — rather than logic
  // that lives only in this component.
  const voltageChannelOptions = voltageChannelSelectorOptions(cfg.voltage_channels, voltageChannels);
  const showVoltageChannelSelector = shouldShowVoltageChannelSelector(voltageChannelOptions);
  const calibrateShades = shadeDrivers(spec).includes("estimated_soc_pct");
  const needsArea = cfg.current_left === "current_density" || cfg.current_right === "current_density";
  const updateTime = (fn: (cfg: TimeCapacityConfig) => void) =>
    update((s) => {
      const next = timeCapacityConfig(s);
      fn(next);
      changeTimeAxes(s, cfg, next);
      s.computation.time_capacity = next;
    });

  return (
    <Paper p="sm" withBorder>
      <Accordion multiple defaultValue={["axis", "cycles"]}>
        <Accordion.Item value="axis">
          <Accordion.Control>
            <Text fw={700} size="sm">
              Time / capacity
            </Text>
          </Accordion.Control>
          <Accordion.Panel>
            <Stack gap="xs">
              <Select
                label="Plot"
                data={[
                  { value: "voltage_current", label: "Voltage / current" },
                  { value: "charge_balance", label: "Charge balance / estimated SOC" },
                  { value: "dqdv", label: "Incremental capacity (dQ/dV)" },
                  { value: "dvdq", label: "Differential voltage (dV/dQ)" },
                ]}
                value={cfg.view}
                onChange={(value) =>
                  value &&
                  update((s) => {
                    const next = timeCapacityConfig(s);
                    next.view = value as TimeCapacityConfig["view"];
                    if (value === "charge_balance") {
                      if (!next.balance) {
                        next.balance = { unit: "mah" };
                        next.cycle_start = 1;
                        next.cycle_end = null;
                        next.cycles = [];
                      }
                      next.display_mode = "consecutive";
                      next.time_reference = "test_start";
                      next.voltage_channels = ["voltage"];
                      next.voltage_channel = "voltage";
                      if (next.x_axis !== "capacity_mah") next.x_axis = "time";
                    }
                    changeTimeAxes(s, cfg, next);
                    s.computation.time_capacity = next;
                    resetAxis(s, "x_axis");
                    resetAxis(s, "y_axis");
                  })
                }
              />
              {cfg.view === "charge_balance" ? (
                <>
                  <Select label="X axis" value={cfg.x_axis} allowDeselect={false}
                    data={[{ value: "time", label: "Test time" }, { value: "capacity_mah", label: "Charge throughput (mAh)" }]}
                    onChange={value => update(s => {
                      const next = timeCapacityConfig(s);
                      next.x_axis = value === "capacity_mah" ? "capacity_mah" : "time";
                      s.computation.time_capacity = next;
                      resetAxis(s, "x_axis");
                    })} />
                  {cfg.x_axis === "time" && <Select label="Time unit" value={cfg.time_unit} data={PLOT_TIME_UNITS}
                    allowDeselect={false} onChange={value => value && update(s => {
                      s.computation.time_capacity = { ...timeCapacityConfig(s), time_unit: value as TimeCapacityConfig["time_unit"] };
                      resetAxis(s, "x_axis");
                    })} />}
                  <ChargeBalanceControls cells={selectedCells} settings={cfg.balance ?? {}} showCalibration={calibrateShades} onChange={change => update(s => {
                    const next = timeCapacityConfig(s);
                    const previousUnit = next.balance?.unit ?? "mah";
                    next.balance = change(next.balance ?? {});
                    s.computation.time_capacity = next;
                    if (previousUnit !== (next.balance.unit ?? "mah")) resetAxis(s, "y_axis");
                  })} />
                  <Switch label="Show current below plot" checked={cfg.stacked}
                    onChange={({ currentTarget: { checked } }) => updateTime(next => { next.stacked = checked; })} />
                </>
              ) : cfg.view === "voltage_current" ? (
                <>
              {showVoltageChannelSelector && (
                <TimeCapacityVoltageChannelSelector
                  options={voltageChannelOptions}
                  value={cfg.voltage_channels}
                  voltageChannels={voltageChannels}
                  onChange={(value) =>
                    updateTime((next) => {
                      next.voltage_channels = value;
                      next.voltage_channel = value[0] ?? "voltage";
                    })
                  }
                />
              )}
              <Select
                label="X axis"
                data={[
                  { value: "time", label: "Time" },
                  { value: "capacity_mah", label: "Capacity (mAh)" },
                  { value: "capacity_mah_g", label: "Specific capacity (mAh/g)" },
                  { value: "capacity_mah_cm2", label: "Areal capacity (mAh/cm2)" },
                ]}
                value={cfg.x_axis}
                onChange={(value) =>
                  value &&
                  update((s) => {
                    const next = timeCapacityConfig(s);
                    next.x_axis = value as TimeCapacityConfig["x_axis"];
                    s.computation.time_capacity = next;
                    // manual x-range belongs to the previous x quantity's scale
                    resetAxis(s, "x_axis");
                  })
                }
              />
              {cfg.x_axis === "capacity_mah_cm2" && (
                <DebouncedNumberInput
                  label="Electrode area (cm2)"
                  description="Leave blank to use each cell's metadata area; set a value to override or supply a missing one."
                  min={0}
                  step={0.05}
                  value={cfg.electrode_area_cm2}
                  onCommit={(value) =>
                    updateTime(
                      (next) => void (next.electrode_area_cm2 = value && value > 0 ? value : null)
                    )
                  }
                />
              )}
              {cfg.x_axis === "time" && (
                <Select
                  label="Time unit"
                  data={PLOT_TIME_UNITS}
                  value={cfg.time_unit}
                  onChange={(value) =>
                  value &&
                  update((s) => {
                    const next = timeCapacityConfig(s);
                    next.time_unit = value as TimeCapacityConfig["time_unit"];
                      s.computation.time_capacity = next;
                      resetAxis(s, "x_axis");
                    })
                  }
                />
              )}
              <Select
                label="Display"
                data={[
                  ...(cfg.x_axis === "time" ? [
                    { value: "continuous_time", label: "Continuous" },
                    { value: "consecutive", label: "Cycle-aligned" },
                  ] : [{ value: "consecutive", label: "Consecutive" }]),
                  { value: "overlap_reset", label: "Overlap, reset each half-cycle" },
                  { value: "overlap_mirror", label: "Overlap, mirrored discharge" },
                ]}
                value={timeCapacityDisplayChoice(cfg)}
                description={cfg.display_mode === "overlap_mirror"
                  ? "Each discharge runs left from its paired charge endpoint and can pass zero. Use Reset to view an unpaired discharge."
                  : cfg.x_axis !== "time" || cfg.display_mode !== "consecutive" ? undefined
                  : timeCapacityUsesContinuousTime(cfg)
                    ? "Full test timeline. Use the x-axis range to choose a time window."
                    : "Each Cell starts the selected cycle range at zero. X-axis limits apply to each new range."}
                onChange={(value) =>
                  value &&
                  update((s) => {
                    const next = timeCapacityConfig(s);
                    s.computation.time_capacity = timeCapacityWithDisplayChoice(next, value);
                    resetAxis(s, "x_axis");
                  })
                }
              />
              <Switch
                label="Stack current below voltage"
                checked={cfg.stacked}
                onChange={({ currentTarget: { checked } }) => updateTime((next) => void (next.stacked = checked))}
              />
              {cfg.stacked && (
                <>
                  <Select
                    label="Left current axis"
                    data={CURRENT_AXIS_OPTIONS}
                    value={cfg.current_left}
                    onChange={(value) =>
                      value &&
                      updateTime(
                        (next) => void (next.current_left = value as TimeCapacityCurrentQuantity)
                      )
                    }
                  />
                  <Select
                    label="Right current axis"
                    data={CURRENT_RIGHT_AXIS_OPTIONS}
                    value={cfg.current_right}
                    onChange={(value) =>
                      value &&
                      updateTime((next) => void (next.current_right = value as TimeCapacityCurrentAxis))
                    }
                  />
                  {needsArea && cfg.x_axis !== "capacity_mah_cm2" && (
                    <DebouncedNumberInput
                      label="Electrode area (cm2)"
                      description="Leave blank to use each cell's metadata area."
                      min={0}
                      step={0.05}
                      value={cfg.electrode_area_cm2}
                      onCommit={(value) =>
                        updateTime((next) => void (next.electrode_area_cm2 = value && value > 0 ? value : null))
                      }
                    />
                  )}
                </>
              )}
                </>
              ) : (
                <>
                  <SegmentedControl
                    fullWidth
                    data={[
                      { value: "both", label: "Both" },
                      { value: "charge", label: "Charge" },
                      { value: "discharge", label: "Discharge" },
                    ]}
                    value={cfg.derivative_phase}
                    onChange={(value) =>
                      updateTime((next) =>
                        void (next.derivative_phase = value as TimeCapacityConfig["derivative_phase"])
                      )
                    }
                  />
                  <Switch
                    label="Normalize capacity by g"
                    checked={cfg.derivative_specific}
                    onChange={({ currentTarget: { checked } }) =>
                      updateTime((next) => void (next.derivative_specific = checked))
                    }
                  />
                  <Switch
                    label="Absolute discharge derivative"
                    checked={cfg.derivative_absolute_discharge}
                    onChange={({ currentTarget: { checked } }) =>
                      updateTime(
                        (next) => void (next.derivative_absolute_discharge = checked)
                      )
                    }
                  />
                  <DebouncedNumberInput
                    label="Smoothing window (points)"
                    min={1}
                    max={101}
                    step={2}
                    value={cfg.smoothing_window}
                    onCommit={(value) =>
                      updateTime((next) => {
                        const window = Math.max(1, Math.min(101, Math.round(value ?? 7)));
                        next.smoothing_window = window % 2 === 0 ? window + 1 : window;
                      })
                    }
                  />
                </>
              )}
              {calibrateShades && cfg.view !== "charge_balance" && <>
                <Text size="sm" fw={600}>SOC calibration for Shades</Text>
                <ChargeBalanceControls calibrationOnly cells={selectedCells} settings={cfg.balance ?? {}}
                  onChange={change => updateTime(next => { next.balance = change(next.balance ?? {}); })} />
              </>}
            </Stack>
          </Accordion.Panel>
        </Accordion.Item>
        <Accordion.Item value="cycles">
          <Accordion.Control>
            <Text fw={700} size="sm">
              Adaptive rendering
            </Text>
          </Accordion.Control>
          <Accordion.Panel>
            <Stack gap="xs">
              {supportsAdaptiveDisplay(cfg) && <Select
                label="Display quality on this device"
                value={quality}
                allowDeselect={false}
                data={[
                  { value: "auto", label: "Auto" },
                  { value: "performance", label: "Performance" },
                  { value: "quality", label: "Quality" },
                  { value: "custom", label: "Custom" },
                ]}
                onChange={value => value && setDisplayQuality(value as DisplayQuality)}
              />}
              {(!supportsAdaptiveDisplay(cfg) || quality === "custom") && <DebouncedNumberInput
                label="Maximum points per cell"
                min={100}
                max={120000}
                step={500}
                value={cfg.max_points_per_cell}
                onCommit={(value) =>
                  updateTime((next) => void (next.max_points_per_cell = value ?? 4000))
                }
              />}
              <Text size="xs" c="dimmed">
                {effectiveLimit ? `The overview shows up to ${effectiveLimit.toLocaleString()} points per cell. ` : ""}
                {supportsAdaptiveDisplay(cfg) && quality === "auto"
                  ? "Adapts on the next plot or cycle range using device speed and plot size. "
                  : "Large selections share a total point budget. "}
                Data exports are independent of this preview.
              </Text>
            </Stack>
          </Accordion.Panel>
        </Accordion.Item>
      </Accordion>
    </Paper>
  );
}, (previous, next) => {
  if (previous.update !== next.update || previous.resetAxis !== next.resetAxis ||
      previous.effectiveLimit !== next.effectiveLimit || previous.voltageChannels !== next.voltageChannels || previous.selectedCells !== next.selectedCells) return false;
  // This panel displays settings, not the independently mounted cycle range.
  // Its handlers always read the current spec through update's functional
  // callback, so skipping a range-only edit cannot capture an obsolete range.
  const settings = (spec: AnalysisSpec) => {
    const { cycle_start, cycle_end, cycles, ...rest } = timeCapacityConfig(spec);
    return rest;
  };
  return JSON.stringify(settings(previous.spec)) === JSON.stringify(settings(next.spec));
});


function TimeCapacityPlotCardView({
  analysisId,
  analysisTitle,
  plotName,
  plotKey,
  subtitle,
  spec,
  update,
  onReadyChange,
  onVoltageChannelsChange,
  onLimitChange,
  edited = false,
  onNewPlot,
  newPlotEnabled = false,
  onUpdatePlot,
  updatePlotEnabled = false,
  updatePlotLabel = "Update",
  active: activeProp = true,
  maxAvailableCycle: programmedMaximum,
  sourceRevision,
  selectedCellCycles,
  isVirginNavigation = false,
  navigationResetKey,
}: {
  analysisId: number;
  analysisTitle: string;
  plotName: string;
  /** Stable identity for per-plot style-panel UI state. */
  plotKey?: string;
  subtitle: string;
  spec: AnalysisSpec;
  update: (fn: (s: AnalysisSpec) => void) => void;
  onReadyChange?: (ready: boolean, failed?: boolean) => void;
  /** Bubbles the live result's per-selection voltage-channel availability up
   * so the sample-panel settings (rendered as a sibling, not a child) can
   * show the same options the plot itself just computed. */
  onLimitChange?: (effective?: number) => void;
  onVoltageChannelsChange?: (channels: TimeCapacityResult["voltage_channels"]) => void;
  edited?: boolean;
  onNewPlot?: () => void;
  newPlotEnabled?: boolean;
  onUpdatePlot?: () => void;
  updatePlotEnabled?: boolean;
  updatePlotLabel?: string;
  /** The parent keeps this expensive card mounted after first visit. */
  active?: boolean;
  maxAvailableCycle: number | null;
  sourceRevision?: string;
  selectedCellCycles?: readonly SelectedCellCycleSummary[];
  isVirginNavigation?: boolean;
  navigationResetKey?: string | number;
}) {
  const [stylePanelOpen, setStylePanelOpen] = useState(false);
  const [plotSize, setPlotSize] = useState<{ width: number; height: number } | null>(null);
  const [computeToken, setComputeToken] = useState<string | null>(null);
  const currentComputeTokenRef = useRef<string | null>(null);
  const computeProgressEligibleRef = useRef(false);
  const [dataExporting, setDataExporting] = useState(false);
  const [dataExportStage, setDataExportStage] = useState<
    "requesting" | "formatting" | "saving" | null
  >(null);
  const [dataExportFormat, setDataExportFormat] = useState<PlotStyle["data_export_format"] | null>(null);
  const [refinedResult, setRefinedResult] = useState<TimeCapacityRefinementResult | null>(null);
  const detailCacheRef = useRef(new TimeCapacityDetailCache());
  // Spec 133 C: the detail shown (and the detail on its way) around the view, Continuous time.
  const refinementCoverageRef = useRef<TimeCapacityLoadedMargin | null>(null);
  const pendingCoverageRef = useRef<TimeCapacityLoadedMargin | null>(null);
  // A refill that lands during a pan or wheel zoom is shown when the gesture ends: drawing a
  // few hundred thousand new points takes longer than a frame.
  const navigationGestureRef = useRef(false);
  const heldRefillRef = useRef<{
    response: TimeCapacityRefinementResult;
    generation: string;
    viewport: TimeCapacityViewport;
    coverage: TimeCapacityLoadedMargin;
  } | null>(null);
  const refinementCrossfadeRef = useRef<TimeCapacityRefinementCrossfade | null>(null);
  const refinementRevealPendingRef = useRef<string | null>(null);
  const refinementRevealedGenerationRef = useRef<string | null>(null);
  const cancelRefinementReveal = useCallback(() => {
    refinementRevealPendingRef.current = null;
    refinementCrossfadeRef.current?.cancel();
    refinementCrossfadeRef.current = null;
  }, []);
  // Visibility/style edits must not leave pixels from the previous presentation.
  useEffect(() => cancelRefinementReveal(), [spec, cancelRefinementReveal]);
  const refinementAbortRef = useRef<AbortController | null>(null);
  const plotDivRef = useRef<HTMLElement | null>(null);
  const [displayGraph, setDisplayGraph] = useState<HTMLElement | null>(null);
  const zoomMotion = useRef<ReturnType<typeof armTimeZoom>>(null);
  const familyActivity = usePlotFamilyActivity();
  const pairingMode = spec.computation.cycle_pairing ?? "programmed";
  const pairingSelection = JSON.stringify([spec.selection.entries, pairingMode]);
  const [pairedMaximum, setPairedMaximum] = useState<{ selection: string; maximum: number | null } | null>(null);
  // Spec 122: one answer per navigation session. `adopted` means the server chose the final window,
  // so navigation must not apply its own last-30 default on top of it.
  const [defaultWindowAnswer, setDefaultWindowAnswer] = useState<
    { session: string | number | undefined; adopted: boolean } | null
  >(null);
  const defaultWindowSettled = defaultWindowAnswer !== null && defaultWindowAnswer.session === navigationResetKey;
  const defaultWindowAdopted = Boolean(defaultWindowSettled && defaultWindowAnswer?.adopted);
  const extentConfirmed = pairedMaximum?.selection === pairingSelection;
  const maxAvailableCycle = (extentConfirmed ? pairedMaximum.maximum : null)
    ?? (pairingMode === "programmed" ? programmedMaximum : null);
  const active = activeProp && familyActivity.enabled && !familyActivity.cacheOnly;
  const { containerRef, sync: syncPlotSize } = usePlotSizeSync(plotDivRef);
  const cfg = timeCapacityConfig(spec);
  const soc = cfg.view === "charge_balance" && cfg.balance?.unit === "soc";
  const calibrationNeeded = soc && (selectedCellCycles?.length
    ? !selectedCellCycles.some(cell => !timeCapacityTraceIsHidden({
      cell_id: cell.id, group_id: cell.group_id, excluded: false,
    }, spec) && hasSocCalibration(cfg.balance?.references?.[cell.id]))
    : !Object.values(cfg.balance?.references ?? {}).some(hasSocCalibration));
  const panningEnabled = useMemo(() => timeCapacityPanningEnabled(), []);
  const queryClient = useQueryClient();
  const [cyclePreviewRange, setCyclePreviewRange] = useState<TimeCapacityCycleRange | null>(null);
  const [plotViewportCycleRange, setPlotViewportCycleRange] =
    useState<TimeCapacityCycleRange | null>(null);
  const [plotViewportChangeKey, setPlotViewportChangeKey] = useState(0);
  useEffect(() => setPlotViewportCycleRange(null), [navigationResetKey]);
  const [panWarmRange, setPanWarmRange] = useState<TimeCapacityCycleRange | null>(null);
  const [previewRequest, setPreviewRequest] = useState<TimeCapacityPreviewRequest | null>(null);
  const [committedNavigationRequest, setCommittedNavigationRequest] =
    useState<TimeCapacityCommittedNavigationRequest | null>(null);
  const committedNavigationSchedulerRef = useRef<TimeCapacityCommittedNavigationSchedulerState>(
    timeCapacityCommittedNavigationSchedulerInitialState(),
  );
  // Navigation changes still pass through the parent update callback so they
  // remain dirty until the user explicitly saves or discards them. This
  // context signature lets the request admission layer coalesce only range
  // changes while immediately abandoning it for a real plot-setting change.
  const committedNavigationContextSignature = useMemo(
    () => JSON.stringify({
      navigationResetKey: navigationResetKey ?? "",
      sourceRevision,
      compatibility: timeCapacityCompatibilitySignature(
        spec,
        cfg,
        TIME_CAPACITY_COMMITTED_VIEWPORT_WIDTH,
      ),
      cycles: cfg.cycles,
      max_points_per_cell: cfg.max_points_per_cell,
    }),
    [cfg, navigationResetKey, sourceRevision, spec],
  );
  const cancelCommittedNavigation = useCallback(() => {
    committedNavigationSchedulerRef.current = timeCapacityCommittedNavigationCancel(
      committedNavigationSchedulerRef.current,
    );
    setCommittedNavigationRequest(null);
  }, []);
  const scheduleCommittedNavigationRange = useCallback(
    (range: TimeCapacityCycleRange) => {
      const decision = timeCapacityCommittedNavigationOnRange(
        committedNavigationSchedulerRef.current,
        range,
        committedNavigationContextSignature,
      );
      committedNavigationSchedulerRef.current = decision.state;
      if (decision.request) setCommittedNavigationRequest(decision.request);
    },
    [committedNavigationContextSignature],
  );
  const [panRequest, setPanRequest] = useState<TimeCapacityBufferRequest | null>(null);
  const panSchedulerRef = useRef<TimeCapacityBufferSchedulerState>(
    timeCapacityBufferSchedulerInitialState(),
  );
  const panMotionRef = useRef<TimeCapacityPanMotion | null>(null);
  const panActiveRef = useRef(false);
  const panLiveWindowRef = useRef<TimeCapacityCycleRange | null>(null);
  const panLivePositionRef = useRef<number | null>(null);
  const panSettlingWindowRef = useRef<TimeCapacityCycleRange | null>(null);
  const panVisualUpdateRef = useRef<(
    range: TimeCapacityCycleRange | null,
    continuousStart?: number | null,
  ) => void>(() => {});
  const panIdleTimerRef = useRef<number | null>(null);
  const previewSchedulerRef = useRef<TimeCapacityPreviewSchedulerState>(
    timeCapacityPreviewSchedulerInitialState(),
  );
  const previewMovingTimerRef = useRef<number | null>(null);
  const previewIdleTimerRef = useRef<number | null>(null);
  const clearPreviewMovingTimer = useCallback(() => {
    if (previewMovingTimerRef.current !== null) {
      window.clearTimeout(previewMovingTimerRef.current);
      previewMovingTimerRef.current = null;
    }
  }, []);
  const clearPreviewIdleTimer = useCallback(() => {
    if (previewIdleTimerRef.current !== null) {
      window.clearTimeout(previewIdleTimerRef.current);
      previewIdleTimerRef.current = null;
    }
  }, []);
  const clearPreviewTimers = useCallback(() => {
    clearPreviewMovingTimer();
    clearPreviewIdleTimer();
  }, [clearPreviewIdleTimer, clearPreviewMovingTimer]);
  const cancelPreviewScheduler = useCallback(() => {
    clearPreviewTimers();
    previewSchedulerRef.current = timeCapacityPreviewCancel(previewSchedulerRef.current);
    setPreviewRequest(null);
  }, [clearPreviewTimers]);
  const applyPanDecision = useCallback((decision: TimeCapacityBufferSchedulerDecision) => {
    panSchedulerRef.current = decision.state;
    if (decision.request) {
      setPanRequest(decision.request);
    }
  }, []);
  const clearPanIdleTimer = useCallback(() => {
    if (panIdleTimerRef.current !== null) {
      window.clearTimeout(panIdleTimerRef.current);
      panIdleTimerRef.current = null;
    }
  }, []);
  const cancelPanScheduler = useCallback(() => {
    clearPanIdleTimer();
    panActiveRef.current = false;
    panLiveWindowRef.current = null;
    panLivePositionRef.current = null;
    panMotionRef.current = null;
    panVisualUpdateRef.current(null);
    panSchedulerRef.current = timeCapacityBufferCancel(panSchedulerRef.current);
    setPanRequest(null);
  }, [clearPanIdleTimer]);
  useEffect(() => {
    const scheduler = committedNavigationSchedulerRef.current;
    if (
      scheduler.contextSignature !== null &&
      scheduler.contextSignature !== committedNavigationContextSignature
    ) {
      cancelCommittedNavigation();
    }
  }, [cancelCommittedNavigation, committedNavigationContextSignature]);
  const panPlanFor = useCallback(
    (range: TimeCapacityCycleRange, motion: TimeCapacityPanMotion | null) => {
      if (!maxAvailableCycle) return null;
      const windowPoints = timeCapacityPreviewMaxPoints(cfg.max_points_per_cell, "moving");
      return timeCapacityBufferPlanForWindow(range, maxAvailableCycle, windowPoints, motion);
    },
    [cfg.max_points_per_cell, maxAvailableCycle],
  );
  const panWarmPlan = useMemo(
    () => (panWarmRange ? panPlanFor(panWarmRange, null) : null),
    [panPlanFor, panWarmRange],
  );
  const panWarmSpec = useMemo(
    () =>
      panWarmPlan
        ? timeCapacitySpecWithPreview(
            spec,
            panWarmPlan.buffer,
            "moving",
            panWarmPlan.maxPoints,
          )
        : null,
    [panWarmPlan, spec],
  );
  const panWarmQuery = useMemo(() => {
    if (!panWarmSpec || !panWarmPlan) return null;
    const scientificSpec = timeCapacityScientificRequestSpec(panWarmSpec);
    const warmCfg = timeCapacityConfig(scientificSpec);
    return {
      queryKey: [
        "time-capacity",
        analysisId,
        timeCapacityCompatibilitySignature(
          scientificSpec,
          warmCfg,
          TIME_CAPACITY_BUFFER_VIEWPORT_WIDTH,
        ),
        timeCapacityDataSignature(
          scientificSpec,
          warmCfg,
          TIME_CAPACITY_BUFFER_VIEWPORT_WIDTH,
          panWarmPlan.window.start,
        ),
        sourceRevision,
      ] as const,
      spec: scientificSpec,
      origin: panWarmPlan.window.start,
    };
  }, [analysisId, panWarmPlan, panWarmSpec, sourceRevision]);
  useEffect(() => {
    if (
      !panWarmQuery ||
      !panningEnabled ||
      active === false ||
      cfg.cycles.length > 0 ||
      cfg.display_mode !== "consecutive" ||
      spec.selection.entries.length === 0
    ) return;
    // Hover/focus opens the slider before pointer-down. Populate the exact
    // React Query key the first pan request will observe, so grabbing the
    // handle does not spend its first frames waiting for a buffer.
    void queryClient.prefetchQuery({
      queryKey: panWarmQuery.queryKey,
      queryFn: ({ signal }) =>
        postTimeCapacity<TimeCapacityResult>(`/api/analyses/${analysisId}/time-capacity`, {
          spec: panWarmQuery.spec,
          expected_source_revision: sourceRevision,
          viewport_width: TIME_CAPACITY_BUFFER_VIEWPORT_WIDTH,
          precision: "standard",
          compact: true,
          persist: false,
          background: true,
          absolute_time_origin_cycle: panWarmQuery.origin,
        }, { signal }),
      staleTime: 30 * 60_000,
      gcTime: 30 * 60_000,
    });
  }, [
    active,
    analysisId,
    cfg.cycles.length,
    cfg.display_mode,
    panWarmQuery,
    panningEnabled,
    queryClient,
    spec.selection.entries.length,
  ]);
  const schedulePanIdlePromotion = useCallback(
    (range: TimeCapacityCycleRange) => {
      clearPanIdleTimer();
      panIdleTimerRef.current = window.setTimeout(() => {
        panIdleTimerRef.current = null;
        if (!panActiveRef.current || !maxAvailableCycle) return;
        const live = panLiveWindowRef.current;
        if (!live || live.start !== range.start || live.end !== range.end) return;
        const previous = panMotionRef.current;
        const settledMotion: TimeCapacityPanMotion = {
          centerCycle: (live.start + live.end) / 2,
          sampledAtMs: window.performance.now(),
          extentVelocityPerSecond: 0,
          direction: previous?.direction ?? 0,
          tier: "slow",
        };
        panMotionRef.current = settledMotion;
        const plan = panPlanFor(live, settledMotion);
        if (plan) {
          applyPanDecision(
            timeCapacityBufferOnMove(panSchedulerRef.current, plan, maxAvailableCycle),
          );
        }
      }, TIME_CAPACITY_PREVIEW_IDLE_MS);
    },
    [applyPanDecision, clearPanIdleTimer, maxAvailableCycle, panPlanFor],
  );
  const scheduleMovingPreviewFlush = useCallback((delayMs: number) => {
    clearPreviewMovingTimer();
    previewMovingTimerRef.current = window.setTimeout(() => {
      previewMovingTimerRef.current = null;
      const decision = timeCapacityPreviewFlushMoving(
        previewSchedulerRef.current,
        window.performance.now(),
        TIME_CAPACITY_PREVIEW_MOVING_INTERVAL_MS,
      );
      previewSchedulerRef.current = decision.state;
      if (decision.request) setPreviewRequest(decision.request);
      if (decision.waitMs !== null) scheduleMovingPreviewFlush(decision.waitMs);
    }, Math.max(0, Math.ceil(delayMs)));
  }, []);
  const scheduleIdlePreviewPromotion = useCallback((generation: number) => {
    clearPreviewIdleTimer();
    previewIdleTimerRef.current = window.setTimeout(() => {
      previewIdleTimerRef.current = null;
      const decision = timeCapacityPreviewPromoteOnIdle(
        previewSchedulerRef.current,
        generation,
        window.performance.now(),
        TIME_CAPACITY_PREVIEW_IDLE_MS,
      );
      previewSchedulerRef.current = decision.state;
      if (decision.request) {
        clearPreviewMovingTimer();
        setPreviewRequest(decision.request);
      } else if (decision.waitMs !== null) {
        scheduleIdlePreviewPromotion(generation);
      }
    }, TIME_CAPACITY_PREVIEW_IDLE_MS);
  }, [clearPreviewIdleTimer, clearPreviewMovingTimer]);
  useEffect(() => {
    setCyclePreviewRange(null);
    setPanWarmRange(null);
    panSettlingWindowRef.current = null;
    cancelPreviewScheduler();
    cancelPanScheduler();
    cancelCommittedNavigation();
  }, [
    cancelCommittedNavigation,
    cancelPanScheduler,
    cancelPreviewScheduler,
    navigationResetKey,
  ]);
  useEffect(
    () => () => {
      clearPreviewTimers();
      clearPanIdleTimer();
    },
    [clearPanIdleTimer, clearPreviewTimers],
  );
  const handleCyclePreviewRange = useCallback((
    range: TimeCapacityCycleRange | null,
    continuousStart?: number | null,
  ) => {
    if (range === null) {
      setCyclePreviewRange(null);
      cancelPreviewScheduler();
      cancelPanScheduler();
      return;
    }
    // A pointer preview owns the request boundary while the slider is open.
    // Abandon any ordinary committed navigation request so it cannot compete
    // with the existing moving/buffered preview schedulers.
    cancelCommittedNavigation();
    if (panningEnabled && maxAvailableCycle) {
      cancelPreviewScheduler();
      panSettlingWindowRef.current = null;
      panLiveWindowRef.current = { ...range };
      const livePosition = Number.isFinite(continuousStart)
        ? Number(continuousStart)
        : range.start;
      panLivePositionRef.current = livePosition;
      panVisualUpdateRef.current(range, livePosition);
      const startingSession = !panActiveRef.current;
      const sampledAtMs = window.performance.now();
      if (startingSession) {
        panActiveRef.current = true;
        // This state is a session sentinel only. Subsequent pointer positions
        // stay in refs so the full plot card does not rerender every frame.
        setCyclePreviewRange(range);
      }
      const motion = nextTimeCapacityPanMotion(
        panMotionRef.current,
        {
          start: livePosition,
          end: livePosition + (range.end - range.start),
        },
        sampledAtMs,
        maxAvailableCycle,
      );
      panMotionRef.current = motion;
      const plan = panPlanFor(range, motion);
      if (plan) {
        applyPanDecision(
          timeCapacityBufferOnMove(panSchedulerRef.current, plan, maxAvailableCycle),
        );
      }
      schedulePanIdlePromotion(range);
      return;
    }
    // Only session presence is consumed here; the scheduler owns the latest
    // range. Avoid rerendering the whole card for a queued pointer position.
    setCyclePreviewRange((current) => current ?? range);
    clearPreviewMovingTimer();
    clearPreviewIdleTimer();
    const decision = timeCapacityPreviewOnMove(
      previewSchedulerRef.current,
      range,
      window.performance.now(),
      TIME_CAPACITY_PREVIEW_MOVING_INTERVAL_MS,
    );
    previewSchedulerRef.current = decision.state;
    if (decision.request) setPreviewRequest(decision.request);
    if (decision.waitMs !== null) scheduleMovingPreviewFlush(decision.waitMs);
    scheduleIdlePreviewPromotion(decision.state.generation);
  }, [
    cancelPreviewScheduler,
    cancelPanScheduler,
    cancelCommittedNavigation,
    clearPreviewIdleTimer,
    clearPreviewMovingTimer,
    applyPanDecision,
    maxAvailableCycle,
    panPlanFor,
    panningEnabled,
    scheduleIdlePreviewPromotion,
    scheduleMovingPreviewFlush,
    schedulePanIdlePromotion,
  ]);
  // Buffered panning has its own request boundary. The live pointer stays in a
  // ref; `panRequest` changes only when the latest-wins scheduler admits a new
  // directional buffer, so fast movement cannot cancel every refill.
  const panActive = panningEnabled && cyclePreviewRange !== null;
  const panBufferRequestActive = panActive && panRequest !== null;
  const committedNavigationRange =
    committedNavigationRequest?.contextSignature === committedNavigationContextSignature
      ? committedNavigationRequest.range
      : null;
  const queuedRange = committedNavigationRange ? committedNavigationSchedulerRef.current.pendingRange : null;
  useEffect(() => {
    if (!queuedRange || !committedNavigationRequest) return;
    // Coalesce a burst of button presses, but never make a settled selection
    // wait for a superseded request. Changing query key aborts its observer.
    const timer = window.setTimeout(() => {
      const state = committedNavigationSchedulerRef.current;
      if (state.pendingRange !== queuedRange ||
          !timeCapacityCommittedNavigationRequestIsCurrent(state, committedNavigationRequest)) return;
      const decision = timeCapacityCommittedNavigationOnRequestSettled(state, committedNavigationRequest);
      committedNavigationSchedulerRef.current = decision.state;
      setCommittedNavigationRequest(decision.request);
    }, 150);
    return () => window.clearTimeout(timer);
  }, [committedNavigationRequest, queuedRange]);

  useEffect(() => () => zoomMotion.current?.cancel(), [active, spec, displayGraph]);
  const displayPlan = useTimeDisplayPlan(displayGraph, active, cfg.max_points_per_cell,
    programmedMaximum ?? 0, navigationResetKey, JSON.stringify([cfg.view, cfg.cycle_start, cfg.cycle_end]));
  const adaptive = supportsAdaptiveDisplay(cfg) && !panBufferRequestActive && !previewRequest;
  const requestSpec = useMemo(() => {
    if (panBufferRequestActive && panRequest) {
      return timeCapacitySpecWithPreview(
        spec,
        panRequest.buffer,
        "moving",
        panRequest.maxPoints,
      );
    }
    if (previewRequest) {
      return timeCapacitySpecWithPreview(spec, previewRequest.range, previewRequest.resolution);
    }
    if (cyclePreviewRange === null && committedNavigationRange) {
      return timeCapacitySpecWithCycleRange(spec, committedNavigationRange);
    }
    return spec;
  }, [
    committedNavigationRange,
    cyclePreviewRange,
    panBufferRequestActive,
    panRequest,
    previewRequest,
    spec,
  ]);
  // Analysis-sample visibility is a saved-plot display edit, not a scientific
  // input for the ordinary Time/Capacity request. Keep the live requestSpec
  // for rendering, then use this neutral copy consistently for both query
  // identity and the request body.
  const scientificRequestSpec = useMemo(() => {
    const neutral = timeCapacityScientificRequestSpec(requestSpec);
    return adaptive ? withDisplayLimit(neutral, displayPlan.limit) : neutral;
  }, [requestSpec, adaptive, displayPlan.limit]);
  const previewQueryRange = previewRequest?.range ?? null;
  // Read alongside `requestSpec` so the value the query body sends always
  // describes the same request the query key was built from.
  const previewResolution = previewRequest?.resolution ?? null;
  const transientPreviewRequest = panBufferRequestActive || previewResolution !== null;
  const requestCfg = timeCapacityConfig(scientificRequestSpec);
  const refinementLifecycleRef = useRef<TimeCapacityRefinementLifecycle | null>(null);
  if (refinementLifecycleRef.current === null) {
    refinementLifecycleRef.current = new TimeCapacityRefinementLifecycle();
  }
  const refinementLifecycle = refinementLifecycleRef.current;
  const stackedModeRef = useRef(cfg.stacked);
  const stackedModeChanged = stackedModeRef.current !== cfg.stacked;
  stackedModeRef.current = cfg.stacked;
  // Use stable reference-width tiers for the shared backend cap. Never
  // change a request in response to an individual frame or visibility edit.
  const viewportWidth = panBufferRequestActive
    ? TIME_CAPACITY_BUFFER_VIEWPORT_WIDTH
    : adaptive ? displayPlan.width : TIME_CAPACITY_COMMITTED_VIEWPORT_WIDTH;
  // Keep this separate from dataSignature. Range and point-density changes
  // may retain the old compact result while the replacement is fetched, but
  // a semantic/display change must never relabel that result temporarily.
  const compatibilitySignature = timeCapacityCompatibilitySignature(
    scientificRequestSpec,
    requestCfg,
    viewportWidth,
  );
  // Refetch when fields that change the returned data change. The compact
  // response ships only the canonical `display_x` (and the one raw array) for
  // the *currently selected* x axis, so the x quantity, its unit, the display
  // mode and the electrode area (areal capacity is area-normalised server-side)
  // are all baked into the result and must be part of the identity — otherwise
  // switching axis changes only the title while the plotted data stays stale.
  // Purely client-side renderings (stacked, current axes) stay out.
  const dataSignature = useMemo(
    () =>
      timeCapacityDataSignature(
        scientificRequestSpec,
        requestCfg,
        viewportWidth,
        panBufferRequestActive && panRequest ? panRequest.window.start : null,
      ),
    [panBufferRequestActive, panRequest, scientificRequestSpec, viewportWidth],
  );
  const dataSignatureRef = useRef(dataSignature);
  // Keep the latest request identity synchronous with render. A passive
  // effect leaves a narrow window in which a delayed full-resolution export
  // can resolve after a channel switch but before this ref catches up.
  dataSignatureRef.current = dataSignature;
  const voltageChannelRef = useRef<VoltageChannel[]>(requestCfg.voltage_channels);
  voltageChannelRef.current = requestCfg.voltage_channels;
  const defaultWindow = timeCapacityDefaultWindowRequest({
    virgin: isVirginNavigation,
    settled: defaultWindowSettled,
    specificCycles: requestCfg.cycles.length > 0,
    continuousTime: timeCapacityUsesContinuousTime(requestCfg),
    rangeOwnedElsewhere: transientPreviewRequest || committedNavigationRange !== null,
    recordedMaximum: programmedMaximum,
  });
  const profileEnabled = timeCapacityPerformanceProfiler.isEnabled();
  const profileContext = useMemo<TimeCapacityPerformanceContext>(
    () => ({
      analysis_id: analysisId,
      selection_count: requestSpec.selection.entries.length,
      cycle_start: requestCfg.cycle_start,
      cycle_end: requestCfg.cycle_end,
      explicit_cycle_count: requestCfg.cycles.length,
      view: requestCfg.view,
      x_axis: requestCfg.x_axis,
      display_mode: requestCfg.display_mode,
      max_points_per_cell: requestCfg.max_points_per_cell,
      compact: true,
      precision: "standard",
    }),
    [
      analysisId,
      requestCfg.cycle_end,
      requestCfg.cycle_start,
      requestCfg.cycles.length,
      requestCfg.display_mode,
      requestCfg.max_points_per_cell,
      requestCfg.view,
      requestCfg.x_axis,
      requestSpec.selection.entries.length,
    ],
  );
  const profileRequest = useMemo(
    () =>
      profileEnabled
        ? { dataSignature, requestId: newTimeCapacityProfileRequestId() }
        : null,
    [dataSignature, profileEnabled],
  );
  const timeResult = useQuery({
    queryKey: ["time-capacity", analysisId, compatibilitySignature, dataSignature, sourceRevision,
      ...timeCapacityDefaultWindowKey(defaultWindow)],
    meta: { cacheOnly: familyActivity.cacheOnly },
    queryFn: async ({ signal }) => {
      // The server opens an activity entry only if the cache misses, so send a
      // token instead of pre-creating a job: a cached load costs one request
      // and leaves no spurious "Preparing..." entry behind.
      // Moving previews never persist and therefore never open a backend job.
      // Do not churn local token state or poll for a job that cannot exist on
      // every buffer refill.
      const token = transientPreviewRequest ? null : newComputeToken();
      if (token) {
        currentComputeTokenRef.current = token;
        if (computeProgressEligibleRef.current) setComputeToken(token);
      }
      if (profileRequest) {
        timeCapacityPerformanceProfiler.begin(profileRequest.requestId, profileContext);
      }
      const httpStarted = profileRequest ? timeCapacityPerformanceNow() : 0;
      try {
        const result = await postTimeCapacity<TimeCapacityResult>(`/api/analyses/${analysisId}/time-capacity`, {
          spec: scientificRequestSpec,
          display_available: true,
          expected_source_revision: sourceRevision,
          ...(token ? { job_token: token } : {}),
          cache_only: familyActivity.cacheOnly,
          viewport_width: viewportWidth,
          precision: "standard",
          // Spec 059: both moving and still-held full previews are transient.
          // Do not populate persistent caches or activity for a range the pointer can
          // leave again. Only the final committed range persists; reads of
          // existing results remain available at either preview resolution.
          ...(transientPreviewRequest ? { persist: false } : {}),
          // The disabled experimental buffer uses the selected window's
          // origin, matching Cycle-aligned navigation if it is re-enabled.
          ...(panBufferRequestActive && panRequest
            ? { absolute_time_origin_cycle: panRequest.window.start } : {}),
          ...(profileRequest
            ? {
                profile: true,
                profile_request_id: profileRequest.requestId,
              }
            : {}),
          compact: true,
          ...(defaultWindow ? { default_window: defaultWindow } : {}),
        }, { signal });
        if (profileRequest) {
          timeCapacityPerformanceProfiler.response(
            profileRequest.requestId,
            result.profiling,
            timeCapacityPerformanceNow() - httpStarted,
          );
        }
        return result;
      } catch (error) {
        if (profileRequest) {
          timeCapacityPerformanceProfiler.cancel(profileRequest.requestId);
        }
        throw error;
      } finally {
        if (token) {
          window.setTimeout(
            () => {
              if (currentComputeTokenRef.current === token) currentComputeTokenRef.current = null;
              if (computeProgressEligibleRef.current) {
                setComputeToken((current) => (current === token ? null : current));
              }
            },
            300
          );
        }
      }
    },
    placeholderData: (previous, previousQuery) =>
      timeCapacityPlaceholderData(
        previous,
        previousQuery?.queryKey,
        analysisId,
        compatibilitySignature,
      ),
    enabled: familyActivity.enabled && requestSpec.selection.entries.length > 0,
    retry: familyActivity.cacheOnly ? false : undefined,
    staleTime: 30 * 60_000,
    gcTime: 30 * 60_000,
  });
  // Adopt only a result observed by the current query. An aborted or superseded
  // request must never change a later session's range or populate its cache.
  const openingWindow = isVirginNavigation && requestSpec.selection.entries.length > 0 && !defaultWindowSettled &&
    !requestCfg.cycles.length && !timeCapacityUsesContinuousTime(requestCfg) &&
    !transientPreviewRequest && committedNavigationRange === null;
  useLayoutEffect(() => {
    const result = timeResult.data;
    if (!openingWindow || !result || timeResult.isPlaceholderData || timeResult.isError) return;
    const asked = { start: requestCfg.cycle_start, end: requestCfg.cycle_end };
    const { window, seed } = timeCapacityOpeningWindow(result, programmedMaximum, asked, pairingMode === "programmed");
    if (seed && defaultWindow) {
      const settledSpec = window ? timeCapacitySpecWithCycleRange(scientificRequestSpec, window) : scientificRequestSpec;
      const settledCfg = timeCapacityConfig(settledSpec);
      queryClient.setQueryData([
        "time-capacity",
        analysisId,
        timeCapacityCompatibilitySignature(settledSpec, settledCfg, viewportWidth),
        timeCapacityDataSignature(settledSpec, settledCfg, viewportWidth, null),
        sourceRevision,
      ], result);
    }
    setDefaultWindowAnswer({ session: navigationResetKey, adopted: window !== null });
    if (!window || (asked.start === window.start && asked.end === window.end)) return;
    update((s) => {
      const next = timeCapacityConfig(s);
      if (!timeCapacityDefaultWindowStillApplies(next, asked)) return;
      next.cycle_start = window.start;
      next.cycle_end = window.end;
      s.computation.time_capacity = next;
    });
  });
  useLayoutEffect(() => {
    const maximum = timeResult.data?.paired_cycle_max ?? null;
    if (timeResult.data && !timeResult.isPlaceholderData) {
      setPairedMaximum(previous => previous?.selection === pairingSelection && previous.maximum === maximum
        ? previous : { selection: pairingSelection, maximum });
    }
  }, [timeResult.data, timeResult.isPlaceholderData, pairingSelection]);
  usePlotFamilyQuerySettled(timeResult);
  useTimeCapacityProgressiveWarmup({
    analysisId, spec, config: cfg, maximum: maxAvailableCycle,
    active,
    enabled: active && timeResult.isSuccess && !timeResult.isPlaceholderData && !shadeDrivers(spec).length,
    blocked: timeResult.isFetching || cyclePreviewRange !== null ||
      committedNavigationRequest !== null || dataExportStage !== null,
    foregroundBusy: () => refinementAbortRef.current !== null,
    sourceIdentity: voltageChannelDataIdentity(timeResult.data),
    plotIdentity: navigationResetKey,
  });
  useEffect(() => {
    if (
      !previewRequest ||
      previewRequest.resolution !== "moving" ||
      timeResult.isFetching
    ) return;
    const scheduler = previewSchedulerRef.current;
    if (
      !scheduler.inFlight ||
      !timeCapacityPreviewRequestIsCurrent(scheduler, previewRequest)
    ) return;
    // React Query keeps one moving request observed until it settles. Once it
    // settles, admit only the latest pending range; this prevents a 40 ms
    // cadence from cancelling every high-latency moving request.
    const decision = timeCapacityPreviewOnMovingRequestComplete(
      scheduler,
      previewRequest,
      window.performance.now(),
      TIME_CAPACITY_PREVIEW_MOVING_INTERVAL_MS,
    );
    previewSchedulerRef.current = decision.state;
    if (decision.request) setPreviewRequest(decision.request);
    if (decision.waitMs !== null) scheduleMovingPreviewFlush(decision.waitMs);
  }, [previewRequest, scheduleMovingPreviewFlush, timeResult.isFetching]);
  useEffect(() => {
    if (!panActive || !panRequest || timeResult.isFetching) return;
    if (timeResult.isError) {
      const decision = timeCapacityBufferOnFailed(panSchedulerRef.current, panRequest);
      applyPanDecision(decision);
      if (!decision.request && decision.state.resident) {
        setPanRequest(decision.state.resident);
      }
      return;
    }
    if (timeResult.isPlaceholderData || !timeResult.data) return;
    const ready = timeCapacityBufferOnResponseReady(
      panSchedulerRef.current,
      panRequest,
    );
    panSchedulerRef.current = ready;
  }, [
    applyPanDecision,
    panActive,
    panRequest,
    timeResult.data,
    timeResult.isError,
    timeResult.isFetching,
    timeResult.isPlaceholderData,
  ]);
  useLayoutEffect(() => {
    if (!profileRequest || requestSpec.selection.entries.length === 0) return;
    // Run before the later plot-props layout effect so a React Query memory
    // hit (which has no queryFn/HTTP callback) still has a response boundary
    // before Plotly's own update effect can fire.
    timeCapacityPerformanceProfiler.begin(profileRequest.requestId, profileContext);
    timeCapacityPerformanceProfiler.placeholderVisible(
      profileRequest.requestId,
      Boolean(timeResult.isPlaceholderData),
    );
    // React Query can satisfy a newly selected key from its in-memory cache,
    // so no queryFn/HTTP callback runs. Treat that path as a zero-HTTP
    // interaction, without reusing the prior result's server profiling facts.
    const data = timeResult.data;
    const dataIsCurrent = timeCapacityProfileResultIsCurrent(
      dataSignature,
      profileRequest.dataSignature,
      data,
      Boolean(timeResult.isPlaceholderData),
    );
    if (
      dataIsCurrent &&
      data &&
      !timeResult.isFetching &&
      !timeResult.isPlaceholderData &&
      data.profiling?.request_id !== profileRequest.requestId
    ) {
      timeCapacityPerformanceProfiler.memoryCacheHit(profileRequest.requestId);
    }
  }, [
    dataSignature,
    profileContext,
    profileRequest,
    requestSpec.selection.entries.length,
    timeResult.data,
    timeResult.isFetching,
    timeResult.isPlaceholderData,
  ]);
  // A declined default may need a second fetch for the actual window.
  // Never admit the discovery rows into either retained-result path.
  const preparingWindow = openingWindow || (isVirginNavigation && defaultWindowAdopted &&
    (!timeResult.data || timeResult.isPlaceholderData));
  const queryResult = !queuedRange && !preparingWindow && timeCapacityResultMatchesVoltageChannels(
    timeResult.data,
    requestCfg.voltage_channels,
  )
    ? timeResult.data
    : undefined;
  useEffect(() => {
    const request = committedNavigationRequest;
    if (
      !request ||
      request.contextSignature !== committedNavigationContextSignature ||
      !timeCapacityCommittedNavigationRequestIsCurrent(
        committedNavigationSchedulerRef.current,
        request,
      ) ||
      timeResult.isFetching
    ) return;
    // A cache hit has no queryFn boundary, so the settled query state is the
    // completion signal for both cached and HTTP responses. Do not promote a
    // placeholder-only frame; it still belongs to the previous range.
    if (!queuedRange && !timeResult.isError && (timeResult.isPlaceholderData || !queryResult)) return;
    const decision = timeCapacityCommittedNavigationOnRequestSettled(
      committedNavigationSchedulerRef.current,
      request,
    );
    committedNavigationSchedulerRef.current = decision.state;
    setCommittedNavigationRequest(decision.request);
  }, [
    committedNavigationContextSignature,
    committedNavigationRequest,
    queryResult,
    queuedRange,
    timeResult.isError,
    timeResult.isFetching,
    timeResult.isPlaceholderData,
  ]);
  const lastValidResultRef = useRef<{
    compatibilitySignature: string;
    result: TimeCapacityResult;
  } | null>(null);
  if (preparingWindow) lastValidResultRef.current = null;
  if (queryResult) {
    lastValidResultRef.current = { compatibilitySignature, result: queryResult };
  }
  const retainPanResult = panActive || panSettlingWindowRef.current !== null;
  // Match the same compatibility boundary used by placeholderData. React
  // Query's observer can briefly have no data while a compatible key is
  // admitted (notably when a visibility edit overlaps range/refinement
  // settlement). The resident overview remains scientifically valid in that
  // interval and must not be replaced by the compute-progress surface.
  const compatibleResultFallback =
    !queryResult &&
    !retainPanResult &&
    lastValidResultRef.current?.compatibilitySignature === compatibilitySignature
      ? lastValidResultRef.current.result
      : undefined;
  const retainedQueryResult = timeCapacityRetainedPanResult(
    queryResult ?? compatibleResultFallback,
    lastValidResultRef.current?.result,
    retainPanResult,
  );
  const currentResult = retainedQueryResult;
  const effectiveLimit = currentResult?.rendering?.max_points_per_cell;
  useEffect(() => {
    if (active && !transientPreviewRequest) onLimitChange?.(effectiveLimit);
  }, [active, transientPreviewRequest, onLimitChange, effectiveLimit]);
  const resultIsCompatibleFallback = !queryResult && Boolean(compatibleResultFallback);
  const resultIsRetainedPanFallback =
    !queryResult && !resultIsCompatibleFallback && Boolean(retainedQueryResult);
  const resolvedPlotSpecRef = useRef<AnalysisSpec>(spec);
  const renderSpecBase =
    timeResult.isPlaceholderData || resultIsCompatibleFallback || resultIsRetainedPanFallback
      ? resolvedPlotSpecRef.current
      : requestSpec;
  // A retained/placeholder result deliberately keeps its old data and display
  // range while a replacement request is in flight. Visibility is a local
  // draft concern, though, so carry the current selection into that retained
  // render spec and let the plot hide the toggled trace immediately.
  const renderSpec = timeCapacityRenderSpec(renderSpecBase, spec);
  const renderCfg = timeCapacityConfig(renderSpec);
  useEffect(() => {
    if (!timeResult.isPlaceholderData && queryResult) {
      resolvedPlotSpecRef.current = requestSpec;
    }
  }, [queryResult, requestSpec, timeResult.isPlaceholderData]);
  const currentResultRef = useRef<TimeCapacityResult | undefined>(undefined);
  currentResultRef.current = currentResult;
  const viewportIndex = useMemo(() => buildTimeCapacityViewportIndex(currentResult), [currentResult]);
  const viewportIndexRef = useRef(viewportIndex);
  viewportIndexRef.current = viewportIndex;
  const cancelPendingRefinement = useCallback(() => {
    cancelRefinementReveal();
    pendingCoverageRef.current = null;
    heldRefillRef.current = null;
    refinementLifecycle.cancelPending();
    refinementAbortRef.current?.abort();
    refinementAbortRef.current = null;
  }, [cancelRefinementReveal, refinementLifecycle]);
  const clearDisplayedRefinement = useCallback(() => {
    refinementCoverageRef.current = null;
    refinementLifecycle.clearDisplayed();
    setRefinedResult(null);
  }, [refinementLifecycle]);
  const invalidateRefinement = useCallback(() => {
    cancelPendingRefinement();
    clearDisplayedRefinement();
  }, [cancelPendingRefinement, clearDisplayedRefinement]);
  useEffect(() => {
    invalidateRefinement();
  }, [invalidateRefinement, currentResult?.data_signature, dataSignature, sourceRevision]);
  useEffect(() => {
    detailCacheRef.current.clear();
  }, [currentResult?.data_signature, compatibilitySignature, sourceRevision]);
  useLayoutEffect(() => {
    if (stackedModeChanged) invalidateRefinement();
  }, [cfg.stacked, invalidateRefinement, stackedModeChanged]);
  useEffect(() => {
    if (!active) {
      cancelPendingRefinement();
      // Retain the completed viewport; only pending work pauses while hidden.
    }
  }, [active, cancelPendingRefinement]);
  useEffect(() => cancelPendingRefinement, [cancelPendingRefinement]);
  const selectedVoltageUnavailable = cfg.view !== "charge_balance" && voltageChannelsUnavailable(
    cfg.voltage_channels,
    currentResult?.voltage_channels,
  );
  const balanceCells = cfg.view === "charge_balance"
    ? (currentResult?.cell_traces ?? []).filter(trace => !timeCapacityTraceIsHidden(trace, spec))
    : [];
  const missingCalibration = cfg.balance?.unit === "soc" ? balanceCells.filter(trace =>
    trace.charge_balance_mah?.some(value => value !== null) &&
    (trace.balance_reference_mah == null || trace.balance_start_soc_pct == null)) : [];
  const incompleteBalance = (currentResult?.badges ?? []).filter(badge =>
    badge.kind === "charge_balance_incomplete" && balanceCells.some(trace => trace.cell_id === badge.cell_id));
  const voltageDataIdentity = voltageChannelDataIdentity(currentResult);
  const lastVoltageDataIdentityRef = useRef<string | undefined>(undefined);
  const effectiveVoltageDataIdentity =
    voltageDataIdentity ?? lastVoltageDataIdentityRef.current;
  const voltageCapabilitySignature = useMemo(
    () => voltageChannelAvailabilitySignature(scientificRequestSpec, effectiveVoltageDataIdentity),
    [effectiveVoltageDataIdentity, scientificRequestSpec]
  );
  const voltageCapabilitySignatureRef = useRef(voltageCapabilitySignature);
  const publishedVoltageChannelsRef = useRef<TimeCapacityResult["voltage_channels"]>(undefined);
  useEffect(() => {
    const publication = voltageChannelAvailabilityPublication(
      voltageCapabilitySignatureRef.current,
      voltageCapabilitySignature,
      currentResult?.voltage_channels,
      publishedVoltageChannelsRef.current,
    );
    if (voltageDataIdentity !== undefined) {
      lastVoltageDataIdentityRef.current = voltageDataIdentity;
    }
    if (publication.reset) {
      voltageCapabilitySignatureRef.current = voltageCapabilitySignature;
      publishedVoltageChannelsRef.current = undefined;
      onVoltageChannelsChange?.(undefined);
    }
    if (publication.channels !== undefined) {
      publishedVoltageChannelsRef.current = publication.channels;
      onVoltageChannelsChange?.(publication.channels);
    }
  }, [
    currentResult?.voltage_channels,
    onVoltageChannelsChange,
    voltageCapabilitySignature,
    voltageDataIdentity,
  ]);
  const waitingForRange = preparingWindow && !timeResult.isError;
  const loadingWithoutResult =
    waitingForRange || ((timeResult.isLoading || timeResult.isFetching) && !currentResult);
  const showComputeProgress = useDelayedFlag(
    loadingWithoutResult,
    // Channel selection changes the render/cache identity and therefore makes
    // one compact request even when the indexed data is warm. Keep the normal
    // sub-second path silent; a genuinely slow miss can still explain the
    // otherwise empty plot.
    700,
    450,
  );
  const computeProgressEligible = loadingWithoutResult && showComputeProgress;
  computeProgressEligibleRef.current = computeProgressEligible;
  useEffect(() => {
    // Backend activity keeps its token immediately. Observe it only when its
    // progress surface is visible, avoiding status-query renders on fast loads
    // and on navigation that already has a usable plot.
    if (computeProgressEligible) setComputeToken(currentComputeTokenRef.current);
    else if (computeToken !== null) setComputeToken(null);
  }, [computeProgressEligible, computeToken]);
  const computeJob = useQuery({
    queryKey: ["background-job-token", computeToken],
    queryFn: () => get<BackgroundJob | null>(`/api/background-jobs/by-token/${computeToken}`),
    enabled: computeProgressEligible && computeToken !== null,
    // null can precede activity creation; continue observing a visible load.
    refetchInterval: (query) =>
      query.state.data === null || query.state.data?.status === "running" ? 300 : false,
  });
  const previousRange = timeResult.isPlaceholderData || resultIsCompatibleFallback || resultIsRetainedPanFallback;
  const canPublish = !queuedRange && !previousRange && !transientPreviewRequest && !panActive &&
    !preparingWindow && !loadingWithoutResult && !timeResult.isError && Boolean(currentResult);
  const readyForParent = canPublish;
  useEffect(() => {
    // Keep Save and Export on the same readiness boundary, including during
    // the quiet interval before a queued selection supersedes its predecessor.
    onReadyChange?.(readyForParent, timeResult.isError);
  }, [onReadyChange, readyForParent, timeResult.isError]);
  // Rebuild traces/layout only for fields they actually read (see cycles card).
  const viewSignature = useMemo(
    () =>
      timeCapacityViewSignature(renderSpec, renderCfg),
    [renderSpec]
  );
  // The interactive figure must not change its data-array length when the
  // Analysis-sample eye changes. Keep a visibility-neutral render spec stable
  // across that display-only edit; the live selection is applied below with a
  // lightweight Plotly restyle operation.
  const scientificRenderSpec = useMemo(
    () => withDisplayLimit(timeCapacityScientificRequestSpec(renderSpec),
      currentResult?.rendering?.configured_max_points_per_cell),
    // A newly requested range is not a new displayed figure. Keep the old
    // trace/layout identity until its replacement result actually arrives.
    [currentResult, viewSignature],
  );
  const activeRefinedResult =
    !panActive &&
    timeCapacityRefinementDisplayIsCurrent(
      refinedResult,
      currentResult,
      refinementLifecycle.displayed?.compatibilitySignature ?? null,
      compatibilitySignature,
    )
    ? refinedResult
    : null;
  const plotResult = activeRefinedResult ?? currentResult;
  // Hover retains its cycle/source-cycle data. Export-only columns are built
  // from the full-resolution result in handleDataExport, not on every preview.
  const plotTraces = useMemo(
    () =>
      plotResult && !selectedVoltageUnavailable
        ? timeCapacityTracesForResult(plotResult, scientificRenderSpec, false, true, false)
        : [],
    [plotResult, scientificRenderSpec, selectedVoltageUnavailable]
  );
  const plotTraceVisibility = useMemo(
    () => plotTraces.map((trace) => timeCapacityTraceVisibleForSpec(trace, spec)),
    [plotTraces, spec],
  );
  const balanceStops = useMemo(() => balanceStopShapes(incompleteBalance, (cellId) => {
    for (const trace of plotTraces as Array<Record<string, any>>) {
      if (trace.cellxplorer_analysis_sample?.cell_id === cellId && (trace.yaxis ?? "y") === "y") {
        return typeof trace.line?.color === "string" ? trace.line.color : undefined;
      }
    }
    return undefined;
  }),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [JSON.stringify(incompleteBalance), plotTraces]);
  const visiblePlotTraces = useMemo(
    () => plotTraces.filter((_, index) => plotTraceVisibility[index] !== false),
    [plotTraceVisibility, plotTraces],
  );
  const exportTraces = useMemo(
    () => {
      if (!currentResult || selectedVoltageUnavailable) return [];
      // The ordinary view keeps hidden samples in its stable Plotly data
      // array. Time detail can drop entire Cells outside the viewport.
      // Preview and layer planning must follow the actual live legend.
      if (plotResult === currentResult || renderCfg.x_axis === "time") return visiblePlotTraces;
      return timeCapacityTracesForResult(currentResult, renderSpec);
    },
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [currentResult, plotResult, renderSpec, selectedVoltageUnavailable, viewSignature, visiblePlotTraces]
  );
  // One shared WebGL subplot is the performance boundary. Each resident
  // buffer stays on the Cell's canonical elapsed-time axis. Different Cell
  // durations remain visible; pointer pixels interpolate adjacent windows.
  const panCycleXIndex = useMemo(
    () => buildTimeCapacityCycleXIndex(panningEnabled ? plotResult?.cell_traces : undefined),
    [panningEnabled, plotResult],
  );
  const panLiveXRef = useRef<[number, number] | null>(null);
  const livePanWindow = panLiveWindowRef.current;
  const livePanPosition = panLivePositionRef.current ?? livePanWindow?.start ?? null;
  const deliveredPanRange =
    panActive && livePanWindow
      ? interpolatedXRangeForCycleIndex(
          panCycleXIndex,
          livePanPosition ?? livePanWindow.start,
          livePanWindow.end - livePanWindow.start + 1,
        )
      : null;
  if (deliveredPanRange) panLiveXRef.current = deliveredPanRange;
  const settlingWindow = panSettlingWindowRef.current;
  const committedRangeHasSettled = Boolean(
    !panActive &&
      settlingWindow &&
      cfg.cycle_start === settlingWindow.start &&
      cfg.cycle_end === settlingWindow.end &&
      !timeResult.isFetching &&
      !timeResult.isPlaceholderData &&
      queryResult,
  );
  if (committedRangeHasSettled) {
    panSettlingWindowRef.current = null;
    panLiveXRef.current = null;
  } else if (!panActive && !settlingWindow) {
    panLiveXRef.current = null;
  }
  const panPresentationActive = Boolean(
    (panActive || panSettlingWindowRef.current) &&
      panLiveXRef.current,
  );
  // A committed range replacement keeps the last complete result/spec pair
  // visible while its query resolves. It must not make the export controls
  // flash or close their settings popover. Active pan/refill fallback remains
  // blocked because it is not a stable export target.
  const plotExportReady = timeCapacityPlotExportReady(
    panActive || resultIsRetainedPanFallback,
    Boolean(currentResult),
    selectedVoltageUnavailable,
    exportTraces.length > 0,
  );
  const traces = useMemo(
    () => liveCycleShadeTraces(interactivePlotTraces(plotTraces)),
    [plotTraces],
  );
  const traceVisibility = useMemo(
    () => traces.map((trace) => timeCapacityTraceVisibleForSpec(trace, spec)),
    [spec, traces],
  );
  const exportInteractiveTraces = useMemo(
    () => interactivePlotTraces(exportTraces),
    [exportTraces],
  );
  const plotAxisStyle = useMemo(
    () => currentPlotStyle(scientificRenderSpec, "time_capacity"),
    [scientificRenderSpec],
  );
  const visibleXAxisExtent = useMemo(
    () => numericTraceExtent(
      visiblePlotTraces,
      "x",
      cfg.stacked ? ["x", "x2"] : ["x"],
    ),
    [cfg.stacked, visiblePlotTraces],
  );
  const visibleYAxisExtent = useMemo(
    () => numericTraceExtent(visiblePlotTraces, "y", ["y"]),
    [visiblePlotTraces],
  );
  const manualX = plotAxisStyle.x_axis.mode === "manual" ? plotAxisStyle.x_axis : undefined;
  const visibleY2AxisExtent = useMemo(
    () => numericTraceExtent(visiblePlotTraces, "y", ["y2"], manualX),
    [visiblePlotTraces, manualX],
  );
  const visibleY3AxisExtent = useMemo(
    () => numericTraceExtent(visiblePlotTraces, "y", ["y3"], manualX),
    [visiblePlotTraces, manualX],
  );
  const traceVisibilityLayoutUpdate = useMemo(() => {
    const update: Record<string, unknown> = {};
    const fit = (
      name: "xaxis" | "xaxis2" | "yaxis" | "yaxis2" | "yaxis3",
      axis: PlotStyle["x_axis"],
      extent: [number, number] | undefined,
    ) => {
      if (axis.mode !== "auto") return;
      const range = paddedAutoRange(extent);
      if (!range) {
        update[`${name}.autorange`] = true;
        return;
      }
      update[`${name}.range`] = range;
      update[`${name}.autorange`] = false;
    };
    fit(cfg.stacked ? "xaxis2" : "xaxis", plotAxisStyle.x_axis, visibleXAxisExtent);
    fit("yaxis", plotAxisStyle.y_axis, visibleYAxisExtent);
    if (cfg.stacked) {
      fit("yaxis2", plotAxisStyle.y2_axis, visibleY2AxisExtent);
      if (visibleY3AxisExtent) fit("yaxis3", { ...plotAxisStyle.y2_axis, mode: "auto" }, visibleY3AxisExtent);
    }
    return update;
  }, [
    cfg.stacked,
    plotAxisStyle.x_axis,
    plotAxisStyle.y_axis,
    plotAxisStyle.y2_axis,
    visibleXAxisExtent,
    visibleYAxisExtent,
    visibleY2AxisExtent,
    visibleY3AxisExtent,
  ]);
  // Fit invalidation follows the stable analysis visibility state, not the
  // rendered Plotly trace array: refinement can change a Cell's segment count
  // without changing which samples the user chose to show.
  const sampleVisibilitySignature = JSON.stringify({
    entries: spec.selection.entries,
    exclusions: spec.selection.exclusions,
    hiddenReplicateGroupIds: [...(spec.selection.hidden_replicate_group_ids ?? [])].sort((a, b) => a - b),
    hiddenSeriesIds: [...(spec.presentation.hidden_series_ids ?? [])].sort(),
    hiddenAnalysisSegmentIds: [...(spec.presentation.hidden_analysis_segment_ids ?? [])].sort(),
  });
  // Spec 123 D3: which samples the analysis contains, regardless of hiding.
  // Review 1, F1: hiding a Cell is stored as an exclusion and must keep the zoom.
  const sampleMembershipSignature = membershipSignature(spec.selection);
  const visibleAutoFitSignature = JSON.stringify({
    plotKey,
    sampleVisibilitySignature,
    xMode: plotAxisStyle.x_axis.mode,
    yMode: plotAxisStyle.y_axis.mode,
    y2Mode: plotAxisStyle.y2_axis.mode,
    xQuantity: cfg.x_axis,
    timeUnit: cfg.time_unit,
    displayMode: cfg.display_mode,
    timeReference: cfg.time_reference,
    view: cfg.view,
    stacked: cfg.stacked,
  });
  const lastVisibleAutoFitSignatureRef = useRef<string | null>(null);
  const zoomSignature = `${plotKey ?? analysisId}|${cfg.view}|${cfg.view === "charge_balance" ? JSON.stringify(cfg.balance) : ""}|${cfg.x_axis}|${cfg.time_unit}|${cfg.display_mode}|${cfg.time_reference ?? "selected_range"}|${plotAxisStyle.x_axis.mode}|${plotAxisStyle.y_axis.mode}|${sampleMembershipSignature}`;
  const zoom = useZoomMemory(zoomSignature, true, cfg.stacked);
  const secondarySignature = JSON.stringify([cfg.current_left, cfg.current_right, plotAxisStyle.y2_axis]);
  const zoomResetRef = useRef(zoom.reset);
  zoomResetRef.current = zoom.reset;
  // Matched x axes cannot use Plotly uirevision. Retain a pointer-selected
  // viewport across result/refinement replacements for the stacked plot.
  const stackedViewportRef = useRef<{
    signature: string;
    x?: [number, number];
    y?: [number, number];
    secondarySignature: string;
    y2?: [number, number];
    y3?: [number, number];
  } | null>(null);
  // Review 2, G1: like zoom memory, a stacked viewport belongs to the sample
  // membership and axis setup (`zoomSignature`); hiding a sample keeps it.
  // Review 3, H1: leaving the stacked layout drops it too.
  const stackedViewportScope = `${zoomSignature}|${cfg.stacked ? "stacked" : "single"}`;
  const stackedViewportFitSignatureRef = useRef(stackedViewportScope);
  if (stackedViewportFitSignatureRef.current !== stackedViewportScope) {
    stackedViewportFitSignatureRef.current = stackedViewportScope;
    stackedViewportRef.current = null;
  } else if (stackedViewportRef.current && stackedViewportRef.current.secondarySignature !== secondarySignature) {
    stackedViewportRef.current = { ...stackedViewportRef.current, secondarySignature, y2: undefined, y3: undefined };
  }

  // Spec 052.8: y is frozen for the duration of one drag. Letting Plotly
  // reautoscale y as each buffer landed made the whole plot rescale and blink
  // mid-pan. Captured from the live axis when panning begins.
  const [frozenY, setFrozenY] = useState<[number, number] | null>(null);
  const panFrozenYRef = useRef<[number, number] | null>(null);
  panFrozenYRef.current = frozenY;
  useEffect(() => {
    const previousSignature = lastVisibleAutoFitSignatureRef.current;
    lastVisibleAutoFitSignatureRef.current = visibleAutoFitSignature;
    if (
      previousSignature !== null &&
      previousSignature !== visibleAutoFitSignature &&
      plotAxisStyle.y_axis.mode === "auto"
    ) {
      // A retained pan window must not override the new Auto fit after visible
      // sample membership or an Auto/Manual mode changes.
      setFrozenY(null);
    }
  }, [plotAxisStyle.y_axis.mode, visibleAutoFitSignature]);
  const panWasActiveRef = useRef(false);
  useEffect(() => {
    const wasActive = panWasActiveRef.current;
    panWasActiveRef.current = panActive;
    if (!panActive || wasActive) return;
    // Freeze at the axis the user is looking at as the drag begins, and keep
    // it after release: rescaling on release would reintroduce the blink.
    const range = (
      plotDivRef.current as unknown as { _fullLayout?: { yaxis?: { range?: number[] } } } | null
    )?._fullLayout?.yaxis?.range;
    if (Array.isArray(range) && range.length === 2 && range.every((v) => Number.isFinite(v))) {
      setFrozenY([range[0], range[1]]);
    }
  }, [panActive]);
  // A change that redefines the y quantity makes a retained window meaningless.
  useEffect(() => {
    setFrozenY(null);
  }, [plotKey, cfg.view, cfg.x_axis, cfg.voltage_channel, cfg.voltage_channels.join("|"), cfg.stacked, cfg.display_mode]);
  const fitYAxis = useCallback(() => setFrozenY(null), []);

  const resetPlotViewportForNavigation = useCallback((redrawCurrent = true) => {
    setPlotViewportCycleRange(null);
    zoomResetRef.current();
    stackedViewportRef.current = null;
    invalidateRefinement();
    // A different range carries its own viewport in the next declarative
    // figure. Relayout here would synchronously redraw the old range before
    // its request can start. A same-range reset still needs an immediate fit.
    if (!redrawCurrent) return;
    const graphDiv = plotDivRef.current;
    if (!graphDiv) return;
    const relayout = {
      "xaxis.autorange": true,
      ...(cfg.stacked ? { "xaxis2.autorange": true } : {}),
    };
    void Promise.resolve(
      (PlotlyLib as unknown as {
        relayout: (element: HTMLElement, update: Record<string, unknown>) => unknown;
      }).relayout(graphDiv, relayout),
    ).catch(() => {
      // The plot may unmount while a navigation event is being committed.
    });
  }, [cfg.stacked, invalidateRefinement]);

  const homeAxesRef = useRef<AxisRangeSnapshot | null>(null);
  const layout = useMemo(() => {
    // Keep the declarative figure stable across visibility edits. The visible
    // Auto ranges are applied with Plotly.relayout alongside the trace restyle.
    const home = timeCapacityLayout(plotResult, scientificRenderSpec, plotTraces);
    // Back to my axis ranges returns to the figure before any user zoom (Spec 133 B).
    // Copied now: Plotly writes later zooms into the figure it is given.
    homeAxesRef.current = snapshotAxisRanges(home as Record<string, unknown>);
    const base = zoom.apply(home);
    const next = { ...base } as Record<string, unknown>;
    // Spec 123 D3: adding or removing a sample is a new UI revision, so Plotly
    // drops a mouse range kept from the previous samples. Hiding is not: it
    // keeps the user's zoom and refits only Auto axes (see the visibility fit).
    if (base.uirevision != null && plotKey) next.uirevision = `${plotKey}|${base.uirevision}|${textSignature(sampleMembershipSignature)}`;
    // A completed revision refits Auto X. An explicit range from zoom.apply
    // remains authoritative, and matched stacked axes must omit uirevision.
    if (!cfg.stacked && sourceRevision && base.xaxis) {
      next.xaxis = { ...base.xaxis, uirevision: `${next.uirevision}|${sourceRevision}` };
    }
    const rememberedViewport = stackedViewportRef.current;
    if (cfg.stacked && rememberedViewport?.signature === zoomSignature) {
      for (const key of ["y2", "y3"] as const) {
        const name = key === "y2" ? "yaxis2" : "yaxis3";
        const range = rememberedViewport[key];
        if (range && base[name]) next[name] = { ...base[name], range: [...range], autorange: false };
      }
    }
    const retainedY = panFrozenYRef.current ?? (
      cfg.stacked && rememberedViewport?.signature === zoomSignature
        ? rememberedViewport.y ?? null
        : null
    );
    // Stacked layouts intentionally omit uirevision because Plotly can enter
    // a relayout loop when matched x axes use it. Preserve the accepted
    // refinement viewport explicitly while replacing the coarse result so the
    // new high-resolution data cannot reset the user's visible window.
    const refinementViewport =
      cfg.stacked && activeRefinedResult
        ? refinementLifecycle.displayed?.viewport ?? null
        : null;
    const mainX = zoom.held().x ? base.xaxis?.range : null;
    const retainedX = (
      cfg.stacked && rememberedViewport?.signature === zoomSignature
        ? rememberedViewport.x ?? mainX
        : cfg.stacked ? mainX : null
    ) ?? (refinementViewport ? [refinementViewport.min, refinementViewport.max] : null);
    if (retainedX) {
      const range = retainedX;
      next.xaxis = { ...(base.xaxis ?? {}), range: [...range], autorange: false };
      next.xaxis2 = { ...(base.xaxis2 ?? {}), range: [...range], autorange: false };
      // Adding current to a zoomed plot, or changing units, starts with
      // the actual visible X window rather than any loaded detail margin.
      const domain = { min: Math.min(...range), max: Math.max(...range) };
      for (const key of ["y2", "y3"] as const) {
        const name = key === "y2" ? "yaxis2" : "yaxis3";
        if (!base[name] || rememberedViewport?.[key] ||
            (key === "y2" && plotAxisStyle.y2_axis.mode !== "auto") ||
            (key === "y3" && cfg.view === "charge_balance")) continue;
        const fit = paddedAutoRange(numericTraceExtent(visiblePlotTraces, "y", [key], domain));
        if (fit) next[name] = { ...base[name], range: fit, autorange: false };
      }
    }
    const liveX = panPresentationActive ? panLiveXRef.current : null;
    if (liveX) {
      next.xaxis = { ...(base.xaxis ?? {}), range: [...liveX], autorange: false };
      if (cfg.stacked) {
        next.xaxis2 = { ...(base.xaxis2 ?? {}), range: [...liveX], autorange: false };
      }
    }
    if (balanceStops.length) {
      next.shapes = [...((base as { shapes?: unknown[] }).shapes ?? []), ...balanceStops];
    }
    if (!retainedY) return next as typeof base;
    next.yaxis = { ...(base.yaxis ?? {}), range: [...retainedY], autorange: false };
    return next as typeof base;
  },
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [
      plotResult,
      sourceRevision,
      scientificRenderSpec,
      plotTraces,
      plotAxisStyle,
      panActive,
      panPresentationActive,
      cfg.stacked,
      frozenY,
      activeRefinedResult,
      refinementLifecycle,
      zoomSignature,
      balanceStops,
      sampleMembershipSignature,
    ]
  );

  // Coalesce twice: first to one requestAnimationFrame, then across Plotly's
  // asynchronous relayout itself. The old code cleared the RAF guard before
  // relayout completed, so fast input could queue stale Plotly work faster
  // than it rendered. This keeps one relayout in flight and retains only the
  // newest target -- actual frame dropping at the rendering boundary.
  const panFrameRef = useRef<number | null>(null);
  const panRelayoutInFlightRef = useRef(false);
  const panPendingRef = useRef<[number, number] | null>(null);
  const panCycleXIndexRef = useRef(panCycleXIndex);
  const panStackedRef = useRef(cfg.stacked);
  panCycleXIndexRef.current = panCycleXIndex;
  panStackedRef.current = cfg.stacked;
  const queuePanFrameRef = useRef<() => void>(() => {});
  const queuePanFrame = useCallback(() => {
    if (
      panFrameRef.current !== null ||
      panRelayoutInFlightRef.current ||
      !panPendingRef.current
    ) return;
    panFrameRef.current = window.requestAnimationFrame(() => {
      panFrameRef.current = null;
      if (panRelayoutInFlightRef.current) return;
      const target = panPendingRef.current;
      panPendingRef.current = null;
      const div = plotDivRef.current;
      if (!target || !div) return;
      panRelayoutInFlightRef.current = true;
      const finish = () => {
        panRelayoutInFlightRef.current = false;
        if (panPendingRef.current) queuePanFrameRef.current();
      };
      try {
        const update: Record<string, unknown> = {
          "xaxis.range": [...target],
          "xaxis.autorange": false,
        };
        if (panStackedRef.current) {
          update["xaxis2.range"] = [...target];
          update["xaxis2.autorange"] = false;
        }
        if (panFrozenYRef.current) {
          update["yaxis.range"] = [...panFrozenYRef.current];
          update["yaxis.autorange"] = false;
        }
        const result = PlotlyLib.relayout(div as never, update as never) as unknown;
        if (result && typeof (result as Promise<unknown>).then === "function") {
          void (result as Promise<unknown>).then(finish, finish);
        } else {
          finish();
        }
      } catch {
        // A relayout can land after teardown/remount. The next React render
        // restores the latest viewport from `layout`.
        finish();
      }
    });
  }, []);
  queuePanFrameRef.current = queuePanFrame;
  const schedulePanRelayout = useCallback((
    range: TimeCapacityCycleRange | null,
    continuousStart?: number | null,
  ) => {
    if (!range) {
      panPendingRef.current = null;
      return;
    }
    const position = Number.isFinite(continuousStart)
      ? Number(continuousStart)
      : range.start;
    const target = interpolatedXRangeForCycleIndex(
      panCycleXIndexRef.current,
      position,
      range.end - range.start + 1,
    );
    // Outside the resident buffer: retain the last valid frame. The scheduler
    // is already fetching the newest desired buffer and will jump directly to
    // that position when it renders, dropping obsolete intermediate frames.
    if (!target) return;
    panLiveXRef.current = target;
    panPendingRef.current = target;
    queuePanFrame();
  }, [queuePanFrame]);
  panVisualUpdateRef.current = schedulePanRelayout;
  useLayoutEffect(() => {
    if (panActive && panLiveWindowRef.current) {
      schedulePanRelayout(panLiveWindowRef.current, panLivePositionRef.current);
    }
  }, [panActive, panCycleXIndex, schedulePanRelayout]);
  useEffect(
    () => () => {
      if (panFrameRef.current !== null) window.cancelAnimationFrame(panFrameRef.current);
      panPendingRef.current = null;
    },
    [],
  );
  const profileResultIsCurrent = Boolean(
    timeCapacityProfileResultIsCurrent(
      dataSignature,
      profileRequest?.dataSignature ?? null,
      currentResult,
      Boolean(timeResult.isPlaceholderData),
    ),
  );
  useLayoutEffect(() => {
    if (!profileRequest || !profileResultIsCurrent) return;
    timeCapacityPerformanceProfiler.frontendPrepared(
      profileRequest.requestId,
      {
        resolvedCellCount: currentResult
          ? timeCapacityResolvedCellCount(currentResult.cell_traces)
          : undefined,
        plotlyTraceCount: traces.length,
      },
    );
  }, [currentResult, profileRequest, profileResultIsCurrent, traces.length]);
  const style = currentPlotStyle(spec, "time_capacity");
  const seriesVisibilityCandidates = useMemo(
    () => (currentResult ? timeCapacitySeriesVisibilityCandidates(currentResult, spec) : []),
    [currentResult, spec],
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
  const updatePlotStyle = useCallback(
    (fn: (style: PlotStyle) => void) => {
      update((s) => writeScopedStyle(s, "time_capacity", fn));
    },
    [update],
  );
  const xUnit = cfg.view === "dqdv" ? "V" : cfg.view === "dvdq"
    ? (cfg.derivative_specific ? "mAh/g" : "mAh")
    : cfg.x_axis === "capacity_mah" ? "mAh" : cfg.x_axis === "capacity_mah_g" ? "mAh/g"
    : cfg.x_axis === "capacity_mah_cm2" ? "mAh/cm²" : cfg.time_unit;
  const updatedRange = useUpdatedRangeNotice({
    scope: JSON.stringify([zoomSignature, sampleVisibilitySignature, xUnit, cfg.cycle_start, cfg.cycle_end, cfg.cycles]),
    revision: sourceRevision, pending: familyActivity.publishable === false,
    settled: active && canPublish && !timeResult.isFetching,
    overview: !activeRefinedResult,
    traces: visiblePlotTraces, axis: plotAxisStyle.x_axis, layout, div: plotDivRef,
    zoomed: zoom.held().x || Boolean(cfg.stacked && stackedViewportRef.current?.x),
    stacked: cfg.stacked, armZoom: zoom.armOnPointerDown, unit: xUnit,
    setMaximum: (max) => updatePlotStyle((next) => { next.x_axis.max = max; }),
  });
  // Spec 052.8: with y frozen, the position the user settles on may hold data
  // above or below the retained window. Rather than silently clipping it, the
  // modebar is pinned open and a highlighted control offers to refit.
  const yOutOfView = useMemo(
    () =>
      yDataOutsideRange(
        plotTraces as never,
        panPresentationActive ? panLiveXRef.current : null,
        frozenY,
      ),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [plotTraces, frozenY, panActive, panPresentationActive],
  );
  const fitYModebarButton = useMemo<Plotly.ModeBarButton>(
    () => ({
      name: "time-capacity-fit-y",
      title: "Fit Y axis to visible data",
      icon: TIME_CAPACITY_FIT_Y_MODEBAR_ICON,
      click: () => fitYAxis(),
    }),
    [fitYAxis],
  );
  const gridModebarButton = useMemo<Plotly.ModeBarButton>(
    () => ({
      name: "time-capacity-grid",
      title: style.show_grid ? "Hide grid" : "Show grid",
      icon: TIME_CAPACITY_GRID_MODEBAR_ICON,
      click: () => updatePlotStyle((next) => void (next.show_grid = !next.show_grid)),
    }),
    [style.show_grid, updatePlotStyle],
  );
  // Spec 133 B: the shared toolbar. Fit Y and the grid toggle stay as this family's buttons;
  // Plotly's PNG download (and its batched-stroke replacement) gives way to the app's export.
  const familyModebarButtons = useMemo(
    () => [...(yOutOfView ? [fitYModebarButton] : []), gridModebarButton],
    [fitYModebarButton, gridModebarButton, yOutOfView],
  );
  // Like the card's own autoscale handling: with samples hidden, Auto axes fit the shown
  // ones. The matched bottom axis carries the X fit on stacked plots.
  const visibleFitRef = useRef<Record<string, unknown> | null>(null);
  visibleFitRef.current = plotTraceVisibility.some((visible) => visible === false)
    ? Object.fromEntries(Object.entries(traceVisibilityLayoutUpdate).filter(([key]) => key.endsWith(".range")))
    : null;
  // Spec 133 D: double-click a plot element to open its settings.
  const plotEditing = usePlotEditing();
  const plotConfig = usePlotToolbarConfig({
    manualRanges: hasManualAxisRanges(plotAxisStyle, homeAxesRef.current),
    homeAxes: () => homeAxesRef.current,
    visibleFit: () => visibleFitRef.current,
    forgetZoom: () => {
      resetPlotViewportForNavigation(false);
      setFrozenY(null);
    },
    familyButtons: familyModebarButtons as unknown as PlotToolbarButton[],
    legendEditable: style.legend_mode !== "outside",
    // The graph div has no CSS height; the figure's layout sizes it. Responsive mode would
    // collapse it to nothing on the first resize (page zoom, the Style panel opening).
    responsive: false,
  });
  // Keep the complete previous figure together while a different scientific request loads.
  // It is display-only. Exports, navigation and styling continue to use the requested result.
  // Spec 123 D3: the wrapper refits Auto axes to the shown samples after a
  // visibility edit and after every later figure update. An axis that carries
  // the user's zoom or a retained viewport keeps it.
  const plotVisibilityLayoutUpdate = useMemo(() => {
    const heldAxes = new Set<string>();
    const remembered = zoom.held();
    // Stacked x axes are matched, and the fit names the bottom one.
    if (remembered.x) heldAxes.add("xaxis").add("xaxis2");
    if (remembered.y) heldAxes.add("yaxis");
    const stackedViewport = stackedViewportRef.current;
    if (stackedViewport?.signature === zoomSignature) {
      if (stackedViewport.x) heldAxes.add("xaxis").add("xaxis2");
      if (stackedViewport.y) heldAxes.add("yaxis");
      if (stackedViewport.y2) heldAxes.add("yaxis2");
      if (stackedViewport.y3) heldAxes.add("yaxis3");
    }
    if (cfg.stacked && activeRefinedResult && refinementLifecycle.displayed?.viewport) heldAxes.add("xaxis").add("xaxis2");
    if (panPresentationActive) heldAxes.add("xaxis").add("xaxis2");
    if (frozenY) heldAxes.add("yaxis");
    return autoFitForUnheldAxes(traceVisibilityLayoutUpdate, heldAxes) as Partial<Plotly.Layout>;
    // The zoom lives in refs; every pointer-driven relayout bumps plotViewportChangeKey.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [traceVisibilityLayoutUpdate, plotViewportChangeKey, zoomSignature,
    cfg.stacked, activeRefinedResult, refinementLifecycle, panPresentationActive, frozenY]);
  const figure = { data: traces, layout, config: plotConfig, traceVisibility,
    traceVisibilityLayoutUpdate: plotVisibilityLayoutUpdate,
    traceVisibilityLayoutKey: `${visibleAutoFitSignature}|${Object.keys(plotVisibilityLayoutUpdate).sort().join(",")}` };
  const previousFigure = useRef<typeof figure>();
  useLayoutEffect(() => {
    if (preparingWindow || calibrationNeeded || (!loadingWithoutResult && !traces.length)) previousFigure.current = undefined;
    else if (!loadingWithoutResult) previousFigure.current = figure;
  });
  const heldFigure = loadingWithoutResult && !preparingWindow && !calibrationNeeded ? previousFigure.current : undefined;
  const explainer = getTimeCapacityExplainer(
    cfg.x_axis,
    cfg.stacked ? (cfg.current_right !== "none" ? cfg.current_right : cfg.current_left) : "none",
    cfg.view,
    cfg.derivative_specific,
    cfg.smoothing_window
  );
  const rememberPlotDiv = (graphDiv: unknown) => {
    const element = graphDiv as HTMLElement;
    plotDivRef.current = element;
    setDisplayGraph(element);
    const next = { width: element.clientWidth, height: layout.height ?? element.clientHeight };
    setPlotSize((current) =>
      current && current.width === next.width && current.height === next.height ? current : next
    );
  };
  const acknowledgePanRender = useCallback(() => {
    if (
      !panActive ||
      !panRequest ||
      !maxAvailableCycle ||
      timeResult.isFetching ||
      timeResult.isPlaceholderData ||
      !timeResult.data
    ) return;
    const ready = timeCapacityBufferOnResponseReady(panSchedulerRef.current, panRequest);
    const decision = timeCapacityBufferOnRendered(ready, panRequest, maxAvailableCycle);
    applyPanDecision(decision);
    if (panLiveWindowRef.current) {
      panVisualUpdateRef.current(panLiveWindowRef.current, panLivePositionRef.current);
    }
  }, [
    applyPanDecision,
    maxAvailableCycle,
    panActive,
    panRequest,
    timeResult.data,
    timeResult.isFetching,
    timeResult.isPlaceholderData,
  ]);
  const applyCommittedCycleRange = useCallback(
    (range: TimeCapacityCycleRange, clearSpecificCycles = false) => {
      setDefaultWindowAnswer((answer) => answer?.session === navigationResetKey
        ? answer : { session: navigationResetKey, adopted: false });
      resetPlotViewportForNavigation(false);
      if (panActiveRef.current) {
        panSettlingWindowRef.current = { ...range };
        panLiveWindowRef.current = { ...range };
        panLivePositionRef.current = range.start;
        panVisualUpdateRef.current(range, range.start);
      }
      // Keep the parent update for the intentional dirty-state semantics, but
      // admit committed data requests latest-wins so rapid buttons cannot
      // cancel every request before one produces a frame.
      scheduleCommittedNavigationRange(range);
      update((s) => {
        const next = timeCapacityConfig(s);
        if (clearSpecificCycles) next.cycles = [];
        next.cycle_start = range.start;
        next.cycle_end = range.end;
        s.computation.time_capacity = next;
      });
    },
    [navigationResetKey, resetPlotViewportForNavigation, scheduleCommittedNavigationRange, update],
  );
  const commitCycleRange = useCallback(
    (range: TimeCapacityCycleRange) => applyCommittedCycleRange(range, false),
    [applyCommittedCycleRange],
  );
  const commitSpecificCycles = useCallback(
    (cycles: number[]) => {
      // Re-entering the displayed selection is an explicit fit action and
      // will not produce a replacement result/layout to reset its axes.
      const sameCycles = cycles.length === cfg.cycles.length &&
        cycles.every((cycle, index) => cycle === cfg.cycles[index]);
      resetPlotViewportForNavigation(sameCycles);
      update((s) => {
        const next = timeCapacityConfig(s);
        next.cycles = cycles;
        if (cycles.length > 0) {
          next.cycle_start = Math.min(...cycles);
          next.cycle_end = Math.max(...cycles);
        }
        s.computation.time_capacity = next;
      });
    },
    [cfg.cycles, resetPlotViewportForNavigation, update],
  );
  const jumpToEarlierCycles = useCallback(
    (range: TimeCapacityCycleRange) => applyCommittedCycleRange(range, true),
    [applyCommittedCycleRange],
  );
  const prepareRefinementReveal = (generation: string) => {
    if (refinementRevealedGenerationRef.current === generation || refinementRevealPendingRef.current === generation) return;
    refinementCrossfadeRef.current?.cancel();
    refinementRevealPendingRef.current = generation;
    refinementCrossfadeRef.current = plotDivRef.current
      ? captureTimeCapacityRefinement(plotDivRef.current, window.matchMedia?.("(prefers-reduced-motion: reduce)").matches ?? false)
      : null;
  };
  const revealCompletedRefinement = (completedData: Plotly.Data[], graphDiv: Readonly<HTMLElement>) => {
    const generation = refinementRevealPendingRef.current;
    if (!active || !activeRefinedResult || generation === null ||
        generation !== refinementLifecycle.generation || activeRefinedResult.request_generation !== generation ||
        completedData !== traces ||
        (graphDiv as HTMLElement & { _fullLayout?: { _replotting?: boolean } })._fullLayout?._replotting) return;
    // react-plotly also calls onUpdate for relayout/restyle events. Only the
    // figure containing this accepted render's actual data may reveal it.
    refinementRevealPendingRef.current = null;
    refinementRevealedGenerationRef.current = generation;
    refinementCrossfadeRef.current?.reveal();
  };

  // The detail request of a completed gesture and, Spec 133 C, of a pan frame nearing the edge
  // of the loaded margin. Continuous time asks for up to one more view width per side, with a
  // point budget that keeps the view as detailed as before. Generations and AbortController
  // keep it latest-wins.
  const panMarginEligible = timeCapacityPanMarginEligible(scientificRenderSpec);
  const requestRefinement = (
    viewport: TimeCapacityViewport,
    viewportSummary: ReturnType<typeof timeCapacityViewportSummaryFromIndex> | null,
    reveal: boolean,
  ) => {
    // A cold box zoom needs the target first. Keep a little pan room
    // and use the normal full margin on the first live pan or wheel frame.
    const shortMargin = reveal && !refinementCoverageRef.current && !cfg.stacked;
    const requestViewport = panMarginEligible
      ? timeCapacityMarginViewport(viewport, viewportSummary?.overview ?? null, shortMargin ? 0.1 : undefined)
      : viewport;
    const requestSummary = requestViewport === viewport
      ? viewportSummary
      : timeCapacityViewportSummaryFromIndex(viewportIndexRef.current, requestViewport);
    const requestWidth = panMarginEligible
      ? timeCapacityMarginViewportWidth(viewportWidth, viewport, requestViewport)
      : viewportWidth;
    const worthwhile = timeCapacityRefinementWorthwhile(viewportSummary?.overview ?? null, viewport);
    const cycleRange = worthwhile ? requestSummary?.padded ?? null : null;
    cancelPendingRefinement();
    const cached = cfg.x_axis === "time" && viewport && cycleRange
      ? detailCacheRef.current.get(currentResultRef.current, compatibilitySignature, requestViewport, cycleRange)
      : null;
    // Spec 133 C: loaded detail that still holds the view stays shown while more loads.
    if (!cached && !(cfg.x_axis === "time" && timeCapacityViewportContains(refinementCoverageRef.current, viewport))) {
      clearDisplayedRefinement();
    }
    const overview = currentResultRef.current;
    if (worthwhile && cycleRange && overview?.data_signature) {
      const generation = refinementLifecycle.beginRequest(viewport);
      const coverage = { ...requestViewport, viewSpan: Math.abs(viewport.max - viewport.min) };
      pendingCoverageRef.current = coverage;
      if (cached) {
        const response = { ...cached, request_generation: generation };
        if (refinementLifecycle.acceptResponse(response, currentResultRef.current, generation, viewport, compatibilitySignature)) {
          if (reveal) prepareRefinementReveal(generation);
          setRefinedResult(response);
          refinementCoverageRef.current = coverage;
        }
        pendingCoverageRef.current = null;
        return;
      }
      // onRelayout is the completed gesture, not pointer motion. Start now;
      // generations and AbortController already provide latest-wins admission.
      const controller = new AbortController();
      refinementAbortRef.current = controller;
      void (async () => {
        // A capacity zoom may need several reads. Until the last one arrives,
        // keep the overview available for display and export.
        const chunks = reveal && cfg.x_axis !== "time" ? timeCapacityRefinementChunks(cycleRange) : [cycleRange];
        let foregroundCached = false;
        try {
          const streamed = await loadTimeCapacityRefinement(
            chunks, overview, generation, controller.signal,
            (chunk) => postTimeCapacity<TimeCapacityRefinementResult>(
              `/api/analyses/${analysisId}/time-capacity/refine`,
              {
                // Analysis-sample visibility remains live render state.
                spec: scientificRenderSpec,
                expected_source_revision: sourceRevision,
                viewport_x_min: requestViewport.min,
                viewport_x_max: requestViewport.max,
                // The overview's own width identifies it; the margin widens only the point budget.
                viewport_width: viewportWidth,
                ...(requestWidth !== viewportWidth ? { detail_width: requestWidth } : {}),
                cycle_start: chunk.start,
                cycle_end: chunk.end,
                origin_cycle_start: cycleRange.start,
                origin_cycle_end: cycleRange.end,
                request_generation: generation,
              },
              { signal: controller.signal },
            ),
          );
          if (!streamed || controller.signal.aborted) return;
          if (!reveal && navigationGestureRef.current && generation === refinementLifecycle.generation) {
            heldRefillRef.current = { response: streamed, generation, viewport, coverage };
            return;
          }
          if (!refinementLifecycle.acceptResponse(
            streamed, currentResultRef.current, generation, viewport, compatibilitySignature,
          )) return;
          if (reveal) prepareRefinementReveal(generation);
          setRefinedResult(streamed);
          refinementCoverageRef.current = coverage;
          if (cfg.x_axis === "time") {
            foregroundCached = detailCacheRef.current.put(streamed, compatibilitySignature, requestViewport, cycleRange);
          }
          // Continuous time already asked for its margin with the view.
          const buffered = panMarginEligible ? null : timeCapacityBufferedRefinementViewport(viewport, viewportSummary?.overview ?? null);
          const bufferedCycles = buffered
            ? timeCapacityViewportSummaryFromIndex(viewportIndexRef.current, buffered).padded
            : null;
          if (foregroundCached && buffered && bufferedCycles && bufferedCycles.end - bufferedCycles.start < 64 && !controller.signal.aborted) {
            // This optional request never holds up publication or replaces
            // the foreground figure. A new gesture cancels it immediately.
            try {
              const response = await postTimeCapacity<TimeCapacityRefinementResult>(
                `/api/analyses/${analysisId}/time-capacity/refine`,
                { spec: scientificRenderSpec, expected_source_revision: sourceRevision, viewport_x_min: buffered.min, viewport_x_max: buffered.max,
                  viewport_width: viewportWidth, cycle_start: bufferedCycles.start, cycle_end: bufferedCycles.end,
                  origin_cycle_start: cycleRange.start, origin_cycle_end: cycleRange.end,
                  request_generation: generation },
                { signal: controller.signal },
              );
              if (!controller.signal.aborted && refinementLifecycle.generation === generation &&
                  response.data_signature === currentResultRef.current?.data_signature) {
                detailCacheRef.current.put(response, compatibilitySignature, buffered, bufferedCycles);
              }
            } catch { /* Optional resident margin: the foreground result remains valid. */ }
          }
        } catch {
          // No partial result was displayed. Retain the complete view and
          // the request identity so failures do not cause a tight retry loop.
        } finally {
          if (refinementAbortRef.current === controller) refinementAbortRef.current = null;
          if (pendingCoverageRef.current === coverage) pendingCoverageRef.current = null;
        }
      })();
    }
  };

  // A quality edit replaces the overview identity but keeps the user's
  // axes. Refill that one remembered time viewport when the new result
  // arrives, without treating any Plotly redraw as another gesture.
  const priorDensity = useRef<string | null>(null);
  useEffect(() => {
    if (!active || !adaptive || timeResult.isPlaceholderData || !queryResult || queryResult !== currentResult) return;
    const density = JSON.stringify([viewportWidth, requestCfg.max_points_per_cell]);
    const changed = priorDensity.current !== null && priorDensity.current !== density;
    priorDensity.current = density;
    if (!changed || !zoom.held().x || !timeCapacityRefinementCanSchedule(active, scientificRenderSpec)) return;
    const axis = (plotDivRef.current as { _fullLayout?: { xaxis?: { range?: number[] } } } | null)?._fullLayout?.xaxis;
    if (!axis?.range || axis.range.length !== 2 || !axis.range.every(Number.isFinite)) return;
    const view = { min: Math.min(...axis.range), max: Math.max(...axis.range) };
    const summary = timeCapacityViewportSummaryFromIndex(viewportIndexRef.current, view);
    if (timeCapacityRefinementWorthwhile(summary?.overview ?? null, view)) requestRefinement(view, summary, true);
  }, [active, adaptive, viewportWidth, requestCfg.max_points_per_cell, queryResult, currentResult, timeResult.isPlaceholderData]);

  // Spec 133 C: each frame of a pan or wheel zoom in Continuous time. Detail the view has left
  // gives way to the overview (never a gap), and more is asked for near the loaded edge.
  // Stacked plots wait for the gesture to end: matched axes cannot keep a live view across
  // a figure update (no uirevision).
  const handleNavigationFrame = (ranges: NavigationRanges) => {
    const x = ranges.xaxis;
    if (!x || !panMarginEligible || cfg.stacked || heldFigure) return;
    // Cleared by the settled relayout of this gesture, which always carries x.
    navigationGestureRef.current = true;
    if (cyclePreviewRange || previewQueryRange || !timeCapacityRefinementCanSchedule(active, scientificRenderSpec)) return;
    const view = { min: Math.min(x[0], x[1]), max: Math.max(x[0], x[1]) };
    const overview = viewportIndexRef.current?.overview ?? null;
    const waiting = pendingCoverageRef.current ?? heldRefillRef.current?.coverage ?? null;
    const decision = timeCapacityPanMarginDecision(view, refinementCoverageRef.current, waiting, overview);
    if (decision.showOverview && refinedResult) clearDisplayedRefinement();
    // Use the first eligible wheel frame for a cold zoom. Do not restart
    // pending work on every animation frame (settlement checks the target).
    if (!decision.refill && (refinementCoverageRef.current || waiting)) return;
    const summary = timeCapacityViewportSummaryFromIndex(viewportIndexRef.current, view);
    if (!timeCapacityRefinementWorthwhile(summary?.overview ?? null, view)) return;
    requestRefinement(view, summary, false);
  };

  const handlePlotRelayout = (event: Readonly<Plotly.PlotRelayoutEvent>) => {
    const pointerDriven = zoom.onRelayout(event);
    updatedRange.onRelayout(event);
    if (pointerDriven) zoomMotion.current?.play();
    if (pointerDriven) setPlotViewportChangeKey((current) => current + 1);
    const relayout = event as Record<string, unknown>;
    const axisPrefixes = cfg.stacked ? ["xaxis", "xaxis2"] : ["xaxis"];
    const readRange = (prefix: string): TimeCapacityViewport | null => {
      const direct = relayout[`${prefix}.range`];
      if (Array.isArray(direct) && direct.length >= 2) {
        const min = Number(direct[0]);
        const max = Number(direct[1]);
        return Number.isFinite(min) && Number.isFinite(max) ? { min, max } : null;
      }
      const min = Number(relayout[`${prefix}.range[0]`]);
      const max = Number(relayout[`${prefix}.range[1]`]);
      return Number.isFinite(min) && Number.isFinite(max) ? { min, max } : null;
    };
    const viewport = axisPrefixes.map(readRange).find((value) => value !== null) ?? null;
    const yViewport = cfg.stacked ? readRange("yaxis") : null;
    if (axisPrefixes.some((prefix) => relayout[`${prefix}.autorange`] === true)) {
      if (pointerDriven && plotTraceVisibility.some((visible) => visible === false)) {
        // Spec 123 D3: Plotly's autoscale counts hidden (opacity 0) samples.
        const fit = Object.fromEntries(Object.entries(traceVisibilityLayoutUpdate).filter(([key]) => key.endsWith(".range")));
        const div = plotDivRef.current;
        if (div && Object.keys(fit).length) {
          requestAnimationFrame(() => {
            if (plotDivRef.current === div) void Promise.resolve(PlotlyLib.relayout(div as never, fit as never)).catch(() => undefined);
          });
        }
      }
      if (pointerDriven) {
        stackedViewportRef.current = null;
        setPlotViewportCycleRange(null);
        cancelPendingRefinement();
            clearDisplayedRefinement();
      }
    } else {
      if (pointerDriven && cfg.stacked && (viewport || yViewport || readRange("yaxis2") || readRange("yaxis3"))) {
        const previous = stackedViewportRef.current?.signature === zoomSignature
          ? stackedViewportRef.current
          : null;
        // Preserve the opposite panel too. A refinement can replace all its data
        // and Plotly has no uirevision for this matched-axis layout.
        const drawn = (plotDivRef.current as { _fullLayout?: Record<string, { range?: number[] }> } | null)?._fullLayout;
        const keep = (name: string, prior?: [number, number]): [number, number] | undefined => {
          const changed = readRange(name);
          if (changed) return [changed.min, changed.max];
          const range = drawn?.[name]?.range;
          return prior ?? (viewport && range?.length === 2 && range.every(Number.isFinite)
            ? [range[0], range[1]] : undefined);
        };
        stackedViewportRef.current = {
          signature: zoomSignature, secondarySignature,
          x: viewport ? [viewport.min, viewport.max] : previous?.x,
          y: keep("yaxis", previous?.y),
          y2: keep("yaxis2", previous?.y2),
          y3: keep("yaxis3", previous?.y3),
        };
      }
      const viewportSummary = pointerDriven && viewport
        ? timeCapacityViewportSummaryFromIndex(viewportIndexRef.current, viewport)
        : null;
      const visibleCycleRange = viewportSummary?.visible ?? null;
      if (pointerDriven && viewport) {
        setPlotViewportCycleRange((current) =>
          current?.start === visibleCycleRange?.start && current?.end === visibleCycleRange?.end
            ? current
            : visibleCycleRange,
        );
      }
      // Spec 133 C: the gesture has ended; show a refill that landed during it if it holds the view.
      navigationGestureRef.current = false;
      const held = heldRefillRef.current;
      heldRefillRef.current = null;
      if (
        held && pointerDriven && viewport &&
        timeCapacityViewportContains(held.coverage, viewport) &&
        refinementLifecycle.acceptResponse(held.response, currentResultRef.current, held.generation, held.viewport, compatibilitySignature)
      ) {
        setRefinedResult(held.response);
        refinementCoverageRef.current = held.coverage;
      }
      // Plotly emits relayout events while React replaces a refined figure.
      // Only a user gesture may start another refinement; otherwise each
      // response can schedule its own successor and lock up a large analysis.
      if (
        pointerDriven &&
        !cyclePreviewRange &&
        !previewQueryRange &&
        timeCapacityRefinementCanSchedule(active, scientificRenderSpec)
      ) {
        const previousViewport = refinementLifecycle.requestedViewport;
        const sameViewport =
          viewport !== null &&
          previousViewport !== null &&
          Math.abs(viewport.min - previousViewport.min) < 1e-9 &&
          Math.abs(viewport.max - previousViewport.max) < 1e-9;
        if (viewport && !sameViewport) {
          // Spec 133 C: a pan or zoom that stays inside the loaded margin, or inside the margin
          // of the request already on its way, needs no request; restarting that request would
          // leave short successive gestures without detail.
          const overview = viewportSummary?.overview ?? null;
          const served = panMarginEligible && (
            timeCapacityMarginServes(refinementCoverageRef.current, viewport, overview) ||
            timeCapacityMarginServes(pendingCoverageRef.current, viewport, overview)
          );
          if (!served) {
            requestRefinement(viewport, viewportSummary, true);
          }
        }
      }
    }
    if (style.legend_mode === "outside") return;
    const point = draggedLegendPoint(event);
    if (!point) return;
    updatePlotStyle((next) => {
      next.legend_mode = "inside";
      next.legend_inside_position = "custom";
      next.legend_custom_x = point.x;
      next.legend_custom_y = point.y;
    });
  };

  const completeTimeCapacityProfile = () => {
    if (!profileRequest || !profileResultIsCurrent) return;
    // react-plotly.js invokes onInitialized/onUpdate after the underlying
    // newPlot/react promise completes. The callback is therefore the Plotly
    // boundary; the identity guard prevents an obsolete callback from closing
    // a newer range request.
    timeCapacityPerformanceProfiler.plotlyComplete(profileRequest.requestId);
  };

  const handleDataExport = async (
    baseName: string,
    exportStyle: PlotStyle = style,
    scope: PlotDataExportScope = "full_series",
  ) => {
    if (!currentResult || selectedVoltageUnavailable || exportTraces.length === 0 || dataExporting) return;
    const requestedSignature = dataSignature;
    const requestedVoltageChannels = requestCfg.voltage_channels;
    const requestedSourceDataIdentity = voltageChannelDataIdentity(currentResult);
    const exportSpec = timeCapacityDataExportSpec(spec, timeCapacityConfig(spec), scope);
    const livePlotXRange = (() => {
      if (scope !== "plot_range") return null;
      const range = (
        plotDivRef.current as unknown as {
          _fullLayout?: { xaxis?: { range?: unknown[] } };
        } | null
      )?._fullLayout?.xaxis?.range;
      if (!Array.isArray(range) || range.length < 2) return null;
      const first = Number(range[0]);
      const second = Number(range[1]);
      return Number.isFinite(first) && Number.isFinite(second)
        ? ([first, second] as const)
        : null;
    })();
    const exportStarted = performance.now();
    const exportTimings: Record<string, number> = {};
    let saveStarted: number | null = null;
    const markExportStage = (name: string, started: number) => {
      exportTimings[name] = performance.now() - started;
    };
    const exportFormat = exportStyle.data_export_format.toUpperCase();
    setDataExportFormat(exportStyle.data_export_format);
    setDataExportStage("requesting");
    setDataExporting(true);
    try {
      const exportConfig = timeCapacityConfig(exportSpec);
      const shadedExport = shadeDrivers(exportSpec).length > 0;
      const nativePlan =
        !shadedExport && (exportStyle.data_export_format === "csv" || exportStyle.data_export_format === "parquet")
          && (exportConfig.time_unit !== "d" || await supportsDayCoordinates())
          ? timeCapacityNativeExportPlan(
              currentResult,
              exportSpec,
              exportConfig,
              currentPlotStyle(exportSpec, "time_capacity"),
            )
          : null;
      if (scope === "plot_range" && livePlotXRange === null) {
        throw new Error("The current plot range is unavailable. Please reset or adjust the plot and try again.");
      }
      if (nativePlan !== null) {
        const requestStarted = performance.now();
        const blob = await postBlob(
          `/api/analyses/${analysisId}/time-capacity/export`,
          {
            spec: exportSpec,
            expected_source_revision: sourceRevision,
            viewport_width: viewportWidth,
            format: exportStyle.data_export_format,
            data_precision: exportStyle.data_precision,
            decimal_separator: exportStyle.data_decimal_separator,
            delimiter: exportStyle.data_delimiter,
            x_range: livePlotXRange,
            row_stride: normalizedRowStride(exportStyle.data_row_stride ?? 1),
            plan: nativePlan,
          },
        );
        markExportStage("native_request_and_format_ms", requestStarted);
        if (
          !timeCapacityExportMatchesRequest(
            dataSignatureRef.current,
            requestedSignature,
            voltageChannelRef.current,
            requestedVoltageChannels,
            currentResult,
            requestedSourceDataIdentity,
          )
        ) {
          throw new Error("The plot changed while the full-resolution export was prepared. Please try again.");
        }
        setDataExportStage("saving");
        saveStarted = performance.now();
        await downloadBlob(blob, `${baseName}.${exportStyle.data_export_format}`);
        markExportStage("save_ms", saveStarted);
        markExportStage("total_ms", exportStarted);
        if (import.meta.env.DEV) {
          console.debug("[Time/Capacity data export]", {
            format: exportFormat,
            scope,
            path: "native_file",
            bytes: blob.size,
            ...exportTimings,
          });
        }
        return;
      }
      const requestStarted = performance.now();
      const fullResult = await postTimeCapacity<TimeCapacityResult>(
        `/api/analyses/${analysisId}/time-capacity`,
        {
          spec: exportSpec,
          expected_source_revision: sourceRevision,
          ...timeCapacityExportOptions(viewportWidth),
        }
      );
      markExportStage("full_request_ms", requestStarted);
      if (
        !timeCapacityExportMatchesRequest(
          dataSignatureRef.current,
          requestedSignature,
          voltageChannelRef.current,
          requestedVoltageChannels,
          fullResult,
          requestedSourceDataIdentity
        )
      ) {
        throw new Error("The plot changed while the full-resolution export was prepared. Please try again.");
      }
      if (exportConfig.view !== "charge_balance" && voltageChannelsUnavailable(requestedVoltageChannels, fullResult.voltage_channels)) {
        const unavailableChannel = requestedVoltageChannels.find((channel) =>
          voltageChannelsUnavailable([channel], fullResult.voltage_channels),
        );
        throw new Error(
          unavailableChannel
            ? voltageChannelUnavailableMessage(unavailableChannel)
            : "A selected voltage quantity is unavailable for the current selection.",
        );
      }
      const columnStarted = performance.now();
      const directColumns = shadedExport ? null : consecutiveTimeCapacityExportColumns(
        fullResult,
        exportSpec,
        exportConfig,
        currentPlotStyle(exportSpec, "time_capacity"),
        livePlotXRange,
      );
      let traceCount = 0;
      let columns = directColumns;
      if (columns === null) {
        const traceStarted = performance.now();
        const fullTraces = timeCapacityTracesForResult(fullResult, exportSpec, false, false, true, true);
        traceCount = fullTraces.length;
        markExportStage("trace_build_ms", traceStarted);
        columns = tracesToColumns(fullTraces, layout, livePlotXRange);
      }
      columns = strideColumns(columns, normalizedRowStride(exportStyle.data_row_stride ?? 1));
      markExportStage("column_build_ms", columnStarted);
      if (columns.length === 0) {
        throw new Error("No data is available for the selected voltage quantity.");
      }
      const fileStarted = performance.now();
      await downloadDataExport(
        columns,
        exportStyle,
        baseName,
        (stage) => {
          setDataExportStage(stage);
          if (stage === "saving") {
            markExportStage("formatting_ms", fileStarted);
            saveStarted = performance.now();
          }
        },
      );
      if (saveStarted !== null) markExportStage("save_ms", saveStarted);
      markExportStage("file_and_save_ms", fileStarted);
      markExportStage("total_ms", exportStarted);
      if (import.meta.env.DEV) {
        console.debug("[Time/Capacity data export]", {
          format: exportFormat,
          scope,
          path: directColumns === null ? "plotly_traces" : "direct_columns",
          trace_count: traceCount,
          column_count: columns.length,
          row_count: columns.reduce((max, column) => Math.max(max, column.values.length), 0),
          ...exportTimings,
        });
      }
    } catch (e) {
      notifications.show({ message: e instanceof Error ? e.message : "Data export failed.", color: "red" });
    } finally {
      setDataExporting(false);
      setDataExportStage(null);
      setDataExportFormat(null);
    }
  };

  const statusFormat = (dataExportFormat ?? style.data_export_format).toUpperCase();
  const dataExportStatus =
    dataExportStage === "requesting"
      ? `Preparing full-resolution ${statusFormat}…`
      : dataExportStage === "formatting"
        ? `Creating ${statusFormat} file…`
        : dataExportStage === "saving"
          ? `Saving ${statusFormat} file…`
          : undefined;

  /**
   * Spec 123 D8: an image export redraws the shown x range from the recorded
   * rows at the output image's resolution, not from the screen's overview.
   * Returns null when the detail cannot be loaded; the caller then uses the
   * data on screen and says so.
   */
  const fullDetailExportTraces = async (pixelWidth: number): Promise<Plotly.Data[] | null> => {
    if (!plotExportReady || !plotDivRef.current || selectedVoltageUnavailable) throw new Error("Wait for the current plot before exporting.");
    if (analysisId == null) return null;
    const fullLayout = (plotDivRef.current as unknown as {
      _fullLayout?: Record<string, { range?: unknown[]; type?: string } | undefined>;
    } | null)?._fullLayout;
    const axis = fullLayout?.[cfg.stacked ? "xaxis2" : "xaxis"] ?? fullLayout?.xaxis;
    const range = axis?.type !== "log" && Array.isArray(axis?.range) && axis.range.length === 2 &&
      axis.range.every((value) => typeof value === "number" && Number.isFinite(value))
      ? [axis.range[0] as number, axis.range[1] as number]
      : null;
    try {
      const detail = await postTimeCapacity<TimeCapacityResult>(
        `/api/analyses/${analysisId}/time-capacity/figure`,
        {
          spec: scientificRenderSpec,
          expected_source_revision: sourceRevision,
          x_range: range,
          max_points_per_cell: timeCapacityExportPointBudget(pixelWidth, currentResult?.cell_traces?.length ?? 1),
        },
      );
      const imageResult = range && plotResult && renderCfg.x_axis === "time" && renderCfg.display_mode === "consecutive"
        ? includeOffscreenLegendRows(detail, plotResult, range) : detail;
      const traces = timeCapacityTracesForResult(imageResult, renderSpec);
      return traces.length ? traces : null;
    } catch (error) {
      if ((error as { status?: number } | null)?.status === 409) throw error;
      return null;
    }
  };



  /**
   * The preview is the real plot: the same trace and layout builders, called
   * with the draft overrides applied. Rebuilding a simplified version here
   * would let the preview drift from the result.
   */
  const buildSeriesPreview = useCallback(
    (draft: { overrides: Record<string, SeriesStyleOverride>; rules: SeriesStyleRule[]; styleOverlay?: Partial<PlotStyle> }) => {
      if (!currentResult || selectedVoltageUnavailable) {
        return { data: [] as Plotly.Data[], layout: {} as Partial<Plotly.Layout> };
      }
      // A shallow spec with only the scoped style swapped. structuredClone here
      // copied the whole selection, protocol segments and saved-plot state on
      // every keystroke, for the sake of two fields.
      const draftSpec: AnalysisSpec = {
        ...renderSpec,
        presentation: {
          ...renderSpec.presentation,
          plot_styles: {
            ...(renderSpec.presentation.plot_styles ?? {}),
            time_capacity: {
              ...currentPlotStyle(renderSpec, "time_capacity"),
              ...(draft.styleOverlay ?? {}),
              series_overrides: draft.overrides,
              series_rules: draft.rules,
            },
          },
        },
      };
       const data = decimatePreviewTraces(timeCapacityTracesForResult(currentResult, draftSpec));
       return { data: liveCycleShadeTraces(data), layout: timeCapacityLayout(currentResult, draftSpec, data) };
     },
     [currentResult, renderSpec, selectedVoltageUnavailable],
   );

  const outOfWindowNotice = useMemo(
    () =>
      computeTimeCapacityOutOfWindowNotice({
        spec: renderSpec,
        config: renderCfg,
        selectedCellCycles,
        viewportCycleRange: plotViewportCycleRange,
        maxAvailableCycle,
        result: currentResult,
      }),
    [
      currentResult,
      maxAvailableCycle,
      plotViewportCycleRange,
      renderCfg,
      renderSpec,
      selectedCellCycles,
    ],
  );
  const negativeCycle = active ? negativeTimeOriginCycle(renderCfg, visibleXAxisExtent?.[0]) : null;
  const activeOutOfWindow = active && !loadingWithoutResult ? outOfWindowNotice : null;
  const activeBalanceEnd = active && !loadingWithoutResult ? incompleteBalance : [];
  const titleNotice =
    negativeCycle === null && activeOutOfWindow === null && activeBalanceEnd.length === 0 ? null : (
      <Group gap={6} wrap="nowrap">
        <BalanceEndNotice badges={activeBalanceEnd} />
        <NegativeTimeNotice key={`${plotKey}:neg`} cycle={negativeCycle} />
        <OutOfWindowCellsNotice
          key={`${plotKey}:oow`}
          info={activeOutOfWindow}
          onJumpToRange={jumpToEarlierCycles}
        />
      </Group>
    );

  return (
    <Group align="stretch" wrap="nowrap">
      <Paper
        p="sm"
        withBorder
        style={{ minHeight: 590, position: "relative", flex: 1, minWidth: 520, overflow: "hidden" }}
      >
        {/* spinner only when there is nothing to show yet — background
            refetches of cached data keep the subtle opacity dim instead */}
        <LoadingOverlay
          visible={!waitingForRange && timeResult.isFetching && traces.length === 0 && !timeResult.isLoading && !heldFigure && !calibrationNeeded}
          overlayProps={{ blur: 1.5, backgroundOpacity: 0.18 }}
          loaderProps={{ size: "sm" }}
        />
        <PlotHeader
          titleNotice={titleNotice}
          analysisTitle={analysisTitle}
          tabName="Time / capacity"
          plotName={plotName}
          subtitle={subtitle}
          quantityName={
             cfg.view === "voltage_current"
               ? `${voltageChannelSelectionLabel(cfg.voltage_channels, currentResult?.voltage_channels)}${cfg.stacked ? " and current" : ""}`
              : cfg.view === "charge_balance" ? balanceAxisTitle(cfg.balance) : cfg.view === "dqdv"
                ? "dQ/dV"
                : "dV/dQ"
          }
          xAxisName={
            cfg.view === "charge_balance" ? timeCapacityXAxisTitle(cfg) : cfg.x_axis === "time"
              ? `Time (${cfg.time_unit})`
              : cfg.x_axis === "capacity_mah_g"
                ? "Specific capacity (mAh/g)"
                : cfg.x_axis === "capacity_mah_cm2"
                  ? "Areal capacity (mAh/cm²)"
                  : "Capacity (mAh)"
          }
          sampleSummary={`${spec.selection.entries.length} ${
            spec.selection.entries.length === 1 ? "sample" : "samples"
          }`}
          explainer={explainer}
          onEditLegend={() => plotEditing.plotEditing.onEdit({ kind: "legend" })}
          imageTraces={exportTraces}
          pngTraces={exportInteractiveTraces}
          loadDetail={fullDetailExportTraces}
          onDataExport={handleDataExport}
          dataExportScopeEnabled
          style={style}
          viewSize={plotSize}
          layout={layout}
          canExport={canPublish && !panActive && !selectedVoltageUnavailable && !dataExporting && exportTraces.length > 0}
          dataExporting={dataExporting}
          dataExportStatus={dataExportStatus}
          canPlotExport={canPublish && plotExportReady && !dataExporting}
          edited={edited}
          onNewPlot={onNewPlot}
          newPlotEnabled={newPlotEnabled}
          manualZoom={heldFigure ? undefined : { pending: zoom.pending, style, layout, reset: () => resetPlotViewportForNavigation(false), setStyle: updatePlotStyle }}
          onUpdatePlot={onUpdatePlot}
          updatePlotEnabled={canPublish && updatePlotEnabled}
          updatePlotLabel={updatePlotLabel}
        />
        {timeCapacityUsesContinuousTime(cfg) ? (
          <Text size="xs" c="dimmed">
            Cycle navigation is disabled in Continuous mode. Use the x-axis range to select test time.
          </Text>
        ) : <TimeCapacityCycleNavigation
          config={cfg.cycle_end == null && !cfg.cycles.length
            ? { ...cfg, cycle_end: maxAvailableCycle } : cfg}
          maxAvailableCycle={maxAvailableCycle}
          viewportCycleRange={plotViewportCycleRange}
          isVirgin={isVirginNavigation && !defaultWindowAdopted}
          preparingRange={waitingForRange}
          defaultExtentReady={extentConfirmed}
          navigationResetKey={navigationResetKey}
          viewportChangeKey={plotViewportChangeKey}
          onCommitRange={commitCycleRange}
          onCommitSpecificCycles={commitSpecificCycles}
          onResetViewport={resetPlotViewportForNavigation}
          onPreviewRangeChange={handleCyclePreviewRange}
          onWarmRange={panningEnabled ? setPanWarmRange : undefined}
          spec={spec}
        />}
        {timeResult.isError && (
          <Alert color="red" title="Time/capacity request failed">
            <Group justify="space-between" align="center" gap="sm" wrap="nowrap">
              <Text size="sm">
                {timeResult.error instanceof TypeError &&
                /failed to fetch|networkerror/i.test(timeResult.error.message)
                  ? "Could not reach the local analysis service. The plot will retry when you ask it to."
                  : (timeResult.error as Error).message || "Time/capacity compute failed"}
              </Text>
              <Button
                size="compact-xs"
                style={{ flexShrink: 0 }}
                variant="light"
                loading={timeResult.isFetching}
                onClick={() => void timeResult.refetch()}
              >
                Retry
              </Button>
            </Group>
          </Alert>
        )}
        {missingCalibration.length > 0 && missingCalibration.length < balanceCells.length && <Text size="xs" c="dimmed">
          Set a starting SOC and a capacity reference for {missingCalibration.map(trace => trace.cell_name).join(", ")}.
        </Text>}
         {calibrationNeeded ? (
          <Center h={500}><Text size="sm" c="dimmed">
            Enter a starting SOC and a capacity reference for the Cell to see its estimated SOC.
          </Text></Center>
         ) : loadingWithoutResult && !heldFigure ? (
          // Hold the space silently until the load is slow enough to mention.
          <Center h={500}>
            {showComputeProgress ? (
              <ComputeProgress job={computeJob.data ?? undefined} label="Preparing time/capacity plot" />
            ) : null}
          </Center>
         ) : !heldFigure && !traces.length && (timeResult.isError || currentResult?.badges.some(b => b.kind === "sample_unavailable")) ? <Center h={500} /> : traces.length === 0 && !heldFigure ? (
           <Center h={500}>
             <Text size="sm" c="dimmed">
               {cfg.view === "charge_balance"
                 ? cfg.balance?.unit === "soc" && currentResult?.cell_traces.some(trace => trace.balance_reference_mah == null || trace.balance_start_soc_pct == null)
                   ? "Enter a starting SOC and a capacity reference for the Cell to see its estimated SOC."
                   : "No recorded charge balance is available for the selected Cells and cycles."
                 : cfg.voltage_channels.length === 0
                 ? "Select at least one voltage quantity to plot."
                 : selectedVoltageUnavailable
                 ? voltageChannelsUnavailableMessage(cfg.voltage_channels, currentResult?.voltage_channels)
                 : overlapEmptyMessage(currentResult, spec, cfg) ?? "Add cells or replicates, then choose cycles to plot raw voltage and current."}
             </Text>
          </Center>
        ) : (
          <Box
            ref={containerRef}
            onWheelCapture={() => zoomMotion.current?.cancel()}
            onPointerDownCapture={(event) => {
              if ((event.target as Element).closest("[data-updated-range]")) return;
              zoomMotion.current?.cancel();
              cancelRefinementReveal();
              zoomMotion.current = !heldFigure && !cfg.stacked && cfg.x_axis === "time" && cfg.view === "voltage_current"
                ? armTimeZoom(plotDivRef.current, event.nativeEvent) : null;
              zoom.armOnPointerDown();
            }}
            data-tc-fit-y-hint={yOutOfView ? "on" : undefined}
            aria-busy={Boolean(heldFigure || (previousRange && timeResult.isFetching))}
            style={{
              width: "100%",
              minWidth: 0,
              position: "relative",
            }}
          >
            {yOutOfView && (
              /* Plotly owns the modebar DOM, so the highlight is applied by
                 selector rather than by prop. Scoped to this card. */
              <style>{`
                [data-tc-fit-y-hint="on"] .modebar-btn[data-title="Fit Y axis to visible data"] {
                  background: var(--mantine-color-yellow-light, rgba(250, 176, 5, 0.15));
                  border-radius: 4px;
                }
                [data-tc-fit-y-hint="on"] .modebar-btn[data-title="Fit Y axis to visible data"] .icon path {
                  fill: var(--mantine-color-yellow-6, #fab005) !important;
                }
              `}</style>
            )}
            {(heldFigure || previousRange) && (
              <Badge role="status" variant="light" color={timeResult.isError ? "yellow" : "blue"}
                pos="absolute" top={0} right="sm" style={{ zIndex: 1, pointerEvents: "none" }}>
                {timeResult.isError ? "Showing previous plot" : "Updating plot…"}
              </Badge>
            )}
            <Box {...(heldFigure ? { inert: "" } : {})} style={{ opacity: heldFigure ? 0.55 : 1 }}>
              <Plot
                entrance
                {...(heldFigure ?? figure)}
                navigation={{ ...ANALYSIS_PLOT_NAVIGATION, armUserZoom: zoom.armOnPointerDown, onFrame: handleNavigationFrame,
                  onBoxCancel: () => { zoom.disarm(); zoomMotion.current?.cancel(); } }}
                editing={plotEditing.plotEditing}
                legendStyle={style}
                onLegendMove={(x, y) => update((draft) => writeScopedStyle(draft, "time_capacity", (next) => {
                  next.legend_mode = "inside";
                  next.legend_inside_position = "custom";
                  next.legend_custom_x = x;
                  next.legend_custom_y = y;
                }))}
                onReferenceLabelMove={(moves) => update((draft) => writeScopedStyle(draft, "time_capacity", (next) => applyReferenceLabelMoves(next, moves)))}
                style={{ width: "100%" }}
                onRelayout={heldFigure ? undefined : handlePlotRelayout}
                onInitialized={(_, graphDiv) => {
                  rememberPlotDiv(graphDiv);
                  syncPlotSize();
                  completeTimeCapacityProfile();
                  acknowledgePanRender();
                }}
                onUpdate={(figure, graphDiv) => {
                  rememberPlotDiv(graphDiv);
                  syncPlotSize();
                  completeTimeCapacityProfile();
                  acknowledgePanRender();
                  revealCompletedRefinement(figure.data, graphDiv);
                }}
                onPurge={cancelRefinementReveal}
                onError={cancelRefinementReveal}
              />
            </Box>
            {updatedRange.notice}
            {yOutOfView && (
              <Alert color="yellow" variant="light" mt="xs" p="xs" role="status">
                <Group gap="xs" justify="space-between" wrap="nowrap">
                  <Text size="xs" style={{ lineHeight: 1.35 }}>
                    Some data is outside the current Y range.
                  </Text>
                  <Button size="compact-xs" variant="light" color="yellow" onClick={fitYAxis}>
                    Fit Y axis
                  </Button>
                </Group>
              </Alert>
            )}
          </Box>
        )}
      </Paper>
      <PlotStylePanel
        editRequest={plotEditing.editRequest}
        onEditSelectionEnd={plotEditing.clearEditSelection}
        opened={stylePanelOpen}
        spec={spec}
         result={currentResult}
        update={update}
        onToggle={() => setStylePanelOpen((open) => !open)}
        axisScope="time_capacity"
        plotKey={plotKey ?? `analysis:${analysisId}:time_capacity`}
        buildSeriesPreview={buildSeriesPreview}
        cycleShadingSupported={cycleShadingSupported(cfg.view, cfg.x_axis)}
        availableCycleMaximum={maxAvailableCycle}
        timeCapacityStacked={cfg.stacked}
        yTitlePlaceholder={cfg.view === "charge_balance" ? balanceAxisTitle(cfg.balance)
          : voltageChannelSelectionLabel(cfg.voltage_channels, currentResult?.voltage_channels)}
      />
    </Group>
  );
}

export const TimeCapacityPlotCard = memo(TimeCapacityPlotCardView);

/** Per-tab draft card with the same thumbnail pipeline as saved plots. */

