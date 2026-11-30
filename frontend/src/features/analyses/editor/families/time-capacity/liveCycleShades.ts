type Coordinate = (number | null)[];
type CycleTrace = Partial<Plotly.ScatterData> & {
  x: Coordinate; y: Coordinate; customdata?: unknown[];
  uid?: string; meta?: unknown;
  cellxplorer_cycle_run?: string;
  cellxplorer_cycle_stroke_group?: string;
  cellxplorer_cycle_path_colors?: string[];
};

/** Only the mounted plot uses these batches. Portable figures, images and CSV
 * keep the self-contained native traces and their original measurement rows. */
export function liveCycleShadeTraces(data: Plotly.Data[]): Plotly.Data[] {
  const groups = new Map<string, CycleTrace[]>();
  const ordered: Array<CycleTrace | CycleTrace[]> = [];
  for (const item of data) {
    const trace = item as CycleTrace;
    let key: string;
    if (trace.cellxplorer_cycle_run && trace.mode === "lines") {
      key = JSON.stringify(["measured", trace.cellxplorer_cycle_run, trace.line?.color, trace.meta, trace.hovertemplate]);
    } else if (trace.cellxplorer_cycle_stroke_group) {
      key = JSON.stringify(["strokes", trace.cellxplorer_cycle_stroke_group, trace.opacity]);
    } else {
      ordered.push(trace);
      continue;
    }
    const group = groups.get(key);
    if (group) group.push(trace);
    else {
      const batch = [trace];
      groups.set(key, batch);
      ordered.push(batch);
    }
  }
  if (!groups.size) return data;
  const result: Plotly.Data[] = [];
  for (const group of ordered) {
    if (!Array.isArray(group)) {
      result.push(group);
      continue;
    }
    const first = group[0];
    const strokes = !!first.cellxplorer_cycle_stroke_group;
    if (group.length === 1 || (strokes && group.length < 8)) {
      result.push(...group);
      continue;
    }
    const x: Coordinate = [], y: Coordinate = [], hover: unknown[] = [], colors: string[] = [];
    for (const trace of group) {
      if (x.length) { x.push(null); y.push(null); if (!strokes) hover.push(null); }
      for (let i = 0; i < trace.x.length; i++) {
        x.push(trace.x[i]); y.push(trace.y[i]);
        if (!strokes) hover.push(trace.customdata?.[i]);
        else if (trace.x[i] != null && (i === 0 || trace.x[i - 1] == null)) colors.push(String(trace.line!.color));
      }
    }
    const combined = strokes ? {
      ...first, x, y, type: "scatter", uid: `cxcycle${result.length}`,
      cellxplorer_cycle_path_colors: colors,
    } : { ...first, x, y, customdata: hover };
    result.push(combined as Plotly.Data);
  }
  return result;
}

/** A native scatter batch draws one SVG path per null-separated run. Scope its
 * stroke colours to this plot, including paths recreated by a zoom or restyle.
 * Geometry, dash, width and trace visibility remain under Plotly's control. */
export function liveCycleShadeCss(scope: string, data: Plotly.Data[]): string {
  const rules: string[] = [];
  for (const item of data) {
    const { uid, cellxplorer_cycle_path_colors: colors } = item as CycleTrace;
    if (!colors || !uid || !/^cxcycle\d+$/.test(uid)) continue;
    const selector = `.${scope} .trace${uid} .lines > .js-line`;
    rules.push(`${selector}{stroke-opacity:1!important}`);
    colors.forEach((color, i) => {
      if (/^(?:#[\da-f]{3,8}|rgba?\([\d.e+,\s-]+\))$/i.test(color)) {
        rules.push(`${selector}:nth-of-type(${i + 1}){stroke:${color}!important}`);
      }
    });
  }
  return rules.join("\n");
}
