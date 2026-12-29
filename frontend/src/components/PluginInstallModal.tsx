import { Alert, Button, Group, Loader, Modal, Stack, Text } from "@mantine/core";
import { notifications } from "@mantine/notifications";
import { IconAlertTriangle } from "@tabler/icons-react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { post } from "../api";

export interface Plugin {
  id: string;
  name: string;
  description: string | null;
  folders: string[];
}

export const PLUGINS_QUERY = ["plugins"] as const;

/** A new `id` for every file or link, so another one starts over. */
export type PluginInstallRequest = { id: number } & ({ link: string } | { text: string });

export function PluginFolders({ folders }: { folders: string[] }) {
  return <Stack gap={2}>
    <Text size="xs" c="dimmed">{folders.length ? "Looks for cell files in" : "Looks for cell files in your search locations and tracked folders."}</Text>
    {folders.map((folder) => <Text key={folder} size="sm" ff="monospace" style={{ overflowWrap: "anywhere" }}>{folder}</Text>)}
  </Stack>;
}

function PluginInstallBody({ request, onClose }: { request: PluginInstallRequest; onClose: () => void }) {
  const queryClient = useQueryClient();
  const source = "link" in request ? { link: request.link } : { text: request.text };
  const check = useQuery({
    queryKey: ["plugin-check", source],
    queryFn: () => post<{ plugin: Plugin; installed: Plugin | null }>("/api/plugins/check", source),
    retry: false, staleTime: 0, gcTime: 0, refetchOnWindowFocus: false,
  });
  const install = useMutation({
    mutationFn: () => post<Plugin>("/api/plugins", source),
    onSuccess: (plugin) => {
      void queryClient.invalidateQueries({ queryKey: PLUGINS_QUERY });
      notifications.show({ color: "teal", message: `${plugin.name} is installed.` });
      onClose();
    },
  });
  if (check.isError) {
    return <Stack gap="md">
      <Alert color="red" icon={<IconAlertTriangle size={16} />} title="This plugin cannot be installed">{check.error.message}</Alert>
      <Group justify="flex-end"><Button variant="default" onClick={onClose}>Close</Button></Group>
    </Stack>;
  }
  if (!check.data) return <Group gap="xs" py="md" role="status"><Loader size="xs" /><Text size="sm" c="dimmed">Reading the plugin…</Text></Group>;

  const { plugin, installed } = check.data;
  const same = JSON.stringify(plugin) === JSON.stringify(installed);
  const otherFolders = installed !== null && JSON.stringify(plugin.folders) !== JSON.stringify(installed.folders);
  return <Stack gap="md">
    <Stack gap="xs">
      <Text fw={600} style={{ overflowWrap: "anywhere" }}>{plugin.name}</Text>
      {plugin.description && <Text size="sm" style={{ overflowWrap: "anywhere" }}>{plugin.description}</Text>}
      <PluginFolders folders={plugin.folders} />
    </Stack>
    {otherFolders && <Alert color="orange" icon={<IconAlertTriangle size={16} />} title="This changes where files are looked for">
      <Text size="sm" style={{ overflowWrap: "anywhere" }}>
        {installed.name} is installed and uses {installed.folders.length ? installed.folders.join(", ") : "no folder of its own"}.
      </Text>
    </Alert>}
    <Text size="sm" c="dimmed">{same
      ? "This plugin is already installed."
      : "Install it only if you trust where it came from. CellXplorer still asks before it imports or creates anything."}</Text>
    {install.isError && <Alert color="red" p="xs">{install.error.message}</Alert>}
    <Group justify="flex-end" gap="sm">
      {same ? <Button variant="default" onClick={onClose}>Close</Button> : <>
        <Button variant="default" disabled={install.isPending} onClick={onClose}>Cancel</Button>
        <Button loading={install.isPending} onClick={() => install.mutate()}>{installed ? "Replace" : "Install"}</Button>
      </>}
    </Group>
  </Stack>;
}

/** Spec 139: shows what a plugin file or an install link contains; nothing is installed before the user agrees. */
export function PluginInstallModal({ opened, request, onClose }: {
  opened: boolean;
  request: PluginInstallRequest;
  onClose: () => void;
}) {
  return <Modal opened={opened} onClose={onClose} title="Install plugin" closeOnClickOutside={false}>
    <PluginInstallBody key={request.id} request={request} onClose={onClose} />
  </Modal>;
}
