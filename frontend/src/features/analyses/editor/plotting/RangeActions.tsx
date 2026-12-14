import { Button, Checkbox, Popover, Stack, Text } from "@mantine/core";
import { useLayoutEffect, useRef, useState, type ReactElement, type ReactNode } from "react";
import type { PlotStyle } from "../../../../api";
import { usePlotFamilyActivity } from "./plotFamilyActivity";
import { manualBounds, type AxisField, type ZoomBounds } from "./zoomMemory";

export type ManualZoom = {
  pending: ZoomBounds;
  layout: Partial<Plotly.Layout>;
  style: PlotStyle;
  reset: () => void;
  setStyle: (change: (style: PlotStyle) => void) => void;
};

export function RangeActions({ zoom, save, label, enabled, edited, children }: {
  children: ReactNode;
  zoom?: ManualZoom;
  save?: () => void;
  label: string;
  enabled: boolean;
  edited: boolean;
}) {
  const ranges = zoom ? manualBounds(zoom.pending, zoom.style, zoom.layout) : [];
  const [dialog, setDialog] = useState<"apply" | "save" | null>(null);
  const [skip, setSkip] = useState<AxisField[]>([]);
  const selected = ranges.filter(r => !skip.includes(r.field));
  const pendingSave = useRef<typeof ranges | null>(null);
  const activity = usePlotFamilyActivity();
  // Retained editors keep their zoom. Their portalled menus must close when hidden.
  const active = activity.enabled && !activity.cacheOnly;
  const visible = active && ranges.length > 0;
  const canSave = enabled && (label !== "Update" || edited || ranges.length > 0);

  // The save callback closes over the editor's last committed spec. Only
  // invoke the new callback after React has committed the actual axis edits.
  useLayoutEffect(() => {
    const expected = pendingSave.current;
    pendingSave.current = null;
    if (expected && enabled && zoom && expected.every(({ field, min, max }) => {
      const axis = zoom.style[field];
      return axis.mode === "manual" && axis.min === min && axis.max === max;
    })) save?.();
    if (!visible && dialog) close();
  });

  function apply(withSave: boolean) {
    if (!zoom || !selected.length) return;
    if (withSave) pendingSave.current = selected;
    zoom.reset();
    zoom.setStyle(style => {
      for (const { field, min, max } of selected) {
        style[field] = { ...style[field], mode: "manual", min, max };
      }
    });
    setDialog(null);
    setSkip([]);
  }
  function close() { setSkip([]); setDialog(null); }
  const open = (mode: "apply" | "save") => { setSkip([]); setDialog(mode); };
  function action(mode: "save" | "apply", button: ReactElement) {
    const saving = mode === "save";
    return <Popover opened={dialog === mode && visible} onChange={v => { if (!v) close(); }}
      position={saving ? "bottom-end" : "bottom-start"} withArrow shadow="md" trapFocus returnFocus={active} width={310}>
      <Popover.Target>{button}</Popover.Target>
      <Popover.Dropdown>
        <Stack gap="xs">
          <Text size="sm" fw={600}>{saving ? "Save the zoomed view?" : "Apply manual ranges"}</Text>
          <Text size="xs" c="dimmed">Checked axes become manual. Other axes return to their configured ranges.</Text>
          {ranges.map(({ field, label, min, max }) => (
            <Checkbox key={field} size="xs" checked={!skip.includes(field)}
              label={label + "    " + Number(min.toPrecision(8)) + " – " + Number(max.toPrecision(8))}
              onChange={e => setSkip(e.currentTarget.checked ? skip.filter(k => k !== field) : [...skip, field])} />
          ))}
          <Button size="xs" disabled={!selected.length || (saving && !canSave)} onClick={() => apply(saving)}>
            {saving ? "Apply ranges and save" : "Apply selected ranges"}
          </Button>
          {saving && <Button size="xs" variant="default" disabled={!canSave}
            onClick={() => { close(); save?.(); }}>Save without zoom</Button>}
          <Button size="xs" variant="subtle" onClick={close}>Cancel</Button>
        </Stack>
      </Popover.Dropdown>
    </Popover>;
  }

  // This is the leftmost slot. Keep the existing export, save and New
  // controls contiguous against the right edge, even on a wrapped row.
  // An explicit CSS "visible" would override a hidden workspace ancestor.
  return <>
    {zoom && save && <Button.Group style={{ visibility: visible ? undefined : "hidden" }} aria-hidden={!visible}>
      <Button size="xs" variant="light" onClick={() => apply(false)}>Apply manual ranges</Button>
      {action("apply", <Button size="xs" variant="light" px={8} aria-label="Choose axes to apply"
        onClick={() => open("apply")}>▾</Button>)}
    </Button.Group>}
    {children}
    {save && action("save", <Button size="xs" color="yellow" variant={canSave ? "filled" : "light"}
      disabled={!canSave} onClick={() => visible ? open("save") : save()}>{label}</Button>)}
  </>;
}
