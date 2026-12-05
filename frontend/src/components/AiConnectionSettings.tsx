import { Alert, Button, Code, CopyButton, Group, Paper, SegmentedControl, Stack, Switch, Text, Title } from "@mantine/core";
import { notifications } from "@mantine/notifications";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { IconCheck, IconCopy } from "@tabler/icons-react";

import { getMcpSettings, putMcpSettings, type McpPolicies, type McpSettings } from "../api";
import { POLICY_ROWS } from "../features/mcp/mcpPolicy";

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
              <Text size="sm" c="dimmed">Off by default. Clients can read and calculate. Creating or changing things follows the choices below, and nothing is ever deleted.</Text>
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
          <Stack gap="sm">
            <div>
              <Text fw={600}>What assistants may do</Text>
              <Text size="sm" c="dimmed">
                Reading and calculating for a figure is always allowed while the connection is on. For the rest, CellXplorer asks you in Activity Center before the action runs when set to Ask. Nothing is ever deleted.
              </Text>
            </div>
            {POLICY_ROWS.map((row) => (
              <Group key={row.category} justify="space-between" wrap="nowrap" align="flex-start">
                <div>
                  <Text size="sm" fw={600}>{row.label}</Text>
                  <Text size="xs" c="dimmed">{row.description}</Text>
                </div>
                <SegmentedControl
                  size="xs"
                  aria-label={`${row.label} actions`}
                  data={row.values}
                  value={data?.policies[row.category] ?? row.values[0].value}
                  disabled={!data?.enabled || update.isPending}
                  onChange={(value) => update.mutate({ policies: { [row.category]: value } as Partial<McpPolicies> })}
                />
              </Group>
            ))}
            <Group justify="space-between" wrap="nowrap" align="flex-start">
              <div>
                <Text size="sm" fw={600}>Approve in the AI client too</Text>
                <Text size="xs" c="dimmed">
                  Clients that support it also show the question themselves. Whichever answer comes first counts, and you can still answer in Activity Center.
                </Text>
              </div>
              <Switch
                checked={data?.approve_in_client ?? true}
                disabled={!data?.enabled || update.isPending}
                aria-label="Approve in the AI client too"
                onChange={(event) => update.mutate({ approve_in_client: event.currentTarget.checked })}
              />
            </Group>
          </Stack>
        </Paper>
        {data?.enabled && (
          <Stack gap="md">
            <CopyBlock label="Add to Codex" value={data.bridge.codex_command} />
            <CopyBlock label="Other clients (mcpServers JSON)" value={data.bridge.mcp_servers_json} />
            <Text size="sm" c="dimmed">
              CellXplorer asks you itself where it matters, so a client may run its tools without its own prompt. To have Codex also ask before anything other than reading, add{" "}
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
