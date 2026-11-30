/** Render retained acquisition samples with the same colour strokes used by the editor and exports. */
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { timeCapacityShadeRenderer } from "../frontend/src/features/analyses/editor/families/time-capacity/timeCapacityShadeTraces.ts";
import { defaultShadeScale, isCycleQuantity } from "../frontend/src/features/analyses/editor/plotting/seriesShades.ts";
import type { PlotStyle, ShadeScale, TimeCapacityTrace } from "../frontend/src/api.ts";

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
      palette: "custom" as const,
      emphasis: isCycleQuantity(quantity) ? "late" as const : "linear" as const,
      low_color: "#8c357d",
      high_color: "#52bb85",
      low_opacity: 0.2,
      high_opacity: 0.8,
    };
    const base = "#687078";
    const fullDomain = view.domains[quantity];
    const custom: ShadeScale = { ...override, emphasis: "custom", midpoint_fraction: 1 / 3 };
    if (fullDomain && fullDomain[1] > fullDomain[0]) {
      const inset = (fullDomain[1] - fullDomain[0]) / 8;
      const trim = isCycleQuantity(quantity) ? Math.floor(inset) : inset;
      custom.range = [fullDomain[0] + trim, fullDomain[1] - trim];
    }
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
      ["custom", custom],
    ] as const) {
      const domain = series === "custom" && custom.range ? custom.range : fullDomain;
      const style = {
        plot_bgcolor: "#ffffff",
        shade_scales: { [quantity]: shared },
        series_overrides: {
          [series]: {
            shades: {
              enabled: true,
              quantity,
              ...(series === "shared" ? {} : { scale }),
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
          const rgba = String(color).match(/^rgba\(([\d.eE+-]+),([\d.eE+-]+),([\d.eE+-]+),([\d.eE+-]+)\)$/);
          assert.ok(rgba, `Unpainted ${quantity} value ${v}`);
          const exact = isCycleQuantity(quantity);
          const fraction = series === "custom" ? position ** (Math.log(0.5) / Math.log(1 / 3))
            : scale.emphasis === "late" ? position ** 2 : position;
          const tolerance =
            !exact && scale.mode === "intervals" && domain[1] - domain[0] >= 96
              ? 1 / 95
              : 1e-10;
          for (const [ch, start] of [1, 3, 5].entries()) {
            const highHex = scale.palette === "series" ? base : scale.high_color;
            const high = parseInt(highHex.slice(start, start + 2), 16);
            const low = scale.palette === "series"
              ? Math.round(255 + (high - 255) * 0.35)
              : parseInt(scale.low_color.slice(start, start + 2), 16);
            assert.ok(
              Math.abs(+rgba[ch + 1] - (low + (high - low) * fraction)) <=
                (exact ? 5.1e-8 : 0.501) + 255 * tolerance,
              `${quantity} value ${v}, ${series} channel ${ch}, colour ${color}`,
            );
          }
          assert.ok(
            Math.abs(
              +rgba[4] -
                (scale.low_opacity +
                  (scale.high_opacity - scale.low_opacity) * fraction),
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
      // With no measured driver the production renderer keeps the original
      // base-colour line. Include that real line in the evidence figure as well.
      const lines = traces.filter(
        (t) => t.mode.includes("lines") && t.line.width !== 0,
      );
      const vertices = new Map<string, Set<string>>();
      for (const t of lines) {
        for (let i = 0; i < t.x.length; i++) {
          if (t.x[i] === null || t.y[i] === null) continue;
          const key = [t.x[i], t.y[i]].join(",");
          if (!vertices.has(key)) vertices.set(key, new Set());
          vertices.get(key)!.add(t.line.color);
        }
      }
      for (const [i, run] of runs.entries()) {
        for (let j = 1; j < run.x.length; j++) {
          const before = [run.x[j - 1], run.y[j - 1]];
          const after = [run.x[j], run.y[j]];
          if (before.includes(null) || after.includes(null)) continue;
          const start = vertices.get(before.join(","));
          assert.ok(start && vertices.has(after.join(",")), "Missing measured line endpoint");
          const driver = run.shades[quantity];
          if (!domain || driver[j] === null || driver[j - 1] === null) {
            assert.ok(start.has(base), "Missing base colour for an unavailable driver");
          } else if (quantity === "cycle") {
            assert.ok(start.has(measured[i].marker.color[j - 1]), "Wrong cycle colour on a measured line");
          }
        }
      }
      if (series !== "custom") figures[quantity][series] = lines.map((t) => ({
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
