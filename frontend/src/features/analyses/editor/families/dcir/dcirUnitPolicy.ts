import type { DcirViewSpec, PlotReferenceBinding, PlotReferenceLine, PlotStyle } from "../../../../../api";

/**
 * Display-only DCIR unit (Spec 123 D4). The backend, caches and the computed
 * DCIR table always carry `dcir_mohm`; the plot divides by 1000 for ohms.
 */
export type DcirUnit = NonNullable<DcirViewSpec["unit"]>;

const MILLIOHMS_PER_UNIT: Record<DcirUnit, number> = { mohm: 1, ohm: 1000 };
const UNIT_SYMBOL: Record<DcirUnit, string> = { mohm: "mΩ", ohm: "Ω" };

/** Quantity key the DCIR y axis uses for reference-line bindings. */
export const DCIR_ABSOLUTE_REFERENCE_QUANTITY = "dcir:absolute";

/** Anything other than an explicit "ohm" (absent, legacy, malformed) is milliohms. */
export function dcirUnitOf(view: { unit?: unknown } | null | undefined): DcirUnit {
  return view?.unit === "ohm" ? "ohm" : "mohm";
}

export function dcirUnitSymbol(unit: DcirUnit): string {
  return UNIT_SYMBOL[unit];
}

/** The default y-axis label, also used for the subtitle and hover text. */
export function dcirQuantityLabel(quantity: DcirViewSpec["quantity"], unit: DcirUnit): string {
  return quantity === "relative" ? "DCIR change from first (%)" : `DCIR (${UNIT_SYMBOL[unit]})`;
}

/** Units of the DCIR y axis as reference lines bind to them. */
export function dcirAxisUnits(quantity: DcirViewSpec["quantity"], unit: DcirUnit): string {
  return quantity === "relative" ? "%" : UNIT_SYMBOL[unit];
}

/**
 * Convert one value between DCIR units. Rounded to 12 significant digits so a
 * round trip (12.3 mΩ → 0.0123 Ω → 12.3 mΩ) does not accumulate float noise.
 */
export function convertDcirValue(value: number, from: DcirUnit, to: DcirUnit): number {
  if (from === to || !Number.isFinite(value)) return value;
  const converted = (value * MILLIOHMS_PER_UNIT[from]) / MILLIOHMS_PER_UNIT[to];
  return converted === 0 ? 0 : Number(converted.toPrecision(12));
}

/** Scale the backend's milliohm series for display. Milliohms return the same array. */
export function dcirValuesInUnit(
  milliohms: readonly (number | null)[],
  unit: DcirUnit,
): (number | null)[] {
  if (unit === "mohm") return milliohms as (number | null)[];
  return milliohms.map((value) =>
    typeof value === "number" && Number.isFinite(value) ? convertDcirValue(value, "mohm", unit) : value,
  );
}

function convertAxisNumber(value: number | null | undefined, from: DcirUnit, to: DcirUnit) {
  return typeof value === "number" && Number.isFinite(value) ? convertDcirValue(value, from, to) : value;
}

function isAbsoluteBinding(binding: PlotReferenceBinding | undefined, unit: DcirUnit): boolean {
  return Boolean(
    binding &&
      binding.quantity === DCIR_ABSOLUTE_REFERENCE_QUANTITY &&
      binding.units === UNIT_SYMBOL[unit],
  );
}

function convertReferenceLine(line: PlotReferenceLine, from: DcirUnit, to: DcirUnit): PlotReferenceLine {
  const lineBound = isAbsoluteBinding(line.binding, from);
  const spanBound = isAbsoluteBinding(line.span?.binding, from);
  if (!lineBound && !spanBound) return line;
  return {
    ...line,
    ...(lineBound
      ? {
          binding: { ...line.binding, units: UNIT_SYMBOL[to] },
          position: convertDcirValue(line.position, from, to),
        }
      : {}),
    ...(spanBound
      ? {
          span: {
            ...line.span,
            binding: { ...line.span.binding, units: UNIT_SYMBOL[to] },
            min: convertDcirValue(line.span.min, from, to),
            max: convertDcirValue(line.span.max, from, to),
          },
        }
      : {}),
  };
}

/**
 * The DCIR tab style after switching the display unit, so the plot keeps the
 * same view: a stored y range and tick step convert when the absolute
 * quantity is shown, and reference lines bound to absolute DCIR in the old
 * unit move to the new one. Returns the same object when nothing changes.
 */
export function dcirStyleForUnitChange(
  style: PlotStyle,
  quantity: DcirViewSpec["quantity"],
  from: DcirUnit,
  to: DcirUnit,
): PlotStyle {
  if (from === to) return style;
  let changed = false;
  let yAxis = style.y_axis;
  if (quantity === "absolute" && yAxis) {
    const min = convertAxisNumber(yAxis.min, from, to);
    const max = convertAxisNumber(yAxis.max, from, to);
    const dtick = convertAxisNumber(yAxis.dtick, from, to);
    if (min !== yAxis.min || max !== yAxis.max || dtick !== yAxis.dtick) {
      yAxis = { ...yAxis, min: min ?? null, max: max ?? null, dtick: dtick ?? null };
      changed = true;
    }
  }
  let referenceLines = style.reference_lines;
  if (Array.isArray(referenceLines)) {
    const next = referenceLines.map((line) => convertReferenceLine(line, from, to));
    if (next.some((line, index) => line !== referenceLines![index])) {
      referenceLines = next;
      changed = true;
    }
  }
  return changed ? { ...style, y_axis: yAxis, reference_lines: referenceLines } : style;
}
