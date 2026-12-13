import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

import type { AnalysisSpec } from "../src/api.ts";
import { timeCapacityTraceIsHidden } from "../src/features/analyses/editor/families/time-capacity/timeCapacityVisibility.ts";
import {
  timeCapacityCompatibilitySignature,
  timeCapacityDataExportSpec,
  timeCapacityDataSignature,
  timeCapacityPlotExportReady,
  timeCapacityPlaceholderCompatible,
  timeCapacityPlaceholderData,
  timeCapacityRetainedPanResult,
  timeCapacityScientificRequestSpec,
  timeCapacityUsesContinuousTime,
  negativeTimeOriginCycle,
  timeCapacityEffectiveConfig,
  timeCapacityWithDisplayChoice,
  timeCapacityDisplayChoice,
  type TimeCapacityQueryConfig,
} from "../src/features/analyses/editor/policies/timeCapacityQueryPolicy.ts";

type CompatibilitySpec = Pick<
  AnalysisSpec,
  "selection" | "protocol_segments" | "computation" | "presentation"
>;

test("Shades keeps the displayed axes and fetches only when scientific inputs change", () => {
  const spec = makeSpec(), cfg = makeConfig();
  const signature = () => timeCapacityDataSignature(spec, cfg, 900);
  const compatibility = () => timeCapacityCompatibilitySignature(spec, cfg, 900);
  const initial = signature(), axes = compatibility();
  const style = spec.presentation.plot_style = { series_overrides: {
    c7: { shades: { enabled: true, quantity: "estimated_soc_pct" } },
  } } as NonNullable<AnalysisSpec["presentation"]["plot_style"]>;
  const shaded = signature();
  assert.notEqual(shaded, initial);
  assert.equal(compatibility(), axes);
  style.shade_scales = {};
  style.series_overrides!.c7.opacity = 0.25;
  assert.equal(signature(), shaded);
  cfg.balance = { references: { 7: { start_soc_pct: 0, capacity_mah: 10 } } };
  assert.notEqual(signature(), shaded);
  style.series_overrides!.c7.shades!.quantity = "half_cycle_mah";
  const half = signature();
  cfg.balance.references![7].capacity_mah = 20;
  assert.equal(signature(), half);
});

function makeSpec(): CompatibilitySpec {
  return {
    selection: {
      entries: [{ kind: "cell", ref_id: 7 }],
      exclusions: [],
      hidden_replicate_group_ids: [],
    },
    protocol_segments: [
      {
        id: "rpt",
        name: "RPT",
        targets: [{ protocol_signature: "protocol-a", step_indices: [1, 2] }],
      },
    ],
    computation: {
      cycle_range: { start: 1, end: 3 },
      exclude_check_cycles_every_n: 0,
      retention_reference: { mode: "max_first_n", n: 5, cycle: null },
      formation_cycles: 3,
      polarization: { method: "mean", direction: "charge_minus_discharge" },
      protocol_filter: { excluded_segment_ids: [], only_segment_ids: [] },
    },
    presentation: {
      quantity: "discharge_capacity",
      ce_overlay: true,
      show_individual_cells: true,
      legend: true,
      hidden_protocol_segment_ids: [],
    },
  };
}

function makeConfig(): TimeCapacityQueryConfig {
  return {
    x_axis: "time",
    time_unit: "min",
    display_mode: "consecutive",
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
  };
}

test("negative measurement times explain the plotted cycle origin only in cycle-aligned time", () => {
  const base = makeConfig();
  assert.equal(negativeTimeOriginCycle(base, -1.27), 1);
  assert.equal(negativeTimeOriginCycle({ ...base, cycle_start: 5 }, -1), 5);
  assert.equal(negativeTimeOriginCycle({ ...base, cycles: [8, 3] }, -1), 3);
  for (const minimum of [0, 1, undefined]) assert.equal(negativeTimeOriginCycle(base, minimum), null);
  assert.equal(negativeTimeOriginCycle({ ...base, time_reference: "test_start" }, -1), null);
  assert.equal(negativeTimeOriginCycle({ ...base, x_axis: "capacity_mah" }, -1), null);
  assert.equal(negativeTimeOriginCycle({ ...base, display_mode: "overlap_mirror" }, -1), null);
  assert.equal(negativeTimeOriginCycle({ ...base, view: "dqdv" }, -1), null);
});

function signature(
  spec: CompatibilitySpec = makeSpec(),
  config: TimeCapacityQueryConfig = makeConfig(),
  viewportWidth = 1200,
): string {
  return timeCapacityCompatibilitySignature(spec, config, viewportWidth);
}

test("range and density changes are compatible placeholder identities", () => {
  const range = makeConfig();
  const widerRange = { ...range, cycle_end: 20 };
  const explicitCycles = { ...range, cycle_start: null, cycle_end: null, cycles: [1, 20] };
  const denser = { ...range, max_points_per_cell: 8000 };

  assert.equal(signature(makeSpec(), range), signature(makeSpec(), widerRange));
  assert.equal(signature(makeSpec(), range), signature(makeSpec(), explicitCycles));
  assert.equal(signature(makeSpec(), range), signature(makeSpec(), denser));
  assert.equal(signature(makeSpec(), range, 1200), signature(makeSpec(), range, 6000));
});

test("analysis-sample visibility does not change Time/Capacity scientific identities", () => {
  const visible = makeSpec();
  const hidden = makeSpec();
  hidden.selection.exclusions = [{ cell_id: 7, reason: null }];
  hidden.selection.hidden_replicate_group_ids = [42];

  assert.equal(signature(visible), signature(hidden));
  assert.equal(
    timeCapacityDataSignature(visible, makeConfig(), 1200),
    timeCapacityDataSignature(hidden, makeConfig(), 1200),
  );
});

test("analysis sample membership still changes the Time/Capacity data identity", () => {
  const selected = makeSpec();
  const changedSelection = makeSpec();
  changedSelection.selection.entries = [{ kind: "cell", ref_id: 8 }];

  assert.notEqual(
    timeCapacityDataSignature(selected, makeConfig(), 1200),
    timeCapacityDataSignature(changedSelection, makeConfig(), 1200),
  );
});

test("scientific request specs neutralize only display visibility without mutating the live spec", () => {
  const live = makeSpec();
  live.selection.exclusions = [{ cell_id: 7, reason: null }];
  live.selection.hidden_replicate_group_ids = [42];
  const before = structuredClone(live);

  const scientific = timeCapacityScientificRequestSpec(live);

  assert.deepEqual(scientific.selection.entries, live.selection.entries);
  assert.deepEqual(scientific.selection.exclusions, []);
  assert.deepEqual(scientific.selection.hidden_replicate_group_ids, []);
  assert.deepEqual(scientific.computation, live.computation);
  assert.deepEqual(scientific.presentation, live.presentation);
  assert.notStrictEqual(scientific.selection, live.selection);
  assert.deepEqual(live, before);
});

test("Time/Capacity data export scopes preserve full resolution settings and live visibility", () => {
  const live = makeSpec() as AnalysisSpec;
  live.selection.exclusions = [{ cell_id: 7, reason: null }];
  live.selection.hidden_replicate_group_ids = [42];
  live.computation.time_capacity = makeConfig();
  const before = structuredClone(live);

  const fullSeries = timeCapacityDataExportSpec(live, makeConfig(), "full_series");
  const plotRange = timeCapacityDataExportSpec(live, makeConfig(), "plot_range");

  assert.deepEqual(fullSeries.computation.time_capacity?.cycles, []);
  assert.equal(fullSeries.computation.time_capacity?.cycle_start, null);
  assert.equal(fullSeries.computation.time_capacity?.cycle_end, null);
  assert.equal(fullSeries.computation.time_capacity?.max_points_per_cell, 4000);
  assert.deepEqual(fullSeries.selection.exclusions, live.selection.exclusions);
  assert.deepEqual(
    fullSeries.selection.hidden_replicate_group_ids,
    live.selection.hidden_replicate_group_ids,
  );
  assert.equal(plotRange.computation.time_capacity?.cycle_start, 1);
  assert.equal(plotRange.computation.time_capacity?.cycle_end, 3);
  assert.deepEqual(live, before);
});

test("live Analysis-sample visibility filters an already returned Time/Capacity trace", () => {
  const visible = makeSpec() as AnalysisSpec;
  const hidden = structuredClone(visible);
  hidden.selection.exclusions = [{ cell_id: 7, reason: null }];

  const trace = { cell_id: 7, group_id: null, excluded: false };
  assert.equal(timeCapacityTraceIsHidden(trace, visible), false);
  assert.equal(timeCapacityTraceIsHidden(trace, hidden), true);
  assert.equal(signature(visible), signature(hidden));
});

test("interactive Plot visibility uses style restyle instead of a calc replot", () => {
  const plotSource = readFileSync(
    new URL("../src/components/Plot.tsx", import.meta.url),
    "utf8",
  );
  const restyleStart = plotSource.indexOf("await Plotly.restyle(");
  assert.ok(restyleStart >= 0);
  const restyleEnd = plotSource.indexOf("        } finally", restyleStart);
  assert.ok(restyleEnd > restyleStart);
  const restyleSource = plotSource.slice(restyleStart, restyleEnd);

  assert.match(restyleSource, /opacity: opacityValues/);
  assert.match(restyleSource, /showlegend: legendValues/);
  assert.doesNotMatch(restyleSource, /\bvisible\s*:/);
  assert.match(plotSource, /internalVisibilityUpdateDepthRef/);
  assert.match(plotSource, /figureUpdatePendingRef/);
});

test("selection and protocol visibility changes are incompatible", () => {
  const selected = makeSpec();
  const changedSelection = makeSpec();
  changedSelection.selection.entries = [{ kind: "cell", ref_id: 8 }];
  const changedFilter = makeSpec();
  changedFilter.computation.protocol_filter = {
    excluded_segment_ids: ["rpt"],
    only_segment_ids: [],
  };
  const changedHidden = makeSpec();
  changedHidden.presentation.hidden_protocol_segment_ids = ["rpt"];

  assert.notEqual(signature(selected), signature(changedSelection));
  assert.notEqual(signature(selected), signature(changedFilter));
  assert.notEqual(signature(selected), signature(changedHidden));
});

test("coordinate, mode, normalization, voltage, and derivative changes are incompatible", () => {
  const changes: Array<(config: TimeCapacityQueryConfig) => TimeCapacityQueryConfig> = [
    (config) => ({ ...config, x_axis: "capacity_mah" }),
    (config) => ({ ...config, time_unit: "h" }),
    (config) => ({ ...config, display_mode: "overlap_mirror" }),
    (config) => ({ ...config, electrode_area_cm2: 2.5 }),
    (config) => ({ ...config, voltage_channel: "working_potential" }),
    (config) => ({ ...config, view: "dqdv" }),
    (config) => ({ ...config, derivative_phase: "discharge" }),
    (config) => ({ ...config, derivative_specific: true }),
    (config) => ({ ...config, derivative_absolute_discharge: false }),
    (config) => ({ ...config, smoothing_window: 11 }),
  ];

  for (const change of changes) {
    assert.notEqual(signature(), signature(makeSpec(), change(makeConfig())));
  }
});

test("placeholder data is retained only for the same compatibility identity", () => {
  const compatible = signature();
  const incompatible = signature(makeSpec(), { ...makeConfig(), x_axis: "capacity_mah" });
  const previous = { cell_traces: [{ cycle: [1, 2] }] };

  assert.equal(timeCapacityPlaceholderCompatible(compatible, compatible), true);
  assert.equal(timeCapacityPlaceholderCompatible(compatible, incompatible), false);
  assert.deepEqual(
    timeCapacityPlaceholderData(
      previous,
      ["time-capacity", 7, compatible, "old-range"],
      7,
      compatible,
    ),
    previous,
  );
  assert.equal(
    timeCapacityPlaceholderData(
      previous,
      ["time-capacity", 7, incompatible, "old-axis"],
      7,
      compatible,
    ),
    undefined,
  );
  assert.equal(
    timeCapacityPlaceholderData(
      previous,
      ["time-capacity", 8, compatible, "other-analysis"],
      7,
      compatible,
    ),
    undefined,
  );
});

test("plot export remains available for a displayed range during query replacement", () => {
  assert.equal(timeCapacityPlotExportReady(false, true, false, true), true);
  assert.equal(timeCapacityPlotExportReady(true, true, false, true), false);
  assert.equal(timeCapacityPlotExportReady(false, false, false, true), false);
  assert.equal(timeCapacityPlotExportReady(false, true, true, true), false);
  assert.equal(timeCapacityPlotExportReady(false, true, false, false), false);
});

test("an active pan retains the last valid result when a refill has no data", () => {
  const previous = { cell_traces: [{ cycle: [1, 2, 3] }] };
  const current = { cell_traces: [{ cycle: [4, 5, 6] }] };
  assert.equal(timeCapacityRetainedPanResult(undefined, previous, true), previous);
  assert.equal(timeCapacityRetainedPanResult(undefined, previous, false), undefined);
  assert.equal(timeCapacityRetainedPanResult(current, previous, true), current);
});

test("live and saved-preview Time/Capacity queries forward React Query cancellation", () => {
  const liveSource = readFileSync(
    new URL("../src/features/analyses/editor/families/time-capacity/TimeCapacityPlotCard.tsx", import.meta.url),
    "utf8",
  );
  const navigationSource = readFileSync(
    new URL("../src/features/analyses/editor/families/time-capacity/TimeCapacityCycleNavigation.tsx", import.meta.url),
    "utf8",
  );
  const savedPreviewSource = readFileSync(
    new URL("../src/features/analyses/editor/artifacts/SavedPlotPreviews.tsx", import.meta.url),
    "utf8",
  );
  const headerSource = readFileSync(
    new URL("../src/features/analyses/editor/plotting/PlotHeader.tsx", import.meta.url),
    "utf8",
  );
  const editorSource = readFileSync(
    new URL("../src/features/analyses/editor/AnalysisEditor.tsx", import.meta.url),
    "utf8",
  );

  assert.match(liveSource, /queryFn: async \(\{ signal \}\) =>/);
  // Spec 122 adds only the optional default-window field after `compact`.
  assert.match(liveSource, /compact: true,\s*\n(?:\s*\.\.\.\(defaultWindow \? \{ default_window: defaultWindow \} : \{\}\),\s*\n)?\s*\}, \{ signal \}\);/);
  assert.match(liveSource, /timeCapacityPlotExportReady/);
  assert.match(liveSource, /timeCapacityScientificRequestSpec/);
  // Spec 133 B: the shared toolbar hook memoizes the config, so it stays stable across renders.
  assert.match(liveSource, /const plotConfig = usePlotToolbarConfig\(/);
  assert.match(liveSource, /const figure = \{ data: traces, layout, config: plotConfig,/);
  assert.match(liveSource, /<Plot\s+(?:entrance\s+)?\{\.\.\.\(heldFigure \?\? figure\)\}/);
  assert.match(liveSource, /voltageChannelAvailabilitySignature\(scientificRequestSpec,/);
  const queryStart = liveSource.indexOf("const timeResult = useQuery");
  assert.ok(queryStart >= 0);
  assert.match(liveSource.slice(queryStart), /spec: scientificRequestSpec,/);
  assert.match(liveSource, /canPlotExport=\{canPublish && plotExportReady && !dataExporting\}/);
  assert.match(liveSource, /panActive \|\| resultIsRetainedPanFallback/);
  assert.match(
    liveSource,
    /timeResult\.isPlaceholderData \|\| resultIsCompatibleFallback \|\| resultIsRetainedPanFallback/,
  );
  assert.match(liveSource, /const token = transientPreviewRequest \? null : newComputeToken\(\)/);
  assert.match(liveSource, /panBufferRequestActive \|\| previewResolution !== null/);
  assert.match(liveSource, /setCyclePreviewRange\(\(current\) => current \?\? range\)/);
  assert.match(liveSource, /buildTimeCapacityCycleXIndex\(panningEnabled \? plotResult\?\.cell_traces : undefined\)/);
  assert.match(liveSource, /timeCapacityTracesForResult\(plotResult, scientificRenderSpec, false, true, false\)/);
  assert.match(liveSource, /const fullTraces = timeCapacityTracesForResult\(fullResult, exportSpec, false, false, true, true\)/);
  assert.match(liveSource, /onReadyChange\?\.\(readyForParent, timeResult\.isError\)/);
  assert.match(liveSource, /allowPrevious=\{canPublish && !heldFigure && !panActive && !transientPreviewRequest/);
  assert.match(liveSource, /panSettlingWindowRef\.current = \{ \.\.\.range \}/);
  assert.match(liveSource, /interpolatedXRangeForCycleIndex\(/);
  assert.match(liveSource, /queryClient\.prefetchQuery\(/);
  assert.match(liveSource, /absolute_time_origin_cycle: panRequest.window.start/);
  assert.match(liveSource, /const panRelayoutInFlightRef = useRef\(false\)/);
  assert.match(liveSource, /if \(panPendingRef\.current\) queuePanFrameRef\.current\(\)/);
  assert.match(liveSource, /timeCapacityCommittedNavigationOnRange/);
  assert.match(liveSource, /state.pendingRange !== queuedRange/);
  assert.match(liveSource, /const queryResult = !queuedRange && !preparingWindow/);
  assert.match(liveSource, /const canPublish = !queuedRange && !previousRange && !transientPreviewRequest/);
  assert.match(liveSource, /timeCapacityCommittedNavigationOnRequestSettled/);
  assert.match(liveSource, /scheduleCommittedNavigationRange\(range\)/);
  assert.match(liveSource, /timeCapacitySpecWithCycleRange/);
  assert.match(liveSource, /if \(cyclePreviewRange === null && committedNavigationRange\)/);
  assert.match(liveSource, /timeCapacityPreviewOnMove\(/);
  assert.match(liveSource, /timeCapacityBufferOnMove\(/);
  assert.match(navigationSource, /const final = previewAtPointer\(\s*event\.clientX,/s);
  assert.doesNotMatch(navigationSource, /onPreview\(finalRange, final\.position\)/);
  assert.match(navigationSource, /const final = previewAtPointer\([\s\S]*onCommit\(finalRange\);/);
  assert.match(navigationSource, /onPointerDown=\{\(event\) => \{[\s\S]*onActivate\(event\.ctrlKey\)/);
  assert.match(navigationSource, /if \(event\.detail === 0\) onActivate\(event\.ctrlKey\)/);
  assert.match(navigationSource, /navigateTimeCapacityCycleRange\(\s*buttonRangeRef\.current,/s);
  assert.match(liveSource, /if \(!plotExportReady \|\| !plotDivRef\.current/);
  assert.match(liveSource, /new TimeCapacityRefinementLifecycle\(\)/);
  assert.match(
    liveSource,
    /useLayoutEffect\(\(\) => \{\s*if \(stackedModeChanged\) invalidateRefinement\(\);/s,
  );
  assert.match(liveSource, /timeCapacityRefinementDisplayIsCurrent\(/);
  assert.match(liveSource, /const refinementViewport =/);
  assert.match(liveSource, /next\.xaxis2 = \{ \.\.\.\(base\.xaxis2 \?\? \{\}\)/);
  assert.match(liveSource, /captureTimeCapacityRefinement\(plotDivRef\.current,/);
  assert.match(liveSource, /generation !== refinementLifecycle\.generation/);
  assert.match(liveSource, /timeCapacityRefinementCanSchedule\(active, scientificRenderSpec\)/);
  assert.match(liveSource, /refinementLifecycle\.acceptResponse\(/);
  assert.match(headerSource, /const plotExportEnabled = canPlotExport \?\? canExport/);
  assert.match(headerSource, /getExportPreview && plotExportEnabled/);
  assert.match(headerSource, /disabled=\{!plotExportEnabled\}/);
  assert.match(savedPreviewSource, /queryFn: \(\{ signal \}\) =>/);
  assert.match(savedPreviewSource, /background: warmup,\s*\n\s*\}, \{ signal \}\),/);

  assert.doesNotMatch(editorSource, /autosave/i);
  const persistStart = editorSource.indexOf("const buildPersistPayload");
  const displayResultStart = editorSource.indexOf("const displayResult", persistStart);
  assert.ok(persistStart >= 0 && displayResultStart > persistStart);
  const persistenceSource = editorSource.slice(persistStart, displayResultStart);
  assert.match(persistenceSource, /const persistAnalysisSpec =/);
  assert.doesNotMatch(persistenceSource, /useEffect|setTimeout|signatureAtSchedule/);

  const updateStart = editorSource.indexOf("const applyUpdateActivePlot");
  const updateEnd = editorSource.indexOf("const updateActivePlot", updateStart);
  assert.ok(updateStart >= 0 && updateEnd > updateStart);
  const updateSource = editorSource.slice(updateStart, updateEnd);
  assert.match(updateSource, /setSpec\(next\)/);
  assert.match(updateSource, /persistAnalysisSpec\(persistSpec, persistTitle\)/);
  assert.match(updateSource, /afterUpdate\?\.\(next\)/);
  assert.match(editorSource, /afterUpdate: saved => openSavedPlotDirect\(plot, saved\)/);
  assert.match(editorSource, /afterUpdate: saved => applyTabWorkspace\(next, saved\)/);
  assert.match(editorSource, /dirty \? "Unsaved" : "Saved"/);
});


test("cycle-aligned windows carry their selected origin and exclude earlier coordinate semantics", () => {
  const spec = makeSpec();
  const config = makeConfig();
  const ordinary = JSON.parse(timeCapacityDataSignature(spec, config, 1200));
  assert.equal(ordinary.coordinateOriginCycle, 1);
  assert.equal(ordinary.timeCoordinateRevision, 3);
  assert.equal(timeCapacityDataSignature(spec, config, 1200), timeCapacityDataSignature(spec, config, 1200, 1));
  const later = { ...config, cycle_start: 10, cycle_end: 12 };
  assert.equal(JSON.parse(timeCapacityDataSignature(spec, later, 1200)).coordinateOriginCycle, 10);
  assert.notEqual(timeCapacityDataSignature(spec, config, 1200), timeCapacityDataSignature(spec, later, 1200));
  assert.equal(timeCapacityCompatibilitySignature(spec, config, 1200), timeCapacityCompatibilitySignature(spec, later, 1200));
  const overlap = JSON.parse(timeCapacityDataSignature(spec, { ...config, display_mode: "overlap_reset" }, 1200));
  assert.equal(overlap.coordinateOriginCycle, null);
});

test("Continuous ignores saved cycle limits for queries and plot-range exports, preserving the saved range", () => {
  const saved = { ...makeConfig(), cycle_start: 28, cycle_end: 54, cycles: [30] };
  const config = timeCapacityWithDisplayChoice(saved, "continuous_time");
  assert.equal(timeCapacityUsesContinuousTime(config), true);
  assert.equal(timeCapacityDisplayChoice(config), "continuous_time");
  assert.equal(config.cycle_start, 28);
  assert.deepEqual(config.cycles, [30]);
  const spec = { ...makeSpec(), computation: { ...makeSpec().computation, time_capacity: config } };
  const request = timeCapacityScientificRequestSpec(spec);
  assert.deepEqual(
    request.computation.time_capacity,
    timeCapacityEffectiveConfig({ ...config, voltage_channels: ["voltage"] }),
  );
  assert.equal(request.computation.time_capacity.cycle_start, null);
  assert.equal(request.computation.time_capacity.cycle_end, null);
  assert.deepEqual(request.computation.time_capacity.cycles, []);
  assert.deepEqual(spec.computation.time_capacity.cycles, [30]);
  assert.equal(timeCapacityDataSignature(spec, config, 1200),
    timeCapacityDataSignature(spec, { ...config, cycle_start: 1, cycle_end: 3, cycles: [] }, 1200));
  assert.equal(JSON.parse(timeCapacityDataSignature(spec, config, 1200)).coordinateOriginCycle, 1);
  const exported = timeCapacityDataExportSpec(spec as AnalysisSpec, config, "plot_range");
  assert.deepEqual(exported.computation.time_capacity?.cycles, []);
  assert.equal(exported.computation.time_capacity?.cycle_end, null);
  const restored = timeCapacityWithDisplayChoice(config, "consecutive");
  assert.equal(timeCapacityDisplayChoice(restored), "consecutive");
  assert.deepEqual(restored, { ...saved, time_reference: "selected_range" });
  assert.notEqual(timeCapacityCompatibilitySignature(spec, config, 1200), timeCapacityCompatibilitySignature(spec, restored, 1200));
  assert.equal(timeCapacityUsesContinuousTime({ ...config, view: "dqdv" }), false);
  assert.equal(timeCapacityUsesContinuousTime({ ...config, x_axis: "capacity_mah" }), false);
});

test("pairing changes the request and prevents reuse of a programmed-cycle placeholder", () => {
  const programmed = makeSpec();
  const config = makeConfig();
  const paired = { ...programmed, computation: { ...programmed.computation, cycle_pairing: "discharge_charge" as const } };
  assert.notEqual(timeCapacityDataSignature(paired, config, 1200), timeCapacityDataSignature(programmed, config, 1200));
  assert.notEqual(timeCapacityCompatibilitySignature(paired, config, 1200), timeCapacityCompatibilitySignature(programmed, config, 1200));
});
