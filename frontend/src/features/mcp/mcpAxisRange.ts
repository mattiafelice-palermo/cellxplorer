/**
 * Spec 126.18 D4: points a drawn figure leaves outside an axis range.
 *
 * A figure the connection draws keeps the app's axis ranges, so a manual range can hide unusual
 * data (a single 0.16 V record in a 2.8–3.65 V curve). Nothing is filtered: this only counts, per
 * axis with an explicit range in the final layout, the finite points that fall outside it, so the
 * assistant is told instead of the point vanishing silently.
 */

export type OutsideAxisRange = {
  /** Plotly axis id: "x", "y", "y2", "x3"... */
  axis: string;
  title: string | null;
  range: [number, number];
  below: number;
  above: number;
  /** Lowest and highest outside value, in data units. */
  min: number;
  max: number;
  /** Names of the lines with outside points (at most 10). */
  lines: string[];
};

type TraceLike = {
  x?: ArrayLike<unknown> | null;
  y?: ArrayLike<unknown> | null;
  xaxis?: string;
  yaxis?: string;
  name?: string;
  visible?: boolean | "legendonly";
};

type AxisLike = { range?: unknown; autorange?: unknown; type?: unknown; title?: unknown };

const MAX_LINES = 10;

function layoutKey(axisId: string): string {
  const letter = axisId.charAt(0);
  const number = axisId.slice(1);
  return `${letter}axis${number === "1" ? "" : number}`;
}

function axisTitle(axis: AxisLike): string | null {
  const title = axis.title;
  if (typeof title === "string") return title || null;
  if (title && typeof title === "object" && typeof (title as { text?: unknown }).text === "string") {
    return (title as { text: string }).text || null;
  }
  return null;
}

/** The explicit range of an axis in data units, or null when Plotly ranges it automatically. */
function explicitRange(axis: AxisLike | undefined): [number, number] | null {
  if (!axis || axis.autorange === true || axis.autorange === "reversed") return null;
  const range = axis.range;
  if (!Array.isArray(range) || range.length !== 2) return null;
  let [a, b] = range.map(Number);
  if (!Number.isFinite(a) || !Number.isFinite(b)) return null;
  // A log axis states its range in log10 units.
  if (axis.type === "log") [a, b] = [10 ** a, 10 ** b];
  return a <= b ? [a, b] : [b, a];
}

export function pointsOutsideAxisRanges(figure: { data: unknown[]; layout: Record<string, unknown> }): OutsideAxisRange[] {
  const found = new Map<string, OutsideAxisRange & { names: Set<string> }>();
  for (const raw of figure.data) {
    const trace = raw as TraceLike;
    if (!trace || trace.visible === false || trace.visible === "legendonly") continue;
    for (const [letter, values] of [["x", trace.x], ["y", trace.y]] as const) {
      if (!values || typeof values.length !== "number") continue;
      const axisId = (letter === "x" ? trace.xaxis : trace.yaxis) || letter;
      const axis = figure.layout[layoutKey(axisId)] as AxisLike | undefined;
      const range = explicitRange(axis);
      if (range === null) continue;
      const [low, high] = range;
      for (let index = 0; index < values.length; index += 1) {
        const value = values[index];
        if (typeof value !== "number" || !Number.isFinite(value)) continue;
        if (value >= low && value <= high) continue;
        let entry = found.get(axisId);
        if (!entry) {
          entry = { axis: axisId, title: axisTitle(axis!), range, below: 0, above: 0, min: value, max: value, lines: [], names: new Set() };
          found.set(axisId, entry);
        }
        if (value < low) entry.below += 1;
        else entry.above += 1;
        entry.min = Math.min(entry.min, value);
        entry.max = Math.max(entry.max, value);
        if (trace.name && entry.names.size < MAX_LINES) entry.names.add(String(trace.name).slice(0, 200));
      }
    }
  }
  return [...found.values()]
    .map(({ names, ...entry }) => ({ ...entry, lines: [...names] }))
    .sort((a, b) => a.axis.localeCompare(b.axis));
}
