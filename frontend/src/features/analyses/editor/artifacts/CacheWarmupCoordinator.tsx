import { useQuery, useQueryClient } from "@tanstack/react-query";
import { lazy, Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";

import {
  get,
  post,
  type AnalysisFull,
  type CacheSettings,
  type CacheWarmupTask,
} from "../../../../api";
import { isTauriApp } from "../../../../downloads";
import {
  warmupAnalysisQueryKey,
  warmupAnalysisRevisionsMatch,
} from "../policies/warmupIdentityPolicy";
import {
  createWarmupQueueWatcher,
  nextWarmupDelay,
  WARMUP_HIDDEN_RECHECK_MS,
  WARMUP_MIN_POLL_GAP_MS,
} from "./warmupSchedule";

const AnalysisCacheWarmupRenderer = lazy(() =>
  import("./AnalysisCacheWarmupRenderer").then((module) => ({
    default: module.AnalysisCacheWarmupRenderer,
  })),
);

async function mainWindowIsHidden(): Promise<boolean> {
  if (!isTauriApp()) return document.visibilityState === "hidden";
  try {
    const { invoke } = await import("@tauri-apps/api/core");
    return !(await invoke<boolean>("is_main_window_visible"));
  } catch {
    return document.visibilityState === "hidden";
  }
}

export const WARMUP_NOW_EVENT = "cellxplorer:warmup-now";

/**
 * Hard ceiling on a single warmup task.
 *
 * The completion logic in warmupCompletion.ts covers every state we know of,
 * but a task that never reports leaves `busy` latched and silently stalls the
 * queue for the rest of the session. This backstop guarantees the queue always
 * advances. Deliberately generous: a cold compute that re-parses several large
 * sources can legitimately take minutes, and a false timeout is cheap — the
 * plot keeps no prepared marker, so the next pass simply queues it again.
 */
const WARMUP_TASK_TIMEOUT_MS = 5 * 60_000;

export function CacheWarmupCoordinator({ enabled }: { enabled: boolean }) {
  const queryClient = useQueryClient();
  const lastInteraction = useRef(Date.now());
  const busy = useRef(false);
  const lastPoll = useRef(0);
  const pauseRequested = useRef(false);
  const forceRun = useRef(false);
  const finishedTaskId = useRef<string | null>(null);
  // Spec 132.3 P4: the backend said the computer has room (mains power,
  // energy saver off, processor mostly idle), so the next plot starts at
  // once instead of after the usual pause.
  const continueNow = useRef(false);
  // Spec 138.5 U3: the backend answered "nothing to prepare"; no timer runs
  // until a queue event (see warmupSchedule.ts) clears this.
  const queueEmpty = useRef(false);
  // Re-plans the single timer with the latest gates; a no-op while disabled.
  const schedule = useRef<() => void>(() => undefined);
  const [task, setTask] = useState<CacheWarmupTask | null>(null);
  const settings = useQuery({
    queryKey: ["cache-settings"],
    queryFn: () => get<CacheSettings>("/api/cache/settings"),
    enabled,
    staleTime: 60_000,
  });
  const analysis = useQuery({
    // A warmup task is a snapshot of both the scientific identity and the
    // saved-plot presentation. Include all of that identity in the query key
    // so a consecutive generation for the same analysis cannot reuse an
    // earlier AnalysisFull response from React Query's cache.
    queryKey: warmupAnalysisQueryKey(task),
    queryFn: () => get<AnalysisFull>(`/api/analyses/${task!.analysis_id}`),
    enabled: task !== null,
    staleTime: 60_000,
    retry: 1,
  });

  useEffect(() => {
    const markActive = () => {
      lastInteraction.current = Date.now();
      // A planned timer re-plans itself when it finds the user active; only a
      // stopped one (empty queue) needs starting, so input events stay cheap.
      if (queueEmpty.current) {
        queueEmpty.current = false;
        schedule.current();
      }
      if (pauseRequested.current) return;
      pauseRequested.current = true;
      void post("/api/cache/warmup/pause")
        .catch(() => undefined)
        .finally(() => queryClient.invalidateQueries({ queryKey: ["background-jobs"] }));
    };
    const events: (keyof WindowEventMap)[] = [
      "pointerdown",
      "click",
      "keydown",
      "wheel",
      "touchstart",
      "focus",
    ];
    events.forEach((event) => window.addEventListener(event, markActive, { capture: true, passive: true }));
    const visibilityChanged = () => {
      if (document.visibilityState === "visible") markActive();
      // "Prepare only when hidden" can start now.
      else schedule.current();
    };
    document.addEventListener("visibilitychange", visibilityChanged);
    return () => {
      events.forEach((event) => window.removeEventListener(event, markActive, true));
      document.removeEventListener("visibilitychange", visibilityChanged);
    };
  }, [queryClient]);

  // Manual "refresh cache now" from Settings: run a preparation pass at once,
  // bypassing the idle and hidden-window gates for the next tick.
  useEffect(() => {
    const runNow = () => {
      forceRun.current = true;
      lastPoll.current = 0;
      schedule.current();
    };
    window.addEventListener(WARMUP_NOW_EVENT, runNow);
    return () => window.removeEventListener(WARMUP_NOW_EVENT, runNow);
  }, []);

  // New saved plots or new data for them: ask again (after the usual idle wait).
  useEffect(() => {
    const changed = createWarmupQueueWatcher();
    return queryClient.getQueryCache().subscribe((event) => {
      if (event.type !== "updated" || event.action.type !== "success") return;
      if (!changed(event.query.queryHash, event.query.queryKey[0], event.query.state.data)) return;
      queueEmpty.current = false;
      schedule.current();
    });
  }, [queryClient]);

  useEffect(() => {
    if (!enabled || !settings.data?.warmup_enabled) return;
    const config = settings.data;
    let disposed = false;
    let timer: number | null = null;
    const clear = () => {
      if (timer !== null) window.clearTimeout(timer);
      timer = null;
    };
    const wakeAfter = (delay: number) => {
      clear();
      if (!disposed) timer = window.setTimeout(() => { timer = null; void tick(); }, delay);
    };
    const plan = () => {
      const delay = nextWarmupDelay({
        now: Date.now(),
        lastPoll: lastPoll.current,
        lastInteraction: lastInteraction.current,
        idleMs: config.idle_seconds * 1000,
        forced: forceRun.current,
        immediate: continueNow.current,
        busy: busy.current || task !== null,
        queueEmpty: queueEmpty.current,
      });
      if (delay === null) clear();
      else wakeAfter(delay);
    };
    const tick = async () => {
      const forced = forceRun.current;
      const immediate = continueNow.current;
      continueNow.current = false;
      if (disposed || busy.current || task) return;
      if (!immediate && !forced && Date.now() - lastPoll.current < WARMUP_MIN_POLL_GAP_MS) return plan();
      if (!forced && Date.now() - lastInteraction.current < config.idle_seconds * 1000) return plan();
      if (!forced && config.only_when_hidden && !(await mainWindowIsHidden())) {
        // The desktop window's tray state has no event here; look again shortly.
        wakeAfter(WARMUP_HIDDEN_RECHECK_MS);
        return;
      }
      if (disposed) return;
      busy.current = true;
      lastPoll.current = Date.now();
      forceRun.current = false;
      try {
        if (pauseRequested.current || forced) {
          await post("/api/cache/warmup/resume");
          pauseRequested.current = false;
        }
        await post("/api/cache/warmup/start");
        const response = await get<{ task: CacheWarmupTask | null }>("/api/cache/warmup/next");
        if (response.task) {
          // Fresh activation: clear the double-finish guard. The backend hands
          // the same task id back when a previous `complete` never registered
          // (e.g. its POST failed), and that retry must be allowed to report.
          finishedTaskId.current = null;
          setTask(response.task);
        } else {
          busy.current = false;
          lastPoll.current = Date.now() + 30_000;
          queueEmpty.current = true;
          // Nothing to schedule, unless "refresh cache now" came meanwhile.
          schedule.current();
        }
        queryClient.invalidateQueries({ queryKey: ["background-jobs"] });
      } catch {
        busy.current = false;
        lastPoll.current = Date.now() + 30_000;
        // Not this closure's `plan`: a settings change during the request
        // replaced it, and the new one found the request still in flight.
        schedule.current();
      }
    };
    schedule.current = plan;
    plan();
    return () => {
      disposed = true;
      clear();
      schedule.current = () => undefined;
    };
  }, [enabled, queryClient, settings.data, task]);

  const plot = useMemo(
    () => analysis.data?.spec.saved_plots?.find((candidate) => candidate.id === task?.plot_id),
    [analysis.data, task?.plot_id],
  );

  const finish = useCallback(async (
    error?: string,
    detail?: string,
    disposition: "ready" | "skipped" = "ready",
  ) => {
    // Idempotent per task: the watchdog and a late renderer callback must not
    // both report the same task.
    if (!task || finishedTaskId.current === task.id) return;
    finishedTaskId.current = task.id;
    try {
      const completed = await post<{ continue_now?: boolean }>("/api/cache/warmup/complete", {
        task_id: task.id,
        status: error ? "failed" : disposition,
        detail: error ? undefined : detail ?? "Cached plot and thumbnail ready",
        error,
      });
      continueNow.current = Boolean(completed?.continue_now);
    } finally {
      setTask(null);
      busy.current = false;
      lastPoll.current = Date.now();
      queryClient.invalidateQueries({ queryKey: ["background-jobs"] });
      queryClient.invalidateQueries({ queryKey: ["cache-inventory"] });
      queryClient.invalidateQueries({ queryKey: ["analysis-database-thumbnail"] });
    }
  }, [queryClient, task]);

  // Backstop: no task may hold the queue open indefinitely. Re-armed whenever
  // the active task changes, cleared on unmount.
  useEffect(() => {
    if (!task) return;
    const timer = window.setTimeout(() => {
      void finish("Preparation timed out");
    }, WARMUP_TASK_TIMEOUT_MS);
    return () => window.clearTimeout(timer);
  }, [finish, task]);

  useEffect(() => {
    if (!task || !analysis.isError) return;
    void finish(analysis.error instanceof Error ? analysis.error.message : "Analysis could not be loaded");
  }, [analysis.error, analysis.isError, finish, task]);

  useEffect(() => {
    if (!analysis.isSuccess || !task) return;
    if (!plot) {
      void finish("Saved plot no longer exists");
      return;
    }
    if (!warmupAnalysisRevisionsMatch(task, analysis.data, plot.modified_at)) {
      void finish("Warmup task was superseded by newer analysis settings");
    }
  }, [analysis.data?.modified_at, analysis.isSuccess, finish, plot, task]);

  const revisionsMatch = warmupAnalysisRevisionsMatch(
    task,
    analysis.data,
    plot?.modified_at,
  );
  if (
    !task ||
    !analysis.data ||
    !plot ||
    !revisionsMatch
  ) return null;
  return (
    <div
      aria-hidden="true"
      style={{
        position: "fixed",
        left: -10000,
        top: 0,
        width: 520,
        height: 180,
        opacity: 0.001,
        pointerEvents: "none",
        overflow: "hidden",
      }}
    >
      <Suspense fallback={null}>
        <AnalysisCacheWarmupRenderer
          analysis={analysis.data}
          plot={plot}
          task={task}
          onComplete={finish}
        />
      </Suspense>
    </div>
  );
}
