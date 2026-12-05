import {
  Alert, Badge, Button, Checkbox, Code, CopyButton, Group, Modal, MultiSelect, Paper, SegmentedControl, Stack, Switch, Text,
  TextInput, Title,
} from "@mantine/core";
import { notifications } from "@mantine/notifications";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { IconCheck, IconCopy, IconPlayerPlay, IconPlus, IconRefresh, IconTrash } from "@tabler/icons-react";
import { useEffect, useRef, useState } from "react";

import {
  applyMcpClientConfig, createMcpClient, detectMcpClientConfig, get, getMcpSettings, newMcpClientKey, previewMcpClientConfig,
  putMcpSettings, revokeMcpClient, testMcpClient,
  type McpClient, type McpConfigPreview, type McpConfigTarget, type McpIssuedKey, type McpPolicies, type McpSettings,
  type McpTestResult, type Tree,
} from "../api";
import {
  CONFIG_TARGETS, KEY_NOTICE, NEVER_SHARED, SHARE_FIELDS, folderChoices, lastCallText, scopeSummary, scopeUpdate,
} from "../features/mcp/mcpAccessPolicy";
import { AiHelp } from "../features/mcp/AiHelp";
import {
  NAME_HINT, connectButtonLabel, connectChoices, connectedMessage, defaultConnectionName, type ConnectChoiceId,
} from "../features/mcp/mcpConnectPolicy";
import { SETTINGS_LABELS } from "../features/mcp/mcpHelpContent";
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

function errorText(error: unknown, fallback: string): string {
  return error instanceof Error && error.message ? error.message : fallback;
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

function TestSteps({ result }: { result: McpTestResult }) {
  return (
    <Stack gap={2}>
      {result.steps.map((step) => (
        <Text key={step.name} size="xs" c={step.ok ? "teal" : "red"}>
          {step.ok ? "Passed" : "Failed"} · {step.name}: {step.detail}
        </Text>
      ))}
      <Text size="xs" c="dimmed">
        The test runs the client's own command with a temporary key. It cannot see the key saved inside the AI client; if that client says it was refused, give it a new key.
      </Text>
    </Stack>
  );
}

/** The one-time view of a key: the commands that carry it and the two guided setups. */
function IssuedKeyPanel({
  issued, onDone, initialTarget = null, jsonFirst = false,
}: { issued: McpIssuedKey; onDone: () => void; initialTarget?: McpConfigTarget | null; jsonFirst?: boolean }) {
  const [preview, setPreview] = useState<McpConfigPreview | null>(null);
  const [opening, setOpening] = useState<McpConfigTarget | null>(null);
  const queryClient = useQueryClient();
  const detected = useQuery({ queryKey: ["mcp-client-config-detect"], queryFn: detectMcpClientConfig });
  const previewMutation = useMutation({
    mutationFn: (target: McpConfigTarget) => previewMcpClientConfig({ target, client_id: issued.client.id, key: issued.key }),
    onSuccess: setPreview,
    onError: (error) => notifications.show({ message: errorText(error, "Could not prepare the change."), color: "red" }),
  });
  const apply = useMutation({
    mutationFn: (target: McpConfigTarget) => applyMcpClientConfig({ target, client_id: issued.client.id, key: issued.key }),
    onSuccess: (done) => {
      setPreview(null);
      // The file now exists, so the client is found.
      void queryClient.invalidateQueries({ queryKey: ["mcp-client-config-detect"] });
      notifications.show({
        message: `${connectedMessage(done.client)}${done.backup ? " The previous file was kept as a backup." : ""}`,
        color: "teal",
      });
    },
    onError: (error) => notifications.show({ message: errorText(error, "Could not write the configuration."), color: "red" }),
  });

  // A guided connect opens its preview at once. Cancelling it leaves this panel, so the one-time key is never lost.
  // A plain call, not the mutation: a mutation started from a mount effect can keep its button
  // loading after React's development double mount.
  const opened = useRef(false);
  useEffect(() => {
    if (!initialTarget || opened.current) return;
    opened.current = true;
    setOpening(initialTarget);
    previewMcpClientConfig({ target: initialTarget, client_id: issued.client.id, key: issued.key })
      .then(setPreview)
      .catch((error) => notifications.show({ message: errorText(error, "Could not prepare the change."), color: "red" }))
      .finally(() => setOpening(null));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const commandBlock = <CopyBlock key="command" label="Add to Codex (command)" value={issued.bridge.codex_command} />;
  const jsonBlock = <CopyBlock key="json" label="Other clients (mcpServers JSON)" value={issued.bridge.mcp_servers_json} />;

  return (
    <Paper withBorder p="md">
      <Stack gap="sm">
        <Group justify="space-between" wrap="nowrap" align="flex-start">
          <div>
            <Text fw={600}>Connect {issued.client.name}</Text>
            <Text size="sm" c="dimmed">{KEY_NOTICE}</Text>
          </div>
          <Button size="xs" variant="default" style={{ flexShrink: 0 }} onClick={onDone}>Done</Button>
        </Group>
        <Group gap="xs">
          {CONFIG_TARGETS.map(({ target, label }) => (
            <Button
              key={target}
              size="xs"
              variant="default"
              loading={opening === target || (previewMutation.isPending && previewMutation.variables === target)}
              onClick={() => previewMutation.mutate(target)}
            >
              {label === "Codex" ? SETTINGS_LABELS.addToCodex : SETTINGS_LABELS.addToClaudeDesktop}{detected.data && !detected.data[target] ? " (not found)" : ""}
            </Button>
          ))}
        </Group>
        {jsonFirst && (
          <Text size="sm" c="dimmed">Paste this into the MCP server settings of your client.</Text>
        )}
        {jsonFirst ? [jsonBlock, commandBlock] : [commandBlock, jsonBlock]}
        <Text size="sm" c="dimmed">
          CellXplorer asks you itself where it matters, so a client may run its tools without its own prompt. To have Codex also ask before anything other than reading, add{" "}
          <Code>default_tools_approval_mode = "writes"</Code> under <Code>[mcp_servers.{issued.bridge.server_name}]</Code> in Codex's <Code>config.toml</Code>.
        </Text>
        {!issued.bridge.installed && (
          <Text size="xs" c="dimmed">Development command: it runs the bridge from this source checkout.</Text>
        )}
      </Stack>
      <Modal opened={preview !== null} onClose={() => setPreview(null)} title={preview ? `Add CellXplorer to ${preview.client}` : ""} size="lg">
        {preview && (
          <Stack gap="sm">
            <Text size="sm">
              {preview.action === "replace" ? "This replaces the existing CellXplorer entry in" : "This adds a CellXplorer entry to"}{" "}
              <Code>{preview.path}</Code>
              {preview.file_exists ? "." : ", a new file."}
            </Text>
            {preview.other_entries.length > 0 && (
              <Text size="sm" c="dimmed">Your other entries stay as they are: {preview.other_entries.join(", ")}.</Text>
            )}
            <Code block style={{ whiteSpace: "pre-wrap", wordBreak: "break-all" }}>{preview.entry}</Code>
            <Text size="xs" c="dimmed">
              {preview.backup ? `The current file is first copied to ${preview.backup}. ` : ""}
              The key is hidden here and written in full to the file. Nothing is written until you confirm.
            </Text>
            <Group justify="flex-end" gap="xs">
              <Button variant="default" onClick={() => setPreview(null)}>Cancel</Button>
              <Button loading={apply.isPending} onClick={() => apply.mutate(preview.target)}>Write to file</Button>
            </Group>
          </Stack>
        )}
      </Modal>
    </Paper>
  );
}

function ClientRow({
  client, onNewKey, onRevoke, busy,
}: { client: McpClient; onNewKey: () => void; onRevoke: () => void; busy: boolean }) {
  const [result, setResult] = useState<McpTestResult | null>(null);
  const test = useMutation({
    mutationFn: () => testMcpClient(client.id),
    onSuccess: setResult,
    onError: (error) => notifications.show({ message: errorText(error, "The test could not run."), color: "red" }),
  });
  return (
    <Stack gap={4}>
      <Group justify="space-between" wrap="nowrap" align="center">
        <div>
          <Group gap="xs">
            <Text size="sm" fw={600}>{client.name}</Text>
            {client.active_sessions > 0 && <Badge size="xs" variant="light" color="teal">{client.active_sessions} active</Badge>}
          </Group>
          <Text size="xs" c="dimmed">{lastCallText(client)}</Text>
        </div>
        <Group gap="xs" wrap="nowrap">
          <Button size="compact-xs" variant="default" leftSection={<IconPlayerPlay size={13} />} loading={test.isPending} onClick={() => test.mutate()}>
            {SETTINGS_LABELS.test}
          </Button>
          <Button size="compact-xs" variant="default" leftSection={<IconRefresh size={13} />} disabled={busy} onClick={onNewKey}>
            {SETTINGS_LABELS.newKey}
          </Button>
          <Button size="compact-xs" variant="light" color="red" leftSection={<IconTrash size={13} />} disabled={busy} onClick={onRevoke}>
            {SETTINGS_LABELS.revoke}
          </Button>
        </Group>
      </Group>
      {result && <TestSteps result={result} />}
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
  const [issued, setIssued] = useState<McpIssuedKey | null>(null);
  const [chosen, setChosen] = useState<ConnectChoiceId | null>(null);
  const [newName, setNewName] = useState("");
  const [issuedKind, setIssuedKind] = useState<{ target: McpConfigTarget | null; other: boolean }>({ target: null, other: false });
  const detected = useQuery({ queryKey: ["mcp-client-config-detect"], queryFn: detectMcpClientConfig, enabled: settings.data?.enabled === true });
  const [revoking, setRevoking] = useState<McpClient | null>(null);
  const [renewing, setRenewing] = useState<McpClient | null>(null);
  const tree = useQuery({ queryKey: ["tree"], queryFn: () => get<Tree>("/api/tree"), enabled: settings.data?.enabled === true });
  const refresh = () => queryClient.invalidateQueries({ queryKey: MCP_SETTINGS_QUERY_KEY });
  const update = useMutation({
    mutationFn: putMcpSettings,
    onSuccess: (next) => {
      queryClient.setQueryData(MCP_SETTINGS_QUERY_KEY, { ...next, issued_key: undefined });
      if (next.issued_key) {
        setIssuedKind({ target: null, other: false });
        setIssued(next.issued_key);
      }
      if (!next.enabled) setIssued(null);
    },
    onError: (error) => notifications.show({ message: errorText(error, "Could not change the AI connection."), color: "red" }),
    onSettled: refresh,
  });
  const addClient = useMutation({
    mutationFn: (name: string) => createMcpClient(name),
    onSuccess: (created) => {
      setIssued(created);
      setChosen(null);
      setNewName("");
    },
    onError: (error) => notifications.show({ message: errorText(error, "Could not add the client."), color: "red" }),
    onSettled: refresh,
  });
  const newKey = useMutation({
    mutationFn: newMcpClientKey,
    onSuccess: (created) => {
      setIssuedKind({ target: null, other: false });
      setIssued(created);
    },
    onError: (error) => notifications.show({ message: errorText(error, "Could not make a new key."), color: "red" }),
    onSettled: refresh,
  });
  const revoke = useMutation({
    mutationFn: revokeMcpClient,
    onSuccess: (_result, revokedId) => {
      setRevoking(null);
      // A key panel of another client, issued meanwhile, stays.
      setIssued((current) => (current && current.client.id === revokedId ? null : current));
    },
    onError: (error) => notifications.show({ message: errorText(error, "Could not revoke the client."), color: "red" }),
    onSettled: refresh,
  });
  const data = settings.data;
  const access = data?.access;
  const existingNames = (data?.clients ?? []).map((client) => client.name);
  const connectOptions = connectChoices(detected.data);
  const activeChoice = connectOptions.find((option) => option.id === chosen) ?? null;
  const choose = (id: ConnectChoiceId) => {
    const option = connectOptions.find((candidate) => candidate.id === id);
    if (!option) return;
    setChosen(id);
    setNewName(defaultConnectionName(option.defaultName, existingNames));
  };
  const connect = () => {
    if (!activeChoice || !newName.trim()) return;
    setIssuedKind({ target: activeChoice.target, other: activeChoice.target === null });
    addClient.mutate(newName.trim());
  };
  const choices = folderChoices(tree.data?.folders ?? []);
  const scopeMode = access?.scope.mode ?? "library";
  const chosenIds = (access?.scope.folder_ids ?? []).map(String);

  return (
    <Paper withBorder p="lg">
      <Stack gap="md">
        <div>
          <Title order={4}>AI connection</Title>
          <Text size="sm" c="dimmed">
            When on, an AI client you connect can read cell and analysis names, per-cycle values and figures from this library. What it reads is sent to that client's AI provider.
          </Text>
        </div>
        <AiHelp />
        {settings.isError && <Alert color="red" variant="light">Could not read the AI connection settings.</Alert>}
        <Paper withBorder p="md">
          <Group justify="space-between" wrap="nowrap">
            <div>
              <Text fw={600}>{SETTINGS_LABELS.enable}</Text>
              <Text size="sm" c="dimmed">Off by default. Clients can read and calculate. Creating or changing things follows the choices below, and nothing is ever deleted.</Text>
            </div>
            <Switch
              checked={data?.enabled ?? false}
              disabled={!data || update.isPending}
              aria-label={SETTINGS_LABELS.enable}
              onChange={(event) => update.mutate({ enabled: event.currentTarget.checked })}
            />
          </Group>
        </Paper>
        <Paper withBorder p="md">
          <Stack gap="sm">
            <div>
              <Text fw={600}>{SETTINGS_LABELS.policies}</Text>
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
                  style={{ flexShrink: 0 }}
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
                <Text size="sm" fw={600}>{SETTINGS_LABELS.approveInClient}</Text>
                <Text size="xs" c="dimmed">
                  Off by default. Turning it on trusts the AI client program: a client that can run commands could answer for you. An answer given there allows one call only; Allow for this session, Allow everything and any approval that carries accepted findings are answered only in CellXplorer. Deletions are asked there too, never to a connection started by a script or shell.
                </Text>
              </div>
              <Switch
                checked={data?.approve_in_client ?? false}
                disabled={!data?.enabled || update.isPending}
                aria-label={SETTINGS_LABELS.approveInClient}
                onChange={(event) => update.mutate({ approve_in_client: event.currentTarget.checked })}
              />
            </Group>
          </Stack>
        </Paper>
        <Paper withBorder p="md">
          <Stack gap="sm">
            <div>
              <Text fw={600}>{SETTINGS_LABELS.access}</Text>
              <Text size="sm" c="dimmed">{scopeSummary(access, choices.length)}</Text>
            </div>
            <Group justify="space-between" wrap="nowrap" align="flex-start">
              <div>
                <Text size="sm" fw={600}>{SETTINGS_LABELS.reach}</Text>
                <Text size="xs" c="dimmed">
                  Chosen folders cover cells, replicate groups and analyses placed in them, with everything below. Anything else looks like it does not exist to the assistant. Searching the file index and importing files are not limited by folders (files are not in folders yet); a cell the assistant imports goes into the folder it names, or your first chosen folder.
                </Text>
              </div>
              <SegmentedControl
                size="xs"
                style={{ flexShrink: 0 }}
                aria-label="What assistants can reach"
                data={[{ label: "Whole library", value: "library" }, { label: "Chosen folders", value: "folders" }]}
                value={scopeMode}
                disabled={!data?.enabled || update.isPending}
                onChange={(value) => {
                  update.mutate(scopeUpdate(value === "library" ? "library" : "folders", access?.scope.folder_ids ?? []));
                }}
              />
            </Group>
            {scopeMode === "folders" && (
              <MultiSelect
                size="xs"
                label="Folders the assistant may use"
                placeholder={choices.length ? "Choose folders" : "No folders yet"}
                searchable
                data={choices.map((choice) => ({ value: String(choice.id), label: choice.label }))}
                value={chosenIds}
                disabled={!data?.enabled || update.isPending}
                onChange={(values) => {
                  update.mutate(scopeUpdate("folders", values.map(Number)));
                }}
              />
            )}
            <Group justify="space-between" wrap="nowrap" align="flex-start">
              <div>
                <Text size="sm" fw={600}>{SETTINGS_LABELS.hideNames}</Text>
                <Text size="xs" c="dimmed">
                  The assistant sees "Cell 12", "Group 3" and "Analysis 8" instead of your names, in results, figures and the questions it shows. CellXplorer still shows real names. Text the assistant writes itself is kept as written.
                </Text>
              </div>
              <Switch
                checked={access?.hide_names ?? false}
                disabled={!data?.enabled || update.isPending}
                aria-label={SETTINGS_LABELS.hideNames}
                onChange={(event) => update.mutate({ hide_names: event.currentTarget.checked })}
              />
            </Group>
            <div>
              <Text size="sm" fw={600}>{SETTINGS_LABELS.extraDetails}</Text>
              <Text size="xs" c="dimmed">Off unless you tick them. {NEVER_SHARED}</Text>
              <Stack gap={6} mt={6}>
                {SHARE_FIELDS.map((field) => (
                  <Checkbox
                    key={field.key}
                    size="xs"
                    label={field.label}
                    description={field.description}
                    checked={access?.share[field.key] ?? false}
                    disabled={!data?.enabled || update.isPending}
                    onChange={(event) => update.mutate({ share: { [field.key]: event.currentTarget.checked } })}
                  />
                ))}
              </Stack>
            </div>
          </Stack>
        </Paper>
        {data?.enabled && (
          <Stack gap="md">
            {issued && (
              <IssuedKeyPanel
                key={issued.client.id + issued.key}
                issued={issued}
                onDone={() => { setIssued(null); setIssuedKind({ target: null, other: false }); }}
                initialTarget={issuedKind.target}
                jsonFirst={issuedKind.other}
              />
            )}
            <Paper withBorder p="md">
              <Stack gap="sm">
                <div>
                  <Text fw={600}>{SETTINGS_LABELS.connectAssistant}</Text>
                  <Text size="sm" c="dimmed">Choose the assistant you want to use with this library.</Text>
                </div>
                <Group gap="md" align="flex-start" role="group" aria-label={SETTINGS_LABELS.connectAssistant}>
                  {connectOptions.map((option) => (
                    <Stack key={option.id} gap={2} align="flex-start">
                      <Button
                        size="xs"
                        variant={chosen === option.id ? "light" : "default"}
                        aria-pressed={chosen === option.id}
                        onClick={() => choose(option.id)}
                      >
                        {option.label}
                      </Button>
                      {option.status && <Text size="xs" c="dimmed">{option.status}</Text>}
                    </Stack>
                  ))}
                </Group>
                {activeChoice && (
                  <Group gap="xs" align="flex-end" wrap="nowrap">
                    <TextInput
                      size="xs"
                      style={{ flex: 1 }}
                      label="Name"
                      description={NAME_HINT}
                      maxLength={60}
                      value={newName}
                      onChange={(event) => setNewName(event.currentTarget.value)}
                      onKeyDown={(event) => {
                        if (event.key === "Enter") connect();
                      }}
                    />
                    <Button size="xs" leftSection={activeChoice.target ? undefined : <IconPlus size={14} />} disabled={!newName.trim()} loading={addClient.isPending} onClick={connect}>
                      {connectButtonLabel(activeChoice)}
                    </Button>
                  </Group>
                )}
              </Stack>
            </Paper>
            <Paper withBorder p="md">
              <Stack gap="sm">
                <div>
                  <Text fw={600}>{SETTINGS_LABELS.clients}</Text>
                  <Text size="sm" c="dimmed">
                    Each client has its own key, so you can see what each one did and cut one off without affecting the others. A key is shown once, when you make it.
                  </Text>
                </div>
                {(data.clients ?? []).map((client) => (
                  <ClientRow
                    key={client.id}
                    client={client}
                    busy={newKey.isPending || revoke.isPending}
                    onNewKey={() => setRenewing(client)}
                    onRevoke={() => setRevoking(client)}
                  />
                ))}
              </Stack>
            </Paper>
            <Text size="sm" c="dimmed">{describeLastContact(data)}</Text>
          </Stack>
        )}
      </Stack>
      <Modal opened={renewing !== null} onClose={() => setRenewing(null)} title="Make a new key?" size="sm">
        <Stack gap="sm">
          <Text size="sm">
            {renewing ? `${renewing.name}'s current key stops working at once. You will need to give it the new key.` : ""}
          </Text>
          <Group justify="flex-end" gap="xs">
            <Button variant="default" onClick={() => setRenewing(null)}>Cancel</Button>
            <Button
              loading={newKey.isPending}
              onClick={() => {
                if (renewing) newKey.mutate(renewing.id, { onSettled: () => setRenewing(null) });
              }}
            >
              Make new key
            </Button>
          </Group>
        </Stack>
      </Modal>
      <Modal opened={revoking !== null} onClose={() => setRevoking(null)} title="Revoke this client?" size="sm">
        <Stack gap="sm">
          <Text size="sm">
            {revoking ? `${revoking.name} stops working at once and its open sessions end. Connect it again to give it a new key.` : ""}
          </Text>
          <Group justify="flex-end" gap="xs">
            <Button variant="default" onClick={() => setRevoking(null)}>Cancel</Button>
            <Button color="red" loading={revoke.isPending} onClick={() => revoking && revoke.mutate(revoking.id)}>Revoke</Button>
          </Group>
        </Stack>
      </Modal>
    </Paper>
  );
}
