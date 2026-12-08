// Spec 131 B: one quiet notice per kind (offline, online only, left out, changed, not prepared, earlier reader,
// archived) in the analysis
// header. A click opens a popover below the notice listing the affected Cells; it never flips up
// over the analysis title.
import { Button, Group, Popover, ScrollArea, Stack, Text } from "@mantine/core";
import { IconCloud, IconDatabase, IconEdit, IconFileSearch, IconInfoCircle, IconUnlink, IconRefresh } from "@tabler/icons-react";
import type { Badge } from "../../../api";
import {
  SOURCE_NOTICE_COLORS,
  groupSourceNotices,
  type SourceNotice,
  type SourceNoticeKind,
} from "./policies/sourceAvailabilityNotice";

const ICONS: Record<SourceNoticeKind, typeof IconFileSearch> = {
  source_offline: IconFileSearch,
  source_online_only: IconCloud,
  continuation_source_missing: IconUnlink,
  source_changed: IconEdit,
  cache_missing: IconDatabase,
  newer_parser: IconRefresh,
  cell_archived: IconInfoCircle,
};

function SourceNoticeButton({ notice }: { notice: SourceNotice }) {
  const Icon = ICONS[notice.kind];
  return (
    <Popover
      position="bottom-start"
      width={380}
      shadow="sm"
      withArrow
      middlewares={{ flip: false, shift: true }}
    >
      <Popover.Target>
        <Button
          variant="light"
          color={SOURCE_NOTICE_COLORS[notice.kind]}
          size="compact-xs"
          fw={500}
          leftSection={<Icon size={14} aria-hidden />}
        >
          {notice.label}
        </Button>
      </Popover.Target>
      <Popover.Dropdown>
        <Stack gap="xs">
          <Text size="xs">{notice.explanation}</Text>
          <ScrollArea.Autosize mah={240} type="auto" offsetScrollbars>
            <Stack gap={6}>
              {notice.cells.map((cell) => (
                <div key={cell.key}>
                  <Text size="xs" fw={600}>{cell.cellName}</Text>
                  {cell.items.map((item) => (
                    <Text key={item} size="xs" c="dimmed" style={{ overflowWrap: "anywhere" }}>
                      {item}
                    </Text>
                  ))}
                </div>
              ))}
            </Stack>
          </ScrollArea.Autosize>
        </Stack>
      </Popover.Dropdown>
    </Popover>
  );
}

export function SourceAvailabilityNotices({ badges }: { badges: readonly Badge[] }) {
  const notices = groupSourceNotices(badges);
  if (notices.length === 0) return null;
  return (
    <Group gap={6}>
      {notices.map((notice) => <SourceNoticeButton key={notice.kind} notice={notice} />)}
    </Group>
  );
}
