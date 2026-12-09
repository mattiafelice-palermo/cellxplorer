import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { ActionIcon, Button, Checkbox, Group, Modal, Paper, Stack, Switch, Text, Title, Tooltip } from "@mantine/core";
import { notifications } from "@mantine/notifications";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { IconCloud, IconInfoCircle } from "@tabler/icons-react";
import { getOnlineOnlyFileSettings, updateOnlineOnlyFileSettings, type OnlineOnlyFileSettings } from "../api";
import {
  ONLINE_ONLY_DONT_ASK_DESCRIPTION,
  ONLINE_ONLY_DONT_ASK_LABEL,
  ONLINE_ONLY_EXPLANATION,
  ONLINE_ONLY_ICON_COLOR,
  ONLINE_ONLY_LABEL,
  onlineOnlyAutoDownloadValue,
  onlineOnlyDownload,
  onlineOnlyImportText,
  type OnlineOnlyGateDecision,
} from "../cloudFiles";

const ONLINE_ONLY_SETTINGS_QUERY = ["settings", "online-only-files"] as const;

/**
 * The "download online-only files without asking" preference. Spec 131 E: the
 * server holds it, because folder tracking and the AI connection follow it too;
 * React Query keeps every view in step. Until the server answers it is off, so
 * Load cells asks first (Spec 131 review L2).
 */
export function useOnlineOnlyAutoDownload(): [boolean, (value: boolean) => void] {
  const queryClient = useQueryClient();
  const query = useQuery({
    queryKey: ONLINE_ONLY_SETTINGS_QUERY,
    queryFn: getOnlineOnlyFileSettings,
    staleTime: 60_000,
  });
  const serverValue = query.data?.auto_download;
  const mutation = useMutation({
    mutationFn: (next: boolean) => updateOnlineOnlyFileSettings({ auto_download: next }),
    onMutate: async (next: boolean) => {
      await queryClient.cancelQueries({ queryKey: ONLINE_ONLY_SETTINGS_QUERY });
      const previous = queryClient.getQueryData<OnlineOnlyFileSettings>(ONLINE_ONLY_SETTINGS_QUERY);
      queryClient.setQueryData<OnlineOnlyFileSettings>(ONLINE_ONLY_SETTINGS_QUERY, { auto_download: next });
      return { previous };
    },
    onError: (error: Error, _next, context) => {
      if (context?.previous) queryClient.setQueryData(ONLINE_ONLY_SETTINGS_QUERY, context.previous);
      // No answer yet: drop the optimistic value, so it is off until the server answers.
      else void queryClient.resetQueries({ queryKey: ONLINE_ONLY_SETTINGS_QUERY });
      notifications.show({ message: `The setting was not saved: ${error.message}`, color: "red" });
    },
    onSuccess: (saved) => queryClient.setQueryData(ONLINE_ONLY_SETTINGS_QUERY, saved),
  });
  const { mutate } = mutation;
  const update = useCallback((next: boolean) => mutate(next), [mutate]);
  return [onlineOnlyAutoDownloadValue(serverValue), update];
}

/** Light blue, an owner decision (Spec 129 I), so online-only files stand out from local ones. */

/** File-row icon for an online-only file: the cloud replaces the plain file icon. */
/** `color` overrides the light blue where the row behind it is filled (selected rows). */
export function OnlineOnlyFileIcon({ size = 17, color }: { size?: number; color?: string }) {
  return (
    <Tooltip label={ONLINE_ONLY_EXPLANATION} multiline w={320} withArrow>
      <IconCloud
        size={size}
        color={color ?? ONLINE_ONLY_ICON_COLOR}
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
      {/* Same heading and info button as File search above it. */}
      <Group gap="xs">
        <Title order={4}>Online-only files</Title>
        <Tooltip
          label="OneDrive and SharePoint can keep files online only. Load cells marks them with a cloud, and reading one downloads the whole file to this computer."
          multiline
          w={320}
          withArrow
          events={{ hover: true, focus: true, touch: true }}
        >
          <ActionIcon size="sm" variant="subtle" color="gray" aria-label="About online-only files">
            <IconInfoCircle size={15} />
          </ActionIcon>
        </Tooltip>
      </Group>
      <Paper withBorder p="md">
        <Group justify="space-between" wrap="nowrap">
          <div>
            <Text fw={600}>Download without asking</Text>
            <Text size="sm" c="dimmed">
              Preview and import online-only files in Load cells, append them to a Cell's tracked
              folder and let the AI connection read them, without asking first. File search never
              downloads them.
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
          <Checkbox
            size="sm"
            checked={dontAsk}
            onChange={(event) => setDontAsk(event.currentTarget.checked)}
            label={ONLINE_ONLY_DONT_ASK_LABEL}
            description={ONLINE_ONLY_DONT_ASK_DESCRIPTION}
          />
          <Group justify="flex-end" gap="sm">
            {/* Focus starts on Cancel so Enter never starts a large download. */}
            <Button variant="default" data-autofocus onClick={onCancel}>Cancel</Button>
            <Button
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

interface ListedFile {
  path: string | null;
  relative_path?: string;
  size: number;
  online_only?: boolean;
}

/**
 * Spec 129 I: asks once before an import reads online-only files. Callers pass
 * the list-sources result, whose online-only flags come from a fresh stat, so
 * neither stale search-index facts nor a folder's members are missed.
 *
 * Review round 2 (L3): `ask` resolves to the decision, not a plain yes: false
 * when declined, "local" when nothing needs downloading and "download" when
 * the user agreed (or Download without asking is on). Only "download" may send
 * the server's download permission. `askAgain` asks about files an inspection
 * refused because the listing thought they were local.
 */
export function useOnlineOnlyImportGate(): {
  ask: (files: readonly ListedFile[]) => Promise<OnlineOnlyGateDecision>;
  askAgain: (download: { count: number; bytes: number }) => Promise<boolean>;
  asking: boolean;
  modal: ReactNode;
} {
  const [autoDownload] = useOnlineOnlyAutoDownload();
  const [pending, setPending] = useState<{ count: number; bytes: number } | null>(null);
  const resolveRef = useRef<((allowed: boolean) => void) | null>(null);
  const question = useCallback((download: { count: number; bytes: number }) => {
    resolveRef.current?.(false);
    return new Promise<boolean>((resolve) => {
      resolveRef.current = resolve;
      setPending(download);
    });
  }, []);
  const ask = useCallback((files: readonly ListedFile[]): Promise<OnlineOnlyGateDecision> => {
    const download = onlineOnlyDownload(files.map((file) => ({
      path: file.path ?? file.relative_path ?? "",
      kind: "file" as const,
      size: file.size,
      online_only: file.online_only,
    })));
    if (download.count === 0) return Promise.resolve("local");
    if (autoDownload) return Promise.resolve("download");
    return question(download).then((allowed) => (allowed ? "download" : false));
  }, [autoDownload, question]);
  const askAgain = useCallback((download: { count: number; bytes: number }) => (
    autoDownload ? Promise.resolve(true) : question(download)
  ), [autoDownload, question]);
  const settle = (allowed: boolean) => {
    const resolve = resolveRef.current;
    resolveRef.current = null;
    setPending(null);
    resolve?.(allowed);
  };
  const modal = <OnlineOnlyDownloadModal download={pending} onCancel={() => settle(false)} onConfirm={() => settle(true)} />;
  return { ask, askAgain, asking: pending !== null, modal };
}
