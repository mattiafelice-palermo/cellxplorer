import { notifications } from "@mantine/notifications";
import { useEffect, useMemo, useRef, useState } from "react";
import type { PlotStyle } from "../../../../api";
import { downloadBlob, exportFigure, previewImage, renderPreparedImage, slugFilename, type ExportPlan } from "./plotExport";
import { prepareImage } from "./presentationImage";
import { presentationPlan, seriesLayers, type OverflowChoice } from "./presentationPlan";
import type { SeriesTrace } from "./legendPlan";
import { interactivePlotTraces } from "./plotRuntime";

export interface ImageSource {
  imageTraces?: Plotly.Data[];
  pngTraces?: Plotly.Data[];
  loadDetail?: (width: number) => Promise<Plotly.Data[] | null>;
}

export function usePresentationExport({ imageTraces, pngTraces, loadDetail }: ImageSource,
  layout: Partial<Plotly.Layout>, style: PlotStyle, plotName: string, original: ExportPlan, enabled: boolean) {
  const [choice, setChoice] = useState<OverflowChoice>("fit");
  const [reveal, setReveal] = useState(false);
  const [progress, setProgress] = useState<{ done: number; total: number } | null>(null);
  const job = useRef<AbortController | null>(null);
  const png = style.export_format === "png";
  const data = (png ? pngTraces : undefined) ?? imageTraces ?? [];
  const selected = png ? choice : choice === "separate" ? "fit" : choice;
  const resolved = useMemo(() => presentationPlan(data, layout, style, original, selected),
    [data, layout, style, JSON.stringify(original), selected]);
  const count = useMemo(() => seriesLayers(data as SeriesTrace[]).length, [data]);
  useEffect(() => { setChoice("fit"); }, [imageTraces, original.layoutWidth, original.layoutHeight, style.export_format]);
  useEffect(() => () => job.current?.abort(), []);
  const preview = imageTraces && enabled ? async () =>
    previewImage(exportFigure(data, layout, style, plotName, original), original, style, selected) : undefined;
  async function save(filename: string, layers: boolean, close: () => void) {
    if (!enabled || job.current || !count || resolved.issue) return;
    const controller = new AbortController();
    job.current = controller;
    setProgress({ done: 0, total: 0 });
    const check = () => controller.signal.throwIfAborted();
    try {
      const detail = await loadDetail?.(resolved.plan.pixelWidth);
      check();
      if (loadDetail && !detail) notifications.show({ color: "yellow",
        message: "Full detail was unavailable. The image uses the detail shown on screen." });
      const traces = detail ? (png ? interactivePlotTraces(detail) : detail) : data;
      const ready = prepareImage(exportFigure(traces, layout, style, plotName, original), original, style, png, selected);
      if (seriesLayers(traces as SeriesTrace[]).length !== count || ready.plan.pixelWidth !== resolved.plan.pixelWidth ||
          ready.plan.pixelHeight !== resolved.plan.pixelHeight) {
        throw new Error("The detailed series or dimensions changed. Refresh the plot and check the preview.");
      }
      const zip = layers || !!ready.separate;
      const blob = zip
        ? await (await import("./pngLayers")).buildPresentationZip(ready, style, layers, reveal,
          { signal: controller.signal, progress: (done, total) => setProgress({ done, total }) })
        : await renderPreparedImage(ready.figure, style.export_format, ready.plan, style, ready.legend);
      check();
      await downloadBlob(blob, slugFilename(filename) + (zip ? ".zip" : "." + style.export_format));
      close();
    } catch (e) {
      if (!controller.signal.aborted) notifications.show({ color: "red",
        message: e instanceof Error ? e.message : "Plot export failed." });
    } finally {
      job.current = null;
      setProgress(null);
    }
  }
  return { ...resolved, seriesCount: count, preview, choice: selected, setChoice, reveal, setReveal,
    save, progress, cancel: () => job.current?.abort() };
}
