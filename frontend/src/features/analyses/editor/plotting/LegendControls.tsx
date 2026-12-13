import { Button, Group, SegmentedControl, Select, Switch, Text } from "@mantine/core";
import { DebouncedColorInput, DebouncedNumberInput } from "../../../../components/DebouncedInputs";
import type { PlotStyle } from "../../../../api";

export function LegendControls({ style: s, change, positions }: {
  style: PlotStyle;
  change: (fn: (style: PlotStyle) => void) => void;
  positions: readonly { label: string; value: PlotStyle["legend_inside_position"] }[];
}) {
  const put = <K extends keyof PlotStyle>(key: K, value: PlotStyle[K]) => change(next => { next[key] = value; });
  const number = (key: "legend_columns" | "legend_entry_width" | "legend_row_gap" | "legend_padding" | "legend_gap",
    label: string, max: number, min = 0, step = 1) =>
    <DebouncedNumberInput label={label} min={min} max={max} step={step} allowDecimal={false} value={s[key]}
      onCommit={v => put(key, Math.max(min, Math.min(max, v ?? min)))} />;
  return <>
    {s.legend_mode === "outside" ? (
      <Group grow>
        <Select label="Side" allowDeselect={false} value={s.legend_side}
          data={["Bottom", "Top", "Left", "Right"].map(label => ({ label, value: label.toLowerCase() }))}
          onChange={v => v && put("legend_side", v as PlotStyle["legend_side"])} />
        <Select label="Align" allowDeselect={false} value={s.legend_align}
          data={[{ value: "start", label: "Start" }, { value: "center", label: "Centre" }, { value: "end", label: "End" }]}
          onChange={v => v && put("legend_align", v as PlotStyle["legend_align"])} />
      </Group>
    ) : (
      <>
        <div role="group" aria-label="Legend position" style={{ display: "grid", gridTemplateColumns: "repeat(3, 1fr)", gap: 4 }}>
          {positions.slice(0, 9).map(({ label, value }, i) => (
            <Button key={value} aria-label={label} title={label} size="compact-sm"
              aria-pressed={s.legend_inside_position === value}
              variant={s.legend_inside_position === value ? "filled" : "default"}
              onClick={() => put("legend_inside_position", value)}>
              <svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true">
                {i === 4 ? <circle cx="8" cy="8" r="2" fill="currentColor" /> :
                  <path d="M8 13V3M4 7L8 3L12 7" fill="none" stroke="currentColor" strokeWidth="1.5"
                    strokeLinecap="round" strokeLinejoin="round" transform={`rotate(${[-45,0,45,-90,0,90,-135,180,135][i]} 8 8)`} />}
              </svg>
            </Button>
          ))}
        </div>
        <Group justify="space-between">
          <Button size="compact-xs" variant={s.legend_inside_position === "custom" ? "filled" : "light"}
            onClick={() => put("legend_inside_position", "custom")}>Custom</Button>
          <Button size="compact-xs" variant="subtle" onClick={() => change(next => {
            next.legend_inside_position = "bottom_center";
            next.legend_custom_x = next.legend_custom_y = 0.5;
          })}>Reset position</Button>
        </Group>
        {s.legend_inside_position === "custom" && <Group grow>
          {(["x", "y"] as const).map(axis => {
            const key = `legend_custom_${axis}` as const;
            return <DebouncedNumberInput key={axis} label={axis === "x" ? "X from left (%)" : "Y from bottom (%)"}
              min={0} max={100} step={1} value={Math.round(1000 * s[key]) / 10}
              onCommit={v => put(key, Math.max(0, Math.min(100, v ?? 50)) / 100)} />;
          })}
        </Group>}
        <Text size="xs" c="dimmed">Drag the legend to place it. Its edges stay inside the axes.</Text>
        <Group grow>
          <DebouncedColorInput label="Background" value={s.legend_bg}
            onCommit={v => /^#[0-9a-f]{6}$/i.test(v) && put("legend_bg", v)} />
          <DebouncedNumberInput label="Opacity" min={0} max={1} step={0.05} decimalScale={2}
            value={s.legend_opacity} onCommit={v => put("legend_opacity", v ?? 0.82)} />
        </Group>
        <Switch label="Legend border" checked={s.legend_border}
          onChange={({currentTarget: {checked}}) => put("legend_border", checked)} />
      </>
    )}
    <SegmentedControl size="xs" fullWidth value={s.legend_orientation}
      data={[{value: "auto", label: "Auto"}, {value: "h", label: "Horizontal"}, {value: "v", label: "Vertical"}]}
      onChange={value => put("legend_orientation", value as PlotStyle["legend_orientation"])} />
    <Group grow>
      {number("legend_columns", "Columns", 12)}
      {number("legend_entry_width", "Wrap at (px)", 600, 0, 20)}
    </Group>
    <Text size="xs" c="dimmed">Use 0 for automatic columns or label width.</Text>
    <Group grow>
      {number("legend_row_gap", "Row gap (px)", 32)}
      {number("legend_padding", "Padding (px)", 32)}
    </Group>
    <Group grow>
      <DebouncedNumberInput label="Legend font size" min={5} max={32} value={s.legend_font_size}
        onCommit={v => put("legend_font_size", v ?? 12)} />
      {s.legend_mode === "outside" && number("legend_gap", "Gap from axes (px)", 80, 8)}
    </Group>
  </>;
}
