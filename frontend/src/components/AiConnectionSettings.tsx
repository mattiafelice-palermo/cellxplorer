import { Alert, Button, Code, CopyButton, Group, Paper, Stack, Switch, Text, Title } from "@mantine/core";
import { notifications } from "@mantine/notifications";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { IconCheck, IconCopy } from "@tabler/icons-react";

import { getMcpSettings, putMcpSettings, type McpSettings } from "../api";

export const MCP_SETTINGS_QUERY_KEY = ["mcp-settings"];

export function describeLastContact(settings: Pick<McpSettings, "last_contact_at" | "last_client_name">, now = Date.now()): string {
  if (!settings.last_contact_at) return "No client has connected yet.";
  const seconds = Math.max(0, Math.round((now - Date.parse(settings.last_contact_at)) / 1000));
  const ago = seconds < 60 ? "just now"
    : seconds < 3600 ? `${Math.floor(seconds / 60)} min ago`
    : seconds < 86400 ? `${Math.floor(seconds / 3600)} h ago`
    : `${Math.floor(seconds / 86400)} d ago`;
  return `Last used by ${settings.last_client_name ?? "an AI client"} ${ago}.`;
}

function CopyBlock({ label, value }: { label: string; value: string }) {
  return (
    <Stack gap={4}>
      <Group justify="space-between" wrap="nowrap">
        <Text size="sm" fw={600}>{label}</Text>
        <CopyButton value={value} timeout={1500}>
          {({ copied, copy }) => (
            <Button size="xs" variant="default" leftSection={copied ? <IconCheck size={14} /> : <IconCopy size={14} />} onClick={copy}>
              {copied ? "Copied" : "Copy"}
            </Button>
          )}
        </CopyButton>
      </Group>
      <Code block style={{ whiteSpace: "pre-wrap", wordBreak: "break-all" }}>{value}</Code>
    </Stack>
  );
}

export function AiConnectionSettings() {
  const queryClient = useQueryClient();
  const settings = useQuery({
    queryKey: MCP_SETTINGS_QUERY_KEY,
    queryFn: getMcpSettings,
    refetchInterval: 10_000,
  });
  const update = useMutation({
    mutationFn: putMcpSettings,
    onSuccess: (next) => queryClient.setQueryData(MCP_SETTINGS_QUERY_KEY, next),
    onError: () => notifications.show({ message: "Could not change the AI connection.", color: "red" }),
    onSettled: () => queryClient.invalidateQueries({ queryKey: MCP_SETTINGS_QUERY_KEY }),
  });
  const data = settings.data;

  return (
    <Paper withBorder p="lg">
      <Stack gap="md">
        <div>
          <Title order={4}>AI connection</Title>
          <Text size="sm" c="dimmed">
            When on, an AI client you connect can read cell and analysis names, per-cycle values and figures from this library. What it reads is sent to that client's AI provider.
          </Text>
        </div>
        {settings.isError && <Alert color="red" variant="light">Could not read the AI connection settings.</Alert>}
        <Paper withBorder p="md">
          <Group justify="space-between" wrap="nowrap">
            <div>
              <Text fw={600}>Allow AI clients to use this library</Text>
              <Text size="sm" c="dimmed">Off by default. Clients can read and calculate; they cannot edit, delete or move anything.</Text>
            </div>
            <Switch
              checked={data?.enabled ?? false}
              disabled={!data || update.isPending}
              aria-label="Allow AI clients to use this library"
              onChange={(event) => update.mutate({ enabled: event.currentTarget.checked })}
            />
          </Group>
        </Paper>
        <Paper withBorder p="md">
          <Group justify="space-between" wrap="nowrap">
            <div>
              <Text fw={600}>Allow saving new analyses</Text>
              <Text size="sm" c="dimmed">Lets a client save its work as a new analysis. Existing analyses are never changed.</Text>
            </div>
            <Switch
              checked={data?.allow_save ?? false}
              disabled={!data?.enabled || update.isPending}
              aria-label="Allow saving new analyses"
              onChange={(event) => update.mutate({ allow_save: event.currentTarget.checked })}
            />
          </Group>
        </Paper>
        {data?.enabled && (
          <Stack gap="md">
            <CopyBlock label="Add to Codex" value={data.bridge.codex_command} />
            <CopyBlock label="Other clients (mcpServers JSON)" value={data.bridge.mcp_servers_json} />
            <Text size="sm" c="dimmed">
              Each tool tells the client whether it only reads, and that none changes or deletes existing data. Clients use this to decide when to ask you before a call. To have Codex ask before anything other than reading (tasks, figures, saving), add{" "}
              <Code>default_tools_approval_mode = "writes"</Code> under <Code>[mcp_servers.{data.bridge.server_name}]</Code> in Codex's <Code>config.toml</Code>.
            </Text>
            {!data.bridge.installed && (
              <Text size="xs" c="dimmed">Development command: it runs the bridge from this source checkout.</Text>
            )}
            <Text size="sm" c="dimmed">{describeLastContact(data)}</Text>
          </Stack>
        )}
      </Stack>
    </Paper>
  );
}
