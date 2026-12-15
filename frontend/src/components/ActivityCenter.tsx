import { SearchIndexProgressBar } from "./SearchIndexProgress";
import {
  Accordion, ActionIcon, Alert, Badge, Box, Button, Divider, Group, Modal,
  Paper, Progress, ScrollArea, Stack, Tabs, Text, Tooltip,
} from "@mantine/core";
import { notifications } from "@mantine/notifications";
import { IconActivity, IconArrowRight, IconChartLine, IconCheck, IconCopy, IconRefresh, IconAlertTriangle, IconSettings, IconSparkles } from "@tabler/icons-react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";

import {
  ApiError, get, getMcpSessions, getMcpSettings, getMcpTask, getMcpTasks,
  type AnalysisFull, type AnalysisUpdateNotice, type BackgroundJob, type McpTaskSummary,
} from "../api";
import { AiSessions, MCP_SESSIONS_QUERY_KEY } from "../features/mcp/AiSessions";
import { AiTaskWatch } from "../features/mcp/AiTaskWatch";
import { actionsOldestFirst, showAiActivity, taskStatePresentation } from "../features/mcp/mcpPolicy";
import { afterTaskCopy, copyOpenView, createTaskCopy } from "../features/mcp/mcpTaskCopy";
import { importProgressCount, importProgressPercent } from "../importProgress";
import { MCP_SETTINGS_QUERY_KEY } from "../features/mcp/mcpQueryKeys";

const statusPresentation = {
  ready: { label: "Ready", color: "teal", detail: "Updated source data is available. Plots can be opened now." },
  refreshing: { label: "Refreshing", color: "teal", detail: "Saved plots and previews are being prepared in the background." },
  paused: { label: "Queued", color: "gray", detail: "Background plot preparation will resume when the app is idle." },
  preparing_data: { label: "Preparing data", color: "teal", detail: "The attached source is still being parsed." },
  needs_attention: { label: "Needs attention", color: "orange", detail: "Some data or plot preparation failed. Open the analysis or the Processing tab for details." },
  on_demand: { label: "On demand", color: "gray", detail: "Source data is available; this plot is prepared when opened." },
  removed: { label: "Removed", color: "gray", detail: "This analysis has been removed since the update." },
  changed_since_update: { label: "Changed since update", color: "gray", detail: "The analysis or its updated source membership changed after this notification." },
} as const;

const plural = (count: number, word: string) => `${count} ${word}${count === 1 ? "" : "s"}`;
const jobKey = (job: BackgroundJob) => `${job.token ?? job.started_at}:${job.id}`;

function UpdateEntries({ notices, onOpenAnalysis }: {
  notices: AnalysisUpdateNotice[]; onOpenAnalysis: (id: number) => void;
}) {
  return notices.length === 0 ? (
    <Text size="sm" c="dimmed" py="md">
      No analyses have received new cell data yet. Updates will appear here after changed sources are adopted or continuation files are attached.
    </Text>
  ) : (
    <Accordion variant="separated" defaultValue={String(notices[0].id)}>
      {notices.map((notice) => (
        <Accordion.Item value={String(notice.id)} key={notice.id}>
          <Accordion.Control icon={<IconChartLine size={17} />}>
            <Group justify="space-between" wrap="nowrap" gap="xs" pr="xs">
              <Box style={{ minWidth: 0 }}>
                <Text size="sm" fw={700}>{notice.message}</Text>
                <Text size="xs" c="dimmed" mt={3}>
                  {notice.analyses.length} {notice.analyses.length === 1 ? "analysis" : "analyses"} · {plural(notice.cell_count, "cell")} updated
                </Text>
              </Box>
              <Text size="xs" c="dimmed" style={{ flexShrink: 0 }} title={new Date(notice.created_at).toLocaleString()}>
                {new Date(notice.created_at).toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" })}
              </Text>
            </Group>
          </Accordion.Control>
          <Accordion.Panel>
            <Stack gap={0}>
              {notice.analyses.map((analysis, index) => {
                const state = statusPresentation[analysis.status];
                return (
                  <Box key={analysis.id}>
                    {index > 0 ? <Divider my="xs" /> : null}
                    <Group justify="space-between" wrap="nowrap" gap="xs">
                      <Box style={{ minWidth: 0, flex: 1 }}>
                        <Button variant="subtle" size="compact-sm" px={0} disabled={analysis.status === "removed"}
                          onClick={() => onOpenAnalysis(analysis.id)} maw="100%" title={analysis.title}
                          styles={{ label: { display: "block", overflow: "hidden", textOverflow: "ellipsis" } }}>
                          {analysis.title}
                        </Button>
                        <Text size="xs" c="dimmed" mt={2} title={analysis.cells.map((cell) => cell.name).join(", ")}>
                          {plural(analysis.cell_ids.length, "cell")} updated
                          {analysis.added_cycles != null && analysis.added_cycles > 0 ? ` · +${analysis.added_cycles} source cycles` : ""}
                        </Text>
                      </Box>
                      <Tooltip label={state.detail} multiline maw={280} withArrow>
                        <Badge variant="light" color={state.color} size="sm" style={{ flexShrink: 0 }}
                          leftSection={analysis.status === "ready" ? <IconCheck size={12} /> :
                            analysis.status === "needs_attention" ? <IconAlertTriangle size={12} /> :
                            analysis.status === "refreshing" || analysis.status === "preparing_data" ? <IconRefresh size={12} /> : undefined}>
                          {state.label}
                        </Badge>
                      </Tooltip>
                      <Tooltip label="Open analysis" withArrow>
                        <ActionIcon variant="subtle" size="sm" aria-label={`Open ${analysis.title}`}
                          disabled={analysis.status === "removed"} onClick={() => onOpenAnalysis(analysis.id)}>
                          <IconArrowRight size={16} />
                        </ActionIcon>
                      </Tooltip>
                    </Group>
                  </Box>
                );
              })}
              <Text size="xs" c="dimmed" mt="sm">Detected {new Date(notice.created_at).toLocaleString()}</Text>
            </Stack>
          </Accordion.Panel>
        </Accordion.Item>
      ))}
    </Accordion>
  );
}

/** Open an analysis, optionally on a tab or a saved plot (the editor's deep link). */
export type OpenAnalysis = (id: number, view?: { tab?: string; plot?: string; title?: string }) => void;

const timeOf = (iso: string) => new Date(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });

function AiTaskPanel({ task, onOpenAnalysis, onWatch }: { task: McpTaskSummary; onOpenAnalysis: OpenAnalysis; onWatch: () => void }) {
  const queryClient = useQueryClient();
  const detail = useQuery({
    queryKey: ["mcp-task", task.task_id, task.revision, task.last_action?.seq ?? 0],
    queryFn: () => getMcpTask(task.task_id),
  });
  const openCopy = useMutation({
    mutationFn: async () => createTaskCopy(await getMcpTask(task.task_id)),
    onSuccess: async (analysis) => {
      await afterTaskCopy(queryClient, analysis);
      onOpenAnalysis(analysis.id, copyOpenView(analysis));
    },
    onError: (error: Error) => notifications.show({ message: error.message, color: "red" }),
  });
  const openSaved = useMutation({
    // Read it first: the workspace tab needs its title, and it may have been deleted since.
    mutationFn: (id: number) => get<AnalysisFull>(`/api/analyses/${id}`),
    onSuccess: (analysis) => onOpenAnalysis(analysis.id, { tab: "cycles", title: analysis.title }),
    onError: (error: Error) => notifications.show({
      message: error instanceof ApiError && error.status === 404 ? "The saved analysis has been deleted." : error.message,
      color: error instanceof ApiError && error.status === 404 ? "yellow" : "red",
    }),
  });
  const actions = actionsOldestFirst(detail.data?.actions ?? []);
  return (
    <Stack gap="xs">
      {detail.data?.earlier_actions_dropped ? (
        <Text size="xs" c="dimmed">{detail.data.earlier_actions_dropped} earlier actions are not kept.</Text>
      ) : null}
      {detail.isError ? <Text size="xs" c="dimmed">This task is no longer available.</Text> : null}
      <Stack gap={2}>
        {actions.map((action) => (
          <Group key={action.seq} gap="xs" wrap="nowrap" align="baseline">
            <Text size="xs" c="dimmed" style={{ flexShrink: 0, minWidth: 64, whiteSpace: "nowrap" }}>{timeOf(action.at)}</Text>
            <Text size="xs" c={action.outcome === "failed" ? "orange" : undefined}>{action.text}</Text>
          </Group>
        ))}
      </Stack>
      <Group justify="space-between" mt={4}>
        <Text size="xs" c="dimmed">Revision {task.revision}</Text>
        <Group gap="xs">
          {task.saved_analysis_id != null ? (
            <Button variant="subtle" size="compact-xs" loading={openSaved.isPending}
              onClick={() => openSaved.mutate(task.saved_analysis_id as number)}>
              Open saved analysis
            </Button>
          ) : null}
          <Button variant="light" size="compact-xs" leftSection={<IconChartLine size={13} />} onClick={onWatch}>
            Watch
          </Button>
          <Button variant="light" size="compact-xs" leftSection={<IconCopy size={13} />}
            loading={openCopy.isPending} disabled={detail.isError} onClick={() => openCopy.mutate()}>
            Open a copy
          </Button>
        </Group>
      </Group>
    </Stack>
  );
}

function AiActivity({ tasks, onOpenAnalysis, onWatch, focusTaskId }: {
  tasks: McpTaskSummary[]; onOpenAnalysis: OpenAnalysis; onWatch: (taskId: string) => void; focusTaskId?: string | null;
}) {
  if (tasks.length === 0) {
    return <Text size="sm" c="dimmed" py="md">No AI tasks yet. Work an AI client does in this library appears here.</Text>;
  }
  return (
    <Accordion variant="separated" chevronPosition="right" defaultValue={focusTaskId && tasks.some((task) => task.task_id === focusTaskId) ? focusTaskId : undefined}>
      {tasks.map((task) => {
        const state = taskStatePresentation(task.state);
        return (
          <Accordion.Item value={task.task_id} key={task.task_id}>
            <Accordion.Control icon={<IconSparkles size={17} />}>
              <Group justify="space-between" wrap="nowrap" gap="xs" pr="xs">
                {/* A zero basis keeps a long title or action line truncated instead of widening the panel. */}
                <Box style={{ minWidth: 0, flex: "1 1 0", width: 0 }}>
                  <Text size="sm" fw={700} truncate title={task.title}>{task.title}</Text>
                  <Text size="xs" c="dimmed" mt={2} truncate>
                    {task.client_name ? `${task.client_name} \u00b7 ` : ""}
                    {task.last_action ? `${task.last_action.text} \u00b7 ${timeOf(task.last_action.at)}` : "No actions yet"}
                  </Text>
                </Box>
                <Badge variant="light" color={state.color} size="sm" style={{ flexShrink: 0 }}>{state.label}</Badge>
              </Group>
            </Accordion.Control>
            <Accordion.Panel><AiTaskPanel task={task} onOpenAnalysis={onOpenAnalysis} onWatch={() => onWatch(task.task_id)} /></Accordion.Panel>
          </Accordion.Item>
        );
      })}
    </Accordion>
  );
}

export function ActivityCenter({ opened, onClose, jobs, loading, failed, failedCount, onOpenAnalysis, onProcessingViewed, databaseId, onUpdatesViewed, onSettings, initialTab = "updates", focusTaskId = null }: {
  opened: boolean; onClose: () => void; jobs: BackgroundJob[]; loading: boolean; failed: boolean;
  failedCount: number; onOpenAnalysis: OpenAnalysis; onProcessingViewed: () => void;
  databaseId: string | null; onUpdatesViewed: (notices: AnalysisUpdateNotice[]) => void;
  onSettings: () => void; initialTab?: string; focusTaskId?: string | null;
}) {
  const [tab, setTab] = useState<string | null>(initialTab);
  const [watchTaskId, setWatchTaskId] = useState<string | null>(null);
  const mcpSettings = useQuery({ queryKey: MCP_SETTINGS_QUERY_KEY, queryFn: getMcpSettings, enabled: opened });
  const aiTasks = useQuery({
    queryKey: ["mcp-tasks"],
    queryFn: getMcpTasks,
    enabled: opened,
    // Same cadence as the other views, and only while the panel is open.
    refetchInterval: opened ? 2000 : false,
  });
  const aiSessions = useQuery({
    queryKey: MCP_SESSIONS_QUERY_KEY,
    queryFn: getMcpSessions,
    enabled: opened,
    refetchInterval: opened ? 2000 : false,
  });
  const aiVisible = showAiActivity(mcpSettings.data?.enabled === true, aiTasks.data?.tasks.length ?? 0);
  const notices = useQuery({
    queryKey: ["analysis-updates", databaseId],
    queryFn: () => get<AnalysisUpdateNotice[]>("/api/analysis-updates?limit=30"),
    enabled: opened && Boolean(databaseId),
    // Poll only while the panel is visible. This endpoint reads relational
    // summaries and in-memory job state; it never starts scientific work.
    refetchInterval: opened ? 2000 : false,
  });
  useEffect(() => {
    if (opened && tab === "updates" && notices.data) onUpdatesViewed(notices.data);
  }, [opened, tab, notices.data, onUpdatesViewed]);
  // Reset while closed, before a future open render. Resetting on open lets
  // another effect observe the previous Processing tab and acknowledge failures
  // even though the user is being shown the default Updates tab.
  useEffect(() => { if (!opened) { setTab(initialTab); setWatchTaskId(null); } }, [opened, initialTab]);

  // The AI tab disappears when the connection is turned off with no tasks left.
  const aiKnown = mcpSettings.data !== undefined && aiTasks.data !== undefined;
  useEffect(() => { if (tab === "ai" && aiKnown && !aiVisible) setTab("updates"); }, [tab, aiKnown, aiVisible]);
  const activeCount = jobs.filter((job) => job.status === "running" || job.status === "paused").length;

  return (
    <Modal opened={opened} onClose={onClose} title={<Group gap="xs"><Text fw={600}>Activity Center</Text><Tooltip label="Notification settings"><ActionIcon variant="subtle" color="gray" aria-label="Notification settings" onClick={onSettings}><IconSettings size={17} /></ActionIcon></Tooltip></Group>} size="lg">
      <Tabs value={tab} onChange={setTab} keepMounted={false}>
        <Tabs.List mb="sm">
          <Tabs.Tab value="updates" leftSection={<IconChartLine size={15} />}
            rightSection={notices.data?.length ? <Badge variant="light" size="xs">{notices.data.length}</Badge> : undefined}>Updates</Tabs.Tab>
          <Tabs.Tab value="processing" leftSection={<IconActivity size={15} />}
            rightSection={failedCount ? <Badge variant="light" color="red" size="xs">{failedCount} failed</Badge> :
              activeCount ? <Badge variant="light" size="xs">{activeCount}</Badge> : undefined}>Processing</Tabs.Tab>
          {aiVisible ? (
            <Tabs.Tab value="ai" leftSection={<IconSparkles size={15} />}
              rightSection={aiTasks.data?.working ? <Badge variant="light" size="xs">{aiTasks.data.working}</Badge> : undefined}>AI activity</Tabs.Tab>
          ) : null}
        </Tabs.List>
        <Tabs.Panel value="updates">
          <Text size="xs" c="dimmed" mb="sm">New cell data affecting your analyses.</Text>
          <ScrollArea.Autosize mah="65vh" type="auto" offsetScrollbars>
            {notices.isLoading ? <Text size="sm" c="dimmed">Loading analysis updates…</Text> :
              notices.isError ? <Alert color="red" title="Could not load analysis updates">
                <Button variant="subtle" size="compact-sm" onClick={() => void notices.refetch()}>Try again</Button>
              </Alert> : <UpdateEntries notices={notices.data ?? []} onOpenAnalysis={onOpenAnalysis} />}
          </ScrollArea.Autosize>
          <Text size="xs" c="dimmed" mt="sm">Select an analysis to open it. Status shows its current readiness.</Text>
        </Tabs.Panel>
        <Tabs.Panel value="processing">
          <Text size="xs" c="dimmed" mb="sm">Cache preparation, previews, and other background work.</Text>
          <ScrollArea.Autosize mah="65vh" type="auto" offsetScrollbars>
            <ProcessingJobs jobs={jobs} loading={loading} failed={failed} onViewed={opened ? onProcessingViewed : undefined} />
          </ScrollArea.Autosize>
        </Tabs.Panel>
        {aiVisible ? (
          <Tabs.Panel value="ai">
            <Text size="xs" c="dimmed" mb="sm">Tasks AI clients have started. Watch one live, take it over, or open a copy to continue it yourself.</Text>
            <ScrollArea.Autosize mah="65vh" type="auto" offsetScrollbars>
              {watchTaskId ? <AiTaskWatch taskId={watchTaskId} onBack={() => setWatchTaskId(null)} onOpenAnalysis={onOpenAnalysis} /> :
              aiTasks.isError ? <Alert color="red" title="Could not load AI activity">
                <Button variant="subtle" size="compact-sm" onClick={() => void aiTasks.refetch()}>Try again</Button>
              </Alert> : <>
                <AiSessions data={aiSessions.data} />
                <AiActivity tasks={aiTasks.data?.tasks ?? []} onOpenAnalysis={onOpenAnalysis} onWatch={setWatchTaskId} focusTaskId={focusTaskId} />
              </>}
            </ScrollArea.Autosize>
          </Tabs.Panel>
        ) : null}
      </Tabs>
    </Modal>
  );
}

function ProcessingJobs({ jobs, loading, failed, onViewed }: {
  jobs: BackgroundJob[]; loading: boolean; failed: boolean; onViewed?: () => void;
}) {
  // keepMounted=false mounts this component only for the selected panel.
  useEffect(() => {
    if (!onViewed || loading || failed) return;
    const present = () => { if (document.visibilityState === "visible") onViewed(); };
    present();
    document.addEventListener("visibilitychange", present);
    return () => document.removeEventListener("visibilitychange", present);
  }, [jobs, loading, failed, onViewed]);
  const activeJob = jobs.find((job) => job.status === "running") ?? null;
  return <>
{loading ? (
          <Text c="dimmed" size="sm">Loading background activity...</Text>
        ) : failed ? (
          <Alert color="red">Could not load background activity.</Alert>
        ) : (jobs ?? []).length === 0 ? (
          <Text c="dimmed" size="sm">No background work has run in this session.</Text>
        ) : (
          <Accordion
            variant="separated"
            defaultValue={
              activeJob
                ? jobKey(activeJob)
                : jobs?.[0]
                  ? jobKey(jobs[0])
                  : null
            }
          >
            {(jobs ?? []).map((job) => {
              const progress = importProgressPercent(job) ?? (job.total ? 0 : 100);
              const count = importProgressCount(job);
              const jobColor = job.status === "failed" ? "red" : job.status === "running" ? undefined : "gray";
              return (
                <Accordion.Item key={jobKey(job)} value={jobKey(job)}>
                  <Accordion.Control>
                    <Group justify="space-between" wrap="nowrap" pr="sm">
                      <div>
                        <Group gap="xs">
                          <Text fw={700}>{job.title}</Text>
                          <Badge size="sm" variant="light" color={jobColor}>{job.status}</Badge>
                        </Group>
                        <Text size="sm" c="dimmed" mt={2}>{job.description}</Text>
                      </div>
                      <Text size="sm" c="dimmed" style={{ flexShrink: 0 }}>
                        {job.kind === "source_search_index" ? (job.status === "running" ? (job.phase === "discovering" || !job.phase ? `${job.discovered_files ?? 0} files found` : `${job.completed} / ${job.total} files`) : `${job.completed} files checked`) : `${count.current} / ${count.total}`}
                      </Text>
                    </Group>
                  </Accordion.Control>
                  <Accordion.Panel>
                    <Stack gap="sm">
                      {job.kind === "source_search_index" && job.status === "running" ? <SearchIndexProgressBar phase={job.phase} discovered={job.discovered_files} completed={job.completed} total={job.total} /> : <Progress
                        value={progress}
                        animated={job.status === "running"}
                        color={jobColor}
                      />}
                      <Group gap="xl">
                        <Text size="xs" c="dimmed">
                          Started {new Date(job.started_at).toLocaleString()}
                        </Text>
                        <Text size="xs" c="dimmed">
                          {job.completed_at
                            ? `Finished ${new Date(job.completed_at).toLocaleString()}`
                            : "Still running"}
                        </Text>
                      </Group>
                      {Object.keys(job.counters).length ? (
                        <Group gap={6}>
                          {Object.entries(job.counters).map(([label, count]) => (
                            <Badge
                              key={label}
                              size="sm"
                              variant="light"
                              color={label === "failed" || label === "offline" ? "red" : label === "changed" || label === "reparsed" ? "orange" : label === "cached" ? "gray" : "teal"}
                            >
                              {count} {label === "reparsed" ? "re-parsed" : label === "cached" ? "from cache" : label}
                            </Badge>
                          ))}
                        </Group>
                      ) : null}
                      {job.error ? <Alert color="red">{job.error}</Alert> : null}
                      {job.items.length ? (
                        <ScrollArea h={Math.min(300, Math.max(90, job.items.length * 43))} type="auto" offsetScrollbars>
                          <Stack gap={6}>
                            {job.items.map((item) => (
                              <Paper key={item.id} withBorder px="sm" py={8} bg="light-dark(var(--mantine-color-gray-0), var(--mantine-color-dark-6))">
                                <Group justify="space-between" wrap="nowrap">
                                  <div style={{ minWidth: 0 }}>
                                    <Text size="sm" truncate title={item.label}>{item.label}</Text>
                                    {item.detail ? <Text size="xs" c="dimmed">{item.detail}</Text> : null}
                                    {item.error ? <Text size="xs" c="red">{item.error}</Text> : null}
                                  </div>
                                  <Badge
                                    size="sm"
                                    variant="light"
                                    color={
                                      item.status === "ready"
                                        ? "teal"
                                        : item.status === "changed"
                                          ? "orange"
                                          : item.status === "failed" || item.status === "offline"
                                            ? "red"
                                            : "gray"
                                    }
                                  >
                                    {item.status}
                                  </Badge>
                                </Group>
                              </Paper>
                            ))}
                          </Stack>
                        </ScrollArea>
                      ) : null}
                    </Stack>
                  </Accordion.Panel>
                </Accordion.Item>
              );
            })}
          </Accordion>
        )}
  </>;
}
