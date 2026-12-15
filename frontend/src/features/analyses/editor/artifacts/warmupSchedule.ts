/**
 * When the idle saved-plot preparation next asks the backend for work (Spec 138.5 U3).
 *
 * It used to check a 1 s interval forever. Now one timer is set for the moment a
 * request can first be made, and none at all once the backend answered that the
 * queue is empty: a queue event (activity, an analysis or data update, a manual
 * "refresh cache now", a settings change) starts scheduling again.
 */
export const WARMUP_MIN_POLL_GAP_MS = 1500;
/** Only while "prepare only when hidden" is on and the window is visible. */
export const WARMUP_HIDDEN_RECHECK_MS = 5000;

export interface WarmupScheduleState {
  now: number;
  lastPoll: number;
  lastInteraction: number;
  idleMs: number;
  /** Settings' "refresh cache now": bypasses the idle and hidden-window gates. */
  forced: boolean;
  /** The backend said the computer has room for the next plot at once. */
  immediate: boolean;
  /** A task is being prepared or a request is in flight. */
  busy: boolean;
  /** The last answer was an empty queue and no queue event came since. */
  queueEmpty: boolean;
}

/** Milliseconds until the next request may be made, or null when nothing should be scheduled. */
export function nextWarmupDelay(state: WarmupScheduleState): number | null {
  if (state.busy) return null;
  if (state.forced) return 0;
  if (state.queueEmpty) return null;
  const gap = state.immediate ? state.now : state.lastPoll + WARMUP_MIN_POLL_GAP_MS;
  const due = Math.max(gap, state.lastInteraction + state.idleMs);
  return Math.max(0, due - state.now);
}

/**
 * Query roots whose new data can mean new saved plots to prepare: the analysis
 * list, one analysis (a save writes it with `setQueryData`), and adopted data
 * updates.
 */
export const WARMUP_QUEUE_EVENT_ROOTS: ReadonlySet<string> = new Set(["analyses", "analysis", "analysis-updates"]);

/**
 * Whether a successful query update may have queued work. The first answer
 * seen for a query is not an event (the last empty `/next` already covered
 * it), and structural sharing keeps an unchanged answer's reference.
 */
export function createWarmupQueueWatcher(): (queryHash: string, root: unknown, data: unknown) => boolean {
  const seen = new Map<string, unknown>();
  return (queryHash, root, data) => {
    if (!WARMUP_QUEUE_EVENT_ROOTS.has(String(root))) return false;
    const known = seen.has(queryHash);
    const previous = seen.get(queryHash);
    seen.set(queryHash, data);
    return known && previous !== data;
  };
}
