/**
 * Default appearance of every series, before rules and per-series overrides (spec 120).
 *
 * The trace builders and the appearance editor both resolve from here, so the editor cannot show a
 * colour or opacity the plot does not draw. Default colours come from a sample's slot or from a
 * line's position in an unfiltered list. Never index a list that visibility has filtered: hiding one
 * series would then recolour the others.
 *
 * Pure by design — no React, no Plotly, no network.
 */
import type { AnalysisSpec, PlotStyle } from "../../../../api";
import { effectiveColorSlots, type ColorSlots } from "./colorSlots.ts";
import { paletteColorAt, paletteOverflowMode } from "./paletteDraft.ts";
import { cePalette, plotPalette } from "./plotStyle.ts";
import {
  timeCapacitySeriesBaseStyle,
  timeCapacityVoltageChannelPaletteIndex,
  type BaseSeriesStyle,
  type SeriesDescriptor,
} from "./seriesStyling.ts";

export type SeriesBaseFor = (descriptor: SeriesDescriptor) => BaseSeriesStyle;

/** The sample that owns a descriptor's default colour. */
export function descriptorColorKey(descriptor: SeriesDescriptor): string {
  return descriptor.colorKey ?? descriptor.sourceKey ?? descriptor.key;
}

/**
 * Add result rows that have no slot, after the live samples.
 *
 * A retained result can briefly outlive the selection it was computed for. Its rows still need one
 * stable colour each, and must never take a slot from a selected sample.
 */
export function slotsWithKeys(slots: ColorSlots, keys: Iterable<string>): ColorSlots {
  let next = -1;
  let completed = slots;
  for (const key of keys) {
    if (Object.prototype.hasOwnProperty.call(completed, key)) continue;
    if (completed === slots) {
      completed = { ...slots };
      next = Math.max(-1, ...Object.values(slots));
    }
    completed[key] = ++next;
  }
  return completed;
}

/** Slots for every row of an unfiltered Cycles or Time/Capacity result. */
export function sampleSlotsForResult(
  spec: AnalysisSpec,
  rows: readonly { cell_id: number; group_id: number | null }[],
  aggregates: readonly { group_id: number }[] = [],
): ColorSlots {
  return slotsWithKeys(effectiveColorSlots(spec), [
    ...aggregates.map((aggregate) => `g${aggregate.group_id}`),
    ...rows.map((row) => (row.group_id ? `g${row.group_id}` : `c${row.cell_id}`)),
  ]);
}

function paletteAt(style: PlotStyle): (index: number) => string {
  const palette = plotPalette(style);
  const overflow = paletteOverflowMode(style.palette_overflow_mode);
  return (index) => paletteColorAt(palette, index, overflow);
}

/**
 * Palette position of a sample whose slot is known.
 *
 * A sample with a legacy custom colour has never consumed a palette position. Skipping those slots
 * keeps plots saved before per-series styling exactly as they were.
 */
function slotPosition(slots: ColorSlots, custom: Record<string, string>, key: string): number {
  const slot = slots[key] ?? 0;
  let position = slot;
  for (const other of Object.keys(custom)) {
    const taken = slots[other];
    if (custom[other] && taken !== undefined && taken < slot) position -= 1;
  }
  return position;
}

function lineAndMarkers(style: PlotStyle): Omit<BaseSeriesStyle, "color" | "opacity"> {
  return {
    lineWidth: style.line_width,
    lineDash: style.line_dash,
    markerMode: style.marker_mode,
    markerSymbol: style.marker_symbol,
    markerSize: style.marker_size,
    markerOpen: style.marker_open,
  };
}

/** Cycles: group means, standalone Cells, group members and their CE overlays. */
export function cyclesBaseFor(style: PlotStyle, slots: ColorSlots, compact = false): SeriesBaseFor {
  const at = paletteAt(style);
  const secondary = cePalette(style);
  const sampleColor = (key: string) =>
    style.custom_colors[key] ?? at(slotPosition(slots, style.custom_colors, key));
  const ceColor = (sourceKey: string, colorKey: string) => {
    if (style.ce_custom_colors[sourceKey]) return style.ce_custom_colors[sourceKey];
    if (style.ce_palette_mode === "single") return style.ce_single_color ?? "#495057";
    if (style.ce_palette_mode === "secondary") {
      return secondary[slotPosition(slots, style.ce_custom_colors, colorKey) % secondary.length];
    }
    return style.custom_colors[sourceKey] ?? sampleColor(colorKey);
  };
  return (descriptor) => {
    const colorKey = descriptorColorKey(descriptor);
    if (descriptor.measure === "coulombic_efficiency") {
      return {
        color: ceColor(descriptor.sourceKey ?? "", colorKey),
        lineWidth: style.ce_line_width,
        lineDash: style.ce_line_dash,
        markerMode: style.ce_marker_mode,
        markerSymbol: style.ce_marker_symbol ?? "circle",
        markerSize: style.ce_marker_size,
        markerOpen: style.ce_marker_open,
        opacity: style.ce_opacity,
      };
    }
    const base = { ...lineAndMarkers(style), color: sampleColor(colorKey) };
    const lineDash = compact ? "solid" : style.line_dash;
    const markerSize = compact ? 3 : style.marker_size;
    if (descriptor.kind === "group") {
      return { ...base, lineWidth: compact ? 2 : style.line_width, lineDash, markerSize, opacity: 1 };
    }
    const grouped = descriptor.groupName !== null;
    return {
      ...base,
      lineWidth: compact ? 1.3 : grouped ? Math.max(1, style.line_width - 1.2) : style.line_width,
      lineDash,
      markerSize,
      opacity: compact ? 0.45 : grouped ? style.individual_opacity : 0.95,
    };
  };
}

export interface TimeCapacityBaseContext {
  /** More than one voltage channel: colour then identifies the channel, not the sample. */
  multipleChannels?: boolean;
  /** The derivative views draw discharge dashed. */
  phase?: string | null;
}

/** Time/Capacity: voltage channels, derivatives, stacked current and charge balance. */
export function timeCapacityBaseFor(
  style: PlotStyle,
  slots: ColorSlots,
  { multipleChannels = false, phase = null }: TimeCapacityBaseContext = {},
): SeriesBaseFor {
  const at = paletteAt(style);
  const sampleColor = (key: string) =>
    style.custom_colors[key] ?? at(slotPosition(slots, style.custom_colors, key));
  // One past the highest slot, not the number of samples: after a removal the slots have gaps, and
  // the voltage and current of one sample must not land on another sample's balance colour.
  const balanceSpan = 1 + Math.max(-1, ...Object.values(slots));
  return (descriptor) => {
    const colorKey = descriptorColorKey(descriptor);
    const own = style.custom_colors[descriptor.key];
    let color: string;
    if (descriptor.balanceRole) {
      const offset = descriptor.balanceRole === "current" ? 2 : descriptor.balanceRole === "voltage" ? 1 : 0;
      color = own ?? at((slots[colorKey] ?? 0) + offset * balanceSpan);
    } else if (descriptor.channel && multipleChannels) {
      color = own ?? style.custom_colors[colorKey] ?? at(timeCapacityVoltageChannelPaletteIndex(descriptor.channel));
    } else {
      color = own ?? sampleColor(colorKey);
    }
    return timeCapacitySeriesBaseStyle({
      ...lineAndMarkers(style),
      color,
      lineDash: phase === "discharge" ? "dash" : style.line_dash,
      opacity: 1,
    }, descriptor);
  };
}

/**
 * Steps, DCIR and Chargeability: one colour per line.
 *
 * `keys` is every line of the unfiltered result, so hidden and empty lines keep their position.
 */
export function lineBaseFor(style: PlotStyle, keys: readonly string[]): SeriesBaseFor {
  const at = paletteAt(style);
  const position = new Map<string, number>();
  for (const key of keys) if (!position.has(key)) position.set(key, position.size);
  return (descriptor) => ({
    ...lineAndMarkers(style),
    color: style.custom_colors[descriptor.key] ?? at(position.get(descriptor.key) ?? 0),
    opacity: style.individual_opacity,
  });
}

/** C-rate: one colour per Cell with a rate test, whatever is hidden. Cell keys sort by Cell ID. */
export function rateCapabilityBaseFor(style: PlotStyle, cellKeys: readonly string[]): SeriesBaseFor {
  const at = paletteAt(style);
  return (descriptor) => {
    const cellKey = descriptorColorKey(descriptor);
    return {
      ...lineAndMarkers(style),
      color: style.custom_colors[cellKey] ?? style.custom_colors[descriptor.key] ??
        at(Math.max(0, cellKeys.indexOf(cellKey))),
      opacity: style.individual_opacity,
    };
  };
}
