// Compare complete overviews only. A long, already cropped trace must neither
// suppress another Cell's update nor determine how far Extend moves the bound.
export type RangeSnapshot = {
  scope: string;
  revision: string;
  ends: Map<string, number>;
};

type Series = {
  cellxplorer_series?: string;
  legendgroup?: string;
  cellxplorer_analysis_sample?: { cell_id?: number };
  visible?: boolean | "legendonly";
  x?: ArrayLike<unknown>;
  y?: ArrayLike<unknown>;
};

export function seriesEnds(traces: readonly Series[]): Map<string, number> {
  const ends = new Map<string, number>();
  for (const trace of traces) {
    const { x, y, visible } = trace;
    const series = trace.cellxplorer_series ?? trace.legendgroup;
    if (!series || !x || !y || visible === false || visible === "legendonly") continue;
    const key = JSON.stringify([series, trace.cellxplorer_analysis_sample?.cell_id]);
    let end = ends.get(key) ?? -Infinity;
    for (let i = 0; i < x.length; ++i) {
      const value = x[i];
      if (typeof value === "number" && value > end && Number.isFinite(value) && Number.isFinite(y[i])) end = value;
    }
    if (Number.isFinite(end)) ends.set(key, end);
  }
  return ends;
}

export function hiddenGrowth(previous: RangeSnapshot | undefined, next: RangeSnapshot, limit: number | null) {
  if (!previous || previous.scope !== next.scope || previous.revision === next.revision ||
      limit === null || !Number.isFinite(limit)) return null;
  let target = limit;
  for (const [key, end] of next.ends) {
    const before = previous.ends.get(key);
    if (before !== undefined && end > before && end > target) target = end;
  }
  return target > limit ? target : null;
}

export function extendZoom(range: readonly number[], target: number, log: boolean) {
  const end = log ? Math.log10(target) : target;
  if (!Number.isFinite(end) || !Number.isFinite(range[0]) || !(end > range[1]) || range[0] >= range[1]) return null;
  return [range[0], end];
}
