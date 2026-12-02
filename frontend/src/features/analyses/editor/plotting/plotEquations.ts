/**
 * Small structured-equation model for plot explainers (Spec 123 D6).
 *
 * Equations are authored as a typed tree and turned into a plain MathML
 * element description. `PlotEquationView` renders that description with
 * `React.createElement`, so markup is never built from HTML strings and no
 * math-typesetting dependency is needed: WebView2/Chromium renders native
 * MathML Core.
 */

export type EquationNode =
  | { kind: "identifier"; text: string }
  | { kind: "number"; text: string }
  | { kind: "operator"; text: string }
  | { kind: "text"; text: string }
  | { kind: "row"; children: EquationNode[] }
  | { kind: "fraction"; numerator: EquationNode; denominator: EquationNode }
  | { kind: "subscript"; base: EquationNode; subscript: EquationNode };

export interface PlotEquation {
  /** Plain-text reading of the equation, exposed as MathML alt text. */
  label: string;
  body: EquationNode;
}

// MathML Core operator spacing, stated explicitly so every operator is spaced
// the same way regardless of the engine's operator dictionary.
const RELATION_SPACE = "0.2778em";
const BINARY_SPACE = "0.2222em";

function operatorSpacing(text: string): Record<string, string> {
  const space = text === "=" || text === "≈" ? RELATION_SPACE
    : ["+", "−", "×", "÷", "·"].includes(text) ? BINARY_SPACE : null;
  return space ? { lspace: space, rspace: space } : {};
}

/** The MathML Core elements this builder emits. */
export type MathTag = "math" | "mrow" | "mi" | "mn" | "mo" | "mtext" | "mfrac" | "msub";

export interface MathElementTree {
  tag: MathTag;
  attributes: Record<string, string>;
  children: (MathElementTree | string)[];
}

// ---- Authoring helpers -----------------------------------------------------

/** A symbol such as CE, V or ΔV. Multi-letter identifiers render upright. */
export const mi = (text: string): EquationNode => ({ kind: "identifier", text });
export const mn = (text: string | number): EquationNode => ({ kind: "number", text: String(text) });
export const mo = (text: string): EquationNode => ({ kind: "operator", text });
/** A spelled-out quantity such as "discharge capacity" or a unit such as "(%)". */
export const mtext = (text: string): EquationNode => ({ kind: "text", text });
export const row = (...children: EquationNode[]): EquationNode => ({ kind: "row", children });
export const frac = (numerator: EquationNode, denominator: EquationNode): EquationNode => ({
  kind: "fraction",
  numerator,
  denominator,
});
export const sub = (base: EquationNode, subscript: EquationNode): EquationNode => ({
  kind: "subscript",
  base,
  subscript,
});
/** `( … )` with stretchy fence operators. */
export const paren = (...children: EquationNode[]): EquationNode => row(mo("("), ...children, mo(")"));
/** `left = right`, with the plain-text label used as alt text. */
export function equation(label: string, left: EquationNode, right: EquationNode): PlotEquation {
  return { label, body: row(left, mo("="), right) };
}

// ---- Tree builder ----------------------------------------------------------

function nodeTree(node: EquationNode): MathElementTree {
  switch (node.kind) {
    case "identifier":
      return { tag: "mi", attributes: {}, children: [node.text] };
    case "number":
      return { tag: "mn", attributes: {}, children: [node.text] };
    case "operator":
      return { tag: "mo", attributes: operatorSpacing(node.text), children: [node.text] };
    case "text":
      // A worded quantity is an upright identifier, not mtext: MathML Core
      // treats mtext as space-like, so a row of mtext, operator, mtext would
      // become one embellished operator and its operator would lose its spacing.
      return { tag: "mi", attributes: [...node.text.trim()].length === 1 ? { mathvariant: "normal" } : {}, children: [node.text] };
    case "row":
      return { tag: "mrow", attributes: {}, children: node.children.map(nodeTree) };
    case "fraction":
      return { tag: "mfrac", attributes: {}, children: [nodeTree(node.numerator), nodeTree(node.denominator)] };
    case "subscript":
      return { tag: "msub", attributes: {}, children: [nodeTree(node.base), nodeTree(node.subscript)] };
  }
}

/** The complete `<math>` element description for one equation. */
export function equationElementTree(
  value: PlotEquation,
  display: "block" | "inline" = "block",
): MathElementTree {
  return {
    tag: "math",
    attributes: { display, alttext: value.label },
    children: [nodeTree(value.body)],
  };
}
