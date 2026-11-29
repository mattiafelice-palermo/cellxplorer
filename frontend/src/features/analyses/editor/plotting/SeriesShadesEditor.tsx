import { Box, ColorInput, Group, Input, NumberInput, Paper, SegmentedControl, Select, Stack, Switch, Text } from "@mantine/core";
import { useState } from "react";
import type { PlotStyle, SeriesShades, ShadeScale, TimeCapacityTrace } from "../../../../api";
import { DebouncedNumberInput } from "../../../../components/DebouncedInputs";
import { SHADE_LABELS, seriesShadeScale, shadeLabel, sharedShadeDomains } from "./seriesShades";

export function SeriesShadesEditor({ choice, style, samples, coordinate, mixedQuantity, mixedScale, onChoice, onShared }: {
  choice: SeriesShades; style: PlotStyle; samples: readonly TimeCapacityTrace[];
  coordinate?: string;
  mixedQuantity?: boolean;
  mixedScale?: boolean;
  onChoice: (choice: SeriesShades) => void; onShared: (q: string, scale: ShadeScale) => void;
}) {
  const q = choice.quantity;
  const scale = seriesShadeScale(style, q, choice.scale);
  const actual = sharedShadeDomains(samples)[q];
  const range = scale.range ?? actual;
  const options = [...new Set([...(coordinate ? [coordinate] : []), ...Object.keys(SHADE_LABELS), ...samples.flatMap(s => s.shade_recorded ?? []), q])];
  const patch = (change: Partial<ShadeScale>) => {
    const next = { ...scale, ...change };
    if (choice.scale) onChoice({ ...choice, scale: next });
    else onShared(q, next);
  };
  const hasResponse = samples.some(s => q in (s.shade_values ?? {}) || (q === "cycle" && s.segments !== undefined));
  const format = (n: number) => Number(n.toPrecision(5)).toString();
  const endpoint = (position: "low" | "high", label: string) => {
    const colorKey = position === "low" ? "low_color" : "high_color";
    const opacityKey = position === "low" ? "low_opacity" : "high_opacity";
    return <Group grow align="start" gap="xs">
      <ColorInput size="xs" label={label + " colour"} format="hex" value={scale[colorKey]}
        onChange={v => { if (/^#[0-9a-f]{6}$/i.test(v)) patch({ [colorKey]: v }); }} />
      <NumberInput size="xs" label={label + " opacity"} min={0} max={1} step={0.05} decimalScale={2}
        value={scale[opacityKey]} onChange={v => { if (typeof v === "number" && v >= 0 && v <= 1) patch({ [opacityKey]: v }); }} />
    </Group>;
  };
  const driver = <Select label="Shade by" size="xs" value={mixedQuantity ? null : q} placeholder="Mixed quantities"
    allowDeselect={false} searchable data={options.map(value => ({ value, label: shadeLabel(value) }))}
    onChange={value => value && onChoice({ enabled: true, quantity: value })} />;
  if (mixedQuantity || mixedScale) {
    return <Paper withBorder p="xs" radius="sm"><Stack gap="xs">
      {driver}
      {mixedQuantity ? <Text size="xs" c="dimmed">Choose a quantity to apply it to the selected series.</Text> :
        <Select size="xs" label="Scale" value={null} placeholder="Mixed scales"
          data={[{ value: "shared", label: "Use shared scale" }, { value: "own", label: "Override selected series" }]}
          onChange={v => v && onChoice({ ...choice, scale: v === "own" ? seriesShadeScale(style, q) : undefined })} />}
    </Stack></Paper>;
  }
  return <Paper withBorder p="xs" radius="sm"><Stack gap="xs">
    {driver}
    <Input.Wrapper label="Scale">
      <SegmentedControl fullWidth size="xs" aria-label="Shade scale" value={choice.scale ? "own" : "shared"}
        data={[{ value: "shared", label: "Shared" }, { value: "own", label: "Series override" }]}
        onChange={v => onChoice({ ...choice, scale: v === "own" ? { ...scale } : undefined })} />
    </Input.Wrapper>
    <Text size="xs" c="dimmed">{choice.scale ? "Edits apply to the selected series." : "Edits apply to every series sharing this quantity."}</Text>
    <Group grow gap="xs" align="end">
      <Select label="Progression" size="xs" value={scale.mode} allowDeselect={false}
        data={[{ value: "continuous", label: "Continuous" }, { value: "intervals", label: "Fixed intervals" }]}
        onChange={v => v && patch({ mode: v === "intervals" ? "intervals" : "continuous" })} />
      {scale.mode === "intervals" && <DebouncedNumberInput size="xs" label="Interval width" value={scale.interval}
        onCommit={v => { if (v != null && v > 0) patch({ interval: v }); }} />}
    </Group>
    {endpoint("low", "Low")}
    {endpoint("high", "High")}
    <Box h={7} aria-hidden style={{ borderRadius: 2, background: `linear-gradient(to right, ${scale.low_color}${alpha(scale.low_opacity)}, ${scale.high_color}${alpha(scale.high_opacity)})` }} />
    {range && <Group justify="space-between"><Text size="xs">{format(range[0])}</Text><Text size="xs">{format(range[1])}</Text></Group>}
    <Switch size="xs" label="Set range manually" checked={!!scale.range}
      onChange={e => patch({ range: e.currentTarget.checked ? [range?.[0] ?? 0, range && range[1] > range[0] ? range[1] : (range?.[0] ?? 0) + 1] : undefined })} />
    {scale.range ? <RangeInputs key={q} range={scale.range} onChange={v => patch({ range: v })} /> :
      <Text size="xs" c="dimmed">The range covers the complete records of the selected Cells.</Text>}
    {hasResponse && !actual && <Text size="xs" c="dimmed">{q === "estimated_soc_pct"
      ? "Enter starting SOC and a capacity reference in Time/Capacity settings."
      : "This quantity has no usable readings for these Cells."} The series uses its base colour where values are unavailable.</Text>}
  </Stack></Paper>;
}

const alpha = (v: number) => Math.round(255 * v).toString(16).padStart(2, "0");

function RangeInputs({ range, onChange }: { range: [number, number]; onChange: (v: [number, number]) => void }) {
  const [pending, setPending] = useState<[number | string, number | string] | null>(null);
  const values = pending ?? range;
  function edit(i: number, value: string | number) {
    const next: [number | string, number | string] = [...values];
    next[i] = value;
    if (typeof next[0] === "number" && typeof next[1] === "number" && next[1] > next[0]) {
      onChange([next[0], next[1]]); setPending(null);
    } else setPending(next);
  }
  return <Stack gap={2}><Group grow gap="xs">
    {["Minimum", "Maximum"].map((label, i) => <NumberInput key={label} size="xs" label={label}
      value={values[i]} onChange={v => edit(i, v)} />)}
  </Group>{pending && <Text size="xs" c="red">Maximum must be greater than minimum.</Text>}</Stack>;
}
