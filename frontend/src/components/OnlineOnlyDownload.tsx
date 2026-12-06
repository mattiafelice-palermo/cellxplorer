import { useCallback, useEffect, useState } from "react";
import { Button, Checkbox, Group, Modal, Paper, Stack, Switch, Text, Title, Tooltip } from "@mantine/core";
import { IconCloud } from "@tabler/icons-react";
import {
  loadOnlineOnlyAutoDownload,
  ONLINE_ONLY_EXPLANATION,
  ONLINE_ONLY_LABEL,
  ONLINE_ONLY_PREFERENCE_CHANGED,
  onlineOnlyImportText,
  saveOnlineOnlyAutoDownload,
} from "../cloudFiles";

function browserStorage(): Storage | null {
  try {
    return typeof window === "undefined" ? null : window.localStorage;
  } catch {
    return null;
  }
}

/** The "download online-only files without asking" preference, kept in step across views. */
export function useOnlineOnlyAutoDownload(): [boolean, (value: boolean) => void] {
  const [value, setValue] = useState(() => loadOnlineOnlyAutoDownload(browserStorage()));
  useEffect(() => {
    const refresh = () => setValue(loadOnlineOnlyAutoDownload(browserStorage()));
    window.addEventListener(ONLINE_ONLY_PREFERENCE_CHANGED, refresh);
    window.addEventListener("storage", refresh);
    return () => {
      window.removeEventListener(ONLINE_ONLY_PREFERENCE_CHANGED, refresh);
      window.removeEventListener("storage", refresh);
    };
  }, []);
  const update = useCallback((next: boolean) => {
    const storage = browserStorage();
    if (storage) saveOnlineOnlyAutoDownload(storage, next);
    setValue(next);
    window.dispatchEvent(new Event(ONLINE_ONLY_PREFERENCE_CHANGED));
  }, []);
  return [value, update];
}

/** Light blue, an owner decision (Spec 129 I), so online-only files stand out from local ones. */
export const ONLINE_ONLY_ICON_COLOR = "light-dark(var(--mantine-color-blue-4), var(--mantine-color-blue-3))";

/** File-row icon for an online-only file: the cloud replaces the plain file icon. */
export function OnlineOnlyFileIcon({ size = 17 }: { size?: number }) {
  return (
    <Tooltip label={ONLINE_ONLY_EXPLANATION} multiline w={320} withArrow>
      <IconCloud
        size={size}
        color={ONLINE_ONLY_ICON_COLOR}
        aria-label={ONLINE_ONLY_LABEL}
        role="img"
        style={{ flexShrink: 0 }}
      />
    </Tooltip>
  );
}

/** Settings → File search: the online-only download preference. */
export function OnlineOnlyFilesSettings() {
  const [autoDownload, setAutoDownload] = useOnlineOnlyAutoDownload();
  return (
    <Stack gap="md">
      <div>
        <Title order={4}>Online-only files</Title>
        <Text size="sm" c="dimmed">
          OneDrive and SharePoint can keep files online only. Load cells marks them with a cloud, and
          reading one downloads the whole file to this computer.
        </Text>
      </div>
      <Paper withBorder p="md">
        <Group justify="space-between" wrap="nowrap">
          <div>
            <Text fw={600}>Download without asking</Text>
            <Text size="sm" c="dimmed">
              Preview and import online-only files in Load cells without asking first. File search
              never downloads them.
            </Text>
          </div>
          <Switch
            checked={autoDownload}
            aria-label="Download online-only files without asking"
            onChange={(event) => setAutoDownload(event.currentTarget.checked)}
          />
        </Group>
      </Paper>
    </Stack>
  );
}

export function OnlineOnlyDownloadModal({
  download,
  onCancel,
  onConfirm,
}: {
  download: { count: number; bytes: number } | null;
  onCancel: () => void;
  onConfirm: () => void;
}) {
  const [, setAutoDownload] = useOnlineOnlyAutoDownload();
  const [dontAsk, setDontAsk] = useState(false);
  useEffect(() => {
    if (download) setDontAsk(false);
  }, [download]);
  return (
    <Modal opened={download !== null} onClose={onCancel} title="Download online-only files?" size="md" zIndex={400}>
      {download && (
        <Stack gap="sm">
          <Text size="sm">{onlineOnlyImportText(download)}</Text>
          <Text size="sm" c="dimmed">The files stay where they are; OneDrive keeps the downloaded copy on this computer.</Text>
          <Checkbox
            size="sm"
            checked={dontAsk}
            onChange={(event) => setDontAsk(event.currentTarget.checked)}
            label="Don't ask again"
            description="You can change this in Settings → File search."
          />
          <Group justify="flex-end" gap="sm">
            <Button variant="default" onClick={onCancel}>Cancel</Button>
            <Button
              data-autofocus
              onClick={() => {
                if (dontAsk) setAutoDownload(true);
                onConfirm();
              }}
            >
              Download and continue
            </Button>
          </Group>
        </Stack>
      )}
    </Modal>
  );
}
