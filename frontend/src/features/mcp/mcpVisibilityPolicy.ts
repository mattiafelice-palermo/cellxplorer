// Spec 126.12: pure policy for the Watch panel, hold/hand-back, comments, what was sent and
// change notifications. Free of React and heavy imports so node tests can load it.

/** The Watch panel asks for the task this often while it is open (app reads only; they never keep a task alive). */
export const WATCH_POLL_MS = 2000;

export const MAX_NOTES = 50;
export const MAX_NOTE_CHARS = 2000;

export interface WatchPlot {
  plot_key: string;
  family: string;
  name: string;
}

/** The plot tab to show: the chosen one while it still exists, else the first. */
export function watchSelectedPlot(plots: readonly WatchPlot[], chosen: string | null): string | null {
  if (plots.length === 0) return null;
  return plots.some((plot) => plot.plot_key === chosen) ? chosen : plots[0].plot_key;
}

/**
 * The figure is rebuilt only when the task's revision (or the shown plot) changes. The action log
 * and comments refresh with every poll; the figure never redraws for them.
 */
export function watchFigureKey(taskId: string, plotKey: string | null, revision: number): readonly unknown[] {
  return ["mcp-task-figure", taskId, plotKey, revision];
}

export function figureNeedsRefresh(
  shown: { plotKey: string | null; revision: number } | null,
  latest: { plotKey: string | null; revision: number },
): boolean {
  return shown === null || shown.revision !== latest.revision || shown.plotKey !== latest.plotKey;
}

/** The panel keeps polling while the task exists; a gone task (404) stops it. */
export function watchRefetchInterval(open: boolean, gone: boolean): number | false {
  return open && !gone ? WATCH_POLL_MS : false;
}

export type TaskStateName = "ready" | "working" | "failed" | "finished" | "held";

export function canTakeOver(state: TaskStateName): boolean {
  return state !== "held" && state !== "finished";
}

export function canHandBack(state: TaskStateName): boolean {
  return state === "held";
}

/** Notes and comments share one limit per task. */
export function noteSlotsLeft(notes: number, comments: number): number {
  return Math.max(0, MAX_NOTES - notes - comments);
}

export function canComment(text: string, notes: number, comments: number): boolean {
  const trimmed = text.trim();
  return trimmed.length > 0 && trimmed.length <= MAX_NOTE_CHARS && noteSlotsLeft(notes, comments) > 0;
}

/** Plain-language message for a refused hold change (409/404 from the backend). */
export function holdErrorMessage(status: number | null, fallback: string): string {
  if (status === 404) return "This task is no longer available.";
  return fallback || "CellXplorer could not do that.";
}

// ------------------------------------------------------------------ what was sent

export function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(bytes < 10 * 1024 ? 1 : 0)} kB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

export interface SentEntryView {
  tool: string;
  bytes: number;
  names: string[];
  value_count: number;
  figures: number;
  figure_format: string | null;
  error: boolean;
}

/** One line per entry: "get_task_values · 31 kB · 2 names · 240 numbers · 1 PNG figure". */
export function sentEntryLine(entry: SentEntryView): string {
  const parts = [entry.tool.replaceAll("_", " "), formatBytes(entry.bytes)];
  if (entry.names.length) parts.push(`${entry.names.length} name${entry.names.length === 1 ? "" : "s"}`);
  if (entry.value_count) parts.push(`${entry.value_count.toLocaleString("en-US")} number${entry.value_count === 1 ? "" : "s"}`);
  if (entry.figures) parts.push(`${entry.figures} ${entry.figure_format ? entry.figure_format.toUpperCase() + " " : ""}figure${entry.figures === 1 ? "" : "s"}`);
  if (entry.error) parts.push("error");
  return parts.join(" · ");
}

/** Totals for the header of a record. */
export function sentTotals(entries: readonly SentEntryView[], dropped: number): string {
  const count = entries.length + dropped;
  if (count === 0) return "Nothing has been sent yet.";
  const bytes = entries.reduce((sum, entry) => sum + entry.bytes, 0);
  return `${count} result${count === 1 ? "" : "s"} sent · ${formatBytes(bytes)}${dropped ? ` · ${dropped} older not listed` : ""}`;
}

/** Session row: what the session was sent so far. */
export function sessionSentLabel(sent: { count: number; bytes: number } | undefined): string {
  if (!sent || sent.count === 0) return "Nothing sent yet";
  return `${sent.count} result${sent.count === 1 ? "" : "s"} sent · ${formatBytes(sent.bytes)}`;
}

// ------------------------------------------------------------------ change notifications

export interface ChangeEventView {
  seq: number;
  client_name: string | null;
  text: string;
  target_kind: "task" | "analysis" | "";
  target_id: string;
}

/**
 * Events to announce. The first observation (`seen === null`) only records the newest number, so a
 * restart of the window never replays old changes; the result carries the number to remember.
 */
export function changesToAnnounce<T extends { seq: number }>(
  seen: number | null,
  latest: number,
  events: readonly T[],
): { announce: T[]; seen: number } {
  if (seen === null) return { announce: [], seen: latest };
  return { announce: events.filter((event) => event.seq > seen), seen: Math.max(seen, latest, ...events.map((e) => e.seq)) };
}

/** Whether the 3 s task poll must fetch events: a newer change exists than the one remembered. */
export function changesPending(seen: number | null, latest: number | undefined): boolean {
  return latest !== undefined && (seen === null || latest > seen);
}

/** Text for the toast: library names in it are data, so control characters become spaces and length is bounded. */
export function changeNotificationText(event: Pick<ChangeEventView, "client_name" | "text">): { client: string; text: string } {
  const clean = (value: string, limit: number) => value.replace(/\p{Cc}+/gu, " ").replace(/\s+/g, " ").trim().slice(0, limit);
  return { client: clean(event.client_name ?? "", 80) || "An AI client", text: clean(event.text, 240) };
}

export type ChangeTarget = { kind: "task"; id: string } | { kind: "analysis"; id: number } | null;

/** Where clicking the notification goes; anything unrecognised opens nothing in particular. */
export function changeTarget(activation: { targetKind: string; targetId: string }): ChangeTarget {
  if (activation.targetKind === "task" && /^[A-Za-z0-9_-]{1,64}$/.test(activation.targetId)) {
    return { kind: "task", id: activation.targetId };
  }
  if (activation.targetKind === "analysis" && /^\d{1,12}$/.test(activation.targetId)) {
    return { kind: "analysis", id: Number(activation.targetId) };
  }
  return null;
}

/**
 * The names an entry sent, for the app's own screens (Spec 126.14). When names are hidden the client
 * received labels ("Cell 12"); the app shows the label with the real name beside it. The stored record
 * is unchanged: it always says what was actually sent.
 */
export function sentNamesWithRealNames(names: readonly string[], realNames: Readonly<Record<string, string>> | undefined): string {
  return names.map((name) => (realNames?.[name] && realNames[name] !== name ? `${name} (${realNames[name]})` : name)).join(", ");
}

// ------------------------------------------------------------------ keeping open views current (Review 2, R2-F10)

/** Most notifications one poll raises; more are collapsed into a single summary. */
export const MAX_CHANGE_NOTIFICATIONS = 3;

export function collapseAnnouncements<T extends Pick<ChangeEventView, "client_name" | "text" | "target_kind" | "target_id">>(
  events: readonly T[],
): { client_name: string | null; text: string; target_kind: ChangeEventView["target_kind"]; target_id: string }[] {
  if (events.length <= MAX_CHANGE_NOTIFICATIONS) return [...events];
  const clients = new Set(events.map((event) => event.client_name ?? ""));
  return [
    {
      client_name: clients.size === 1 ? (events[0].client_name ?? null) : null,
      text: `made ${events.length} changes to your library`,
      target_kind: "",
      target_id: "",
    },
  ];
}

/**
 * The React Query keys a change makes stale, from the event the backend recorded (its sentence and
 * target; the tool name is not carried). Unknown sentences refresh the broad library views, so a new
 * kind of change still shows up. Independent of the notification preference.
 */
export function changeInvalidationKeys(event: Pick<ChangeEventView, "text" | "target_kind" | "target_id">): (readonly unknown[])[] {
  const text = event.text.trim();
  const analysisId = event.target_kind === "analysis" && /^\d{1,12}$/.test(event.target_id) ? Number(event.target_id) : null;
  const keys: (readonly unknown[])[] = [["activity"]];
  const analysisKeys = () => {
    if (analysisId !== null) keys.push(["analysis", analysisId]);
    keys.push(["analyses"], ["tree"]);
  };
  if (/^saved analysis /.test(text)) analysisKeys();
  else if (/^added \d+ plots? to analysis /.test(text)) {
    analysisKeys();
    if (analysisId !== null) keys.push(["plot-thumbnail", analysisId]);
    keys.push(["analysis-database-thumbnail"]);
  } else if (/^filed analysis /.test(text)) analysisKeys();
  else if (/^created replicate group /.test(text)) keys.push(["replicate-groups"], ["tree"]);
  else if (/^renamed cell /.test(text)) keys.push(["cells"], ["cell"], ["replicate-groups"], ["tree"], ["analyses"]);
  else if (/^exported /.test(text)) keys.push(["downloads-history"]);
  else keys.push(["cells"], ["cell"], ["replicate-groups"], ["tree"], ["analyses"], ["downloads-history"]);
  return keys;
}
