import assert from "node:assert/strict";
import test from "node:test";

import type { PlotReferenceLine, PlotStyle } from "../src/api.ts";
import {
  convertDcirValue,
  dcirAxisUnits,
  dcirQuantityLabel,
  dcirStyleForUnitChange,
  dcirUnitOf,
  dcirValuesInUnit,
} from "../src/features/analyses/editor/families/dcir/dcirUnitPolicy.ts";

function referenceLine(overrides: Partial<PlotReferenceLine>): PlotReferenceLine {
  return {
    id: "r1",
    enabled: true,
    binding: { axis: "y", quantity: "dcir:absolute", units: "mΩ" },
    position: 42,
    span: { mode: "domain", binding: { axis: "x", quantity: "dcir:occurrence", units: "" }, min: 0, max: 1 },
    color: "#495057",
    opacity: 1,
    width: 1.5,
    dash: "dash",
    layer: "above",
    label: {} as PlotReferenceLine["label"],
    ...overrides,
  } as PlotReferenceLine;
}

function style(overrides: Partial<PlotStyle> = {}): PlotStyle {
  return {
    y_axis: { mode: "manual", min: 10, max: 250, tick_mode: "step", dtick: 20, tick_count: null, title_standoff: 0, tick_label_standoff: 0 },
    reference_lines: [],
    ...overrides,
  } as PlotStyle;
}

test("absent, legacy and malformed units read as milliohms", () => {
  assert.equal(dcirUnitOf(undefined), "mohm");
  assert.equal(dcirUnitOf({}), "mohm");
  assert.equal(dcirUnitOf({ unit: "kohm" }), "mohm");
  assert.equal(dcirUnitOf({ unit: "ohm" }), "ohm");
});

test("labels and reference-line units follow the unit only for absolute DCIR", () => {
  assert.equal(dcirQuantityLabel("absolute", "mohm"), "DCIR (mΩ)");
  assert.equal(dcirQuantityLabel("absolute", "ohm"), "DCIR (Ω)");
  assert.equal(dcirQuantityLabel("relative", "ohm"), "DCIR change from first (%)");
  assert.equal(dcirAxisUnits("absolute", "ohm"), "Ω");
  assert.equal(dcirAxisUnits("relative", "ohm"), "%");
});

test("values divide by 1000 for ohms without float noise and keep gaps", () => {
  const milliohms = [12.3, null, 0, 1500];
  assert.equal(dcirValuesInUnit(milliohms, "mohm"), milliohms);
  assert.deepEqual(dcirValuesInUnit(milliohms, "ohm"), [0.0123, null, 0, 1.5]);
  assert.equal(convertDcirValue(convertDcirValue(12.3, "mohm", "ohm"), "ohm", "mohm"), 12.3);
});

test("switching unit converts a manual y range, tick step and bound reference lines", () => {
  const bounded = referenceLine({
    id: "vertical",
    binding: { axis: "x", quantity: "dcir:occurrence", units: "" },
    position: 3,
    span: { mode: "bounded", binding: { axis: "y", quantity: "dcir:absolute", units: "mΩ" }, min: 20, max: 80 },
  });
  const other = referenceLine({ id: "pct", binding: { axis: "y", quantity: "dcir:relative", units: "%" }, position: 5 });
  const before = style({ reference_lines: [referenceLine({}), bounded, other] });
  const after = dcirStyleForUnitChange(before, "absolute", "mohm", "ohm");

  assert.deepEqual(
    [after.y_axis.mode, after.y_axis.min, after.y_axis.max, after.y_axis.dtick],
    ["manual", 0.01, 0.25, 0.02],
  );
  const [horizontal, vertical, untouched] = after.reference_lines!;
  assert.deepEqual([horizontal.position, horizontal.binding.units], [0.042, "Ω"]);
  assert.deepEqual([vertical.position, vertical.span.binding.units, vertical.span.min, vertical.span.max], [3, "Ω", 0.02, 0.08]);
  assert.equal(untouched, other);
  // The input is not mutated, and switching back restores the original view.
  assert.equal(before.y_axis.min, 10);
  const restored = dcirStyleForUnitChange(after, "absolute", "ohm", "mohm");
  assert.deepEqual([restored.y_axis.min, restored.y_axis.max, restored.y_axis.dtick], [10, 250, 20]);
  assert.equal(restored.reference_lines![0].position, 42);
});

test("the relative view keeps its % range and an unchanged style keeps its identity", () => {
  const relative = style({ reference_lines: [] });
  const switched = dcirStyleForUnitChange(relative, "relative", "mohm", "ohm");
  assert.equal(switched, relative);
  assert.equal(dcirStyleForUnitChange(relative, "absolute", "ohm", "ohm"), relative);
  const auto = style({ y_axis: { ...relative.y_axis, mode: "auto", min: null, max: null, dtick: null } });
  assert.equal(dcirStyleForUnitChange(auto, "absolute", "mohm", "ohm"), auto);
});
