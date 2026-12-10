/**
 * Spec 132.5: saved-plot image benchmark, run in the app's own page.
 *
 * Start the dev server against a DISPOSABLE data folder (never the real
 * library) and open ``/scripts/benchmark_plot_images.html?analysis=1`` (a blank
 * page, so the app's own background work does not run alongside), or in any
 * page of the dev server's console:
 *
 *   const bench = await import("/scripts/benchmark_plot_images.js");
 *   await bench.run({ analysisId: 1 });
 *
 * For every saved plot of the analysis and every point style ("none" = lines,
 * "points", "lines_points"), the figure is built as the saved-plot export
 * builds it, then its three images (portable SVG, row and hover thumbnails)
 * are made with Plotly's full export and with the app's path
 * (``fastPlotImages``, falling back to the export as the app does), after one
 * warm-up run each; times are the median of ``repeats`` runs. The result
 * lists the times and, per image, how many pixels differ from Plotly's export
 * and by how much at most (0-255). Thumbnails are compared before WebP
 * encoding (PNG is forced for the comparison, then restored).
 *
 * Only timings and pixel counts are returned: no names, paths or values.
 */

const ARTIFACTS = "/src/features/analyses/editor/artifacts";

function withPointStyle(spec, mode) {
  const copy = structuredClone(spec);
  const walk = (node) => {
    if (!node || typeof node !== "object") return;
    if ("marker_mode" in node) node.marker_mode = mode;
    if ("ce_marker_mode" in node) node.ce_marker_mode = mode;
    Object.values(node).forEach(walk);
  };
  walk(copy);
  return copy;
}

async function pixels(source, width, height, isSvg) {
  const url = isSvg ? URL.createObjectURL(new Blob([source], { type: "image/svg+xml" })) : source;
  try {
    const image = await new Promise((resolve, reject) => {
      const element = new Image();
      element.onload = () => resolve(element);
      element.onerror = reject;
      element.src = url;
    });
    const canvas = document.createElement("canvas");
    canvas.width = width;
    canvas.height = height;
    const context = canvas.getContext("2d");
    context.fillStyle = "#fff";
    context.fillRect(0, 0, width, height);
    context.drawImage(image, 0, 0, width, height);
    return context.getImageData(0, 0, width, height).data;
  } finally {
    if (isSvg) URL.revokeObjectURL(url);
  }
}

function difference(a, b) {
  let count = 0;
  let largest = 0;
  for (let index = 0; index < a.length; index += 4) {
    const delta = Math.max(
      Math.abs(a[index] - b[index]),
      Math.abs(a[index + 1] - b[index + 1]),
      Math.abs(a[index + 2] - b[index + 2]),
    );
    if (delta) {
      count += 1;
      largest = Math.max(largest, delta);
    }
  }
  return { pixels: count, largest };
}

export async function run({
  analysisId,
  modes = ["none", "points", "lines_points"],
  parity = true,
  repeats = 3,
} = {}) {
  const api = await import("/src/api.ts");
  const source = await import(`${ARTIFACTS}/savedPlotExportSource.ts`);
  const images = await import(`${ARTIFACTS}/plotImages.ts`);
  const fast = await import(`${ARTIFACTS}/fastPlotImages.ts`);
  const analysis = await api.get(`/api/analyses/${analysisId}`);

  async function plotlyExport(figure) {
    const svg = await images.portableSvg(figure);
    const row = await images.rasterThumbnail(svg, images.ROW_THUMBNAIL.width, images.ROW_THUMBNAIL.height, images.ROW_THUMBNAIL.fontFloor);
    const hoverSvg = await images.portableSvg(figure, { ...images.HOVER_SIZE, hideLegend: true });
    const hover = await images.rasterThumbnail(hoverSvg, images.HOVER_THUMBNAIL.width, images.HOVER_THUMBNAIL.height, images.HOVER_THUMBNAIL.fontFloor);
    return { svg, row, hover };
  }

  // As SavedPlotPreviews does it.
  async function appPath(figure) {
    const first = await fast.fastPlotImages(figure, images.PORTABLE_SIZE, images.ROW_THUMBNAIL, true).catch(() => null);
    let svg = first?.svg ?? null;
    let row = first?.thumbnail ?? null;
    if (!svg) {
      svg = await images.portableSvg(figure);
      row = row ?? (await images.rasterThumbnail(svg, images.ROW_THUMBNAIL.width, images.ROW_THUMBNAIL.height, images.ROW_THUMBNAIL.fontFloor));
    }
    const second = await fast.fastPlotImages(images.hoverFigure(figure), images.HOVER_SIZE, images.HOVER_THUMBNAIL, false).catch(() => null);
    const hover =
      second?.thumbnail ??
      (await images.rasterThumbnail(
        await images.portableSvg(figure, { ...images.HOVER_SIZE, hideLegend: true }),
        images.HOVER_THUMBNAIL.width, images.HOVER_THUMBNAIL.height, images.HOVER_THUMBNAIL.fontFloor,
      ));
    return { svg, row, hover, fast: Boolean(first), fastSvg: Boolean(first?.svg), fastHover: Boolean(second) };
  }

  const timed = async (work) => {
    const times = [];
    let value = null;
    for (let run = 0; run < repeats; run += 1) {
      const start = performance.now();
      value = await work();
      times.push(performance.now() - start);
    }
    times.sort((a, b) => a - b);
    return { value, ms: times[Math.floor(times.length / 2)] };
  };

  const results = [];
  for (const mode of modes) {
    const spec = withPointStyle(analysis.spec, mode);
    let exportMs = 0;
    let appMs = 0;
    const plots = [];
    for (const plot of spec.saved_plots ?? []) {
      const built = await source.buildSavedPlotExportSource(analysisId, spec, plot, null);
      const figure = JSON.parse(JSON.stringify({ data: built.traces, layout: { ...built.layout, autosize: true }, config: { displaylogo: false, responsive: true } }));
      delete figure.layout.width;
      const points = figure.data.reduce((sum, trace) => sum + (Array.isArray(trace.x) ? trace.x.length : 0), 0);
      // One warm-up run each, then the timed run.
      await plotlyExport(figure);
      await appPath(figure);
      const reference = await timed(() => plotlyExport(figure));
      const app = await timed(() => appPath(figure));
      exportMs += reference.ms;
      appMs += app.ms;
      const entry = {
        tab: plot.tab,
        points,
        exportMs: Math.round(reference.ms),
        appMs: Math.round(app.ms),
        fast: app.value.fast,
        fastSvg: app.value.fastSvg,
        fastHover: app.value.fastHover,
      };
      if (parity) {
        const original = HTMLCanvasElement.prototype.toDataURL;
        HTMLCanvasElement.prototype.toDataURL = function (_type, quality) {
          return original.call(this, "image/png", quality);
        };
        try {
          const a = await plotlyExport(figure);
          const b = await appPath(figure);
          entry.svg = difference(await pixels(a.svg, 1200, 720, true), await pixels(b.svg, 1200, 720, true));
          entry.row = difference(await pixels(a.row, 480, 288), await pixels(b.row, 480, 288));
          entry.hover = difference(await pixels(a.hover, 480, 360), await pixels(b.hover, 480, 360));
        } finally {
          HTMLCanvasElement.prototype.toDataURL = original;
        }
      }
      plots.push(entry);
    }
    results.push({ mode, plots: plots.length, exportMs: Math.round(exportMs), appMs: Math.round(appMs), detail: plots });
  }
  return results;
}
