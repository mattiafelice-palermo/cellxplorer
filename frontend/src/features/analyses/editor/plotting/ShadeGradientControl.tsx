import { Box, CopyButton, Group, Stack, Text, TextInput, Tooltip, UnstyledButton } from "@mantine/core";
import { IconCheck, IconCopy } from "@tabler/icons-react";
import { useRef, useState, type KeyboardEvent, type PointerEvent } from "react";
import type { ShadeScale } from "../../../../api";
import { shadeRamp } from "./seriesShadeRamp";
import {
  editShadePoint, isCycleQuantity, isShadeCategory, shadeLabel, shadeMidpoint, shadeMidpointFraction, shadePainter, shadeReadout,
  type ShadePoint, type ShadeRange,
} from "./seriesShades";
import classes from "./ShadeGradientControl.module.css";

const points: ShadePoint[] = ["low", "midpoint", "high"];
const labels = { low: "Low", midpoint: "Midpoint", high: "High" };
const format = (value: number) => String(Number(value.toPrecision(15)));
const clamp = (value: number, min: number, max: number) => Math.max(min, Math.min(max, value));

type Props = {
  scale: ShadeScale;
  range: ShadeRange;
  actual?: ShadeRange;
  quantity: string;
  background: string;
  endpoints: readonly [string, string];
  pointsOnly: boolean;
  onChange: (patch: Partial<ShadeScale>) => void;
};

function ExactInput({ label, value, validate, onCommit, disabled }: {
  label: string; value: number; validate?: (value: number) => string | undefined;
  onCommit: (value: number) => void; disabled?: boolean;
}) {
  const [text, setText] = useState<string | null>(null);
  const [error, setError] = useState<string>();
  const commit = () => {
    if (text === null) return;
    const number = Number(text);
    if (text.trim() && number === value) { setText(null); setError(undefined); return; }
    const message = text.trim() && Number.isFinite(number) ? validate?.(number) : "Enter a finite number.";
    setError(message);
    if (!message) { if (number !== value) onCommit(number); setText(null); }
  };
  return <TextInput label={label} size="xs" inputMode="decimal" disabled={disabled} data-mantine-stop-propagation={text !== null}
    value={text ?? format(value)} error={error}
    onChange={event => { setText(event.currentTarget.value); setError(undefined); }}
    onBlur={commit} onKeyDown={event => {
      if (event.key === "Enter") { event.preventDefault(); commit(); }
      if (event.key === "Escape" && text !== null) {
        event.stopPropagation(); setText(null); setError(undefined);
      }
    }} />;
}

function ShadeSwatch({ label, color, background }: { label: string; color: string; background: string }) {
  const { hex, opacity } = shadeReadout(color);
  return <Stack gap={2} className={classes.swatch} aria-label={label + " shade"}>
    <Box className={classes.paper} style={{ backgroundColor: background }} aria-hidden>
      <span style={{ backgroundColor: color }} />
    </Box>
    <CopyButton value={hex}>{({ copied, copy }) =>
      <Tooltip label={copied ? "Copied" : "Copy hex colour"} withArrow>
        <UnstyledButton className={classes.hex} onClick={copy} aria-label={`Copy ${label.toLowerCase()} hex ${hex}`}>
          {hex}{copied ? <IconCheck size={12} /> : <IconCopy size={12} />}
        </UnstyledButton>
      </Tooltip>}
    </CopyButton>
    <Text size="xs" c="dimmed">{Number((opacity * 100).toFixed(2))}% opacity</Text>
  </Stack>;
}

type Drag = {
  pointer: number; point: ShadePoint; extent: ShadeRange; range: ShadeRange; scale: ShadeScale;
  left: number; width: number; offset: number; startX: number; onHandle: boolean;
  change?: Partial<ShadeScale>;
};

export function ShadeGradientControl({ scale, range, actual, quantity, background, endpoints, pointsOnly, onChange }: Props) {
  const [draft, setDraft] = useState<Partial<ShadeScale>>();
  const [previewAt, setPreviewAt] = useState(() => isShadeCategory(quantity)
    ? Math.round(shadeMidpoint(scale, range)) : shadeMidpoint(scale, range));
  const drag = useRef<Drag | null>(null);
  const shown = draft ? { ...scale, ...draft } : scale;
  const bounds = shown.range ?? range;
  const [low, high] = bounds;
  const mid = shadeMidpoint(shown, bounds);
  const values = { low, midpoint: mid, high };
  const extent: ShadeRange = drag.current?.extent ?? [Math.min(actual?.[0] ?? low, low), Math.max(actual?.[1] ?? high, high)];
  const span = extent[1] - extent[0];
  const position = (v: number) => span > 0 ? (v - extent[0]) / span * 100 : 50;
  const categorical = isShadeCategory(quantity);
  const paint = shadePainter(shown, endpoints, isCycleQuantity(quantity));
  const half = shadeMidpointFraction(shown);
  const stops = [paint(0) + " 0%"];
  for (let i = 0; i <= 32; i++) {
    const f = i <= 16 ? half * i / 16 : half + (1 - half) * (i - 16) / 16;
    stops.push(`${paint(f)} ${position(low + (high - low) * f)}%`);
  }
  stops.push(paint(1) + " 100%");
  const ramp = shadeRamp(shown, bounds, categorical, isCycleQuantity(quantity), endpoints);
  const sampleColor = pointsOnly ? ramp.pointColor(previewAt) : ramp.lineColor(previewAt);
  const units = shadeLabel(quantity).match(/ \((.+)\)$/)?.[1];

  function dragValue(point: ShadePoint, value: number, limits: ShadeRange, axis: ShadeRange) {
    const [a, b] = limits;
    const gap = Math.max((b - a) * 1e-6, Number.EPSILON * Math.max(Math.abs(a), Math.abs(b)), Number.MIN_VALUE);
    const min = point === "low" ? axis[0] : a + gap;
    const max = point === "high" ? axis[1] : b - gap;
    if (categorical && Math.ceil(min) <= Math.floor(max)) return clamp(Math.round(value), Math.ceil(min), Math.floor(max));
    return Number(clamp(value, min, max).toPrecision(15));
  }
  function updateDrag(current: Drag, x: number) {
    if (current.onHandle && x === current.startX) {
      current.change = undefined;
      setDraft(undefined);
      return;
    }
    const [a, b] = current.extent;
    const v = a + (x - current.left - current.offset) / current.width * (b - a);
    current.change = editShadePoint(current.scale, current.range, current.point, dragValue(current.point, v, current.range, current.extent));
    setDraft(current.change);
  }
  function start(event: PointerEvent<HTMLDivElement>) {
    if (event.button !== 0 || !event.isPrimary || low === high) return;
    const rail = event.currentTarget, rect = rail.getBoundingClientRect();
    const x = event.clientX - rect.left;
    const button = (event.target as HTMLElement).closest<HTMLButtonElement>("button[data-point]");
    const distance = (p: ShadePoint) => Math.abs(position(values[p]) / 100 * rect.width - x);
    const target = button?.dataset.point as ShadePoint | undefined;
    const point = target ?? points.reduce((best, p) => distance(p) < distance(best) ? p : best);
    const offset = button ? x - position(values[point]) / 100 * rect.width : 0;
    event.preventDefault();
    rail.querySelector<HTMLButtonElement>(`[data-point="${point}"]`)?.focus({ preventScroll: true });
    const current: Drag = { pointer: event.pointerId, point, extent, range: bounds, scale, left: rect.left, width: rect.width, offset, startX: event.clientX, onHandle: !!button };
    drag.current = current;
    rail.setPointerCapture(event.pointerId);
    if (!button) updateDrag(current, event.clientX);
  }
  function end(event: PointerEvent<HTMLDivElement>, commit: boolean) {
    const current = drag.current;
    if (!current || current.pointer !== event.pointerId) return;
    if (commit) updateDrag(current, event.clientX);
    drag.current = null;
    setDraft(undefined);
    if (commit && current.change) onChange(current.change);
  }
  function keyDown(event: KeyboardEvent, point: ShadePoint) {
    const step = categorical ? 1 : (point === "midpoint" ? high - low : span) / 100;
    const current = values[point];
    const directions: Record<string, number> = { ArrowRight: step, ArrowUp: step, ArrowLeft: -step, ArrowDown: -step, PageUp: 10 * step, PageDown: -10 * step };
    let value;
    if (event.key === "Home") value = extent[0];
    else if (event.key === "End") value = extent[1];
    else if (event.key in directions) value = current + directions[event.key];
    else return;
    event.preventDefault();
    const change = editShadePoint(scale, bounds, point, dragValue(point, value, bounds, extent));
    if (change) onChange(change);
  }

  return <Stack gap="xs">
    <Group justify="space-between" gap={4}>
      <Text size="xs" fw={600}>Shade gradient</Text><Text size="xs" c="dimmed">{units ?? shadeLabel(quantity)}</Text>
    </Group>
    <Stack gap={0}>
      <div className={classes.rail} role="group" aria-label="Shade gradient handles"
        onPointerDown={start}
        onPointerMove={event => { if (drag.current?.pointer === event.pointerId) updateDrag(drag.current, event.clientX); }}
        onPointerUp={event => end(event, true)} onPointerCancel={event => end(event, false)} onLostPointerCapture={event => end(event, false)}>
        <div className={classes.track} style={{ backgroundColor: background,
          backgroundImage: low === high ? `linear-gradient(${paint(0)}, ${paint(0)})` : `linear-gradient(to right, ${stops.join(",")})` }} />
        {low !== high && points.map(point => <button key={point} type="button" className={classes.handle}
          role="slider" data-point={point} aria-label={labels[point] + " shade handle"} aria-orientation="horizontal"
          aria-valuemin={point === "low" ? extent[0] : low} aria-valuemax={point === "high" ? extent[1] : high}
          aria-valuenow={values[point]} aria-valuetext={`${format(values[point])} ${units ?? shadeLabel(quantity)}`}
          style={{ left: position(values[point]) + "%" }} onKeyDown={event => keyDown(event, point)}>
          <span style={{ backgroundColor: background }}><i style={{ backgroundColor: paint(point === "low" ? 0 : point === "high" ? 1 : half) }} /></span>
        </button>)}
      </div>
      <Group justify="space-between" mx={7} gap={4} aria-label="Gradient extent">
        <Text size="xs" c="dimmed">{format(extent[0])}</Text>
        {span > 0 && <Text size="xs" c="dimmed">{format(extent[1])}</Text>}
      </Group>
    </Stack>
    <div className={classes.points}>
      {points.map(point => <Stack key={point} gap={4}>
        <ExactInput label={labels[point]} value={values[point]} disabled={point === "midpoint" && low === high}
          validate={v => point === "low" && v >= high ? "Use a value below High." :
            point === "high" && v <= low ? "Use a value above Low." :
            point === "midpoint" && (v <= low || v >= high) ? "Use a value between Low and High." : undefined}
          onCommit={v => { const change = editShadePoint(scale, bounds, point, v); if (change) onChange(change); }} />
        <ShadeSwatch label={labels[point]} color={paint(low === high || point === "low" ? 0 : point === "high" ? 1 : half)} background={background} />
      </Stack>)}
    </div>
    <div className={classes.probe}>
      <ExactInput label="Preview at" value={previewAt} onCommit={setPreviewAt}
        validate={v => categorical && !Number.isInteger(v) ? "Use a whole number." : undefined} />
      <ShadeSwatch label="Preview" color={sampleColor} background={background} />
    </div>
    {shown.mode === "intervals" && shown.interval !== 1 &&
      <Text size="xs" c="dimmed">Preview at uses the colour of its interval.</Text>}
  </Stack>;
}
