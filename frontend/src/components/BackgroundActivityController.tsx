import { Badge, Button, Group, Progress, Stack, Text } from "@mantine/core";
import { notifications } from "@mantine/notifications";
import { IconActivity, IconLoader2 } from "@tabler/icons-react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useMemo, useRef, useState } from "react";

import {
  readAcknowledgedFailedJobId,
  shouldShowActivityFailed,
  writeAcknowledgedFailedJobId,
} from "../activityAcknowledgement";
import {
  ANALYSIS_UPDATES_VIEWED,
  acknowledgeUpdates,
  readSeenUpdates,
  unreadUpdates,
} from "../analysisUpdateNoticePolicy";
import { get, getMcpApprovals, getMcpChanges, getMcpSettings, getMcpTasks, type BackgroundJob, type SourceCheckJob } from "../api";
import { APP_BRANDING } from "../appChannel";
import { isTauriApp } from "../downloads";
import {
  invalidateAnalysisQueries,
  invalidateSourceScientificQueries,
} from "../features/analyses/workspace/analysisQueryCache";
import {
  backgroundImportRefreshPlan,
  importProgressCount,
  importProgressPercent,
} from "../importProgress";
import {
  markAnalysisWorkspaceMounted,
  openAnalysisWorkspaceTab,
  showAnalysisWorkspaceView,
} from "../features/analyses/workspace/analysisWorkspace";
import { aiHeaderLabel, aiSavedNewAnalysis, approvalNotificationText, savedAnalysisSignature, unannouncedApprovals } from "../features/mcp/mcpPolicy";
import { MCP_APPROVALS_QUERY_KEY } from "../features/mcp/AiApprovals";
import { listenForAiApprovalNotification, showAiApprovalNotification } from "../aiApprovalNotifications";
import { listenForAiChangeNotification, showAiChangeNotification } from "../aiChangeNotifications";
import { changeInvalidationKeys, changeNotificationText, changeTarget, changesToAnnounce, collapseAnnouncements } from "../features/mcp/mcpVisibilityPolicy";
import { loadNotificationPreferences, NOTIFICATION_PREFERENCES_CHANGED } from "../notificationPreferences";
import { MCP_SETTINGS_QUERY_KEY } from "./AiConnectionSettings";
import { ActivityCenter } from "./ActivityCenter";
import { AnalysisUpdateIndicator } from "./AnalysisUpdateIndicator";
import { SearchIndexProgressBar } from "./SearchIndexProgress";

/**
 * Owns background-job and source-check polling independently of the App shell
 * so 600–700 ms progress ticks do not re-render the active page.
 */
export function BackgroundActivityController({
  enabled,
  databaseId,
  onNavigate,
}: {
  enabled: boolean;
  databaseId: string | null;
  onNavigate: (path: string) => void;
}) {
  const queryClient = useQueryClient();
  const [activityOpen, setActivityOpen] = useState(false);
  const [activityTab, setActivityTab] = useState("updates");
  const [focusTaskId, setFocusTaskId] = useState<string | null>(null);
  const mcpSettings = useQuery({
    queryKey: MCP_SETTINGS_QUERY_KEY,
    queryFn: getMcpSettings,
    enabled,
    refetchInterval: 10_000,
  });
  // The header shows "AI · N working" only while a task works; polling is
  // light (in-memory state) and only while the AI connection is on.
  const aiWorking = useQuery({
    queryKey: ["mcp-tasks", "working"],
    queryFn: getMcpTasks,
    enabled: enabled && mcpSettings.data?.enabled === true,
    refetchInterval: 3000,
    // In the desktop app the poll continues while minimised, so an approval
    // request can raise its Windows notification (Spec 126.5).
    refetchIntervalInBackground: isTauriApp(),
    select: (data) => ({
      working: data.working,
      pending: data.pending_approvals ?? 0,
      saved: savedAnalysisSignature(data.tasks),
      changeSeq: data.latest_change_seq,
    }),
  });
  const aiPending = aiWorking.data?.pending ?? 0;
  const aiLabel = aiHeaderLabel(aiWorking.data?.working ?? 0, aiPending);
  const [notificationPreferences, setNotificationPreferences] = useState(
    () => loadNotificationPreferences(window.localStorage),
  );
  useEffect(() => {
    const refresh = () => setNotificationPreferences(loadNotificationPreferences(window.localStorage));
    window.addEventListener(NOTIFICATION_PREFERENCES_CHANGED, refresh);
    return () => window.removeEventListener(NOTIFICATION_PREFERENCES_CHANGED, refresh);
  }, []);
  // Details are fetched only while something waits; one notification per approval.
  const pendingApprovals = useQuery({
    queryKey: MCP_APPROVALS_QUERY_KEY,
    queryFn: getMcpApprovals,
    enabled: enabled && aiPending > 0,
    refetchInterval: 3000,
    refetchIntervalInBackground: isTauriApp(),
  });
  const announcedApprovals = useRef(new Set<string>());
  useEffect(() => {
    const pending = pendingApprovals.data?.pending ?? [];
    const fresh = unannouncedApprovals(pending, announcedApprovals.current);
    fresh.forEach((approval) => announcedApprovals.current.add(approval.approval_id));
    if (!fresh.length || !isTauriApp() || !notificationPreferences.aiApprovalsEnabled) return;
    fresh.forEach((approval) => {
      const text = approvalNotificationText(approval.client_name, approval.summary);
      void showAiApprovalNotification(text.client, text.summary);
    });
  }, [pendingApprovals.data, notificationPreferences.aiApprovalsEnabled]);
  useEffect(() => {
    let disposed = false;
    let unlisten = () => undefined as void;
    void listenForAiApprovalNotification(() => { setActivityTab("ai"); setActivityOpen(true); })
      .then((stop) => { if (disposed) stop(); else unlisten = stop; });
    return () => { disposed = true; unlisten(); };
  }, []);
  // A Windows notification for what an AI client created or changed (Spec 126.12). The first poll only
  // records the newest event number, so opening the window never replays old changes.
  const seenChange = useRef<number | null>(null);
  const changeFetchInFlight = useRef(false);
  const [changeRetry, setChangeRetry] = useState(0);
  const aiChangeSeq = aiWorking.data?.changeSeq;
  useEffect(() => {
    if (aiChangeSeq === undefined || changeFetchInFlight.current) return;
    const seen = seenChange.current;
    if (seen === null || aiChangeSeq < seen) { seenChange.current = aiChangeSeq; return; }
    if (aiChangeSeq === seen) return;
    changeFetchInFlight.current = true;
    // Advance only after the events arrived, so a failed fetch is retried by the next poll.
    void getMcpChanges(seen).then(({ events }) => {
      const { announce, seen: next } = changesToAnnounce(seen, aiChangeSeq, events);
      seenChange.current = next;
      // Every change refreshes the views it touches, whatever the notification preference says.
      const stale = new Map<string, readonly unknown[]>();
      announce.forEach((event) => changeInvalidationKeys(event).forEach((key) => stale.set(JSON.stringify(key), key)));
      stale.forEach((queryKey) => { void queryClient.invalidateQueries({ queryKey }); });
      changeFetchInFlight.current = false;
      setChangeRetry((tick) => tick + 1);
      if (!isTauriApp() || !notificationPreferences.aiChangesEnabled) return;
      collapseAnnouncements(announce).forEach((event) => {
        const text = changeNotificationText(event);
        void showAiChangeNotification(text.client, text.text, event.target_kind, event.target_id);
      });
    }).catch(() => {
      changeFetchInFlight.current = false;
      window.setTimeout(() => setChangeRetry((tick) => tick + 1), 3000);
    });
  }, [aiChangeSeq, notificationPreferences.aiChangesEnabled, queryClient, changeRetry]);
  const navigateRef = useRef(onNavigate);
  navigateRef.current = onNavigate;
  useEffect(() => {
    let disposed = false;
    let unlisten = () => undefined as void;
    void listenForAiChangeNotification((activation) => {
      const target = changeTarget(activation);
      if (target?.kind === "analysis") { navigateRef.current(`/analyses/${target.id}`); return; }
      setFocusTaskId(target?.kind === "task" ? target.id : null);
      setActivityTab("ai");
      setActivityOpen(true);
    }).then((stop) => { if (disposed) stop(); else unlisten = stop; });
    return () => { disposed = true; unlisten(); };
  }, []);
  // An analysis an AI client saves must appear in open lists without navigation.
  const seenAiSaves = useRef<string | null>(null);
  const aiSaved = aiWorking.data?.saved;
  useEffect(() => {
    if (aiSaved === undefined) return;
    if (aiSavedNewAnalysis(seenAiSaves.current, aiSaved)) {
      void queryClient.invalidateQueries({ queryKey: ["analyses"] });
      void queryClient.invalidateQueries({ queryKey: ["tree"] });
      void queryClient.invalidateQueries({ queryKey: ["activity"] });
    }
    seenAiSaves.current = aiSaved;
  }, [aiSaved, queryClient]);
  const [acknowledgedFailedJobId, setAcknowledgedFailedJobId] = useState<number | null>(
    () => readAcknowledgedFailedJobId(window.localStorage),
  );
  const handledSourceCheckJob = useRef<number | null>(null);
  const handledSourceChangingState = useRef("");
  const backgroundJobSnapshots = useRef(new Map<number, string>());
  const lastImportCacheRefreshAt = useRef(0);

  const backgroundJobs = useQuery({
    queryKey: ["background-jobs"],
    queryFn: () => get<BackgroundJob[]>("/api/background-jobs?limit=20"),
    enabled,
    refetchInterval: (query) =>
      query.state.data?.some((job) => job.status === "running") ? 700 : 5000,
  });

  useEffect(() => {
    const jobs = backgroundJobs.data ?? [];
    const refresh = (keys: string[][]) => {
      keys.forEach((queryKey) => {
        void queryClient.invalidateQueries({ queryKey });
      });
    };
    const plan = backgroundImportRefreshPlan(
      backgroundJobSnapshots.current,
      jobs,
      Date.now(),
      lastImportCacheRefreshAt.current,
    );
    backgroundJobSnapshots.current = plan.snapshots;
    lastImportCacheRefreshAt.current = plan.lastCacheRefreshAt;
    if (plan.registrationCommitted) {
      refresh([
        ["cells"],
        ["files"],
        ["tree"],
        ["replicate-groups"],
        ["activity"],
        ["background-jobs"],
      ]);
    }
    if (plan.cacheAdvanced && !plan.cacheTerminal) {
      refresh([["cells"], ["files"]]);
    }
    if (plan.cacheTerminal) {
      refresh([["cells"], ["files"], ["activity"], ["background-jobs"]]);
    }
  }, [backgroundJobs.data, queryClient]);

  const failedJobIds = useMemo(
    () =>
      (backgroundJobs.data ?? [])
        .filter((job) => job.status === "failed")
        .map((job) => job.id),
    [backgroundJobs.data],
  );

  const acknowledgeFailedJobs = () => {
    if (failedJobIds.length === 0) return;
    const highestFailedId = Math.max(...failedJobIds);
    if (highestFailedId > (acknowledgedFailedJobId ?? -1)) {
      writeAcknowledgedFailedJobId(window.localStorage, highestFailedId);
      setAcknowledgedFailedJobId(highestFailedId);
    }
  };

  const sourceCheckJob = useQuery({
    queryKey: ["source-check-job"],
    queryFn: () => get<SourceCheckJob | null>("/api/source-check-jobs/latest"),
    enabled,
    refetchInterval: (query) => (query.state.data?.status === "running" ? 600 : false),
  });

  useEffect(() => {
    const job = sourceCheckJob.data;
    if (!job) return;
    if (job.status === "running") {
      const state = `${job.id}:${job.deferred ?? 0}`;
      if (handledSourceChangingState.current !== state) {
        handledSourceChangingState.current = state;
        queryClient.invalidateQueries({ queryKey: ["cells"] });
        queryClient.invalidateQueries({ queryKey: ["cell"] });
      }
      return;
    }
    if (handledSourceCheckJob.current === job.id) return;
    handledSourceCheckJob.current = job.id;
    queryClient.invalidateQueries({ queryKey: ["cells"] });
    queryClient.invalidateQueries({ queryKey: ["cell"] });
    queryClient.invalidateQueries({ queryKey: ["files"] });
    queryClient.invalidateQueries({ queryKey: ["tree"] });
    queryClient.invalidateQueries({ queryKey: ["activity"] });
    // The list carries sources_changed, so it must refresh too — this is what
    // makes an analysis go bold right after an automatic source check.
    queryClient.invalidateQueries({ queryKey: ["analyses"] });
    // Source adoption can affect any analysis that references the changed
    // Cell, not only the currently visible tab.
    void invalidateAnalysisQueries(queryClient);
    if (job.update_after_check && job.ready_cell_ids?.length) {
      void invalidateSourceScientificQueries(queryClient, {
        cellIds: job.ready_cell_ids,
      });
    }
    if (job.status === "failed") {
      notifications.show({ message: job.error || "Source check failed.", color: "red" });
    } else {
      const updateWarnings = Boolean(job.offline || job.errors || job.deferred || job.update_errors?.length);
      const deferredSuffix = job.deferred ? ` ${job.deferred} deferred because the source was still changing.` : "";
      notifications.show({
        message: job.update_after_check
          ? `Checked ${job.completed} sources and updated ${job.updated ?? 0} changed file${job.updated === 1 ? "" : "s"}.${deferredSuffix}`
          : `Checked ${job.completed} source file${job.completed === 1 ? "" : "s"} (${job.changed} changed, ${job.offline} offline).${deferredSuffix}`,
        color: job.update_after_check
          ? (updateWarnings ? "orange" : "teal")
          : (job.changed || job.offline || job.errors ? "orange" : "teal"),
      });
      if (job.skipped_complete) {
        notifications.show({
          message: `Skipped ${job.skipped_complete} completed cell${job.skipped_complete === 1 ? "" : "s"}.`,
          color: "gray",
        });
      }
    }
    if (isTauriApp()) {
      void import("@tauri-apps/api/core").then(({ invoke }) =>
        invoke("set_tray_status", { message: null }),
      );
    }
  }, [queryClient, sourceCheckJob.data]);

  const activeJob = backgroundJobs.data?.find((job) => job.status === "running") ?? null;
  const activeJobCount = importProgressCount(activeJob);
  const activityProgress = importProgressPercent(activeJob) ?? (activeJob ? 100 : 0);

  return (
    <>
      <AnalysisUpdateIndicator
        databaseId={databaseId}
        activityOpen={activityOpen}
        onOpen={() => { setActivityTab("updates"); setActivityOpen(true); }}
        onSettings={() => onNavigate("/settings/notifications")}
      >
        <Button
          className="background-activity-button"
          size="compact-sm"
          variant="subtle"
          color={
            shouldShowActivityFailed(failedJobIds, acknowledgedFailedJobId)
              ? "red"
              : APP_BRANDING.primaryColor
          }
          leftSection={
            activeJob ? (
              <IconLoader2 size={14} className="source-check-spin" />
            ) : (
              <IconActivity size={14} />
            )
          }
          onClick={() => { setActivityTab("updates"); setActivityOpen(true); }}
        >
          {activeJob ? (
            <Stack gap={2} className="background-activity-content">
              <Group gap="xs" justify="space-between" wrap="nowrap">
                <Text size="xs" fw={600} truncate maw={210}>
                  {activeJob.kind === "source_search_index"
                    ? activeJob.phase_detail ?? "Finding source files"
                    : activeJob.description}
                </Text>
                <Text size="xs" c="dimmed">
                  {activeJob.kind === "source_search_index" && (!activeJob.phase || activeJob.phase === "discovering")
                    ? `${activeJob.discovered_files ?? 0} found`
                    : `${activeJobCount.current}/${activeJobCount.total}`}
                </Text>
              </Group>
              {activeJob.kind === "source_search_index" ? (
                <SearchIndexProgressBar
                  size={3}
                  phase={activeJob.phase}
                  discovered={activeJob.discovered_files}
                  completed={activeJob.completed}
                  total={activeJob.total}
                />
              ) : (
                <Progress value={activityProgress} size={3} animated color={APP_BRANDING.primaryColor} />
              )}
            </Stack>
          ) : (
            "Activity"
          )}
        </Button>
      </AnalysisUpdateIndicator>
      {aiLabel ? (
        <Badge component="button" type="button" variant="light" size="sm" style={{ cursor: "pointer" }}
          onClick={() => { setActivityTab("ai"); setActivityOpen(true); }}>
          {aiLabel}
        </Badge>
      ) : null}
      {activityOpen ? (
        <ActivityCenter
          opened={activityOpen}
          initialTab={activityTab}
          focusTaskId={focusTaskId}
          onSettings={() => {
            setActivityOpen(false);
            onNavigate("/settings/notifications");
          }}
          onClose={() => { setActivityOpen(false); setFocusTaskId(null); }}
          jobs={backgroundJobs.data ?? []}
          databaseId={databaseId}
          onUpdatesViewed={(notices) => {
            if (!databaseId || !unreadUpdates(notices, readSeenUpdates(window.localStorage, databaseId)).length) return;
            acknowledgeUpdates(window.localStorage, databaseId, notices);
            window.dispatchEvent(new Event(ANALYSIS_UPDATES_VIEWED));
          }}
          loading={backgroundJobs.isLoading}
          failed={backgroundJobs.isError}
          onOpenAnalysis={(id, view) => {
            setActivityOpen(false);
            const query = new URLSearchParams();
            if (view?.tab) query.set("tab", view.tab);
            if (view?.plot) query.set("plot", view.plot);
            const path = `/analyses/${id}${query.size ? `?${query}` : ""}`;
            if (!query.size) {
              onNavigate(path);
              return;
            }
            // As the Analysis Database opens a plot: register the workspace tab
            // with its deep link first, so the editor mounts once and sees it.
            openAnalysisWorkspaceTab({ id, title: view?.title ?? `Analysis ${id}`, path });
            markAnalysisWorkspaceMounted(id);
            showAnalysisWorkspaceView(id);
            window.requestAnimationFrame(() => onNavigate(path));
          }}
          onProcessingViewed={acknowledgeFailedJobs}
        />
      ) : null}
    </>
  );
}
