/** Undefined leaves the committed value alone. Null explicitly clears an optional field. */
export function numericDraft(
  draft: string,
  final: boolean,
  limits: { min?: number; max?: number; allowDecimal?: boolean; allowNegative?: boolean },
): number | null | undefined {
  if (draft === "") return final ? null : undefined;
  if (!/^-?(?:\d+(?:\.\d+)?|\.\d+)$/.test(draft)) return undefined;
  const n = Number(draft);
  if (!Number.isFinite(n) || (!final && Object.is(n, -0))) return undefined;
  if (limits.allowDecimal === false && !Number.isInteger(n)) return undefined;
  const min = limits.min ?? (limits.allowNegative === false ? 0 : -Infinity);
  const max = limits.max ?? Infinity;
  if (!final && (n < min || n > max)) return undefined;
  return Math.min(max, Math.max(min, n));
}
