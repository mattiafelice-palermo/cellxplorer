import { ActionIcon, Alert, Anchor, Badge, Button, Checkbox, Collapse, Group, Modal, Paper, Select, Stack, Switch, Text, TextInput, Title, Tooltip } from "@mantine/core";
import { notifications } from "@mantine/notifications";
import { IconChevronDown, IconFolderPlus, IconInfoCircle, IconRefresh, IconTrash } from "@tabler/icons-react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { lazy, Suspense, useEffect, useId, useRef, useState } from "react";
import { get, post, put } from "../api";
import type { FileSearchConfig, FileSearchSettings as Settings } from "../importSearch";
import { searchLocationName, searchRootStatus, searchMonitorStatus } from "../importSearch";
import { importPathsEqual } from "../importPathBreadcrumbs";

import { SearchIndexProgress, searchIndexProgressLabel } from "./SearchIndexProgress";
import { SearchAttentionModal } from "./SearchAttentionModal";
import { searchRootHasAttentionFiles } from "../searchAttention";

const FolderPicker = lazy(() => import("./ImportFilesystemPickerModal").then((module) => ({ default: module.ImportFilesystemPickerModal })));

// The backend's generic hint for unread headers (import_search_index.py); the
// attention list replaces it, so the card shows View files instead.
const HEADER_RETRY_HINT = "Some source headers could not be read.";

function SearchHelp({ label, text }: { label: string; text: string }) {
  return <Tooltip label={text} multiline w={320} withArrow events={{ hover: true, focus: true, touch: true }}>
    <ActionIcon size="sm" variant="subtle" color="gray" aria-label={`About ${label}`}><IconInfoCircle size={15} /></ActionIcon>
  </Tooltip>;
}

export function FileSearchSettings({ initialPath, onDialogChange, compact = false, initialBrowse = false }: { initialPath?: string | null; onDialogChange?: (opened: boolean) => void; compact?: boolean; initialBrowse?: boolean }) {
  const queryClient = useQueryClient();
  const refreshId = useId();
  const query = useQuery({ queryKey: ["file-search-settings"], queryFn: () => get<Settings>("/api/import-search/settings"), refetchInterval: 2000,
    // React Query pauses intervals while the page is hidden (a covered or minimized
    // window, a background pane); the card then froze at its last state until reload.
    refetchIntervalInBackground: true });
  const [adding, setAdding] = useState(false);
  const [path, setPath] = useState(initialPath ?? "");
  const [browse, setBrowse] = useState(initialBrowse);
  const [rebuilding, setRebuilding] = useState(false);
  const [advanced, setAdvanced] = useState(!compact);
  const [refreshRoot, setRefreshRoot] = useState<string | null>(null);
  const [attentionRoot, setAttentionRoot] = useState<string | null>(null);
  // The dialog returns focus to the View files link that opened it; when the
  // list emptied, that link is gone, so once the dialog has closed focus goes
  // to the location's Rescan instead of the page.
  const lastAttentionRoot = useRef<string | null>(null);
  const closeAttention = () => {
    lastAttentionRoot.current = attentionRoot;
    setAttentionRoot(null);
  };
  const attentionClosed = () => {
    const id = lastAttentionRoot.current;
    lastAttentionRoot.current = null;
    if (id === null || document.activeElement !== document.body) return;
    document.querySelector<HTMLElement>(`[data-rescan-root="${CSS.escape(id)}"]`)?.focus();
  };
  useEffect(() => { onDialogChange?.(rebuilding || browse || attentionRoot !== null); return () => onDialogChange?.(false); }, [rebuilding, browse, attentionRoot, onDialogChange]);
  const saving = useRef(false);
  const mutation = useMutation({
    onSettled: () => { saving.current = false; },
    mutationFn: (config: FileSearchConfig) => put<Settings>("/api/import-search/settings", config),
    onSuccess: async (result) => { await queryClient.cancelQueries({ queryKey: ["file-search-settings"] }); queryClient.setQueryData(["file-search-settings"], result); setAdding(false); setBrowse(false); },
    onError: (error: Error) => notifications.show({ color: "red", message: error.message }),
  });
  const operation = useMutation({
    mutationFn: ({ url, body }: { url: string; body?: unknown }) => post(url, body ?? {}),
    onSuccess: () => { setRebuilding(false); void queryClient.invalidateQueries({ queryKey: ["file-search-settings"] }); },
    onError: (error: Error) => notifications.show({ color: "red", message: error.message }),
  });
  const config = query.data?.config;
  const save = (patch: Partial<FileSearchConfig>) => {
    if (!config || saving.current || operation.isPending) return;
    saving.current = true;
    mutation.mutate({ ...config, ...patch });
  };
  const busy = mutation.isPending || operation.isPending;
  return <Stack gap="md">
    {!compact && <Group gap="xs"><Title order={4}>File search</Title><SearchHelp label="file search" text="Search the folders you choose, including network locations. The catalog stays on this computer. Scanning runs in the background; progress appears in Activity Center → Processing. Offline locations keep their last known results." /></Group>}
    {mutation.isError && <Alert color="red" title="Could not save search settings">
      The last confirmed settings are shown. {mutation.error.message} Change the setting again to retry.
    </Alert>}
    {query.isError && <Alert color="red">Could not load search settings. <Button variant="subtle" onClick={() => void query.refetch()}>Retry</Button></Alert>}
    {config && <>
      <Group gap="xs"><Button size="sm" disabled={busy} leftSection={<IconFolderPlus size={16} />} onClick={() => { setPath(initialPath ?? ""); setBrowse(true); }}>Add search location</Button>{initialPath && <Tooltip label={initialPath}><Button size="sm" variant="default" disabled={busy || config.roots.some((r) => importPathsEqual(r.path, initialPath))} onClick={() => save({ roots: [...config.roots, { id: crypto.randomUUID(), path: initialPath, enabled: true }] })}>Add {searchLocationName(initialPath)}</Button></Tooltip>}<Button size="sm" variant="default" leftSection={<IconRefresh size={16} />} disabled={busy || !config.roots.some((r) => r.enabled)} onClick={() => operation.mutate({ url: "/api/import-search/refresh" })}>Refresh all</Button><Button size="sm" variant="default" disabled={busy} onClick={() => save({ paused: !config.paused })}>{config.paused ? "Resume indexing" : "Pause indexing"}</Button><Button size="compact-sm" variant="subtle" onClick={() => setAdding((value) => !value)}>Enter path</Button></Group>
      {adding && <Group align="flex-end" wrap="nowrap"><TextInput label="Search location path" placeholder="C:\\Data or \\\\server\\share" value={path} onChange={(event) => setPath(event.currentTarget.value)} style={{ flex: 1 }} /><Button disabled={!path.trim() || busy} onClick={() => save({ roots: [...config.roots, { id: crypto.randomUUID(), path: path.trim(), enabled: true }] })}>Add location</Button></Group>}
      {!config.roots.length && <Paper withBorder p="md"><Text size="sm" c="dimmed">No search locations added.</Text></Paper>}
      {config.roots.map((root) => {
        const state = query.data?.roots.find((item) => item.id === root.id);
        const hours = root.refresh_hours ?? config.refresh_hours;
        const acknowledged = Boolean(root.network_load_acknowledged);
        const saveRoot = (patch: Partial<typeof root>) => save({ roots: config.roots.map((r) => r.id === root.id ? { ...r, ...patch } : r) });
        return <Paper key={root.id} withBorder p="sm"><Stack gap="xs">
          <Group wrap="nowrap"><Switch aria-label={`Enable ${root.path}`} checked={root.enabled} disabled={busy} onChange={(event) => save({ roots: config.roots.map((r) => r.id === root.id ? { ...r, enabled: event.currentTarget.checked } : r) })} /><Text size="sm" fw={600} style={{ flex: 1, overflowWrap: "anywhere" }}>{root.path}</Text><Badge variant="light" color={state?.status === "offline" ? "red" : state?.status === "needs_attention" ? "orange" : "gray"}>{!root.enabled ? "Disabled" : config.paused && ["queued", "scanning", "paused"].includes(state?.status ?? "") ? "Indexing paused" : searchRootStatus(state?.status ?? "queued")}</Badge></Group>
          <Group gap="xs"><Badge variant="light" color={state?.monitor_state === "connected" ? "teal" : state?.monitor_state === "refresh_only" ? "orange" : "gray"}>{searchMonitorStatus(!root.enabled ? "disabled" : state?.monitor_state ?? "connecting")}</Badge><SearchHelp label={`monitoring ${root.path}`} text="Discovery counts candidates before format checks. Unsupported files are excluded as headers are checked, so searchable counts may decrease. Pending files may not yet have searchable metadata. One recursive subscription listens for changes in this location. Connected locations watch live changes. Scan on startup controls when to check for changes made while closed. Reconnecting or losing notifications triggers a scan. Connection alone cannot guarantee that every network device reports every change." /><Text size="xs" c="dimmed">{state?.next_refresh ? `Next refresh ${new Date(state.next_refresh).toLocaleString()}` : state?.monitor_state === "refresh_only" && !hours ? "Manual refresh only" : null}</Text></Group>
          <Group justify="space-between" wrap="nowrap" align="center"><Text size="xs" c="dimmed" style={{ flex: 1, minWidth: 0 }}>{state?.count ?? 0} searchable candidates / {state?.pending ?? 0} pending / {state?.excluded ?? 0} excluded / {state?.metadata_ready ?? 0} with metadata / {state?.metadata_unavailable ?? 0} metadata unavailable{state?.online_only ? ` / ${state.online_only} online only` : ""}{state?.damaged ? ` / ${state.damaged} damaged` : ""}{state?.last_success ? ` · Last full scan ${new Date(state.last_success).toLocaleString()}` : " · Not scanned yet"}{searchRootHasAttentionFiles(state) && <>{" · "}<Anchor component="button" type="button" size="xs" aria-haspopup="dialog" onClick={() => setAttentionRoot(root.id)}>View files</Anchor></>}</Text><Group gap="xs" wrap="nowrap"><Button size="xs" variant="default" data-rescan-root={root.id} disabled={busy || !root.enabled} onClick={() => operation.mutate({ url: "/api/import-search/refresh", body: { root_id: root.id } })}>Rescan</Button><Button size="xs" variant="subtle" leftSection={<IconTrash size={14} />} disabled={busy} onClick={() => save({ roots: config.roots.filter((r) => r.id !== root.id) })}>Remove</Button></Group></Group>
          {state?.status === "scanning" && <SearchIndexProgress phase={state.scan_phase} discovered={state.discovered} completed={state.headers_completed} total={state.headers_total} />}
          {state?.scan_phase === "complete" && ["ready", "needs_attention"].includes(state.status) && <Text size="xs" c="dimmed" role="status">{searchIndexProgressLabel("complete", state.discovered ?? 0, state.headers_completed ?? 0, state.headers_total ?? 0)}</Text>}
          {state?.startup_catch_up && <Text size="xs" c="dimmed">
            Startup catch-up due {new Date(state.startup_catch_up).toLocaleString()}
          </Text>}
          {state?.monitor_message && <Text size="xs" c={state.monitor_state === "refresh_only" ? "orange" : "dimmed"}>{state.monitor_message}{state.monitor_state === "refresh_only" ? hours ? ` Refreshes every ${hours} hours while the app runs.` : " Use Rescan to update results." : ""}</Text>}
          {state?.message && !(state.message.startsWith(HEADER_RETRY_HINT) && searchRootHasAttentionFiles(state)) && <Text size="xs" c="dimmed">{state.message}</Text>}
          <Button size="compact-xs" variant="subtle" style={{ alignSelf: "flex-start" }} rightSection={<IconChevronDown size={14} style={{ transform: refreshRoot === root.id ? "rotate(180deg)" : undefined }} />} aria-expanded={refreshRoot === root.id} onClick={() => setRefreshRoot(refreshRoot === root.id ? null : root.id)}>Refresh settings</Button>
          <Collapse in={refreshRoot === root.id}><Stack gap="xs">
            <Group gap="xs" align="flex-end">
              <Select size="sm" label="Scan on startup" aria-label={`Scan on startup for ${root.path}`}
                style={{ flex: "1 1 200px" }} allowDeselect={false} disabled={busy}
                value={String(root.startup_reuse_hours ?? 0)}
                data={[{ value: "0", label: "Every launch" }, { value: "24", label: "Reuse for 1 day" },
                  { value: "72", label: "Reuse for 3 days" }, { value: "168", label: "Reuse for 7 days" }]}
                onChange={value => value && saveRoot({ startup_reuse_hours: Number(value) as typeof root.startup_reuse_hours })} />
              <Select style={{ flex: "1 1 200px" }} allowDeselect={false} label="Fallback refresh interval" aria-label={`Fallback refresh interval for ${root.path}`} size="sm" value={String(hours)} disabled={busy} data={[{ value: "0", label: "Manual only" }, ...[1, 4, 12, 24, 72, 168].map((value) => ({ value: String(value), label: value === 1 ? "Every hour" : value === 24 ? "Every day (recommended)" : value === 72 ? "Every 3 days" : value === 168 ? "Every week" : `Every ${value} hours`, disabled: value < 24 && !acknowledged }))]} onChange={(value) => value && saveRoot({ refresh_hours: Number(value) })} />
            </Group>
            <Text size="xs" c="dimmed">Connected locations still watch live changes. Reuse starts at the last successful full scan.
              Changes made while closed may be missing until the next scan. Rescan checks now.</Text>
            <Checkbox size="sm" checked={acknowledged} disabled={busy} label="I understand frequent scans can increase network/server load and should be avoided for large shared folders used by multiple people." onChange={(event) => saveRoot({ network_load_acknowledged: event.currentTarget.checked, ...(!event.currentTarget.checked && hours > 0 && hours < 24 ? { refresh_hours: 24 } : {}) })} />
            <Text size="xs" c="dimmed">Fallback runs only when live monitoring is unavailable. Manual only turns off that timer. Startup catch-up and recovery still run.</Text>
          </Stack></Collapse>
        </Stack></Paper>;
      })}
      <Button size="compact-sm" variant="subtle" rightSection={<IconChevronDown size={14} style={{ transform: advanced ? "rotate(180deg)" : undefined }} />} aria-expanded={advanced} onClick={() => setAdvanced((value) => !value)}>Indexing settings</Button>
      <Collapse in={advanced}><Paper withBorder p="md"><Stack gap="md">
        <Stack gap="xs">
          <Group gap="xs"><Text size="sm" fw={500}>Indexed formats</Text><SearchHelp label="indexed formats" text="Only these source formats are indexed. Excel files must be structured Neware exports; arbitrary spreadsheets are unsupported." /></Group>
          <Checkbox.Group aria-label="Indexed formats" value={config.formats} onChange={(formats) => save({ formats })}><Group>{[".ndax", ".mpr", ".xlsx", ".txt", ".csv", ".NNN"].map((format) => <Checkbox key={format} disabled={busy} value={format} label={format === ".xlsx" ? "Neware / Maccor .xlsx" : [".txt", ".csv"].includes(format) ? `Maccor ${format}` : format === ".NNN" ? "Maccor binary (.001–.999)" : format} />)}</Group></Checkbox.Group>
        </Stack>
        <Group gap="xs"><Switch label="Search source metadata" checked={config.metadata_enabled} disabled={busy} onChange={(event) => save({ metadata_enabled: event.currentTarget.checked })} /><SearchHelp label="source metadata" text="Search barcode, remarks, part number, start time and technique when available in the source header. Turning this off stops metadata indexing and hides metadata matches; workbook format checks continue." /></Group>
        <Stack gap={4}>
          <Group gap="xs"><Text component="label" htmlFor={refreshId} size="sm" fw={500}>Default fallback for new locations</Text><SearchHelp label="automatic refresh" text="When live monitoring is unavailable, refresh runs in the background at this interval while the app is open. Each existing location has its own Refresh settings. Automatic scans are staggered and run one at a time." /></Group>
          <Select id={refreshId} aria-label="Default fallback for new locations" data={[{ value: "0", label: "Manual only" }, { value: "24", label: "Every day" }, { value: "72", label: "Every 3 days" }, { value: "168", label: "Every week" }]} value={String(config.refresh_hours)} disabled={busy} onChange={(value) => save({ refresh_hours: Number(value) })} />
        </Stack>
        <Group gap="xs"><Button variant="default" disabled={busy} onClick={() => setRebuilding(true)}>Rebuild catalog</Button><SearchHelp label="rebuilding or removing locations" text="Rebuilding or removing a location changes only the search catalog. Your source files and Cell Database are preserved." /></Group>
      </Stack></Paper></Collapse>
      <Modal opened={rebuilding} onClose={() => setRebuilding(false)} title="Rebuild search catalog"><Stack><Text size="sm">Recreate indexed file information from enabled search locations? Search results will return as scanning progresses.</Text><Group justify="flex-end"><Button variant="default" onClick={() => setRebuilding(false)}>Cancel</Button><Button loading={operation.isPending} onClick={() => operation.mutate({ url: "/api/import-search/rebuild" })}>Rebuild</Button></Group></Stack></Modal>
      {(() => {
        const attentionState = query.data?.roots.find((item) => item.id === attentionRoot);
        return <SearchAttentionModal rootId={attentionRoot} rootPath={attentionState?.path ?? config.roots.find((r) => r.id === attentionRoot)?.path ?? ""} scanning={["queued", "scanning"].includes(attentionState?.status ?? "")} paused={config.paused || attentionState?.status === "paused"} onClose={closeAttention} onExited={attentionClosed} />;
      })()}
      {browse && <Suspense fallback={<Text size="sm">Opening folder chooser…</Text>}><FolderPicker opened loading={mutation.isPending} mode="folder" folderPurpose="search" initialPath={path || initialPath} onClose={() => setBrowse(false)} onFolderConfirm={(folder) => save({ roots: [...config.roots, { id: crypto.randomUUID(), path: folder, enabled: true }] })} /></Suspense>}
    </>}
  </Stack>;
}
