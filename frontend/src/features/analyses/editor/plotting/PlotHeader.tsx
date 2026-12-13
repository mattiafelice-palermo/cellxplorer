import { usePlotFamilyActivity } from "./plotFamilyActivity";
import { usePresentationExport, type ImageSource } from "./usePresentationExport";
import {
  ActionIcon,
  Badge,
  Box,
  Button,
  Divider,
  Group,
  Loader,
  Popover,
  Progress,
  Select,
  Stack,
  Switch,
  Modal,
  Text,
  TextInput,
  Tooltip,
} from "@mantine/core";
import {
  IconChevronDown,
  IconDownload,
  IconInfoCircle,
  IconPlus,
  IconTable,
} from "@tabler/icons-react";
import { useEffect, useRef, useState, type ReactNode } from "react";

import {
  type BackgroundJob,
  type PlotStyle,
} from "../../../../api";
import { DebouncedNumberInput } from "../../../../components/DebouncedInputs";
import { sanitizeExportFilename } from "../../../../exportFilenames";
import { normalizedRowStride, plotExportSizeProblem, resolveExportPlan } from "./plotExport";
import { ExportPreviewFrame, exportPreviewLabel, ImageExportSettingsFields } from "./ImageExportControls";
import { type PlotExplainer } from "./plotExplainers";
import { PlotEquationView } from "./PlotEquationView";
import { type PlotEquation } from "./plotEquations";
import { normalizePlotStyle } from "./plotStyle";

export type PlotDataExportScope = "full_series" | "plot_range";

function dataExportFormatLabel(format: PlotStyle["data_export_format"]): string {
  if (format === "xlsx") return "XLSX";
  if (format === "parquet") return "Parquet";
  return "CSV";
}

function exportFilenameBase(value: string): string {
  return value.replace(/\.(?:csv|xlsx|parquet|png|svg|pdf)$/i, "");
}

function filenameSuffixWidth(suffix: string): number {
  return Math.max(56, suffix.length * 8 + 18);
}

export function jobProgress(job: BackgroundJob | undefined): number {
  if (!job) return 0;
  if (job.total <= 0) return job.status === "completed" ? 100 : 0;
  return Math.max(0, Math.min(100, (job.completed / job.total) * 100));
}
export function ComputeProgress({ job, label }: { job: BackgroundJob | undefined; label: string }) {
  return (
    <Stack gap="xs" w={360} maw="80%">
      <Text size="sm" fw={600} ta="center">
        {job?.description || label}
      </Text>
      <Progress value={jobProgress(job)} animated={job?.status === "running"} />
      <Text size="xs" c="dimmed" ta="center">
        {job?.total ? `${job.completed} of ${job.total} cells` : "Preparing cached data"}
      </Text>
    </Stack>
  );
}

/** An equation (with its optional note) when present, otherwise the prose formula. */
function ExplainerFormula({
  formula,
  equation,
  note,
  mt,
}: {
  formula: string;
  equation?: PlotEquation;
  note?: string;
  mt?: number;
}) {
  if (!equation) {
    return (
      <Text size="sm" c="dimmed" mt={mt}>
        {formula}
      </Text>
    );
  }
  return (
    <Box mt={mt}>
      {/* A long fraction scrolls inside the popover instead of running past its edge. */}
      <Box fz="sm" style={{ overflowX: "auto", overflowY: "hidden" }}>
        <PlotEquationView equation={equation} />
      </Box>
      {note ? (
        <Text size="sm" c="dimmed">
          {note}
        </Text>
      ) : null}
    </Box>
  );
}

/** Subtle info button placed right after the plot subtitle it explains. */
function PlotExplainerButton({ explainer }: { explainer?: PlotExplainer }) {
  if (!explainer) return null;
  return (
    <Popover withinPortal position="bottom-start" shadow="md" width="min(460px, calc(100vw - 24px))">
      <Popover.Target>
        <Tooltip label="How this plot is calculated">
          <ActionIcon
            size="sm"
            variant="subtle"
            color="var(--mantine-primary-color-6)"
            aria-label="Plot explainer"
            style={{ verticalAlign: "middle", marginLeft: 4, marginTop: -2 }}
          >
            <IconInfoCircle size={15} />
          </ActionIcon>
        </Tooltip>
      </Popover.Target>
      <Popover.Dropdown>
        <Stack gap="xs">
          <div>
            <Text fw={800}>{explainer.title}</Text>
            <ExplainerFormula
              formula={explainer.formula}
              equation={explainer.equation}
              note={explainer.formulaNote}
            />
            {explainer.secondaryFormula && (
              <ExplainerFormula
                formula={explainer.secondaryFormula}
                equation={explainer.secondaryEquation}
                note={explainer.secondaryFormulaNote}
                mt={4}
              />
            )}
          </div>
          {explainer.requires.length > 0 && (
            <div>
              <Text size="xs" fw={800} tt="uppercase" c="dimmed" mb={4}>
                Requires
              </Text>
              <Group gap={6}>
                {explainer.requires.map((item) => (
                  <Badge key={item} size="sm" variant="light" color="var(--mantine-primary-color-6)">
                    {item}
                  </Badge>
                ))}
              </Group>
            </div>
          )}
          {explainer.notes.length > 0 && (
            <Stack gap={4}>
              <Text size="xs" fw={800} tt="uppercase" c="dimmed">
                Notes
              </Text>
              {explainer.notes.map((note) => (
                <Text key={note} size="sm">
                  {note}
                </Text>
              ))}
            </Stack>
          )}
        </Stack>
      </Popover.Dropdown>
    </Popover>
  );
}

export function PlotHeader({
  analysisTitle,
  plotName,
  titleNotice,
  subtitle,
  explainer,
  imageTraces,
  onEditLegend,
  pngTraces,
  loadDetail,
  onDataExport,
  dataExportScopeEnabled = false,
  style,
  viewSize,
  layout,
  canExport: dataReady = false,
  dataExporting = false,
  dataExportStatus,
  canPlotExport,
  edited = false,
  onNewPlot,
  newPlotEnabled = false,
  onUpdatePlot,
  updatePlotEnabled = false,
  updatePlotLabel = "Update",
}: {
  onEditLegend?: () => void;
  analysisTitle?: string;
  tabName?: string;
  plotName: string;
  titleNotice?: ReactNode;
  subtitle: string;
  quantityName?: string;
  xAxisName?: string;
  sampleSummary?: string;
  explainer?: PlotExplainer;

  onDataExport?: (
    baseName: string,
    exportStyle: PlotStyle,
    scope: PlotDataExportScope,
  ) => void;
  /** Time/Capacity can export either the full series or the current plot range. */
  dataExportScopeEnabled?: boolean;

  style?: PlotStyle;
  viewSize?: { width: number; height: number } | null;
  layout?: Partial<Plotly.Layout>;
  canExport?: boolean;
  /** A visible status for the asynchronous full-resolution data export. */
  dataExporting?: boolean;
  dataExportStatus?: string;
  /** Plot/image/vector export readiness; defaults to the data-export readiness. */
  canPlotExport?: boolean;
  /** Amber chip when the open saved plot has unsaved edits. */
  edited?: boolean;
  onNewPlot?: () => void;
  /** Green and clickable when the analysis has samples. */
  newPlotEnabled?: boolean;
  onUpdatePlot?: () => void;
  /** Amber/active when the open saved plot has unsaved edits, or when saving a draft. */
  updatePlotEnabled?: boolean;
  /** `Save as` for new drafts; `Update` for edited saved plots. */
  updatePlotLabel?: string;
} & ImageSource) {
  const persistedExportStyle = normalizePlotStyle(style);
  const persistedStyleSignature = JSON.stringify(persistedExportStyle);
  const [exportStyle, setExportStyleState] = useState<PlotStyle>(
    () => persistedExportStyle,
  );
  useEffect(() => {
    setExportStyleState(persistedExportStyle);
    // The signature changes only when the persisted style changes. Keeping the
    // normalized object out of the dependency list prevents local export
    // choices from being reset on every render.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [persistedStyleSignature]);
  const activity = usePlotFamilyActivity();
  const publishable = activity.enabled && activity.publishable !== false;
  const canExport = publishable && dataReady;
  const plotExportEnabled = publishable && (canPlotExport ?? dataReady);
  const selectedFormat = exportStyle.export_format ?? "png";
  const [exportPopoverOpen, setExportPopoverOpen] = useState(false);
  const [dataExportPopoverOpen, setDataExportPopoverOpen] = useState(false);
  const [dataExportScope, setDataExportScope] = useState<PlotDataExportScope>("full_series");
  const [previewUrl, setPreviewUrl] = useState<string | null>(null);
  const exportPreviewSignature = JSON.stringify(exportStyle);
  const image = usePresentationExport({ imageTraces, pngTraces, loadDetail }, layout ?? {}, exportStyle, plotName,
    resolveExportPlan(exportStyle, viewSize ?? null, layout ?? {}), plotExportEnabled);
  const { plan, preview: getExportPreview } = image;
  const [previewError, setPreviewError] = useState("");
  const busy = !!image.progress;
  const exportSizeProblem = plotExportSizeProblem(selectedFormat, plan);
  const setExportStyle = (fn: (style: PlotStyle) => void) => {
    setExportStyleState((current) => {
      const next = normalizePlotStyle(current);
      fn(next);
      return next;
    });
  };
  const defaultFilename = `${analysisTitle?.trim() || "Analysis"} - ${
    plotName === "Unsaved plot" || plotName === "New plot"
      ? subtitle || "Plot"
      : plotName
  }`;
  const defaultFilenameSignature = sanitizeExportFilename(defaultFilename, "plot");
  const [filename, setFilename] = useState(defaultFilenameSignature);
  const filenameEdited = useRef(false);
  useEffect(() => {
    if (!filenameEdited.current) setFilename(defaultFilenameSignature);
  }, [defaultFilenameSignature]);
  const renderedFilename = sanitizeExportFilename(filename, "plot");
  const exportPlot = () => {
    if (image.issue || exportSizeProblem) { setExportPopoverOpen(true); return; }
    void image.save(renderedFilename, false, () => setExportPopoverOpen(false));
  };
  const exportData = () => {
    if (!canExport) return;
    onDataExport?.(renderedFilename, exportStyle, dataExportScope);
    setDataExportPopoverOpen(false);
  };

  // live thumbnail of the actual export output (same figure, scaled down),
  // regenerated while the popover is open and settings change
  useEffect(() => {
    setPreviewUrl(null);
    setPreviewError("");
    if (!exportPopoverOpen || !getExportPreview || !plotExportEnabled || image.issue) return;
    let cancelled = false;
    const timer = window.setTimeout(() => {
      getExportPreview()
        .then((url) => {
          if (!cancelled) setPreviewUrl(url);
        })
        .catch((error: Error) => {
          if (!cancelled) { setPreviewUrl(null); setPreviewError(error.message); }
        });
    }, 250);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [
    exportPopoverOpen,
    exportPreviewSignature,
    image.choice,
    image.issue,
    imageTraces,
    plotExportEnabled,
    viewSize?.width,
    viewSize?.height,
  ]);

  useEffect(() => {
    if (plotExportEnabled) return;
    setPreviewUrl(null);
    setExportPopoverOpen(false);
  }, [plotExportEnabled]);

  return (
    <>
    {image.progress && image.progress.total > 0 && <Modal opened title="Preparing PNG files" onClose={image.cancel} size="sm">
      <Stack>
        <Text size="sm">{image.progress.done} of {image.progress.total} images</Text>
        <Progress value={100 * image.progress.done / image.progress.total} />
        <Button variant="default" onClick={image.cancel}>Cancel</Button>
      </Stack>
    </Modal>}
    <Group justify="space-between" mb="xs" align="start">
      <div>
        <Group gap={8} align="center" wrap="nowrap">
          <Text fw={800} size="lg">
            {plotName}
          </Text>
            {titleNotice}
          {edited ? (
            <Badge size="xs" variant="light" color="yellow">
              Edited
            </Badge>
          ) : null}
        </Group>
        <Text size="sm" c="dimmed" component="div">
          {subtitle}
          <PlotExplainerButton explainer={explainer} />
        </Text>
        {dataExporting ? (
          <Box mt={4} w="min(280px, 100%)" role="status" aria-live="polite" aria-busy="true">
            <Group gap={6} wrap="nowrap">
              <Loader size={13} type="dots" />
              <Text size="xs" c="dimmed">
                {dataExportStatus ?? "Preparing data export…"}
              </Text>
            </Group>
            <Progress value={100} striped animated size={3} mt={3} />
          </Box>
        ) : null}
      </div>
      <Group gap="xs" align="start">
        {onDataExport && style && (
          <Button.Group>
            <Button
              size="xs"
              variant="default"
              leftSection={<IconTable size={14} />}
              loading={dataExporting}
              disabled={!canExport}
              onClick={exportData}
            >
              {dataExportFormatLabel(exportStyle.data_export_format)}
            </Button>
            <Popover
              withinPortal
              position="bottom-end"
              shadow="md"
              width="min(540px, calc(100vw - 24px))"
              opened={dataExportPopoverOpen}
              onChange={setDataExportPopoverOpen}
            >
              <Popover.Target>
                <Button
                  size="xs"
                  variant="default"
                  px={6}
                  disabled={!canExport}
                  aria-label="Data export settings"
                  onClick={() => setDataExportPopoverOpen((open) => !open)}
                >
                  <IconChevronDown size={14} />
                </Button>
              </Popover.Target>
              <Popover.Dropdown>
                <Stack gap="xs">
                  <Select
                    label="Format"
                    data={[
                      { value: "csv", label: "CSV (text)" },
                      { value: "xlsx", label: "Excel (.xlsx)" },
                      { value: "parquet", label: "Parquet (.parquet)" },
                    ]}
                    value={exportStyle.data_export_format}
                    comboboxProps={{ withinPortal: false }}
                    onChange={(value) =>
                      value &&
                      setExportStyle(
                        (next) => void (next.data_export_format = value as PlotStyle["data_export_format"])
                      )
                    }
                  />
                  {dataExportScopeEnabled ? (
                    <Select
                      label="Data range"
                      data={[
                        { value: "full_series", label: "Full data series" },
                        { value: "plot_range", label: "Current range shown in plot" },
                      ]}
                      value={dataExportScope}
                      comboboxProps={{ withinPortal: false }}
                      onChange={(value) =>
                        value && setDataExportScope(value as PlotDataExportScope)
                      }
                    />
                  ) : null}
                  <Select
                    label="Numeric precision"
                    data={[
                      { value: "standard", label: "Standard (recommended)" },
                      { value: "full", label: "Full source precision" },
                    ]}
                    value={exportStyle.data_precision}
                    comboboxProps={{ withinPortal: false }}
                    onChange={(value) =>
                      value &&
                      setExportStyle(
                        (next) => void (next.data_precision = value as PlotStyle["data_precision"])
                      )
                    }
                  />
                  {dataExportScopeEnabled && (
                    <DebouncedNumberInput
                      label="Keep every Nth row"
                      description="1 keeps every recorded row. Each cell's first and last row are always kept."
                      min={1}
                      max={1000}
                      step={1}
                      allowDecimal={false}
                      value={normalizedRowStride(exportStyle.data_row_stride ?? 1)}
                      onCommit={(value) =>
                        value !== null &&
                        setExportStyle((next) => void (next.data_row_stride = normalizedRowStride(value)))
                      }
                    />
                  )}
                  {exportStyle.data_export_format === "csv" && (
                    <>
                      <Select
                        label="Decimal separator"
                        data={[
                          { value: "point", label: "Point (3.14)" },
                          { value: "comma", label: "Comma (3,14)" },
                        ]}
                        value={exportStyle.data_decimal_separator}
                        comboboxProps={{ withinPortal: false }}
                        onChange={(value) =>
                          value &&
                          setExportStyle((next) => {
                            next.data_decimal_separator = value as PlotStyle["data_decimal_separator"];
                            // comma decimals cannot share the comma delimiter
                            if (value === "comma" && next.data_delimiter === "comma") {
                              next.data_delimiter = "semicolon";
                            }
                          })
                        }
                      />
                      <Select
                        label="Column separator"
                        data={[
                          { value: "comma", label: "Comma  ," , disabled: exportStyle.data_decimal_separator === "comma" },
                          { value: "semicolon", label: "Semicolon  ;" },
                          { value: "tab", label: "Tab" },
                        ]}
                        value={exportStyle.data_delimiter}
                        comboboxProps={{ withinPortal: false }}
                        onChange={(value) =>
                          value &&
                          setExportStyle(
                            (next) => void (next.data_delimiter = value as PlotStyle["data_delimiter"])
                          )
                        }
                      />
                    </>
                  )}
                  <Divider />
                  <TextInput
                    label="Filename"
                    value={filename}
                    rightSection={
                      <Text size="xs" c="dimmed" style={{ pointerEvents: "none" }}>
                        .{exportStyle.data_export_format}
                      </Text>
                    }
                    rightSectionWidth={filenameSuffixWidth(`.${exportStyle.data_export_format}`)}
                    rightSectionPointerEvents="none"
                    styles={{
                      input: {
                        paddingRight: filenameSuffixWidth(`.${exportStyle.data_export_format}`) + 8,
                      },
                    }}
                    onChange={(event) => {
                      filenameEdited.current = true;
                      setFilename(exportFilenameBase(event.currentTarget.value));
                    }}
                  />
                  <Button
                    fullWidth
                    leftSection={<IconTable size={14} />}
                    disabled={!canExport}
                    onClick={exportData}
                  >
                    Download {dataExportFormatLabel(exportStyle.data_export_format)}
                  </Button>
                </Stack>
              </Popover.Dropdown>
            </Popover>
          </Button.Group>
        )}
        {imageTraces && (
          <Button.Group>
            <Button
              size="xs"
              variant="default"
              leftSection={<IconDownload size={14} />}
              disabled={!plotExportEnabled}
              loading={busy}
              onClick={exportPlot}
            >
              {selectedFormat.toUpperCase()}
            </Button>
            <Popover
              withinPortal
              position="bottom-end"
              shadow="md"
              width="min(760px, calc(100vw - 24px))"
              // Mantine popovers sit above modals. Hide the menu while the progress
              // dialog owns input, and keep the settings available after cancellation.
              opened={exportPopoverOpen && !busy}
              onChange={setExportPopoverOpen}
            >
              <Popover.Target>
                <Button
                  size="xs"
                  variant="default"
                  px={6}
                  disabled={!plotExportEnabled}
                  aria-label="Export settings"
                  onClick={() => setExportPopoverOpen((open) => !open)}
                >
                  <IconChevronDown size={14} />
                </Button>
              </Popover.Target>
              <Popover.Dropdown style={{ maxHeight: "85vh", overflowY: "auto" }}>
                <div
                  style={{
                    display: "grid",
                    gridTemplateColumns: getExportPreview
                      ? "repeat(auto-fit, minmax(min(300px, 100%), 1fr))"
                      : "1fr",
                    gap: 16,
                    alignItems: "start",
                  }}
                >
                  {getExportPreview && plotExportEnabled && (
                    <ExportPreviewFrame label={exportPreviewLabel(selectedFormat, plan)} url={previewUrl} failure={image.issue || previewError} />
                  )}
                  <ImageExportSettingsFields exportStyle={exportStyle} plan={plan} onChange={setExportStyle} disabled={busy} />
                    <Stack
                      gap="xs"
                      style={{ gridColumn: "1 / -1" }}
                    >
                      <Divider />
                      {image.crowded && <Stack gap={4}>
                        <Text size="sm" fw={600}>{image.matchLive
                          ? `Legend · ${image.count} entries`
                          : `${image.count} legend entries exceed the available space`}</Text>
                        <Group gap="xs">
                          {exportStyle.legend_mode === "outside" && <Button size="xs" variant={image.legend && !image.issue ? "filled" : "light"}
                            onClick={() => image.setChoice(image.matchLive ? "fit" : "expand")}>
                            {image.matchLive ? "Match live plot" : "Expand canvas to fit"}
                          </Button>}
                          {selectedFormat === "png" && <Button size="xs" variant={image.choice === "separate" ? "filled" : "light"}
                            onClick={() => image.setChoice("separate")}>Separate legend</Button>}
                          <Button size="xs" variant="subtle" onClick={() => { image.setChoice("fit"); setExportPopoverOpen(false); onEditLegend?.(); }}>Edit layout</Button>
                        </Group>
                      </Stack>}
                      <TextInput
                        label="Filename"
                        value={filename}
                        rightSection={
                          <Text size="xs" c="dimmed" style={{ pointerEvents: "none" }}>
                            .{image.separate ? "zip" : selectedFormat}
                          </Text>
                        }
                        rightSectionWidth={filenameSuffixWidth(`.${selectedFormat}`)}
                        rightSectionPointerEvents="none"
                        styles={{
                          input: {
                            paddingRight: filenameSuffixWidth(`.${selectedFormat}`) + 8,
                          },
                        }}
                        onChange={(event) => {
                          filenameEdited.current = true;
                          setFilename(exportFilenameBase(event.currentTarget.value));
                        }}
                      />
                      <Button
                        fullWidth
                        leftSection={<IconDownload size={14} />}
                        disabled={!plotExportEnabled || !!image.issue || busy || exportSizeProblem !== null}
                        onClick={exportPlot}
                      >
                        Download {image.separate ? "PNG + legend (.zip)" : selectedFormat.toUpperCase()}
                      </Button>
                      {selectedFormat === "png" && <>
                        <Text size="xs" fw={600} mt="xs">PNG layers</Text>
                        {image.legend?.outside && <Switch label="Reveal legend entries with their series"
                          checked={image.reveal} onChange={e => image.setReveal(e.currentTarget.checked)} />}
                        <Group justify="space-between">
                          <Text size="xs" c="dimmed">{image.seriesCount} series · {exportStyle.export_transparent ? "Transparent" : "Plot background"}</Text>
                          <Button variant="light" size="xs" disabled={!plotExportEnabled || busy || !image.seriesCount || !!image.issue || !!exportSizeProblem}
                            onClick={() => void image.save(renderedFilename, true, () => setExportPopoverOpen(false))}>Download PNG layers (.zip)</Button>
                        </Group>
                      </>}
                    </Stack>
                </div>
              </Popover.Dropdown>
            </Popover>
          </Button.Group>
        )}
        {onUpdatePlot ? (
          <Button
            size="xs"
            color="yellow"
            variant={updatePlotEnabled ? "filled" : "light"}
            disabled={!updatePlotEnabled}
            onClick={onUpdatePlot}
          >
            {updatePlotLabel}
          </Button>
        ) : null}
        {onNewPlot ? (
          <Button
            size="xs"
            color="var(--mantine-primary-color-6)"
            variant={newPlotEnabled ? "filled" : "light"}
            leftSection={<IconPlus size={14} />}
            disabled={!newPlotEnabled}
            onClick={onNewPlot}
          >
            New
          </Button>
        ) : null}
      </Group>
    </Group>
    </>
  );
}
