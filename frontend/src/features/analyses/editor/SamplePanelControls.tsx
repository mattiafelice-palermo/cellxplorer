import { useLayoutEffect, useRef, useState, type RefObject } from "react";
import { ActionIcon, Box, CloseButton, Group, Indicator, Menu, Text, TextInput, Tooltip } from "@mantine/core";
import {
  IconArrowsSort,
  IconCheck,
  IconEye,
  IconEyeOff,
  IconList,
  IconSearch,
  IconSortAscendingLetters,
  IconSortDescendingLetters,
} from "@tabler/icons-react";

import type { DcirSampleSort } from "./families/dcir/dcirSampleListPolicy";

/** The orders the samples panel offers, in menu order. */
export const SAMPLE_SORT_CHOICES: { value: DcirSampleSort; label: string; Icon: typeof IconList }[] = [
  { value: "panel", label: "Panel order", Icon: IconList },
  { value: "name_asc", label: "Name A to Z", Icon: IconSortAscendingLetters },
  { value: "name_desc", label: "Name Z to A", Icon: IconSortDescendingLetters },
  { value: "visible_first_asc", label: "Visible first", Icon: IconEye },
  { value: "hidden_first", label: "Hidden first", Icon: IconEyeOff },
];

/**
 * The samples header's search. At rest it is an icon button; clicked, it opens a field that covers
 * the header from its slot to the row's right edge, over the buttons. The field stays open while
 * it is focused or holds a query (an active filter is never hidden); Esc or its X clears it and
 * closes it, returning focus to the icon.
 */
export function SampleSearchField({
  value,
  onChange,
  matchCount,
  totalCount,
  rowRef,
}: {
  value: string;
  onChange: (value: string) => void;
  matchCount: number;
  totalCount: number;
  rowRef: RefObject<HTMLElement>;
}) {
  const [focused, setFocused] = useState(false);
  const [overhang, setOverhang] = useState(0);
  const slotRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const buttonRef = useRef<HTMLButtonElement>(null);
  const focusButtonRef = useRef(false);
  const hasQuery = value.trim() !== "";
  const open = focused || hasQuery;

  // How far the open field reaches past its slot: to the header row's right edge.
  useLayoutEffect(() => {
    if (!open) {
      if (focusButtonRef.current) buttonRef.current?.focus();
      focusButtonRef.current = false;
      return;
    }
    const measure = () => {
      const row = rowRef.current;
      const slot = slotRef.current;
      if (!row || !slot) return;
      const scale = slot.offsetWidth > 0 ? slot.getBoundingClientRect().width / slot.offsetWidth : 1;
      setOverhang(Math.max(0, (row.getBoundingClientRect().right - slot.getBoundingClientRect().right) / (scale || 1)));
    };
    measure();
    const row = rowRef.current;
    if (!row || typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(measure);
    observer.observe(row);
    return () => observer.disconnect();
  }, [open, rowRef]);

  const clear = () => {
    onChange("");
    focusButtonRef.current = true;
    setFocused(false);
  };

  return (
    <Box
      ref={slotRef}
      style={{ position: "relative", flex: "1 1 auto", minWidth: 0, height: 30, display: "flex", alignItems: "center", justifyContent: "flex-end" }}
    >
      {!open && (
        <Tooltip label="Search samples">
          <ActionIcon
            ref={buttonRef}
            size="sm"
            variant="subtle"
            color="gray"
            aria-label="Search samples"
            onClick={() => setFocused(true)}
          >
            <IconSearch size={16} />
          </ActionIcon>
        </Tooltip>
      )}
      {open && (
        <Box style={{ position: "absolute", top: 0, bottom: 0, left: 0, right: -overhang, zIndex: 3 }}>
          <TextInput
            ref={inputRef}
            autoFocus={focused}
            size="xs"
            value={value}
            onChange={(event) => onChange(event.currentTarget.value)}
            onFocus={() => setFocused(true)}
            onBlur={() => setFocused(false)}
            onKeyDown={(event) => {
              if (event.key === "Escape") {
                event.preventDefault();
                event.stopPropagation();
                clear();
              }
            }}
            placeholder="Search samples"
            leftSection={<IconSearch size={14} />}
            aria-label="Search analysis samples"
            styles={{ input: { borderColor: "var(--mantine-primary-color-filled)" } }}
            rightSectionWidth={hasQuery ? 86 : 28}
            rightSectionPointerEvents="all"
            rightSection={
              <Group gap={2} wrap="nowrap" justify="flex-end" pr={4} style={{ width: "100%" }}>
                {hasQuery && (
                  <Text size="xs" c="dimmed" style={{ whiteSpace: "nowrap" }} aria-live="polite">
                    {matchCount} of {totalCount}
                  </Text>
                )}
                <CloseButton
                  size="xs"
                  aria-label="Clear search"
                  onMouseDown={(event) => event.preventDefault()}
                  onClick={clear}
                />
              </Group>
            }
          />
        </Box>
      )}
    </Box>
  );
}

/** Icon-only order button with a menu; a dot marks any order other than Panel order. */
export function SampleSortMenu({
  value,
  onChange,
}: {
  value: DcirSampleSort;
  onChange: (value: DcirSampleSort) => void;
}) {
  const current = SAMPLE_SORT_CHOICES.find((choice) => choice.value === value);
  const label = current && value !== "panel" ? `Order samples: ${current.label}` : "Order samples";
  return (
    <Indicator size={6} offset={3} disabled={value === "panel"} color="var(--mantine-primary-color-filled)">
    <Menu position="bottom-end" withinPortal shadow="sm">
      <Menu.Target>
        <Tooltip label={label}>
          <ActionIcon size="sm" variant="subtle" color="gray" aria-label={label}>
            <IconArrowsSort size={16} />
          </ActionIcon>
        </Tooltip>
      </Menu.Target>
      <Menu.Dropdown>
        {SAMPLE_SORT_CHOICES.map(({ value: choice, label: text, Icon }) => (
          <Menu.Item
            key={choice}
            leftSection={<Icon size={14} />}
            rightSection={choice === value ? <IconCheck size={14} /> : undefined}
            onClick={() => onChange(choice)}
          >
            {text}
          </Menu.Item>
        ))}
      </Menu.Dropdown>
    </Menu>
    </Indicator>
  );
}
