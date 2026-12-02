import assert from "node:assert/strict";
import test from "node:test";

import {
  equation,
  equationElementTree,
  frac,
  mi,
  mn,
  mo,
  mtext,
  row,
  sub,
  type MathElementTree,
} from "../src/features/analyses/editor/plotting/plotEquations.ts";
import {
  getCycleQuantityExplainer,
  getDcirExplainer,
  getTimeCapacityExplainer,
} from "../src/features/analyses/editor/plotting/plotExplainers.ts";

const leaf = (tag: MathElementTree["tag"], text: string): MathElementTree => ({ tag, attributes: {}, children: [text] });
const op = (text: string, space: string): MathElementTree => ({ tag: "mo", attributes: { lspace: space, rspace: space }, children: [text] });

test("the builder turns a CE equation into a block MathML element tree", () => {
  const ce = equation(
    "CE (%) = discharge capacity / charge capacity × 100",
    row(mi("CE"), mtext(" (%)")),
    row(frac(mtext("discharge capacity"), mtext("charge capacity")), mo("×"), mn(100)),
  );

  assert.deepEqual(equationElementTree(ce), {
    tag: "math",
    attributes: { display: "block", alttext: "CE (%) = discharge capacity / charge capacity × 100" },
    children: [{
      tag: "mrow",
      attributes: {},
      children: [
        { tag: "mrow", attributes: {}, children: [leaf("mi", "CE"), leaf("mi", " (%)")] },
        op("=", "0.2778em"),
        {
          tag: "mrow",
          attributes: {},
          children: [
            { tag: "mfrac", attributes: {}, children: [leaf("mi", "discharge capacity"), leaf("mi", "charge capacity")] },
            op("×", "0.2222em"),
            leaf("mn", "100"),
          ],
        },
      ],
    }],
  });
});

test("worded quantities are upright identifiers, so an operator between them keeps its spacing", () => {
  // mtext is space-like in MathML Core: mtext, mo, mtext would form one embellished operator.
  const tree = equationElementTree(equation("a − b", mi("a"), row(mtext("charge in"), mo("−"), mtext("x"))));
  const right = (tree.children[0] as MathElementTree).children[2] as MathElementTree;
  assert.deepEqual(right.children, [
    leaf("mi", "charge in"),
    op("−", "0.2222em"),
    { tag: "mi", attributes: { mathvariant: "normal" }, children: ["x"] },
  ]);
});

test("subscripts become msub with base then subscript", () => {
  const tree = equationElementTree(equation("V ref", sub(mi("V"), mtext("ref")), mn(1)), "inline");
  assert.equal(tree.attributes.display, "inline");
  const body = tree.children[0] as MathElementTree;
  assert.deepEqual(body.children[0], { tag: "msub", attributes: {}, children: [leaf("mi", "V"), leaf("mi", "ref")] });
});

/** Every text leaf of a tree, so tests can check symbols without fixing the layout. */
function textOf(node: MathElementTree | string): string {
  return (typeof node === "string" ? node : node.children.map(textOf).join(" ")).replace(/\s+/g, " ");
}

test("equation explainers carry structured equations with proper symbols", () => {
  for (const quantity of ["coulombic_efficiency", "energy_efficiency", "voltaic_efficiency", "polarization", "polarization_pct", "capacity_retention", "cv_charge_fraction", "fec"]) {
    assert.ok(getCycleQuantityExplainer(quantity, false).equation, quantity);
  }
  // Definitions stay prose.
  assert.equal(getCycleQuantityExplainer("discharge_capacity", false).equation, undefined);
  assert.equal(getCycleQuantityExplainer("cv_reached", false).equation, undefined);

  const normalized = getCycleQuantityExplainer("discharge_capacity", true);
  assert.match(textOf(equationElementTree(normalized.equation!)), /active material mass/);

  const polarization = getCycleQuantityExplainer("polarization", false);
  assert.match(textOf(equationElementTree(polarization.equation!)), /ΔV = V charge − V discharge/);

  const balance = getTimeCapacityExplainer("time", "none", "charge_balance");
  assert.ok(balance.equation && balance.secondaryEquation);
  assert.match(balance.formulaNote ?? "", /first sample/);

  const cRate = getTimeCapacityExplainer("capacity_mah_g", "c_rate");
  assert.match(textOf(equationElementTree(cRate.equation!)), /mAh\/g/);
  assert.match(textOf(equationElementTree(cRate.secondaryEquation!)), /nominal capacity/);
  assert.equal(getTimeCapacityExplainer("time", "none").equation, undefined);
});

test("the DCIR explainer follows the display unit", () => {
  assert.match(textOf(equationElementTree(getDcirExplainer("absolute", "ohm").equation!)), /DCIR \(Ω\)/);
  assert.match(textOf(equationElementTree(getDcirExplainer("absolute", "mohm").equation!)), /DCIR \(mΩ\)/);
  assert.match(getDcirExplainer("relative", "ohm").equation!.label, /DCIR change \(%\)/);
});
