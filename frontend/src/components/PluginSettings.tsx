import { Alert, Badge, Button, FileButton, Group, Modal, Paper, Stack, Text, Title } from "@mantine/core";
import { modals } from "@mantine/modals";
import { notifications } from "@mantine/notifications";
import { IconPlus, IconTrash } from "@tabler/icons-react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useRef, useState } from "react";

import { del, get, post } from "../api";

interface Plugin {
  id: string;
  name: string;
  description: string | null;
  folders: string[];
}

/** Larger than any plugin; the server checks the content. */
const MAX_FILE_BYTES = 64 * 1024;
const PLUGINS_QUERY = ["plugins"] as const;

function PluginFolders({ folders }: { folders: string[] }) {
  return <Stack gap={2}>
    <Text size="xs" c="dimmed">{folders.length ? "Looks for cell files in" : "Looks for cell files in your search locations and tracked folders."}</Text>
    {folders.map((folder) => <Text key={folder} size="sm" ff="monospace" style={{ overflowWrap: "anywhere" }}>{folder}</Text>)}
  </Stack>;
}

/** Spec 139: small files that let another program open new analyses here. */
export function PluginSettings() {
  const queryClient = useQueryClient();
  const installed = useQuery({ queryKey: PLUGINS_QUERY, queryFn: () => get<Plugin[]>("/api/plugins") });
  const [opened, setOpened] = useState(false);
  // Kept while the dialog closes, so its text does not vanish first.
  const [candidate, setCandidate] = useState<{ text: string; plugin: Plugin; replaces: boolean } | null>(null);
  const resetFile = useRef<() => void>(null);
  const refresh = () => queryClient.invalidateQueries({ queryKey: PLUGINS_QUERY });

  const check = useMutation({
    mutationFn: async (file: File) => {
      if (file.size > MAX_FILE_BYTES) throw new Error("This file is not a CellXplorer plugin.");
      const text = await file.text();
      return { text, ...await post<{ plugin: Plugin; replaces: boolean }>("/api/plugins/check", { text }) };
    },
    onSuccess: (result) => { setCandidate(result); setOpened(true); },
    // The same file can be chosen again after it was corrected.
    onSettled: () => resetFile.current?.(),
  });
  const install = useMutation({
    mutationFn: (text: string) => post<Plugin>("/api/plugins", { text }),
    onSuccess: (plugin) => {
      setOpened(false);
      void refresh();
      notifications.show({ color: "teal", message: `${plugin.name} is installed.` });
    },
  });
  const remove = useMutation({
    mutationFn: (plugin: Plugin) => del(`/api/plugins/${plugin.id}`),
    onSettled: refresh,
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
        <Text size="sm" c="dimmed">A plugin lets another program open new analyses in CellXplorer.</Text>
      </div>
      <FileButton accept=".cellxplorer-plugin,.json" resetRef={resetFile} onChange={(file) => file && check.mutate(file)}>
        {(props) => <Button {...props} leftSection={<IconPlus size={16} />} loading={check.isPending} style={{ flexShrink: 0 }}>Install plugin</Button>}
      </FileButton>
    </Group>
    {check.isError && <Alert color="red" title="This plugin could not be read">{check.error.message}</Alert>}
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

    <Modal opened={opened} onClose={() => !install.isPending && setOpened(false)}
      title={candidate?.replaces ? "Replace plugin" : "Install plugin"}>
      {candidate && <Stack gap="md">
        <Stack gap="xs">
          <Group gap="xs"><Text fw={600}>{candidate.plugin.name}</Text>{candidate.replaces && <Badge variant="light" color="gray">Installed</Badge>}</Group>
          {candidate.plugin.description && <Text size="sm">{candidate.plugin.description}</Text>}
          <PluginFolders folders={candidate.plugin.folders} />
        </Stack>
        <Text size="sm" c="dimmed">Install it only if you trust where the file came from. CellXplorer still asks before it imports or creates anything.</Text>
        {install.isError && <Alert color="red" p="xs">{install.error.message}</Alert>}
        <Group justify="flex-end" gap="sm">
          <Button variant="default" disabled={install.isPending} onClick={() => setOpened(false)}>Cancel</Button>
          <Button loading={install.isPending} onClick={() => install.mutate(candidate.text)}>{candidate.replaces ? "Replace" : "Install"}</Button>
        </Group>
      </Stack>}
    </Modal>
  </Stack>;
}
