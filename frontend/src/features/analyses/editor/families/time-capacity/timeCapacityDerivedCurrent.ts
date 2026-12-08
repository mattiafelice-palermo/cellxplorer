/**
 * Display-only BioLogic CV current (Spec 131 Part A).
 *
 * Inside a constant-voltage hold the MPR records no current. The backend
 * derives the interval average 3600 × ΔQ/Δt from the instrument's own charge
 * increment and returns it as `derived_cv_current_ma`, row-aligned with the
 * recorded `current_ma` and never merged into it. These helpers keep the origin
 * label and unit conversion identical across the plot, its hover and the data
 * export.
 */

export const DERIVED_CV_CURRENT_LABEL = "CV current, interval average from ΔQ/Δt";

export type DerivedCurrentQuantity = "current_ma" | "current_density" | "c_rate";

type DerivedCurrentTrace = {
  derived_cv_current_ma?: (number | null)[];
  electrode_area_cm2?: number | null;
  nominal_capacity_mah?: number | null;
};

export function derivedCvCurrentUnit(quantity: DerivedCurrentQuantity): string {
  if (quantity === "current_density") return "mA/cm2";
  if (quantity === "c_rate") return "C";
  return "mA";
}

/** Column and axis title naming the origin and unit, e.g. "CV current, interval average from ΔQ/Δt (mA)". */
export function derivedCvCurrentLabel(quantity: DerivedCurrentQuantity): string {
  return `${DERIVED_CV_CURRENT_LABEL} (${derivedCvCurrentUnit(quantity)})`;
}

/** True when any derived value is finite, optionally only among `indices`. */
export function traceHasDerivedCvCurrent(
  trace: DerivedCurrentTrace,
  indices?: readonly number[] | null,
): boolean {
  const values = trace.derived_cv_current_ma;
  if (!Array.isArray(values)) return false;
  if (indices) return indices.some((index) => isFiniteNumber(values[index]));
  return values.some(isFiniteNumber);
}

/** Convert one derived mA value to the current panel's quantity, as recorded current is. */
export function convertDerivedCvCurrent(
  value: number | null | undefined,
  quantity: DerivedCurrentQuantity,
  area: number | null | undefined,
  nominal: number | null | undefined,
): number | null {
  if (!isFiniteNumber(value)) return null;
  if (quantity === "current_density") return area != null && area > 0 ? value / area : null;
  if (quantity === "c_rate") return nominal != null && nominal > 0 ? value / nominal : null;
  return value;
}

/** Derived values for export rows (`indices` null means every row). */
export function derivedCvCurrentValues(
  trace: DerivedCurrentTrace,
  quantity: DerivedCurrentQuantity,
  area: number | null | undefined,
  indices: readonly number[] | null,
): (number | null)[] {
  const values = trace.derived_cv_current_ma ?? [];
  const nominal = trace.nominal_capacity_mah ?? null;
  const rows = indices ?? values.map((_, index) => index);
  return rows.map((index) => convertDerivedCvCurrent(values[index], quantity, area, nominal));
}

function isFiniteNumber(value: number | null | undefined): value is number {
  return typeof value === "number" && Number.isFinite(value);
}
