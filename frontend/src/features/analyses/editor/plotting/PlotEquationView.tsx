import { createElement, type ReactNode } from "react";

import { equationElementTree, type MathElementTree, type PlotEquation } from "./plotEquations";

function renderTree(node: MathElementTree | string, key: number): ReactNode {
  if (typeof node === "string") return node;
  return createElement(
    node.tag,
    { key, ...node.attributes },
    ...node.children.map((child, index) => renderTree(child, index)),
  );
}

/**
 * Native MathML for an explainer equation. Elements come from
 * `React.createElement`, never from an HTML string; text inherits the
 * surrounding colour so it stays readable in both themes.
 */
export function PlotEquationView({ equation }: { equation: PlotEquation }) {
  const tree = equationElementTree(equation, "block");
  return createElement(
    tree.tag,
    {
      ...tree.attributes,
      style: { color: "inherit", fontSize: "1.05em", margin: "6px 0" },
    },
    ...tree.children.map((child, index) => renderTree(child, index)),
  );
}
