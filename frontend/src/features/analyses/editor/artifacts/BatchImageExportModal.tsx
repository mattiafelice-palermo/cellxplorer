import { ActionIcon, Alert, Button, Checkbox, Group, Modal, Progress, Stack, Text, Tooltip } from "@mantine/core";
import { notifications } from "@mantine/notifications";
import { IconChevronLeft, IconChevronRight } from "@tabler/icons-react";
import { useEffect, useMemo, useRef, useState } from "react";

import type { AnalysisSpec, AnalysisTabKey, PlotStyle, SavedAnalysisPlot } from "../../../../api";
import {
  downloadBlob,
  exportFigure,
  plotExportSizeProblem,
  renderPlotImage,
  resolveExportPlan,
  styledPlotExportPreview,
} from "../plotting/plotExport";
import { ExportPreviewFrame, exportPreviewLabel, ImageExportSettingsFields } from "../plotting/ImageExportControls";
import { presentationPlan } from "../plotting/presentationPlan";
import { normalizePlotStyle } from "../plotting/plotStyle";
import { PLOT_STYLE_FIELD_GROUPS } from "../plotting/plotStyleGroups";
import { buildStoredZip, storedZipSize, uniqueFileNamesFor, ZIP_MAX_BYTES } from "../plotting/storedZip";
import { specForSavedPlotView } from "../policies/analysisPlotPolicy";
import { savedPlotStyle } from "../policies/savedPlotStyleBatch";
import {
  buildSavedPlotExportSource,
  savedPlotEmptyReason,
  type SavedPlotExportSource,
} from "./savedPlotExportSource";

/** The image-export fields of a plot style; data-export fields are not touched. */
const IMAGE_EXPORT_FIELDS = (Object.keys(PLOT_STYLE_FIELD_GROUPS) as (keyof PlotStyle)[]).filter(
  (key) => PLOT_STYLE_FIELD_GROUPS[key] === "export" && String(key).startsWith("export_"),
);

function withExportSettings(style: PlotStyle, exportSettings: PlotStyle): PlotStyle {
  const next = { ...style } as Record<string, unknown>;
  for (const key of IMAGE_EXPORT_FIELDS) next[key] = (exportSettings as unknown as Record<string, unknown>)[key];
  return normalizePlotStyle(next as unknown as PlotStyle);
}

type Progress = { index: number; name: string };

/** A failed preview's reason, as the end of "No preview: …". */
function failureText(error: unknown): string {
  const message = error instanceof Error ? error.message.trim() : "";
  return message ? `the plot could not be drawn. ${message}` : "the plot could not be drawn.";
}

/**
 * Spec 125 D8: export the selected saved plots of one tab as images, one
 * file for one plot and one ZIP for several.
 */
export function BatchImageExportModal({
  opened,
  analysisId,
  analysisTitle,
  tab,
  tabLabel,
  baseSpec,
  plots,
  openPlotDirty,
  viewSize,
  onClose,
}: {
  opened: boolean;
  analysisId: number;
  analysisTitle: string;
  tab: AnalysisTabKey;
  tabLabel: string;
  baseSpec: AnalysisSpec;
  plots: SavedAnalysisPlot[];
  /** The open plot is among these and has unsaved edits, which are not exported. */
  openPlotDirty: string | null;
  /** The size of this tab's plot on screen: the layout reference of a single export. */
  viewSize: { width: number; height: number } | null;
  onClose: () => void;
}) {
  const [index, setIndex] = useState(0);
  const [useEach, setUseEach] = useState(false);
  const [common, setCommon] = useState<PlotStyle | null>(null);
  const [previewUrl, setPreviewUrl] = useState<string | null>(null);
  const [previewFailure, setPreviewFailure] = useState<string | null>(null);
  const [progress, setProgress] = useState<Progress | null>(null);
  const [currentSource, setCurrentSource] = useState<SavedPlotExportSource | null>(null);
  const cancelRef = useRef(false);
  const abortRef = useRef<AbortController | null>(null);
  const sourcesRef = useRef(new Map<string, Promise<SavedPlotExportSource>>());

  const plotIds = plots.map((plot) => plot.id).join("|");
  useEffect(() => {
    if (!opened) return;
    setIndex(0);
    setUseEach(false);
    setCommon(plots[0] ? normalizePlotStyle(savedPlotStyle(plots[0], tab)) : null);
    setPreviewUrl(null);
    setProgress(null);
    setCurrentSource(null);
    sourcesRef.current = new Map();
    // Only when the dialog opens or its plots change.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [opened, plotIds]);

  const plotStyleFor = (plot: SavedAnalysisPlot): PlotStyle => {
    const own = normalizePlotStyle(savedPlotStyle(plot, tab));
    return useEach || !common ? own : withExportSettings(own, common);
  };

  /** One computed figure per plot while the dialog is open, for the preview. */
  const previewSource = (plot: SavedAnalysisPlot): Promise<SavedPlotExportSource> => {
    let source = sourcesRef.current.get(plot.id);
    if (!source) {
      source = buildSavedPlotExportSource(analysisId, baseSpec, plot, null);
      source.catch(() => sourcesRef.current.delete(plot.id));
      sourcesRef.current.set(plot.id, source);
    }
    return source;
  };

  const current = plots[Math.min(index, plots.length - 1)];
  const currentStyle = current ? plotStyleFor(current) : null;
  const shownStyle = useEach ? currentStyle : common;
  // The plot in the preview, with the settings it will be exported with.
  const plan = useMemo(
    () => {
      if (!currentStyle) return null;
      const layout = currentSource?.layout ?? {};
      const original = resolveExportPlan(currentStyle, viewSize, layout);
      if (!currentSource) return original;
      const traces = currentStyle.export_format === "png" ? currentSource.pngTraces : currentSource.traces;
      return presentationPlan(traces, layout, currentStyle, original).plan;
    },
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [JSON.stringify(currentStyle), viewSize, currentSource],
  );
  const format = currentStyle?.export_format ?? "png";
  const previewSignature = JSON.stringify([current?.id, currentStyle]);

  useEffect(() => {
    if (!opened || !current || !currentStyle) return;
    let cancelled = false;
    setPreviewUrl(null);
    setPreviewFailure(null);
    const timer = window.setTimeout(() => {
      previewSource(current)
        .then(async (source) => {
          if (cancelled) return;
          setCurrentSource(source);
          if (source.traces.length === 0) {
            setPreviewFailure(savedPlotEmptyReason(specForSavedPlotView(baseSpec, current), current.tab, source));
            return;
          }
          const draw = (traces: Plotly.Data[]) =>
            styledPlotExportPreview(traces, source.layout, currentStyle, current.name, viewSize);
          let url: string | null;
          try {
            url = await draw(currentStyle.export_format === "png" ? source.pngTraces : source.traces);
          } catch (error) {
            if (currentStyle.export_format !== "png" || source.pngTraces === source.traces) throw error;
            // WebGL could not draw here; the vector traces show the same figure.
            console.warn("Saved plot preview: WebGL drawing failed, using vector traces.", error);
            url = await draw(source.traces);
          }
          if (cancelled) return;
          setPreviewUrl(url);
          setPreviewFailure(url ? null : savedPlotEmptyReason(specForSavedPlotView(baseSpec, current), current.tab, source));
        })
        .catch((error: unknown) => {
          console.error(`Saved plot preview failed for "${current.name}".`, error);
          if (!cancelled) setPreviewFailure(failureText(error));
        });
    }, 200);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [opened, previewSignature]);

  const step = (delta: number) => setIndex((value) => (value + delta + plots.length) % plots.length);
  const running = progress !== null;
  const commonSizeProblem = !useEach && plan ? plotExportSizeProblem(format, plan) : null;

  const close = () => {
    if (running) return;
    onClose();
  };

  const run = async () => {
    cancelRef.current = false;
    abortRef.current = new AbortController();
    const files: { name: string; extension: string; data: Uint8Array }[] = [];
    const failures: { name: string; message: string }[] = [];
    const overview: string[] = [];
    let bytes = 0;
    try {
      for (let i = 0; i < plots.length; i += 1) {
        if (cancelRef.current) return;
        const plot = plots[i];
        setProgress({ index: i, name: plot.name });
        try {
          const style = plotStyleFor(plot);
          const plotFormat = style.export_format ?? "png";
          const cached = await previewSource(plot);
          const plan = resolveExportPlan(style, viewSize, cached.layout);
          const problem = plotExportSizeProblem(plotFormat, plan);
          if (problem) throw new Error(`Too large to draw: ${problem}`);
          // Time/Capacity loads its full detail for this image's width.
          const source =
            plot.tab === "time_capacity"
              ? await buildSavedPlotExportSource(analysisId, baseSpec, plot, plan.pixelWidth, abortRef.current.signal)
              : cached;
          if (cancelRef.current) return;
          if (source.usedOverviewData) overview.push(plot.name);
          if (source.traces.length === 0) {
            const reason = savedPlotEmptyReason(specForSavedPlotView(baseSpec, plot), plot.tab, source);
            throw new Error(reason.charAt(0).toUpperCase() + reason.slice(1));
          }
          const figureOf = (traces: Plotly.Data[]) => exportFigure(traces, source.layout, style, plot.name, plan);
          let blob: Blob;
          try {
            blob = await renderPlotImage(
              figureOf(plotFormat === "png" ? source.pngTraces : source.traces),
              plotFormat,
              plan,
              style,
            );
          } catch (error) {
            if (plotFormat !== "png" || source.pngTraces === source.traces) throw error;
            // WebGL could not draw this image; the vector traces draw the same figure.
            console.warn(`Saved plot export: WebGL drawing failed for "${plot.name}", using vector traces.`, error);
            blob = await renderPlotImage(figureOf(source.traces), plotFormat, plan, style);
          }
          const data = new Uint8Array(await blob.arrayBuffer());
          bytes += data.length;
          if (bytes > ZIP_MAX_BYTES) throw new RangeError("The images add up to more than 4 GB, which one ZIP file cannot hold.");
          files.push({ name: plot.name, extension: plotFormat, data });
        } catch (error) {
          if (error instanceof RangeError) throw error;
          console.error(`Saved plot export failed for "${plot.name}".`, error);
          failures.push({ name: plot.name, message: error instanceof Error ? error.message : "Export failed." });
        }
      }
      if (cancelRef.current) return;
      if (files.length === 0) {
        notifications.show({
          color: "red",
          title: "No images were exported",
          message: failures.map((failure) => `${failure.name}: ${failure.message}`).join("\n"),
        });
        return;
      }
      const names = uniqueFileNamesFor(files.map(({ name, extension }) => ({ name, extension })));
      if (plots.length === 1) {
        const [file] = files;
        await downloadBlob(
          new Blob([file.data as BlobPart]),
          `${uniqueFileNamesFor([{ name: `${analysisTitle} - ${file.name}`, extension: file.extension }])[0]}`,
        );
      } else {
        const entries = files.map((file, i) => ({ name: names[i], data: file.data }));
        if (failures.length) {
          const report = failures.map((failure) => `${failure.name}: ${failure.message}`).join("\r\n");
          entries.push({ name: "export-errors.txt", data: new TextEncoder().encode(`${report}\r\n`) });
        }
        if (storedZipSize(entries.map((entry) => ({ name: entry.name, size: entry.data.length }))) > ZIP_MAX_BYTES) {
          throw new RangeError("The images add up to more than 4 GB, which one ZIP file cannot hold.");
        }
        const zipName = uniqueFileNamesFor([{ name: `${analysisTitle} - ${tabLabel} plots`, extension: "zip" }])[0];
        await downloadBlob(buildStoredZip(entries), zipName);
      }
      if (overview.length) {
        notifications.show({
          color: "yellow",
          message: `The full-detail data could not be loaded for ${overview.join(", ")}, so ${
            overview.length === 1 ? "its image uses" : "their images use"
          } the detail shown on screen.`,
        });
      }
      if (failures.length) {
        notifications.show({
          color: "yellow",
          title: `${failures.length} of ${plots.length} plots could not be exported`,
          message: `${failures.map((failure) => failure.name).join(", ")}. The ZIP's export-errors.txt says why.`,
        });
      }
      onClose();
    } catch (error) {
      notifications.show({
        color: "red",
        message: error instanceof Error ? error.message : "The images could not be exported.",
      });
    } finally {
      abortRef.current = null;
      setProgress(null);
    }
  };

  const count = plots.length;
  return (
    <Modal
      opened={opened}
      onClose={close}
      closeOnEscape={!running}
      closeOnClickOutside={!running}
      withCloseButton={!running}
      title={`Export ${count} saved plot${count === 1 ? "" : "s"} as images`}
      size="min(820px, calc(100vw - 32px))"
    >
      {current && shownStyle && plan ? (
        <Stack gap="sm" data-batch-image-export>
          <div
            style={{
              display: "grid",
              gridTemplateColumns: "repeat(auto-fit, minmax(min(300px, 100%), 1fr))",
              gap: 16,
              alignItems: "start",
            }}
          >
            <div
              tabIndex={0}
              aria-label="Export preview; use the left and right arrow keys to change plot"
              onKeyDown={(event) => {
                if (count < 2) return;
                if (event.key === "ArrowLeft") {
                  event.preventDefault();
                  step(-1);
                } else if (event.key === "ArrowRight") {
                  event.preventDefault();
                  step(1);
                }
              }}
              style={{ outlineOffset: 2 }}
            >
              <ExportPreviewFrame
                label={exportPreviewLabel(format, plan)}
                url={previewUrl}
                failure={previewFailure}
                footer={
                  <Group justify="center" gap={6} wrap="nowrap" data-batch-image-export-nav>
                    <ActionIcon
                      variant="default"
                      size="sm"
                      aria-label="Previous plot"
                      disabled={count < 2}
                      onClick={() => step(-1)}
                    >
                      <IconChevronLeft size={14} />
                    </ActionIcon>
                    <Text size="xs" c="dimmed" style={{ fontVariantNumeric: "tabular-nums", minWidth: 44 }} ta="center">
                      {index + 1} / {count}
                    </Text>
                    <ActionIcon
                      variant="default"
                      size="sm"
                      aria-label="Next plot"
                      disabled={count < 2}
                      onClick={() => step(1)}
                    >
                      <IconChevronRight size={14} />
                    </ActionIcon>
                    <Tooltip label={current.name} openDelay={400}>
                      <Text size="xs" fw={600} truncate style={{ maxWidth: 220 }}>
                        {current.name}
                      </Text>
                    </Tooltip>
                  </Group>
                }
              />
            </div>
            <Stack gap="xs">
              <Checkbox
                size="xs"
                label="Use each plot's own export settings"
                description={
                  useEach
                    ? "Each plot keeps the size and format saved with it. Shown: the plot in the preview."
                    : "The settings below apply to every plot. They are not saved into the plots."
                }
                checked={useEach}
                disabled={running}
                onChange={(event) => setUseEach(event.currentTarget.checked)}
              />
              <ImageExportSettingsFields
                exportStyle={shownStyle}
                plan={plan}
                disabled={useEach || running}
                onChange={(edit) =>
                  setCommon((value) => {
                    const next = normalizePlotStyle(value ?? shownStyle);
                    edit(next);
                    return next;
                  })
                }
              />
            </Stack>
          </div>
          {openPlotDirty ? (
            <Alert color="yellow" variant="light" p="xs">
              <Text size="xs">
                The open plot “{openPlotDirty}” has unsaved changes. Its saved version is exported.
              </Text>
            </Alert>
          ) : null}
          {progress ? (
            <Stack gap={4} role="status" aria-live="polite">
              <Text size="xs">
                Rendering {progress.index + 1} of {count}: {progress.name}
              </Text>
              <Progress value={(progress.index / count) * 100} size="sm" animated />
            </Stack>
          ) : null}
          <Group justify="space-between" gap="xs">
            <Text size="xs" c="dimmed">
              {count === 1 ? "Saved as one image file." : `Saved as one ZIP file with ${count} images.`}
            </Text>
            <Group gap="xs">
              {running ? (
                <Button
                  variant="default"
                  onClick={() => {
                    cancelRef.current = true;
                    abortRef.current?.abort();
                  }}
                >
                  Cancel
                </Button>
              ) : (
                <>
                  <Button variant="default" onClick={close}>
                    Close
                  </Button>
                  <Button loading={running} disabled={commonSizeProblem !== null} onClick={() => void run()}>
                    {count === 1 ? `Download ${format.toUpperCase()}` : `Export ${count} images`}
                  </Button>
                </>
              )}
            </Group>
          </Group>
        </Stack>
      ) : null}
    </Modal>
  );
}
