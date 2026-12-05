// Spec 126.12: watch a task live, take it over and hand it back, comment, and see what was sent.
import { Accordion, Alert, Badge, Box, Button, Group, Paper, ScrollArea, SegmentedControl, Stack, Text, Textarea } from "@mantine/core";
import { notifications } from "@mantine/notifications";
import { IconCopy, IconDownload } from "@tabler/icons-react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { lazy, Suspense, useState } from "react";

import {
  ApiError,
  commentOnMcpTask,
  del,
  exportMcpTaskSentRecord,
  getMcpTask,
  getMcpTaskSentRecord,
  handBackMcpTask,
  releaseMcpTask,
  takeOverMcpTask,
  type McpNote,
} from "../../api";
import { afterTaskCopy, copyOpenView, createTaskCopy } from "./mcpTaskCopy";
import { actionsOldestFirst, taskStatePresentation } from "./mcpPolicy";
import {
  MAX_NOTE_CHARS,
  WATCH_POLL_MS,
  canComment,
  canHandBack,
  canTakeOver,
  holdErrorMessage,
  noteSlotsLeft,
  sentEntryLine,
  sentNamesWithRealNames,
  sentTotals,
  watchRefetchInterval,
  watchSelectedPlot,
} from "./mcpVisibilityPolicy";

const WatchFigure = lazy(() => import("./WatchFigure"));

const clockTime = (iso: string) => new Date(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });

function errorMessage(error: unknown): string {
  return holdErrorMessage(error instanceof ApiError ? error.status : null, error instanceof Error ? error.message : "");
}

function Conversation({ notes, comments }: { notes: McpNote[]; comments: McpNote[] }) {
  const rows = [
    ...notes.map((note) => ({ ...note, who: "Assistant" })),
    ...comments.map((note) => ({ ...note, who: "You" })),
  ].sort((a, b) => a.at.localeCompare(b.at) || a.id - b.id);
  if (rows.length === 0) return <Text size="xs" c="dimmed">No notes or comments yet.</Text>;
  return (
    <Stack gap={6}>
      {rows.map((row) => (
        <Box key={`${row.who}-${row.id}`}>
          <Text size="xs" c="dimmed">{row.who} · {clockTime(row.at)}</Text>
          <Text size="sm" style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>{row.text}</Text>
        </Box>
      ))}
    </Stack>
  );
}

function SentRecord({ taskId, open }: { taskId: string; open: boolean }) {
  const record = useQuery({
    queryKey: ["mcp-task-sent", taskId],
    queryFn: () => getMcpTaskSentRecord(taskId),
    enabled: open,
    refetchInterval: open ? WATCH_POLL_MS : false,
  });
  const exportRecord = useMutation({
    mutationFn: () => exportMcpTaskSentRecord(taskId),
    onSuccess: (saved) => notifications.show({ message: `Saved ${saved.file_name} in your Downloads.`, color: "teal" }),
    onError: (error: Error) => notifications.show({ message: errorMessage(error), color: "red" }),
  });
  const entries = record.data?.entries ?? [];
  return (
    <Stack gap="xs">
      <Text size="xs" c="dimmed">
        What CellXplorer returned to the AI client for this task: tool, size, names, how many numbers and figures. The values themselves are not recorded.
      </Text>
      <Group justify="space-between" gap="xs">
        <Text size="xs" fw={600}>{record.data ? sentTotals(entries, record.data.dropped) : "Loading..."}</Text>
        <Button size="compact-xs" variant="default" leftSection={<IconDownload size={13} />}
          loading={exportRecord.isPending} disabled={!record.data} onClick={() => exportRecord.mutate()}>
          Export record
        </Button>
      </Group>
      <ScrollArea.Autosize mah={180} type="auto" offsetScrollbars>
        <Stack gap={4}>
          {[...entries].reverse().map((entry, index) => (
            <Box key={`${entry.at}-${index}`}>
              <Text size="xs" c={entry.error ? "orange" : undefined}>
                <Text span c="dimmed">{clockTime(entry.at)} · </Text>{sentEntryLine(entry)}
              </Text>
              {entry.names.length ? (
                <Text size="xs" c="dimmed" truncate title={sentNamesWithRealNames(entry.names, record.data?.real_names)}>
                  {sentNamesWithRealNames(entry.names, record.data?.real_names)}
                </Text>
              ) : null}
            </Box>
          ))}
        </Stack>
      </ScrollArea.Autosize>
    </Stack>
  );
}

export function AiTaskWatch({ taskId, onBack, onOpenAnalysis }: {
  taskId: string;
  onBack: () => void;
  onOpenAnalysis: (id: number, view?: { tab?: string; plot?: string; title?: string }) => void;
}) {
  const queryClient = useQueryClient();
  const [chosenPlot, setChosenPlot] = useState<string | null>(null);
  const [comment, setComment] = useState("");
  const [sentOpen, setSentOpen] = useState(false);
  const detail = useQuery({
    queryKey: ["mcp-task-watch", taskId],
    queryFn: () => getMcpTask(taskId),
    retry: false,
    refetchInterval: (query) =>
      watchRefetchInterval(true, query.state.error instanceof ApiError && query.state.error.status === 404),
  });
  const refresh = () => {
    void queryClient.invalidateQueries({ queryKey: ["mcp-task-watch", taskId] });
    void queryClient.invalidateQueries({ queryKey: ["mcp-tasks"] });
  };
  const takeOver = useMutation({
    mutationFn: async () => {
      // The scientist's copy first, of the revision shown; the hold is refused when the assistant moved on.
      const current = await getMcpTask(taskId);
      const copy = await createTaskCopy(current);
      try {
        await takeOverMcpTask(taskId, { analysis_id: copy.id, expected_revision: current.revision });
      } catch (error) {
        // The copy was made only for this take-over; when the server refused it (not a lost
        // response, after which the hold may exist), remove it so a retry does not pile up copies.
        if (error instanceof ApiError && error.status >= 400 && error.status < 500) {
          await del(`/api/analyses/${copy.id}`).catch(() => undefined);
          void queryClient.invalidateQueries({ queryKey: ["analyses"] });
        }
        throw error;
      }
      return copy;
    },
    onSuccess: async (copy) => {
      await afterTaskCopy(queryClient, copy);
      refresh();
      onOpenAnalysis(copy.id, copyOpenView(copy));
    },
    onError: (error: Error) => {
      notifications.show({ message: errorMessage(error), color: "red" });
      refresh();
    },
  });
  const handBack = useMutation({
    mutationFn: () => handBackMcpTask(taskId),
    onSuccess: (task) => {
      notifications.show({ message: `Your settings are in the task (revision ${task.revision}).`, color: "teal" });
      refresh();
    },
    onError: (error: Error) => notifications.show({ message: errorMessage(error), color: "red" }),
  });
  const release = useMutation({
    mutationFn: () => releaseMcpTask(taskId),
    onSuccess: refresh,
    onError: (error: Error) => notifications.show({ message: errorMessage(error), color: "red" }),
  });
  const addComment = useMutation({
    mutationFn: (text: string) => commentOnMcpTask(taskId, text),
    onSuccess: () => { setComment(""); refresh(); },
    onError: (error: Error) => notifications.show({ message: errorMessage(error), color: "red" }),
  });
  const gone = detail.error instanceof ApiError && detail.error.status === 404;
  const task = detail.data;
  if (!task) {
    return (
      <Stack gap="xs">
        <Button variant="subtle" size="compact-xs" onClick={onBack} style={{ alignSelf: "flex-start" }}>Back to tasks</Button>
        <Text size="sm" c="dimmed">{gone ? "This task is no longer available." : detail.isError ? "Could not load the task." : "Loading..."}</Text>
      </Stack>
    );
  }
  const state = taskStatePresentation(task.state);
  const plots = task.plots ?? [];
  const selected = watchSelectedPlot(plots, chosenPlot);
  const notes = task.notes ?? [];
  const comments = task.comments ?? [];
  const actions = actionsOldestFirst(task.actions);
  const busy = takeOver.isPending || handBack.isPending || release.isPending;
  return (
    <Stack gap="sm">
      <Group justify="space-between" wrap="nowrap" gap="xs">
        <Button variant="subtle" size="compact-xs" onClick={onBack}>Back to tasks</Button>
        <Group gap="xs" wrap="nowrap">
          <Text size="xs" c="dimmed">Revision {task.revision}</Text>
          <Badge variant="light" color={state.color} size="sm">{state.label}</Badge>
        </Group>
      </Group>
      <Text size="sm" fw={700} truncate title={task.title}>{task.title}</Text>
      {gone ? <Alert color="gray" p="xs">This task is no longer available.</Alert> : null}
      {plots.length > 1 ? (
        <SegmentedControl size="xs" value={selected ?? ""} onChange={setChosenPlot}
          data={plots.map((plot) => ({ value: plot.plot_key, label: plot.name }))} />
      ) : null}
      <Paper withBorder p="xs">
        {selected ? (
          <Suspense fallback={<Text size="xs" c="dimmed">Loading the plot...</Text>}>
            <WatchFigure taskId={taskId} plotKey={selected} revision={task.revision} />
          </Suspense>
        ) : <Text size="xs" c="dimmed">This task has no plots.</Text>}
      </Paper>
      {task.held ? (
        <Alert color="yellow" p="xs" title="You have taken over this task">
          <Text size="xs">
            The assistant cannot work on it until you hand it back or release it. Work in your copy, then hand back to bring its plot settings into the task (saved changes only).
          </Text>
        </Alert>
      ) : null}
      <Group gap="xs">
        {canTakeOver(task.state) ? (
          <Button size="compact-xs" variant="light" leftSection={<IconCopy size={13} />}
            loading={takeOver.isPending} disabled={busy || gone} onClick={() => takeOver.mutate()}>
            Take over
          </Button>
        ) : null}
        {canHandBack(task.state) ? (
          <>
            <Button size="compact-xs" variant="light" loading={handBack.isPending} disabled={busy || gone} onClick={() => handBack.mutate()}>
              Hand back
            </Button>
            <Button size="compact-xs" variant="default" loading={release.isPending} disabled={busy || gone} onClick={() => release.mutate()}>
              Release
            </Button>
          </>
        ) : null}
        {task.saved_analysis_id != null ? (
          <Button size="compact-xs" variant="subtle"
            onClick={() => onOpenAnalysis(task.saved_analysis_id as number, { tab: "cycles" })}>
            Open saved analysis
          </Button>
        ) : null}
      </Group>
      <Stack gap="xs">
        <Text size="sm" fw={600}>Notes and comments</Text>
        <Conversation notes={notes} comments={comments} />
        <Textarea
          size="xs" autosize minRows={2} maxRows={5} maxLength={MAX_NOTE_CHARS}
          label="Comment for the assistant"
          description="The assistant can read comments, so they reach the AI provider."
          value={comment} onChange={(event) => setComment(event.currentTarget.value)}
          disabled={noteSlotsLeft(task.n_notes ?? notes.length, task.n_comments ?? comments.length) === 0}
          error={noteSlotsLeft(task.n_notes ?? notes.length, task.n_comments ?? comments.length) === 0 ? "This task keeps at most 50 notes and comments." : undefined}
        />
        <Group justify="flex-end">
          <Button size="compact-xs" variant="default" loading={addComment.isPending}
            disabled={!canComment(comment, task.n_notes ?? notes.length, task.n_comments ?? comments.length) || gone}
            onClick={() => addComment.mutate(comment.trim())}>
            Add comment
          </Button>
        </Group>
      </Stack>
      <Stack gap={2}>
        <Text size="sm" fw={600}>Actions</Text>
        {task.earlier_actions_dropped ? <Text size="xs" c="dimmed">{task.earlier_actions_dropped} earlier actions are not kept.</Text> : null}
        <ScrollArea.Autosize mah={160} type="auto" offsetScrollbars>
          <Stack gap={2}>
            {actions.map((action) => (
              <Group key={action.seq} gap="xs" wrap="nowrap" align="baseline">
                <Text size="xs" c="dimmed" style={{ flexShrink: 0, minWidth: 64, whiteSpace: "nowrap" }}>{clockTime(action.at)}</Text>
                <Text size="xs" c={action.outcome === "failed" ? "orange" : undefined}>{action.text}</Text>
              </Group>
            ))}
          </Stack>
        </ScrollArea.Autosize>
      </Stack>
      <Accordion variant="contained" chevronPosition="right" onChange={(value) => setSentOpen(value === "sent")}>
        <Accordion.Item value="sent">
          <Accordion.Control><Text size="sm" fw={600}>What was sent to the AI provider</Text></Accordion.Control>
          <Accordion.Panel><SentRecord taskId={taskId} open={sentOpen} /></Accordion.Panel>
        </Accordion.Item>
      </Accordion>
    </Stack>
  );
}
