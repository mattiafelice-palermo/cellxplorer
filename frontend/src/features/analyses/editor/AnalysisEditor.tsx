import { SampleStyleProvider, SampleSwatch } from "./plotting/SampleSwatch";
import { analysisHealth, postTimeCapacity } from "../../../api";
import { AnalysisSourceLimitations } from "../../../components/AnalysisSourceLimitations";
import { SourceAvailabilityNotices } from "./SourceAvailabilityNotices";
import { isSourceNoticeKind } from "./policies/sourceAvailabilityNotice";
import { SelectInitialTitleInput } from "../SelectInitialTitleInput";
import { RetainedAnalysisPanel, useAnalysisFamilyRetention } from "./RetainedAnalysisPanel";
// Analysis editor. An analysis owns the sample set; saved plots store reusable
// views of that set: settings plus hidden/shown sample state.
import {
  Accordion,
  ActionIcon,
  Alert,
  Badge,
  Box,
  Button,
  Center,
  Checkbox,
  Collapse,
  ColorInput,
  Divider,
  Group,
  Loader,
  LoadingOverlay,
  Menu,
  Modal,
  MultiSelect,
  NumberInput,
  Paper,
  Popover,
  Progress,
  ScrollArea,
  Select,
  SegmentedControl,
  Stack,
  Switch,
  Table,
  Tabs,
  Text,
  Textarea,
  TextInput,
  Tooltip,
  UnstyledButton,
  VisuallyHidden,
  useComputedColorScheme,
  useMantineTheme,
} from "@mantine/core";
import { modals } from "@mantine/modals";
import { notifications } from "@mantine/notifications";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  IconActivity,
  IconArrowsSort,
  IconArrowUp,
  IconBolt,
  IconChartLine,
  IconStack2,
  IconCheckbox,
  IconChevronDown,
  IconChevronUp,
  IconChevronRight,
  IconClock,
  IconCopy,
  IconDatabase,
  IconDownload,
  IconEye,
  IconEyeOff,
  IconColumns3,
  IconFilter,
  IconFolder,
  IconFolderPlus,
  IconGauge,
  IconGripVertical,
  IconInfoCircle,
  IconLayersIntersect,
  IconPlus,
  IconRefresh,
  IconSearch,
  IconSettings,
  IconSquare,
  IconSquareCheck,
  IconSquareMinus,
  IconMoon,
  IconSun,
  IconSunset,
  IconTable,
  IconTrash,
  IconX,
} from "@tabler/icons-react";
import {
  Fragment,
  memo,
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type ComponentProps,
  type CSSProperties,
  type MouseEvent as ReactMouseEvent,
  type PointerEvent as ReactPointerEvent,
  type ReactNode,
} from "react";
import { useSearchParams } from "react-router-dom";

import {
  AnalysisFull,
  AnalysisSpec,
  AnalysisTabKey,
  ANALYSIS_TAB_KEYS,
  Badge as ApiBadge,
  type SourceCheckJob,
  CellMetrics,
  AnalysisSummary,
  CellSummary,
  ComputeResult,
  del,
  FolderNode,
  get,
  post,
  put,
  PlotAspectRatioKey,
  PlotExportFormat,
  ProtocolFamilyGroup,
  ProtocolSegment,
  ReplicateGroupSummary,
  SavedAnalysisPlot,
  SelectionEntry,
  PlotStyle,
  PlotStylePresetSettings,
  TimeCapacityResult,
  Tree,
} from "../../../api";
import {
  clearAnalysisQueryCache,
  invalidateAnalysisQueries,
  refreshPersistedAnalysisQueries,
} from "../workspace/analysisQueryCache";
import {
  clearAnalysisWorkspaceEditorState,
  getAnalysisWorkspaceEditorState,
  isAnalysisWorkspaceViewActive,
  setAnalysisWorkspaceEditorState,
} from "../workspace/analysisWorkspace";
import {
  buildCommitSavedPlotSpec,
  buildDiscardEditedSavedPlotSpec,
  buildDiscardNewPlotSpec,
  buildStablePersistSpec,
  captureNormalWorkspace,
  draftAsSavedPlot,
  draftPlotFromWorkspace,
  analysisTabRequiresPlotSession,
  plotSessionBelongsToTab,
  resolveColdOpenWorkspace,
  savedPlotFromDraftSource,
  shouldRunLivePlotCompute,
  stripDraftPlots,
  type DraftSaveSource,
  type NormalWorkspaceSnapshot,
} from "./policies/analysisDraftPolicy";
import {
  plotViewSignature,
  renameSavedPlotInList,
  savedPlotSelectionFromSpec,
  specForSavedPlotView,
  validateSavedPlotName,
} from "./policies/analysisPlotPolicy";
import {
  cellPickerBulkSelectionState,
  cellMatchesPickerColumnFilters,
  cellMatchesPickerFilters,
  cellPickerColumnHasFilter,
  cellPickerFacetValues,
  resolveCellPickerPreviewCellId,
  EMPTY_CELL_PICKER_FILTERS,
  DEFAULT_CELL_PICKER_SORT,
  EMPTY_CELL_PICKER_SORT,
  nextCellPickerSort,
  selectableCellPickerSelection,
  sortCellPickerCells,
  toggleCellPickerBulkSelection,
  UNKNOWN_CELL_PICKER_FACET,
  updateCellPickerFacetFilters,
  updateCellPickerColumnFilterDraft,
  type CellPickerCell,
  type CellPickerColumnFilter,
  type CellPickerColumnFilterOperator,
  type CellPickerColumnFilters,
  type CellPickerFilters,
  type CellPickerSort,
  type CellPickerSortKey,
  type CellPickerSortState,
} from "./policies/analysisSamplePickerPolicy";
import {
  CELL_PICKER_COLUMNS,
  cellPickerColumn,
  cellPickerColumnSets,
  cellPickerColumnsAreDefault,
  cellPickerFileTypes,
  cellPickerJoinedNames,
  cellPickerListPath,
  cellPickerNoteLine,
  DEFAULT_CELL_PICKER_COLUMNS,
  loadCellPickerColumns,
  saveCellPickerColumns,
  toggleCellPickerColumn,
  type CellPickerColumnKey,
} from "./policies/cellPickerColumns";
import { editPreviewWindow, pickerCycleExtentKey, pickerNeedsCycleExtent, pickerPreviewWindow, shiftPreviewCycleWindow, type PreviewCycleWindow } from "../../../analysisCellPreviewPolicy";
import { PreviewCycleInput } from "../../../components/PreviewCycleInput";
import { CellPreviewPlot } from "../../../components/CellPreviewPlot";
import {
  cellPreviewCapacityLayout,
  cellPreviewCapacityTraces,
  cellPreviewVoltageLayout,
  cellPreviewVoltageTraces,
  paddedEfficiencyRange,
} from "../../../components/cellPreviewPlotModel";
import {
  DebouncedNumberInput,
  DebouncedTextInput,
} from "../../../components/DebouncedInputs";
import { deadGroupCleanup, editedSpec, persistableSpec } from "./policies/analysisSpecLifecycle";
import {
  ANALYSIS_CHANGED_NOTICE,
  AnalysisReloadedError,
  persistGuardFor,
} from "./policies/analysisPersistGuard";
import { PlotStylePanel } from "./plotting/PlotStylePanel";
import {
  copyRememberedPlotStyleSections,
  plotStyleKeyFor,
} from "./plotting/plotStyleSession";
import { SavedPlotsPanel } from "./artifacts/SavedPlotsPanel";
import { savedPlotsAfterDelete } from "./policies/savedPlotSelection";
import {
  applyStyleToSavedPlots,
  restoreSavedPlotStyles,
  type SavedPlotStyleSnapshot,
} from "./policies/savedPlotStyleBatch";
import { ApplyStyleToPlotsModal } from "./artifacts/ApplyStyleToPlotsModal";
import { BatchImageExportModal } from "./artifacts/BatchImageExportModal";
import { applyPlotStyleGroups, type PlotStyleGroupId } from "./plotting/plotStyleGroups";
import { PortableReportFlow } from "./portable/PortableReportFlow";
import {
  CyclePlotCard,
  CycleSettings,
  cyclePlotLayout,
  cycleQuantityLabel,
  cycleTracesForResult,
  normalizeLegacyCycleQuantityKey,
  useCyclesResult,
} from "./families/cycles/CyclePlotCard";
import {
  DEFAULT_TIME_CAPACITY,
  TimeCapacityPlotCard,
  TimeCapacitySettings,
  timeCapacityConfig,
  timeCapacityLayout,
  timeCapacityTracesForResult,
} from "./families/time-capacity/TimeCapacityPlotCard";
import { useSourceReadiness } from "./useSourceReadiness";
import { selectTimeCapacityCellCycleSummaries } from "./families/time-capacity/timeCapacityOutOfWindowNoticePolicy";
import { voltageChannelSelectionLabel } from "./policies/voltageChannelPolicy";
import { parserSourceBreakdown } from "./policies/parserProvenancePolicy";
import {
  CellHoverCard,
  RelatedAnalysesPopover,
  relatedAnalysesForCell,
} from "../../../components/CellSamplePopovers";
import Plot from "../../../components/Plot";
import {
  StepsPlotCard,
  StepsSettings,
  stepsLayoutForSpec,
  stepsTracesForResult,
  type StepsResult,
} from "./families/steps/StepsPlotCard";
import {
  DcirPlotCard,
  DcirSettings,
  dcirLayoutForSpec,
  dcirTracesForResult,
  type DcirResult,
} from "./families/dcir/DcirPlotCard";
import {
  dcirSampleEntryKey,
  dcirSampleKeysInRange,
  filterAndSortDcirSampleItems,
  type DcirSampleListItem,
  type DcirSampleSort,
} from "./families/dcir/dcirSampleListPolicy";
import {
  createSampleFolder,
  deleteSampleFolder,
  folderEyeShows,
  folderVisibility,
  isFolderKey,
  moveSampleItem,
  moveSamplesToFolder,
  nextFolderName,
  pruneSampleFolders,
  renameSampleFolder,
  sampleFolderLayout,
  sampleKey,
  setSampleFolderCollapsed,
  COMPACT_SAMPLE_COUNT,
  samplePanelPreview,
  type SamplePanelRow,
  type SampleFolders,
} from "./policies/sampleFolders";
import {
  SampleDragContext,
  SampleDragRow,
  SampleFolderHeader,
  type SampleDropTarget,
} from "./SampleFolderRows";
import { SampleSearchField, SampleSortMenu } from "./SamplePanelControls";
import { dcirQuantityLabel, dcirUnitOf } from "./families/dcir/dcirUnitPolicy";
import { normalizeProtocolGroups } from "./protocol/protocolGroupPolicy";
import {
  ChargeabilityPlotCard,
  ChargeabilitySettings,
  chargeabilityLayoutForSpec,
  chargeabilityTracesForResult,
  chargeabilityViewFor,
  type ChargeabilityResult,
} from "./families/chargeability/ChargeabilityPlotCard";
import {
  RateCapabilityPlotCard,
  RateCapabilitySettings,
  rateCapabilityLayoutForSpec,
  rateCapabilityTracesForResult,
  rateCapabilityViewFor,
  type RateCapabilityResult,
} from "./families/rate-capability/RateCapabilityPlotCard";
import { ProtocolSegmentsPanel } from "./protocol/ProtocolSegmentsPanel";
import { ANALYSIS_LEAVE_EVENT, type AnalysisLeaveRequestDetail } from "../../../navigationEvents";
import {
  getTimeCapacityExplainer,
  type PlotExplainer,
} from "./plotting/plotExplainers";
import { applyPlotStylePreset } from "./plotting/plotStylePresets";
import {
  decimatePreviewTraces,
  resolveSeriesStyle,
  seriesPlotlyMode,
  seriesPlotlySymbol,
  shortSourceName,
  timeCapacitySeriesDescriptor,
} from "./plotting/seriesStyling";
import { axisLayout, numericTraceExtent } from "./plotting/plotAxisLayout";
import {
  sourceExportColumns,
} from "./plotting/sourceChainPlot";
import {
  hasMetadataOnlySources as selectionHasMetadataOnlySources,
  multiSourceAnalysisPolicy,
  selectedSourceCountCellsForSpec,
  type MultiSourceAnalysisPolicy,
} from "./policies/multiSourceAnalysisPolicy";
import {
  DEFAULT_PLOT_STYLE,
  PLOT_PALETTES,
  normalizePlotStyle,
  currentPlotStyle,
  writeScopedStyle,
  plotPalette,
  cePalette,
  plotMode,
  plotStylePresetFamilyForTab,
  defaultPlotStyleForTab,
} from "./plotting/plotStyle";
import { paletteColorAt, paletteOverflowMode } from "./plotting/paletteDraft";
import {
  axisGapDelta,
  draggedLegendPoint,
  hoverLabelLayout,
  legendLayout,
  legendMargins,
  plotAxisStyle,
  tickLayout,
} from "./plotting/plotLayout";
import {
  blobFromDataUrl,
  downloadBlob,
  downloadDataExport,
  exportFigure,
  makeVectorPdf,
  pngWithPpi,
  resolveExportPlan,
  slugFilename,
  textFromDataUrl,
  tracesToColumns,
} from "./plotting/plotExport";
import {
  afterPaint,
  interactivePlotTraces,
  newComputeToken,
  useDelayedFlag,
  usePlotSizeSync,
  useZoomMemory,
} from "./plotting/plotRuntime";
import {
  ComputeProgress,
  PlotHeader,
} from "./plotting/PlotHeader";
import {
  isAnalysisSegmentHidden,
  isCellHiddenInAnalysis,
  isSeriesHidden,
  visibilityAfterToggle,
} from "./policies/analysisVisibility";
const ASPECT_RATIO_OPTIONS: { value: PlotAspectRatioKey; label: string }[] = [
  { value: "view", label: "Current view" },
  { value: "square", label: "1:1 square" },
  { value: "four_three", label: "4:3" },
  { value: "sixteen_nine", label: "16:9" },
  { value: "a4_landscape", label: "A4 landscape" },
  { value: "a4_portrait", label: "A4 portrait" },
  { value: "custom", label: "Custom" },
];

const EXPORT_FORMAT_OPTIONS: { value: PlotExportFormat; label: string }[] = [
  { value: "png", label: "PNG" },
  { value: "svg", label: "SVG" },
  { value: "pdf", label: "PDF" },
];

const TAB_DEFS: {
  value: AnalysisTabKey;
  label: string;
  icon: typeof IconChartLine;
  plotTab: boolean;
}[] = [
  { value: "time_capacity", label: "Time / capacity", icon: IconClock, plotTab: true },
  { value: "cycles", label: "Cycles", icon: IconChartLine, plotTab: true },
  { value: "steps", label: "Steps", icon: IconStack2, plotTab: true },
  { value: "crate", label: "C-rate", icon: IconGauge, plotTab: true },
  { value: "chargeability", label: "Chargeability", icon: IconBolt, plotTab: true },
  { value: "dcir", label: "DCIR", icon: IconActivity, plotTab: true },
  { value: "recap", label: "Recap", icon: IconTable, plotTab: true },
  { value: "settings", label: "Settings", icon: IconSettings, plotTab: false },
];

function AnalysisTabHeader({
  value,
  onCommit,
  children,
}: {
  children: ReactNode;
  value: AnalysisTabKey;
  onCommit: (value: AnalysisTabKey) => void;
}) {
  const bar = useRef<HTMLDivElement>(null);
  const [away, setAway] = useState(false);
  const [scrolled, setScrolled] = useState(false);

  useEffect(() => {
    const header = bar.current;
    const editor = header?.closest("[data-analysis-editor]");
    const page = header?.closest<HTMLElement>(".cx-page-scroll");
    if (!header || !editor || !page) return;
    let frame = 0;
    const measure = () => {
      frame = 0;
      if (!header.getClientRects().length) return;
      setScrolled(page.scrollTop > 0);
      const panel = editor.querySelector(`[data-retained-family="${value}"]`);
      const plot = panel?.querySelector(".js-plotly-plot, [data-plot-workspace-empty]");
      setAway(plot ? plot.getBoundingClientRect().bottom <= header.getBoundingClientRect().bottom
        : page.scrollTop > page.clientHeight * 0.75);
    };
    const schedule = () => { if (!frame) frame = requestAnimationFrame(measure); };
    const observer = new ResizeObserver(schedule);
    observer.observe(editor);
    observer.observe(header);
    observer.observe(page);
    page.addEventListener("scroll", schedule, { passive: true });
    schedule();
    return () => {
      page.removeEventListener("scroll", schedule);
      observer.disconnect();
      cancelAnimationFrame(frame);
    };
  }, [value]);
  // The highlight and New must belong to the same committed workspace,
  // including when the draft-discard dialog delays or cancels a switch.
  const selectTab = (nextValue: string | null) => {
    if (nextValue) onCommit(nextValue as AnalysisTabKey);
  };

  return (
    <Stack className="cx-analysis-header" ref={bar} gap="sm" data-scrolled={scrolled || undefined}>
      {children}
      <div className="cx-analysis-family-bar">
        <Tabs value={value} onChange={selectTab} style={{ flex: 1, minWidth: 0 }}>
          <Tabs.List>
            {TAB_DEFS.map((tab) => {
              const Icon = tab.icon;
              return (
                <Tabs.Tab key={tab.value} value={tab.value} leftSection={<Icon size={14} />}>
                  {tab.label}
                </Tabs.Tab>
              );
            })}
          </Tabs.List>
        </Tabs>
        <Tooltip label="Back to top" disabled={!away}>
          <ActionIcon variant="subtle" aria-label="Back to top" style={{ visibility: away ? undefined : "hidden", flexShrink: 0 }}
            onClick={() => {
              bar.current?.querySelector<HTMLElement>('[role="tab"][aria-selected="true"]')?.focus({ preventScroll: true });
              bar.current?.closest(".cx-page-scroll")?.scrollTo({
                top: 0, behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "instant" : "smooth",
              });
            }}>
            <IconArrowUp size={17} />
          </ActionIcon>
        </Tooltip>
      </div>
    </Stack>
  );
}

const DEFAULT_STEPS_COMPUTATION: NonNullable<AnalysisSpec["computation"]["steps"]> = {
  series: [],
  mode: "union",
};

const DEFAULT_STEPS_VIEW: NonNullable<AnalysisSpec["presentation"]["steps_view"]> = {
  quantity: "time",
  direction: "charge",
  include_rest: false,
  x_axis: "occurrence",
};

const DEFAULT_DCIR_COMPUTATION: NonNullable<AnalysisSpec["computation"]["dcir"]> = {
  series: [],
};

const DEFAULT_DCIR_VIEW: NonNullable<AnalysisSpec["presentation"]["dcir_view"]> = {
  quantity: "absolute",
  x_axis: "occurrence",
  candidate_filter: {
    min_rest_s: 600,
    max_pulse_s: 120,
    min_ratio: 10,
  },
};

const DEFAULT_CHARGEABILITY_COMPUTATION: NonNullable<
  AnalysisSpec["computation"]["chargeability"]
> = {
  initial_soc_max_pct: 20,
  final_soc_min_pct: 80,
  min_current_ceiling_c: 7,
  soc_tolerance_pct: 2,
};

const DEFAULT_CHARGEABILITY_VIEW: NonNullable<
  AnalysisSpec["presentation"]["chargeability_view"]
> = {
  x_axis: "soc_pct",
  y_axis: "c_rate",
  time_unit: "min",
};

const DEFAULT_RATE_CAPABILITY_FAMILY = {
  enabled: true,
  charge_structure: "auto" as const,
  fixed_rate_c: null,
  selected_rates_c: [] as number[],
  monotonic: "prefer" as const,
  scaffold: "prefer" as const,
};

const DEFAULT_RATE_CAPABILITY_COMPUTATION: NonNullable<
  AnalysisSpec["computation"]["rate_capability"]
> = {
  min_points: 3,
  cutoff_tolerance_v: 0.03,
  rate_tolerance_fraction: 0.03,
  families: {
    charge: { ...DEFAULT_RATE_CAPABILITY_FAMILY },
    discharge: { ...DEFAULT_RATE_CAPABILITY_FAMILY },
  },
};

const DEFAULT_RATE_CAPABILITY_VIEW: NonNullable<
  AnalysisSpec["presentation"]["rate_capability_view"]
> = {
  x_axis: "c_rate",
  y_axis: "capacity_mah",
  show_charge: true,
  show_discharge: true,
  x_spacing: "equal",
  visualization: "line",
};

const DEFAULT_COMPUTATION: AnalysisSpec["computation"] = {
  cycle_range: { start: 1, end: null },
  exclude_check_cycles_every_n: 0,
  retention_reference: { mode: "max_first_n", n: 5, cycle: null },
  formation_cycles: 3,
  polarization: {
    method: "mean",
    direction: "charge_minus_discharge",
  },
  protocol_filter: {
    excluded_segment_ids: [],
    only_segment_ids: [],
  },
  time_capacity: DEFAULT_TIME_CAPACITY,
  steps: DEFAULT_STEPS_COMPUTATION,
  dcir: DEFAULT_DCIR_COMPUTATION,
  chargeability: DEFAULT_CHARGEABILITY_COMPUTATION,
  rate_capability: DEFAULT_RATE_CAPABILITY_COMPUTATION,
};

const DEFAULT_AGGREGATION: AnalysisSpec["aggregation"] = {
  mode: "replicate_mean",
  dispersion: "std",
  min_n_for_band: 2,
};

const DEFAULT_PRESENTATION: AnalysisSpec["presentation"] = {
  quantity: "discharge_capacity",
  normalize_by_mass: false,
  ce_overlay: true,
  show_individual_cells: true,
  legend: true,
  hidden_protocol_segment_ids: [],
  steps_view: DEFAULT_STEPS_VIEW,
  dcir_view: DEFAULT_DCIR_VIEW,
  chargeability_view: DEFAULT_CHARGEABILITY_VIEW,
  rate_capability_view: DEFAULT_RATE_CAPABILITY_VIEW,
  plot_style: DEFAULT_PLOT_STYLE,
};

const METRIC_COLUMNS: { key: keyof CellMetrics; label: string; digits: number }[] = [
  { key: "n_cycles", label: "Cycles", digits: 0 },
  { key: "max_discharge_capacity_mah", label: "Max Qd", digits: 2 },
  { key: "mean_discharge_capacity_mah", label: "Mean Qd", digits: 2 },
  { key: "first_cycle_ce_pct", label: "1st CE", digits: 2 },
  { key: "mean_ce_pct", label: "CE", digits: 3 },
  { key: "mean_ee_pct", label: "EE", digits: 2 },
  { key: "mean_ve_pct", label: "VE", digits: 2 },
  { key: "retention_last_pct", label: "SoH last", digits: 1 },
  { key: "discharge_loss_mah_per_cycle", label: "Fade Qd/cyc", digits: 4 },
  { key: "discharge_loss_pct_per_cycle", label: "Fade %/cyc", digits: 4 },
  { key: "cycles_to_80_pct", label: "Cyc to 80%", digits: 0 },
  { key: "total_duration_h", label: "Total h", digits: 1 },
  { key: "mean_cycle_duration_h", label: "Cycle h", digits: 2 },
  { key: "mean_charge_time_h", label: "Chg h", digits: 2 },
  { key: "mean_discharge_time_h", label: "Dchg h", digits: 2 },
  { key: "cv_reached_cycles", label: "Cycles reaching CV", digits: 0 },
  { key: "cv_reached_pct", label: "Cycles reaching CV (%)", digits: 1 },
  { key: "cv_charge_event_count", label: "CV step count", digits: 0 },
  { key: "mean_cv_charge_time_h", label: "Mean CV h", digits: 3 },
  { key: "median_cv_charge_time_h", label: "Median CV h", digits: 3 },
  { key: "mean_cv_charge_capacity_mah", label: "Mean CV Q (mAh)", digits: 3 },
  { key: "median_cv_charge_capacity_mah", label: "Median CV Q (mAh)", digits: 3 },
  { key: "mean_cv_charge_fraction_pct", label: "Mean CV Q (%)", digits: 2 },
];

function clone<T>(value: T): T {
  if (typeof structuredClone === "function") return structuredClone(value);
  return JSON.parse(JSON.stringify(value)) as T;
}

function uid(): string {
  if (typeof crypto !== "undefined" && "randomUUID" in crypto) return crypto.randomUUID();
  return `${Date.now().toString(36)}-${Math.random().toString(36).slice(2)}`;
}

function fmt(v: number | null | undefined, digits = 2): string {
  if (v === null || v === undefined || Number.isNaN(v)) return "-";
  return v.toFixed(digits);
}

/**
 * The fixed on-screen plot height of each family's card; Time/Capacity uses
 * its layout height (0 lets the export plan fall back to it).
 */
const CARD_PLOT_HEIGHT: Partial<Record<AnalysisTabKey, number>> = {
  cycles: 500,
  steps: 470,
  dcir: 470,
  chargeability: 470,
  crate: 470,
  time_capacity: 0,
};

const lastTabPlotViewSize = new Map<string, { width: number; height: number }>();

/**
 * The size of this tab's plot on screen, which a plot's own image export uses
 * as its layout reference (Spec 125 D7). With no plot open on the tab, the
 * last size seen there, or else the empty workspace's width and the card's
 * plot height. Inactive tabs stay mounted with `visibility: hidden`, so the
 * probe is scoped to the tab's own panel.
 */
function tabPlotViewSize(
  analysisId: number | string | null | undefined,
  tab: AnalysisTabKey,
): { width: number; height: number } | null {
  const key = `${analysisId}|${tab}`;
  const editor = document.querySelector(`[data-analysis-editor="${analysisId}"]`);
  const panel = editor?.querySelector(`[data-retained-family="${tab}"]`);
  for (const element of Array.from(panel?.querySelectorAll<HTMLElement>(".js-plotly-plot") ?? [])) {
    // Match the live legend's logical pixels. Each saved plot plans its own
    // extra paper from the family height, independent of the currently open key.
    if (element.clientWidth > 0 && element.clientHeight > 0) {
      const size = { width: element.clientWidth, height: CARD_PLOT_HEIGHT[tab] ?? 0 };
      lastTabPlotViewSize.set(key, size);
      return size;
    }
  }
  const remembered = lastTabPlotViewSize.get(key);
  if (remembered) return remembered;
  const empty = panel?.querySelector<HTMLElement>("[data-plot-workspace-empty]");
  const width = empty?.clientWidth ?? 0;
  if (width <= 0) return null;
  // The card's plot fills the same Paper, inside its padding and border (25 px measured).
  return { width: Math.round(width - 25), height: CARD_PLOT_HEIGHT[tab] ?? 0 };
}

function tabLabel(tab: AnalysisTabKey): string {
  return TAB_DEFS.find((t) => t.value === tab)?.label ?? tab;
}

function plotSubtitle(tab: AnalysisTabKey, result: ComputeResult | undefined, spec: AnalysisSpec): string {
  if (tab === "time_capacity") {
    const cfg = timeCapacityConfig(spec);
    if (cfg.view === "charge_balance") {
      return `${cfg.balance?.unit === "soc" ? "Estimated SOC (%)" : "Charge balance (mAh)"} vs ${cfg.x_axis === "time" ? `test time (${cfg.time_unit})` : "charge throughput (mAh)"}`;
    }
    if (cfg.view === "dqdv") {
      return `${cfg.derivative_specific ? "Specific " : ""}incremental capacity dQ/dV vs voltage`;
    }
    if (cfg.view === "dvdq") {
      return `Differential voltage dV/dQ vs ${cfg.derivative_specific ? "specific " : ""}capacity`;
    }
    const axis =
      cfg.x_axis === "capacity_mah_g"
        ? "specific capacity (mAh/g)"
        : cfg.x_axis === "capacity_mah_cm2"
        ? "areal capacity (mAh/cm²)"
        : cfg.x_axis === "capacity_mah"
        ? "capacity (mAh)"
        : `time (${cfg.time_unit})`;
    return `${voltageChannelSelectionLabel(cfg.voltage_channels)}${cfg.stacked ? " and current" : ""} vs ${axis}`;
  }
  if (tab === "cycles") return `${cycleQuantityLabel(result, spec)} vs ${spec.presentation.cycles_x_axis === "fec" ? "FEC" : "cycle"}`;
  if (tab === "dcir") {
    const view = { ...DEFAULT_DCIR_VIEW, ...(spec.presentation.dcir_view ?? {}) };
    const quantity = dcirQuantityLabel(view.quantity, dcirUnitOf(view));
    const axis =
      view.x_axis === "cycle"
        ? "cycle"
        : view.x_axis === "time"
          ? "elapsed time"
          : "occurrence";
    return `${quantity} vs ${axis}`;
  }
  if (tab === "crate") {
    const view = rateCapabilityViewFor(spec);
    const xAxis =
      view.y_axis === "asymmetry_ratio" || view.x_axis === "c_rate"
        ? "C-rate"
        : view.x_axis === "current_ma"
          ? "current"
          : view.x_axis === "current_ma_g"
            ? "specific current"
            : "areal current density";
    const yAxis =
      view.y_axis === "capacity_mah"
        ? "CC capacity"
        : view.y_axis === "capacity_mah_g"
          ? "specific CC capacity"
          : view.y_axis === "capacity_mah_cm2"
            ? "areal CC capacity"
            : view.y_axis === "retention_pct"
              ? "retention from lowest common rate"
              : "rate-capability asymmetry";
    return `${yAxis} vs ${xAxis}`;
  }
  if (tab === "chargeability") {
    const view = chargeabilityViewFor(spec);
    const xAxis =
      view.x_axis === "soc_pct"
        ? "capacity-based SoC"
        : view.x_axis === "capacity_mah"
          ? "capacity"
          : view.x_axis === "capacity_mah_g"
            ? "specific capacity"
            : view.x_axis === "capacity_mah_cm2"
              ? "areal capacity"
              : `elapsed time (${view.time_unit})`;
    const yAxis =
      view.y_axis === "c_rate"
        ? "C-rate"
        : view.y_axis === "current_ma"
          ? "current"
          : view.y_axis === "current_ma_g"
            ? "specific current"
            : "areal current density";
    return `${yAxis} vs ${xAxis}`;
  }
  if (tab === "recap") return "Recap table";
  if (tab === "settings") return "Analysis settings";
  return `${tabLabel(tab)} view`;
}

function suggestedPlotName(tab: AnalysisTabKey, result: ComputeResult | undefined, spec: AnalysisSpec): string {
  if (tab === "time_capacity" && spec.computation.time_capacity?.view === "charge_balance") {
    return spec.computation.time_capacity.balance?.unit === "soc" ? "Estimated SOC" : "Charge balance";
  }
  if (tab === "time_capacity") return "Time / capacity comparison";
  if (tab === "dcir") {
    return spec.presentation.dcir_view?.quantity === "relative"
      ? "DCIR change comparison"
      : "DCIR comparison";
  }
  if (tab === "chargeability") {
    const y = spec.presentation.chargeability_view?.y_axis ?? DEFAULT_CHARGEABILITY_VIEW.y_axis;
    if (y === "current_ma") return "Chargeability current comparison";
    if (y === "current_ma_g") return "Chargeability specific current comparison";
    if (y === "current_ma_cm2") return "Chargeability areal current comparison";
    return "Chargeability comparison";
  }
  if (tab === "crate") {
    const quantity = rateCapabilityViewFor(spec).y_axis;
    return quantity === "asymmetry_ratio"
      ? "Rate-capability asymmetry"
      : quantity === "retention_pct"
        ? "Rate-capability retention"
        : "Rate capability comparison";
  }
  if (tab === "steps") {
    const quantity = spec.presentation.steps_view?.quantity ?? DEFAULT_STEPS_VIEW.quantity;
    if (quantity === "cv_charge_time") return "Steps CV charge time comparison";
    if (quantity === "voltage") return "Steps voltage comparison";
    if (quantity === "capacity") return "Steps capacity comparison";
    if (quantity === "block_duration") return "Steps block duration comparison";
    return "Steps time comparison";
  }
  return tab === "cycles" ? `${cycleQuantityLabel(result, spec)} comparison` : `${tabLabel(tab)} view`;
}

/** Quantity (and related options) that drive the default plot name. */
function plotNamingQuantityKey(
  tab: AnalysisTabKey,
  presentation: AnalysisSpec["presentation"],
): string {
  if (tab === "cycles" || tab === "recap") {
    return JSON.stringify({
      quantity: presentation.quantity ?? "discharge_capacity",
      normalize_by_mass: Boolean(presentation.normalize_by_mass),
    });
  }
  if (tab === "dcir") {
    return JSON.stringify({
      quantity: presentation.dcir_view?.quantity ?? DEFAULT_DCIR_VIEW.quantity,
    });
  }
  if (tab === "crate") {
    return JSON.stringify({
      y_axis: presentation.rate_capability_view?.y_axis ?? DEFAULT_RATE_CAPABILITY_VIEW.y_axis,
    });
  }
  if (tab === "steps") {
    const view = { ...DEFAULT_STEPS_VIEW, ...(presentation.steps_view ?? {}) };
    return JSON.stringify({
      quantity: view.quantity,
      direction: view.direction,
      include_rest: view.include_rest,
    });
  }
  if (tab === "chargeability") {
    const view = { ...DEFAULT_CHARGEABILITY_VIEW, ...(presentation.chargeability_view ?? {}) };
    return JSON.stringify({
      x_axis: view.x_axis,
      y_axis: view.y_axis,
      time_unit: view.time_unit,
    });
  }
  // Time/capacity plot name is not quantity-driven today.
  return tab;
}

// A manual axis range is tied to the scale it was set for. When the plotted
// quantity (cycles y) or the x semantics (time/capacity x) change, drop it
// back to auto — otherwise the new data can sit entirely outside the pinned
// window and the plot looks empty.
function resetManualAxis(spec: AnalysisSpec, scope: AnalysisTabKey, axis: "x_axis" | "y_axis"): void {
  const style = currentPlotStyle(spec, scope);
  if (style[axis].mode !== "manual") return;
  writeScopedStyle(spec, scope, (next) => {
    next[axis] = { ...next[axis], mode: "auto", min: null, max: null };
  });
}

function resetTimeCapacityAxis(spec: AnalysisSpec, axis: "x_axis" | "y_axis"): void {
  resetManualAxis(spec, "time_capacity", axis);
}

function normalizeSavedPlot(plot: SavedAnalysisPlot, base: AnalysisSpec): SavedAnalysisPlot {
  const validSegmentIds = new Set((base.protocol_segments ?? []).map((segment) => segment.id));
  const protocolFilter = {
    excluded_segment_ids: [...new Set(plot.computation?.protocol_filter?.excluded_segment_ids ?? [])]
      .filter((id) => validSegmentIds.has(id)),
    only_segment_ids: [...new Set(plot.computation?.protocol_filter?.only_segment_ids ?? [])]
      .filter((id) => validSegmentIds.has(id)),
  };
  const presentation = {
    ...DEFAULT_PRESENTATION,
    ...(plot.presentation ?? {}),
    hidden_protocol_segment_ids: [
      ...new Set(plot.presentation?.hidden_protocol_segment_ids ?? []),
    ].filter((id) => validSegmentIds.has(id)),
    plot_style: normalizePlotStyle(plot.presentation?.plot_style),
  };
  const legacyNormalized = normalizeLegacyCycleQuantityKey(presentation.quantity);
  if (legacyNormalized !== presentation.quantity) {
    presentation.quantity = legacyNormalized;
    presentation.normalize_by_mass = true;
  }
  const normalizedPlot = {
    ...plot,
    selection: {
      entries: [],
      exclusions: clone(plot.selection?.exclusions ?? []),
      hidden_replicate_group_ids: clone(plot.selection?.hidden_replicate_group_ids ?? []),
    },
    computation: {
      ...DEFAULT_COMPUTATION,
      ...(plot.computation ?? {}),
      protocol_filter: protocolFilter,
      steps: {
        ...DEFAULT_STEPS_COMPUTATION,
        ...(plot.computation?.steps ?? {}),
      },
      dcir: {
        ...DEFAULT_DCIR_COMPUTATION,
        ...(plot.computation?.dcir ?? {}),
      },
      chargeability: {
        ...DEFAULT_CHARGEABILITY_COMPUTATION,
        ...(plot.computation?.chargeability ?? {}),
      },
      rate_capability: {
        ...DEFAULT_RATE_CAPABILITY_COMPUTATION,
        ...(plot.computation?.rate_capability ?? {}),
        families: {
          charge: {
            ...DEFAULT_RATE_CAPABILITY_FAMILY,
            ...(plot.computation?.rate_capability?.families?.charge ?? {}),
          },
          discharge: {
            ...DEFAULT_RATE_CAPABILITY_FAMILY,
            ...(plot.computation?.rate_capability?.families?.discharge ?? {}),
          },
        },
      },
    },
    presentation: {
      ...presentation,
      steps_view: {
        ...DEFAULT_STEPS_VIEW,
        ...(plot.presentation?.steps_view ?? {}),
      },
      dcir_view: {
        ...DEFAULT_DCIR_VIEW,
        ...(plot.presentation?.dcir_view ?? {}),
        candidate_filter: {
          ...DEFAULT_DCIR_VIEW.candidate_filter,
          ...(plot.presentation?.dcir_view?.candidate_filter ?? {}),
        },
      },
      chargeability_view: {
        ...DEFAULT_CHARGEABILITY_VIEW,
        ...(plot.presentation?.chargeability_view ?? {}),
      },
      rate_capability_view: {
        ...DEFAULT_RATE_CAPABILITY_VIEW,
        ...(plot.presentation?.rate_capability_view ?? {}),
      },
    },
  };
  return {
    ...normalizedPlot,
    subtitle: plot.subtitle || plotSubtitle(plot.tab, undefined, specForSavedPlotView(base, normalizedPlot)),
  };
}

function normalizeSpec(input: AnalysisSpec): AnalysisSpec {
  const spec = clone(input);
  spec.selection = {
    entries: spec.selection?.entries ?? [],
    exclusions: spec.selection?.exclusions ?? [],
    hidden_replicate_group_ids: spec.selection?.hidden_replicate_group_ids ?? [],
  };
  spec.protocol_segments = (spec.protocol_segments ?? []).map((segment) => ({
    id: segment.id,
    name: segment.name,
    protocol_group_id: segment.protocol_group_id ?? null,
    targets: (segment.targets ?? [])
      .map((target) => ({
        protocol_signature: target.protocol_signature,
        step_indices: [...new Set(target.step_indices ?? [])].sort((a, b) => a - b),
      }))
      .filter((target) => target.protocol_signature && target.step_indices.length > 0),
  }));
  spec.protocol_groups = normalizeProtocolGroups(
    (spec.protocol_groups ?? []).map((group): ProtocolFamilyGroup => ({
      id: group.id,
      name: group.name?.trim() || "Protocol group",
      family_signatures: [...new Set(group.family_signatures ?? [])].filter(Boolean),
      reference_signature: group.reference_signature,
      comparison_mode:
        group.comparison_mode === "strict" || group.comparison_mode === "custom"
          ? group.comparison_mode
          : "workflow",
      comparison_dimensions: {
        structure: Boolean(group.comparison_dimensions?.structure),
        termination: Boolean(group.comparison_dimensions?.termination),
        rates: Boolean(group.comparison_dimensions?.rates),
        timing: Boolean(group.comparison_dimensions?.timing),
        voltage: Boolean(group.comparison_dimensions?.voltage),
        recording: Boolean(group.comparison_dimensions?.recording),
      },
      ignore_empty_rest_pause: Boolean(group.ignore_empty_rest_pause),
    })),
  );
  spec.dcir_segments = (spec.dcir_segments ?? []).map((segment) => ({
    id: segment.id,
    name: segment.name,
    protocol_group_id: segment.protocol_group_id ?? null,
    targets: (segment.targets ?? [])
      .filter(
        (target) =>
          target.protocol_signature &&
          Number.isFinite(target.rest_step_index) &&
          Number.isFinite(target.pulse_step_index) &&
          (target.direction === "charge" || target.direction === "discharge")
      )
      .map((target) => ({ ...target })),
  }));
  const validSegmentIds = new Set(spec.protocol_segments.map((segment) => segment.id));
  spec.computation = {
    ...DEFAULT_COMPUTATION,
    ...(spec.computation ?? {}),
    cycle_range: {
      ...DEFAULT_COMPUTATION.cycle_range,
      ...(spec.computation?.cycle_range ?? {}),
    },
    retention_reference: {
      ...DEFAULT_COMPUTATION.retention_reference,
      ...(spec.computation?.retention_reference ?? {}),
    },
    polarization: {
      ...DEFAULT_COMPUTATION.polarization,
      ...(spec.computation?.polarization ?? {}),
    },
    protocol_filter: {
      excluded_segment_ids: [
        ...new Set(spec.computation?.protocol_filter?.excluded_segment_ids ?? []),
      ].filter((id) => validSegmentIds.has(id)),
      only_segment_ids: [
        ...new Set(spec.computation?.protocol_filter?.only_segment_ids ?? []),
      ].filter((id) => validSegmentIds.has(id)),
    },
    time_capacity: timeCapacityConfig(spec),
    steps: {
      ...DEFAULT_STEPS_COMPUTATION,
      ...(spec.computation?.steps ?? {}),
    },
    dcir: {
      ...DEFAULT_DCIR_COMPUTATION,
      ...(spec.computation?.dcir ?? {}),
    },
    chargeability: {
      ...DEFAULT_CHARGEABILITY_COMPUTATION,
      ...(spec.computation?.chargeability ?? {}),
    },
    rate_capability: {
      ...DEFAULT_RATE_CAPABILITY_COMPUTATION,
      ...(spec.computation?.rate_capability ?? {}),
      families: {
        charge: {
          ...DEFAULT_RATE_CAPABILITY_FAMILY,
          ...(spec.computation?.rate_capability?.families?.charge ?? {}),
        },
        discharge: {
          ...DEFAULT_RATE_CAPABILITY_FAMILY,
          ...(spec.computation?.rate_capability?.families?.discharge ?? {}),
        },
      },
    },
  };
  spec.aggregation = { ...DEFAULT_AGGREGATION, ...(spec.aggregation ?? {}) };
  spec.presentation = {
    ...DEFAULT_PRESENTATION,
    ...(spec.presentation ?? {}),
    hidden_protocol_segment_ids: [
      ...new Set(spec.presentation?.hidden_protocol_segment_ids ?? []),
    ].filter((id) => validSegmentIds.has(id)),
    plot_style: normalizePlotStyle(spec.presentation?.plot_style),
    steps_view: {
      ...DEFAULT_STEPS_VIEW,
      ...(spec.presentation?.steps_view ?? {}),
    },
    dcir_view: {
      ...DEFAULT_DCIR_VIEW,
      ...(spec.presentation?.dcir_view ?? {}),
      candidate_filter: {
        ...DEFAULT_DCIR_VIEW.candidate_filter,
        ...(spec.presentation?.dcir_view?.candidate_filter ?? {}),
      },
    },
    chargeability_view: {
      ...DEFAULT_CHARGEABILITY_VIEW,
      ...(spec.presentation?.chargeability_view ?? {}),
    },
    rate_capability_view: {
      ...DEFAULT_RATE_CAPABILITY_VIEW,
      ...(spec.presentation?.rate_capability_view ?? {}),
    },
  };
  const legacyNormalized = normalizeLegacyCycleQuantityKey(spec.presentation.quantity);
  if (legacyNormalized !== spec.presentation.quantity) {
    spec.presentation.quantity = legacyNormalized;
    spec.presentation.normalize_by_mass = true;
  }
  spec.saved_plots = (spec.saved_plots ?? []).map((plot) => normalizeSavedPlot(plot, spec));
  // Drafts are session-only; never hydrate persisted draft_plots into the editor.
  spec.draft_plots = null;
  spec.draft_plot = null;
  return spec;
}

/** Spec 125 D6: what Undo needs after a style was applied to several saved plots. */
type SavedPlotStyleBatchUndo = {
  tab: AnalysisTabKey;
  previous: Record<string, SavedPlotStyleSnapshot>;
  /** The open plot had unsaved edits, so the batch also changed its live style. */
  workspace: { plotId: string; appliedStyle: string; plotStyles: AnalysisSpec["presentation"]["plot_styles"]; hadPlotStyles: boolean } | null;
};

function specForSavedPlot(base: AnalysisSpec, plot: SavedAnalysisPlot): AnalysisSpec {
  return specForSavedPlotView(normalizeSpec(base), plot);
}

function snapshotSignature(spec: AnalysisSpec): string {
  return plotViewSignature(spec);
}

function findMatchingSavedPlot(spec: AnalysisSpec, tab: AnalysisTabKey): SavedAnalysisPlot | null {
  const current = snapshotSignature(spec);
  return (
    (spec.saved_plots ?? []).find(
      (plot) => plot.tab === tab && snapshotSignature(specForSavedPlot(spec, plot)) === current
    ) ?? null
  );
}

function ProtocolMappingRequiredState({
  policy,
  compact = false,
}: {
  policy: MultiSourceAnalysisPolicy;
  compact?: boolean;
}) {
  const names = policy.unsupportedCells.map((cell) => cell.name);
  const affected = names.length <= 4
    ? names.join(", ")
    : `${names.slice(0, 3).join(", ")}, +${names.length - 3} more`;
  return (
    <Paper p={compact ? "sm" : "xl"} withBorder>
      <Alert
        color={policy.pending ? "blue" : "yellow"}
        variant="light"
        icon={<IconInfoCircle size={18} />}
      >
        <Stack gap="xs">
          <Text fw={700}>
            {policy.pending ? "Checking source compatibility" : "Protocol mapping required"}
          </Text>
          <Text size="sm">
            {policy.pending
              ? policy.message
              : "This plot uses source-local protocol steps. Restarted files can renumber steps, and CellXplorer refuses to guess how the continuation chain maps across files."}
          </Text>
          {policy.pending ? (
            <Text size="sm" c="dimmed">
              Source counts are not available yet for: {policy.unresolvedCells.map((cell) => cell.name).join(", ")}.
            </Text>
          ) : (
            <Text size="sm">
              <Text span fw={600}>Affected Cells:</Text> {affected}
            </Text>
          )}
          <Text size="sm" c="dimmed">
            {policy.pending
              ? "Wait for source compatibility to resolve. No scientific request will be sent while this check is pending."
              : "Use Cycles or Time / capacity for this selection. Save and scientific export are unavailable until semantic source-step mapping is reviewed."}
          </Text>
        </Stack>
      </Alert>
    </Paper>
  );
}

function CanonicalCyclingUnavailableState() {
  return (
    <Paper p="xl" withBorder>
      <Alert color="orange" icon={<IconInfoCircle size={18} />}>
        <Stack gap="xs">
          <Text fw={700}>Canonical cycling data unavailable</Text>
          <Text size="sm">
            One or more selected sources has readable metadata but no independently verified
            canonical cycling rows. This plot is disabled until a verified cycle identity is
            available.
          </Text>
        </Stack>
      </Alert>
    </Paper>
  );
}


function savedPlotFromSpec(
  spec: AnalysisSpec,
  tab: AnalysisTabKey,
  name: string,
  subtitle: string,
  description: string | null,
  existing?: SavedAnalysisPlot
): SavedAnalysisPlot {
  const now = new Date().toISOString();
  return {
    id: existing?.id ?? uid(),
    tab,
    name: name.trim() || "Untitled plot",
    subtitle,
    description: description?.trim() || null,
    selection: savedPlotSelectionFromSpec(spec),
    computation: clone(spec.computation),
    aggregation: clone(spec.aggregation),
    presentation: clone(spec.presentation),
    created_at: existing?.created_at ?? now,
    modified_at: now,
  };
}

function flattenFolders(tree: Tree | undefined): { value: string; label: string }[] {
  if (!tree) return [];
  const out: { value: string; label: string }[] = [{ value: "none", label: "Unfiled" }];
  const walk = (folders: FolderNode[], depth: number) => {
    for (const folder of folders) {
      out.push({ value: String(folder.id), label: `${"-- ".repeat(depth)}${folder.name}` });
      walk(folder.children, depth + 1);
    }
  };
  walk(tree.folders, 0);
  return out;
}

function findFolderInTree(folders: FolderNode[], folderId: number | null): FolderNode | null {
  if (folderId === null) return null;
  for (const folder of folders) {
    if (folder.id === folderId) return folder;
    const child = findFolderInTree(folder.children, folderId);
    if (child) return child;
  }
  return null;
}

function collectFiledReferences(
  folders: FolderNode[],
  cellIds: Set<number>,
  groupIds: Set<number>
) {
  for (const folder of folders) {
    folder.cells.forEach((cell) => cellIds.add(cell.id));
    folder.replicate_groups.forEach((group) => groupIds.add(group.id));
    collectFiledReferences(folder.children, cellIds, groupIds);
  }
}

function pickerDateLabel(value: string | null): string {
  if (!value) return "—";
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? "—" : date.toLocaleDateString();
}

const CELL_PICKER_SELECTED_TEXT_COLOR = "light-dark(var(--mantine-color-black), var(--mantine-color-white))";

function cellPickerDisplay(cell: CellPickerCell, key: CellPickerColumnKey): { label: string; title?: string } {
  const fullDate = (value: string | null | undefined) => {
    if (!value) return undefined;
    const date = new Date(value);
    return Number.isNaN(date.getTime()) ? value : date.toLocaleString();
  };
  const number = (value: number | null | undefined, digits = 0, unit = "") =>
    typeof value === "number" && Number.isFinite(value)
      ? `${value.toLocaleString(undefined, { maximumFractionDigits: digits })}${unit}`
      : "—";
  switch (key) {
    case "cycle_count":
      return {
        label: cell.cycle_count === null
          ? "—"
          : `${cell.cycle_count.toLocaleString()}${cell.recordedCountOnly ? " recorded" : ""}`,
        title: cell.recordedCountOnly ? "Preview this Cell to include cycles detected from measured current." : undefined,
      };
    case "max_specific_discharge_capacity_mah_g":
      return {
        label: cell.max_specific_discharge_capacity_mah_g === null
          ? "—"
          : `${Math.round(cell.max_specific_discharge_capacity_mah_g).toLocaleString(undefined, { maximumFractionDigits: 0 })} mAh/g`,
      };
    case "created_at":
    case "last_modified_at":
      return { label: pickerDateLabel(cell[key]), title: fullDate(cell[key]) };
    case "test_start": {
      const value = cell.test_start ?? null;
      const date = value ? new Date(value) : null;
      return {
        label: !value ? "—" : date && !Number.isNaN(date.getTime()) ? date.toLocaleDateString() : value,
        title: fullDate(value),
      };
    }
    case "active_mass_mg":
      return { label: number(cell.active_mass_mg, 3) };
    case "nominal_capacity_mah":
      return { label: number(cell.nominal_capacity_mah, 3) };
    case "source_count":
    case "analysis_count":
      return { label: number(cell[key]) };
    default: {
      const value = cell[key as "file_types"] ?? null;
      return { label: value ?? "—", title: value ?? undefined };
    }
  }
}

function CellPickerColumnCells({
  cell,
  columns,
  selected = false,
}: {
  cell: CellPickerCell;
  columns: readonly CellPickerColumnKey[];
  selected?: boolean;
}) {
  const textColor = selected ? CELL_PICKER_SELECTED_TEXT_COLOR : "dimmed";
  return (
    <>
      {columns.filter((key) => key !== "name").map((key) => {
        const { label, title } = cellPickerDisplay(cell, key);
        const right = cellPickerColumn(key).kind === "number";
        return (
          <Table.Td key={key} ta={right ? "right" : undefined}>
            <Text size="xs" c={textColor} title={title} truncate>
              {label}
            </Text>
          </Table.Td>
        );
      })}
    </>
  );
}

/** One picker row from the list summary (Spec 133 Part A: every column's value). */
function cellPickerRowFields(summary: CellSummary | undefined): Omit<CellPickerCell, "id" | "name" | "cycle_count" | "recordedCountOnly" | "max_specific_discharge_capacity_mah_g"> {
  return {
    created_at: summary?.created_at ?? null,
    last_modified_at: summary?.last_modified_at ?? null,
    source_facets: summary?.source_facets ?? [],
    active_mass_mg: summary?.scientific_metadata.active_mass_mg.effective_value ?? null,
    nominal_capacity_mah: summary?.scientific_metadata.nominal_capacity_mah.effective_value ?? null,
    source_count: summary?.n_files ?? null,
    file_types: cellPickerFileTypes(summary?.source_facets),
    instrument: summary?.instrument ?? null,
    channel: summary?.channel ?? null,
    barcode: summary?.barcode ?? null,
    test_start: summary?.test_start ?? null,
    folder_names: cellPickerJoinedNames(summary?.folder_names),
    replicate_group_names: cellPickerJoinedNames(summary?.replicate_group_names),
    analysis_count: summary?.analysis_count ?? null,
    notes: cellPickerNoteLine(summary?.description),
  };
}

function BadgeBar({ badges }: { badges: ApiBadge[] }) {
  if (badges.length === 0) return null;
  const colors: Record<string, string> = {
    exploratory_mpr: "orange",
    newer_calc: "gray", // not blue: the online-only notice beside it is light blue
    selection_drift: "grape",
    new_data: "cyan",
    missing_reference: "red",
  };
  const perBadge = badges.filter(b => !isSourceNoticeKind(b.kind) && !["exploratory_mpr", "cycle_detection_available", "cycles_detected", "no_charge_first_pairs"].includes(b.kind));
  return (
    <Stack gap={4}>
    <AnalysisSourceLimitations badges={badges} />
    <SourceAvailabilityNotices badges={badges} />
    {perBadge.length > 0 && <Group gap={6}>
      {perBadge.map((b, i) => (
        <Tooltip key={i} label={b.detail} multiline w={320} position="bottom">
          <Badge color={colors[b.kind] ?? "gray"} variant="light" size="sm">
            {b.kind === "exploratory_mpr" ? "Permissive MPR" : b.kind.replace(/_/g, " ")}
            {b.cell_name ? `: ${b.cell_name}` : ""}
          </Badge>
        </Tooltip>
      ))}
    </Group>}
    </Stack>
  );
}

type CellPickerColumnWidths = Record<CellPickerSortKey, number>;

const CELL_PICKER_SELECTION_COLUMN_WIDTH = 52;
const CELL_PICKER_CENTERED_CHECKBOX = { body: { justifyContent: "center" } } as const;
const CELL_PICKER_INITIAL_COLUMN_WIDTHS = Object.fromEntries(
  CELL_PICKER_COLUMNS.map((column) => [column.key, column.width]),
) as CellPickerColumnWidths;

function minCellPickerColumnWidth(key: CellPickerSortKey): number {
  return cellPickerColumn(key).minWidth;
}

function browserLocalStorage(): Storage | null {
  try {
    return typeof window === "undefined" ? null : window.localStorage;
  } catch {
    return null;
  }
}

function AddEntriesModal({
  opened,
  onClose,
  onAdd,
  existing,
  currentFolderId,
  analysisId,
  analysisSpec,
}: {
  opened: boolean;
  onClose: () => void;
  onAdd: (entries: SelectionEntry[]) => void;
  existing: SelectionEntry[];
  currentFolderId: number | null;
  analysisId: number;
  analysisSpec: AnalysisSpec;
}) {
  const [search, setSearch] = useState("");
  const [mode, setMode] = useState<"replicate_group" | "cell">("cell");
  const [branchOnly, setBranchOnly] = useState(true);
  const [hideAddedCells, setHideAddedCells] = useState(false);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [lastSelectedKey, setLastSelectedKey] = useState<string | null>(null);
  const [cellSort, setCellSort] = useState<CellPickerSortState>(DEFAULT_CELL_PICKER_SORT);
  const [columnsMenuOpened, setColumnsMenuOpened] = useState(false);
  const [visibleColumns, setVisibleColumns] = useState<CellPickerColumnKey[]>(
    () => loadCellPickerColumns(browserLocalStorage()),
  );
  const updateVisibleColumns = useCallback((next: CellPickerColumnKey[]) => {
    setVisibleColumns(next);
    saveCellPickerColumns(browserLocalStorage(), next);
    // A hidden column keeps no filter or sort the user can no longer see.
    setColumnFilters((current) => Object.fromEntries(
      Object.entries(current).filter(([key]) => next.includes(key as CellPickerColumnKey)),
    ));
    setCellSort((current) => current.primary && !next.includes(current.primary.key)
      ? (next.includes("created_at") ? DEFAULT_CELL_PICKER_SORT : EMPTY_CELL_PICKER_SORT)
      : current);
  }, []);
  const [pickerFilters, setPickerFilters] = useState<CellPickerFilters>(EMPTY_CELL_PICKER_FILTERS);
  const [columnFilters, setColumnFilters] = useState<CellPickerColumnFilters>({});
  const [filtersOpened, setFiltersOpened] = useState(false);
  const [openColumnFilter, setOpenColumnFilter] = useState<CellPickerSortKey | null>(null);
  const [previewCellId, setPreviewCellId] = useState<number | null>(null);
  const [previewTab, setPreviewTab] = useState<"voltage" | "capacity">("voltage");
  const [previewVoltageXAxis, setPreviewVoltageXAxis] = useState<"time" | "capacity">("time");
  const [previewRanges, setPreviewRanges] = useState<{
    scope: string; voltage?: PreviewCycleWindow; capacity?: PreviewCycleWindow;
  }>();
  const [previewExtents, setPreviewExtents] = useState<Map<number, { scope: string; count: number }>>(() => new Map());
  const [normalizeCapacityByMass, setNormalizeCapacityByMass] = useState(true);
  const [previewSurfaceMode, setPreviewSurfaceMode] = useState<"theme" | "sun" | "gray" | "moon">("theme");
  const [cellPickerTableShare, setCellPickerTableShare] = useState(68);
  const [isResizingCellPickerSplit, setIsResizingCellPickerSplit] = useState(false);
  const [cellPickerSplitWidth, setCellPickerSplitWidth] = useState(0);
  const [cellPickerSplitElement, setCellPickerSplitElement] = useState<HTMLDivElement | null>(null);
  const cellPickerSplitRef = useRef<HTMLDivElement | null>(null);
  const setCellPickerSplitRef = useCallback((element: HTMLDivElement | null) => {
    cellPickerSplitRef.current = element;
    setCellPickerSplitElement(element);
  }, []);
  const computedColorScheme = useComputedColorScheme("light");
  const theme = useMantineTheme();
  const previewPlotColors = useMemo(() => {
    if (previewSurfaceMode === "theme") return computedColorScheme === "dark"
      ? { background: theme.colors.dark[7], text: theme.colors.gray[0], border: theme.colors.dark[3], grid: theme.colors.dark[5] }
      : { background: theme.white, text: theme.black, border: theme.colors.gray[5], grid: theme.colors.gray[3] };
    if (previewSurfaceMode === "sun") {
      return { background: theme.white, text: theme.black, border: theme.colors.gray[5], grid: theme.colors.gray[3] };
    }
    if (previewSurfaceMode === "moon") return {
      background: computedColorScheme === "dark" ? theme.colors.dark[7] : "#000000",
      text: theme.colors.gray[0],
      border: computedColorScheme === "dark" ? theme.colors.dark[3] : theme.colors.dark[1],
      grid: computedColorScheme === "dark" ? theme.colors.dark[5] : theme.colors.dark[3],
    };
    return { background: theme.colors.dark[4], text: theme.colors.gray[0], border: theme.colors.dark[1], grid: theme.colors.dark[3] };
  }, [computedColorScheme, previewSurfaceMode, theme]);
  const [previewCapacityMode, setPreviewCapacityMode] = useState<"discharge" | "both" | "charge">("both");
  const [cellColumnWidths, setCellColumnWidths] = useState<CellPickerColumnWidths>(
    CELL_PICKER_INITIAL_COLUMN_WIDTHS,
  );
  const columnResizeCleanup = useRef<(() => void) | null>(null);
  const cellPickerTableRef = useRef<HTMLTableElement | null>(null);
  const cellPickerColumnRefs = useRef<Partial<Record<CellPickerSortKey, HTMLTableColElement | null>>>({});
  const splitResizeFrame = useRef<number | null>(null);
  const pendingSplitClientX = useRef<number | null>(null);
  useEffect(() => {
    if (opened) setMode("cell");
  }, [opened]);
  useEffect(() => () => columnResizeCleanup.current?.(), []);
  useEffect(() => () => {
    if (splitResizeFrame.current !== null) cancelAnimationFrame(splitResizeFrame.current);
  }, []);
  useEffect(() => {
    const element = cellPickerSplitElement;
    if (!opened || mode !== "cell" || !element) return;
    const measure = () => {
      const width = element.getBoundingClientRect().width;
      const minShare = width > 0 ? Math.max(30, Math.min(72, (460 / width) * 100)) : 30;
      const maxShare = width > 0 ? Math.max(minShare, Math.min(82, 100 - (320 / width) * 100)) : 82;
      setCellPickerSplitWidth(width);
      setCellPickerTableShare((current) => Math.max(minShare, Math.min(maxShare, current)));
    };
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(element);
    return () => observer.disconnect();
  }, [opened, mode, cellPickerSplitElement]);
  useEffect(() => {
    if (!opened) columnResizeCleanup.current?.();
  }, [opened]);
  const pickerColumnSets = cellPickerColumnSets(visibleColumns);
  const cells = useQuery({
    queryKey: ["cells", "analysis-picker", "picker-metadata", ...pickerColumnSets],
    queryFn: () => get<CellSummary[]>(cellPickerListPath(visibleColumns)),
    enabled: opened,
    // Showing a column that needs another set keeps the rows until its values arrive.
    placeholderData: (previous) => previous,
  });
  const groups = useQuery({
    queryKey: ["replicate-groups"],
    queryFn: () => get<ReplicateGroupSummary[]>("/api/replicate-groups"),
    enabled: opened,
  });
  const tree = useQuery({
    queryKey: ["tree"],
    queryFn: () => get<Tree>("/api/tree"),
    enabled: opened,
  });
  const needle = search.trim().toLowerCase();
  const matches = (value: string) => !needle || value.toLowerCase().includes(needle);
  const matchesCell = useCallback(
    (cell: CellPickerCell) =>
      (!needle || cell.name.toLowerCase().includes(needle)) &&
      cellMatchesPickerFilters(cell, pickerFilters) &&
      cellMatchesPickerColumnFilters(cell, columnFilters),
    [columnFilters, needle, pickerFilters],
  );
  const sourceFilterOptions = useMemo(() => {
    const availableCells = cells.data ?? [];
    const labelFor = (value: string, facet: "system" | "format" | "technique") => {
      if (value === UNKNOWN_CELL_PICKER_FACET) return "Unknown / other";
      if (facet === "system") {
        const labels: Record<string, string> = { biologic: "BioLogic", neware: "Neware", maccor: "Maccor" };
        return labels[value] ?? "Other";
      }
      if (facet === "format") {
        const friendly = value === ".xlsx" ? "Excel" : value.slice(1).toUpperCase();
        return `${friendly} (${value})`;
      }
      return value;
    };
    const options = (facet: "system" | "format" | "technique") => {
      return cellPickerFacetValues(availableCells, facet, pickerFilters)
        .map((value) => ({ value, label: labelFor(value, facet) }));
    };
    return {
      systems: options("system"),
      formats: options("format"),
      techniques: options("technique"),
    };
  }, [cells.data, pickerFilters]);
  const activePickerFilterCount =
    pickerFilters.sourceSystems.length +
    pickerFilters.fileFormats.length +
    pickerFilters.techniques.length;
  const folderRoot = currentFolderId ? findFolderInTree(tree.data?.folders ?? [], currentFolderId) : null;
  const visibleFolders = branchOnly && folderRoot ? [folderRoot] : tree.data?.folders ?? [];
  const cellPickerTableWidth =
    CELL_PICKER_SELECTION_COLUMN_WIDTH +
    visibleColumns.reduce((total, key) => total + cellColumnWidths[key], 0);
  const cellSummariesById = useMemo(
    () => new Map((cells.data ?? []).map((cell) => [cell.id, cell] as const)),
    [cells.data],
  );
  const pairing = analysisSpec.computation.cycle_pairing;
  const pickerCount = useCallback((cell: CellSummary | undefined) => {
    if (!cell) return { cycle_count: null };
    const extent = previewExtents.get(cell.id);
    if (extent?.scope === pickerCycleExtentKey(cell, pairing)) return { cycle_count: extent.count };
    return {
      cycle_count: cell.cycle_count_ready ? cell.total_cycles : null,
      recordedCountOnly: pickerNeedsCycleExtent(cell, pairing),
    };
  }, [previewExtents, pairing]);
  const filedReferences = useMemo(() => {
    const cellIds = new Set<number>();
    const groupIds = new Set<number>();
    collectFiledReferences(tree.data?.folders ?? [], cellIds, groupIds);
    return { cellIds, groupIds };
  }, [tree.data]);
  const existingCellIds = useMemo(
    () => new Set(existing.filter((entry) => entry.kind === "cell").map((entry) => entry.ref_id)),
    [existing],
  );
  const filedCellIds = filedReferences.cellIds;
  const filedGroupIds = filedReferences.groupIds;
  const cellRowsByFolderId = useMemo(() => {
    const rowsByFolderId = new Map<number, CellPickerCell[]>();
    const visit = (folders: FolderNode[]) => {
      for (const folder of folders) {
        const rows = folder.cells
          .map((cell) => {
            const summary = cellSummariesById.get(cell.id);
            return {
              ...cellPickerRowFields(summary),
              id: cell.id,
              name: cell.name,
              ...pickerCount(summary),
              max_specific_discharge_capacity_mah_g:
                cell.max_specific_discharge_capacity_mah_g,
            };
          })
          .filter(matchesCell);
        rowsByFolderId.set(folder.id, sortCellPickerCells(rows, cellSort));
        visit(folder.children);
      }
    };
    visit(tree.data?.folders ?? []);
    return rowsByFolderId;
  }, [cellSort, cellSummariesById, matchesCell, pickerCount, tree.data?.folders]);
  const unfiledCells = useMemo(
    () =>
      sortCellPickerCells(
        (cells.data ?? [])
          .filter((cell) => !cell.archived && !filedCellIds.has(cell.id))
          .map((cell): CellPickerCell => ({
            ...cellPickerRowFields(cell),
            id: cell.id,
            name: cell.name,
            ...pickerCount(cell),
            max_specific_discharge_capacity_mah_g: cell.max_specific_discharge_capacity_mah_g,
          }))
          .filter(matchesCell),
        cellSort,
      ),
    [cellSort, cells.data, filedCellIds, matchesCell, pickerCount],
  );
  const shownUnfiledCells = hideAddedCells
    ? unfiledCells.filter((cell) => !existingCellIds.has(cell.id))
    : unfiledCells;
  const visibleFolderCellIds = (folder: FolderNode): number[] => [
    ...(cellRowsByFolderId.get(folder.id) ?? [])
      .filter((cell) => !hideAddedCells || !existingCellIds.has(cell.id))
      .map((cell) => cell.id),
    ...folder.children.flatMap(visibleFolderCellIds),
  ];
  const visiblePickerCellIds = useMemo(() => {
    if (mode !== "cell") return [];
    const visibleIds = (folder: FolderNode): number[] => [
      ...(cellRowsByFolderId.get(folder.id) ?? [])
        .filter((cell) => !hideAddedCells || !existingCellIds.has(cell.id))
        .map((cell) => cell.id),
      ...folder.children.flatMap(visibleIds),
    ];
    return [
      ...visibleFolders.flatMap(visibleIds),
      ...((!branchOnly || !currentFolderId)
        ? shownUnfiledCells.map((cell) => cell.id)
        : []),
    ];
  }, [branchOnly, cellRowsByFolderId, currentFolderId, existingCellIds, hideAddedCells, mode, shownUnfiledCells, visibleFolders]);
  const defaultPreviewCellId = visiblePickerCellIds[0] ?? null;
  useEffect(() => {
    if (previewCellId !== null && !visiblePickerCellIds.includes(previewCellId)) {
      setPreviewCellId(defaultPreviewCellId);
    }
  }, [defaultPreviewCellId, previewCellId, visiblePickerCellIds]);
  const activePreviewCellId = resolveCellPickerPreviewCellId(
    previewCellId,
    defaultPreviewCellId,
    visiblePickerCellIds,
  );
  const previewCellSummary = activePreviewCellId === null
    ? undefined
    : cellSummariesById.get(activePreviewCellId);
  const previewCellSummaryLoaded = previewCellSummary !== undefined;
  const previewScope = previewCellSummary ? pickerCycleExtentKey(previewCellSummary, pairing) : "";
  const previewCount = pickerCount(previewCellSummary);
  const resolvingExtent = Boolean(previewCount.recordedCountOnly);
  const previewCycleCount = resolvingExtent ? 0 : previewCount.cycle_count ?? 0;
  const previewActiveMassMg = previewCellSummary?.scientific_metadata.active_mass_mg.effective_value ?? null;
  const previewActiveMassG = previewActiveMassMg !== null && Number.isFinite(previewActiveMassMg) && previewActiveMassMg > 0
    ? previewActiveMassMg / 1000
    : null;
  const previewHasVerifiedCycles = previewCycleCount > 0;
  const previewIsOcvOnly = Boolean(
    previewCellSummary?.source_facets?.length
    && previewCellSummary.source_facets.every((source) => source.technique?.trim().toLocaleUpperCase() === "OCV"),
  );
  const previewXAxis = previewVoltageXAxis;
  const edits = previewRanges?.scope === previewScope ? previewRanges : undefined;
  const voltageRange = pickerPreviewWindow(previewCycleCount, "voltage", edits?.voltage);
  const capacityRange = pickerPreviewWindow(previewCycleCount, "capacity", edits?.capacity);
  const { start: resolvedPreviewCycleStart, end: resolvedPreviewCycleEnd } = voltageRange;
  const { start: resolvedCapacityCycleStart, end: resolvedCapacityCycleEnd } = capacityRange;
  const activeRange = previewTab === "voltage" ? voltageRange : capacityRange;
  const changeRange = (range: PreviewCycleWindow) => setPreviewRanges({ ...edits, scope: previewScope, [previewTab]: range });
  useEffect(() => {
    if (!opened) return;
    setNormalizeCapacityByMass(previewActiveMassG !== null);
    setPreviewSurfaceMode("theme");
    if (previewIsOcvOnly) setPreviewVoltageXAxis("time");
  }, [opened, activePreviewCellId, previewActiveMassG, previewIsOcvOnly]);
  useEffect(() => {
    if (opened && previewCellSummaryLoaded && !resolvingExtent && !previewHasVerifiedCycles) setPreviewTab("voltage");
  }, [opened, previewCellSummaryLoaded, resolvingExtent, previewHasVerifiedCycles]);
  useEffect(() => {
    if (!opened) setPreviewRanges(undefined);
  }, [opened]);
  const previewSpec = useMemo<AnalysisSpec | null>(() => {
    if (activePreviewCellId === null) return null;
    return {
      ...analysisSpec,
      selection: {
        ...analysisSpec.selection,
        entries: [{ kind: "cell", ref_id: activePreviewCellId }],
        exclusions: [],
        hidden_replicate_group_ids: [],
      },
      computation: {
        ...analysisSpec.computation,
        cycle_range: {
          start: previewCycleCount > 0 ? resolvedPreviewCycleStart : 1,
          end: previewCycleCount > 0 ? resolvedPreviewCycleEnd : 1,
        },
        protocol_filter: { excluded_segment_ids: [], only_segment_ids: [] },
        time_capacity: {
          ...DEFAULT_TIME_CAPACITY,
          time_reference: "selected_range",
          x_axis: previewXAxis === "time" ? "time" : "capacity_mah",
          time_unit: "min",
          // Keep the phase labels (the compact route returns them too) so the
          // consecutive time path can separate charge and discharge points.
          display_mode: "consecutive",
          view: "voltage_current",
          cycle_start: previewCycleCount > 0 ? resolvedPreviewCycleStart : 1,
          cycle_end: previewCycleCount > 0 ? resolvedPreviewCycleEnd : 1,
          cycles: [],
          current_right: "none",
          voltage_channel: "voltage",
          voltage_channels: ["voltage"],
          max_points_per_cell: 600,
        },
      },
    };
  }, [activePreviewCellId, analysisSpec, previewCycleCount, previewXAxis, resolvedPreviewCycleEnd, resolvedPreviewCycleStart]);
  const previewQuery = useQuery({
    queryKey: ["analysis-cell-picker-preview", analysisId, previewScope, previewXAxis, resolvedPreviewCycleStart, resolvedPreviewCycleEnd],
    queryFn: ({ signal }) => postTimeCapacity<TimeCapacityResult>(
      `/api/analyses/${analysisId}/time-capacity`,
      {
        spec: previewSpec!,
        recompute: false,
        compact: true,
        viewport_width: 420,
        persist: false,
      },
      { signal },
    ),
    enabled:
      opened &&
      mode === "cell" &&
      (previewTab === "voltage" || resolvingExtent) &&
      previewCellSummaryLoaded &&
      previewSpec !== null,
    staleTime: 30_000,
    placeholderData: (previous, previousQuery) =>
      previousQuery?.queryKey[1] === analysisId
        ? previous
        : undefined,
    retry: false,
  });
  useEffect(() => {
    if (!resolvingExtent || activePreviewCellId === null || !previewQuery.data || previewQuery.isPlaceholderData) return;
    const count = previewQuery.data.paired_cycle_max ?? previewCount.cycle_count ?? 0;
    setPreviewExtents(previous => new Map(previous).set(activePreviewCellId, { scope: previewScope, count }));
  }, [resolvingExtent, activePreviewCellId, previewScope, previewCount.cycle_count, previewQuery.data, previewQuery.isPlaceholderData]);
  const matchingPreviewTrace = previewQuery.isPlaceholderData || resolvingExtent ? undefined : previewQuery.data?.cell_traces.find(
    (trace) => trace.cell_id === activePreviewCellId,
  );
  const [retainedPreview, setRetainedPreview] = useState<{
    trace: NonNullable<typeof matchingPreviewTrace>;
    xAxis: typeof previewXAxis;
  }>();
  useEffect(() => {
    if (matchingPreviewTrace) setRetainedPreview({ trace: matchingPreviewTrace, xAxis: previewXAxis });
  }, [matchingPreviewTrace, previewXAxis]);
  const waitingPreview = previewQuery.isFetching && retainedPreview?.trace.cell_id === activePreviewCellId
    ? retainedPreview : undefined;
  const previewTrace = matchingPreviewTrace ?? waitingPreview?.trace;
  const renderedPreviewXAxis = matchingPreviewTrace ? previewXAxis : waitingPreview?.xAxis ?? previewXAxis;
  const previewTraceIsUpdating = previewQuery.isFetching && !matchingPreviewTrace;
  const cyclePreviewSpec = useMemo<AnalysisSpec | null>(() => {
    if (activePreviewCellId === null || !previewHasVerifiedCycles) return null;
    return {
      ...analysisSpec,
      selection: {
        ...analysisSpec.selection,
        entries: [{ kind: "cell", ref_id: activePreviewCellId }],
        exclusions: [],
        hidden_replicate_group_ids: [],
      },
      computation: {
        ...analysisSpec.computation,
        cycle_range: { start: resolvedCapacityCycleStart, end: resolvedCapacityCycleEnd },
        exclude_check_cycles_every_n: 0,
        protocol_filter: { excluded_segment_ids: [], only_segment_ids: [] },
      },
    };
  }, [activePreviewCellId, analysisSpec, previewHasVerifiedCycles, resolvedCapacityCycleEnd, resolvedCapacityCycleStart]);
  const cyclePreviewQuery = useQuery({
    queryKey: ["analysis-cell-picker-cycle-preview", analysisId, previewScope, resolvedCapacityCycleStart, resolvedCapacityCycleEnd],
    queryFn: ({ signal }) => post<ComputeResult>(`/api/analyses/${analysisId}/compute`, {
      spec: cyclePreviewSpec,
      cache_only: false,
    }, { signal }),
    enabled: opened && mode === "cell" && previewTab === "capacity" && cyclePreviewSpec !== null,
    staleTime: 30_000,
    placeholderData: (previous, previousQuery) =>
      previousQuery?.queryKey[1] === analysisId ? previous : undefined,
    retry: false,
  });
  const previewChartData = useMemo(() => {
    if (!previewTrace) return [];
    const rawX = renderedPreviewXAxis === "time" ? previewTrace.time_s : previewTrace.capacity_mah;
    const x = previewTrace.display_x?.length === previewTrace.cycle.length
      ? previewTrace.display_x
      : rawX.map((value) => value === null ? null : renderedPreviewXAxis === "time" ? value / 60 : value);
    const voltage = previewTrace.voltage_v_by_channel?.voltage ?? previewTrace.voltage_v;
    return cellPreviewVoltageTraces([{
      x,
      voltage,
      current: previewTrace.current_ma,
      voltageColor: PLOT_PALETTES.app[0],
      currentColor: PLOT_PALETTES.app[1],
    }]);
  }, [previewTrace, renderedPreviewXAxis]);
  const matchingCyclePreviewSeries = cyclePreviewQuery.isPlaceholderData ? undefined : cyclePreviewQuery.data?.cell_series.find(
    (series) => series.cell_id === activePreviewCellId,
  );
  const [retainedCyclePreviewSeries, setRetainedCyclePreviewSeries] = useState<typeof matchingCyclePreviewSeries>();
  useEffect(() => {
    if (matchingCyclePreviewSeries) setRetainedCyclePreviewSeries(matchingCyclePreviewSeries);
  }, [matchingCyclePreviewSeries]);
  const cyclePreviewSeries = matchingCyclePreviewSeries
    ?? (cyclePreviewQuery.isFetching && retainedCyclePreviewSeries?.cell_id === activePreviewCellId ? retainedCyclePreviewSeries : undefined);
  const cyclePreviewIsUpdating = cyclePreviewQuery.isFetching && !matchingCyclePreviewSeries;
  const previewCeRange = useMemo(
    () => paddedEfficiencyRange(cyclePreviewSeries?.quantities.coulombic_efficiency_pct ?? []),
    [cyclePreviewSeries],
  );
  const previewCycleChartData = useMemo(() => {
    if (!cyclePreviewSeries) return [];
    const quantities = cyclePreviewSeries.quantities;
    return cellPreviewCapacityTraces([{
      x: cyclePreviewSeries.x,
      chargeCapacityMah: quantities.charge_capacity_mah,
      dischargeCapacityMah: quantities.discharge_capacity_mah,
      efficiencyX: cyclePreviewSeries.x,
      efficiencyPct: quantities.coulombic_efficiency_pct,
      massG: previewActiveMassG,
      chargeColor: PLOT_PALETTES.app[0],
      dischargeColor: PLOT_PALETTES.app[1],
      efficiencyColor: PLOT_PALETTES.app[2],
    }], previewCapacityMode, normalizeCapacityByMass);
  }, [cyclePreviewSeries, normalizeCapacityByMass, previewActiveMassG, previewCapacityMode, previewPlotColors.text]);
  const previewVoltageLayout = useMemo(
    () => cellPreviewVoltageLayout(
      previewPlotColors,
      renderedPreviewXAxis === "time" ? "Time (min)" : "Capacity (mAh)",
      `cell-picker-voltage-${renderedPreviewXAxis}`,
    ),
    [previewPlotColors, renderedPreviewXAxis],
  );
  const previewCapacityLayout = useMemo(
    () => cellPreviewCapacityLayout(
      previewPlotColors,
      `Capacity (${normalizeCapacityByMass && previewActiveMassG ? "mAh/g" : "mAh"})`,
      previewCeRange,
      `cell-picker-capacity-${normalizeCapacityByMass && previewActiveMassG !== null ? "mAh-per-g" : "mAh"}`,
    ),
    [normalizeCapacityByMass, previewActiveMassG, previewCeRange, previewPlotColors],
  );
  const previewPlotConfig = useMemo(() => ({ responsive: true, displayModeBar: false }), []);
  const previewPlotStyle = useMemo(() => ({ width: "100%", height: 352, fontWeight: 400 as const }), []);
  const voltageTab = previewTab === "voltage";
  const previewData = voltageTab ? previewChartData : previewCycleChartData;
  const previewUpdating = resolvingExtent ? previewQuery.isFetching : voltageTab ? previewTraceIsUpdating : cyclePreviewIsUpdating;
  const previewError = (resolvingExtent || voltageTab ? previewQuery : cyclePreviewQuery).isError;
  const unfiledGroups = (groups.data ?? []).filter(
    (group) => !filedGroupIds.has(group.id) && matches(group.name)
  );

  const keyOf = (entry: SelectionEntry) => `${entry.kind}:${entry.ref_id}`;
  const entryOf = (key: string): SelectionEntry => {
    const [kind, id] = key.split(":");
    return { kind: kind as SelectionEntry["kind"], ref_id: Number(id) };
  };
  const has = (entry: SelectionEntry) =>
    existing.some((e) => e.kind === entry.kind && e.ref_id === entry.ref_id);
  const preventShiftTextSelection = (event: ReactMouseEvent) => {
    if (event.shiftKey) event.preventDefault();
  };
  const resizeCellColumnBy = (key: CellPickerSortKey, delta: number) => {
    setCellColumnWidths((current) => ({
      ...current,
      [key]: Math.max(minCellPickerColumnWidth(key), current[key] + delta),
    }));
  };
  const cellPickerSplitShareForX = (clientX: number) => {
    const bounds = cellPickerSplitRef.current?.getBoundingClientRect();
    if (!bounds || bounds.width <= 0) return cellPickerTableShare;
    const minShare = Math.max(30, Math.min(72, (460 / bounds.width) * 100));
    const maxShare = Math.max(minShare, Math.min(82, 100 - (320 / bounds.width) * 100));
    return Math.max(minShare, Math.min(maxShare, ((clientX - bounds.left) / bounds.width) * 100));
  };
  const cellPickerSplitLimitsForWidth = (width: number) => {
    const minShare = width > 0 ? Math.max(30, Math.min(72, (460 / width) * 100)) : 30;
    const maxShare = width > 0 ? Math.max(minShare, Math.min(82, 100 - (320 / width) * 100)) : 82;
    return { minShare, maxShare };
  };
  const cellPickerSplitLimits = () => {
    const bounds = cellPickerSplitRef.current?.getBoundingClientRect();
    return cellPickerSplitLimitsForWidth(bounds?.width ?? cellPickerSplitWidth);
  };
  const adjustCellPickerSplit = (delta: number) => {
    const { minShare, maxShare } = cellPickerSplitLimits();
    setCellPickerTableShare((current) => Math.max(minShare, Math.min(maxShare, current + delta)));
  };
  const startCellColumnResize = (key: CellPickerSortKey, event: ReactPointerEvent) => {
    event.preventDefault();
    event.stopPropagation();
    columnResizeCleanup.current?.();

    const startX = event.clientX;
    const pointerId = event.pointerId;
    const startWidth = cellColumnWidths[key];
    const startTableWidth = cellPickerTableWidth;
    let latestX = startX;
    let animationFrame: number | null = null;
    let active = true;
    const widthAt = (clientX: number) =>
      Math.max(minCellPickerColumnWidth(key), startWidth + clientX - startX);
    const applyWidthToDom = (width: number) => {
      const column = cellPickerColumnRefs.current[key];
      if (column) column.style.width = `${width}px`;
      if (cellPickerTableRef.current) {
        cellPickerTableRef.current.style.width =
          `max(100%, ${startTableWidth + width - startWidth}px)`;
      }
    };
    const applyPendingWidth = () => {
      animationFrame = null;
      if (active) applyWidthToDom(widthAt(latestX));
    };
    const removeListeners = () => {
      if (animationFrame !== null) cancelAnimationFrame(animationFrame);
      animationFrame = null;
      window.removeEventListener("pointermove", onPointerMove);
      window.removeEventListener("pointerup", onPointerUp);
      window.removeEventListener("pointercancel", onPointerCancel);
      window.removeEventListener("blur", onWindowBlur);
      if (columnResizeCleanup.current === cancelResize) columnResizeCleanup.current = null;
    };
    const cancelResize = () => {
      if (!active) return;
      active = false;
      removeListeners();
    };
    const finishResize = (clientX?: number) => {
      if (!active) return;
      if (clientX !== undefined) latestX = clientX;
      active = false;
      const width = widthAt(latestX);
      applyWidthToDom(width);
      setCellColumnWidths((current) =>
        current[key] === width ? current : { ...current, [key]: width },
      );
      removeListeners();
    };
    const onPointerMove = (moveEvent: PointerEvent) => {
      if (moveEvent.pointerId !== pointerId) return;
      latestX = moveEvent.clientX;
      if (animationFrame === null) {
        animationFrame = requestAnimationFrame(applyPendingWidth);
      }
    };
    const onPointerUp = (upEvent: PointerEvent) => {
      if (upEvent.pointerId === pointerId) finishResize(upEvent.clientX);
    };
    const onPointerCancel = (cancelEvent: PointerEvent) => {
      if (cancelEvent.pointerId === pointerId) finishResize(cancelEvent.clientX);
    };
    const onWindowBlur = () => finishResize();

    columnResizeCleanup.current = cancelResize;
    window.addEventListener("pointermove", onPointerMove);
    window.addEventListener("pointerup", onPointerUp);
    window.addEventListener("pointercancel", onPointerCancel);
    window.addEventListener("blur", onWindowBlur);
  };

  const folderEntries = (folder: FolderNode): SelectionEntry[] => {
    const own =
      mode === "cell"
        ? (cellRowsByFolderId.get(folder.id) ?? [])
            .map((cell) => ({ kind: "cell" as const, ref_id: cell.id }))
        : folder.replicate_groups
            .filter((group) => matches(group.name))
            .map((group) => ({ kind: "replicate_group" as const, ref_id: group.id }));
    return [...own, ...folder.children.flatMap(folderEntries)].filter((entry) => !has(entry));
  };

  const visibleEntryKeys = [
    ...visibleFolders.flatMap(folderEntries).map(keyOf),
    ...((!branchOnly || !currentFolderId)
      ? mode === "cell"
        ? shownUnfiledCells
            .filter((cell) => !has({ kind: "cell", ref_id: cell.id }))
            .map((cell) => keyOf({ kind: "cell", ref_id: cell.id }))
        : unfiledGroups.map((group) => keyOf({ kind: "replicate_group", ref_id: group.id }))
      : []),
  ];
  const visibleSelectableCellKeys =
    mode === "cell"
      ? Array.from(
          new Set(
            visibleEntryKeys.filter((key) => key.startsWith("cell:") && !has(entryOf(key))),
          ),
        )
      : [];
  const bulkSelectionState = cellPickerBulkSelectionState(visibleSelectableCellKeys, selected);

  const toggleAllVisibleCells = () => {
    if (visibleSelectableCellKeys.length === 0) return;
    const selectVisible = !bulkSelectionState.checked;
    setSelected((current) => toggleCellPickerBulkSelection(current, visibleSelectableCellKeys));
    setLastSelectedKey(
      selectVisible
        ? visibleSelectableCellKeys[visibleSelectableCellKeys.length - 1] ?? null
        : null,
    );
  };

  const toggleEntry = (
    entry: SelectionEntry,
    event?: Pick<ReactMouseEvent, "shiftKey">,
  ) => {
    if (has(entry)) return;
    const key = keyOf(entry);
    setSelected((current) => {
      const next = new Set(current);
      if (event?.shiftKey && lastSelectedKey) {
        const start = visibleEntryKeys.indexOf(lastSelectedKey);
        const end = visibleEntryKeys.indexOf(key);
        if (start >= 0 && end >= 0) {
          const [from, to] = start < end ? [start, end] : [end, start];
          visibleEntryKeys.slice(from, to + 1).forEach((candidate) => next.add(candidate));
        } else if (next.has(key)) {
          next.delete(key);
        } else {
          next.add(key);
        }
      } else {
        if (next.has(key)) next.delete(key);
        else next.add(key);
      }
      return next;
    });
    setLastSelectedKey(key);
  };

  const toggleFolder = (folder: FolderNode) => {
    const keys = folderEntries(folder).map(keyOf);
    if (!keys.length) return;
    setSelected((current) => {
      const next = new Set(current);
      const allSelected = keys.every((key) => next.has(key));
      keys.forEach((key) => {
        if (allSelected) next.delete(key);
        else next.add(key);
      });
      return next;
    });
  };

  const availableEntryKeys = [
    ...(cells.data ?? []).map((cell) => keyOf({ kind: "cell", ref_id: cell.id })),
    ...(groups.data ?? []).map((group) =>
      keyOf({ kind: "replicate_group", ref_id: group.id }),
    ),
  ];
  const existingEntryKeys = new Set(existing.map(keyOf));
  const selectedEntries = selectableCellPickerSelection(
    selected,
    availableEntryKeys,
    existingEntryKeys,
  ).map(entryOf);

  const defaultColumnFilter = (key: CellPickerSortKey): CellPickerColumnFilter => ({
    operator: cellPickerColumn(key).kind === "text"
      ? "contains"
      : cellPickerColumn(key).kind === "date"
        ? "before"
        : "eq",
    value: "",
    secondValue: "",
  });
  const updateColumnFilter = (
    key: CellPickerSortKey,
    patch: Partial<CellPickerColumnFilter>,
  ) => {
    setColumnFilters((current) => updateCellPickerColumnFilterDraft(
      current,
      key,
      defaultColumnFilter(key),
      patch,
    ));
  };

  const renderColumnFilterControls = (key: CellPickerSortKey, label: string) => {
    const filter = columnFilters[key] ?? defaultColumnFilter(key);
    const kind = cellPickerColumn(key).kind;
    const isName = kind === "text";
    const isNumber = kind === "number";
    const isDate = kind === "date";
    const operatorOptions: { value: CellPickerColumnFilterOperator; label: string }[] = isName
      ? [{ value: "contains", label: "Contains" }, { value: "equals", label: "Equals" }]
      : isNumber
        ? [
            { value: "eq", label: "Equals" },
            { value: "gt", label: "Greater than" },
            { value: "lt", label: "Less than" },
            { value: "between", label: "Between" },
          ]
        : [
            { value: "before", label: "Before" },
            { value: "after", label: "After" },
            { value: "between", label: "Between" },
          ];
    return (
      <Stack gap="xs" w={270}>
        <Text size="xs" fw={700}>Sort</Text>
        <Group grow gap={6}>
          <Button
            size="xs"
            variant={cellSort.primary?.key === key && cellSort.primary.direction === "asc" ? "light" : "default"}
            onClick={() => setCellSort({ primary: { key, direction: "asc" } })}
          >
            Sort ascending
          </Button>
          <Button
            size="xs"
            variant={cellSort.primary?.key === key && cellSort.primary.direction === "desc" ? "light" : "default"}
            onClick={() => setCellSort({ primary: { key, direction: "desc" } })}
          >
            Sort descending
          </Button>
        </Group>
        {cellSort.primary && (
          <Button size="xs" variant="subtle" onClick={() => setCellSort(EMPTY_CELL_PICKER_SORT)}>
            Clear sorting
          </Button>
        )}
        <Divider />
        <Text size="xs" fw={700}>Filter {label.toLowerCase()}</Text>
        <Select
          size="xs"
          aria-label={`${label} filter condition`}
          value={filter.operator}
          data={operatorOptions}
          onChange={(operator) => updateColumnFilter(key, { operator: operator ?? defaultColumnFilter(key).operator })}
          comboboxProps={{ withinPortal: false }}
        />
        {isName ? (
          <TextInput
            size="xs"
            aria-label={`${label} filter value`}
            placeholder="Enter text"
            value={filter.value}
            onChange={(event) => updateColumnFilter(key, { value: event.currentTarget.value })}
          />
        ) : isNumber ? (
          <Group grow gap={6}>
            <NumberInput
              size="xs"
              aria-label={`${label} filter ${filter.operator === "between" ? "minimum" : "value"}`}
              placeholder={filter.operator === "between" ? "Minimum" : "Value"}
              value={filter.value}
              onChange={(value) => updateColumnFilter(key, { value: String(value ?? "") })}
              hideControls
            />
            {filter.operator === "between" && (
              <NumberInput
                size="xs"
                aria-label={`${label} filter maximum`}
                placeholder="Maximum"
                value={filter.secondValue}
                onChange={(value) => updateColumnFilter(key, { secondValue: String(value ?? "") })}
                hideControls
              />
            )}
          </Group>
        ) : isDate ? (
          <Group grow gap={6}>
            <TextInput
              size="xs"
              type="date"
              aria-label={`${label} filter ${filter.operator === "between" ? "start date" : "date"}`}
              value={filter.value}
              onChange={(event) => updateColumnFilter(key, { value: event.currentTarget.value })}
            />
            {filter.operator === "between" && (
              <TextInput
                size="xs"
                type="date"
                aria-label={`${label} filter end date`}
                value={filter.secondValue}
                onChange={(event) => updateColumnFilter(key, { secondValue: event.currentTarget.value })}
              />
            )}
          </Group>
        ) : null}
        {cellPickerColumnHasFilter(columnFilters[key], key) && (
          <Button size="xs" variant="subtle" onClick={() => updateColumnFilter(key, { value: "", secondValue: "" })}>
            Clear this filter
          </Button>
        )}
      </Stack>
    );
  };

  const renderCellSortHeader = (key: CellPickerSortKey, label: string, right = false) => {
    const primary = cellSort.primary?.key === key ? cellSort.primary : null;
    const activeSort: CellPickerSort | null = primary;
    return (
      <Table.Th
        key={key}
        ta={right ? "right" : "left"}
        aria-sort={activeSort ? (activeSort.direction === "asc" ? "ascending" : "descending") : "none"}
        style={{
          position: "sticky",
          top: 0,
          zIndex: 4,
          width: cellColumnWidths[key],
          background: "var(--mantine-color-body)",
          boxShadow: "0 1px 0 var(--mantine-color-default-border)",
        }}
      >
        <Group wrap="nowrap" gap={2} justify="space-between" pr={12}>
          <UnstyledButton
            aria-label={`${activeSort ? "Change sort direction for" : "Click to sort by"} ${label}${activeSort ? `, currently ${activeSort.direction === "asc" ? "ascending" : "descending"}` : ""}`}
            title={`Click to sort by ${label}`}
            onClick={() => setCellSort((current) => nextCellPickerSort(current, key))}
            style={{ minWidth: 0, flex: "1 1 auto", cursor: "pointer" }}
          >
            <Group gap={4} wrap="nowrap" justify={right ? "flex-end" : "flex-start"}>
              <Text size="xs" fw={700} c="dimmed" truncate>{label}</Text>
              {activeSort ? (
                <IconChevronDown
                  size={12}
                  style={{ flexShrink: 0, transform: activeSort.direction === "asc" ? "rotate(180deg)" : undefined }}
                />
              ) : <IconArrowsSort size={12} color="var(--mantine-color-dimmed)" />}
            </Group>
          </UnstyledButton>
          <Popover
            opened={openColumnFilter === key}
            onChange={(opened) => setOpenColumnFilter(opened ? key : null)}
            position="bottom-end"
            shadow="md"
            withinPortal
          >
            <Popover.Target>
              <Tooltip label={`Sort and filter ${label}`}>
                <ActionIcon
                  size="sm"
                  variant={cellPickerColumnHasFilter(columnFilters[key], key) ? "filled" : "subtle"}
                  color={cellPickerColumnHasFilter(columnFilters[key], key) ? "primary" : "gray"}
                  aria-label={`Sort and filter ${label}`}
                  aria-expanded={openColumnFilter === key}
                  onClick={(event) => {
                    event.preventDefault();
                    event.stopPropagation();
                    setOpenColumnFilter((current) => current === key ? null : key);
                  }}
                  style={{ flex: "0 0 auto" }}
                >
                  <IconFilter size={14} />
                </ActionIcon>
              </Tooltip>
            </Popover.Target>
            <Popover.Dropdown p="sm">
              {renderColumnFilterControls(key, label)}
            </Popover.Dropdown>
          </Popover>
        </Group>
        <Box
          component="span"
          role="separator"
          aria-orientation="vertical"
          aria-label={`Resize ${label} column`}
          tabIndex={0}
          onPointerDown={(event) => startCellColumnResize(key, event)}
          onKeyDown={(event) => {
            if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") return;
            event.preventDefault();
            event.stopPropagation();
            resizeCellColumnBy(key, event.key === "ArrowRight" ? 16 : -16);
          }}
          style={{
            position: "absolute",
            top: 0,
            right: 0,
            bottom: 0,
            width: 10,
            cursor: "col-resize",
            touchAction: "none",
            zIndex: 1,
          }}
        >
          <Box
            component="span"
            aria-hidden="true"
            style={{
              position: "absolute",
              top: "25%",
              bottom: "25%",
              left: 4,
              width: 1,
              background: "var(--mantine-color-default-border)",
            }}
          />
        </Box>
      </Table.Th>
    );
  };

  const renderFolderRows = (folder: FolderNode, depth: number): ReactNode[] => {
    const entries = folderEntries(folder);
    const visibleFolderCells = (cellRowsByFolderId.get(folder.id) ?? []).filter(
      (cell) => !hideAddedCells || !existingCellIds.has(cell.id),
    );
    const selectedCount = entries.filter((entry) => selected.has(keyOf(entry))).length;
    const rows: ReactNode[] = [
      <Table.Tr key={`folder-${folder.id}`} style={{ cursor: entries.length ? "pointer" : "default" }}>
        <Table.Td w={CELL_PICKER_SELECTION_COLUMN_WIDTH}>
          <Checkbox
            styles={CELL_PICKER_CENTERED_CHECKBOX}
            checked={entries.length > 0 && selectedCount === entries.length}
            indeterminate={selectedCount > 0 && selectedCount < entries.length}
            disabled={!entries.length}
            onChange={() => toggleFolder(folder)}
          />
        </Table.Td>
        <Table.Td colSpan={mode === "cell" ? visibleColumns.length : 1}>
          <Group
            gap={6}
            pl={depth * 16}
            wrap="nowrap"
            style={{ minWidth: 0, width: "100%", overflow: "hidden" }}
          >
            <IconFolder size={14} color="var(--mantine-primary-color-6)" style={{ flexShrink: 0 }} />
            <Text
              size="xs"
              fw={700}
              c="dimmed"
              truncate
              title={folder.name}
              style={{ minWidth: 0, flex: "0 1 auto", whiteSpace: "nowrap" }}
            >
              {folder.name}
            </Text>
            {entries.length > 0 && (
              <Badge size="xs" variant="light" style={{ flex: "0 0 auto" }}>
                {entries.length}
              </Badge>
            )}
          </Group>
        </Table.Td>
      </Table.Tr>,
    ];
    if (mode === "cell") {
      visibleFolderCells.forEach((cell) => {
          const entry: SelectionEntry = { kind: "cell", ref_id: cell.id };
          const key = keyOf(entry);
          const added = has(entry);
          rows.push(
            <Table.Tr
              key={`cell-${folder.id}-${cell.id}`}
              bg={activePreviewCellId === cell.id
                ? "light-dark(var(--mantine-primary-color-0), var(--mantine-color-dark-5))"
                : selected.has(key) ? "light-dark(var(--mantine-primary-color-0), var(--mantine-primary-color-9))" : undefined}
              aria-selected={activePreviewCellId === cell.id}
              tabIndex={0}
              style={{
                cursor: "pointer",
                boxShadow: activePreviewCellId === cell.id
                  ? "inset 3px 0 var(--mantine-primary-color-6)"
                  : undefined,
              }}
              onMouseDown={preventShiftTextSelection}
              onClick={(event) => {
                setPreviewCellId(cell.id);
                if (event.shiftKey) toggleEntry(entry, event);
              }}
              onKeyDown={(event) => {
                if (event.key === "Enter" || event.key === " ") {
                  event.preventDefault();
                  setPreviewCellId(cell.id);
                }
              }}
            >
              <Table.Td w={CELL_PICKER_SELECTION_COLUMN_WIDTH}>
                <Checkbox
                  styles={CELL_PICKER_CENTERED_CHECKBOX}
                  checked={added || selected.has(key)}
                  disabled={added}
                  aria-label={`${selected.has(key) ? "Remove" : "Add"} ${cell.name} ${selected.has(key) ? "from" : "to"} selection`}
                  onClick={(event) => event.stopPropagation()}
                  onChange={(event) => toggleEntry(entry, {
                    shiftKey: (event.nativeEvent as MouseEvent).shiftKey,
                  })}
                />
              </Table.Td>
              <Table.Td>
                <Group
                  gap={6}
                  pl={(depth + 1) * 16}
                  wrap="nowrap"
                  style={{ minWidth: 0, width: "100%", overflow: "hidden" }}
                >
                  <IconDatabase size={14} color={selected.has(key) || activePreviewCellId === cell.id ? "light-dark(var(--mantine-color-gray-7), var(--mantine-color-gray-1))" : "var(--mantine-color-gray-6)"} style={{ flexShrink: 0 }} />
                  <Text
                    size="sm"
                    fw={600}
                    c={selected.has(key) || activePreviewCellId === cell.id ? CELL_PICKER_SELECTED_TEXT_COLOR : undefined}
                    truncate
                    title={cell.name}
                    style={{ minWidth: 0, flex: "1 1 auto", whiteSpace: "nowrap" }}
                  >
                    {cell.name}
                  </Text>
                  {activePreviewCellId === cell.id && (
                    <Badge size="xs" variant="light" color="primary" style={{ flex: "0 0 auto" }}>
                      Preview
                    </Badge>
                  )}
                  {added && (
                    <Badge size="xs" variant="light" color="gray" style={{ flex: "0 0 auto" }}>
                      Added
                    </Badge>
                  )}
                </Group>
              </Table.Td>
              <CellPickerColumnCells cell={cell} columns={visibleColumns} selected={selected.has(key)} />
            </Table.Tr>
          );
        });
    } else {
      folder.replicate_groups
        .filter((group) => matches(group.name))
        .forEach((group) => {
          const entry: SelectionEntry = { kind: "replicate_group", ref_id: group.id };
          const key = keyOf(entry);
          const added = has(entry);
          rows.push(
            <Table.Tr
              key={`group-${folder.id}-${group.id}`}
              bg={selected.has(key) ? "light-dark(var(--mantine-primary-color-0), var(--mantine-primary-color-9))" : undefined}
              style={{ cursor: added ? "default" : "pointer" }}
              onMouseDown={preventShiftTextSelection}
              onClick={(event) => toggleEntry(entry, event)}
            >
              <Table.Td w={CELL_PICKER_SELECTION_COLUMN_WIDTH}>
                <Checkbox styles={CELL_PICKER_CENTERED_CHECKBOX} checked={added || selected.has(key)} disabled={added} readOnly />
              </Table.Td>
              <Table.Td>
                <Group gap={6} pl={(depth + 1) * 16}>
                  <IconLayersIntersect size={14} color="var(--mantine-primary-color-6)" />
                  <div>
                    <Text size="sm" fw={600} c={selected.has(key) ? CELL_PICKER_SELECTED_TEXT_COLOR : undefined} truncate>
                      {group.name}
                    </Text>
                    <Text size="xs" c={selected.has(key) ? CELL_PICKER_SELECTED_TEXT_COLOR : "dimmed"}>
                      {group.cell_ids.length} cells
                    </Text>
                  </div>
                  {added && (
                    <Badge size="xs" variant="light" color="gray">
                      Added
                    </Badge>
                  )}
                </Group>
              </Table.Td>
            </Table.Tr>
          );
        });
    }
    folder.children.forEach((child) => rows.push(...renderFolderRows(child, depth + 1)));
    return rows;
  };

  return (
    <Modal
      opened={opened}
      onClose={onClose}
      title="Add to plot"
      size="min(1680px, calc(100vw - 32px))"
      styles={{
        content: { height: "min(900px, calc(100vh - 96px))", maxHeight: "calc(100vh - 96px)", display: "flex", flexDirection: "column" },
        body: { flex: "1 1 auto", minHeight: 0, display: "flex", flexDirection: "column" },
      }}
      style={{
        "--mantine-font-size-xs": "calc((0.75rem * var(--mantine-scale) + 0.1667rem) * var(--cellxplorer-ui-zoom, 1))",
        "--mantine-font-size-sm": "calc((0.875rem * var(--mantine-scale) + 0.1667rem) * var(--cellxplorer-ui-zoom, 1))",
        "--mantine-font-size-md": "calc((1rem * var(--mantine-scale) + 0.1667rem) * var(--cellxplorer-ui-zoom, 1))",
        "--mantine-font-size-lg": "calc((1.125rem * var(--mantine-scale) + 0.1667rem) * var(--cellxplorer-ui-zoom, 1))",
        "--mantine-font-size-xl": "calc((1.25rem * var(--mantine-scale) + 0.1667rem) * var(--cellxplorer-ui-zoom, 1))",
      } as CSSProperties}
    >
      <Stack gap="sm" style={{ height: "100%", minHeight: 0 }}>
        <Group justify="space-between" align="center">
          <SegmentedControl
            size="xs"
            value={mode}
            onChange={(value) => setMode(value as "replicate_group" | "cell")}
            data={[
              { value: "cell", label: "Cells" },
              { value: "replicate_group", label: "Replicates" },
            ]}
          />
          <Switch
            size="sm"
            label="Current branch only"
            checked={branchOnly}
            disabled={!currentFolderId}
            onChange={(event) => setBranchOnly(event.currentTarget.checked)}
          />
        </Group>
        <Group align="center" gap="xs" wrap="nowrap">
          <TextInput
            size="sm"
            leftSection={<IconSearch size={15} />}
            placeholder={mode === "cell" ? "Search cells" : "Search replicates"}
            value={search}
            onChange={(event) => setSearch(event.currentTarget.value)}
            style={{ flex: "1 1 auto", minWidth: 0 }}
          />
          {mode === "cell" && (
            <Group gap="xs" wrap="nowrap" style={{ flex: "0 0 auto" }}>
              <Popover
                opened={filtersOpened}
                onChange={setFiltersOpened}
                position="bottom-end"
                shadow="md"
                withinPortal
              >
                <Popover.Target>
                  <Button
                    size="sm"
                    variant={activePickerFilterCount ? "light" : "default"}
                    leftSection={<IconFilter size={16} />}
                    rightSection={activePickerFilterCount > 0 ? <Badge size="xs">{activePickerFilterCount}</Badge> : undefined}
                    onClick={() => setFiltersOpened((opened) => !opened)}
                    aria-expanded={filtersOpened}
                    aria-label={activePickerFilterCount ? `Filters, ${activePickerFilterCount} selections active` : "Filters"}
                  >
                    Filters
                  </Button>
                </Popover.Target>
                <Popover.Dropdown p="sm" style={{ width: 900, maxWidth: "calc(100vw - 64px)" }}>
                  <Stack gap="sm">
                    <Group grow align="flex-start" wrap="nowrap">
                      <MultiSelect
                        label="Source system"
                        placeholder="Any system"
                        size="sm"
                        data={sourceFilterOptions.systems}
                        value={[...pickerFilters.sourceSystems]}
                        onChange={(sourceSystems) => setPickerFilters((current) =>
                          updateCellPickerFacetFilters(cells.data ?? [], current, "system", sourceSystems))}
                        searchable
                        clearable
                        hidePickedOptions={false}
                        maxDropdownHeight={240}
                        comboboxProps={{ withinPortal: false }}
                        renderOption={({ option, checked }) => (
                          <Group gap="xs" wrap="nowrap">
                            <Checkbox size="xs" checked={checked} readOnly tabIndex={-1} aria-hidden="true" />
                            <Text size="sm">{option.label}</Text>
                          </Group>
                        )}
                        nothingFoundMessage="No source systems"
                      />
                      <MultiSelect
                        label="File format"
                        placeholder="Any format"
                        size="sm"
                        data={sourceFilterOptions.formats}
                        value={[...pickerFilters.fileFormats]}
                        onChange={(fileFormats) => setPickerFilters((current) =>
                          updateCellPickerFacetFilters(cells.data ?? [], current, "format", fileFormats))}
                        searchable
                        clearable
                        hidePickedOptions={false}
                        maxDropdownHeight={240}
                        comboboxProps={{ withinPortal: false }}
                        renderOption={({ option, checked }) => (
                          <Group gap="xs" wrap="nowrap">
                            <Checkbox size="xs" checked={checked} readOnly tabIndex={-1} aria-hidden="true" />
                            <Text size="sm">{option.label}</Text>
                          </Group>
                        )}
                        nothingFoundMessage="No file formats"
                      />
                      <MultiSelect
                        label="Technique / protocol"
                        placeholder="Any technique"
                        size="sm"
                        data={sourceFilterOptions.techniques}
                        value={[...pickerFilters.techniques]}
                        onChange={(techniques) => setPickerFilters((current) =>
                          updateCellPickerFacetFilters(cells.data ?? [], current, "technique", techniques))}
                        searchable
                        clearable
                        hidePickedOptions={false}
                        maxDropdownHeight={240}
                        comboboxProps={{ withinPortal: false }}
                        renderOption={({ option, checked }) => (
                          <Group gap="xs" wrap="nowrap">
                            <Checkbox size="xs" checked={checked} readOnly tabIndex={-1} aria-hidden="true" />
                            <Text size="sm">{option.label}</Text>
                          </Group>
                        )}
                        nothingFoundMessage="No techniques or protocols"
                      />
                    </Group>
                    <Divider />
                    <Group justify="flex-end">
                      <Button
                        size="xs"
                        variant="subtle"
                        disabled={activePickerFilterCount === 0}
                        onClick={() => setPickerFilters(EMPTY_CELL_PICKER_FILTERS)}
                      >
                        Clear all
                      </Button>
                    </Group>
                  </Stack>
                </Popover.Dropdown>
              </Popover>
              <Button
                size="sm"
                variant={bulkSelectionState.checked ? "light" : "default"}
                leftSection={
                  bulkSelectionState.checked ? (
                    <IconSquareCheck size={16} />
                  ) : bulkSelectionState.indeterminate ? (
                    <IconSquareMinus size={16} />
                  ) : (
                    <IconSquare size={16} />
                  )
                }
                aria-label={
                  bulkSelectionState.checked
                    ? `Deselect all ${visibleSelectableCellKeys.length} shown cells`
                    : `Select all ${visibleSelectableCellKeys.length} shown cells (${bulkSelectionState.selectedCount} currently selected)`
                }
                disabled={visibleSelectableCellKeys.length === 0}
                onClick={toggleAllVisibleCells}
              >
                {bulkSelectionState.checked ? "Deselect shown" : "Select all shown"}
              </Button>
              <Button
                size="sm"
                variant={hideAddedCells ? "light" : "default"}
                leftSection={hideAddedCells ? <IconEye size={16} /> : <IconEyeOff size={16} />}
                aria-pressed={hideAddedCells}
                disabled={existingCellIds.size === 0}
                onClick={() => setHideAddedCells((current) => !current)}
              >
                {hideAddedCells ? "Show cells in plot" : "Hide cells in plot"}
              </Button>
            </Group>
          )}
        </Group>
        <Box
          ref={setCellPickerSplitRef}
          style={{
            display: "grid",
            gridTemplateColumns: mode === "cell"
              ? `minmax(0, ${cellPickerTableShare}fr) 12px minmax(280px, ${100 - cellPickerTableShare}fr)`
              : "minmax(0, 1fr)",
            gap: 0,
            minWidth: 0,
            minHeight: 0,
            flex: "1 1 auto",
            alignItems: "stretch",
          }}
        >
        <Box id="analysis-cell-picker-table" style={{ minWidth: 0, minHeight: 0, height: "100%", display: "flex", flexDirection: "column", gridColumn: 1 }}>
        <ScrollArea type="auto" offsetScrollbars scrollbarSize={10} style={{ height: "100%", minHeight: 0 }}>
          <Table
            ref={cellPickerTableRef}
            highlightOnHover
            style={{
              width: mode === "cell" ? `max(100%, ${cellPickerTableWidth}px)` : undefined,
              minWidth: mode === "cell" ? "100%" : undefined,
              tableLayout: mode === "cell" ? "fixed" : undefined,
              userSelect: "none",
              WebkitUserSelect: "none",
            }}
          >
            {mode === "cell" && (
              <>
                <colgroup>
                  <col style={{ width: CELL_PICKER_SELECTION_COLUMN_WIDTH }} />
                  {visibleColumns.map((key) => (
                    <col
                      key={key}
                      ref={(node) => {
                        cellPickerColumnRefs.current[key] = node;
                      }}
                      style={{ width: cellColumnWidths[key] }}
                    />
                  ))}
                </colgroup>
                <Table.Thead>
                  <Table.Tr>
                    <Table.Th
                      w={CELL_PICKER_SELECTION_COLUMN_WIDTH}
                      ta="center"
                      style={{
                        position: "sticky",
                        top: 0,
                        zIndex: 5,
                        background: "var(--mantine-color-body)",
                        boxShadow: "0 1px 0 var(--mantine-color-default-border)",
                      }}
                    >
                      <Popover
                        opened={columnsMenuOpened}
                        onChange={setColumnsMenuOpened}
                        position="bottom-start"
                        shadow="md"
                        withinPortal
                      >
                        <Popover.Target>
                          <Tooltip label="Columns">
                            <ActionIcon
                              size="sm"
                              variant={cellPickerColumnsAreDefault(visibleColumns) ? "subtle" : "light"}
                              color={cellPickerColumnsAreDefault(visibleColumns) ? "gray" : "primary"}
                              aria-label="Columns"
                              aria-expanded={columnsMenuOpened}
                              aria-haspopup="dialog"
                              onClick={(event) => {
                                event.preventDefault();
                                event.stopPropagation();
                                // Popover.Target also handles this click; set, do not toggle.
                                setColumnsMenuOpened(!columnsMenuOpened);
                              }}
                            >
                              <IconColumns3 size={14} />
                            </ActionIcon>
                          </Tooltip>
                        </Popover.Target>
                        <Popover.Dropdown p="xs">
                          <Stack gap={6} role="group" aria-label="Columns">
                            <Text size="xs" fw={700} c="dimmed">Columns</Text>
                            {CELL_PICKER_COLUMNS.filter((column) => column.key !== "name").map((column) => (
                              <Checkbox
                                key={column.key}
                                size="xs"
                                label={column.menuLabel ?? column.label}
                                checked={visibleColumns.includes(column.key)}
                                onChange={() => updateVisibleColumns(toggleCellPickerColumn(visibleColumns, column.key))}
                              />
                            ))}
                            <Divider />
                            <Button
                              size="compact-xs"
                              variant="subtle"
                              disabled={cellPickerColumnsAreDefault(visibleColumns)}
                              onClick={() => updateVisibleColumns([...DEFAULT_CELL_PICKER_COLUMNS])}
                            >
                              Reset to default
                            </Button>
                          </Stack>
                        </Popover.Dropdown>
                      </Popover>
                    </Table.Th>
                    {visibleColumns.map((key) =>
                      renderCellSortHeader(key, cellPickerColumn(key).label, cellPickerColumn(key).kind === "number"))}
                  </Table.Tr>
                </Table.Thead>
              </>
            )}
            <Table.Tbody>
              {visibleFolders.flatMap((folder) => renderFolderRows(folder, 0))}
              {(!branchOnly || !currentFolderId) && (
                <Table.Tr>
                  <Table.Td colSpan={mode === "cell" ? visibleColumns.length + 1 : 2}>
                    <Group gap={6}>
                      <IconFolder size={14} color="var(--mantine-color-gray-6)" />
                      <Text size="xs" fw={700} c="dimmed">
                        Outside folders
                      </Text>
                    </Group>
                  </Table.Td>
                </Table.Tr>
              )}
              {(!branchOnly || !currentFolderId) &&
                mode === "cell" &&
                shownUnfiledCells.map((cell) => {
                  const entry: SelectionEntry = { kind: "cell", ref_id: cell.id };
                  const key = keyOf(entry);
                  const added = has(entry);
                  return (
                    <Table.Tr
                      key={`unfiled-cell-${cell.id}`}
                      bg={activePreviewCellId === cell.id
                        ? "light-dark(var(--mantine-primary-color-0), var(--mantine-color-dark-5))"
                        : selected.has(key) ? "light-dark(var(--mantine-primary-color-0), var(--mantine-primary-color-9))" : undefined}
                      aria-selected={activePreviewCellId === cell.id}
                      tabIndex={0}
                      style={{
                        cursor: "pointer",
                        boxShadow: activePreviewCellId === cell.id
                          ? "inset 3px 0 var(--mantine-primary-color-6)"
                          : undefined,
                      }}
                      onMouseDown={preventShiftTextSelection}
                      onClick={(event) => {
                        setPreviewCellId(cell.id);
                        if (event.shiftKey) toggleEntry(entry, event);
                      }}
                      onKeyDown={(event) => {
                        if (event.key === "Enter" || event.key === " ") {
                          event.preventDefault();
                          setPreviewCellId(cell.id);
                        }
                      }}
                    >
                      <Table.Td w={CELL_PICKER_SELECTION_COLUMN_WIDTH}>
                        <Checkbox
                          styles={CELL_PICKER_CENTERED_CHECKBOX}
                          checked={added || selected.has(key)}
                          disabled={added}
                          aria-label={`${selected.has(key) ? "Remove" : "Add"} ${cell.name} ${selected.has(key) ? "from" : "to"} selection`}
                          onClick={(event) => event.stopPropagation()}
                          onChange={(event) => toggleEntry(entry, {
                            shiftKey: (event.nativeEvent as MouseEvent).shiftKey,
                          })}
                        />
                      </Table.Td>
                      <Table.Td>
                        <Group
                          gap={6}
                          pl={16}
                          wrap="nowrap"
                          style={{ minWidth: 0, width: "100%", overflow: "hidden" }}
                        >
                          <IconDatabase size={14} color={selected.has(key) || activePreviewCellId === cell.id ? "light-dark(var(--mantine-color-gray-7), var(--mantine-color-gray-1))" : "var(--mantine-color-gray-6)"} style={{ flexShrink: 0 }} />
                          <Text
                            size="sm"
                            fw={600}
                            c={selected.has(key) || activePreviewCellId === cell.id ? CELL_PICKER_SELECTED_TEXT_COLOR : undefined}
                            truncate
                            title={cell.name}
                            style={{ minWidth: 0, flex: "1 1 auto", whiteSpace: "nowrap" }}
                          >
                            {cell.name}
                          </Text>
                          {activePreviewCellId === cell.id && (
                            <Badge size="xs" variant="light" color="primary" style={{ flex: "0 0 auto" }}>
                              Preview
                            </Badge>
                          )}
                        </Group>
                      </Table.Td>
                      <CellPickerColumnCells cell={cell} columns={visibleColumns} selected={selected.has(key)} />
                    </Table.Tr>
                  );
                })}
              {(!branchOnly || !currentFolderId) &&
                mode === "replicate_group" &&
                unfiledGroups.map((group) => {
                  const entry: SelectionEntry = { kind: "replicate_group", ref_id: group.id };
                  const key = keyOf(entry);
                  const added = has(entry);
                  return (
                    <Table.Tr
                      key={`unfiled-group-${group.id}`}
                      bg={selected.has(key) ? "light-dark(var(--mantine-primary-color-0), var(--mantine-primary-color-9))" : undefined}
                      style={{ cursor: added ? "default" : "pointer" }}
                      onMouseDown={preventShiftTextSelection}
                      onClick={(event) => toggleEntry(entry, event)}
                    >
                      <Table.Td w={CELL_PICKER_SELECTION_COLUMN_WIDTH}>
                        <Checkbox styles={CELL_PICKER_CENTERED_CHECKBOX} checked={added || selected.has(key)} disabled={added} readOnly />
                      </Table.Td>
                      <Table.Td>
                        <Group gap={6} pl={16}>
                          <IconLayersIntersect size={14} color="var(--mantine-primary-color-6)" />
                          <Text size="sm" fw={600} c={selected.has(key) ? CELL_PICKER_SELECTED_TEXT_COLOR : undefined} truncate>
                            {group.name}
                          </Text>
                        </Group>
                      </Table.Td>
                    </Table.Tr>
                  );
                })}
            </Table.Tbody>
          </Table>
        </ScrollArea>
        </Box>
        {mode === "cell" && (
          <Box
            role="separator"
            aria-label="Resize cell table and preview"
            aria-orientation="vertical"
            aria-valuemin={Math.round(cellPickerSplitLimits().minShare)}
            aria-valuemax={Math.round(cellPickerSplitLimits().maxShare)}
            aria-valuenow={Math.round(cellPickerTableShare)}
            aria-controls="analysis-cell-picker-table analysis-cell-picker-preview"
            tabIndex={0}
            onPointerDown={(event) => {
              event.preventDefault();
              event.currentTarget.setPointerCapture(event.pointerId);
              setIsResizingCellPickerSplit(true);
            }}
            onPointerMove={(event) => {
              if (!event.currentTarget.hasPointerCapture(event.pointerId)) return;
              pendingSplitClientX.current = event.clientX;
              if (splitResizeFrame.current !== null) return;
              splitResizeFrame.current = requestAnimationFrame(() => {
                splitResizeFrame.current = null;
                if (pendingSplitClientX.current !== null) {
                  setCellPickerTableShare(cellPickerSplitShareForX(pendingSplitClientX.current));
                }
              });
            }}
            onPointerUp={(event) => {
              if (!event.currentTarget.hasPointerCapture(event.pointerId)) return;
              if (splitResizeFrame.current !== null) cancelAnimationFrame(splitResizeFrame.current);
              splitResizeFrame.current = null;
              setCellPickerTableShare(cellPickerSplitShareForX(event.clientX));
              setIsResizingCellPickerSplit(false);
              event.currentTarget.releasePointerCapture(event.pointerId);
            }}
            onPointerCancel={() => setIsResizingCellPickerSplit(false)}
            onKeyDown={(event) => {
              if (event.key === "ArrowLeft") {
                event.preventDefault();
                adjustCellPickerSplit(-2);
              } else if (event.key === "ArrowRight") {
                event.preventDefault();
                adjustCellPickerSplit(2);
              } else if (event.key === "Home") {
                event.preventDefault();
                setCellPickerTableShare(cellPickerSplitLimits().minShare);
              } else if (event.key === "End") {
                event.preventDefault();
                setCellPickerTableShare(cellPickerSplitLimits().maxShare);
              }
            }}
            title="Drag to resize the file table and cell preview"
            style={{
              display: "flex",
              alignItems: "center",
              justifyContent: "center",
              borderLeft: "1px solid var(--mantine-color-default-border)",
              borderRight: "1px solid var(--mantine-color-default-border)",
              cursor: "col-resize",
              touchAction: "none",
              userSelect: "none",
              color: isResizingCellPickerSplit ? "var(--mantine-primary-color-6)" : "var(--mantine-color-dimmed)",
              borderRadius: "var(--mantine-radius-sm)",
              background: isResizingCellPickerSplit ? "var(--mantine-primary-color-light)" : "transparent",
              transition: "background-color 120ms ease, color 120ms ease",
            }}
          >
              <IconGripVertical size={20} aria-hidden="true" />
          </Box>
        )}
        {mode === "cell" && (
          <Paper
            id="analysis-cell-picker-preview"
            withBorder
            radius="sm"
            p="sm"
            style={{ minWidth: 280, minHeight: 0, height: "100%", gridColumn: 3, overflow: "auto" }}
          >
            <Stack gap="xs" style={{ minHeight: "100%" }}>
              <div>
                <Text size="sm" fw={700}>Cell preview</Text>
                <Text size="xs" c="dimmed" truncate title={previewCellSummary?.name ?? ""}>
                  {previewCellSummary?.name ?? "Select a cell to preview"}
                </Text>
              </div>
              <Tabs value={previewTab} onChange={(value) => {
                if (value === "voltage" || value === "capacity") setPreviewTab(value);
              }} keepMounted={false}>
                <Tabs.List grow>
                  <Tabs.Tab value="voltage">Voltage</Tabs.Tab>
                  <Tabs.Tab value="capacity" disabled={!previewHasVerifiedCycles}>Cycles</Tabs.Tab>
                </Tabs.List>
              </Tabs>
              <Box h={58} style={{ display: "flex", alignItems: "center", justifyContent: "center" }}>
                {previewTab === "voltage" ? (
                  <Group justify="center" gap="xs">
                    <Text size="sm" c={previewVoltageXAxis === "time" ? undefined : "dimmed"}>Time</Text>
                    <Switch
                      aria-label="Voltage x-axis: time or capacity"
                      checked={previewVoltageXAxis === "capacity"}
                      disabled={previewIsOcvOnly}
                      onChange={(event) => setPreviewVoltageXAxis(event.currentTarget.checked ? "capacity" : "time")}
                    />
                    <Text size="sm" c={previewVoltageXAxis === "capacity" ? undefined : "dimmed"}>Capacity</Text>
                  </Group>
                ) : (
                  <Group gap="md" justify="center" wrap="nowrap">
                    <Tooltip label={
                      previewCapacityMode === "discharge" ? "Discharge capacity only"
                        : previewCapacityMode === "charge" ? "Charge capacity only"
                          : "Charge and discharge capacity"
                    }>
                      <SegmentedControl
                        aria-label="Capacity series to show"
                        value={previewCapacityMode}
                        onChange={(value) => setPreviewCapacityMode(value as typeof previewCapacityMode)}
                        transitionDuration={150}
                        data={[
                          { value: "discharge", label: "Dchg" },
                          { value: "both", label: "Both" },
                          { value: "charge", label: "Chg" },
                        ]}
                      />
                    </Tooltip>
                    <Tooltip label={previewActiveMassG ? `Divide capacity by ${previewActiveMassG} g active material` : "An active-material mass is needed to normalize capacity"}>
                      <Switch
                        label="Normalize by mass"
                        checked={previewActiveMassG !== null && normalizeCapacityByMass}
                        disabled={previewActiveMassG === null}
                        onChange={(event) => setNormalizeCapacityByMass(event.currentTarget.checked)}
                      />
                    </Tooltip>
                  </Group>
                )}
              </Box>
              <Box style={{ position: "relative", height: 404 }}>
                {previewError ? (
                  <Alert color="yellow" title="Preview unavailable">The preview could not be loaded for this Cell.</Alert>
                ) : previewUpdating || previewData.length > 0 ? (
                  <CellPreviewPlot
                    data={previewData} layout={voltageTab ? previewVoltageLayout : previewCapacityLayout}
                    config={previewPlotConfig} style={previewPlotStyle}
                    surfaceMode={previewSurfaceMode} onSurfaceModeChange={setPreviewSurfaceMode}
                    updating={previewUpdating}
                    legend={voltageTab ? [{ name: "Voltage", color: PLOT_PALETTES.app[0] }, { name: "Current", color: PLOT_PALETTES.app[1] }] : []}
                  />
                ) : (
                  <Center h={350}><Text size="sm" c="dimmed" ta="center">
                    {voltageTab ? "No voltage curve is available for this Cell." : "No charge/discharge cycle summary is available."}
                  </Text></Center>
                )}
              </Box>
              <Group gap="xs" justify="center" align="flex-end">
                <Tooltip label="Move the selected cycle window left">
                  <ActionIcon variant="default" aria-label="Previous cycle window" disabled={activeRange.start <= 1}
                    onClick={() => changeRange(shiftPreviewCycleWindow(activeRange, previewCycleCount, -1))}>
                    <IconChevronRight size={15} style={{ transform: "rotate(180deg)" }} />
                  </ActionIcon>
                </Tooltip>
                <PreviewCycleInput key={`first-${previewScope}-${previewTab}`}
                  label={voltageTab ? "First preview cycle" : "First capacity preview cycle"}
                  value={previewHasVerifiedCycles ? activeRange.start : undefined} min={1} max={previewCycleCount}
                  onCommit={value => changeRange(editPreviewWindow(activeRange, "start", value))} />
                <Text size="sm" c="dimmed">–</Text>
                <PreviewCycleInput key={`last-${previewScope}-${previewTab}`}
                  label={voltageTab ? "Last preview cycle" : "Last capacity preview cycle"}
                  value={previewHasVerifiedCycles ? activeRange.end : undefined} min={1} max={previewCycleCount}
                  onCommit={value => changeRange(editPreviewWindow(activeRange, "end", value))} />
                <Tooltip label="Move the selected cycle window right">
                  <ActionIcon variant="default" aria-label="Next cycle window" disabled={activeRange.end >= previewCycleCount}
                    onClick={() => changeRange(shiftPreviewCycleWindow(activeRange, previewCycleCount, 1))}>
                    <IconChevronRight size={15} />
                  </ActionIcon>
                </Tooltip>
              </Group>
            </Stack>
          </Paper>
        )}
        </Box>
        <Group justify="space-between">
          <Text size="sm" c="dimmed">
            {selectedEntries.length} selected
          </Text>
          <Group gap="xs">
            <Button variant="default" onClick={onClose}>
              Close
            </Button>
            <Button
              disabled={selectedEntries.length === 0}
              leftSection={<IconPlus size={14} />}
              onClick={() => {
                onAdd(selectedEntries);
                setSelected(new Set());
              }}
            >
              Add
            </Button>
            <Button
              disabled={selectedEntries.length === 0}
              leftSection={<IconPlus size={14} />}
              onClick={() => {
                onAdd(selectedEntries);
                setSelected(new Set());
                onClose();
              }}
            >
              Add and close
            </Button>
          </Group>
        </Group>
      </Stack>
    </Modal>
  );
}




function MetricsTable({ result }: { result: ComputeResult | undefined }) {
  const metricRows: {
    key: string;
    label: string;
    sub: string | null;
    excluded: boolean;
    values: (string | null)[];
  }[] = [];

  for (const gm of result?.group_metrics ?? []) {
    metricRows.push({
      key: `g${gm.group_id}`,
      label: gm.group_name,
      sub: `replicate aggregate, n=${gm.metrics.n_members as number}`,
      excluded: false,
      values: METRIC_COLUMNS.map((mc) => {
        const v = gm.metrics[mc.key as string];
        if (v === undefined || typeof v === "number") return null;
        return `${fmt(v.mean, mc.digits)}${v.sd !== null ? ` +/- ${fmt(v.sd, mc.digits)}` : ""}`;
      }),
    });
  }

  for (const s of result?.cell_series ?? []) {
    metricRows.push({
      key: `c${s.cell_id}-${s.group_id ?? "solo"}`,
      label: s.group_name ? `${s.label} (${s.group_name})` : s.label,
      sub: s.excluded ? "hidden from plot" : null,
      excluded: s.excluded,
      values: METRIC_COLUMNS.map((mc) => {
        const v = s.metrics[mc.key];
        return v === null || v === undefined ? "-" : fmt(v as number, mc.digits);
      }),
    });
  }

  if (metricRows.length === 0) return <Alert color="gray">No samples selected.</Alert>;

  return (
    <Table.ScrollContainer minWidth={1120}>
      <Table highlightOnHover withTableBorder striped fz="xs">
        <Table.Thead>
          <Table.Tr>
            <Table.Th>Cell / replicate</Table.Th>
            {METRIC_COLUMNS.map((mc) => (
              <Table.Th key={mc.key as string}>{mc.label}</Table.Th>
            ))}
          </Table.Tr>
        </Table.Thead>
        <Table.Tbody>
          {metricRows.map((row) => (
            <Table.Tr key={row.key} opacity={row.excluded ? 0.5 : 1}>
              <Table.Td>
                <Text size="xs" fw={row.sub?.startsWith("replicate") ? 700 : 500}>
                  {row.label}
                </Text>
                {row.sub && (
                  <Text size="10px" c="dimmed">
                    {row.sub}
                  </Text>
                )}
              </Table.Td>
              {row.values.map((v, i) => (
                <Table.Td key={i}>{v ?? "-"}</Table.Td>
              ))}
            </Table.Tr>
          ))}
        </Table.Tbody>
      </Table>
    </Table.ScrollContainer>
  );
}

type VisibilityContext = Pick<SelectionEntry, "kind" | "ref_id">;

function exclusionAppliesToContext(
  exclusion: AnalysisSpec["selection"]["exclusions"][number],
  cellId: number,
  context: VisibilityContext
) {
  return (
    exclusion.cell_id === cellId &&
    (exclusion.entry_kind == null || exclusion.entry_kind === context.kind) &&
    (exclusion.entry_ref_id == null || exclusion.entry_ref_id === context.ref_id)
  );
}

function isExactContextExclusion(
  exclusion: AnalysisSpec["selection"]["exclusions"][number],
  cellId: number,
  context: VisibilityContext
) {
  return (
    exclusion.cell_id === cellId &&
    exclusion.entry_kind === context.kind &&
    exclusion.entry_ref_id === context.ref_id
  );
}

function selectionContextsForCell(
  entries: SelectionEntry[],
  groups: { id: number; cells: { id: number }[] }[],
  cellId: number
): VisibilityContext[] {
  const groupById = new Map(groups.map((group) => [group.id, group]));
  const contexts: VisibilityContext[] = [];
  for (const entry of entries) {
    if (entry.kind === "cell" && entry.ref_id === cellId) contexts.push(entry);
    if (
      entry.kind === "replicate_group" &&
      groupById.get(entry.ref_id)?.cells.some((cell) => cell.id === cellId)
    ) {
      contexts.push(entry);
    }
  }
  return contexts.filter(
    (context, index) =>
      contexts.findIndex((candidate) => candidate.kind === context.kind && candidate.ref_id === context.ref_id) === index
  );
}

function setCellVisibilityInDraft(
  draft: AnalysisSpec,
  groups: { id: number; cells: { id: number }[] }[],
  cellId: number,
  context: VisibilityContext,
  visible: boolean,
) {
  const isHidden = draft.selection.exclusions.some((exclusion) =>
    exclusionAppliesToContext(exclusion, cellId, context),
  );

  if (!visible) {
    if (!isHidden) {
      draft.selection.exclusions.push({
        cell_id: cellId,
        entry_kind: context.kind,
        entry_ref_id: context.ref_id,
        reason: null,
        excluded_at: new Date().toISOString(),
      });
    }
    return;
  }

  if (!isHidden) return;

  const hadLegacyExclusion = draft.selection.exclusions.some(
    (exclusion) =>
      exclusion.cell_id === cellId &&
      exclusion.entry_kind == null &&
      exclusion.entry_ref_id == null,
  );
  draft.selection.exclusions = draft.selection.exclusions.filter((exclusion) => {
    const legacy =
      exclusion.cell_id === cellId &&
      exclusion.entry_kind == null &&
      exclusion.entry_ref_id == null;
    return !legacy && !isExactContextExclusion(exclusion, cellId, context);
  });

  // Legacy plots hid a cell everywhere. Showing one occurrence converts the
  // other occurrences to explicit scoped exclusions.
  if (hadLegacyExclusion) {
    for (const other of selectionContextsForCell(draft.selection.entries, groups, cellId)) {
      if (other.kind === context.kind && other.ref_id === context.ref_id) continue;
      if (!draft.selection.exclusions.some((exclusion) => isExactContextExclusion(exclusion, cellId, other))) {
        draft.selection.exclusions.push({
          cell_id: cellId,
          entry_kind: other.kind,
          entry_ref_id: other.ref_id,
          reason: null,
          excluded_at: new Date().toISOString(),
        });
      }
    }
  }
}

function SamplePanelView({
  selection,
  groups,
  cells,
  analysisId,
  result,
  onAdd,
  onRemoveEntry,
  onToggleCell,
  onToggleReplicate,
  onImportEntries,
  bulkActionsEnabled = false,
  onSetEntriesVisibility,
  onRemoveEntries,
  sampleFolders,
  onSampleFoldersChange,
}: {
  selection: AnalysisSpec["selection"];
  groups: {
    id: number;
    name: string;
    cell_ids: number[];
    cells: Pick<CellSummary, "id" | "name">[];
  }[];
  cells: Pick<CellSummary, "id" | "name">[];
  analysisId: number;
  result: ComputeResult | undefined;
  onAdd: () => void;
  onRemoveEntry: (index: number) => void;
  onToggleCell: (cellId: number, context: VisibilityContext) => void;
  onToggleReplicate: (groupId: number) => void;
  onImportEntries: (entries: { kind: "cell" | "replicate_group"; ref_id: number }[]) => void;
  bulkActionsEnabled?: boolean;
  onSetEntriesVisibility?: (entries: SelectionEntry[], visible: boolean) => void;
  onRemoveEntries?: (entries: SelectionEntry[]) => void;
  /** Spec 133 E: the panel's folders (display only, outside `selection`). */
  sampleFolders?: SampleFolders;
  onSampleFoldersChange?: (next: SampleFolders) => void;
}) {
  const hiddenGroups = new Set(selection.hidden_replicate_group_ids ?? []);
  const groupById = new Map(groups.map((g) => [g.id, g]));

  // Read the startup-persisted caches directly: the popovers must open without
  // waiting on a request. `enabled: false` keeps this from issuing one.
  const allAnalyses = useQuery({
    queryKey: ["analyses", ""],
    queryFn: () => get<AnalysisSummary[]>("/api/analyses"),
    staleTime: 5 * 60_000,
  });
  const allCells = useQuery({
    queryKey: ["cells", ""],
    queryFn: () => get<CellSummary[]>("/api/cells"),
    staleTime: 5 * 60_000,
  });
  const cellById = new Map([...cells, ...(allCells.data ?? [])].map(cell => [cell.id, cell]));
  const allGroups = useQuery({
    queryKey: ["replicate-groups"],
    queryFn: () => get<ReplicateGroupSummary[]>("/api/replicate-groups"),
    staleTime: 5 * 60_000,
  });
  const cellFactsById = useMemo(
    () => new Map((allCells.data ?? []).map((c) => [c.id, c])),
    [allCells.data]
  );
  const lookupCells = useMemo(
    () =>
      new Map<number, { id: number; name: string }>(
        (allCells.data ?? []).map((c) => [c.id, { id: c.id, name: c.name }])
      ),
    [allCells.data]
  );
  const lookupGroups = useMemo(
    () =>
      new Map(
        (allGroups.data ?? []).map((g) => [
          g.id,
          { id: g.id, name: g.name, cell_ids: g.cell_ids ?? [] },
        ])
      ),
    [allGroups.data]
  );
  const presentRefs = useMemo(
    () =>
      (selection.entries ?? []).map((e) => ({ kind: String(e.kind), ref_id: e.ref_id })),
    [selection.entries]
  );
  const relatedFor = (cellId: number) =>
    relatedAnalysesForCell(
      cellId,
      analysisId,
      allAnalyses.data ?? [],
      lookupCells,
      lookupGroups,
      presentRefs
    );

  const [collapsed, setCollapsed] = useState(false);
  const [expanded, setExpanded] = useState(false);
  const headerRowRef = useRef<HTMLDivElement>(null);
  const [searchTerm, setSearchTerm] = useState("");
  const [sortMode, setSortMode] = useState<DcirSampleSort>("panel");
  const [selectionMode, setSelectionMode] = useState(false);
  const [selectedKeys, setSelectedKeys] = useState<Set<string>>(() => new Set());
  const [selectionAnchorKey, setSelectionAnchorKey] = useState<string | null>(null);
  const [pendingDelete, setPendingDelete] = useState(false);
  const [dropTarget, setDropTarget] = useState<SampleDropTarget | null>(null);
  const [renamingFolderId, setRenamingFolderId] = useState<string | null>(null);

  const dcirSampleItems = selection.entries.map((entry) => {
    if (entry.kind === "replicate_group") {
      const group = groupById.get(entry.ref_id);
      return {
        key: dcirSampleEntryKey(entry),
        label: group?.name ?? `replicate #${entry.ref_id}`,
        visible: !hiddenGroups.has(entry.ref_id),
        entry,
      };
    }

    const context = { kind: "cell" as const, ref_id: entry.ref_id };
    return {
      key: dcirSampleEntryKey(entry),
      label: cellById.get(entry.ref_id)?.name ?? `cell #${entry.ref_id}`,
      visible: !selection.exclusions.some((exclusion) =>
        exclusionAppliesToContext(exclusion, entry.ref_id, context),
      ),
      entry,
    };
  });
  // Spec 133 E: the panel's rows, in folders. Search keeps the folders and opens the ones that hold
  // a match; the name and eye sorts order folders by name, then samples, within each container.
  const folderLayout = useMemo(
    () => sampleFolderLayout(selection.entries, sampleFolders),
    [selection.entries, sampleFolders],
  );
  const itemBySlotKey = new Map(dcirSampleItems.map((item) => [sampleKey(item.entry), item]));
  const needle = searchTerm.trim().toLocaleLowerCase();
  const folderItems = folderLayout.items.flatMap((item) => (item.type === "folder" ? [item] : []));
  const panelRows: SamplePanelRow<DcirSampleListItem>[] = [];
  {
    const topSamples = folderLayout.items.flatMap((item) =>
      item.type === "sample" ? [itemBySlotKey.get(item.key)!].filter(Boolean) : []);
    const folderRows: SamplePanelRow<DcirSampleListItem>[] = [];
    for (const item of folderItems) {
      const allMembers = item.members.flatMap((entry) => [itemBySlotKey.get(sampleKey(entry))!].filter(Boolean));
      const nameMatches = Boolean(needle) && item.folder.name.toLocaleLowerCase().includes(needle);
      const members = filterAndSortDcirSampleItems(allMembers, nameMatches ? "" : searchTerm, sortMode);
      if (needle && members.length === 0) continue;
      folderRows.push({
        type: "folder",
        key: item.key,
        folder: item.folder,
        allMembers,
        members,
        open: needle ? true : !item.folder.collapsed,
      });
    }
    if (sortMode !== "panel") {
      const direction = sortMode.endsWith("desc") ? -1 : 1;
      folderRows.sort((a, b) => a.type === "folder" && b.type === "folder"
        ? a.folder.name.localeCompare(b.folder.name, undefined, { sensitivity: "base" }) * direction : 0);
      panelRows.push(...folderRows);
      for (const item of filterAndSortDcirSampleItems(topSamples, searchTerm, sortMode)) {
        panelRows.push({ type: "sample", key: sampleKey(item.entry), item });
      }
    } else {
      const shownTop = new Set(filterAndSortDcirSampleItems(topSamples, searchTerm, sortMode).map((item) => item.key));
      const folderRowByKey = new Map(folderRows.map((row) => [row.key, row]));
      for (const item of folderLayout.items) {
        if (item.type === "folder") {
          const row = folderRowByKey.get(item.key);
          if (row) panelRows.push(row);
          continue;
        }
        const sample = itemBySlotKey.get(item.key);
        if (sample && shownTop.has(sample.key)) panelRows.push({ type: "sample", key: item.key, item: sample });
      }
    }
  }
  const preview = samplePanelPreview(panelRows, expanded, Boolean(needle) || selectionMode);
  // The samples on screen, in display order: the range and select-all scope.
  const filteredDcirSampleItems = preview.rows.flatMap((row) =>
    row.type === "sample" ? [row.item] : row.open ? row.members : []);
  const shownDcirKeys = filteredDcirSampleItems.map((item) => item.key);
  const dragEnabled = Boolean(onSampleFoldersChange) && sortMode === "panel" && !needle && !selectionMode;
  const changeFolders = (next: SampleFolders) => onSampleFoldersChange?.(next);
  const createFolder = (keys: string[] = []) => {
    const created = createSampleFolder(selection.entries, sampleFolders, nextFolderName(sampleFolders), keys);
    changeFolders(created.value);
    setCollapsed(false);
    setSearchTerm("");
    setRenamingFolderId(created.id);
  };
  const slotKeysOf = (entries: SelectionEntry[]) => entries.map(sampleKey);
  const moveSelectedTo = (folderId: string | null) => {
    changeFolders(moveSamplesToFolder(selection.entries, sampleFolders, slotKeysOf(selectedDcirEntries), folderId));
  };
  const labelForKey = (key: string) =>
    isFolderKey(key)
      ? folderItems.find((item) => item.key === key)?.folder.name || "Folder"
      : itemBySlotKey.get(key)?.label ?? key;
  const selectedShownCount = shownDcirKeys.filter((key) => selectedKeys.has(key)).length;
  const allShownSelected = shownDcirKeys.length > 0 && selectedShownCount === shownDcirKeys.length;
  const someShownSelected = selectedShownCount > 0 && !allShownSelected;
  const selectedDcirEntries = selection.entries.filter((entry) =>
    selectedKeys.has(dcirSampleEntryKey(entry)),
  );
  const entryIndexByKey = new Map(
    selection.entries.map((entry, index) => [dcirSampleEntryKey(entry), index]),
  );

  useEffect(() => {
    if (bulkActionsEnabled) return;
    setSelectionMode(false);
    setSelectedKeys(new Set());
    setSelectionAnchorKey(null);
    setPendingDelete(false);
    setSearchTerm("");
    setSortMode("panel");
  }, [bulkActionsEnabled]);

  useEffect(() => {
    const liveKeys = new Set(selection.entries.map(dcirSampleEntryKey));
    setSelectedKeys((current) => {
      const next = new Set([...current].filter((key) => liveKeys.has(key)));
      return next.size === current.size ? current : next;
    });
    setSelectionAnchorKey((current) => (current && liveKeys.has(current) ? current : null));
  }, [selection.entries]);

  useEffect(() => {
    if (selectedKeys.size === 0 && pendingDelete) setPendingDelete(false);
  }, [pendingDelete, selectedKeys.size]);

  const toggleSelectionMode = () => {
    setSelectionMode((current) => {
      const next = !current;
      if (!next) {
        setSelectedKeys(new Set());
        setSelectionAnchorKey(null);
        setPendingDelete(false);
      }
      return next;
    });
  };

  const toggleSelectedEntry = (
    entry: SelectionEntry,
    checked: boolean,
    shiftKey = false,
  ) => {
    const key = dcirSampleEntryKey(entry);
    const keysToUpdate = shiftKey
      ? dcirSampleKeysInRange(filteredDcirSampleItems, selectionAnchorKey, key)
      : [key];
    setSelectedKeys((current) => {
      const next = new Set(current);
      keysToUpdate.forEach((rangeKey) => {
        if (checked) next.add(rangeKey);
        else next.delete(rangeKey);
      });
      return next;
    });
    setSelectionAnchorKey(key);
    setPendingDelete(false);
  };

  const toggleSelectAllShown = () => {
    if (shownDcirKeys.length === 0) return;
    const shouldSelect = !allShownSelected;
    setSelectedKeys((current) => {
      const next = new Set(current);
      shownDcirKeys.forEach((key) => {
        if (shouldSelect) next.add(key);
        else next.delete(key);
      });
      return next;
    });
    setSelectionAnchorKey(shouldSelect ? shownDcirKeys[shownDcirKeys.length - 1] : null);
    setPendingDelete(false);
  };

  const applySelectedVisibility = (visible: boolean) => {
    if (selectedDcirEntries.length === 0 || !onSetEntriesVisibility) return;
    onSetEntriesVisibility(selectedDcirEntries, visible);
    setPendingDelete(false);
  };

  const confirmSelectedDelete = () => {
    if (selectedDcirEntries.length === 0 || !onRemoveEntries) return;
    onRemoveEntries(selectedDcirEntries);
    setSelectedKeys(new Set());
    setSelectionAnchorKey(null);
    setPendingDelete(false);
    setSelectionMode(false);
  };

  const toggleCellVisibilityOnDoubleClick = (
    event: ReactMouseEvent<HTMLElement>,
    cellId: number,
    context: VisibilityContext,
  ) => {
    if (
      event.target instanceof Element &&
      event.target.closest("button, input, [role='button']")
    ) {
      return;
    }
    onToggleCell(cellId, context);
  };

  const renderEntry = (entry: SelectionEntry, index: number) => {
    if (entry.kind === "replicate_group") {
      const group = groupById.get(entry.ref_id);
      const groupHidden = hiddenGroups.has(entry.ref_id);
      const selected = selectedKeys.has(dcirSampleEntryKey(entry));
      return (
        <Box key={`${entry.kind}-${entry.ref_id}`}>
          <Group
            justify="space-between"
            gap={6}
            wrap="nowrap"
            bg={selected ? "light-dark(var(--mantine-primary-color-0), var(--mantine-primary-color-9))" : undefined}
            px={4}
            py={2}
            style={{ borderRadius: "var(--mantine-radius-sm)" }}
          >
            <Group gap={6} wrap="nowrap" style={{ minWidth: 0, flex: 1 }}>
              {selectionMode && (
                <Checkbox
                  size="xs"
                  radius="xl"
                  checked={selected}
                  style={{ flex: "0 0 auto" }}
                  onChange={(event) => {
                    const nativeEvent = event.nativeEvent as Event & { shiftKey?: boolean };
                    toggleSelectedEntry(
                      entry,
                      event.currentTarget.checked,
                      Boolean(nativeEvent.shiftKey),
                    );
                  }}
                  aria-label={`Select ${group?.name ?? `replicate #${entry.ref_id}`}`}
                />
              )}
              <SampleSwatch id={"g" + entry.ref_id} />
              <Box style={{ minWidth: 0, flex: "1 1 auto" }}>
                <Text
                  size="sm"
                  fw={700}
                  c={selected ? CELL_PICKER_SELECTED_TEXT_COLOR : groupHidden ? "dimmed" : undefined}
                  truncate
                  title={group?.name ?? `replicate #${entry.ref_id}`}
                >
                  {group?.name ?? `replicate #${entry.ref_id}`}
                </Text>
                <Text size="10px" c={selected ? CELL_PICKER_SELECTED_TEXT_COLOR : "dimmed"} tt="uppercase">
                  Replicate
                </Text>
              </Box>
            </Group>
            <Group gap={2} wrap="nowrap" style={{ flex: "0 0 auto" }}>
              {!selectionMode && (
                <Tooltip label={groupHidden ? "Show replicate in plot" : "Hide replicate from plot"}>
                  <ActionIcon
                    size="sm"
                    variant="subtle"
                    color={groupHidden ? "gray" : "var(--mantine-primary-color-6)"}
                    onClick={() => onToggleReplicate(entry.ref_id)}
                    aria-label={groupHidden ? "Show replicate in plot" : "Hide replicate from plot"}
                  >
                    {groupHidden ? <IconEyeOff size={14} /> : <IconEye size={14} />}
                  </ActionIcon>
                </Tooltip>
              )}
              {!selectionMode && (
                <Tooltip label="Remove replicate from this analysis">
                  <ActionIcon
                    size="sm"
                    variant="subtle"
                    color="red"
                    onClick={() => onRemoveEntry(index)}
                  >
                    <IconX size={14} />
                  </ActionIcon>
                </Tooltip>
              )}
            </Group>
          </Group>
          <Stack gap={2} mt={4} pl="md">
            {(group?.cells ?? []).map((cell) => {
              const context = { kind: "replicate_group" as const, ref_id: entry.ref_id };
              const isHidden = selection.exclusions.some((exclusion) =>
                exclusionAppliesToContext(exclusion, cell.id, context)
              );
              return (
                <Group
                  key={cell.id}
                  justify="space-between"
                  gap={6}
                  wrap="nowrap"
                  onDoubleClick={
                    selectionMode && !groupHidden
                      ? (event) =>
                          toggleCellVisibilityOnDoubleClick(event, cell.id, context)
                      : undefined
                  }
                  style={{ cursor: selectionMode && !groupHidden ? "pointer" : undefined }}
                >
                  <SampleSwatch id={"c" + cell.id} group={"g" + entry.ref_id} />
                  <Box style={{ minWidth: 0, flex: "1 1 auto" }}>
                    <CellHoverCard cell={cellFactsById.get(cell.id) ?? cell} result={result}>
                      <Text
                        size="xs"
                        c={groupHidden || isHidden ? "dimmed" : undefined}
                        truncate
                        title={cell.name}
                      >
                        {cell.name}
                      </Text>
                    </CellHoverCard>
                  </Box>
                  <RelatedAnalysesPopover
                    related={relatedFor(cell.id)}
                    onImport={onImportEntries}
                    label={`Other analyses using ${cell.name}`}
                  />
                  {!selectionMode && (
                    <Tooltip label={groupHidden ? "Show the replicate before changing member visibility" : isHidden ? "Show in plot" : "Hide from plot"}>
                      <ActionIcon
                        size="xs"
                        variant="subtle"
                        color={isHidden ? "gray" : "var(--mantine-primary-color-6)"}
                        disabled={groupHidden}
                        onClick={() => onToggleCell(cell.id, context)}
                        aria-label={`${isHidden ? "Show" : "Hide"} ${cell.name} in replicate ${group?.name ?? entry.ref_id}`}
                      >
                        {isHidden ? <IconEyeOff size={13} /> : <IconEye size={13} />}
                      </ActionIcon>
                    </Tooltip>
                  )}
                </Group>
              );
            })}
          </Stack>
        </Box>
      );
    }
    const cell = cellById.get(entry.ref_id);
    const context = { kind: "cell" as const, ref_id: entry.ref_id };
    const isHidden = selection.exclusions.some((exclusion) =>
      exclusionAppliesToContext(exclusion, entry.ref_id, context)
    );
    const selected = selectedKeys.has(dcirSampleEntryKey(entry));
    return (
      <Group
        key={`${entry.kind}-${entry.ref_id}`}
        justify="space-between"
        gap={6}
        wrap="nowrap"
        bg={selected ? "light-dark(var(--mantine-primary-color-0), var(--mantine-primary-color-9))" : undefined}
        px={4}
        py={2}
        onDoubleClick={
          selectionMode
            ? (event) =>
                toggleCellVisibilityOnDoubleClick(event, entry.ref_id, context)
            : undefined
        }
        style={{
          borderRadius: "var(--mantine-radius-sm)",
          cursor: selectionMode ? "pointer" : undefined,
        }}
      >
        <Group gap={6} wrap="nowrap" style={{ minWidth: 0, flex: 1 }}>
          {selectionMode && (
            <Checkbox
              size="xs"
              radius="xl"
              checked={selected}
              style={{ flex: "0 0 auto" }}
              onChange={(event) => {
                const nativeEvent = event.nativeEvent as Event & { shiftKey?: boolean };
                toggleSelectedEntry(
                  entry,
                  event.currentTarget.checked,
                  Boolean(nativeEvent.shiftKey),
                );
              }}
              aria-label={`Select ${cell?.name ?? `cell #${entry.ref_id}`}`}
            />
          )}
          <SampleSwatch id={"c" + entry.ref_id} />
          <Box style={{ minWidth: 0, flex: "1 1 auto" }}>
            <CellHoverCard
              cell={cellFactsById.get(entry.ref_id) ?? cell ?? { id: entry.ref_id, name: `cell #${entry.ref_id}` }}
              result={result}
            >
              <Box style={{ minWidth: 0 }}>
                <Text
                  size="sm"
                  fw={700}
                  c={selected ? CELL_PICKER_SELECTED_TEXT_COLOR : isHidden ? "dimmed" : undefined}
                  truncate
                  title={cell?.name ?? `cell #${entry.ref_id}`}
                >
                  {cell?.name ?? `cell #${entry.ref_id}`}
                </Text>
                <Text size="10px" c={selected ? CELL_PICKER_SELECTED_TEXT_COLOR : "dimmed"} tt="uppercase">
                  Cell
                </Text>
              </Box>
            </CellHoverCard>
          </Box>
        </Group>
        <Group gap={2} wrap="nowrap" style={{ flex: "0 0 auto" }}>
          <RelatedAnalysesPopover
            related={relatedFor(entry.ref_id)}
            onImport={onImportEntries}
            label={`Other analyses using ${cell?.name ?? entry.ref_id}`}
          />
          {!selectionMode && (
            <Tooltip label={isHidden ? "Show in plot" : "Hide from plot"}>
              <ActionIcon
                size="sm"
                variant="subtle"
                color={isHidden ? "gray" : "var(--mantine-primary-color-6)"}
                onClick={() => onToggleCell(entry.ref_id, context)}
                aria-label={`${isHidden ? "Show" : "Hide"} standalone cell ${cell?.name ?? entry.ref_id}`}
              >
                {isHidden ? <IconEyeOff size={14} /> : <IconEye size={14} />}
              </ActionIcon>
            </Tooltip>
          )}
          {!selectionMode && (
            <Tooltip label="Remove cell from this analysis">
              <ActionIcon
                size="sm"
                variant="subtle"
                color="red"
                onClick={() => onRemoveEntry(index)}
              >
                <IconX size={14} />
              </ActionIcon>
            </Tooltip>
          )}
        </Group>
      </Group>
    );
  };

  return (
    <Paper p="sm" withBorder>
      <Group
        ref={headerRowRef}
        gap={6}
        mb={collapsed ? 0 : "xs"}
        wrap="nowrap"
        style={{ minWidth: 0, position: "relative" }}
      >
        <ActionIcon
          variant="subtle"
          color="gray"
          size="sm"
          aria-label={collapsed ? "Expand samples" : "Collapse samples"}
          aria-expanded={!collapsed}
          onClick={() => setCollapsed((value) => !value)}
        >
          {collapsed ? <IconChevronRight size={16} /> : <IconChevronDown size={16} />}
        </ActionIcon>
        <Text fw={700} size="sm" style={{ flex: "0 0 auto" }}>
          Samples
        </Text>
        {selection.entries.length > 0 && (
          <Badge size="xs" variant="light" color="gray" style={{ flex: "0 0 auto" }}>
            {selection.entries.length}
          </Badge>
        )}
        {bulkActionsEnabled && !collapsed && selection.entries.length > 0 ? (
          <SampleSearchField
            value={searchTerm}
            onChange={setSearchTerm}
            matchCount={filteredDcirSampleItems.length}
            totalCount={selection.entries.length}
            rowRef={headerRowRef}
          />
        ) : (
          <Box style={{ flex: "1 1 auto" }} />
        )}
        {bulkActionsEnabled && !collapsed && selection.entries.length > 0 && (
          <SampleSortMenu value={sortMode} onChange={setSortMode} />
        )}
        {bulkActionsEnabled && selection.entries.length > 0 && (
          <Tooltip label={selectionMode ? "Exit sample selection mode" : "Select samples"}>
            <ActionIcon
              size="sm"
              variant={selectionMode ? "light" : "subtle"}
              color={selectionMode ? "var(--mantine-primary-color-6)" : "gray"}
              aria-pressed={selectionMode}
              aria-label={selectionMode ? "Exit sample selection mode" : "Select samples"}
              onClick={() => { setCollapsed(false); toggleSelectionMode(); }}
            >
              {selectionMode ? <IconSquareCheck size={16} /> : <IconCheckbox size={16} />}
            </ActionIcon>
          </Tooltip>
        )}
        {onSampleFoldersChange && selection.entries.length > 0 && (
          <Tooltip label="New folder">
            <ActionIcon size="sm" variant="subtle" color="gray" aria-label="New folder" onClick={() => createFolder()}>
              <IconFolderPlus size={16} />
            </ActionIcon>
          </Tooltip>
        )}
        <Tooltip label="Add samples">
          <ActionIcon size="sm" variant="filled" aria-label="Add samples" onClick={onAdd}>
            <IconPlus size={14} />
          </ActionIcon>
        </Tooltip>
      </Group>
      <Collapse in={!collapsed}>
      {selection.entries.length === 0 ? (
        <Text size="xs" c="dimmed">
          No cells or replicates selected.
        </Text>
      ) : (
        <Stack gap="xs">
          {bulkActionsEnabled && (
            <>
              {selectionMode && (
                <Paper
                  withBorder
                  radius="sm"
                  p={6}
                  bg="light-dark(var(--mantine-color-gray-0), var(--mantine-color-dark-6))"
                >
                  <Group gap={4} align="center" wrap="nowrap">
                    <Checkbox
                      size="xs"
                      radius="xl"
                      label="All"
                      checked={allShownSelected}
                      indeterminate={someShownSelected}
                      disabled={shownDcirKeys.length === 0}
                      onChange={toggleSelectAllShown}
                      aria-label={
                        allShownSelected
                          ? "Deselect all shown samples"
                          : "Select all shown samples"
                      }
                      style={{ flex: "0 0 auto" }}
                    />
                    <Button
                      size="compact-xs"
                      variant="default"
                      disabled={selectedKeys.size === 0}
                      onClick={() => applySelectedVisibility(true)}
                      style={{ flex: "0 0 auto" }}
                    >
                      Show
                    </Button>
                    <Button
                      size="compact-xs"
                      variant="default"
                      disabled={selectedKeys.size === 0}
                      onClick={() => applySelectedVisibility(false)}
                      style={{ flex: "0 0 auto" }}
                    >
                      Hide
                    </Button>
                    {onSampleFoldersChange && (
                      <Menu position="bottom-start" withinPortal shadow="sm">
                        <Menu.Target>
                          <Button
                            size="compact-xs"
                            variant="default"
                            disabled={selectedKeys.size === 0}
                            style={{ flex: "0 0 auto" }}
                          >
                            Move to
                          </Button>
                        </Menu.Target>
                        <Menu.Dropdown>
                          {folderItems.map((item) => (
                            <Menu.Item
                              key={item.key}
                              leftSection={<IconFolder size={14} />}
                              onClick={() => moveSelectedTo(item.folder.id)}
                            >
                              {item.folder.name || "Folder"}
                            </Menu.Item>
                          ))}
                          <Menu.Item
                            leftSection={<IconFolderPlus size={14} />}
                            onClick={() => createFolder(slotKeysOf(selectedDcirEntries))}
                          >
                            New folder…
                          </Menu.Item>
                          <Menu.Divider />
                          <Menu.Item
                            disabled={!selectedDcirEntries.some((entry) => folderLayout.folderOf.has(sampleKey(entry)))}
                            onClick={() => moveSelectedTo(null)}
                          >
                            Remove from folder
                          </Menu.Item>
                        </Menu.Dropdown>
                      </Menu>
                    )}
                    <Button
                      size="compact-xs"
                      variant="light"
                      color="red"
                      leftSection={<IconTrash size={13} />}
                      disabled={selectedKeys.size === 0}
                      onClick={() => setPendingDelete(true)}
                      ml="auto"
                      style={{ flex: "0 0 auto" }}
                    >
                      Delete
                    </Button>
                  </Group>
                </Paper>
              )}
              {selectionMode && pendingDelete && selectedKeys.size > 0 && (
                <Alert color="red" variant="light" py="xs">
                  <Group gap="xs" justify="space-between" align="flex-start" wrap="wrap">
                    <Box style={{ minWidth: 0, flex: "1 1 150px" }}>
                      <Text size="xs" fw={600}>
                        Delete {selectedKeys.size} selected sample{selectedKeys.size === 1 ? "" : "s"}?
                      </Text>
                      <Text size="xs" c="dimmed" mt={2}>
                        Only this analysis membership is removed.
                      </Text>
                    </Box>
                    <Group gap={4} wrap="wrap" style={{ flex: "0 1 auto" }}>
                      <Button
                        size="compact-xs"
                        variant="default"
                        onClick={() => setPendingDelete(false)}
                      >
                        Cancel
                      </Button>
                      <Button size="compact-xs" color="red" onClick={confirmSelectedDelete}>
                        Delete selected
                      </Button>
                    </Group>
                  </Group>
                </Alert>
              )}
            </>
          )}
          {bulkActionsEnabled && panelRows.length === 0 ? (
            <Text size="xs" c="dimmed" ta="center" py={"xs"}>
              No matching samples.
            </Text>
          ) : (
            <SampleDragContext
              enabled={dragEnabled}
              labelFor={labelForKey}
              target={dropTarget}
              onTargetChange={setDropTarget}
              onMove={(activeKey, overKey, placement) =>
                changeFolders(moveSampleItem(selection.entries, sampleFolders, activeKey, overKey, placement))}
            >
              {preview.rows.map((row) => {
                if (row.type === "sample") {
                  return (
                    <SampleDragRow key={row.key} id={row.key} enabled={dragEnabled} target={dropTarget}>
                      {() => renderEntry(row.item.entry, entryIndexByKey.get(row.item.key) ?? -1)}
                    </SampleDragRow>
                  );
                }
                const memberKeys = row.members.map((item) => item.key);
                const selectedMembers = memberKeys.filter((key) => selectedKeys.has(key)).length;
                return (
                  <Box key={row.key}>
                    <SampleDragRow id={row.key} enabled={dragEnabled} target={dropTarget}>
                      <SampleFolderHeader
                        folder={row.folder}
                        count={row.allMembers.length}
                        shownCount={row.open ? row.members.length : undefined}
                        open={row.open}
                        visibility={folderVisibility(row.allMembers.map((item) => item.visible))}
                        selectionMode={selectionMode}
                        selection={
                          selectedMembers === 0 ? "none" : selectedMembers === memberKeys.length ? "all" : "some"
                        }
                        onToggleOpen={() =>
                          changeFolders(setSampleFolderCollapsed(selection.entries, sampleFolders, row.folder.id, row.open))}
                        onToggleVisibility={() =>
                          onSetEntriesVisibility?.(
                            row.allMembers.map((item) => item.entry),
                            folderEyeShows(folderVisibility(row.allMembers.map((item) => item.visible))),
                          )}
                        onToggleSelect={(checked) => {
                          setSelectedKeys((current) => {
                            const next = new Set(current);
                            memberKeys.forEach((key) => (checked ? next.add(key) : next.delete(key)));
                            return next;
                          });
                          setPendingDelete(false);
                        }}
                        onRename={(name) =>
                          changeFolders(renameSampleFolder(selection.entries, sampleFolders, row.folder.id, name))}
                        onDelete={() => changeFolders(deleteSampleFolder(selection.entries, sampleFolders, row.folder.id))}
                        renaming={renamingFolderId === row.folder.id}
                        onRenamingChange={(renaming) => setRenamingFolderId(renaming ? row.folder.id : null)}
                      />
                    </SampleDragRow>
                    {row.open && row.members.length > 0 && (
                      <Stack
                        gap="xs"
                        mt={2}
                        ml={11}
                        pl={8}
                        style={{ borderLeft: "1px solid var(--mantine-color-default-border)" }}
                      >
                        {row.members.map((item) => (
                          <SampleDragRow key={item.key} id={sampleKey(item.entry)} enabled={dragEnabled} target={dropTarget}>
                            {() => renderEntry(item.entry, entryIndexByKey.get(item.key) ?? -1)}
                          </SampleDragRow>
                        ))}
                      </Stack>
                    )}
                    {row.open && row.allMembers.length === 0 && (
                      <Text size="xs" c="dimmed" ml={30} mt={2}>
                        Empty folder. Drag samples here or use Move to folder.
                      </Text>
                    )}
                  </Box>
                );
              })}
            </SampleDragContext>
          )}
          {preview.more > 0 && (
            <Button
              size="compact-xs"
              variant="subtle"
              aria-expanded={expanded}
              data-sample-preview
              leftSection={expanded ? <IconChevronUp size={14} /> : <IconChevronDown size={14} />}
              onClick={() => {
                setExpanded(!expanded);
                if (expanded) headerRowRef.current?.scrollIntoView({ block: "nearest" });
              }}
            >
              {expanded ? `Show first ${COMPACT_SAMPLE_COUNT}` : `+${preview.more} more`}
            </Button>
          )}
          {bulkActionsEnabled && searchTerm.trim() && (
            <Text size="xs" c="dimmed">
              {`${filteredDcirSampleItems.length} of ${selection.entries.length} samples match`}
            </Text>
          )}
        </Stack>
      )}
      </Collapse>
    </Paper>
  );
}

const MemoSamplePanel = memo(SamplePanelView);

/** Cycle navigation changes no sample row; keep their data and actions stable. */
function SamplePanel(props: ComponentProps<typeof SamplePanelView>) {
  const selectionSignature = JSON.stringify(props.selection);
  const selection = useMemo(() => props.selection, [selectionSignature]);
  const committedProps = useRef(props);
  useLayoutEffect(() => { committedProps.current = props; });
  const actions = useMemo(() => ({
    onAdd: () => committedProps.current.onAdd(),
    onRemoveEntry: (index: number) => committedProps.current.onRemoveEntry(index),
    onToggleCell: (cellId: number, context: VisibilityContext) => committedProps.current.onToggleCell(cellId, context),
    onToggleReplicate: (groupId: number) => committedProps.current.onToggleReplicate(groupId),
    onImportEntries: (entries: SelectionEntry[]) => committedProps.current.onImportEntries(entries),
    onSetEntriesVisibility: (entries: SelectionEntry[], visible: boolean) => committedProps.current.onSetEntriesVisibility?.(entries, visible),
    onRemoveEntries: (entries: SelectionEntry[]) => committedProps.current.onRemoveEntries?.(entries),
  }), []);
  return <MemoSamplePanel
    {...props}
    selection={selection}
    {...actions}
    onSetEntriesVisibility={props.onSetEntriesVisibility ? actions.onSetEntriesVisibility : undefined}
    onRemoveEntries={props.onRemoveEntries ? actions.onRemoveEntries : undefined}
  />;
}

function PlotWorkspaceEmpty({
  hasSamples,
  onNewPlot,
}: {
  hasSamples: boolean;
  onNewPlot: () => void;
}) {
  const [hovered, setHovered] = useState(false);

  const handleClick = () => {
    if (hasSamples) {
      onNewPlot();
    }
  };

  const handleKeyDown = (event: React.KeyboardEvent) => {
    if ((event.key === "Enter" || event.key === " ") && hasSamples) {
      event.preventDefault();
      onNewPlot();
    }
  };

  return (
    <Paper
      p="sm"
      withBorder
      style={{
        minHeight: 420,
        cursor: hasSamples ? "pointer" : "default",
        transition: "background-color 160ms ease",
        backgroundColor:
          hasSamples && hovered ? "var(--mantine-color-gray-0)" : undefined,
      }}
      role={hasSamples ? "button" : undefined}
      tabIndex={hasSamples ? 0 : undefined}
      aria-label={hasSamples ? "Start a new plot for this tab" : undefined}
      onClick={handleClick}
      onKeyDown={handleKeyDown}
      onMouseEnter={() => hasSamples && setHovered(true)}
      onMouseLeave={() => setHovered(false)}
      data-plot-workspace-empty
    >
      <Group justify="flex-end" mb="md">
        <Button
          size="xs"
          color="var(--mantine-primary-color-6)"
          variant={hasSamples ? "filled" : "light"}
          leftSection={<IconPlus size={14} />}
          disabled={!hasSamples}
          onClick={(e) => {
            e.stopPropagation();
            onNewPlot();
          }}
        >
          New
        </Button>
      </Group>
      <Center h={320}>
        <Stack gap={6} align="center" maw={420}>
          <Text fw={700}>No plot yet</Text>
          <Text size="sm" c="dimmed" ta="center">
            {hasSamples
              ? "Click anywhere here, or the New button, to start a draft."
              : "Add cells or replicates to this analysis, then click New."}
          </Text>
        </Stack>
      </Center>
    </Paper>
  );
}

  // Draft cards keep thumbnails in React Query only — posting `__draft__:*`
  // always 404s (not in saved_plots) and previously retry-stormed the API.



function AnalysisSettingsPanel({
  title,
  setTitle,
  setDirty,
  analysis,
  folderOptions,
  setFiling,
}: {
  title: string;
  setTitle: (title: string) => void;
  setDirty: (dirty: boolean) => void;
  analysis: AnalysisFull;
  folderOptions: { value: string; label: string }[];
  setFiling: ReturnType<typeof useMutation<AnalysisFull, Error, { folder_id?: number; unfile?: boolean }>>;
}) {
  return (
    <Paper p="sm" withBorder>
      <Stack gap="md">
        <div>
          <Text fw={700}>Analysis settings</Text>
          <Text size="sm" c="dimmed">
            Filing is only for organization. It never changes which cells the analysis can reach.
          </Text>
        </div>
        <TextInput
          label="Analysis title"
          value={title}
          onChange={(event) => {
            setTitle(event.currentTarget.value);
            setDirty(true);
          }}
        />
        <Select
          label="Folder"
          leftSection={<IconFolder size={14} />}
          data={folderOptions}
          searchable
          value={analysis.folder ? String(analysis.folder.id) : "none"}
          onChange={(value) => {
            if (!value) return;
            if (value === "none") setFiling.mutate({ unfile: true });
            else setFiling.mutate({ folder_id: Number(value) });
          }}
          disabled={setFiling.isPending}
        />
        <Text size="xs" c="dimmed">
          Current folder: {analysis.folder?.name ?? "Unfiled"}
        </Text>
      </Stack>
    </Paper>
  );
}

function RetainedCyclesPlotCard({ sourceRevision, ...props }: Omit<ComponentProps<typeof CyclePlotCard>, "result" | "updating" | "error" | "computeJob"> & { sourceRevision?: string }) {
  const { result, job } = useCyclesResult({ analysisId: props.analysisId, spec: props.spec, sourceRevision, enabled: true });
  const previous = useRef<ComputeResult>();
  if (result.data) previous.current = result.data;
  return <CyclePlotCard {...props} result={result.data ?? (result.isFetching ? previous.current : undefined)} updating={result.isFetching}
    error={result.isError ? result.error : null} computeJob={job} />;
}

export interface AnalysisEditorProps {
  analysisId: number;
  workspaceVisible?: boolean;
  onOpenAnalysis: (analysisId: number) => void;
  onOpenAnalysisDatabase: () => void;
}

function AnalysisEditorView({
  analysisId,
  workspaceVisible = true,
  onOpenAnalysis,
  onOpenAnalysisDatabase,
}: AnalysisEditorProps) {
  const aid = analysisId;
  const workspaceState = useRef(getAnalysisWorkspaceEditorState(aid)).current;
  const [searchParams, setSearchParams] = useSearchParams();
  const qc = useQueryClient();

  const analysis = useQuery({
    queryKey: ["analysis", aid],
    queryFn: ({ signal }) => get<AnalysisFull>(`/api/analyses/${aid}`, { signal }),
    retry: false,
    staleTime: Infinity,
  });
  const persistGuard = persistGuardFor(aid);
  const groupsQuery = useQuery({
    queryKey: ["replicate-groups"],
    queryFn: () => get<ReplicateGroupSummary[]>("/api/replicate-groups"),
  });
  const analysisCapabilities = useQuery({
    queryKey: ["analysis-preload-capabilities"],
    queryFn: analysisHealth,
    staleTime: 60_000,
  });
  const cellsQuery = useQuery({
    queryKey: ["cells", "analysis-picker"],
    queryFn: () => get<CellSummary[]>("/api/cells"),
  });
  const treeQuery = useQuery({
    queryKey: ["tree"],
    queryFn: () => get<Tree>("/api/tree"),
  });
  const plotPresetQuery = useQuery({
    queryKey: ["plot-style-presets"],
    queryFn: () => get<PlotStylePresetSettings>("/api/settings/plot-style-presets"),
    staleTime: 5 * 60_000,
  });

  const [spec, setSpec] = useState<AnalysisSpec | null>(workspaceState?.spec ?? null);
  const [title, setTitle] = useState(workspaceState?.title ?? "");
  const [dirty, setDirty] = useState(workspaceState?.dirty ?? false);
  const [activeTab, setActiveTab] = useState<AnalysisTabKey>(
    workspaceState?.activeTab ?? "time_capacity",
  );
  // Counts visits to tabs, so the Saved plots panel starts afresh on each one.
  const tabVisitRef = useRef({ tab: activeTab, visit: 0 });
  if (tabVisitRef.current.tab !== activeTab) {
    tabVisitRef.current = { tab: activeTab, visit: tabVisitRef.current.visit + 1 };
  }
  const [timeCapacityVisited, setTimeCapacityVisited] = useState(
    workspaceState?.timeCapacityVisited ?? workspaceState?.activeTab === "time_capacity",
  );
  const [activeSavedPlotId, setActiveSavedPlotId] = useState<string | null>(
    workspaceState?.activeSavedPlotId ?? null,
  );
  // Drafts are not persisted as plot identities. A unique session key keeps a
  // newly started draft from inheriting the previous draft's UI-only state.
  const [draftPlotSessionId, setDraftPlotSessionId] = useState(() => newComputeToken());
  const [activePlotBaselineSignature, setActivePlotBaselineSignature] = useState<string | null>(
    workspaceState?.activePlotBaselineSignature ?? null,
  );
  const [timeCapacityNavigationSession, setTimeCapacityNavigationSession] = useState(0);
  const [timeCapacityVirginNavigation, setTimeCapacityVirginNavigation] = useState(false);
  const [plotWorkspaceTouched, setPlotWorkspaceTouched] = useState(
    workspaceState?.plotWorkspaceTouched ?? false,
  );
  /** False until the user opens a saved plot or clicks New plot. */
  const [plotSessionActive, setPlotSessionActive] = useState(
    Boolean(workspaceState?.activeSavedPlotId || workspaceState?.plotWorkspaceTouched),
  );
  const normalWorkspaceRef = useRef<NormalWorkspaceSnapshot | null>(
    workspaceState?.normalWorkspace ?? null,
  );
  /** Last opened saved plot per family tab — preferred when switching back. */
  const lastPlotIdByTabRef = useRef<Partial<Record<AnalysisTabKey, string>>>(
    workspaceState?.activeSavedPlotId && workspaceState?.activeTab
      ? { [workspaceState.activeTab]: workspaceState.activeSavedPlotId }
      : {},
  );
  const [addOpen, setAddOpen] = useState(false);
  // Spec 125 D6: the saved plots a style is being applied to, and the latest undo handler.
  const [applyStyleTargets, setApplyStyleTargets] = useState<SavedAnalysisPlot[] | null>(null);
  const [exportImageTargets, setExportImageTargets] = useState<{
    plots: SavedAnalysisPlot[];
    viewSize: { width: number; height: number } | null;
  } | null>(null);
  const undoSavedPlotStylesRef = useRef<(batch: SavedPlotStyleBatchUndo) => boolean>(() => false);
  const [saveDraft, setSaveDraft] = useState<{
    name: string;
    description: string;
    source: DraftSaveSource;
    afterSave?: "none" | "new_plot" | "switch_tab";
    targetTab?: AnalysisTabKey;
  } | null>(null);
  const [leavePrompt, setLeavePrompt] = useState<{
    proceed: () => void;
    mode: "new" | "update" | "copy";
    name: string;
    description: string;
    stage: "confirm" | "details";
  } | null>(null);
  const [quantityRenamePrompt, setQuantityRenamePrompt] = useState<{
    name: string;
    suggestedName: string;
    afterUpdate?: (saved: AnalysisSpec) => void;
  } | null>(null);
  const [leaveSaving, setLeaveSaving] = useState(false);
  const [familyBadges, setFamilyBadges] = useState<ApiBadge[]>();
  const checkSelected = useMutation({
    mutationFn: (cellIds: number[]) => post<SourceCheckJob>("/api/cells/check-update-sources/jobs", {
      cell_ids: cellIds, include_complete: true,
    }),
    onSuccess: job => {
      qc.setQueryData(["source-check-job"], job);
      void qc.invalidateQueries({ queryKey: ["background-jobs"] });
      notifications.show({ message: "Checking selected sources. Follow progress in Activity Center." });
    },
    onError: (error: Error) => notifications.show({ message: error.message, color: "red" }),
  });
  const [rendered, setRendered] = useState<{ result: ComputeResult; spec: AnalysisSpec } | null>(null);
  const [saveStatus, setSaveStatus] = useState<"saved" | "saving" | "error">("saved");
  const [initialComputeReady, setInitialComputeReady] = useState(false);
  const [timeCapacityReady, setTimeCapacityReady] = useState(false);
  const handleTimeCapacityReady = useCallback((ready: boolean) => {
    setTimeCapacityReady(ready);
    if (ready) setTimeCapacityVirginNavigation(false);
  }, []);
  const clearRendered = useCallback(() => {
    setRendered(null);
    setTimeCapacityReady(false);
  }, []);
  const readiness = useSourceReadiness(aid, spec, analysis, clearRendered);
  const showSourceProgress = useDelayedFlag(readiness.updating, 350, 0);
  const [timeDisplayLimit, setTimeDisplayLimit] = useState<number>();
  const [timeCapacityVoltageChannels, setTimeCapacityVoltageChannels] =
    useState<TimeCapacityResult["voltage_channels"]>(undefined);
  const [chargeabilityReady, setChargeabilityReady] = useState(false);
  const [rateCapabilityReady, setRateCapabilityReady] = useState(false);
  // Explicit saves may finish after another local edit. Keep the latest object
  // identity so those completions cannot clear a newer unsaved change.
  const latestWorkspaceRef = useRef<{ spec: AnalysisSpec | null; title: string }>({ spec, title });
  latestWorkspaceRef.current = { spec, title };
  const protocolSelectionCells = useMemo(
    () =>
      analysis.data && spec
        ? selectedSourceCountCellsForSpec(analysis.data, spec, cellsQuery.data, groupsQuery.data)
        : [],
    [analysis.data, cellsQuery.data, groupsQuery.data, spec],
  );
  // Resolve this from the live draft selection, not only the last persisted
  // AnalysisFull response. Adding/removing a Cell or replicate group must
  // synchronously gate every scientific request before explicit persistence/refetch.
  const hasMetadataOnlySources = selectionHasMetadataOnlySources(protocolSelectionCells);
  const protocolPolicyForTab = (tab: AnalysisTabKey) =>
    multiSourceAnalysisPolicy(tab, protocolSelectionCells);
  const activeProtocolPolicy = protocolPolicyForTab(activeTab);
  const preloadPlots = useMemo(() => (spec?.saved_plots ?? []).filter((plot) => {
    const policy = multiSourceAnalysisPolicy(plot.tab, protocolSelectionCells);
    return !hasMetadataOnlySources && (!policy.family || policy.supported);
  }), [hasMetadataOnlySources, protocolSelectionCells, spec?.saved_plots]);
  const familyRetention = useAnalysisFamilyRetention({
    activeTab,
    workspaceVisible,
    plots: preloadPlots,
    preferred: lastPlotIdByTabRef.current,
    enabled: !readiness.waiting && initialComputeReady && !hasMetadataOnlySources && spec !== null && spec.selection.entries.length > 0,
  });
  const preloadedSpec = useMemo(() => spec && familyRetention.preload
    ? specForSavedPlot(spec, familyRetention.preload) : null, [familyRetention.preload, spec]);

  const protocolCellIds = useMemo(() => {
    if (!spec) return [];
    const availableGroups = groupsQuery.data ?? analysis.data?.selection_groups ?? [];
    const groupById = new Map(availableGroups.map((group) => [group.id, group]));
    const ids = new Set<number>();
    for (const entry of spec.selection.entries) {
      if (entry.kind === "cell") ids.add(entry.ref_id);
      else groupById.get(entry.ref_id)?.cell_ids.forEach((cellId) => ids.add(cellId));
    }
    return [...ids].sort((a, b) => a - b);
  }, [analysis.data?.selection_groups, groupsQuery.data, spec]);
  const maxAvailableTimeCapacityCycle = readiness.maximum;
  const selectedTimeCapacityCells = useMemo(
    () =>
      selectTimeCapacityCellCycleSummaries(
        spec?.selection.entries,
        cellsQuery.data,
        groupsQuery.data,
      ),
    [cellsQuery.data, groupsQuery.data, spec?.selection.entries],
  );

  useEffect(() => {
    if (activeTab === "time_capacity") setTimeCapacityVisited(true);
  }, [activeTab]);

  // Deep link from the command palette: ?tab=<key> selects the tab and
  // ?plot=<id> restores that saved plot. Applied once the spec has loaded,
  // then stripped from the URL. Declared with the other hooks so it always
  // runs — the component returns early while the analysis is still loading.
  const deepLinkApplied = useRef<string | null>(null);
  useEffect(() => {
    const tabParam = searchParams.get("tab");
    const plotParam = searchParams.get("plot");
    if (!tabParam && !plotParam) {
      deepLinkApplied.current = null;
      return;
    }
    if (!isAnalysisWorkspaceViewActive(aid) || !spec) return;
    const deepLinkKey = `${tabParam ?? ""}:${plotParam ?? ""}`;
    if (deepLinkApplied.current === deepLinkKey) return;
    deepLinkApplied.current = deepLinkKey;
    const plot = plotParam
      ? (spec.saved_plots ?? []).find((candidate) => candidate.id === plotParam)
      : undefined;
    if (plot) {
      openSavedPlot(plot);
    } else if (tabParam && (ANALYSIS_TAB_KEYS as readonly string[]).includes(tabParam)) {
      setActiveTab(tabParam as AnalysisTabKey);
    }
    const next = new URLSearchParams(searchParams);
    next.delete("tab");
    next.delete("plot");
    setSearchParams(next, { replace: true });
    // openSavedPlot is declared below and stable for this one-shot deep link.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [aid, spec, searchParams, setSearchParams]);

  useEffect(() => {
    if (analysis.data && spec === null) {
      persistGuard.adopt(analysis.data);
      const loadedSpec = normalizeSpec(analysis.data.spec);
      const opened = resolveColdOpenWorkspace({
        spec: loadedSpec,
        tab: activeTab,
        viewSignature: snapshotSignature,
      });
      const nextSpec = opened.spec;
      setSpec(nextSpec);
      setTitle(analysis.data.title);
      setActiveSavedPlotId(opened.activeSavedPlotId);
      setActivePlotBaselineSignature(
        opened.activeSavedPlotId ? snapshotSignature(nextSpec) : null,
      );
      setPlotWorkspaceTouched(false);
      setPlotSessionActive(opened.plotSessionActive);
      setDirty(opened.changed);
      if (opened.activeSavedPlotId) {
        lastPlotIdByTabRef.current[activeTab] = opened.activeSavedPlotId;
      }
      if (!normalWorkspaceRef.current) {
        normalWorkspaceRef.current = captureNormalWorkspace(nextSpec, activeTab);
      }
    }
  }, [activeTab, analysis.data, persistGuard, spec]);

  // Explode/ungroup deletes the group and strips it server-side; keep-mounted
  // editors still hold the old selection until we drop those dead entries.
  useEffect(() => {
    if (!spec || !groupsQuery.isSuccess) return;
    const cleanup = deadGroupCleanup(
      spec,
      new Set(groupsQuery.data.map((group) => group.id)),
      analysis.data ? normalizeSpec(analysis.data.spec) : null,
    );
    if (!cleanup) return;
    setSpec((current) => (current ? cleanup.apply(current) : current));
    setDirty(cleanup.dirty);
    if (!cleanup.dirty) setSaveStatus("saved");
  }, [analysis.data, groupsQuery.data, groupsQuery.isSuccess, spec]);

  useEffect(() => {
    if (!spec || initialComputeReady) return;
    // Paint the editor shell, then prioritize its live plot. Saved rows may
    // read existing thumbnails immediately, but uncached preview generation
    // is admitted only after the live result is ready.
    const frame = window.requestAnimationFrame(() => setInitialComputeReady(true));
    return () => window.cancelAnimationFrame(frame);
  }, [initialComputeReady, spec]);

  const update = useCallback((fn: (s: AnalysisSpec) => void) => {
    setSpec((s) => {
      if (!s) return s;
      // spec is normalized once on load (and saved plots when opened); a
      // plain clone keeps the per-edit cost low
      return editedSpec(s, fn);
    });
    setPlotWorkspaceTouched(true);
    setDirty(true);
  }, []);

  const { result: compute, job: computeJob } = useCyclesResult({
    analysisId: aid,
    sourceRevision: readiness.revision,
    spec,
    // These tabs each own a dedicated scientific query. Running the cycle
    // engine beside those queries would duplicate computation without feeding
    // the visible plot.
    enabled:
      workspaceVisible &&
      readiness.readable &&
      spec !== null &&
      initialComputeReady &&
      !hasMetadataOnlySources &&
      !(
        [
          "time_capacity",
          "steps",
          "dcir",
          "chargeability",
          "crate",
        ] as AnalysisTabKey[]
      ).includes(activeTab),
  });
  const cycleLivePlotReady =
    initialComputeReady &&
    !compute.isFetching &&
    (spec?.selection.entries.length === 0 || compute.isSuccess || compute.isError);
  // Declared with the other hooks: the page has early returns below, and this
  // gates the one that renders while the analysis itself is being fetched.
  const showPageLoader = useDelayedFlag(analysis.isLoading || spec === null);

  useEffect(() => {
    if (readiness.readable && compute.data && spec) setRendered({ result: compute.data, spec: clone(spec) });
  }, [compute.data, spec, readiness.readable]);

  const setFiling = useMutation({
    mutationFn: (payload: { folder_id?: number; unfile?: boolean }) =>
      put<AnalysisFull>(`/api/analyses/${aid}`, payload),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["analysis", aid] });
      qc.invalidateQueries({ queryKey: ["analyses"] });
      qc.invalidateQueries({ queryKey: ["tree"] });
      notifications.show({ message: "Analysis filing updated", color: "teal" });
    },
    onError: (e: Error) => notifications.show({ message: e.message, color: "red" }),
  });

  const recompute = useMutation({
    mutationFn: async () => {
      // Review 2 (R2-F7): the compute route writes this spec back, so it goes through the persist
      // guard like a save: serialized with saves, repeated once when only bookkeeping moved, and
      // refused (the server's analysis is reloaded) when the analysis changed elsewhere.
      let result: ComputeResult | null = null;
      const outcome = await persistGuard.run({
        send: async (expectedModifiedAt) => {
          const computed = await post<
            ComputeResult & { analysis_modified_at?: string; analysis_spec?: unknown }
          >(`/api/analyses/${aid}/compute`, {
            spec,
            recompute: true,
            expected_source_revision: readiness.revision,
            ...(expectedModifiedAt ? { expected_modified_at: expectedModifiedAt } : {}),
          });
          result = computed;
          // The compute route saved the spec and a new modified_at: that is the new baseline. It
          // returns both, so no write can slip in between the compute and a separate read.
          if (computed.analysis_modified_at && computed.analysis_spec !== undefined) {
            return {
              modified_at: computed.analysis_modified_at,
              spec: computed.analysis_spec,
            } as AnalysisFull;
          }
          return get<AnalysisFull>(`/api/analyses/${aid}`);
        },
        fetchCurrent: () => get<AnalysisFull>(`/api/analyses/${aid}`),
      });
      if (outcome.kind !== "saved") {
        if (outcome.kind === "reloaded") reloadAfterConflict(outcome.current);
        throw new AnalysisReloadedError();
      }
      return result as ComputeResult | null;
    },
    onError: (error) => {
      if (!(error instanceof AnalysisReloadedError)) notifications.show({ message: (error as Error).message, color: "red" });
    },
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["analysis", aid] });
      qc.invalidateQueries({ queryKey: ["compute", aid] });
      notifications.show({ message: "Recomputed at current parser/calc versions", color: "teal" });
    },
  });

  const duplicate = useMutation({
    mutationFn: () => post<AnalysisFull>(`/api/analyses/${aid}/duplicate`),
    onSuccess: async (a) => {
      await clearAnalysisQueryCache(qc, a.id);
      notifications.show({ message: "Duplicated; now editing the copy", color: "teal" });
      setSpec(null);
      setRendered(null);
      setActiveSavedPlotId(null);
      setActivePlotBaselineSignature(null);
      setPlotWorkspaceTouched(false);
      onOpenAnalysis(a.id);
    },
  });

  const remove = useMutation({
    mutationFn: () => del(`/api/analyses/${aid}`),
    onSuccess: async () => {
      clearAnalysisWorkspaceEditorState(aid);
      onOpenAnalysisDatabase();
      await clearAnalysisQueryCache(qc, aid);
      await Promise.all([
        qc.invalidateQueries({ queryKey: ["analyses"] }),
        qc.invalidateQueries({ queryKey: ["tree"] }),
      ]);
    },
  });

  const buildPersistPayload = useCallback((sourceSpec: AnalysisSpec | null = spec) => {
    if (!sourceSpec) return null;
    const activePlotForPersist = activeSavedPlotId
      ? (sourceSpec.saved_plots ?? []).find((plot) => plot.id === activeSavedPlotId) ?? null
      : null;
    const baselineDirty = Boolean(
      activePlotForPersist &&
        activePlotBaselineSignature &&
        snapshotSignature(sourceSpec) !== activePlotBaselineSignature,
    );
    const liveDraftSession = Boolean(
      plotSessionActive && activeSavedPlotId === null && plotWorkspaceTouched,
    );
    if (baselineDirty && activePlotForPersist) {
      return buildStablePersistSpec({
        current: sourceSpec,
        mode: "edited_saved",
        savedPlot: activePlotForPersist,
      });
    }
    if (liveDraftSession) {
      return buildStablePersistSpec({
        current: sourceSpec,
        mode: "draft_session",
        normal: normalWorkspaceRef.current ?? captureNormalWorkspace(sourceSpec, activeTab),
      });
    }
    return buildStablePersistSpec({ current: sourceSpec, mode: "stable" });
  }, [
    activePlotBaselineSignature,
    activeSavedPlotId,
    activeTab,
    plotSessionActive,
    plotWorkspaceTouched,
    spec,
  ]);

  // Spec 126.11 (D12): the analysis changed elsewhere (for example an AI assistant added plots).
  // Show the server's version, say so, and drop this save; the user's edit is not applied.
  const reloadAfterConflict = (current: AnalysisFull, options?: { quiet?: boolean }) => {
    qc.setQueryData(["analysis", aid], current);
    void qc.invalidateQueries({ queryKey: ["analyses"] });
    void invalidateAnalysisQueries(qc, aid);
    clearAnalysisWorkspaceEditorState(aid);
    normalWorkspaceRef.current = null;
    setSpec(null);
    setRendered(null);
    setActiveSavedPlotId(null);
    setActivePlotBaselineSignature(null);
    setPlotWorkspaceTouched(false);
    setDirty(false);
    setSaveStatus("saved");
    if (!options?.quiet) {
      notifications.show({ ...ANALYSIS_CHANGED_NOTICE, color: "yellow", autoClose: false });
    }
  };

  const persistAnalysisSpec = (
    persistSpec: AnalysisSpec,
    persistTitle = title,
    options?: { invalidateScientific?: boolean },
  ) => {
    setSaveStatus("saving");
    return persistGuard
      .run({
        send: (expectedModifiedAt) =>
          put<AnalysisFull>(`/api/analyses/${aid}`, {
            title: persistTitle,
            spec: persistableSpec(persistSpec),
            configuration_only: true,
            ...(expectedModifiedAt ? { expected_modified_at: expectedModifiedAt } : {}),
          }),
        fetchCurrent: () => get<AnalysisFull>(`/api/analyses/${aid}`),
      })
      .then((outcome) => {
        if (outcome.kind !== "saved") {
          if (outcome.kind === "reloaded") reloadAfterConflict(outcome.current);
          throw new AnalysisReloadedError();
        }
        const saved = outcome.saved;
        setSaveStatus("saved");
        void refreshPersistedAnalysisQueries(qc, aid, saved);
        if (options?.invalidateScientific) {
          void invalidateAnalysisQueries(qc, aid);
        }
        return saved;
      })
      .catch((error: Error) => {
        if (error instanceof AnalysisReloadedError) throw error;
        setSaveStatus("error");
        notifications.show({ message: error.message, color: "red" });
        throw error;
      });
  };

  const displayResult = rendered?.result ?? compute.data;
  // R3-F7: another writer (an AI assistant adding plots) changed the analysis while this editor sat
  // open. A clean editor takes the new version quietly, so its next edit is not refused and lost;
  // a bookkeeping-only change just moves the baseline. Mid-edit, the refusal path still decides.
  useEffect(() => {
    if (!analysis.data || spec === null) return;
    const clean =
      !dirty &&
      !plotWorkspaceTouched &&
      saveStatus === "saved" &&
      !(plotSessionActive && activeSavedPlotId === null);
    if (persistGuard.observe(analysis.data, clean) === "reload") {
      reloadAfterConflict(analysis.data, { quiet: true });
    }
    // reloadAfterConflict only closes over stable setters and the query client.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [analysis.data, spec, dirty, plotWorkspaceTouched, saveStatus, plotSessionActive, activeSavedPlotId]);

  const cycleNotes = displayResult?.badges.filter(b =>
    ["cycle_detection_available", "cycles_detected", "no_charge_first_pairs"].includes(b.kind)
  ) ?? [];
  const cycleNoteGroups = new Map<string, string[]>();
  for (const note of cycleNotes) {
    const names = cycleNoteGroups.get(note.detail) ?? [];
    if (note.cell_name && !names.includes(note.cell_name)) names.push(note.cell_name);
    cycleNoteGroups.set(note.detail, names);
  }
  const activePlot = spec
    ? (spec.saved_plots ?? []).find((plot) => plot.id === activeSavedPlotId) ?? null
    : null;
  const activePlotDirty = Boolean(
    spec && activePlot && activePlotBaselineSignature && snapshotSignature(spec) !== activePlotBaselineSignature
  );
  const plotTabs = TAB_DEFS.filter((tab) => tab.plotTab).map((tab) => tab.value);
  const isPlotTab = plotTabs.includes(activeTab);
  // A New-plot session is a draft whenever no saved plot is open — even if the
  // default settings happen to signature-match an existing saved plot.
  const isLiveDraft = Boolean(
    spec &&
      isPlotTab &&
      plotSessionActive &&
      activeSavedPlotId === null &&
      plotWorkspaceTouched &&
      spec.selection.entries.length > 0,
  );
  const hasUnsavedPlot = Boolean(isLiveDraft || activePlotDirty);

  const openColdTabWorkspace = useCallback(
    (tab: AnalysisTabKey, sourceSpec: AnalysisSpec) => {
      const opened = resolveColdOpenWorkspace({
        spec: sourceSpec,
        tab,
        viewSignature: snapshotSignature,
        preferredPlotId: lastPlotIdByTabRef.current[tab] ?? null,
      });
      if (tab === "time_capacity") {
        setTimeCapacityVirginNavigation(false);
      }
      setActiveTab(tab);
      setActiveSavedPlotId(opened.activeSavedPlotId);
      setPlotSessionActive(opened.plotSessionActive);
      setPlotWorkspaceTouched(false);
      setSpec(opened.spec);
      if (opened.activeSavedPlotId) {
        lastPlotIdByTabRef.current[tab] = opened.activeSavedPlotId;
        setActivePlotBaselineSignature(snapshotSignature(opened.spec));
        normalWorkspaceRef.current = captureNormalWorkspace(opened.spec, tab);
      } else {
        setActivePlotBaselineSignature(null);
      }
      if (opened.changed) setDirty(true);
    },
    [],
  );

  const applyTabWorkspace = useCallback(
    (tab: AnalysisTabKey, base = spec) => {
      if (!base) {
        setActiveTab(tab);
        return;
      }
      const currentPlot =
        (base.saved_plots ?? []).find((plot) => plot.id === activeSavedPlotId) ?? null;
      if (currentPlot?.tab === tab) {
        setActiveTab(tab);
        setPlotSessionActive(true);
        return;
      }
      // Stay on an in-progress draft for this tab.
      if (
        activeSavedPlotId === null &&
        plotWorkspaceTouched &&
        plotSessionActive &&
        activeTab === tab
      ) {
        setActiveTab(tab);
        return;
      }
      openColdTabWorkspace(tab, base);
    },
    [
      activeSavedPlotId,
      activeTab,
      openColdTabWorkspace,
      plotSessionActive,
      plotWorkspaceTouched,
      spec,
    ],
  );

  // Family tabs must never show another tab's plot as a fake "Unsaved plot".
  useEffect(() => {
    if (!spec || activeTab === "settings" || isLiveDraft) return;
    const sessionOnTab = plotSessionBelongsToTab({
      tab: activeTab,
      activeTab,
      plotSessionActive,
      activeSavedPlotId,
      activePlotTab: activePlot?.tab ?? null,
      plotWorkspaceTouched,
    });
    if (sessionOnTab) return;
    const hasTabPlots = (spec.saved_plots ?? []).some((plot) => plot.tab === activeTab);
    const sessionElsewhere = Boolean(
      plotSessionActive && activePlot && activePlot.tab !== activeTab,
    );
    const emptyButHasPlots = !plotSessionActive && activeSavedPlotId == null && hasTabPlots;
    if (sessionElsewhere || emptyButHasPlots) {
      applyTabWorkspace(activeTab);
    }
  }, [
    activePlot,
    activeSavedPlotId,
    activeTab,
    applyTabWorkspace,
    isLiveDraft,
    plotSessionActive,
    plotWorkspaceTouched,
    spec,
  ]);

  useEffect(() => {
    setAnalysisWorkspaceEditorState({
      analysisId: aid,
      spec,
      title,
      dirty,
      hasUnsavedPlot,
      activeTab,
      timeCapacityVisited,
      activeSavedPlotId,
      activePlotBaselineSignature,
      plotWorkspaceTouched,
      normalWorkspace: normalWorkspaceRef.current,
    });
  }, [
    activePlotBaselineSignature,
    activeSavedPlotId,
    activeTab,
    aid,
    dirty,
    hasUnsavedPlot,
    plotWorkspaceTouched,
    spec,
    timeCapacityVisited,
    title,
  ]);

  useEffect(() => {
    if (!hasUnsavedPlot || !spec) return;
    const onBeforeUnload = (event: BeforeUnloadEvent) => {
      event.preventDefault();
      event.returnValue = "";
    };
    window.addEventListener("beforeunload", onBeforeUnload);
    return () => window.removeEventListener("beforeunload", onBeforeUnload);
  }, [hasUnsavedPlot, spec]);

  const persistWorkspaceAndProceed = (
    proceed: () => void,
    options?: { wait?: boolean },
  ) => {
    if (!spec) {
      proceed();
      return;
    }
    const wait = options?.wait ?? true;
    const persistSpec = buildPersistPayload() ?? stripDraftPlots(spec);
    setDirty(false);
    if (wait) setLeaveSaving(true);
    else proceed();
    void persistAnalysisSpec(persistSpec, title, { invalidateScientific: wait })
      .then(() => {
        if (wait) {
          setLeaveSaving(false);
          proceed();
        }
      })
      .catch(() => {
        if (wait) setLeaveSaving(false);
        setDirty(true);
      });
  };

  useEffect(() => {
    const onLeaveRequest = (event: Event) => {
      if (!isAnalysisWorkspaceViewActive(aid)) return;
      const request = event as CustomEvent<AnalysisLeaveRequestDetail>;
      if (!spec || leaveSaving) return;
      const reason = request.detail.reason ?? "navigate";

      // Keep-mounted navigate: keep the in-memory draft/edits; only flush stable
      // analysis state (membership, etc.) in the background.
      if (reason === "navigate") {
        if (dirty) {
          event.preventDefault();
          persistWorkspaceAndProceed(request.detail.proceed, { wait: false });
        }
        return;
      }

      // Tab close: drafts and dirty saved plots must be saved or discarded.
      if (activePlotDirty && activePlot) {
        event.preventDefault();
        setLeavePrompt({
          proceed: request.detail.proceed,
          mode: "update",
          name: activePlot.name,
          description: activePlot.description ?? "",
          stage: "confirm",
        });
        return;
      }
      if (hasUnsavedPlot && !activePlotDirty) {
        event.preventDefault();
        setLeavePrompt({
          proceed: request.detail.proceed,
          mode: "new",
          name: suggestedPlotName(activeTab, displayResult, spec),
          description: "",
          stage: "confirm",
        });
        return;
      }
      if (dirty) {
        event.preventDefault();
        persistWorkspaceAndProceed(request.detail.proceed);
      }
    };
    window.addEventListener(ANALYSIS_LEAVE_EVENT, onLeaveRequest);
    return () => window.removeEventListener(ANALYSIS_LEAVE_EVENT, onLeaveRequest);
  }, [
    activePlot,
    activePlotDirty,
    activeTab,
    aid,
    dirty,
    displayResult,
    hasUnsavedPlot,
    leaveSaving,
    qc,
    spec,
    timeCapacityVisited,
    title,
  ]);

  const liveUnsavedDraft = isLiveDraft;

  if (analysis.isError && !analysis.data) {
    return (
      <Paper p="lg" withBorder>
        <Stack gap="sm">
          <Alert color="red" title="Could not open analysis">
            {analysis.error.message || "The local analysis service did not respond."}
          </Alert>
          <Button w="fit-content" onClick={() => void analysis.refetch()} loading={analysis.isFetching}>Retry</Button>
          <Button w="fit-content" variant="light" onClick={onOpenAnalysisDatabase}>
            Back to analysis database
          </Button>
        </Stack>
      </Paper>
    );
  }

  if (analysis.isLoading || spec === null) {
    // Opening an analysis is usually instant; hold the height silently rather
    // than flashing a spinner on the way in.
    return <Center h={300}>{showPageLoader ? <Group role="status" gap="xs"><Loader size="sm" />Opening analysis…</Group> : null}</Center>;
  }

  const currentAnalysis = analysis.data!;
  const visibleBadges = (activeTab === "cycles" || activeTab === "recap" ? displayResult?.badges : familyBadges) ?? [];
  const omitted = visibleBadges.filter(b => b.kind === "sample_unavailable");
  const unavailableIds = [...new Set(omitted.flatMap(b => b.cell_id ? [b.cell_id] : []))];
  const failedIds = readiness.issues?.map(issue => issue.cell_id) ?? [];
  const publicationBlocked = readiness.waiting || omitted.length > 0;
  const sourceProblem = readiness.unavailable || readiness.failed;
  const sourceLabel = readiness.unavailable ? "Library unavailable" : "Update paused";
  const sourceHelp = readiness.unavailable
    ? "The local service did not respond. Retry to reload the library details."
    : readiness.issues?.map(issue =>
        issue.name + (issue.reason === "read_error" ? " could not be read." : " could not finish updating. Check that the file is accessible.")
      ).join(" ") || "A source update did not finish.";
  const sampleGroups = groupsQuery.data ?? currentAnalysis.selection_groups;
  const displaySubtitle = plotSubtitle(activeTab, displayResult, spec);
  const displayPlotName =
    activePlot && activePlot.tab === activeTab
      ? activePlot.name
      : activeTab === "recap"
        ? "Recap"
        : "Unsaved plot";
  const folderOptions = flattenFolders(treeQuery.data);
  const plotUpdating = Boolean(compute.isFetching && rendered && activeTab === "cycles");

  const toggleCellVisibility = (cellId: number, context: VisibilityContext) => {
    update((s) => {
      const isHidden = s.selection.exclusions.some((exclusion) =>
        exclusionAppliesToContext(exclusion, cellId, context),
      );
      setCellVisibilityInDraft(
        s,
        sampleGroups,
        cellId,
        context,
        visibilityAfterToggle(isHidden),
      );
    });
  };

  const toggleReplicateVisibility = (groupId: number) => {
    update((s) => {
      const hidden = s.selection.hidden_replicate_group_ids ?? [];
      s.selection.hidden_replicate_group_ids = hidden.includes(groupId)
        ? hidden.filter((id) => id !== groupId)
        : [...hidden, groupId];
    });
  };

  const setAnalysisEntriesVisibility = (entries: SelectionEntry[], visible: boolean) => {
    update((s) => {
      let hiddenGroups = s.selection.hidden_replicate_group_ids ?? [];
      for (const entry of entries) {
        if (entry.kind === "replicate_group") {
          hiddenGroups = visible
            ? hiddenGroups.filter((id) => id !== entry.ref_id)
            : hiddenGroups.includes(entry.ref_id)
              ? hiddenGroups
              : [...hiddenGroups, entry.ref_id];
          continue;
        }

        setCellVisibilityInDraft(
          s,
          sampleGroups,
          entry.ref_id,
          { kind: "cell", ref_id: entry.ref_id },
          visible,
        );
      }
      s.selection.hidden_replicate_group_ids = hiddenGroups;
    });
  };

  /** Pull samples in from another analysis, skipping anything already here. */
  const importAnalysisEntries = (
    entries: { kind: "cell" | "replicate_group"; ref_id: number }[]
  ) => {
    let added = 0;
    update((s) => {
      for (const entry of entries) {
        const present = s.selection.entries.some(
          (existing) => existing.kind === entry.kind && existing.ref_id === entry.ref_id
        );
        if (present) continue;
        s.selection.entries.push({ kind: entry.kind, ref_id: entry.ref_id });
        added += 1;
      }
    });
    notifications.show({
      message:
        added === 0
          ? "Those samples are already in this analysis."
          : `Added ${added} sample${added === 1 ? "" : "s"}.`,
      color: added === 0 ? "gray" : "teal",
    });
  };

  const removeAnalysisEntries = (entries: SelectionEntry[]) => {
    const keys = new Set(entries.map(dcirSampleEntryKey));
    update((s) => {
      const removed = s.selection.entries.filter((entry) => keys.has(dcirSampleEntryKey(entry)));
      if (removed.length === 0) return;
      s.selection.entries = s.selection.entries.filter(
        (entry) => !keys.has(dcirSampleEntryKey(entry)),
      );
      s.selection.exclusions = s.selection.exclusions.filter(
        (exclusion) =>
          !removed.some(
            (entry) =>
              exclusion.entry_kind === entry.kind && exclusion.entry_ref_id === entry.ref_id,
          ),
      );
      const removedGroupIds = new Set(
        removed
          .filter((entry) => entry.kind === "replicate_group")
          .map((entry) => entry.ref_id),
      );
      s.selection.hidden_replicate_group_ids = (
        s.selection.hidden_replicate_group_ids ?? []
      ).filter((id) => !removedGroupIds.has(id));
      // Spec 133 E: a removed sample leaves its folder; an empty folder stays.
      const prunedFolders = pruneSampleFolders(s.sample_folders, removed.map(sampleKey));
      if (prunedFolders) s.sample_folders = prunedFolders;
    });
  };

  // Spec 133 E: the panel's folders. Display only: never `selection`, so nothing recomputes.
  const changeSampleFolders = (next: SampleFolders) => {
    update((s) => {
      s.sample_folders = next;
    });
  };

  const removeAnalysisEntry = (index: number) => {
    const entry = spec.selection.entries[index];
    if (entry) removeAnalysisEntries([entry]);
  };

  const saveProtocolSegment = (segment: ProtocolSegment) => {
    update((s) => {
      const segments = s.protocol_segments ?? [];
      const index = segments.findIndex((item) => item.id === segment.id);
      if (index >= 0) segments[index] = segment;
      else segments.push(segment);
      s.protocol_segments = segments;
    });
  };

  const saveProtocolGroups = (groups: ProtocolFamilyGroup[]) => {
    update((s) => {
      s.protocol_groups = normalizeProtocolGroups(groups);
    });
  };

  const toggleProtocolSegmentHidden = (segmentId: string) => {
    update((s) => {
      const hidden = s.presentation.hidden_protocol_segment_ids ?? [];
      s.presentation.hidden_protocol_segment_ids = hidden.includes(segmentId)
        ? hidden.filter((id) => id !== segmentId)
        : [...hidden, segmentId];
    });
  };

  // Display-only segment visibility for the series-based tabs (steps / DCIR):
  // hides every series that plots the segment, across cells, without recompute.
  const toggleAnalysisSegmentHidden = (segmentId: string) => {
    update((s) => {
      const hidden = s.presentation.hidden_analysis_segment_ids ?? [];
      s.presentation.hidden_analysis_segment_ids = hidden.includes(segmentId)
        ? hidden.filter((id) => id !== segmentId)
        : [...hidden, segmentId];
    });
  };

  const toggleProtocolSegmentExcluded = (segmentId: string) => {
    update((s) => {
      const filter = s.computation.protocol_filter ?? {
        excluded_segment_ids: [],
        only_segment_ids: [],
      };
      const excluded = filter.excluded_segment_ids.includes(segmentId);
      s.computation.protocol_filter = {
        excluded_segment_ids: excluded
          ? filter.excluded_segment_ids.filter((id) => id !== segmentId)
          : [...filter.excluded_segment_ids, segmentId],
        only_segment_ids: excluded
          ? filter.only_segment_ids
          : filter.only_segment_ids.filter((id) => id !== segmentId),
      };
    });
  };

  const useOnlyProtocolSegment = (segmentId: string | null) => {
    update((s) => {
      const filter = s.computation.protocol_filter ?? {
        excluded_segment_ids: [],
        only_segment_ids: [],
      };
      s.computation.protocol_filter = {
        excluded_segment_ids: segmentId
          ? filter.excluded_segment_ids.filter((id) => id !== segmentId)
          : filter.excluded_segment_ids,
        only_segment_ids: segmentId ? [segmentId] : [],
      };
      if (segmentId) {
        s.presentation.hidden_protocol_segment_ids = (
          s.presentation.hidden_protocol_segment_ids ?? []
        ).filter((id) => id !== segmentId);
      }
    });
  };

  const deleteProtocolSegment = (segmentId: string) => {
    update((s) => {
      const without = (values: string[] | undefined) => (values ?? []).filter((id) => id !== segmentId);
      s.protocol_segments = (s.protocol_segments ?? []).filter((segment) => segment.id !== segmentId);
      s.computation.protocol_filter = {
        excluded_segment_ids: without(s.computation.protocol_filter?.excluded_segment_ids),
        only_segment_ids: without(s.computation.protocol_filter?.only_segment_ids),
      };
      s.presentation.hidden_protocol_segment_ids = without(s.presentation.hidden_protocol_segment_ids);
      s.saved_plots = (s.saved_plots ?? []).map((plot) => ({
        ...plot,
        computation: {
          ...plot.computation,
          protocol_filter: {
            excluded_segment_ids: without(plot.computation.protocol_filter?.excluded_segment_ids),
            only_segment_ids: without(plot.computation.protocol_filter?.only_segment_ids),
          },
        },
        presentation: {
          ...plot.presentation,
          hidden_protocol_segment_ids: without(plot.presentation.hidden_protocol_segment_ids),
        },
      }));
    });
  };

  const applyUpdateActivePlot = (name: string, afterUpdate?: (saved: AnalysisSpec) => void) => {
    if (!activePlot || !spec || saveStatus === "saving") return;
    const subtitle = plotSubtitle(activeTab, displayResult, spec);
    const trimmed = name.trim() || activePlot.name;
    const next = clone(spec);
    const updatedPlot = savedPlotFromSpec(
      next,
      activeTab,
      trimmed,
      subtitle,
      activePlot.description,
      activePlot,
    );
    next.saved_plots = (next.saved_plots ?? []).map((plot) =>
      plot.id === activePlot.id ? updatedPlot : plot,
    );
    const persistSpec = buildStablePersistSpec({
      current: next,
      mode: "edited_saved",
      savedPlot: updatedPlot,
    });
    const persistTitle = title;
    setSpec(next);
    normalWorkspaceRef.current = captureNormalWorkspace(next, activeTab);
    setPlotWorkspaceTouched(false);
    setDirty(true);
    void persistAnalysisSpec(persistSpec, persistTitle)
      .then(() => {
        if (
          latestWorkspaceRef.current.spec !== next ||
          latestWorkspaceRef.current.title !== persistTitle
        ) {
          return;
        }
        setActivePlotBaselineSignature(snapshotSignature(next));
        setDirty(false);
        afterUpdate?.(next);
      })
      .catch(() => undefined);
  };

  const updateActivePlot = (options?: { afterUpdate?: (saved: AnalysisSpec) => void }) => {
    if (!activePlot || !spec) return;
    const quantityChanged =
      plotNamingQuantityKey(activeTab, activePlot.presentation) !==
      plotNamingQuantityKey(activeTab, spec.presentation);
    if (quantityChanged) {
      setQuantityRenamePrompt({
        name: activePlot.name,
        suggestedName: suggestedPlotName(activeTab, displayResult, spec),
        afterUpdate: options?.afterUpdate,
      });
      return;
    }
    applyUpdateActivePlot(activePlot.name, options?.afterUpdate);
  };

  const confirmQuantityRenameUpdate = () => {
    if (!quantityRenamePrompt) return;
    const { name, afterUpdate } = quantityRenamePrompt;
    setQuantityRenamePrompt(null);
    applyUpdateActivePlot(name, afterUpdate);
  };

  const renameSavedPlot = (plotId: string, name: string) => {
    if (!spec || saveStatus === "saving") return;
    const validation = validateSavedPlotName(name);
    if (validation.error) {
      notifications.show({ message: validation.error, color: "red" });
      return;
    }
    const target = (spec.saved_plots ?? []).find((plot) => plot.id === plotId);
    if (!target) {
      notifications.show({ message: "Saved plot not found.", color: "red" });
      return;
    }
    if (target.name === validation.value) return;
    const modifiedAt = new Date().toISOString();
    const next = clone(spec);
    const result = renameSavedPlotInList(
      next.saved_plots ?? [],
      plotId,
      validation.value,
      modifiedAt,
    );
    if (!result.changed) return;
    next.saved_plots = result.plots;
    const persistSpec = buildPersistPayload(next) ?? stripDraftPlots(next);
    const persistTitle = title;
    setSpec(next);
    void persistAnalysisSpec(persistSpec, persistTitle).catch((error: unknown) => {
      if (!(error instanceof AnalysisReloadedError)) setDirty(true);
    });
  };

  const openSavedPlotDirect = (plot: SavedAnalysisPlot, base = spec) => {
    const restored = specForSavedPlot(base, plot);
    if (plot.tab === "time_capacity") {
      setTimeCapacityNavigationSession((value) => value + 1);
      setTimeCapacityVirginNavigation(false);
    }
    setActiveSavedPlotId(plot.id);
    setActivePlotBaselineSignature(snapshotSignature(restored));
    normalWorkspaceRef.current = captureNormalWorkspace(restored, plot.tab);
    lastPlotIdByTabRef.current[plot.tab] = plot.id;
    setSpec(restored);
    setPlotWorkspaceTouched(false);
    setPlotSessionActive(true);
    setActiveTab(plot.tab);
  };

  const activateAnalysisTab = (next: AnalysisTabKey) => {
    if (next === activeTab) return;
    if (next === "settings") {
      setActiveTab(next);
      return;
    }
    const leavingDraft = Boolean(isLiveDraft && activeTab !== next);
    const leavingDirtySaved = Boolean(
      activePlotDirty && activePlot && activePlot.tab === activeTab && next !== activeTab,
    );
    if (!leavingDraft && !leavingDirtySaved) {
      applyTabWorkspace(next);
      return;
    }
    modals.open({
      title: leavingDraft ? "Discard the current draft?" : "Discard unsaved edits?",
      children: (
        <Stack gap="md">
          <Text size="sm">
            {leavingDraft
              ? "Switching tabs will discard this unsaved draft."
              : "Switching tabs will discard edits that were not written back."}
          </Text>
          <Group justify="flex-end" wrap="nowrap" gap="xs">
            <Button variant="default" onClick={() => modals.closeAll()}>
              Cancel
            </Button>
            {leavingDraft ? (
              <Button
                variant="light"
                onClick={() => {
                  modals.closeAll();
                  setSaveDraft({
                    name: suggestedPlotName(activeTab, displayResult, spec),
                    description: "",
                    source: "live",
                    afterSave: "switch_tab",
                    targetTab: next,
                  });
                }}
              >
                Save as new plot
              </Button>
            ) : (
              <Button
                variant="light"
                onClick={() => {
                  modals.closeAll();
                  updateActivePlot({ afterUpdate: saved => applyTabWorkspace(next, saved) });
                }}
              >
                Save changes
              </Button>
            )}
            <Button
              color="red"
              onClick={() => {
                modals.closeAll();
                applyTabWorkspace(next);
              }}
            >
              Discard and switch
            </Button>
          </Group>
        </Stack>
      ),
    });
  };

  const openSavedPlot = (plot: SavedAnalysisPlot) => {
    const switchingAwayFromDraft = Boolean(
      hasUnsavedPlot && activeSavedPlotId === null && plotSessionActive,
    );
    const switchingAwayFromDirtySaved = Boolean(
      activePlotDirty && activeSavedPlotId && activeSavedPlotId !== plot.id,
    );
    if (!switchingAwayFromDraft && !switchingAwayFromDirtySaved) {
      openSavedPlotDirect(plot);
      return;
    }
    modals.open({
      title: switchingAwayFromDraft ? "Discard the current draft?" : "Discard unsaved edits?",
      children: (
        <Stack gap="md">
          <Text size="sm">
            {switchingAwayFromDraft
              ? "Opening another plot will discard this unsaved draft."
              : "Opening another plot will discard edits that were not written back."}
          </Text>
          <Group justify="flex-end" wrap="nowrap" gap="xs">
            <Button variant="default" onClick={() => modals.closeAll()}>
              Cancel
            </Button>
            {switchingAwayFromDraft ? (
              <Button
                variant="light"
                onClick={() => {
                  modals.closeAll();
                  setSaveDraft({
                    name: suggestedPlotName(activeTab, displayResult, spec),
                    description: "",
                    source: "live",
                    afterSave: "none",
                  });
                }}
              >
                Save as new plot
              </Button>
            ) : (
              <Button
                variant="light"
                onClick={() => {
                  modals.closeAll();
                  updateActivePlot({ afterUpdate: saved => openSavedPlotDirect(plot, saved) });
                }}
              >
                Save changes
              </Button>
            )}
            <Button
              color="red"
              onClick={() => {
                modals.closeAll();
                openSavedPlotDirect(plot);
              }}
            >
              Discard and open
            </Button>
          </Group>
        </Stack>
      ),
    });
  };

  const commitSavedPlot = () => {
    if (!saveDraft || !spec || saveStatus === "saving") return;
    // All paths, including Enter and the open/new/switch dialogs, share this check.
    if (activeTab === "time_capacity" && !timeCapacityReady) {
      notifications.show({ message: "Wait for the cycle range to finish loading before saving.", color: "yellow" });
      return;
    }
    const afterSave = saveDraft.afterSave ?? "none";
    const targetTab = saveDraft.targetTab;
    const source = saveDraft.source;
    const draftName = saveDraft.name;
    const draftDescription = saveDraft.description;
    const now = new Date().toISOString();
    const subtitle = plotSubtitle(activeTab, displayResult, spec);
    const plot =
      source === "draft"
        ? savedPlotFromDraftSource({
            draft: draftPlotFromWorkspace(spec, activeTab, draftName, now),
            name: draftName,
            subtitle: "",
            description: draftDescription,
            id: uid(),
            modifiedAt: now,
          })
        : savedPlotFromSpec(spec, activeTab, draftName, subtitle, draftDescription);
    copyRememberedPlotStyleSections(
      plotStyleKeyFor(aid, activeTab, activeSavedPlotId, draftPlotSessionId),
      plotStyleKeyFor(aid, plot.tab, plot.id, draftPlotSessionId),
    );
    setSaveDraft(null);
    const next = buildCommitSavedPlotSpec({
      current: spec,
      plot,
      source,
      afterSave: "none",
    });
    const restored = specForSavedPlot(next, plot);
    next.selection = restored.selection;
    next.computation = restored.computation;
    next.aggregation = restored.aggregation;
    next.presentation = restored.presentation;
    const persistTitle = title;
    setDirty(true);
    setSpec(next);
    setActiveSavedPlotId(plot.id);
    if (plot.tab === "time_capacity") setTimeCapacityVirginNavigation(false);
    setActiveTab(plot.tab);
    setActivePlotBaselineSignature(null);
    normalWorkspaceRef.current = captureNormalWorkspace(next, plot.tab);
    setPlotWorkspaceTouched(false);
    setPlotSessionActive(true);
    if (afterSave === "new_plot") {
      queueMicrotask(() => startNewPlotReset());
    }
    void persistAnalysisSpec(next, persistTitle)
      .then(() => {
        if (
          latestWorkspaceRef.current.spec === next &&
          latestWorkspaceRef.current.title === persistTitle
        ) {
          setActivePlotBaselineSignature(snapshotSignature(next));
          setDirty(false);
          if (afterSave === "switch_tab" && targetTab) {
            openColdTabWorkspace(targetTab, next);
          }
        }
      })
      .catch((error: unknown) => {
        if (!(error instanceof AnalysisReloadedError)) setDirty(true);
      });
  };

  const startNewPlotReset = () => {
    if (spec && !(hasUnsavedPlot && activeSavedPlotId === null)) {
      normalWorkspaceRef.current = captureNormalWorkspace(spec, activeTab);
    }
    const family = plotStylePresetFamilyForTab(activeTab);
    const defaults = plotPresetQuery.data?.presets ?? [];
    const preset =
      defaults.find(
        (item) => item.is_default && item.plot_family === family,
      ) ??
      defaults.find(
        (item) => item.is_default && item.plot_family === "all",
      );
    const initialStyle = defaultPlotStyleForTab(activeTab, preset?.style);
    setDraftPlotSessionId(newComputeToken());
    if (activeTab === "time_capacity") {
      setTimeCapacityNavigationSession((value) => value + 1);
      setTimeCapacityReady(false);
      setTimeCapacityVirginNavigation(true);
    }
    update((s) => {
      const entries = clone(s.selection.entries);
      const savedPlots = clone(s.saved_plots ?? []);
      const existingStyles = { ...(s.presentation.plot_styles ?? {}) };
      const pendingBalance = !plotSessionActive && activeTab === "time_capacity" &&
        s.computation.time_capacity?.view === "charge_balance" ? s.computation.time_capacity : undefined;
      s.selection = {
        entries,
        exclusions: [],
        hidden_replicate_group_ids: [],
      };
      s.computation = clone(DEFAULT_COMPUTATION);
      if (pendingBalance) s.computation.time_capacity = clone(pendingBalance);
      s.aggregation = clone(DEFAULT_AGGREGATION);
      s.presentation = {
        ...clone(DEFAULT_PRESENTATION),
        legend: false,
        plot_style: initialStyle,
        plot_styles: {
          ...existingStyles,
          [activeTab]: initialStyle,
        },
      };
      s.saved_plots = savedPlots;
      s.draft_plots = null;
      s.draft_plot = null;
    });
    setActiveSavedPlotId(null);
    setActivePlotBaselineSignature(null);
    setPlotWorkspaceTouched(true);
    setPlotSessionActive(true);
  };

  const startNewPlot = () => {
    if (!spec || spec.selection.entries.length === 0) return;
    const hasDraft = Boolean(hasUnsavedPlot && activeSavedPlotId === null);
    if (hasDraft) {
      modals.open({
        title: "Discard the current draft?",
        children: (
          <Stack gap="md">
            <Text size="sm">
              Starting a new plot will discard the current unsaved draft.
            </Text>
            <Group justify="flex-end" wrap="nowrap" gap="xs">
              <Button variant="default" onClick={() => modals.closeAll()}>
                Cancel
              </Button>
              <Button
                variant="light"
                onClick={() => {
                  modals.closeAll();
                  setSaveDraft({
                    name: suggestedPlotName(activeTab, displayResult, spec),
                    description: "",
                    source: "live",
                    afterSave: "new_plot",
                  });
                }}
              >
                Save as new plot
              </Button>
              <Button
                color="red"
                onClick={() => {
                  modals.closeAll();
                  startNewPlotReset();
                }}
              >
                Discard and start new
              </Button>
            </Group>
          </Stack>
        ),
      });
      return;
    }
    startNewPlotReset();
  };

  const discardLeaveChanges = () => {
    if (!leavePrompt || !spec) {
      const proceed = leavePrompt?.proceed;
      setLeavePrompt(null);
      proceed?.();
      return;
    }
    const proceed = leavePrompt.proceed;
    const mode = leavePrompt.mode;
    if ((mode === "update" || mode === "copy") && activePlot) {
      const restoredView = specForSavedPlot(spec, activePlot);
      const next = buildDiscardEditedSavedPlotSpec(spec, restoredView);
      setLeaveSaving(true);
      persistAnalysisSpec(next, title, { invalidateScientific: true })
        .then(() => {
          setSpec(next);
          setActivePlotBaselineSignature(snapshotSignature(next));
          normalWorkspaceRef.current = captureNormalWorkspace(next, activePlot.tab);
          setPlotWorkspaceTouched(false);
          setDirty(false);
          setLeaveSaving(false);
          setLeavePrompt(null);
          proceed();
        })
        .catch(() => {
          setLeaveSaving(false);
        });
      return;
    }
    const normal = normalWorkspaceRef.current ?? captureNormalWorkspace(spec, activeTab);
    let next = buildDiscardNewPlotSpec(spec, normal);
    const tabPlots = (next.saved_plots ?? []).filter((plot) => plot.tab === normal.tab);
    const reopen = tabPlots[0] ?? null;
    if (reopen) next = specForSavedPlot(next, reopen);
    setLeaveSaving(true);
    persistAnalysisSpec(next, title, { invalidateScientific: true })
      .then(() => {
        setSpec(next);
        setActiveTab(normal.tab);
        setActiveSavedPlotId(reopen?.id ?? null);
        setActivePlotBaselineSignature(reopen ? snapshotSignature(next) : null);
        setPlotSessionActive(Boolean(reopen));
        normalWorkspaceRef.current = normal;
        setPlotWorkspaceTouched(false);
        setDirty(false);
        setLeaveSaving(false);
        setLeavePrompt(null);
        proceed();
      })
      .catch(() => {
        setLeaveSaving(false);
      });
  };

  const savePlotAndLeave = () => {
    if (activeTab === "time_capacity" && !timeCapacityReady) {
      notifications.show({ message: "Wait for the plot to finish loading before saving.", color: "yellow" });
      return;
    }
    if (!leavePrompt) return;
    const subtitle = plotSubtitle(activeTab, displayResult, spec);
    const next = stripDraftPlots(clone(spec));
    const mode = leavePrompt.mode;
    const plot =
      mode === "update" && activePlot
        ? savedPlotFromSpec(
            next,
            activeTab,
            activePlot.name,
            subtitle,
            activePlot.description,
            activePlot,
          )
        : savedPlotFromSpec(
            next,
            activeTab,
            leavePrompt.name,
            subtitle,
            leavePrompt.description || null,
          );
    copyRememberedPlotStyleSections(
      plotStyleKeyFor(aid, activeTab, activeSavedPlotId, draftPlotSessionId),
      plotStyleKeyFor(aid, plot.tab, plot.id, draftPlotSessionId),
    );
    if (mode === "update" && activePlot) {
      next.saved_plots = (next.saved_plots ?? []).map((item) =>
        item.id === activePlot.id ? plot : item,
      );
    } else {
      next.saved_plots = [...(next.saved_plots ?? []), plot];
    }
    setLeaveSaving(true);
    persistAnalysisSpec(next, title, { invalidateScientific: true })
      .then(() => {
        setSpec(next);
        setDirty(false);
        setActiveSavedPlotId(plot.id);
        setActivePlotBaselineSignature(snapshotSignature(next));
        setPlotWorkspaceTouched(false);
        setPlotSessionActive(true);
        const proceed = leavePrompt.proceed;
        setLeaveSaving(false);
        setLeavePrompt(null);
        proceed();
      })
      .catch(() => {
        setLeaveSaving(false);
      });
  };

  const hasSamples = spec.selection.entries.length > 0;
  const activeTabPlotSession = plotSessionBelongsToTab({
    tab: activeTab,
    activeTab,
    plotSessionActive,
    activeSavedPlotId,
    activePlotTab: activePlot?.tab ?? null,
    plotWorkspaceTouched,
  });
  const rateCapabilityRecognitionEnabled = shouldRunLivePlotCompute({
    workspaceVisible: workspaceVisible && readiness.readable,
    plotSessionActive: activeTab === "crate" && activeTabPlotSession,
    hasSamples: hasSamples && !hasMetadataOnlySources,
  });

  const sidebar = (
    <Stack w={330} gap="xs" style={{ flexShrink: 0 }}>
      <SamplePanel
        selection={spec.selection}
        groups={sampleGroups}
        cells={currentAnalysis.selection_cells}
        analysisId={aid}
        result={rendered?.result}
        onAdd={() => setAddOpen(true)}
        onRemoveEntry={removeAnalysisEntry}
        onToggleCell={toggleCellVisibility}
        onToggleReplicate={toggleReplicateVisibility}
        onImportEntries={importAnalysisEntries}
        // Spec 133 E: search, selection and bulk actions on every tab.
        bulkActionsEnabled
        onSetEntriesVisibility={setAnalysisEntriesVisibility}
        onRemoveEntries={removeAnalysisEntries}
        sampleFolders={spec.sample_folders}
        onSampleFoldersChange={changeSampleFolders}
      />
      {(["cycles", "steps", "recap", "time_capacity"] as AnalysisTabKey[]).includes(activeTab) &&
        !hasMetadataOnlySources &&
        (activeTab !== "steps" || activeProtocolPolicy.supported) && (
        <ProtocolSegmentsPanel
          cellIds={protocolCellIds}
          segments={spec.protocol_segments ?? []}
          protocolGroups={spec.protocol_groups ?? []}
          onSaveProtocolGroups={saveProtocolGroups}
          // On the steps tab, hiding a segment hides the series that plot it —
          // a display-only filter (hidden_analysis_segment_ids). On the cycle /
          // time-capacity tabs it masks those steps in the computed data
          // (hidden_protocol_segment_ids), which is a different, cached effect.
          hiddenSegmentIds={
            activeTab === "steps"
              ? spec.presentation.hidden_analysis_segment_ids ?? []
              : spec.presentation.hidden_protocol_segment_ids ?? []
          }
          excludedSegmentIds={spec.computation.protocol_filter?.excluded_segment_ids ?? []}
          onlySegmentIds={spec.computation.protocol_filter?.only_segment_ids ?? []}
          onSaveSegment={saveProtocolSegment}
          onDeleteSegment={deleteProtocolSegment}
          onToggleHidden={
            activeTab === "steps"
              ? toggleAnalysisSegmentHidden
              : toggleProtocolSegmentHidden
          }
          onToggleExcluded={toggleProtocolSegmentExcluded}
          onUseOnly={useOnlyProtocolSegment}
        />
      )}
      {(activeTab === "cycles" || activeTab === "time_capacity") && (
        <Group gap={4} align="flex-end" wrap="nowrap">
          <Select
            style={{ flex: 1, minWidth: 0 }}
            label="Cycle pairing"
            size="xs"
            allowDeselect={false}
            data={[
              { value: "programmed", label: "Programmed cycles" },
              { value: "charge_discharge", label: "Charge then discharge", disabled: !analysisCapabilities.data?.capabilities?.charge_discharge_pairing },
              { value: "discharge_charge", label: "Discharge then charge", disabled: !analysisCapabilities.data?.capabilities?.discharge_charge_pairing },
            ]}
            value={spec.computation.cycle_pairing ?? "programmed"}
            onChange={(value) => update((draft) => {
              draft.computation.cycle_pairing = value === "discharge_charge" || value === "charge_discharge" ? value : "programmed";
            })}
          />
          <Popover position="bottom-end" withArrow shadow="md" width={310} trapFocus returnFocus>
            <Popover.Target>
              <ActionIcon size="sm" mb={3} variant="subtle" aria-label="About cycle pairing" title="About cycle pairing">
                <IconInfoCircle size={16} />
              </ActionIcon>
            </Popover.Target>
            <Popover.Dropdown>
              <Stack gap="xs" tabIndex={0} data-autofocus mah="60vh" style={{ overflowY: "auto" }}>
                <Text size="sm"><b>Programmed cycles.</b> Use the cycles recorded by the instrument. If a BioLogic run has no cycle numbers, count each charge and its following discharge as one cycle.</Text>
                <Text size="sm"><b>Charge then discharge.</b> Count one cycle each time a charge is followed by a discharge. An opening discharge stays in the time plot.</Text>
                <Text size="sm"><b>Discharge then charge.</b> Count one cycle each time a discharge is followed by a charge. Choose this to include an opening discharge in cycle 1.</Text>
                {analysisCapabilities.isSuccess && !analysisCapabilities.data.capabilities?.discharge_charge_pairing &&
                  <Text size="xs" c="dimmed">Restart CellXplorer to enable discharge-first pairing.</Text>}
                {cycleNoteGroups.size > 0 && <Divider label="Current selection" />}
                {Array.from(cycleNoteGroups, ([detail, names]) => (
                  <Text key={detail} size="xs" c="dimmed">{names.length > 0 && <b>{names.join(", ")}. </b>}{detail}</Text>
                ))}
              </Stack>
            </Popover.Dropdown>
          </Popover>
        </Group>
      )}
      {activeTab === "time_capacity" && (
        <TimeCapacitySettings
          spec={spec}
          update={update}
          resetAxis={resetTimeCapacityAxis}
          voltageChannels={timeCapacityVoltageChannels}
          effectiveLimit={timeDisplayLimit}
          selectedCells={selectedTimeCapacityCells}
        />
      )}
      {activeTab === "cycles" && (
        <CycleSettings
          spec={spec}
          result={displayResult}
          update={update}
          resetAxis={(s, axis) => resetManualAxis(s, "cycles", axis)}
        />
      )}
      {activeTab === "steps" && !hasMetadataOnlySources && activeProtocolPolicy.supported && (
        <StepsSettings
          analysisId={aid}
          spec={spec}
          cells={currentAnalysis.selection_cells}
          update={update}
        />
      )}
      {activeTab === "dcir" && !hasMetadataOnlySources && activeProtocolPolicy.supported && (
        <DcirSettings
          analysisId={aid}
          spec={spec}
          cells={currentAnalysis.selection_cells}
          update={update}
        />
      )}
      {activeTab === "chargeability" && !hasMetadataOnlySources && activeProtocolPolicy.supported && (
        <ChargeabilitySettings
          analysisId={aid}
          spec={spec}
          update={update}
        />
      )}
      {activeTab === "crate" && !hasMetadataOnlySources && activeProtocolPolicy.supported && (
        <RateCapabilitySettings
          analysisId={aid}
          spec={spec}
          update={update}
          recognitionEnabled={rateCapabilityRecognitionEnabled}
        />
      )}
    </Stack>
  );

  const draftPlotSession = Boolean(isLiveDraft && activeTabPlotSession);
  const newPlotHeaderProps = {
    onNewPlot: startNewPlot,
    newPlotEnabled: hasSamples && activeProtocolPolicy.supported && !hasMetadataOnlySources,
    onUpdatePlot: draftPlotSession
      ? () =>
          setSaveDraft({
            name: suggestedPlotName(activeTab, displayResult, spec),
            description: "",
            source: "live",
          })
      : updateActivePlot,
    updatePlotEnabled: (activeTab !== "time_capacity" || timeCapacityReady) && saveStatus !== "saving" && !hasMetadataOnlySources && activeProtocolPolicy.supported && (draftPlotSession
      ? true
      : Boolean(activeSavedPlotId && (activePlotDirty || activeTab !== "recap") && activePlot?.tab === activeTab)),
    updatePlotLabel: draftPlotSession ? "Save as" : "Update",
  };

  const preparingFamily = (tab: AnalysisTabKey) =>
    tab !== activeTab && familyRetention.preload?.tab === tab;
  const familySpec = (tab: AnalysisTabKey) => preparingFamily(tab)
    ? preloadedSpec! : spec;
  const familyPlotId = (tab: AnalysisTabKey) => preparingFamily(tab)
    ? familyRetention.preload!.id : activePlot?.tab === tab ? activeSavedPlotId : null;
  const familyPlotKey = (tab: AnalysisTabKey) =>
    plotStyleKeyFor(aid, tab, familyPlotId(tab), draftPlotSessionId);
  const familyPlotName = (tab: AnalysisTabKey) => preparingFamily(tab)
    ? familyRetention.preload!.name : displayPlotName;
  const validPlotIds = new Set((spec.saved_plots ?? []).map((plot) => plot.id));
  const retainedPanelProps = (tab: AnalysisTabKey) => ({
    value: tab,
    label: TAB_DEFS.find((item) => item.value === tab)?.label ?? tab,
    active: activeTab === tab,
    visible: workspaceVisible && (readiness.readable || !hasSamples),
    publishable: !readiness.waiting && !omitted.length,
    onBadges: tab === "cycles" || tab === "recap" ? undefined : setFamilyBadges,
    sourceRevision: readiness.revision,
    preparing: preparingFamily(tab),
    retain: !hasMetadataOnlySources && familyRetention.retain && (workspaceVisible || familyRetention.visited.has(tab)),
    retainable: tab === "recap" || tab === "settings" || familyPlotId(tab) !== null,
    validPlotIds,
    plotId: familyPlotId(tab),
    onSettled: familyRetention.settled,
  });
  // Hidden preparation does not mount settings or run effects that edit the live spec.
  // Keep the sidebar's width so the graph is born at its final visible dimensions.
  const familySidebar = (tab: AnalysisTabKey) => (
    <Box w={330} style={{ flexShrink: 0 }}>{preparingFamily(tab) ? null : sidebar}</Box>
  );
  const familyUpdate = (tab: AnalysisTabKey) => preparingFamily(tab) ? (_fn: (s: AnalysisSpec) => void) => {} : update;

  const plotSurfaceFor = (tab: AnalysisTabKey, card: ReactNode) => {
    if (hasMetadataOnlySources && tab !== "settings") {
      return <CanonicalCyclingUnavailableState />;
    }
    const policy = protocolPolicyForTab(tab);
    if (policy.family && !policy.supported) {
      return <ProtocolMappingRequiredState policy={policy} />;
    }
    if (!analysisTabRequiresPlotSession(tab)) return card;
    const sessionOnTab = preparingFamily(tab) || plotSessionBelongsToTab({
      tab,
      activeTab,
      plotSessionActive,
      activeSavedPlotId,
      activePlotTab: activePlot?.tab ?? null,
      plotWorkspaceTouched,
    });
    if (!sessionOnTab) return <PlotWorkspaceEmpty hasSamples={hasSamples} onNewPlot={startNewPlot} />;
    if (readiness.waiting && !readiness.revision) {
      // Only the data area needs a placeholder on a cold open. Never substitute
      // a saved image or an overview from a different view.
      return (
        <Paper p="sm" withBorder>
          <PlotHeader plotName={familyPlotName(tab)} subtitle={tabLabel(tab)} {...newPlotHeaderProps} />
          <Center h={500}>
            {sourceProblem ? <Text size="sm" c="dimmed">Plot unavailable until the selected Cells are ready.</Text>
              : showSourceProgress ? <Loader size="sm" /> : null}
          </Center>
        </Paper>
      );
    }
    // Cycles and Time/Capacity retain the viewport and per-series ends across
    // complete revisions. A different selection must start with neither.
    return <Fragment key={tab === "time_capacity" || tab === "cycles" ? readiness.scope : readiness.revision}>{card}</Fragment>;
  };

  // Spec 125 D3: a batch delete is one spec save and follows the single-delete rule.
  const deleteSavedPlots = (plotIds: string[]): boolean => {
    if (!spec) return false;
    if (saveStatus === "saving") {
      notifications.show({ message: "The analysis is still saving. Try deleting again in a moment.", color: "yellow" });
      return false;
    }
    const next = clone(spec);
    const { remaining, deleted, replacement, activeDeleted } = savedPlotsAfterDelete(
      next.saved_plots ?? [],
      new Set(plotIds),
      activeSavedPlotId,
    );
    // The plots are already gone: the selection may drop them.
    if (deleted.length === 0) return true;
    next.saved_plots = remaining;
    const persistTitle = title;
    const localSpec = replacement ? specForSavedPlot(next, replacement) : next;
    const persistSpec = buildPersistPayload(localSpec) ?? stripDraftPlots(localSpec);

    if (replacement) {
      setActiveSavedPlotId(replacement.id);
      setActivePlotBaselineSignature(snapshotSignature(localSpec));
      normalWorkspaceRef.current = captureNormalWorkspace(localSpec, replacement.tab);
      lastPlotIdByTabRef.current[replacement.tab] = replacement.id;
      setPlotWorkspaceTouched(false);
      setPlotSessionActive(true);
      setActiveTab(replacement.tab);
    } else if (activeDeleted) {
      setActiveSavedPlotId(null);
      setActivePlotBaselineSignature(null);
      setPlotWorkspaceTouched(false);
      setPlotSessionActive(false);
    }
    setSpec(localSpec);
    void persistAnalysisSpec(persistSpec, persistTitle).catch((error: unknown) => {
      if (!(error instanceof AnalysisReloadedError)) setDirty(true);
    });
    return true;
  };

  // Spec 125 D6: one save for every target; the open plot shows the result at once.
  const applyStyleToSelectedPlots = (source: PlotStyle, groups: Set<PlotStyleGroupId>) => {
    const targets = applyStyleTargets;
    setApplyStyleTargets(null);
    if (!spec || !targets?.length) return;
    if (saveStatus === "saving") {
      notifications.show({ message: "The analysis is still saving. Try again in a moment.", color: "yellow" });
      return;
    }
    const tab = targets[0].tab;
    const next = clone(spec);
    const { plots, previous } = applyStyleToSavedPlots(
      next.saved_plots ?? [],
      new Set(targets.map((plot) => plot.id)),
      tab,
      source,
      groups,
      new Date().toISOString(),
    );
    const changed = Object.keys(previous).length;
    if (changed === 0) return;
    next.saved_plots = plots;
    const active = activeSavedPlotId && previous[activeSavedPlotId]
      ? plots.find((plot) => plot.id === activeSavedPlotId) ?? null
      : null;
    let localSpec = next;
    let workspace: SavedPlotStyleBatchUndo["workspace"] = null;
    if (active) {
      if (activePlotDirty) {
        // Unsaved edits stay unsaved edits, with the applied groups on top.
        const applied = applyPlotStyleGroups(currentPlotStyle(next, tab), source, groups);
        workspace = {
          plotId: active.id,
          appliedStyle: JSON.stringify(applied),
          plotStyles: structuredClone(next.presentation.plot_styles),
          hadPlotStyles: "plot_styles" in next.presentation,
        };
        next.presentation.plot_styles = { ...(next.presentation.plot_styles ?? {}), [tab]: applied };
      } else {
        localSpec = specForSavedPlot(next, active);
      }
      setActivePlotBaselineSignature(snapshotSignature(specForSavedPlot(next, active)));
    }
    const persistSpec = buildPersistPayload(localSpec) ?? stripDraftPlots(localSpec);
    setSpec(localSpec);
    void persistAnalysisSpec(persistSpec, title).catch((error: unknown) => {
      if (!(error instanceof AnalysisReloadedError)) setDirty(true);
    });
    const batch: SavedPlotStyleBatchUndo = { tab, previous, workspace };
    const notificationId = `saved-plot-style-${Date.now()}`;
    notifications.show({
      id: notificationId,
      color: "teal",
      autoClose: 15_000,
      message: (
        <Group justify="space-between" wrap="nowrap" gap="sm">
          <Text size="sm">
            Style applied to {changed} saved plot{changed === 1 ? "" : "s"}.
          </Text>
          <Button
            size="compact-xs"
            variant="subtle"
            onClick={() => {
              // Keep the Undo offer while a save is still in flight, so it can be retried.
              if (undoSavedPlotStylesRef.current(batch)) notifications.hide(notificationId);
            }}
          >
            Undo
          </Button>
        </Group>
      ),
    });
  };

  // Reassigned every render so Undo acts on the analysis as it is when clicked.
  undoSavedPlotStylesRef.current = (batch) => {
    if (!spec) return false;
    if (saveStatus === "saving") {
      notifications.show({ message: "The analysis is still saving. Try Undo again in a moment.", color: "yellow" });
      return false;
    }
    const next = clone(spec);
    next.saved_plots = restoreSavedPlotStyles(next.saved_plots ?? [], batch.previous);
    const active = activeSavedPlotId && batch.previous[activeSavedPlotId]
      ? next.saved_plots.find((plot) => plot.id === activeSavedPlotId) ?? null
      : null;
    let localSpec = next;
    if (active) {
      const workspace = batch.workspace?.plotId === active.id ? batch.workspace : null;
      if (workspace) {
        // Put the open plot's live style back only if nothing was edited since.
        if (JSON.stringify(currentPlotStyle(next, batch.tab)) === workspace.appliedStyle) {
          if (workspace.hadPlotStyles) next.presentation.plot_styles = structuredClone(workspace.plotStyles);
          else delete next.presentation.plot_styles;
        }
      } else if (!activePlotDirty) {
        localSpec = specForSavedPlot(next, active);
      }
      setActivePlotBaselineSignature(snapshotSignature(specForSavedPlot(next, active)));
    }
    const persistSpec = buildPersistPayload(localSpec) ?? stripDraftPlots(localSpec);
    setSpec(localSpec);
    void persistAnalysisSpec(persistSpec, title).catch((error: unknown) => {
      if (!(error instanceof AnalysisReloadedError)) setDirty(true);
    });
    return true;
  };

  const savedPlotsPanelFor = (tab: AnalysisTabKey) => {
    const policy = protocolPolicyForTab(tab);
    if (policy.family && !policy.supported) {
      return <ProtocolMappingRequiredState policy={policy} compact />;
    }
    return (
      <SavedPlotsPanel
        // A new panel per visit: a retained (frozen) tab would otherwise keep
        // its selection, and an unretained one would lose it (Spec 125 D2).
        key={`saved-plots-${tab}-${tabVisitRef.current.visit}`}
        analysisId={aid}
        activeTab={tab}
        baseSpec={spec}
        plots={spec.saved_plots ?? []}
        activeSavedPlotId={activeSavedPlotId}
        activePlotDirty={activePlotDirty}
        hasSamples={hasSamples}
        showSaveNew={!draftPlotSession}
        canSaveNew={!hasMetadataOnlySources && activeTabPlotSession && tab === activeTab && (tab !== "time_capacity" || timeCapacityReady)}
        draft={null}
        liveUnsaved={liveUnsavedDraft && tab === activeTab}
        onOpenDraft={() => {
          const alreadyActive =
            activeSavedPlotId === null && plotSessionActive && plotWorkspaceTouched;
          if (!alreadyActive) setDraftPlotSessionId(newComputeToken());
          setActiveSavedPlotId(null);
          setActivePlotBaselineSignature(null);
          setPlotWorkspaceTouched(true);
          setPlotSessionActive(true);
          setActiveTab(tab);
        }}
        onSaveNew={() =>
          setSaveDraft({
            name: suggestedPlotName(tab, displayResult, spec),
            description: "",
            source: "live",
          })
        }
        onOpen={openSavedPlot}
        onRename={renameSavedPlot}
        onDelete={deleteSavedPlots}
        onApplyStyle={(plots) => setApplyStyleTargets(plots)}
        onExportImages={
          publicationBlocked || tab === "recap"
            ? undefined
            : (plots) => setExportImageTargets({ plots, viewSize: tabPlotViewSize(aid, tab) })
        }
        allowPreviewGeneration={!readiness.waiting && !omitted.length && !hasMetadataOnlySources && (
          tab === "time_capacity"
            ? timeCapacityReady
            : tab === "chargeability"
              ? chargeabilityReady
              : tab === "crate"
                ? rateCapabilityReady
                : tab === "cycles" || tab === "recap"
                  ? cycleLivePlotReady
                  : true
        )}
      />
    );
  };

  return (
    <SampleStyleProvider active={activeTabPlotSession ? familyPlotKey(activeTab) : ""} scope={activeTab} update={update}>
    <Stack gap="sm" data-analysis-editor={aid}>
      <ApplyStyleToPlotsModal
        opened={applyStyleTargets !== null}
        tab={applyStyleTargets?.[0]?.tab ?? activeTab}
        targets={applyStyleTargets ?? []}
        openPlot={
          applyStyleTargets?.length && applyStyleTargets[0].tab === activeTab && activeTabPlotSession
            ? { name: activePlot?.name ?? "Unsaved plot", style: currentPlotStyle(spec, activeTab) }
            : null
        }
        onClose={() => setApplyStyleTargets(null)}
        onApply={applyStyleToSelectedPlots}
      />
      {aid !== undefined && aid !== null ? (
        <BatchImageExportModal
          opened={!publicationBlocked && exportImageTargets !== null}
          analysisId={aid}
          analysisTitle={title.trim() || "Analysis"}
          tab={exportImageTargets?.plots[0]?.tab ?? activeTab}
          tabLabel={tabLabel(exportImageTargets?.plots[0]?.tab ?? activeTab)}
          baseSpec={spec}
          plots={exportImageTargets?.plots ?? []}
          openPlotDirty={
            activePlotDirty && activePlot && exportImageTargets?.plots.some((plot) => plot.id === activePlot.id)
              ? activePlot.name
              : null
          }
          viewSize={exportImageTargets?.viewSize ?? null}
          onClose={() => setExportImageTargets(null)}
        />
      ) : null}
      <AnalysisTabHeader value={activeTab} onCommit={activateAnalysisTab}>
        <Group justify="space-between" align="center">
          <TextInput
            aria-label="Analysis title"
            value={title}
            onChange={(e) => {
              setTitle(e.currentTarget.value);
              setDirty(true);
            }}
            variant="unstyled"
            style={{ flex: "1 1 160px", minWidth: 0, maxWidth: 620 }}
            styles={{ input: { fontSize: 22, fontWeight: 700 } }}
          />
          <Group gap="xs">
            {readiness.waiting && (sourceProblem || showSourceProgress) && (
              sourceProblem ? (
                <Popover position="bottom-end" width={310} withArrow shadow="md" returnFocus>
                  <Popover.Target>
                    <Button size="compact-sm" variant="light" color="orange">
                      {sourceLabel}{readiness.revision ? " \u00b7 Previous results" : ""}
                    </Button>
                  </Popover.Target>
                  <Popover.Dropdown>
                    <Stack gap="xs">
                      <Text size="sm">{sourceHelp}</Text>
                      {!readiness.unavailable && !failedIds.length && <Text size="sm">Use Check and update in the Cell Database to retry the affected sources.</Text>}
                      <Text size="sm" c="dimmed">You can save settings. Export resumes when the data is ready.</Text>
                      {readiness.unavailable
                        ? <Button size="compact-sm" variant="light" onClick={readiness.retry}>Reload library details</Button>
                        : failedIds.length > 0 && <Button size="compact-sm" variant="light" loading={checkSelected.isPending}
                            onClick={() => checkSelected.mutate(failedIds)}>Check and update</Button>}
                    </Stack>
                  </Popover.Dropdown>
                </Popover>
              ) : (
                <Badge role="status" variant="light" leftSection={<Loader size={11} />}>
                  {readiness.revision ? "Updating \u00b7 Previous results" : "Updating"}
                </Badge>
              )
            )}
            <Badge
              variant="light"
              color={saveStatus === "error" ? "red" : saveStatus === "saving" || dirty ? "yellow" : "teal"}
            >
              {saveStatus === "error" ? "Not saved" : saveStatus === "saving" ? "Saving" : dirty ? "Unsaved" : "Saved"}
            </Badge>
            <Tooltip label="Duplicate and keep this record intact">
              <Button variant="default" leftSection={<IconCopy size={16} />} disabled={publicationBlocked} onClick={() => duplicate.mutate()}>
                Duplicate
              </Button>
            </Tooltip>
            <PortableReportFlow
              analysisId={aid}
              title={title}
              spec={spec}
              analysis={analysis.data}
              availableCells={cellsQuery.data}
              availableGroups={groupsQuery.data}
              sourceCompatibilityPending={publicationBlocked || activeProtocolPolicy.pending}
              normalizeSpec={normalizeSpec}
              persistSpec={buildPersistPayload}
              persistAnalysis={(stableSpec, specTitle) => persistAnalysisSpec(stableSpec, specTitle)}
            />
            <Tooltip label="Delete analysis" withArrow>
              <ActionIcon
                aria-label="Delete analysis"
                className="cx-delete-analysis"
                variant="light"
                color="red"
                onClick={() =>
                  modals.openConfirmModal({
                    title: "Delete this analysis?",
                    children: <Text size="sm">The recipe and provenance are removed. Data is untouched.</Text>,
                    labels: { confirm: "Delete", cancel: "Cancel" },
                    confirmProps: { color: "red" },
                    onConfirm: () => remove.mutate(),
                  })
                }
              >
                <IconTrash size={16} />
              </ActionIcon>
            </Tooltip>
          </Group>
        </Group>
      </AnalysisTabHeader>

      <BadgeBar badges={visibleBadges.filter(b => b.kind !== "sample_unavailable")} />
      {omitted.length > 0 && (
        <Alert color="orange" title="Some samples are missing from this view">
          <Stack gap={4}>
            {omitted.map(b => (
              <Group gap="xs" key={b.entry_kind + "/" + b.entry_ref_id}>
                <Text size="sm"><b>{b.cell_name}</b> · {b.detail}</Text>
                <Button size="compact-xs" variant="light" color="red" onClick={() => {
                  const index = spec.selection.entries.findIndex(e => e.kind === b.entry_kind && e.ref_id === b.entry_ref_id);
                  if (index >= 0) removeAnalysisEntry(index);
                }}>Remove from analysis</Button>
              </Group>
            ))}
            <Group gap="xs">
              <Text size="sm">Export is paused until all selected samples are available.</Text>
              {unavailableIds.length > 0 && <Button size="compact-xs" variant="light" loading={checkSelected.isPending}
                onClick={() => checkSelected.mutate(unavailableIds)}>Check and update</Button>}
            </Group>
          </Stack>
        </Alert>
      )}
      {hasMetadataOnlySources && (
        <Alert color="orange" title="Analysis unavailable for metadata-only sources">
          One or more selected BioLogic sources has readable metadata but no independently verified canonical cycling rows. Cache-backed plots and recompute remain disabled until a verified cycle identity is available.
        </Alert>
      )}

      <Tabs value={activeTab} keepMounted={false} pos="relative">

        <RetainedAnalysisPanel {...retainedPanelProps("cycles")}>
          <Group align="start" wrap="nowrap">
            {familySidebar("cycles")}
            <Stack style={{ flex: 1, minWidth: 0 }}>
              {plotSurfaceFor(
                "cycles",
                <RetainedCyclesPlotCard
                  sourceRevision={readiness.revision}
                  analysisId={aid}
                  analysisTitle={title}
                  plotName={familyPlotName("cycles")}
                  plotKey={familyPlotKey("cycles")}
                  subtitle={preparingFamily("cycles") ? plotSubtitle("cycles", undefined, familySpec("cycles")) : displaySubtitle}
                  spec={familySpec("cycles")}
                  update={familyUpdate("cycles")}
                  edited={activePlotDirty && activePlot?.tab === "cycles"}
                  {...newPlotHeaderProps}
                />,
              )}
              {activeTab === "cycles" ? savedPlotsPanelFor("cycles") : null}
            </Stack>
          </Group>
        </RetainedAnalysisPanel>

        <RetainedAnalysisPanel {...retainedPanelProps("steps")}>
          <Group align="start" wrap="nowrap">
            {familySidebar("steps")}
            <Stack style={{ flex: 1, minWidth: 0 }}>
              {plotSurfaceFor(
                "steps",
                <StepsPlotCard
                  analysisId={aid}
                  analysisTitle={title}
                  plotName={familyPlotName("steps")}
                  plotKey={familyPlotKey("steps")}
                  spec={familySpec("steps")}
                  cells={currentAnalysis.selection_cells}
                  update={familyUpdate("steps")}
                  edited={activePlotDirty && activePlot?.tab === "steps"}
                  {...newPlotHeaderProps}
                />,
              )}
              {activeTab === "steps" ? savedPlotsPanelFor("steps") : null}
            </Stack>
          </Group>
        </RetainedAnalysisPanel>

        <RetainedAnalysisPanel {...retainedPanelProps("dcir")}>
          <Group align="start" wrap="nowrap">
            {familySidebar("dcir")}
            <Stack style={{ flex: 1, minWidth: 0 }}>
              {plotSurfaceFor(
                "dcir",
                <DcirPlotCard
                  analysisId={aid}
                  analysisTitle={title}
                  plotName={familyPlotName("dcir")}
                  plotKey={familyPlotKey("dcir")}
                  spec={familySpec("dcir")}
                  update={familyUpdate("dcir")}
                  edited={activePlotDirty && activePlot?.tab === "dcir"}
                  {...newPlotHeaderProps}
                />,
              )}
              {activeTab === "dcir" ? savedPlotsPanelFor("dcir") : null}
            </Stack>
          </Group>
        </RetainedAnalysisPanel>

        <RetainedAnalysisPanel {...retainedPanelProps("chargeability")}>
          <Group align="start" wrap="nowrap">
            {familySidebar("chargeability")}
            <Stack style={{ flex: 1, minWidth: 0 }}>
              {plotSurfaceFor(
                "chargeability",
                <ChargeabilityPlotCard
                  analysisId={aid}
                  analysisTitle={title}
                  plotName={familyPlotName("chargeability")}
                  plotKey={familyPlotKey("chargeability")}
                  spec={familySpec("chargeability")}
                  update={familyUpdate("chargeability")}
                  onReadyChange={setChargeabilityReady}
                  edited={activePlotDirty && activePlot?.tab === "chargeability"}
                  {...newPlotHeaderProps}
                />,
              )}
              {activeTab === "chargeability" ? savedPlotsPanelFor("chargeability") : null}
            </Stack>
          </Group>
        </RetainedAnalysisPanel>

        <RetainedAnalysisPanel {...retainedPanelProps("recap")}>
          <Group align="start" wrap="nowrap">
            {familySidebar("recap")}
            <Stack style={{ flex: 1, minWidth: 0 }}>
              {plotSurfaceFor(
                "recap",
                <Paper p="sm" withBorder style={{ minHeight: 590 }}>
                  <PlotHeader
                    plotName={familyPlotName("recap")}
                    subtitle="Recap table"
                    edited={activePlotDirty && activePlot?.tab === "recap"}
                    {...newPlotHeaderProps}
                  />
                  <Divider mb="sm" />
                  {compute.isError ? <Alert color="red">Could not load the selected samples.
                    <Button ml="sm" size="compact-xs" variant="light" onClick={() => void compute.refetch()}>Retry</Button>
                  </Alert> : displayResult?.cell_series.length || !hasSamples ? <MetricsTable result={displayResult} />
                    : <Center h={500}>{compute.isFetching ? <Loader size="sm" /> : null}</Center>}
                </Paper>,
              )}
              {activeTab === "recap" ? savedPlotsPanelFor("recap") : null}
            </Stack>
          </Group>
        </RetainedAnalysisPanel>

        <RetainedAnalysisPanel {...retainedPanelProps("time_capacity")}>
          <Group align="start" wrap="nowrap">
            {familySidebar("time_capacity")}
            <Stack style={{ flex: 1, minWidth: 0 }}>
              {plotSurfaceFor(
                "time_capacity",
                <TimeCapacityPlotCard
                  analysisId={aid}
                  analysisTitle={title}
                  plotName={familyPlotName("time_capacity")}
                  plotKey={familyPlotKey("time_capacity")}
                  subtitle={plotSubtitle("time_capacity", undefined, familySpec("time_capacity"))}
                  spec={familySpec("time_capacity")}
                  update={familyUpdate("time_capacity")}
                  maxAvailableCycle={maxAvailableTimeCapacityCycle}
                  sourceRevision={readiness.revision}
                  selectedCellCycles={selectedTimeCapacityCells}
                  isVirginNavigation={
                    !preparingFamily("time_capacity") && timeCapacityVirginNavigation && activeSavedPlotId === null
                  }
                  navigationResetKey={`${aid}:${timeCapacityNavigationSession}:${familyPlotKey("time_capacity")}`}
                  active={activeTab === "time_capacity"}
                  onReadyChange={handleTimeCapacityReady}
                  onVoltageChannelsChange={setTimeCapacityVoltageChannels}
                  onLimitChange={setTimeDisplayLimit}
                  edited={activePlotDirty && activePlot?.tab === "time_capacity"}
                  {...newPlotHeaderProps}
                />,
              )}
              {activeTab === "time_capacity" ? savedPlotsPanelFor("time_capacity") : null}
            </Stack>
          </Group>
        </RetainedAnalysisPanel>

        <RetainedAnalysisPanel {...retainedPanelProps("crate")}>
          <Group align="start" wrap="nowrap">
            {familySidebar("crate")}
            <Stack style={{ flex: 1, minWidth: 0 }}>
              {plotSurfaceFor(
                "crate",
                <RateCapabilityPlotCard
                  analysisId={aid}
                  analysisTitle={title}
                  plotName={familyPlotName("crate")}
                  plotKey={familyPlotKey("crate")}
                  spec={familySpec("crate")}
                  update={familyUpdate("crate")}
                  recognitionEnabled={preparingFamily("crate") || rateCapabilityRecognitionEnabled}
                  onReadyChange={setRateCapabilityReady}
                  edited={activePlotDirty && activePlot?.tab === "crate"}
                  {...newPlotHeaderProps}
                />,
              )}
              {activeTab === "crate" ? savedPlotsPanelFor("crate") : null}
            </Stack>
          </Group>
        </RetainedAnalysisPanel>

        <RetainedAnalysisPanel {...retainedPanelProps("settings")}>
          <Stack gap="sm">
            <AnalysisSettingsPanel
              title={title}
              setTitle={setTitle}
              setDirty={setDirty}
              analysis={currentAnalysis}
              folderOptions={folderOptions}
              setFiling={setFiling}
            />
            {displayResult && (() => {
              const savedParserVersion = currentAnalysis.provenance?.parser_version;
              const mixedSources =
                savedParserVersion === "mixed"
                  ? parserSourceBreakdown(currentAnalysis.provenance?.sources)
                  : [];
              return (
              <Paper p="sm" withBorder>
                <Group justify="space-between">
                  <div>
                    <Text size="xs" fw={700} c="dimmed" tt="uppercase">
                      Provenance
                    </Text>
                    <Text size="xs" c="dimmed">
                      {currentAnalysis.provenance ? (
                        <>
                          {`Last saved: ${new Date(currentAnalysis.provenance.computed_at).toLocaleString()} - parser `}
                          {mixedSources.length > 0 ? (
                            <Tooltip
                              multiline
                              w={260}
                              label={
                                <Stack gap={2}>
                                  {mixedSources.map((entry) => (
                                    <Text key={`${entry.position}-${entry.parserVersion}`} size="xs">
                                      {`#${entry.position} ${entry.filename ?? "source"}: ${entry.parserVersion}`}
                                    </Text>
                                  ))}
                                </Stack>
                              }
                            >
                              <Text component="span" td="underline" style={{ cursor: "help" }}>
                                mixed
                              </Text>
                            </Tooltip>
                          ) : (
                            savedParserVersion
                          )}
                          {` - calc ${currentAnalysis.provenance.calc_version} - ${currentAnalysis.provenance.sources.length} cell(s)`}
                        </>
                      ) : (
                        "Never saved. Save to pin versions and file hashes."
                      )}
                    </Text>
                    <Text size="xs" c="dimmed">
                      Rendering at parser {displayResult.parser_version} / calc {displayResult.calc_version}
                      {displayResult.parser_version !== displayResult.current_parser_version ||
                      displayResult.calc_version !== displayResult.current_calc_version
                        ? ` - current is ${displayResult.current_parser_version} / ${displayResult.current_calc_version}`
                        : " (current)"}
                    </Text>
                  </div>
                  <Tooltip label={hasMetadataOnlySources ? "Recompute is unavailable for metadata-only sources" : "Render with current parser/calc versions and pin new provenance"}>
                    <Button
                      size="xs"
                      variant="default"
                      leftSection={<IconRefresh size={14} />}
                      loading={recompute.isPending}
                      disabled={readiness.waiting || hasMetadataOnlySources}
                      onClick={() => recompute.mutate()}
                    >
                      Recompute
                    </Button>
                  </Tooltip>
                </Group>
              </Paper>
              );
            })()}
          </Stack>
        </RetainedAnalysisPanel>
      </Tabs>

      {isPlotTab && (
        <AddEntriesModal
          opened={addOpen}
          onClose={() => setAddOpen(false)}
          existing={spec.selection.entries}
          currentFolderId={currentAnalysis.folder?.id ?? null}
          analysisId={currentAnalysis.id}
          analysisSpec={spec}
          onAdd={(entries) => {
            update((s) => {
              for (const entry of entries) {
                if (!s.selection.entries.some((e) => e.kind === entry.kind && e.ref_id === entry.ref_id)) {
                  s.selection.entries.push(entry);
                }
              }
            });
          }}
        />
      )}

      <Modal opened={saveDraft !== null} onClose={() => setSaveDraft(null)} title="Save as new plot">
        <Stack>
          {saveDraft && <SelectInitialTitleInput
            label="Title"
            value={saveDraft?.name ?? ""}
            onChange={(event) => {
              const name = event.currentTarget.value;
              setSaveDraft((draft) => (draft ? { ...draft, name } : draft));
            }}
            onKeyDown={(event) => {
              if (event.key === "Enter") commitSavedPlot();
            }}
          />}
          <Text size="sm" c="dimmed">
            {plotSubtitle(activeTab, displayResult, spec)}
          </Text>
          <Textarea
            label="Description"
            minRows={3}
            value={saveDraft?.description ?? ""}
            onChange={(event) => {
              const description = event.currentTarget.value;
              setSaveDraft((draft) =>
                draft ? { ...draft, description } : draft
              );
            }}
          />
          <Group justify="flex-end">
            <Button variant="default" onClick={() => setSaveDraft(null)}>
              Cancel
            </Button>
            <Button disabled={activeTab === "time_capacity" && !timeCapacityReady} onClick={commitSavedPlot}>Save</Button>
          </Group>
        </Stack>
      </Modal>

      <Modal
        opened={quantityRenamePrompt !== null}
        onClose={() => setQuantityRenamePrompt(null)}
        title="Quantity changed"
      >
        <Stack gap="md">
          <Text size="sm">
            You changed the quantity shown on this plot. Update the plot name to match the new
            quantity?
          </Text>
          {quantityRenamePrompt && <SelectInitialTitleInput
            label="Plot name"
            value={quantityRenamePrompt?.name ?? ""}
            onChange={(event) => {
              const name = event.currentTarget.value;
              setQuantityRenamePrompt((prompt) =>
                prompt ? { ...prompt, name } : prompt
              );
            }}
            onKeyDown={(event) => {
              if (event.key === "Enter" && quantityRenamePrompt?.name.trim()) {
                confirmQuantityRenameUpdate();
              }
            }}
          />}
          {quantityRenamePrompt &&
          quantityRenamePrompt.suggestedName.trim() &&
          quantityRenamePrompt.suggestedName !== quantityRenamePrompt.name ? (
            <Stack gap={6}>
              <Text size="xs" c="dimmed">
                Suggested name — click to use, then edit if you like
              </Text>
              <Button
                variant="light"
                justify="flex-start"
                onClick={() =>
                  setQuantityRenamePrompt((prompt) =>
                    prompt ? { ...prompt, name: prompt.suggestedName } : prompt
                  )
                }
              >
                {quantityRenamePrompt.suggestedName}
              </Button>
            </Stack>
          ) : null}
          <Group justify="flex-end">
            <Button variant="default" onClick={() => setQuantityRenamePrompt(null)}>
              Cancel
            </Button>
            <Button
              disabled={!quantityRenamePrompt?.name.trim()}
              onClick={confirmQuantityRenameUpdate}
            >
              Update plot
            </Button>
          </Group>
        </Stack>
      </Modal>

      <Modal
        opened={leavePrompt !== null}
        onClose={() => setLeavePrompt(null)}
        size={640}
        title={
          leavePrompt?.stage === "details"
            ? leavePrompt.mode === "copy"
              ? "Save as a copy"
              : "Save as new plot"
            : leavePrompt?.mode === "update"
              ? "Unsaved edits"
              : "Unsaved plot"
        }
        closeOnClickOutside={!leaveSaving}
        closeOnEscape={!leaveSaving}
      >
        <Stack>
          {leavePrompt?.stage === "confirm" ? (
            <>
              <Text size="sm" c="dimmed">
                {leavePrompt.mode === "update"
                  ? "This saved plot has edits that are not written back yet."
                  : "This draft is temporary. Save it now, or it will be discarded."}
              </Text>
              {leavePrompt.mode === "update" && activePlot ? (
                <Text size="sm" fw={700}>
                  {activePlot.name}
                </Text>
              ) : null}
            </>
          ) : leavePrompt ? (
            <>
              <SelectInitialTitleInput
                label="Title"
                value={leavePrompt?.name ?? ""}
                onChange={(event) => {
                  const name = event.currentTarget.value;
                  setLeavePrompt((prompt) =>
                    prompt ? { ...prompt, name } : prompt
                  );
                }}
                onKeyDown={(event) => {
                  if (event.key === "Enter" && leavePrompt?.name.trim()) savePlotAndLeave();
                }}
              />
              <Text size="sm" c="dimmed">
                {plotSubtitle(activeTab, displayResult, spec)}
              </Text>
              <Textarea
                label="Description"
                minRows={3}
                value={leavePrompt?.description ?? ""}
                onChange={(event) => {
                  const description = event.currentTarget.value;
                  setLeavePrompt((prompt) =>
                    prompt
                      ? { ...prompt, description }
                      : prompt
                  );
                }}
              />
            </>
          ) : null}
          <Group justify="space-between" wrap="nowrap" gap="sm" preventGrowOverflow={false}>
            <Button
              variant="subtle"
              color="red"
              disabled={leaveSaving}
              loading={leaveSaving}
              style={{ flexShrink: 0 }}
              onClick={discardLeaveChanges}
            >
              {leavePrompt?.mode === "update" ? "Discard changes" : "Discard"}
            </Button>
            <Group gap="xs" wrap="nowrap" style={{ flexShrink: 0 }}>
              {leavePrompt?.stage === "confirm" && leavePrompt.mode === "new" ? (
                <Button
                  loading={leaveSaving}
                  onClick={() =>
                    setLeavePrompt((prompt) =>
                      prompt ? { ...prompt, stage: "details", mode: "new" } : prompt
                    )
                  }
                >
                  Save as new plot
                </Button>
              ) : null}
              {leavePrompt?.stage === "confirm" && leavePrompt.mode === "update" ? (
                <>
                  <Button
                    variant="light"
                    disabled={leaveSaving}
                    onClick={() =>
                      setLeavePrompt((prompt) =>
                        prompt
                          ? {
                              ...prompt,
                              mode: "copy",
                              stage: "details",
                              name: `${activePlot?.name ?? "Plot"} (copy)`,
                              description: activePlot?.description ?? "",
                            }
                          : prompt
                      )
                    }
                  >
                    Save as a copy…
                  </Button>
                  <Button loading={leaveSaving} onClick={savePlotAndLeave}>
                    Save changes
                  </Button>
                </>
              ) : null}
              {leavePrompt?.stage === "details" ? (
                <Button
                  loading={leaveSaving}
                  disabled={!leavePrompt.name.trim()}
                  onClick={savePlotAndLeave}
                >
                  Save and leave
                </Button>
              ) : null}
            </Group>
          </Group>
        </Stack>
      </Modal>
    </Stack>
    </SampleStyleProvider>
  );
}

export const AnalysisEditor = memo(AnalysisEditorView);
