import { ActionIcon, Group, Popover, Text } from "@mantine/core";
import { useReducedMotion, useWindowEvent } from "@mantine/hooks";
import { IconInfoCircle, IconX } from "@tabler/icons-react";
import { useRef, useState } from "react";

export function NegativeTimeNotice({ cycle }: { cycle: number | null }) {
  const [dismissedCycle, setDismissedCycle] = useState<number | null>(null);
  const button = useRef<HTMLButtonElement>(null);
  const dropdown = useRef<HTMLDivElement>(null);
  const reducedMotion = useReducedMotion();
  const opened = cycle !== null && dismissedCycle !== cycle;
  // Focus returns to the trigger only when it was inside the notice; an
  // outside click must not pull focus away from what the user clicked.
  function dismiss(returnFocus: boolean) {
    setDismissedCycle(cycle);
    if (returnFocus) button.current?.focus({ preventScroll: true });
  }
  const focusInside = () => Boolean(dropdown.current?.contains(document.activeElement));
  useWindowEvent("keydown", (event) => {
    if (opened && event.key === "Escape") dismiss(focusInside());
  });
  if (cycle === null) return null;
  return (
    <Popover opened={opened} onChange={(next) => { if (!next) dismiss(focusInside()); }}
      position="bottom" withArrow arrowSize={10} width={290} shadow="sm"
      transitionProps={{ transition: "fade", duration: reducedMotion ? 0 : 150 }}
      styles={{ arrow: { borderColor: "var(--mantine-color-orange-6)" }, dropdown: {
        backgroundColor: "light-dark(var(--mantine-color-orange-0), color-mix(in srgb, var(--mantine-color-orange-9) 20%, var(--mantine-color-dark-7)))",
        borderColor: "var(--mantine-color-orange-6)",
      } }}>
      <Popover.Target>
        <ActionIcon ref={button} size="sm" variant="light" color="orange" aria-label="Why does time start below zero?"
          onClick={() => opened ? dismiss(true) : setDismissedCycle(null)}>
          <IconInfoCircle size={16} />
        </ActionIcon>
      </Popover.Target>
      <Popover.Dropdown p="xs" ref={dropdown}>
        <Group gap="xs" wrap="nowrap" align="flex-start">
          <Text size="sm" role="status">Some measurements were recorded before cycle {cycle} began. That cycle starts at time zero on this plot, so the earlier measurements appear at negative times.</Text>
          <ActionIcon size="sm" variant="subtle" color="orange" aria-label="Close time explanation" onClick={() => dismiss(true)}>
            <IconX size={15} />
          </ActionIcon>
        </Group>
      </Popover.Dropdown>
    </Popover>
  );
}
