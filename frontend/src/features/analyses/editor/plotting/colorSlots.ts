/**
 * Which palette position each analysis sample owns (spec 120).
 *
 * A slot belongs to the sample for as long as it is in the analysis, so hiding, reordering or
 * removing another sample never changes its default colour. The map is analysis-wide. It lives
 * outside `selection`, which is part of every scientific cache identity, and outside `presentation`,
 * which is replaced whenever a saved plot opens.
 *
 * Pure by design — no React, no Plotly, no network.
 */
import type { AnalysisSpec, SelectionEntry } from "../../../../api";

export type ColorSlots = Record<string, number>;
type SlotSpec = { selection: Pick<AnalysisSpec["selection"], "entries">; color_slots?: ColorSlots };

/** `c12` for a Cell, `g3` for a replicate group: the key the trace builders already use. */
export function sampleSlotKey(entry: Pick<SelectionEntry, "kind" | "ref_id">): string {
  return `${entry.kind === "replicate_group" ? "g" : "c"}${entry.ref_id}`;
}

/**
 * Keep the slots of live samples and give each new one the lowest free slot, in entry order.
 *
 * A stored map that is not a plain object, and values that are not distinct non-negative integers,
 * count as unassigned; the first valid holder in entry order keeps a duplicated slot. Returns the
 * stored map itself when nothing changed.
 */
export function reconcileColorSlots(
  stored: ColorSlots | null | undefined,
  entries: readonly Pick<SelectionEntry, "kind" | "ref_id">[],
): ColorSlots {
  const current = stored && typeof stored === "object" && !Array.isArray(stored) ? stored : undefined;
  const keys = [...new Set(entries.map(sampleSlotKey))];
  const next = new Map<string, number>();
  const taken = new Set<number>();
  for (const key of keys) {
    const slot = current && Object.prototype.hasOwnProperty.call(current, key) ? current[key] : undefined;
    if (typeof slot !== "number" || !Number.isSafeInteger(slot) || slot < 0 || taken.has(slot)) continue;
    next.set(key, slot);
    taken.add(slot);
  }
  let free = 0;
  for (const key of keys) {
    if (next.has(key)) continue;
    while (taken.has(free)) free += 1;
    next.set(key, free);
    taken.add(free);
  }
  const unchanged = current !== undefined &&
    Object.keys(current).length === next.size &&
    [...next].every(([key, slot]) => current[key] === slot);
  return unchanged ? current : Object.fromEntries(keys.map((key) => [key, next.get(key)!]));
}

/** The complete map for a spec: what is stored, completed by the allocation rule. Never writes. */
export function effectiveColorSlots(spec: SlotSpec): ColorSlots {
  return reconcileColorSlots(spec.color_slots, spec.selection?.entries ?? []);
}

/** A spec about to be persisted, with its complete map. */
export function withColorSlots<T extends SlotSpec>(spec: T): T {
  const slots = effectiveColorSlots(spec);
  return slots === spec.color_slots ? spec : { ...spec, color_slots: slots };
}

/**
 * Carry slots across a membership edit, in place on `next`.
 *
 * Reconciling from the map *before* the edit is what fixes the remaining samples' slots when one is
 * removed from an analysis that has never stored a map.
 */
export function carryColorSlots(previous: SlotSpec, next: SlotSpec): void {
  const before = previous.selection.entries.map(sampleSlotKey);
  const after = next.selection.entries.map(sampleSlotKey);
  if (before.length === after.length && before.every((key, index) => key === after[index])) return;
  next.color_slots = reconcileColorSlots(effectiveColorSlots(previous), next.selection.entries);
}
