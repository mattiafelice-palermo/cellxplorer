import { ActionIcon, Popover, Stack, Text } from "@mantine/core";
import { IconAlertTriangle } from "@tabler/icons-react";

import type { BalanceStopBadge } from "./timeCapacityBalanceStop";

/** Spec 123 D2: a fixed, closable explanation of an incomplete charge balance. */
export function BalanceEndNotice({ badges }: { badges: readonly BalanceStopBadge[] }) {
  if (badges.length === 0) return null;
  const names = badges.map((badge) => badge.cell_name ?? `Cell ${badge.cell_id}`);
  const outside = badges.filter((badge) => typeof badge.stop_x !== "number").map((badge) => badge.cell_name);
  return (
    <Popover position="bottom" withArrow width={320} shadow="sm">
      <Popover.Target>
        <ActionIcon size="sm" variant="light" color="yellow" aria-label="Why does the charge balance end early?">
          <IconAlertTriangle size={14} />
        </ActionIcon>
      </Popover.Target>
      <Popover.Dropdown>
        <Stack gap={6}>
          <Text size="sm" fw={600}>
            {names.length === 1 ? "Charge balance ends early" : `Charge balance ends early for ${names.length} cells`}
          </Text>
          <Text size="xs">
            The recording of {names.join(", ")} has a gap, an excluded impedance measurement or an unverified
            reading. Charge passed there is unknown, so the balance stops at the last supported sample instead
            of drifting. The dotted line marks that point.
          </Text>
          {outside.length > 0 && (
            <Text size="xs" c="dimmed">
              For {outside.join(", ")} the point is outside the shown cycles.
            </Text>
          )}
        </Stack>
      </Popover.Dropdown>
    </Popover>
  );
}
