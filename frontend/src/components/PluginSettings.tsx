import { Alert, Button, FileButton, Group, Paper, Stack, Text, Title } from "@mantine/core";
import { modals } from "@mantine/modals";
import { notifications } from "@mantine/notifications";
import { IconFolderOpen, IconTrash } from "@tabler/icons-react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useRef, useState } from "react";

import { del, get } from "../api";
import { type Plugin, PluginFolders, PluginInstallModal, type PluginInstallRequest, PLUGINS_QUERY } from "./PluginInstallModal";

/** Larger than any plugin; the server checks the content. */
const MAX_FILE_BYTES = 64 * 1024;

/** Spec 139: small settings that let another program open new analyses here. */
export function PluginSettings() {
  const queryClient = useQueryClient();
  const installed = useQuery({ queryKey: PLUGINS_QUERY, queryFn: () => get<Plugin[]>("/api/plugins") });
  const [opened, setOpened] = useState(false);
  // Kept while the dialog closes, so its text does not vanish first.
  const [request, setRequest] = useState<PluginInstallRequest | null>(null);
  const resetFile = useRef<() => void>(null);

  const choose = async (file: File | null) => {
    if (!file) return;
    // Too large to be a plugin: an empty text gets the same answer without reading it.
    const text = file.size > MAX_FILE_BYTES ? "" : await file.text().catch(() => "");
    // The same file can be chosen again after it was corrected.
    resetFile.current?.();
    setRequest((current) => ({ id: (current?.id ?? 0) + 1, text }));
    setOpened(true);
  };
  const remove = useMutation({
    mutationFn: (plugin: Plugin) => del(`/api/plugins/${plugin.id}`),
    onSettled: () => queryClient.invalidateQueries({ queryKey: PLUGINS_QUERY }),
    onError: (error: Error) => notifications.show({ color: "red", message: error.message }),
  });
  const askRemove = (plugin: Plugin) => modals.openConfirmModal({
    title: `Remove ${plugin.name}?`,
    children: <Text size="sm">Its links will no longer open here. Your cells and analyses stay.</Text>,
    labels: { confirm: "Remove", cancel: "Cancel" },
    confirmProps: { color: "red" },
    onConfirm: () => remove.mutate(plugin),
  });

  return <Stack gap="md">
    <Group justify="space-between" align="flex-start" wrap="nowrap">
      <div>
        <Title order={4}>Plugins</Title>
        <Text size="sm" c="dimmed">A plugin lets another program open new analyses here. Install it from that program's web page, or from a file.</Text>
      </div>
      <FileButton accept=".cellxplorer-plugin,.json" resetRef={resetFile} onChange={(file) => void choose(file)}>
        {(props) => <Button {...props} variant="default" leftSection={<IconFolderOpen size={16} />} style={{ flexShrink: 0 }}>Install from file</Button>}
      </FileButton>
    </Group>
    {installed.isError && <Alert color="red">Could not load the plugins. <Button variant="subtle" size="compact-sm" onClick={() => void installed.refetch()}>Retry</Button></Alert>}
    {installed.data?.length === 0 && <Paper withBorder p="md"><Text size="sm" c="dimmed">No plugins installed.</Text></Paper>}
    {installed.data?.map((plugin) => <Paper key={plugin.id} withBorder p="md">
      <Stack gap="xs">
        <Group justify="space-between" wrap="nowrap">
          <Text fw={600} style={{ overflowWrap: "anywhere" }}>{plugin.name}</Text>
          <Button size="xs" variant="subtle" leftSection={<IconTrash size={14} />} disabled={remove.isPending}
            aria-label={`Remove ${plugin.name}`} onClick={() => askRemove(plugin)}>Remove</Button>
        </Group>
        {plugin.description && <Text size="sm">{plugin.description}</Text>}
        <PluginFolders folders={plugin.folders} />
      </Stack>
    </Paper>)}
    {request && <PluginInstallModal opened={opened} request={request} onClose={() => setOpened(false)} />}
  </Stack>;
}
