import { ActionIcon, Button, Group, Popover, Stack, Text } from "@mantine/core";
import { useReducedMotion, useWindowEvent } from "@mantine/hooks";
import { IconArrowLeft, IconInfoCircle, IconX } from "@tabler/icons-react";
import { useId, useRef, useState } from "react";

import type { TimeCapacityCycleRange } from "./timeCapacityCycleNavigationPolicy";
import type { TimeCapacityOutOfWindowNoticeInfo } from "./timeCapacityOutOfWindowNoticePolicy";

const PREVIEW_SIZE = 3;

export function OutOfWindowCellsNotice({
  info,
  onJumpToRange,
}: {
  info: TimeCapacityOutOfWindowNoticeInfo | null;
  onJumpToRange: (range: TimeCapacityCycleRange) => void;
}) {
  const [dismissedKey, setDismissedKey] = useState<string | null>(null);
  const [expandedKey, setExpandedKey] = useState<string | null>(null);
  const listId = useId();
  const button = useRef<HTMLButtonElement>(null);
  const dropdown = useRef<HTMLDivElement>(null);
  const reducedMotion = useReducedMotion();
  const opened = info !== null && dismissedKey !== info.dismissKey;
  // Focus returns to the trigger only when it was inside the notice; an
  // outside click must not pull focus away from what the user clicked.
  const dismiss = (returnFocus: boolean) => {
    if (info === null) return;
    setDismissedKey(info.dismissKey);
    setExpandedKey(null);
    if (returnFocus) button.current?.focus({ preventScroll: true });
  };
  const focusInside = () => Boolean(dropdown.current?.contains(document.activeElement));
  useWindowEvent("keydown", (event) => {
    if (opened && event.key === "Escape") dismiss(focusInside());
  });

  if (info === null) return null;

  const count = info.cells.length;
  const expanded = expandedKey === info.dismissKey;
  const shown = expanded ? info.cells : info.cells.slice(0, PREVIEW_SIZE);
  const heading =
    count === 1
      ? "1 selected cell has data in earlier cycles"
      : `${count} selected cells have data in earlier cycles`;
  const windowLabel = info.isSpecificCycles
    ? `selected cycles (from cycle ${info.windowStart})`
    : info.windowStart === info.windowEnd
      ? `cycle ${info.windowStart}`
      : `cycles ${info.windowStart}–${info.windowEnd}`;
  const jumpLabel =
    info.jumpRange.start === info.jumpRange.end
      ? `Show cycle ${info.jumpRange.start}`
      : `Show cycles ${info.jumpRange.start}–${info.jumpRange.end}`;

  return (
    <Popover
      opened={opened}
      onChange={(next) => {
        if (!next) dismiss(focusInside());
      }}
      position="bottom"
      withArrow
      arrowSize={10}
      width="min(390px, calc(100vw - 32px))"
      shadow="sm"
      transitionProps={{ transition: "fade", duration: reducedMotion ? 0 : 150 }}
      styles={{
        arrow: { borderColor: "var(--mantine-color-blue-6)" },
        dropdown: {
          backgroundColor:
            "light-dark(var(--mantine-color-blue-0), color-mix(in srgb, var(--mantine-color-blue-9) 22%, var(--mantine-color-dark-7)))",
          borderColor: "var(--mantine-color-blue-6)",
        },
      }}
    >
      <Popover.Target>
        <ActionIcon
          ref={button}
          size="sm"
          variant="light"
          color="blue"
          aria-label="Why are some selected cells not shown?"
          onClick={() => (opened ? dismiss(true) : setDismissedKey(null))}
        >
          <IconInfoCircle size={16} />
        </ActionIcon>
      </Popover.Target>
      <Popover.Dropdown p="xs" ref={dropdown}>
        <Group gap="xs" wrap="nowrap" align="flex-start">
          <Stack gap={6} style={{ flex: 1, minWidth: 0 }} role="status">
            <Text size="sm" fw={600}>
              {heading}
            </Text>
            <Text size="xs">
              {count === 1 ? "This cell ended" : "These cells ended"} before {windowLabel}.
            </Text>
            <ul id={listId} style={{ margin: 0, paddingInlineStart: 18, fontSize: "var(--mantine-font-size-xs)",
              maxHeight: "min(32vh, 260px)", overflowY: "auto" }}>
              {shown.map(cell => (
                <li key={cell.id} style={{ paddingBlock: 2 }}>
                  <Group gap="xs" wrap="nowrap">
                    <Text component="span" size="xs" truncate title={cell.name} style={{ minWidth: 0, flex: 1 }}>
                      {cell.name}
                    </Text>
                    <Text component="span" size="xs" style={{ whiteSpace: "nowrap", fontVariantNumeric: "tabular-nums" }}>
                      {cell.totalCycles === 1 ? "Cycle 1" : "1–" + cell.totalCycles}
                    </Text>
                  </Group>
                </li>
              ))}
            </ul>
            {count > PREVIEW_SIZE && (
              <Button size="compact-xs" variant="subtle" color="blue" style={{ alignSelf: "flex-start" }}
                aria-controls={listId} aria-expanded={expanded}
                onClick={() => setExpandedKey(expanded ? null : info.dismissKey)}>
                {expanded ? "Show fewer" : "+" + (count - PREVIEW_SIZE) + " more"}
              </Button>
            )}
            <Group gap="xs">
              <Button
                size="compact-xs"
                variant="light"
                color="blue"
                leftSection={<IconArrowLeft size={13} />}
                onClick={() => {
                  dismiss(false);
                  onJumpToRange(info.jumpRange);
                }}
              >
                {jumpLabel}
              </Button>
            </Group>
          </Stack>
          <ActionIcon
            size="sm"
            variant="subtle"
            color="blue"
            aria-label="Close earlier cycles notice"
            onClick={() => dismiss(true)}
          >
            <IconX size={15} />
          </ActionIcon>
        </Group>
      </Popover.Dropdown>
    </Popover>
  );
}
