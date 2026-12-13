import { Button, ColorInput, ColorPicker, Group, Popover, Stack, Text, UnstyledButton } from "@mantine/core";
import { createContext, useContext, useLayoutEffect, useMemo, useState, type ReactNode } from "react";
import type { AnalysisSpec, AnalysisTabKey, PlotStyle } from "../../../../api";
import { writeScopedStyle } from "./plotStyle";
import { dashes, symbols } from "./legendSvg";
import { applySeriesOverridePatch, isSecondarySeries, resolveAllSeriesStyles,
  sampleSwatchRows, type SampleAppearance, type BaseSeriesStyle, type SeriesDescriptor } from "./seriesStyling";

export type Swatch = SampleAppearance & {
  key: string;
  label: string;
  secondary?: boolean;
  colors?: string[];
};

// Short patterns keep solid, dotted and dashed lines distinct in a 15 px swatch.
const compactDashes = { solid: undefined, dot: "1.5 2", dash: "4 2", longdash: "6 3" };

function SampleMark({ item, compact = false }: { item: Swatch; compact?: boolean }) {
  const { color, markerMode, markerOpen, markerSymbol, lineWidth, lineDash } = item;
  const path = symbols[markerSymbol] ?? "M-1,0A1,1 0 1,0 1,0A1,1 0 1,0 -1,0";
  const width = compact ? 15 : 30;
  const height = compact ? 14 : 18;
  const radius = compact ? Math.min(4.5, Math.max(2.5, item.markerSize / 2 + 0.8)) : 5;
  return <svg width={width} height={height} viewBox={"0 0 " + width + " " + height} aria-hidden>
    {item.colors && item.colors.length > 1 ? item.colors.map((fill, index, list) =>
      <rect key={index} x={index * 30 / list.length} y={7} width={30 / list.length} height={4} fill={fill} />
    ) : item.bar ? <rect x={width * 0.2} y={height / 2 - 5} width={width * 0.6} height={10} fill={color} /> : <>
      {markerMode !== "points" && <path d={compact ? "M0 7H15" : "M1 9H29"} stroke={color} strokeWidth={Math.min(4, Math.max(1, lineWidth))}
        strokeDasharray={compact ? compactDashes[lineDash] : dashes[lineDash]} />}
      {markerMode !== "none" && <path d={path} transform={"translate(" + width / 2 + " " + height / 2 + ") scale(" + radius + ")"}
        strokeWidth={1.4 / radius}
        stroke={color} fill={markerOpen ? "var(--mantine-color-body)" : color} />}
    </>}
  </svg>;
}

/** Mount a single picker on demand, even in a list of hundreds of samples. */
export function SeriesColour({ items, change, compact = false }: {
  compact?: boolean;
  items: Swatch[];
  change: (item: Swatch, color: string) => void;
}) {
  const [draft, setDraft] = useState<{ key: string; color: string } | null>(null);
  const item = draft ? items.find(row => row.key === draft.key) : items[0];
  useLayoutEffect(() => {
    if (!item && draft) setDraft(null);
  }, [item, draft]);
  if (!item) return null;
  const rows = compact ? sampleSwatchRows(items) : [items[0]];
  const target = <div style={{ flex: "none", display: "flex", flexDirection: "column", justifyContent: "center" }}
    onPointerDown={e => e.stopPropagation()} onDoubleClick={e => e.stopPropagation()}>
    {rows.map(row => (
      <UnstyledButton key={row.key} type="button" aria-label={"Change colour for " + row.label}
        title={(rows.length === 1 ? items : [row]).map(entry => entry.label + " · " + entry.color).join("\n")}
        style={{ display: "flex", alignItems: "center", justifyContent: "center",
          width: compact ? 19 : undefined, height: rows.length === 2 ? 15 : 22 }}
        onClick={e => {
          e.stopPropagation();
          setDraft(draft?.key === row.key ? null : { key: row.key, color: row.color });
        }}>
        <SampleMark item={row} compact={compact} />
      </UnstyledButton>
    ))}
  </div>;
  if (!draft) return target;
  const setColor = (color: string) => setDraft({ key: item.key, color });
  return <Popover opened onChange={open => { if (!open) setDraft(null); }} withArrow shadow="md" trapFocus
    position="bottom-start" width={252} withinPortal>
    <Popover.Target>{target}</Popover.Target>
    <Popover.Dropdown onClick={e => e.stopPropagation()} onPointerDown={e => e.stopPropagation()}
      onDoubleClick={e => e.stopPropagation()}>
      <Stack gap="xs">
        {items.length > 1 ? <Stack gap={2} style={{ maxHeight: 140, overflowY: "auto" }}>
          {items.map(row => <Button key={row.key} variant={row === item ? "light" : "subtle"}
            size="xs" justify="start" leftSection={<SampleMark item={row}/>} title={row.label}
            onClick={() => setDraft({ key: row.key, color: row.color })}>{row.label}</Button>)}
        </Stack> : <Text size="sm" fw={600} truncate title={item.label}>{item.label}</Text>}
        <ColorPicker fullWidth format="hex" value={draft.color} onChange={setColor} />
        <ColorInput aria-label="Hex colour" format="hex" value={draft.color} onChange={setColor} withPicker={false}/>
        <Group justify="end" gap={6}>
          <Button size="xs" variant="default" onClick={() => setDraft(null)}>Cancel</Button>
          <Button size="xs" disabled={!/^#[0-9a-f]{6}$/i.test(draft.color)}
            onClick={() => { change(item, draft.color); setDraft(null); }}>Apply</Button>
        </Group>
      </Stack>
    </Popover.Dropdown>
  </Popover>;
}

type Samples = Map<string, Swatch[]>;
type Published = { plotKey: string; samples: Samples; signature: string };
const Publisher = createContext<{ active: string; publish: (view: Published | null) => void } | null>(null);
const SampleData = createContext<{ key: string; samples: Samples; change: (item: Swatch, color: string) => void } | null>(null);

export function SampleStyleProvider({ active, scope, update, children }: {
  active: string;
  scope: AnalysisTabKey;
  update: (fn: (spec: AnalysisSpec) => void) => void;
  children: ReactNode;
}) {
  const [view, setView] = useState<Published | null>(null);
  const publisher = useMemo(() => ({ active, publish: (next: Published | null) =>
    setView(prev => prev?.plotKey === next?.plotKey && prev?.signature === next?.signature ? prev : next) }), [active]);
  const data = useMemo(() => view && view.plotKey === active ? {
    key: active, samples: view.samples,
    change: (item: Swatch, color: string) => update(spec => writeScopedStyle(spec, scope, style => {
      style.series_overrides = applySeriesOverridePatch(style.series_overrides ?? {}, [item.key],
        { color, ...(item.secondary ? { link_color: false } : {}) });
    })),
  } : null, [active, scope, update, view]);
  return <Publisher.Provider value={publisher}><SampleData.Provider value={data}>{children}</SampleData.Provider></Publisher.Provider>;
}

export function SampleSwatch({ id, group }: { id: string; group?: string }) {
  const data = useContext(SampleData);
  const items = data?.samples.get(id) ?? (group && data?.samples.get(group));
  return data && items ? <SeriesColour compact key={data.key} items={items} change={data.change} /> : null;
}

// Reuse the active plot's Series appearance descriptors. Never guess a colour
// from display order or let a preloaded, hidden plot publish into this list.
export function useSampleSwatches(plotKey: string | undefined, descriptors: SeriesDescriptor[],
  baseFor: (d: SeriesDescriptor) => BaseSeriesStyle, style: PlotStyle, bar: boolean) {
  const target = useContext(Publisher);
  useLayoutEffect(() => {
    if (!target || !plotKey || target.active !== plotKey) return;
    const resolved = resolveAllSeriesStyles({ descriptors, baseFor, rules: style.series_rules,
      overrides: style.series_overrides, linkSecondaryColors: style.link_secondary_colors ?? false });
    const samples: Samples = new Map();
    for (const descriptor of descriptors) {
      const row = resolved.get(descriptor.key);
      if (!row || row.hidden) continue;
      const owner = descriptor.sampleKey ?? descriptor.sourceKey ?? descriptor.key;
      const list = samples.get(owner) ?? [];
      const { color, lineDash, lineWidth, markerMode, markerSymbol, markerSize, markerOpen } = row;
      list.push({ key: descriptor.key, label: descriptor.listLabel ?? row.name ?? descriptor.label, color,
        lineDash, lineWidth, markerMode, markerSymbol, markerSize, markerOpen, bar, secondary: isSecondarySeries(descriptor) });
      samples.set(owner, list);
    }
    target.publish({ plotKey, samples, signature: JSON.stringify([...samples]) });
  }, [target, plotKey, descriptors, baseFor, style, bar]);
  useLayoutEffect(() => {
    if (target && target.active === plotKey) return () => target.publish(null);
  }, [target, plotKey]);
}
