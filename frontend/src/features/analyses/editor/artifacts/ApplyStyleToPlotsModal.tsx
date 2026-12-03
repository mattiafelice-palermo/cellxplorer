import { Button, Group, Modal, Select, Stack, Text } from "@mantine/core";
import { useQuery } from "@tanstack/react-query";
import { useEffect, useState } from "react";

import { get, type AnalysisTabKey, type PlotStyle, type PlotStylePresetSettings, type SavedAnalysisPlot } from "../../../../api";
import { normalizePlotStyle } from "../plotting/plotStyle";
import { DEFAULT_PLOT_STYLE_GROUPS, type PlotStyleGroupId } from "../plotting/plotStyleGroups";
import { PlotStyleGroupChecklist } from "../plotting/PlotStyleGroupPicker";

const OPEN_PLOT_SOURCE = "__open_plot__";

/**
 * Spec 125 D6: copy chosen style groups from a preset, or from the open plot,
 * into the selected saved plots of one tab.
 */
export function ApplyStyleToPlotsModal({
  opened,
  tab,
  targets,
  openPlot,
  onClose,
  onApply,
}: {
  opened: boolean;
  tab: AnalysisTabKey;
  targets: SavedAnalysisPlot[];
  /** The plot open on this tab, with its current (possibly unsaved) style. */
  openPlot: { name: string; style: PlotStyle } | null;
  onClose: () => void;
  onApply: (source: PlotStyle, groups: Set<PlotStyleGroupId>) => void;
}) {
  const presetQuery = useQuery({
    queryKey: ["plot-style-presets"],
    queryFn: () => get<PlotStylePresetSettings>("/api/settings/plot-style-presets"),
    staleTime: 5 * 60_000,
    enabled: opened,
  });
  const presets = (presetQuery.data?.presets ?? []).filter(
    (preset) => preset.plot_family === "all" || preset.plot_family === tab,
  );
  const [sourceId, setSourceId] = useState<string | null>(null);
  const [groups, setGroups] = useState<Set<PlotStyleGroupId>>(new Set(DEFAULT_PLOT_STYLE_GROUPS));
  useEffect(() => {
    if (!opened) return;
    setSourceId(openPlot ? OPEN_PLOT_SOURCE : null);
    setGroups(new Set(DEFAULT_PLOT_STYLE_GROUPS));
    // Only when the dialog opens: a live style edit must not reset the choice.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [opened]);

  const sourceStyle = (): PlotStyle | null => {
    if (sourceId === OPEN_PLOT_SOURCE) return openPlot?.style ?? null;
    const preset = presets.find((item) => item.id === sourceId);
    return preset ? normalizePlotStyle(preset.style) : null;
  };
  const data = [
    ...(openPlot ? [{ value: OPEN_PLOT_SOURCE, label: `The open plot: ${openPlot.name}` }] : []),
    ...presets.map((preset) => ({
      value: preset.id,
      label: `Preset: ${preset.name}${preset.is_default ? " (default)" : ""}`,
    })),
  ];
  const count = targets.length;

  return (
    <Modal
      opened={opened}
      onClose={onClose}
      title={`Apply a style to ${count} saved plot${count === 1 ? "" : "s"}`}
      size="md"
    >
      <Stack gap="sm">
        <Select
          label="Copy the style from"
          placeholder={presetQuery.isLoading ? "Loading presets…" : "Choose a preset or the open plot"}
          data={data}
          value={sourceId}
          onChange={setSourceId}
          nothingFoundMessage="No presets for this kind of plot"
          allowDeselect={false}
          comboboxProps={{ withinPortal: true }}
        />
        <div>
          <Text size="sm" fw={500} mb={6}>
            What to apply
          </Text>
          <PlotStyleGroupChecklist value={groups} onChange={setGroups} />
        </div>
        <Text size="xs" c="dimmed">
          Each plot keeps its own data, samples and series order. You can undo this for a few seconds afterwards.
        </Text>
        <Group justify="flex-end" gap="xs">
          <Button variant="default" onClick={onClose}>
            Cancel
          </Button>
          <Button
            disabled={!sourceId || groups.size === 0 || count === 0}
            onClick={() => {
              const style = sourceStyle();
              if (!style) return;
              onApply(style, groups);
            }}
          >
            Apply to {count} plot{count === 1 ? "" : "s"}
          </Button>
        </Group>
      </Stack>
    </Modal>
  );
}
