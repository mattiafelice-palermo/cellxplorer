import { Button, Checkbox, Group, Popover, Stack, Text } from "@mantine/core";

import {
  DEFAULT_PLOT_STYLE_GROUPS,
  PLOT_STYLE_GROUPS,
  plotStyleGroupsSummary,
  type PlotStyleGroupId,
} from "./plotStyleGroups";

/** Spec 125 D4: the list of style groups a preset or a copied style applies. */
export function PlotStyleGroupChecklist({
  value,
  onChange,
}: {
  value: ReadonlySet<PlotStyleGroupId>;
  onChange: (next: Set<PlotStyleGroupId>) => void;
}) {
  const isDefault =
    value.size === DEFAULT_PLOT_STYLE_GROUPS.size && [...value].every((id) => DEFAULT_PLOT_STYLE_GROUPS.has(id));
  return (
    <Stack gap={6}>
      {PLOT_STYLE_GROUPS.map((group) => (
        <Checkbox
          key={group.id}
          size="xs"
          label={group.label}
          description={group.description}
          checked={value.has(group.id)}
          onChange={(event) => {
            const next = new Set(value);
            if (event.currentTarget.checked) next.add(group.id);
            else next.delete(group.id);
            onChange(next);
          }}
        />
      ))}
      <Group justify="flex-end" gap="xs">
        <Button
          size="compact-xs"
          variant="subtle"
          disabled={isDefault}
          onClick={() => onChange(new Set(DEFAULT_PLOT_STYLE_GROUPS))}
        >
          Reset to default
        </Button>
      </Group>
    </Stack>
  );
}

/** A one-line summary of the chosen groups, with the checklist in a popover. */
export function PlotStyleGroupPicker({
  value,
  onChange,
}: {
  value: ReadonlySet<PlotStyleGroupId>;
  onChange: (next: Set<PlotStyleGroupId>) => void;
}) {
  return (
    <Group gap={4} wrap="nowrap" justify="space-between" data-plot-style-group-picker>
      <Text size="xs" c="dimmed" style={{ minWidth: 0 }}>
        Applies: {plotStyleGroupsSummary(value).replace(/^\w/, (letter) => letter.toLowerCase())}
      </Text>
      <Popover width={280} position="bottom-end" shadow="md" withinPortal>
        <Popover.Target>
          <Button size="compact-xs" variant="subtle" style={{ flexShrink: 0 }}>
            Choose…
          </Button>
        </Popover.Target>
        <Popover.Dropdown>
          <Text size="xs" fw={700} mb={6}>
            What the preset applies
          </Text>
          <PlotStyleGroupChecklist value={value} onChange={onChange} />
        </Popover.Dropdown>
      </Popover>
    </Group>
  );
}
