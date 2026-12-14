// Spec 133 Part E: folder rows and drag-and-drop for the Analysis samples panel. The folder
// layout and every move are pure (policies/sampleFolders.ts); this module draws them.

import {
  DndContext,
  DragOverlay,
  PointerSensor,
  pointerWithin,
  closestCenter,
  useDraggable,
  useDroppable,
  useSensor,
  useSensors,
  type CollisionDetection,
  type DragEndEvent,
  type DragMoveEvent,
  type DragStartEvent,
} from "@dnd-kit/core";
import { ActionIcon, Badge, Box, Checkbox, Group, Menu, Paper, Text, TextInput, Tooltip } from "@mantine/core";
import {
  IconChevronDown,
  IconChevronRight,
  IconDots,
  IconEye,
  IconEyeOff,
  IconFolder,
  IconFolderOpen,
  IconPencil,
  IconTrash,
} from "@tabler/icons-react";
import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react";

import {
  isFolderKey,
  type FolderVisibility,
  type SampleDropPlacement,
  type SampleFolder,
} from "./policies/sampleFolders";

export type SampleDropTarget = { key: string; placement: SampleDropPlacement };

const collision: CollisionDetection = (args) => {
  const within = pointerWithin(args);
  return within.length > 0 ? within : closestCenter(args);
};

/** Where a drop lands on a row: the top or bottom half, or the middle of a folder for a sample. */
export function sampleDropPlacement(
  activeKey: string,
  overKey: string,
  pointerY: number,
  overTop: number,
  overHeight: number,
): SampleDropPlacement {
  const fraction = overHeight > 0 ? (pointerY - overTop) / overHeight : 0.5;
  if (isFolderKey(overKey) && !isFolderKey(activeKey)) return fraction < 0.25 ? "before" : "into";
  return fraction < 0.5 ? "before" : "after";
}

/** The panel's drag context. Dragging starts after a 6 px move, so clicks and buttons still work. */
export function SampleDragContext({
  enabled,
  labelFor,
  onMove,
  children,
  target,
  onTargetChange,
}: {
  enabled: boolean;
  labelFor: (key: string) => string;
  onMove: (activeKey: string, overKey: string, placement: SampleDropPlacement) => void;
  children: ReactNode;
  target: SampleDropTarget | null;
  onTargetChange: (target: SampleDropTarget | null) => void;
}) {
  const sensors = useSensors(useSensor(PointerSensor, { activationConstraint: { distance: 6 } }));
  const [activeKey, setActiveKey] = useState<string | null>(null);
  const placementFor = (event: DragMoveEvent | DragEndEvent): SampleDropTarget | null => {
    const over = event.over;
    if (!over || over.id === event.active.id) return null;
    const start = event.activatorEvent as PointerEvent | MouseEvent | null;
    const pointerY = (start && "clientY" in start ? start.clientY : over.rect.top) + event.delta.y;
    const key = String(over.id);
    return { key, placement: sampleDropPlacement(String(event.active.id), key, pointerY, over.rect.top, over.rect.height) };
  };
  // Always the same element, so turning dragging off (search, selection mode) never remounts the
  // rows: with 500 samples a remount took seconds. Disabled rows ignore the sensors.
  return (
    <DndContext
      sensors={enabled ? sensors : undefined}
      collisionDetection={collision}
      onDragStart={(event: DragStartEvent) => setActiveKey(String(event.active.id))}
      onDragMove={(event) => {
        const next = placementFor(event);
        if (next?.key !== target?.key || next?.placement !== target?.placement) onTargetChange(next);
      }}
      onDragEnd={(event) => {
        const drop = placementFor(event);
        setActiveKey(null);
        onTargetChange(null);
        if (drop) onMove(String(event.active.id), drop.key, drop.placement);
      }}
      onDragCancel={() => {
        setActiveKey(null);
        onTargetChange(null);
      }}
    >
      {children}
      <DragOverlay dropAnimation={null}>
        {activeKey ? (
          <Paper shadow="sm" withBorder px="xs" py={4} radius="sm" style={{ cursor: "grabbing", maxWidth: 280 }}>
            <Group gap={6} wrap="nowrap">
              {isFolderKey(activeKey) && <IconFolder size={14} />}
              <Text size="sm" fw={600} truncate>
                {labelFor(activeKey)}
              </Text>
            </Group>
          </Paper>
        ) : null}
      </DragOverlay>
    </DndContext>
  );
}

/** How far outside the screen a panel row is still drawn, in px. */
export const SAMPLE_ROW_DRAW_MARGIN_PX = 900;
/** A row's height before it was ever drawn: one sample row. */
const SAMPLE_ROW_ESTIMATE_PX = 46;
/** The last drawn height of each row, so a row that leaves the screen keeps its place. */
const drawnRowHeights = new Map<string, number>();

/** Whether a rectangle lies within the window plus the draw margin. */
export function sampleRowNearScreen(top: number, bottom: number, viewportHeight: number): boolean {
  return bottom >= -SAMPLE_ROW_DRAW_MARGIN_PX && top <= viewportHeight + SAMPLE_ROW_DRAW_MARGIN_PX;
}

/**
 * Spec 133 E: draws a row only while it is near the screen. A 500-sample panel mounted every row's
 * controls at once and took seconds to search, clear or select all; far rows now hold their last
 * height in an empty box. The first rows are decided before paint, so nothing flashes.
 */
function useNearScreen(id: string) {
  const ref = useRef<HTMLDivElement | null>(null);
  const watched = typeof IntersectionObserver !== "undefined";
  const [near, setNear] = useState(!watched);
  useLayoutEffect(() => {
    const node = ref.current;
    if (!watched || !node) return;
    const rect = node.getBoundingClientRect();
    setNear(sampleRowNearScreen(rect.top, rect.bottom, window.innerHeight));
  }, [watched]);
  useEffect(() => {
    const node = ref.current;
    if (!watched || !node) return;
    const observer = new IntersectionObserver(
      (records) => {
        const record = records[records.length - 1];
        if (!record) return;
        if (!record.isIntersecting && node.offsetHeight > 0) drawnRowHeights.set(id, node.offsetHeight);
        setNear(record.isIntersecting);
      },
      { rootMargin: `${SAMPLE_ROW_DRAW_MARGIN_PX}px 0px` },
    );
    observer.observe(node);
    return () => {
      if (node.offsetHeight > 0 && node.childElementCount > 0) drawnRowHeights.set(id, node.offsetHeight);
      observer.disconnect();
    };
  }, [id, watched]);
  return { ref, near };
}

/** One draggable, droppable panel row with its drop indicator, drawn only near the screen. */
export function SampleDragRow({
  id,
  enabled,
  target,
  children,
}: {
  id: string;
  enabled: boolean;
  target: SampleDropTarget | null;
  /** The row; a function is called only while the row is drawn. */
  children: ReactNode | (() => ReactNode);
}) {
  const draggable = useDraggable({ id, disabled: !enabled });
  const droppable = useDroppable({ id, disabled: !enabled });
  const { ref: nearRef, near } = useNearScreen(id);
  const placement = enabled && target?.key === id ? target.placement : null;
  const line = "2px solid var(--mantine-primary-color-filled)";
  return (
    <div
      ref={(node) => {
        nearRef.current = node;
        draggable.setNodeRef(node);
        droppable.setNodeRef(node);
      }}
      // Pointer listeners only: the row's own buttons, checkboxes and double-click keep working,
      // and Move to folder is the keyboard way to do the same.
      {...(enabled ? draggable.listeners : {})}
      data-sample-row={id}
      style={{
        opacity: draggable.isDragging ? 0.45 : 1,
        borderTop: placement === "before" ? line : "2px solid transparent",
        borderBottom: placement === "after" ? line : "2px solid transparent",
        borderRadius: "var(--mantine-radius-sm)",
        outline: placement === "into" ? line : undefined,
        outlineOffset: -1,
        cursor: enabled ? "grab" : undefined,
        touchAction: enabled ? "none" : undefined,
        minHeight: near ? undefined : drawnRowHeights.get(id) ?? SAMPLE_ROW_ESTIMATE_PX,
      }}
    >
      {near ? (typeof children === "function" ? children() : children) : null}
    </div>
  );
}

/** A folder's header: open or close, name, count, eye, and its menu. */
export function SampleFolderHeader({
  folder,
  count,
  shownCount,
  open,
  visibility,
  selectionMode,
  selection,
  onToggleOpen,
  onToggleVisibility,
  onToggleSelect,
  onRename,
  onDelete,
  renaming,
  onRenamingChange,
}: {
  folder: SampleFolder;
  count: number;
  shownCount?: number;
  open: boolean;
  visibility: FolderVisibility;
  selectionMode: boolean;
  selection: "all" | "some" | "none";
  onToggleOpen: () => void;
  onToggleVisibility: () => void;
  onToggleSelect: (checked: boolean) => void;
  onRename: (name: string) => void;
  onDelete: () => void;
  renaming: boolean;
  onRenamingChange: (renaming: boolean) => void;
}) {
  const [draft, setDraft] = useState(folder.name);
  const name = folder.name || "Folder";
  const countLabel = shownCount !== undefined && shownCount < count ? `${shownCount} of ${count}` : count;
  const eyeLabel =
    visibility === "visible" ? `Hide all in ${name}` : visibility === "mixed" ? `Some hidden: show all in ${name}` : `Show all in ${name}`;
  const commit = () => {
    onRenamingChange(false);
    if (draft.trim() && draft.trim() !== folder.name) onRename(draft);
  };
  return (
    <Group justify="space-between" gap={6} wrap="nowrap" px={2} py={2}>
      <Group gap={4} wrap="nowrap" style={{ minWidth: 0, flex: 1 }}>
        {selectionMode && (
          <Checkbox
            size="xs"
            radius="xl"
            checked={selection === "all"}
            indeterminate={selection === "some"}
            disabled={count === 0}
            onChange={(event) => onToggleSelect(event.currentTarget.checked)}
            aria-label={`Select every sample in ${name}`}
            style={{ flex: "0 0 auto" }}
          />
        )}
        <ActionIcon
          size="sm"
          variant="subtle"
          color="gray"
          aria-label={open ? `Close folder ${name}` : `Open folder ${name}`}
          aria-expanded={open}
          onClick={onToggleOpen}
        >
          {open ? <IconChevronDown size={14} /> : <IconChevronRight size={14} />}
        </ActionIcon>
        <Box c="dimmed" style={{ display: "flex", flex: "0 0 auto" }}>
          {open ? <IconFolderOpen size={16} /> : <IconFolder size={16} />}
        </Box>
        {renaming ? (
          <TextInput
            size="xs"
            autoFocus
            value={draft}
            aria-label="Folder name"
            onChange={(event) => setDraft(event.currentTarget.value)}
            onFocus={(event) => event.currentTarget.select()}
            onBlur={commit}
            onKeyDown={(event) => {
              if (event.key === "Enter") commit();
              if (event.key === "Escape") {
                setDraft(folder.name);
                onRenamingChange(false);
              }
            }}
            onPointerDown={(event) => event.stopPropagation()}
            style={{ flex: "1 1 auto", minWidth: 0 }}
          />
        ) : (
          <Text
            size="sm"
            fw={700}
            truncate
            title={name}
            onDoubleClick={() => {
              setDraft(folder.name);
              onRenamingChange(true);
            }}
            style={{ minWidth: 0, flex: "0 1 auto" }}
          >
            {name}
          </Text>
        )}
        {!renaming && (
          <Badge size="xs" variant="light" color="gray" style={{ flex: "0 0 auto" }} aria-label={`${countLabel} samples`}>
            {countLabel}
          </Badge>
        )}
      </Group>
      {!selectionMode && (
        <Group gap={2} wrap="nowrap" style={{ flex: "0 0 auto" }}>
          <Tooltip label={eyeLabel}>
            <ActionIcon
              size="sm"
              variant="subtle"
              color={visibility === "visible" ? "var(--mantine-primary-color-6)" : "gray"}
              disabled={count === 0}
              onClick={onToggleVisibility}
              aria-label={eyeLabel}
              data-visibility={visibility}
            >
              {visibility === "hidden" ? <IconEyeOff size={14} /> : <IconEye size={14} />}
            </ActionIcon>
          </Tooltip>
          <Menu position="bottom-end" withinPortal shadow="sm">
            <Menu.Target>
              <ActionIcon size="sm" variant="subtle" color="gray" aria-label={`Folder ${name} actions`}>
                <IconDots size={14} />
              </ActionIcon>
            </Menu.Target>
            <Menu.Dropdown>
              <Menu.Item
                leftSection={<IconPencil size={14} />}
                onClick={() => {
                  setDraft(folder.name);
                  onRenamingChange(true);
                }}
              >
                Rename
              </Menu.Item>
              <Menu.Item leftSection={<IconTrash size={14} />} onClick={onDelete}>
                Delete folder (keeps its samples)
              </Menu.Item>
            </Menu.Dropdown>
          </Menu>
        </Group>
      )}
    </Group>
  );
}
