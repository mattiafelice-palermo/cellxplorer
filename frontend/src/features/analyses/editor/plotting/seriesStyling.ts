/**
 * Per-series plot styling: descriptors, rule matching, and resolution.
 *
 * Appearance comes from three layers, resolved here and nowhere else so the
 * live plot, saved thumbnails and exported figures cannot disagree:
 *
 *   1. the tab's base `PlotStyle` (applies to every series)
 *   2. matching rules, in order, later winning
 *   3. the explicit per-series override
 *
 * An explicit override always beats a rule: a rule is a bulk convenience, and
 * silently overwriting something the user set by hand would be a trap.
 *
 * Pure by design — no React, no Plotly, no network. Everything here is unit
 * tested in `frontend/tests/seriesStyling.test.ts`.
 */
import type { ChargeBalanceSettings, SeriesStyleOverride, SeriesStyleRule, SeriesRuleField, TimeCapacityTrace } from "../../../../api";
import { cycleCellIsDisplayed, hasFiniteCycleValues } from "../families/cycles/cycleDisplayPolicy.ts";
import { plotlySafeText } from "../policies/voltageChannelPolicy.ts";
import { normalizeChannelNaming } from "../../../../electrodeDisplayLabels.ts";
import { hasSocCalibration } from "../families/time-capacity/chargeBalanceCalibration.ts";

export type SeriesKind = "cell" | "group";

/** Voltage channels that can be rendered together by Time/Capacity. */
export type TimeCapacityVoltageChannel =
  | "voltage"
  | "working_potential"
  | "counter_potential";

const TIME_CAPACITY_VOLTAGE_CHANNEL_LABELS: Record<TimeCapacityVoltageChannel, string> = {
  voltage: "Cell voltage",
  working_potential: "Working potential",
  counter_potential: "Counter potential",
};

export function timeCapacityVoltageChannelShortLabel(
  channel: TimeCapacityVoltageChannel,
): string {
  return TIME_CAPACITY_VOLTAGE_CHANNEL_LABELS[channel];
}

export function timeCapacityVoltageChannelPaletteIndex(
  channel: TimeCapacityVoltageChannel,
): number {
  if (channel === "working_potential") return 1;
  if (channel === "counter_potential") return 2;
  return 0;
}

/** One stylable line on a plot. */
export interface SeriesDescriptor {
  /** Stable sample owner when a protocol line has an independent series key. */
  sampleKey?: string;
  /** Stable identity, and the key into `series_overrides`: `c12`, `g3`, `c12|voltage`, `y2:coulombic_efficiency:c12`. */
  key: string;
  kind: SeriesKind;
  /** Legend text before any override. */
  label: string;
  cellName: string | null;
  groupName: string | null;
  /** Subplot index. Default 0. */
  plot?: number;
  /** Which y axis the series is drawn on. Default "y". */
  axis?: "y" | "y2" | "y3";
  /** The quantity plotted, when it differs from the plot's primary quantity. Default null. */
  measure?: string | null;
  /** Identity within a plot/axis/measure, e.g. "c12", "g3", "dcir-abc". */
  sourceKey?: string;
  /**
   * The sample whose slot supplies the default colour, when it differs from `sourceKey ?? key`. A
   * replicate member is drawn in its group's colour, and so is its CE.
   */
  colorKey?: string;
  /** Editor-only row text. Never a legend, hover or trace name. */
  listLabel?: string;
  /**
   * Editor-only: the lines one row stands for, when a replicate group is styled as a whole. The plot
   * matches rules per member, so the editor has to as well.
   */
  members?: SeriesDescriptor[];
  /**
   * Stable application visibility identity. Secondary and helper traces can
   * point at their primary series here so one visibility action controls a
   * complete user-facing series rather than a fragile trace index. Distinct
   * first-class descriptors, such as a CE overlay or selected voltage channel,
   * must receive distinct identities even when they share a Cell/replicate
   * source. Genuine Plotly helpers may share their owner's identity or remain
   * outside the descriptor list entirely.
   */
  visibilityKey?: string;
  /** Default legend suffix when deriving a name from a linked primary, e.g. " CE". */
  secondarySuffix?: string;
  /** Human name of the plotted quantity, e.g. "Discharge capacity", "Coulombic efficiency". */
  measureLabel?: string;
  /** Selected Time/Capacity voltage channel for a channel-specific descriptor. */
  channel?: TimeCapacityVoltageChannel;
  currentPanel?: "left" | "right";
  balanceRole?: "primary" | "voltage" | "current";
}

/** Everything a trace needs, after all three layers are applied. */
export interface ResolvedSeriesStyle {
  name: string;
  color: string;
  lineWidth: number;
  lineDash: "solid" | "dot" | "dash" | "longdash";
  lineShape: "linear" | "spline" | "hv";
  markerMode: "none" | "points" | "lines_points";
  markerSymbol: string;
  markerSize: number;
  markerOpen: boolean;
  opacity: number;
  showInLegend: boolean;
  hidden: boolean;
}

/** The tab-wide defaults a series starts from. */
export interface BaseSeriesStyle {
  color: string;
  lineWidth: number;
  lineDash: ResolvedSeriesStyle["lineDash"];
  lineShape?: ResolvedSeriesStyle["lineShape"];
  markerMode: ResolvedSeriesStyle["markerMode"];
  markerSymbol: string;
  markerSize: number;
  markerOpen: boolean;
  opacity: number;
}

export type SharedValue<T> = {
  value: T | undefined;
  mixed: boolean;
};

export type SeriesSelectionModifiers = {
  shiftKey: boolean;
  toggleKey: boolean;
};

/** Read modifier intent once from the pointer gesture that starts a selection. */
export function seriesSelectionModifiers(event: {
  shiftKey: boolean;
  ctrlKey: boolean;
  metaKey: boolean;
}): SeriesSelectionModifiers {
  return {
    shiftKey: event.shiftKey,
    toggleKey: event.ctrlKey || event.metaKey,
  };
}

/** Summarise a concrete series field without hiding disagreement behind a default. */
export function sharedValue<T>(values: readonly T[]): SharedValue<T> {
  if (values.length === 0) return { value: undefined, mixed: false };
  const first = values[0];
  return {
    value: values.every((value) => Object.is(value, first)) ? first : undefined,
    mixed: values.some((value) => !Object.is(value, first)),
  };
}

/** Return the inclusive range between two rows, or null when either key is absent. */
export function seriesSelectionRange(
  items: readonly Pick<SeriesDescriptor, "key">[],
  anchorKey: string | null,
  clickedKey: string,
): string[] | null {
  if (!anchorKey) return null;
  const anchorIndex = items.findIndex((item) => item.key === anchorKey);
  const clickedIndex = items.findIndex((item) => item.key === clickedKey);
  if (anchorIndex === -1 || clickedIndex === -1) return null;
  const start = Math.min(anchorIndex, clickedIndex);
  const end = Math.max(anchorIndex, clickedIndex);
  return items.slice(start, end + 1).map((item) => item.key);
}

/**
 * Resolve one concrete-series selection gesture. Row clicks and their
 * selection checkboxes both call this same policy, so the endpoint-inclusive
 * range cannot diverge between the two interaction paths.
 */
export function seriesSelectionResult(
  items: readonly Pick<SeriesDescriptor, "key">[],
  selectedKeys: Iterable<string>,
  anchorKey: string | null,
  clickedKey: string,
  modifiers: SeriesSelectionModifiers,
): { keys: string[]; anchor: string | null } {
  if (modifiers.shiftKey) {
    const range = seriesSelectionRange(items, anchorKey, clickedKey);
    if (range) return { keys: range, anchor: anchorKey };
  }

  if (modifiers.toggleKey) {
    const next = new Set(selectedKeys);
    if (next.has(clickedKey)) next.delete(clickedKey);
    else next.add(clickedKey);
    return { keys: Array.from(next), anchor: clickedKey };
  }

  return { keys: [clickedKey], anchor: clickedKey };
}

/**
 * Minimal shapes the descriptor builders need. Structural rather than the full
 * API types so they can be unit tested without a compute result.
 */
export interface CellSeriesLike {
  quantities?: Record<string, (number | null)[]>;
  cell_id: number;
  cell_name: string;
  label: string;
  group_id: number | null;
  group_name: string | null;
  excluded: boolean;
}

export interface AggregateSeriesLike {
  quantities?: Record<string, { mean: (number | null)[] }>;
  group_id: number;
  group_name: string;
}

export function cellSeriesDescriptor(s: CellSeriesLike): SeriesDescriptor {
  return {
    key: `c${s.cell_id}`,
    kind: "cell",
    label: s.group_name ? `${s.label} (${s.group_name})` : s.label,
    cellName: s.cell_name,
    groupName: s.group_name,
    ...(s.group_id !== null && s.group_id !== undefined ? { colorKey: `g${s.group_id}` } : {}),
  };
}

export function aggregateSeriesDescriptor(
  agg: AggregateSeriesLike,
  compact = false,
): SeriesDescriptor {
  return {
    key: `g${agg.group_id}`,
    kind: "group",
    label: compact ? agg.group_name : `${agg.group_name} mean`,
    cellName: null,
    groupName: agg.group_name,
  };
}

/**
 * Every stylable series on the cycles plot, in draw order.
 *
 * `showIndividual` mirrors the plot: when replicate aggregates exist and
 * individual cells are hidden, those cells are not drawn and must not be listed.
 */
export function cyclesSeriesDescriptors(
  aggregates: AggregateSeriesLike[],
  cellSeries: CellSeriesLike[],
  showIndividualCells: boolean,
  includeCoulombicEfficiency = false,
  primaryMeasureLabel?: string,
): SeriesDescriptor[] {
  const out: SeriesDescriptor[] = [];
  for (const agg of aggregates) {
    const descriptor = aggregateSeriesDescriptor(agg);
    descriptor.visibilityKey = `cycles:${descriptor.key}`;
    if (primaryMeasureLabel) descriptor.measureLabel = primaryMeasureLabel;
    out.push(descriptor);
  }
  for (const s of cellSeries) {
    if (s.excluded) continue;
    if (!cycleCellIsDisplayed({ aggregates }, s, showIndividualCells)) continue;
    const descriptor = cellSeriesDescriptor(s);
    descriptor.visibilityKey = `cycles:${descriptor.key}`;
    if (primaryMeasureLabel) descriptor.measureLabel = primaryMeasureLabel;
    out.push(descriptor);
  }
  if (includeCoulombicEfficiency) {
    for (const agg of aggregates) {
      if (agg.quantities && !hasFiniteCycleValues(agg.quantities.coulombic_efficiency_pct?.mean)) continue;
      const primary = aggregateSeriesDescriptor(agg);
      const sourceKey = `g${agg.group_id}`;
      out.push({
        key: composeSeriesKey({ sourceKey, axis: "y2", measure: "coulombic_efficiency" }),
        kind: primary.kind,
        label: `${agg.group_name} CE`,
        cellName: primary.cellName,
        groupName: primary.groupName,
        plot: 0,
        axis: "y2",
        measure: "coulombic_efficiency",
        sourceKey,
        visibilityKey: `cycles:${composeSeriesKey({
          sourceKey,
          axis: "y2",
          measure: "coulombic_efficiency",
        })}`,
        secondarySuffix: " CE",
        measureLabel: "Coulombic efficiency",
      });
    }
    for (const s of cellSeries) {
      if (s.excluded || !cycleCellIsDisplayed({ aggregates }, s, showIndividualCells) ||
          (s.quantities && !hasFiniteCycleValues(s.quantities.coulombic_efficiency_pct))) continue;
      const primary = cellSeriesDescriptor(s);
      const sourceKey = `c${s.cell_id}`;
      out.push({
        key: composeSeriesKey({ sourceKey, axis: "y2", measure: "coulombic_efficiency" }),
        kind: primary.kind,
        label: `${s.label} CE`,
        cellName: primary.cellName,
        groupName: primary.groupName,
        plot: 0,
        axis: "y2",
        measure: "coulombic_efficiency",
        sourceKey,
        ...(primary.colorKey ? { colorKey: primary.colorKey } : {}),
        visibilityKey: `cycles:${composeSeriesKey({
          sourceKey,
          axis: "y2",
          measure: "coulombic_efficiency",
        })}`,
        secondarySuffix: " CE",
        measureLabel: "Coulombic efficiency",
      });
    }
  }
  return out;
}

/**
 * Time/capacity series identity.
 *
 * The legacy/single-channel view draws one line per cell but colours grouped
 * cells together, so the key is the group when there is one. Multi-voltage
 * rendering wraps this identity with a channel suffix below. Descriptors must
 * use the same scheme as the trace builder, or the editor would list series
 * the plot cannot match.
 */
export function timeCapacitySeriesDescriptor(trace: CellSeriesLike, channel?: TimeCapacityVoltageChannel): SeriesDescriptor {
  const key = trace.group_id ? `g${trace.group_id}` : `c${trace.cell_id}`;
  return {
    key,
    kind: trace.group_id ? "group" : "cell",
    label: trace.group_name ? `${trace.label} (${trace.group_name})` : trace.label,
    cellName: trace.cell_name,
    groupName: trace.group_name,
    visibilityKey: `time_capacity:${key}`,
    ...(channel ? { channel, sourceKey: key } : {}),
  };
}

/** One independently stylable voltage trace for a Cell/replicate group. */
export function timeCapacityVoltageSeriesDescriptor(
  trace: CellSeriesLike,
  channel: TimeCapacityVoltageChannel,
): SeriesDescriptor {
  const base = timeCapacitySeriesDescriptor(trace);
  return {
    ...base,
    key: `${base.key}|${channel}`,
    label: `${base.label} — ${timeCapacityVoltageChannelShortLabel(channel)}`,
    sourceKey: base.key,
    visibilityKey: `${base.visibilityKey ?? base.key}|${channel}`,
    measureLabel: timeCapacityVoltageChannelShortLabel(channel),
    channel,
  };
}

export type TimeCapacityCurrentQuantity = "current_ma" | "current_density" | "c_rate";
export type TimeCapacityCurrentConfig = {
  view: string;
  balance?: ChargeBalanceSettings;
  stacked: boolean;
  current_left: TimeCapacityCurrentQuantity;
  current_right: TimeCapacityCurrentQuantity | "none";
  display_mode: string;
  electrode_area_cm2?: number | null;
};

export function timeCapacityCurrentAxisLabel(quantity: TimeCapacityCurrentQuantity | "none"): string {
  if (quantity === "current_density") return "Current density (mA/cm2)";
  if (quantity === "c_rate") return "C-rate (C)";
  return quantity === "current_ma" ? "Current (mA)" : "";
}

export function timeCapacityCurrentSeriesDescriptors(
  trace: CellSeriesLike & Partial<TimeCapacityTrace>,
  config: TimeCapacityCurrentConfig,
  sampleName?: string,
): SeriesDescriptor[] {
  const balance = config.view === "charge_balance";
  // A zoomed window inside one CV hold may carry only the display-only derived
  // current (Spec 131 Part A); it still needs the current panel's series.
  const derived = balance ? undefined : trace.derived_cv_current_ma;
  if ((!balance && config.view !== "voltage_current") || !config.stacked ||
    !(trace.cycle ?? trace.current_ma ?? []).some((_, index) => {
      const value = trace.current_ma?.[index] ?? derived?.[index] ?? null;
      return value != null && Number.isFinite(value) &&
        (balance || config.display_mode === "consecutive" || trace.phase?.[index] === "charge" || trace.phase?.[index] === "discharge");
    })) return [];
  const base = timeCapacitySeriesDescriptor(trace);
  const area = config.electrode_area_cm2 ?? trace.electrode_area_cm2;
  const nominal = trace.nominal_capacity_mah;
  const descriptors: SeriesDescriptor[] = [];
  const axes = balance ? [["left", "current_ma"]] as const
    : [["left", config.current_left], ["right", config.current_right]] as const;
  for (const [panel, quantity] of axes) {
    if (!quantity || quantity === "none" ||
      (quantity === "current_density" && !(area != null && Number.isFinite(area) && area > 0)) ||
      (quantity === "c_rate" && !(nominal != null && Number.isFinite(nominal) && nominal > 0))) continue;
    const key = `${base.key}|current_${panel}|${quantity}`;
    const label = timeCapacityCurrentAxisLabel(quantity);
    descriptors.push({
      ...base, key, sourceKey: base.key, visibilityKey: `time_capacity:${key}`,
      label: `${sampleName ?? base.label} ${label}`,
      measure: quantity, measureLabel: label, plot: 1,
      axis: panel === "left" ? "y2" : "y3", currentPanel: panel,
    });
  }
  return descriptors;
}

export function timeCapacityCurrentBaseStyle(base: BaseSeriesStyle, panel: "left" | "right"): BaseSeriesStyle {
  return {
    ...base, lineWidth: Math.max(1, base.lineWidth - 0.6),
    lineDash: panel === "left" ? "dot" : "dash", markerMode: "none",
    opacity: panel === "left" ? 0.85 : 0.75,
  };
}

export function timeCapacitySeriesBaseStyle(base: BaseSeriesStyle, descriptor: SeriesDescriptor): BaseSeriesStyle {
  if (descriptor.currentPanel) return timeCapacityCurrentBaseStyle(base, descriptor.currentPanel);
  if (descriptor.balanceRole === "voltage") {
    return { ...base, lineWidth: Math.max(1, base.lineWidth - 0.5), lineDash: "dash", opacity: 0.75, markerMode: "none" };
  }
  return base;
}

/** All three lines are owned by the same sample, with independent appearance and visibility. */
export function chargeBalanceSeriesDescriptors(trace: CellSeriesLike & Partial<TimeCapacityTrace>, config: TimeCapacityCurrentConfig): SeriesDescriptor[] {
  const percent = config.balance?.unit === "soc";
  if (percent && !hasSocCalibration(config.balance?.references?.[trace.cell_id])) return [];
  const values = percent ? trace.estimated_soc_pct : trace.charge_balance_mah;
  if (!values?.some(value => value != null && Number.isFinite(value))) return [];
  const base = timeCapacitySeriesDescriptor(trace);
  const descriptors: SeriesDescriptor[] = [{ ...base, balanceRole: "primary", measureLabel: percent ? "Estimated SOC (%)" : "Charge balance (mAh)" }];
  if (config.balance?.show_voltage && trace.voltage_v?.some(value => value != null && Number.isFinite(value))) {
    const key = `${base.key}|balance_voltage`;
    descriptors.push({ ...base, key, sourceKey: base.key, visibilityKey: `time_capacity:${key}`,
      balanceRole: "voltage", axis: config.stacked ? "y3" : "y2", measureLabel: "Voltage (V)", label: `${base.label} · voltage` });
  }
  for (const current of timeCapacityCurrentSeriesDescriptors(trace, config)) descriptors.push({ ...current, balanceRole: "current" });
  return descriptors;
}

/**
 * Stylable time/capacity series, de-duplicated by key.
 *
 * When several voltage channels are rendered together, each plotted channel
 * is a separate descriptor. With the legacy/single-channel shape we retain
 * the original Cell key so existing saved overrides remain untouched.
 */
export function timeCapacitySeriesDescriptors(
  traces: (CellSeriesLike & Partial<TimeCapacityTrace>)[],
  voltageChannels: readonly TimeCapacityVoltageChannel[] = [],
  currentConfig?: TimeCapacityCurrentConfig,
): SeriesDescriptor[] {
  const seen = new Set<string>();
  const out: SeriesDescriptor[] = [];
  const channels = voltageChannels.length > 1 ? voltageChannels : null;
  for (const trace of traces) {
    if (trace.excluded) continue;
    const primary = channels
      ? channels.map((channel) => timeCapacityVoltageSeriesDescriptor(trace, channel))
      : [timeCapacitySeriesDescriptor(trace, voltageChannels[0])];
    const descriptors = currentConfig?.view === "charge_balance" ? chargeBalanceSeriesDescriptors(trace, currentConfig)
      : [...primary, ...(currentConfig ? timeCapacityCurrentSeriesDescriptors(trace, currentConfig) : [])];
    for (const descriptor of descriptors) {
      if (seen.has(descriptor.key)) continue;
      seen.add(descriptor.key);
      out.push(descriptor);
    }
  }
  return out;
}

/**
 * Compose a series key from its structured identity.
 *
 * Defaults are omitted entirely so a primary series on plot 0's primary axis
 * and measure produces exactly its legacy `sourceKey` — saved plots need no
 * migration.
 */
export function composeSeriesKey(parts: {
  sourceKey: string;
  plot?: number;
  axis?: "y" | "y2";
  measure?: string | null;
}): string {
  const segments: string[] = [];
  if (parts.plot !== undefined && parts.plot !== 0) segments.push(`p${parts.plot}`);
  if (parts.axis !== undefined && parts.axis !== "y") segments.push(parts.axis);
  if (typeof parts.measure === "string" && parts.measure.length > 0) segments.push(parts.measure);
  segments.push(parts.sourceKey);
  return segments.join(":");
}

/**
 * The key of the same source on the same plot's primary axis and primary
 * measure — i.e. what a secondary series is linked to.
 *
 * `null` when the descriptor is already primary, or has no `sourceKey`.
 */
export function primarySeriesKeyFor(descriptor: SeriesDescriptor): string | null {
  if (!descriptor.sourceKey) return null;
  const isPrimary =
    (descriptor.axis === undefined || descriptor.axis === "y") &&
    (descriptor.measure === undefined || descriptor.measure === null);
  if (isPrimary) return null;
  return composeSeriesKey({ sourceKey: descriptor.sourceKey, plot: descriptor.plot });
}

/** Resolve the persisted user-level visibility identity for a descriptor. */
export function seriesVisibilityKey(descriptor: SeriesDescriptor): string {
  return descriptor.visibilityKey ?? descriptor.key;
}

/** True when a series is on the secondary axis, or plots a named (non-primary) measure. */
export function isSecondarySeries(descriptor: SeriesDescriptor): boolean {
  if (descriptor.currentPanel || descriptor.balanceRole) return false;
  if (descriptor.axis === "y2") return true;
  return typeof descriptor.measure === "string" && descriptor.measure.length > 0;
}

/** Stable grouping key used by the Series panel and legend-order policy. */
export function seriesQuantityGroupKey(descriptor: SeriesDescriptor): string {
  if (descriptor.currentPanel) return `${descriptor.plot}:${descriptor.axis}:${descriptor.measureLabel}`;
  return `${descriptor.plot ?? 0}:${descriptor.measureLabel ?? descriptor.axis ?? "y"}`;
}

/**
 * Apply a stored presentation order to one descriptor list.
 *
 * The descriptor array remains the source of truth for new rows, while the
 * stored list only supplies a preference for keys that still exist. A map and
 * a seen set make stale and duplicate stored keys harmless without mutating
 * either input.
 */
export function orderedSeriesDescriptors(
  descriptors: SeriesDescriptor[],
  storedOrder?: readonly string[],
): SeriesDescriptor[] {
  const byKey = new Map<string, SeriesDescriptor>();
  for (const descriptor of descriptors) {
    if (!byKey.has(descriptor.key)) byKey.set(descriptor.key, descriptor);
  }

  const ordered: SeriesDescriptor[] = [];
  const seen = new Set<string>();
  for (const key of storedOrder ?? []) {
    const descriptor = byKey.get(key);
    if (!descriptor || seen.has(key)) continue;
    seen.add(key);
    ordered.push(descriptor);
  }
  for (const descriptor of descriptors) {
    if (seen.has(descriptor.key)) continue;
    seen.add(descriptor.key);
    ordered.push(descriptor);
  }
  return ordered;
}

/** Apply stored order inside each existing quantity group, never across groups. */
export function orderedSeriesDescriptorsByGroup(
  descriptors: SeriesDescriptor[],
  storedOrder?: readonly string[],
): SeriesDescriptor[] {
  const groups = new Map<string, SeriesDescriptor[]>();
  const seen = new Set<string>();
  for (const descriptor of descriptors) {
    if (seen.has(descriptor.key)) continue;
    seen.add(descriptor.key);
    const groupKey = seriesQuantityGroupKey(descriptor);
    const group = groups.get(groupKey);
    if (group) group.push(descriptor);
    else groups.set(groupKey, [descriptor]);
  }
  return Array.from(groups.values()).flatMap((group) =>
    orderedSeriesDescriptors(group, storedOrder),
  );
}

/**
 * Move one series within its current quantity group. A null result means the
 * keys are missing, identical, or belong to different groups.
 */
export function moveSeriesWithinGroup(
  descriptors: SeriesDescriptor[],
  storedOrder: readonly string[] | undefined,
  activeKey: string,
  overKey: string,
): string[] | null {
  const active = descriptors.find((descriptor) => descriptor.key === activeKey);
  const over = descriptors.find((descriptor) => descriptor.key === overKey);
  if (!active || !over) return null;
  const groupKey = seriesQuantityGroupKey(active);
  if (groupKey !== seriesQuantityGroupKey(over) || activeKey === overKey) return null;

  const ordered = orderedSeriesDescriptorsByGroup(descriptors, storedOrder);
  const group = ordered.filter((descriptor) => seriesQuantityGroupKey(descriptor) === groupKey);
  const from = group.findIndex((descriptor) => descriptor.key === activeKey);
  const to = group.findIndex((descriptor) => descriptor.key === overKey);
  if (from === -1 || to === -1) return null;

  const moved = [...group];
  const [item] = moved.splice(from, 1);
  moved.splice(to, 0, item);
  let groupIndex = 0;
  return ordered.map((descriptor) =>
    seriesQuantityGroupKey(descriptor) === groupKey
      ? moved[groupIndex++].key
      : descriptor.key,
  );
}

/** Map each series key to a deterministic Plotly legend rank. */
export function seriesLegendRanks(
  descriptors: SeriesDescriptor[],
  storedOrder?: readonly string[],
): Map<string, number> {
  return new Map(
    orderedSeriesDescriptorsByGroup(descriptors, storedOrder).map((descriptor, index) => [
      descriptor.key,
      index,
    ]),
  );
}

/**
 * Selected secondary series whose colour is currently inherited from their
 * primary. A bulk colour edit cannot truthfully include one of these series:
 * the explicit colour override would be accepted but immediately replaced by
 * the linked primary colour during resolution.
 */
export function linkedSecondarySeriesKeys(
  descriptors: SeriesDescriptor[],
  selectedKeys: Iterable<string>,
  overrides: Record<string, SeriesStyleOverride> | undefined,
  linkSecondaryColors = false,
): string[] {
  const selected = new Set(selectedKeys);
  const descriptorKeys = new Set(descriptors.map((descriptor) => descriptor.key));
  return descriptors
    .filter((descriptor) => selected.has(descriptor.key) && isSecondarySeries(descriptor))
    .filter(
      (descriptor) => {
        const primaryKey = primarySeriesKeyFor(descriptor);
        return (
          primaryKey !== null &&
          descriptorKeys.has(primaryKey) &&
          (overrides?.[descriptor.key]?.link_color ?? linkSecondaryColors) === true
        );
      },
    )
    .map((descriptor) => descriptor.key);
}

export const SERIES_RULE_FIELDS: { value: SeriesRuleField; label: string }[] = [
  { value: "label", label: "Series name" },
  { value: "cell_name", label: "Cell name" },
  { value: "group_name", label: "Replicate group" },
  { value: "kind", label: "Series type" },
];

export const SERIES_RULE_OPERATORS: { value: SeriesStyleRule["operator"]; label: string }[] = [
  { value: "contains", label: "contains" },
  { value: "equals", label: "is exactly" },
  { value: "starts_with", label: "starts with" },
  { value: "ends_with", label: "ends with" },
  { value: "matches", label: "matches regex" },
];

/** The value a rule tests. `null` when the series has no such field. */
export function seriesFieldValue(
  descriptor: SeriesDescriptor,
  field: SeriesRuleField,
): string | null {
  switch (field) {
    case "label":
      return descriptor.label;
    case "cell_name":
      return descriptor.cellName;
    case "group_name":
      return descriptor.groupName;
    case "kind":
      return descriptor.kind;
    default:
      return null;
  }
}

/**
 * Whether a rule matches a series.
 *
 * A disabled rule, an empty pattern, or a field the series does not have never
 * matches. An invalid regex never matches either, and never throws: a typo
 * halfway through typing must not blank the plot.
 */
export function seriesMatchesRule(
  descriptor: SeriesDescriptor,
  rule: SeriesStyleRule,
): boolean {
  if (rule.enabled === false) return false;
  const pattern = rule.value ?? "";
  if (!pattern) return false;
  const raw = seriesFieldValue(descriptor, rule.field);
  if (raw === null) return false;

  if (rule.operator === "matches") {
    try {
      return new RegExp(pattern, rule.case_sensitive ? "" : "i").test(raw);
    } catch {
      return false;
    }
  }

  const subject = rule.case_sensitive ? raw : raw.toLocaleLowerCase();
  const needle = rule.case_sensitive ? pattern : pattern.toLocaleLowerCase();
  switch (rule.operator) {
    case "equals":
      return subject === needle;
    case "starts_with":
      return subject.startsWith(needle);
    case "ends_with":
      return subject.endsWith(needle);
    case "contains":
    default:
      return subject.includes(needle);
  }
}

/** Report a rule's regex problem for the editor, or `null` when it is fine. */
export function seriesRuleError(rule: SeriesStyleRule): string | null {
  if (rule.operator !== "matches") return null;
  if (!rule.value) return null;
  try {
    new RegExp(rule.value);
    return null;
  } catch (error) {
    return error instanceof Error ? error.message : "Invalid regular expression";
  }
}

/** Rules that apply to a series, in application order. */
export function matchingRules(
  descriptor: SeriesDescriptor,
  rules: SeriesStyleRule[] | undefined,
): SeriesStyleRule[] {
  return (rules ?? []).filter((rule) => seriesMatchesRule(descriptor, rule));
}

/** Rules that apply to an editor row: to the series itself, or to any member it stands for. */
export function rowMatchingRules(
  descriptor: SeriesDescriptor,
  rules: SeriesStyleRule[] | undefined,
): SeriesStyleRule[] {
  const lines = descriptor.members ?? [descriptor];
  return (rules ?? []).filter((rule) => lines.some((line) => seriesMatchesRule(line, rule)));
}

/** The style of every line an editor row stands for: the series itself, or each member of a group row. */
export function rowResolvedStyles(
  descriptor: SeriesDescriptor,
  own: ResolvedSeriesStyle,
  baseFor: (line: SeriesDescriptor) => BaseSeriesStyle,
  rules: SeriesStyleRule[] | undefined,
  overrides: Record<string, SeriesStyleOverride> | undefined,
): ResolvedSeriesStyle[] {
  return descriptor.members?.map((line) => resolveSeriesStyle(baseFor(line), line, rules, overrides)) ?? [own];
}

/** Every drawn line behind each editor row. */
export function editorRowStyles(
  descriptors: readonly SeriesDescriptor[],
  resolved: ReadonlyMap<string, ResolvedSeriesStyle>,
  baseFor: (line: SeriesDescriptor) => BaseSeriesStyle,
  rules: SeriesStyleRule[] | undefined,
  overrides: Record<string, SeriesStyleOverride> | undefined,
): Map<string, ResolvedSeriesStyle[]> {
  return new Map(descriptors.flatMap((descriptor) => {
    const own = resolved.get(descriptor.key);
    return own ? [[descriptor.key, rowResolvedStyles(descriptor, own, baseFor, rules, overrides)] as const] : [];
  }));
}

/** One field across every line behind the selected rows. `first` is the first line's own value. */
export type RowValue<T> = SharedValue<T> & { first: T | undefined };

/** What the form shows for the selected rows: each field's shared value, or mixed, over all their lines. */
export function selectedRowsStyle(
  rows: ReadonlyMap<string, readonly ResolvedSeriesStyle[]>,
  selected: Iterable<string>,
) {
  const styles = Array.from(selected).flatMap((key) => rows.get(key) ?? []);
  const field = <K extends keyof ResolvedSeriesStyle>(key: K): RowValue<ResolvedSeriesStyle[K]> => ({
    ...sharedValue(styles.map((style) => style[key])),
    first: styles[0]?.[key],
  });
  return {
    color: field("color"),
    opacity: field("opacity"),
    markerMode: field("markerMode"),
    lineDash: field("lineDash"),
    lineWidth: field("lineWidth"),
    lineShape: field("lineShape"),
    markerSymbol: field("markerSymbol"),
    markerSize: field("markerSize"),
    markerOpen: field("markerOpen"),
    showInLegend: field("showInLegend"),
  };
}

/** What a field shows: its value, or an empty field marked Mixed when the lines behind it differ. */
export function fieldState<T, B>(shared: SharedValue<T>, empty: B, fallback: T) {
  return shared.mixed
    ? { value: empty, placeholder: "Mixed" as const }
    : { value: shared.value ?? fallback, placeholder: undefined };
}

/**
 * The same for a number field, which can also be stepped while it is empty. Mantine steps an empty
 * field from its own start value, 0, clamped to the minimum: one key press on a mixed Opacity would
 * make every line nearly invisible. Start from the first line instead.
 */
export function numberFieldState(shared: RowValue<number>, fallback: number) {
  return { ...fieldState(shared, "" as const, fallback), startValue: shared.first ?? fallback };
}

function assign<T>(current: T, next: T | null | undefined): T {
  return next === null || next === undefined ? current : next;
}

function applyOverride(
  resolved: ResolvedSeriesStyle,
  override: SeriesStyleOverride | undefined,
): ResolvedSeriesStyle {
  if (!override) return resolved;
  return {
    name: assign(resolved.name, override.name),
    color: assign(resolved.color, override.color),
    lineWidth: assign(resolved.lineWidth, override.line_width),
    lineDash: assign(resolved.lineDash, override.line_dash),
    lineShape: assign(resolved.lineShape, override.line_shape),
    markerMode: assign(resolved.markerMode, override.marker_mode),
    markerSymbol: assign(resolved.markerSymbol, override.marker_symbol),
    markerSize: assign(resolved.markerSize, override.marker_size),
    markerOpen: assign(resolved.markerOpen, override.marker_open),
    opacity: assign(resolved.opacity, override.opacity),
    showInLegend: assign(resolved.showInLegend, override.show_in_legend),
    hidden: assign(resolved.hidden, override.hidden),
  };
}

/**
 * Final appearance for one series.
 *
 * `base` already carries the palette colour for this series, so a plot with no
 * overrides and no rules resolves to exactly the previous behaviour.
 */
export function resolveSeriesStyle(
  base: BaseSeriesStyle,
  descriptor: SeriesDescriptor,
  rules: SeriesStyleRule[] | undefined,
  overrides: Record<string, SeriesStyleOverride> | undefined,
): ResolvedSeriesStyle {
  let resolved: ResolvedSeriesStyle = {
    name: descriptor.label,
    color: base.color,
    lineWidth: base.lineWidth,
    lineDash: base.lineDash,
    lineShape: base.lineShape ?? "linear",
    markerMode: base.markerMode,
    markerSymbol: base.markerSymbol,
    markerSize: base.markerSize,
    markerOpen: base.markerOpen,
    opacity: base.opacity,
    showInLegend: descriptor.currentPanel === undefined,
    hidden: false,
  };

  for (const rule of matchingRules(descriptor, rules)) {
    resolved = applyOverride(resolved, rule.style);
  }
  // Last, so a hand-set value is never taken away by a bulk rule. A channel
  // descriptor also accepts a legacy Cell/group override as its fallback;
  // the channel-specific key wins as soon as the user edits that channel.
  const override =
    overrides?.[descriptor.key] ??
    (descriptor.channel && descriptor.sourceKey ? overrides?.[descriptor.sourceKey] : undefined);
  resolved = applyOverride(resolved, override);
  const naming = normalizeChannelNaming(descriptor.sourceKey ? overrides?.[descriptor.sourceKey]?.channel_naming : undefined);
  if (descriptor.channel && naming?.enabled) {
    const shownChannel = descriptor.kind === "cell" && naming.invert_electrode_labels && descriptor.channel !== "voltage"
      ? descriptor.channel === "working_potential" ? "counter_potential" : "working_potential"
      : descriptor.channel;
    const baseName = naming.base_name.trim() || (descriptor.kind === "group" ? descriptor.groupName : descriptor.cellName) || descriptor.label;
    resolved.name = `${baseName} — ${naming.labels[shownChannel]}`;
  }
  return resolved;
}

/**
 * Resolve every descriptor's style, then link secondary series (y2 axis or a
 * named measure) to their primary's resolved colour and, by default, derive
 * their legend name from it.
 *
 * Two passes, deliberately: pass 1 resolves every series independently
 * (base -> rules -> explicit override) exactly like `resolveSeriesStyle`, so
 * a primary's colour from a rule or an override is already final before any
 * secondary reads it in pass 2.
 */
export function resolveAllSeriesStyles(input: {
  descriptors: SeriesDescriptor[];
  baseFor: (d: SeriesDescriptor) => BaseSeriesStyle;
  rules?: SeriesStyleRule[];
  overrides?: Record<string, SeriesStyleOverride>;
  linkSecondaryColors?: boolean;
  secondaryNameMode?: "derive" | "independent";
  secondaryNameSuffix?: string | null;
}): Map<string, ResolvedSeriesStyle> {
  const {
    descriptors,
    baseFor,
    rules,
    overrides,
    linkSecondaryColors = true,
    secondaryNameMode = "derive",
    secondaryNameSuffix = null,
  } = input;

  // Pass 1: resolve every descriptor independently.
  const resolved = new Map<string, ResolvedSeriesStyle>();
  for (const descriptor of descriptors) {
    resolved.set(descriptor.key, resolveSeriesStyle(baseFor(descriptor), descriptor, rules, overrides));
  }

  // Pass 2: link secondaries to their primary's resolved style.
  for (const descriptor of descriptors) {
    if (!isSecondarySeries(descriptor)) continue;
    const primaryKey = primarySeriesKeyFor(descriptor);
    if (primaryKey === null) continue;
    const primary = resolved.get(primaryKey);
    if (!primary) continue;

    const style = resolved.get(descriptor.key);
    if (!style) continue;

    const override = overrides?.[descriptor.key];
    const linkEnabled = override?.link_color ?? linkSecondaryColors ?? true;
    if (linkEnabled) {
      style.color = primary.color;
    }

    const hasExplicitName = override?.name !== undefined && override?.name !== null;
    if (secondaryNameMode === "derive" && !hasExplicitName) {
      const suffix = secondaryNameSuffix ?? descriptor.secondarySuffix ?? "";
      style.name = `${primary.name}${suffix}`;
    }
  }

  return resolved;
}

export type SampleAppearance = Pick<BaseSeriesStyle,
  "color" | "lineDash" | "lineWidth" | "markerMode" | "markerSymbol" | "markerSize" | "markerOpen"
> & { bar?: boolean };

/** Keep draw order. A line has no visible marker attributes and points have no line. */
export function sampleSwatchRows<T extends SampleAppearance>(items: readonly T[]): T[] {
  const first = items[0];
  if (!first) return [];
  const second = items.find(row => {
    if (row.color.toLowerCase() !== first.color.toLowerCase() || !!row.bar !== !!first.bar) return true;
    if (row.bar) return false;
    if (row.markerMode !== first.markerMode) return true;
    if (row.markerMode !== "points" && (row.lineDash !== first.lineDash || row.lineWidth !== first.lineWidth)) return true;
    return row.markerMode !== "none" && (row.markerOpen !== first.markerOpen ||
      row.markerSymbol !== first.markerSymbol || row.markerSize !== first.markerSize);
  });
  // Bound the row height even for a multi-channel plot. The picker lists every series.
  return second ? [first, second] : [first];
}

/** Plotly `mode` for a resolved series. */
export function seriesPlotlyMode(style: ResolvedSeriesStyle): "lines" | "markers" | "lines+markers" {
  if (style.markerMode === "points") return "markers";
  if (style.markerMode === "lines_points") return "lines+markers";
  return "lines";
}

/** Plotly marker symbol, honouring the open/filled choice. */
export function seriesPlotlySymbol(style: ResolvedSeriesStyle): string {
  return style.markerOpen ? `${style.markerSymbol}-open` : style.markerSymbol;
}

/**
 * Shorten a source filename for hover labels.
 *
 * Plotly cannot wrap or clip hover text, so a long `.ndax` name stretched the
 * box across the plot. Truncating in the middle keeps the distinguishing head
 * and the extension, which is what tells two variants apart.
 */
export function shortSourceName(name: string, max = 34): string {
  if (!name || name.length <= max) return name;
  const head = Math.ceil((max - 1) / 2);
  const tail = Math.floor((max - 1) / 2);
  return `${name.slice(0, head)}…${name.slice(name.length - tail)}`;
}

/** A bounded, escaped name inside the hover card rather than Plotly's extra lane. */
export function compactHoverName(name: string): string {
  const compact = shortSourceName(name, 28);
  if (compact.length <= 18) return plotlySafeText(compact);
  const separator = compact.lastIndexOf("_", 18);
  const splitAt = separator > 0 ? separator + 1 : 18;
  return `${plotlySafeText(compact.slice(0, splitAt))}<br>${plotlySafeText(compact.slice(splitAt))}`;
}

/** Points kept per preview trace. The preview is ~620 px wide; more is invisible. */
export const PREVIEW_MAX_POINTS = 400;

function everyNth<T>(values: T[], step: number): T[] {
  const out: T[] = [];
  for (let index = 0; index < values.length; index += step) out.push(values[index]);
  // Always keep the last point so the curve does not appear to stop early.
  if (values.length && (values.length - 1) % step !== 0) {
    out.push(values[values.length - 1]);
  }
  return out;
}

/**
 * Thin the preview's traces.
 *
 * The editor redraws on every change, and a time/capacity plot can carry tens
 * of thousands of points per cell. At preview size those points land on the
 * same pixels, so drawing them all only costs time. Styling — colour, dash,
 * markers, width — reads identically from a decimated curve.
 *
 * Only positional arrays are thinned, and only in lockstep, so a trace's points
 * stay aligned with its hover data.
 */
export function decimatePreviewTraces<T extends Record<string, unknown>>(
  traces: T[],
  maxPoints = PREVIEW_MAX_POINTS,
): T[] {
  return traces.map((trace) => {
    const x = trace.x as unknown[] | undefined;
    if (!Array.isArray(x) || x.length <= maxPoints) return trace;
    const step = Math.ceil(x.length / maxPoints);
    const next: Record<string, unknown> = { ...trace };
    // A shade bucket can contain disjoint pieces from many cycles. Preserve
    // each separator and its neighbours even when the preview has a tiny budget.
    const y = trace.y;
    const hasGaps = (trace.cellxplorer_shade_drawing || trace.cellxplorer_cycle_run) && Array.isArray(y);
    const gap = (i: number) => x[i] == null || (y as unknown[])[i] == null;
    const rows = hasGaps ? x.flatMap((_, i) => i % step === 0 || i === x.length - 1 ||
      gap(i) || gap(i - 1) || gap(i + 1) ? [i] : []) : null;
    const thin = (values: unknown[]) => rows ? rows.map(i => values[i]) : everyNth(values, step);
    for (const key of ["x", "y", "customdata", "text", "meta"]) {
      const value = trace[key];
      if (Array.isArray(value) && value.length === x.length) {
        next[key] = thin(value);
      }
    }
    const marker = trace.marker;
    if (marker && typeof marker === "object" && !Array.isArray(marker)) {
      const nextMarker: Record<string, unknown> = { ...(marker as Record<string, unknown>) };
      for (const key of ["size", "symbol", "color", "opacity"]) {
        const value = nextMarker[key];
        if (Array.isArray(value) && value.length === x.length) {
          nextMarker[key] = thin(value);
        }
      }
      next.marker = nextMarker;
    }
    return next as T;
  });
}

/** Whether an override carries any instruction at all. */
export function isEmptyOverride(override: SeriesStyleOverride | undefined): boolean {
  if (!override) return true;
  return Object.values(override).every((value) => value === undefined || value === null);
}

/** Drop empty entries so a saved spec does not accumulate `{}` per series. */
export function pruneOverrides(
  overrides: Record<string, SeriesStyleOverride>,
): Record<string, SeriesStyleOverride> {
  const next: Record<string, SeriesStyleOverride> = {};
  for (const [key, override] of Object.entries(overrides)) {
    if (!isEmptyOverride(override)) next[key] = override;
  }
  return next;
}

/**
 * Apply one explicit override patch to a concrete selection.
 *
 * Selection is deliberately an iterable so callers can keep their native
 * Set state. Keys are sorted before new entries are written, which keeps the
 * resulting object deterministic without mutating either input. `null` is
 * retained as the existing fall-through sentinel until the complete entry is
 * pruned.
 */
export function applySeriesOverridePatch(
  overrides: Record<string, SeriesStyleOverride>,
  keys: Iterable<string>,
  patch: SeriesStyleOverride,
): Record<string, SeriesStyleOverride> {
  const next = { ...overrides };
  const selectedKeys = Array.from(new Set(keys)).sort();
  for (const key of selectedKeys) {
    const merged = { ...(next[key] ?? {}), ...patch };
    if (isEmptyOverride(merged)) delete next[key];
    else next[key] = merged;
  }
  return next;
}

export function newSeriesRuleId(): string {
  return `rule-${Math.random().toString(36).slice(2, 10)}`;
}

/** A rule that matches nothing yet, for the editor's "add" action. */
export function emptySeriesRule(): SeriesStyleRule {
  return {
    id: newSeriesRuleId(),
    enabled: true,
    field: "label",
    operator: "contains",
    value: "",
    case_sensitive: false,
    style: {},
  };
}
