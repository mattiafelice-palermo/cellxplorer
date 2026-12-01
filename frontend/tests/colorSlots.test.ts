import assert from "node:assert/strict";
import test from "node:test";

import {
  carryColorSlots, effectiveColorSlots, reconcileColorSlots, withColorSlots, type ColorSlots,
} from "../src/features/analyses/editor/plotting/colorSlots.ts";

const cell = (ref_id: number) => ({ kind: "cell" as const, ref_id });
const group = (ref_id: number) => ({ kind: "replicate_group" as const, ref_id });
const spec = (entries: ReturnType<typeof cell | typeof group>[], color_slots?: ColorSlots) =>
  ({ selection: { entries }, ...(color_slots ? { color_slots } : {}) });

test("first allocation follows selection order across Cells and groups", () => {
  assert.deepEqual(reconcileColorSlots(undefined, [cell(9), group(3), cell(3)]), { c9: 0, g3: 1, c3: 2 });
});

test("an unchanged map is returned by reference", () => {
  const slots = { c1: 0, c2: 5 };
  assert.equal(reconcileColorSlots(slots, [cell(1), cell(2)]), slots);
  assert.equal(reconcileColorSlots(slots, [cell(2), cell(1)]), slots, "reordering entries moves nothing");
  const complete = spec([cell(1), cell(2)], slots);
  assert.equal(withColorSlots(complete), complete);
});

test("removing the first, middle or last sample leaves the others' slots alone", () => {
  for (const removed of [1, 2, 3]) {
    const before = spec([cell(1), cell(2), cell(3)]);
    const after = spec([1, 2, 3].filter((id) => id !== removed).map(cell));
    carryColorSlots(before, after);
    const all = effectiveColorSlots(before);
    delete all["c" + removed];
    assert.deepEqual(after.color_slots, all);
  }
});

test("an added sample takes the lowest free slot, including one freed by a removal", () => {
  const start = spec([cell(1), cell(2), cell(3)]);
  const removed = spec([cell(1), cell(3)]);
  carryColorSlots(start, removed);
  const added = spec([cell(1), cell(3), cell(8)], removed.color_slots);
  carryColorSlots(removed, added);
  assert.deepEqual(added.color_slots, { c1: 0, c3: 2, c8: 1 });
  const again = spec([cell(1), cell(3), cell(8), group(1)], added.color_slots);
  carryColorSlots(added, again);
  assert.equal(again.color_slots!.g1, 3);
});

test("an edit that keeps membership writes nothing", () => {
  const next = spec([cell(1), cell(2)]);
  carryColorSlots(spec([cell(1), cell(2)]), next);
  assert.equal("color_slots" in next, false);
});

test("malformed, duplicate and stale values are repaired deterministically", () => {
  for (const malformed of [null, undefined, [], "c1", 3, true] as unknown as ColorSlots[]) {
    assert.deepEqual(reconcileColorSlots(malformed, [cell(4), cell(2)]), { c4: 0, c2: 1 });
    assert.deepEqual(withColorSlots(spec([cell(4)], malformed)).color_slots, { c4: 0 });
  }
  const broken = { c1: -1, c2: 1.5, c3: 0, c4: 0, c5: Number.NaN, c6: "2", gone: 4 } as unknown as ColorSlots;
  assert.deepEqual(
    reconcileColorSlots(broken, [1, 2, 3, 4, 5, 6].map(cell)),
    { c1: 1, c2: 2, c3: 0, c4: 3, c5: 4, c6: 5 },
  );
  assert.deepEqual(reconcileColorSlots({ constructor: 0 } as unknown as ColorSlots, [cell(1)]), { c1: 0 });
});

test("duplicate entries share one slot, and a Cell and a group with the same id do not", () => {
  assert.deepEqual(reconcileColorSlots(undefined, [cell(1), cell(1), group(1)]), { c1: 0, g1: 1 });
});

test("the derived map equals what the next save stores, without writing to the spec", () => {
  const opened = spec([group(4), cell(1)]);
  const derived = effectiveColorSlots(opened);
  assert.equal("color_slots" in opened, false, "opening must not dirty an analysis");
  const saved = withColorSlots(opened);
  assert.deepEqual(saved.color_slots, derived);
  assert.deepEqual(effectiveColorSlots(saved), derived);
});
