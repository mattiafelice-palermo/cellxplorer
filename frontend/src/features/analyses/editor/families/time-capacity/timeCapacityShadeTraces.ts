import type { PlotStyle, ShadeScale, TimeCapacityTrace } from "../../../../../api";
import { isCycleQuantity, isShadeCategory, seriesShadeScale, shadeEndpoints, shadeLabel, shadeMidpoint, shadePainter, sharedShadeDomains } from "../../plotting/seriesShades.ts";
import { plotlySafeText } from "../../policies/voltageChannelPolicy.ts";

type Value = number | null;
type Rows = number | readonly (number | null)[];
type SourceTrace = Partial<Plotly.ScatterData> & {
  x: Value[]; y: Value[];
  cellxplorer_analysis_sample?: unknown;
  cellxplorer_export_columns?: { header: string; values: unknown[] }[];
};
const finite = (v: unknown): v is number => typeof v === "number" && Number.isFinite(v);
const clamp = (x: number) => Math.max(0, Math.min(1, x));

export function shadeRamp(scale: ShadeScale, domain: [number, number], category: boolean,
  exactCycles = false, endpoints: readonly [string, string] = [scale.low_color, scale.high_color]) {
  const [lo, hi] = domain;
  const stepped = scale.mode === "intervals";
  const width = scale.interval > 0 ? scale.interval : 1;
  const paint = shadePainter(scale, endpoints, exactCycles);
  if (exactCycles) {
    // Address encountered cycles directly. A wide manual range (or sparse local
    // cycle IDs) must never allocate one entry per possible cycle.
    const last = stepped ? Math.floor((hi - lo) / width) : hi - lo;
    const band = (value: number) => {
      const offset = Math.max(0, Math.min(hi, value) - lo);
      return stepped ? Math.floor(offset / width) : offset;
    };
    const colorAtBand = (index: number) => paint(last > 0 ? clamp(index / last) : 0);
    const pointColor = (value: number) => colorAtBand(band(value));
    const colors = Array.from({ length: 9 }, (_, i) => pointColor(lo + (hi - lo) * i / 8));
    return { band, boundaries: [] as number[], colors, colorAtBand, pointColor };
  }
  // A continuously varying measured quantity can cross many colours on a
  // single edge. Bound that geometry independently of categorical cycle IDs.
  const bins = category ? Math.floor((hi - lo) / width) + 1 : Math.ceil((hi - lo) / width);
  const levels = hi === lo ? 1 : stepped ? Math.max(1, Math.min(96, bins)) : 32;
  const colors = Array.from({ length: levels }, (_, i) => paint(levels === 1 ? 0 : i / (levels - 1)));
  const boundaries = colors.slice(1).map((_, i) => {
    const fraction = (i + 0.5) / (levels - 1);
    return lo + (stepped && Number.isSafeInteger(bins) ? Math.ceil(fraction * (bins - 1)) * width : fraction * (hi - lo));
  });
  function band(value: number) {
    let left = 0, right = boundaries.length;
    while (left < right) {
      const mid = (left + right) >>> 1;
      if (value < boundaries[mid]) right = mid;
      else left = mid + 1;
    }
    return left;
  }
  const pointColor = (value: number) => stepped || lo === hi ? colors[band(value)] : paint(clamp((value - lo) / (hi - lo)));
  return { band, boundaries, colors, colorAtBand: (index: number) => colors[index], pointColor };
}

type Ramp = ReturnType<typeof shadeRamp>;
type Bucket = { x: Value[]; y: Value[]; trace: Plotly.Data; lastEdge: number };
type ScaleKey = { quantity: string; domain: [number, number]; ramp: Ramp; series?: string };
type FigureKey = { label: string; domain: [number, number]; colors: string[]; midpoint?: number; series?: string };

/** Keep the key above both y axes, in the same vector figure used for exports. */
export function withSeriesShadeKeys(layout: Partial<Plotly.Layout>, traces: Plotly.Data[]): Partial<Plotly.Layout> {
  const keys = traces.flatMap(t => {
    const key = (t as { cellxplorer_shade_key?: FigureKey }).cellxplorer_shade_key;
    return key ? [key] : [];
  });
  if (!keys.length) return layout;
  const rows = keys.slice(0, 4).map(({ label, domain, colors, series, midpoint = domain[0] + (domain[1] - domain[0]) / 2 }) => {
    const number = (v: number) => String(Number(v.toPrecision(4)));
    const swatch = (i: number) => `<span style="color:${colors[Math.round(i * (colors.length - 1) / 8)]}">■</span>`;
    const swatches = domain[0] === domain[1] ? swatch(0) :
      [0, 1, 2, 3].map(swatch).join("") + `  ${number(midpoint)}  ` + [5, 6, 7, 8].map(swatch).join("");
    const owner = series && (series.length > 24 ? series.slice(0, 10) + "…" + series.slice(-12) : series);
    return { text: `${plotlySafeText(label)}${owner ? " · " + plotlySafeText(owner) : ""}  ·  ${number(domain[0])}  ${swatches}  ${number(domain[1])}`,
      hovertext: series ? plotlySafeText(series) : undefined };
  });
  if (keys.length > rows.length) rows.push({ text: `+${keys.length - rows.length} other scales`, hovertext: undefined });
  const top = layout.margin?.t ?? 20;
  return { ...layout, margin: { ...layout.margin, t: top + 16 * rows.length },
    annotations: [...(layout.annotations ?? []), ...rows.map((row, i) => ({
      ...row, name: "cellxplorer-series-shades", xref: "paper" as const, yref: "paper" as const,
      x: 0, y: 1, xanchor: "left" as const, yanchor: "bottom" as const, yshift: top - 10 + i * 16,
      showarrow: false, align: "left" as const, font: { size: 11 },
    }))] };
}

/** The measured traces retain their exact rows for hover and data export.
 * Colour strokes contain drawing vertices only and share buckets across source/phase runs.
 */
export function timeCapacityShadeRenderer(style: PlotStyle, samples: TimeCapacityTrace[], exportColumns: boolean, dataOnly = false) {
  const measured: Plotly.Data[] = [];
  const buckets = new Map<string, Bucket>();
  const keys = new Map<string, ScaleKey>();
  const domains = sharedShadeDomains(samples);
  const legendKeys = new Set<string>();
  const breaksBySample = new Map(samples.map(sample => [sample, new Set(sample.source_boundary_indices)]));
  const unknownBySample = new Map(samples.map(sample => [sample, Object.fromEntries(
    Object.entries(sample.shade_unknown_before ?? {}).map(([q, rows]) => [q, new Set(rows)]))]));
  let edgeId = 0;

  function add(original: Plotly.Data, sample: TimeCapacityTrace, key: string, rows: Rows) {
    const choice = style.series_overrides?.[key]?.shades;
    if (!choice?.enabled) { measured.push(original); return; }
    const { quantity } = choice;
    const source = original as SourceTrace;
    const scale = seriesShadeScale(style, quantity, choice.scale);
    const domain = scale.range ?? domains[quantity];
    const projected = sample.shade_values?.[quantity];
    const useCountedCycles = quantity === "cycle" && !projected;
    const aligned = useCountedCycles ? sample.cycle : projected;
    if (!aligned) { measured.push(original); return; }
    const rowAt = (i: number) => typeof rows === "number" ? rows + i : rows[i];
    const values = source.x.map((_, i) => {
      const row = rowAt(i);
      if (row == null) return null;
      const value = aligned[row];
      if (useCountedCycles && (sample.display_only_cycle?.[row] || !finite(value) || value <= 0)) return null;
      return value ?? null;
    });
    const label = shadeLabel(quantity);
    const columns = exportColumns
      ? [...(source.cellxplorer_export_columns ?? []), { header: `${source.name} | ${label}`, values }] : undefined;
    if (dataOnly || !domain || (!sample.shade_domains?.[quantity] && !(useCountedCycles && values.some(finite)))) {
      measured.push({ ...source, cellxplorer_export_columns: columns } as Plotly.Data);
      return;
    }
    const baseColor = String(source.line?.color ?? "#868e96");
    const exactCycles = isCycleQuantity(quantity);
    const endpoints = shadeEndpoints(scale, baseColor, style.plot_bgcolor);
    const scaleId = JSON.stringify([quantity, scale, domain, endpoints, choice.scale ? key : null]);
    let keyInfo = keys.get(scaleId);
    const needsKey = !keyInfo;
    if (!keyInfo) {
      keyInfo = { quantity, domain, ramp: shadeRamp(scale, domain, isShadeCategory(quantity), exactCycles, endpoints),
        series: choice.scale || scale.palette === "series" ? String(source.name) : undefined };
      keys.set(scaleId, keyInfo);
    }
    const { ramp } = keyInfo;
    const markerMode = String(source.mode).includes("markers");
    const lineMode = String(source.mode).includes("lines");
    const fallbackOpacity = source.opacity ?? 1;
    const customdata = source.customdata as unknown[] | undefined;
    const scalarHover = source.hovertemplate?.toString().replaceAll("%{customdata}", "%{customdata[0]}");
    const hoverIndex = Array.isArray(customdata?.[0]) ? customdata[0].length : customdata ? 1 : 0;
    const hover = scalarHover?.replace("<extra>", `<br>${plotlySafeText(label)}: %{customdata[${hoverIndex}]}<extra>`);
    const measuredTrace = {
      ...source, legendgroup: key, showlegend: false, opacity: 1,
      line: { ...source.line, width: 0 },
      marker: markerMode ? { ...source.marker, color: values.map(v => finite(v) ? ramp.pointColor(v) : baseColor),
        opacity: values.map(v => finite(v) ? 1 : fallbackOpacity) } : source.marker,
      customdata: values.map((v, i) => {
        const previous = customdata?.[i];
        return [...(Array.isArray(previous) ? previous : customdata ? [previous] : []), v ?? "Unavailable"];
      }),
      hovertemplate: hover,
      cellxplorer_cycle_shading: undefined,
      cellxplorer_shade_key: needsKey ? { label, domain, colors: ramp.colors, midpoint: shadeMidpoint(quantity, domain), series: keyInfo.series } : undefined,
      cellxplorer_export_columns: columns,
    } as Plotly.Data;
    measured.push(measuredTrace);

    if (source.showlegend && !legendKeys.has(key)) {
      legendKeys.add(key);
      measured.push({
        x: [null], y: [null], name: source.name, legendrank: source.legendrank, legendgroup: key,
        showlegend: true, mode: source.mode, type: "scatter", hoverinfo: "skip",
        line: { ...source.line, color: ramp.colors[Math.floor(ramp.colors.length / 2)] },
        marker: { ...source.marker, color: ramp.colors[Math.floor(ramp.colors.length / 2)] },
        cellxplorer_analysis_sample: source.cellxplorer_analysis_sample, cellxplorer_shade_drawing: true,
      } as Plotly.Data);
    }
    if (!lineMode) return;
    const group = JSON.stringify([sample.cell_id, key, source.xaxis, source.yaxis, source.line?.dash, source.line?.width, source.line?.shape]);
    // Native one-colour traces carry both the measurements and the stroke on
    // half-cycle plots. Keep gaps and provenance on exactly the same rows.
    if (exactCycles) {
      const first = values.find(finite);
      const firstBand = first == null ? null : ramp.band(first);
      const sourceBreaks = breaksBySample.get(sample);
      const unknown = unknownBySample.get(sample)?.[quantity];
      const sameBand = first != null && values.every((v, i) => {
        if (!finite(source.x[i]) || !finite(source.y[i])) return true;
        if (!finite(v) || ramp.band(v) !== firstBand) return false;
        const row = rowAt(i);
        if (!i || row == null || !finite(source.x[i - 1]) || !finite(source.y[i - 1])) return true;
        return !sourceBreaks?.has(row) && !unknown?.has(row);
      });
      if (first != null && sameBand) {
        Object.assign(measuredTrace, { line: { ...source.line, color: ramp.pointColor(first) },
          cellxplorer_cycle_run: group });
        return;
      }
    }
    function stroke(b: number, edge: number, x0: number, y0: number, x1: number, y1: number) {
      const id = group + ":" + b;
      let bucket = buckets.get(id);
      if (!bucket) {
        const x: Value[] = [], y: Value[] = [];
        const trace = { x, y, legendgroup: key, showlegend: false, name: source.name, type: source.type,
          mode: "lines", connectgaps: false, xaxis: source.xaxis, yaxis: source.yaxis, hoverinfo: "skip",
          line: { ...source.line, color: b < 0 ? baseColor : ramp.colorAtBand(b) },
          opacity: b < 0 ? fallbackOpacity : 1, cellxplorer_analysis_sample: source.cellxplorer_analysis_sample,
          cellxplorer_cycle_stroke_group: exactCycles ? group : undefined,
          cellxplorer_shade_drawing: true } as Plotly.Data;
        bucket = { x, y, trace, lastEdge: -2 };
        buckets.set(id, bucket);
      }
      const n = bucket.x.length;
      if (!n || bucket.lastEdge !== edge - 1 || bucket.x[n - 1] !== x0 || bucket.y[n - 1] !== y0) {
        if (n) { bucket.x.push(null); bucket.y.push(null); }
        bucket.x.push(x0); bucket.y.push(y0);
      }
      bucket.x.push(x1); bucket.y.push(y1); bucket.lastEdge = edge;
    }
    ++edgeId; // every source trace starts a new polyline
    for (let i = 1; i < source.x.length; i++) {
      const edge = ++edgeId;
      const x0 = source.x[i - 1], x1 = source.x[i], y0 = source.y[i - 1], y1 = source.y[i];
      if (!finite(x0) || !finite(x1) || !finite(y0) || !finite(y1)) continue;
      const row = rowAt(i);
      if (row != null && breaksBySample.get(sample)?.has(row)) continue;
      const a = values[i - 1], b = values[i];
      if (!finite(a) || !finite(b) || (row != null && unknownBySample.get(sample)?.[quantity]?.has(row))) {
        stroke(-1, edge, x0, y0, x1, y1); continue;
      }
      const first = ramp.band(a), last = ramp.band(b);
      if (first === last || isShadeCategory(quantity) || (quantity === "half_cycle_mah" && b < a)) {
        stroke(first, edge, x0, y0, x1, y1); continue;
      }
      let px = x0, py = y0;
      const direction = last > first ? 1 : -1;
      for (let band = first; band !== last; band += direction) {
        const t = (ramp.boundaries[direction > 0 ? band : band - 1] - a) / (b - a);
        const step = source.line?.shape === "hv";
        const x = x0 + (x1 - x0) * (step ? Math.min(1, 2 * t) : t);
        const y = y0 + (y1 - y0) * (step ? Math.max(0, 2 * t - 1) : t);
        stroke(band, edge, px, py, x, y); px = x; py = y;
      }
      stroke(last, edge, px, py, x1, y1);
    }
  }

  function finish() {
    if (!keys.size || dataOnly) return measured;
    return [...measured, ...Array.from(buckets.values(), b => b.trace)];
  }
  return { add, finish };
}
