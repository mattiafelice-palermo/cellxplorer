/** Render retained acquisition samples with the same colour strokes used by the editor and exports. */
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { timeCapacityShadeRenderer } from "../frontend/src/features/analyses/editor/families/time-capacity/timeCapacityShadeTraces.ts";
import { defaultShadeScale } from "../frontend/src/features/analyses/editor/plotting/seriesShades.ts";
import type { PlotStyle, TimeCapacityTrace } from "../frontend/src/api.ts";

type Value = number | null;
type Run = {
  phase: string;
  x: Value[];
  y: Value[];
  shades: Record<string, Value[]>;
};
type View = {
  runs: Run[];
  drivers: string[];
  domains: Record<string, [number, number]>;
};
const compact = (values: Value[]) =>
  values.map((v) => (v === null ? null : Number(v.toPrecision(7))));
const views = JSON.parse(readFileSync(0, "utf8")) as View[];
const results = views.map(({ runs, ...view }) => {
  type Stroke = { color: string; x: Value[]; y: Value[] };
  const figures: Record<string, Record<string, Stroke[]>> = {};
  const checks = view.drivers.map((quantity) => {
    figures[quantity] = {};
    const shared = {
      ...defaultShadeScale(quantity),
      low_opacity: 0.35,
      high_opacity: 0.95,
    };
    const override = {
      ...shared,
      low_color: "#8c357d",
      high_color: "#52bb85",
      low_opacity: 0.2,
      high_opacity: 0.8,
    };
    const base = "#687078";
    const domain = view.domains[quantity];
    const values = runs.flatMap((r) => r.shades[quantity]);
    const sample = {
      shade_values: { [quantity]: values },
      shade_domains: view.domains,
      source_boundary_indices: [],
    } as unknown as TimeCapacityTrace;
    let drawn = 0;
    const colours = new Set<string>();
    for (const [series, scale] of [
      ["shared", shared],
      ["override", override],
    ] as const) {
      const style = {
        shade_scales: { [quantity]: shared },
        series_overrides: {
          [series]: {
            shades: {
              enabled: true,
              quantity,
              ...(series === "override" ? { scale: override } : {}),
            },
          },
        },
      } as PlotStyle;
      const renderer = timeCapacityShadeRenderer(style, [sample], true);
      let row = 0;
      for (const run of runs) {
        renderer.add(
          {
            name: series,
            x: run.x,
            y: run.y,
            mode: "lines+markers",
            type: "scatter",
            line: { color: base },
            marker: { color: base },
          },
          sample,
          series,
          row,
        );
        row += run.x.length;
      }
      const traces = renderer.finish() as any[];
      const measured = traces.filter(
        (t) => t.cellxplorer_export_columns?.length,
      );
      assert.equal(measured.length, runs.length);
      for (const [i, trace] of measured.entries()) {
        const recorded = runs[i].shades[quantity];
        assert.deepEqual(trace.x, runs[i].x);
        assert.deepEqual(trace.y, runs[i].y);
        assert.deepEqual(
          trace.cellxplorer_export_columns.at(-1).values,
          recorded,
        );
        for (const [j, v] of recorded.entries()) {
          const color = Array.isArray(trace.marker.color)
            ? trace.marker.color[j]
            : trace.marker.color;
          if (v === null) {
            assert.equal(color, base);
            continue;
          }
          assert.ok(domain);
          const position =
            domain[0] === domain[1]
              ? 0
              : Math.max(
                  0,
                  Math.min(1, (v - domain[0]) / (domain[1] - domain[0])),
                );
          const rgba = String(color).match(
            /^rgba\((\d+),(\d+),(\d+),([\d.eE+-]+)\)$/,
          );
          assert.ok(rgba, `Unpainted ${quantity} value ${v}`);
          // The stroke renderer can use up to 96 discrete colours for long cycle histories.
          const tolerance =
            scale.mode === "intervals" && domain[1] - domain[0] >= 96
              ? 1 / 95
              : 1e-10;
          for (const [ch, start] of [1, 3, 5].entries()) {
            const low = parseInt(scale.low_color.slice(start, start + 2), 16);
            const high = parseInt(scale.high_color.slice(start, start + 2), 16);
            assert.ok(
              Math.abs(+rgba[ch + 1] - (low + (high - low) * position)) <=
                0.501 + 255 * tolerance,
              quantity,
            );
          }
          assert.ok(
            Math.abs(
              +rgba[4] -
                (scale.low_opacity +
                  (scale.high_opacity - scale.low_opacity) * position),
            ) <=
              tolerance + 1e-9,
          );
          if (
            series === "shared" &&
            trace.x[j] !== null &&
            trace.y[j] !== null
          ) {
            colours.add(color);
            drawn++;
          }
        }
      }
      figures[quantity][series] = traces
        .filter((t) => t.cellxplorer_shade_drawing)
        .map((t) => ({
          color: t.line.color,
          x: compact(t.x),
          y: compact(t.y),
        }));
    }
    return { quantity, points: drawn, colors: colours.size };
  });
  return { ...view, checks, figures };
});
process.stdout.write(JSON.stringify(results));
