import { Group, Loader, Select, Stack, Switch, Text } from "@mantine/core";
import type { ReactNode } from "react";

import type { PlotAspectRatioKey, PlotExportFormat, PlotStyle } from "../../../../api";
import { DebouncedNumberInput } from "../../../../components/DebouncedInputs";
import { plotExportSizeProblem, type ExportPlan } from "./plotExport";
import { DEFAULT_PLOT_STYLE } from "./plotStyle";

// The image export controls and preview, shared by a plot's own export
// popover and the batch export of saved plots (Spec 125 D8).

export const ASPECT_RATIO_OPTIONS: { value: PlotAspectRatioKey; label: string }[] = [
  { value: "view", label: "Current view" },
  { value: "square", label: "1:1 square" },
  { value: "four_three", label: "4:3" },
  { value: "sixteen_nine", label: "16:9" },
  { value: "a4_landscape", label: "A4 landscape" },
  { value: "a4_portrait", label: "A4 portrait" },
  { value: "custom", label: "Custom" },
];

export const EXPORT_FORMAT_OPTIONS: { value: PlotExportFormat; label: string }[] = [
  { value: "png", label: "PNG" },
  { value: "svg", label: "SVG" },
  { value: "pdf", label: "PDF" },
];

export function ExportPreviewFrame({
  label,
  url,
  failure = null,
  footer,
}: {
  label: string;
  url: string | null;
  /** Why the preview could not be drawn, shown instead of the spinner. */
  failure?: string | null;
  footer?: ReactNode;
}) {
  return (
    <Stack gap={6}>
      <Text size="xs" fw={600} c="dimmed">
        {label}
      </Text>
      <div
        style={{
          border: "1px solid var(--mantine-color-gray-3)",
          borderRadius: 4,
          padding: 2,
          background: "repeating-conic-gradient(#f1f3f5 0% 25%, #ffffff 0% 50%) 50% / 12px 12px",
          minHeight: 220,
          height: 300,
          display: "flex",
          alignItems: "center",
          justifyContent: "center",
          overflow: "hidden",
        }}
      >
        {url ? (
          <img
            src={url}
            alt="Export preview"
            style={{ maxWidth: "100%", maxHeight: "100%", width: "auto", height: "auto", display: "block" }}
          />
        ) : failure ? (
          <Text size="xs" c="dimmed" ta="center" px="md" data-export-preview-failure>
            No preview: {failure}
          </Text>
        ) : (
          <Loader size={16} />
        )}
      </div>
      {footer}
      <Text size="10px" c="dimmed">
        The aspect ratio applies to the data rectangle; labels, margins, and outside legends are added around it.
      </Text>
    </Stack>
  );
}

export function exportPreviewLabel(format: PlotExportFormat, plan: ExportPlan): string {
  return format === "png"
    ? `Preview | ${Math.round(plan.pixelWidth)} x ${Math.round(plan.pixelHeight)} px`
    : "Preview | Vector output";
}

export function ImageExportSettingsFields({
  exportStyle,
  plan,
  onChange,
  disabled = false,
}: {
  exportStyle: PlotStyle;
  plan: ExportPlan;
  onChange: (edit: (next: PlotStyle) => void) => void;
  disabled?: boolean;
}) {
  const format = exportStyle.export_format ?? "png";
  const ppi = Math.max(36, exportStyle.export_ppi || DEFAULT_PLOT_STYLE.export_ppi);
  const sizeProblem = plotExportSizeProblem(format, plan);
  return (
    <Stack gap="xs">
      <Select
        label="Format"
        data={EXPORT_FORMAT_OPTIONS}
        value={format}
        disabled={disabled}
        comboboxProps={{ withinPortal: false }}
        onChange={(value) => value && onChange((next) => void (next.export_format = value as PlotExportFormat))}
      />
      <Select
        label="Aspect ratio"
        data={ASPECT_RATIO_OPTIONS}
        value={exportStyle.export_aspect_ratio}
        disabled={disabled}
        comboboxProps={{ withinPortal: false }}
        onChange={(value) =>
          value && onChange((next) => void (next.export_aspect_ratio = value as PlotAspectRatioKey))
        }
      />
      {format === "png" ? (
        <>
          <Group grow align="start">
            <DebouncedNumberInput
              label="Width (px)"
              min={320}
              step={100}
              disabled={disabled}
              value={plan.pixelWidth}
              error={sizeProblem ? true : undefined}
              onCommit={(value) => value !== null && onChange((next) => void (next.export_width = value))}
            />
            <DebouncedNumberInput
              label="Height (px)"
              min={240}
              step={100}
              disabled={disabled || exportStyle.export_aspect_ratio !== "custom"}
              value={plan.pixelHeight}
              error={sizeProblem && exportStyle.export_aspect_ratio === "custom" ? true : undefined}
              onCommit={(value) => value !== null && onChange((next) => void (next.export_height = value))}
            />
          </Group>
          {sizeProblem ? (
            <Text size="xs" c="red" role="alert" data-export-size-problem>
              Too large to draw: {sizeProblem}
            </Text>
          ) : null}
          <DebouncedNumberInput
            label="Print density (PPI)"
            description="Sets physical print size; it does not change the pixel dimensions above."
            min={36}
            max={1200}
            step={24}
            disabled={disabled}
            value={exportStyle.export_ppi}
            onCommit={(value) =>
              onChange((next) => void (next.export_ppi = value ?? DEFAULT_PLOT_STYLE.export_ppi))
            }
          />
          <Text size="10px" c="dimmed">
            Print size at {Math.round(ppi)} PPI: {((plan.pixelWidth / ppi) * 2.54).toFixed(1)} x{" "}
            {((plan.pixelHeight / ppi) * 2.54).toFixed(1)} cm
          </Text>
        </>
      ) : (
        <Text size="xs" c="dimmed">
          {format.toUpperCase()} is vector-based, so it has no pixel resolution or PPI setting. It can be resized
          without losing sharpness.
        </Text>
      )}
      {format === "png" && <Switch
        label="Transparent background"
        checked={exportStyle.export_transparent}
        disabled={disabled}
        onChange={({ currentTarget: { checked } }) => onChange((next) => void (next.export_transparent = checked))}
      />}
      <Switch
        label="Include title in figure"
        checked={exportStyle.export_include_title}
        disabled={disabled}
        onChange={({ currentTarget: { checked } }) => onChange((next) => void (next.export_include_title = checked))}
      />
    </Stack>
  );
}
