// Spec 126.3: pure policy for the figure render host and the AI activity view.
// Kept free of React and heavy imports so node tests can load it.

export type McpFigureFormat = "png" | "svg" | "pdf";

export interface RenderRequestSize {
  width: number;
  height: number | null;
}

/**
 * The styling reference of a Cycles card (its plot is a fixed 500 px tall).
 * Fonts, strokes and margins are authored against it, exactly as a saved plot
 * exported from the Cycles card; the request's width only sets the resolution.
 */
export const CARD_VIEW_SIZE = { width: 1000, height: 500 } as const;

/** Largest side of the PNG shown to the model; the full image is kept as a file. */
export const MODEL_MAX_SIDE = 1600;

export const FIGURE_MIME: Record<McpFigureFormat, string> = {
  png: "image/png",
  svg: "image/svg+xml",
  pdf: "application/pdf",
};

/**
 * The plot style with the request's output size. `resolveExportPlan` takes the
 * pixel width from `export_width`; a requested height pins the output height
 * with the custom aspect. Without one the plot's own aspect applies (by
 * default the card's), so `width_px`/`height_px` are the output pixel size.
 */
export function exportStyleForRequest<
  T extends { export_width: number; export_height: number; export_aspect_ratio?: string },
>(style: T, request: RenderRequestSize): T {
  const next = { ...style, export_width: request.width };
  if (request.height !== null) {
    next.export_aspect_ratio = "custom";
    next.export_height = request.height;
  }
  return next;
}

/** The reduced size for the model copy, or null when the image is small enough. */
export function modelCopySize(
  width: number,
  height: number,
  maxSide: number = MODEL_MAX_SIDE,
): { width: number; height: number } | null {
  const longest = Math.max(width, height);
  if (longest <= maxSide) return null;
  const factor = maxSide / longest;
  return { width: Math.max(1, Math.round(width * factor)), height: Math.max(1, Math.round(height * factor)) };
}

const PNG_SIGNATURE = [0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a];

/** Width and height from a PNG's IHDR chunk (its first 24 bytes), or null if it is not a PNG. */
export function pngDimensions(head: Uint8Array): { width: number; height: number } | null {
  if (head.length < 24 || PNG_SIGNATURE.some((byte, index) => head[index] !== byte)) return null;
  const view = new DataView(head.buffer, head.byteOffset, head.byteLength);
  const width = view.getUint32(16);
  const height = view.getUint32(20);
  return width > 0 && height > 0 ? { width, height } : null;
}

/** Wait before the next long poll after `failures` consecutive errors. */
export function pollBackoffMs(failures: number): number {
  if (failures <= 0) return 0;
  return Math.min(30_000, 1000 * 2 ** (failures - 1));
}

export function failureMessage(error: unknown): string {
  const message = error instanceof Error ? error.message.trim() : "";
  return message ? `CellXplorer could not draw the figure. ${message}` : "CellXplorer could not draw the figure.";
}

// ----------------------------------------------------------------- AI activity

export type McpTaskStateName = "ready" | "working" | "failed" | "finished" | "held";

const STATE_LABELS: Record<McpTaskStateName, { label: string; color: string }> = {
  ready: { label: "Ready", color: "teal" },
  working: { label: "Working", color: "blue" },
  failed: { label: "Last action failed", color: "orange" },
  finished: { label: "Finished", color: "gray" },
  held: { label: "You took over", color: "yellow" },
};

export function taskStatePresentation(state: McpTaskStateName): { label: string; color: string } {
  return STATE_LABELS[state] ?? STATE_LABELS.ready;
}

/** The header entry: shown while an approval waits or a task is working. */
export function aiHeaderLabel(working: number, pendingApprovals = 0): string | null {
  if (pendingApprovals > 0) return "AI · approval needed";
  return working > 0 ? `AI · ${working} working` : null;
}

/** The AI activity view appears when the connection is on or tasks exist. */
export function showAiActivity(connectionOn: boolean, taskCount: number): boolean {
  return connectionOn || taskCount > 0;
}

/** Title for "Open a copy"; later attempts are used when the name is taken. */
export function copyTitle(title: string, attempt = 1): string {
  const base = title.trim() || "AI task";
  return attempt <= 1 ? `${base} (copy)` : `${base} (copy ${attempt})`;
}

/** Actions oldest first (the view lists newest last). */
export function actionsOldestFirst<T extends { seq: number }>(actions: readonly T[]): T[] {
  return [...actions].sort((a, b) => a.seq - b.seq);
}

/**
 * Comma-joined IDs of analyses that AI tasks saved, sorted, so a change is a
 * cheap string comparison in the 3 s task poll.
 */
export function savedAnalysisSignature(tasks: readonly { saved_analysis_id: number | null }[]): string {
  return tasks
    .map((task) => task.saved_analysis_id)
    .filter((id): id is number => typeof id === "number")
    .sort((a, b) => a - b)
    .join(",");
}

/**
 * Whether the analysis lists must refetch: an AI task saved an analysis the
 * app has not seen yet. The first observation (`previous === null`) only
 * records what exists.
 */
export function aiSavedNewAnalysis(previous: string | null, next: string): boolean {
  if (previous === null || next === previous) return false;
  const known = new Set(previous.split(",").filter(Boolean));
  return next.split(",").some((id) => id !== "" && !known.has(id));
}

// ------------------------------------------------------- approvals (Spec 126.5)

export type ApprovalCategory = "work" | "create" | "change";
export type ApprovalDecision = "once" | "category" | "all" | "deny";

const CATEGORY_NOUN: Record<ApprovalCategory, string> = {
  work: "task work",
  create: "creating new things",
  change: "changing existing things",
};

/** The four answers of an approval card, in display order. */
export function approvalButtons(
  category: ApprovalCategory,
  onceOnly = false,
): { decision: ApprovalDecision; label: string; primary: boolean }[] {
  // A request that must be asked every time (Spec 126.18) offers no session-wide answer.
  if (onceOnly) {
    return [
      { decision: "once", label: "Allow once", primary: true },
      { decision: "deny", label: "Deny", primary: false },
    ];
  }
  return [
    { decision: "once", label: "Allow once", primary: true },
    { decision: "category", label: `Allow ${CATEGORY_NOUN[category]} for this session`, primary: false },
    { decision: "all", label: "Allow everything for this session", primary: false },
    { decision: "deny", label: "Deny", primary: false },
  ];
}

/** Notification text: "<client> asks to <summary>". The summary is library-derived data. */
export function approvalNotificationText(client: string | null, summary: string): { client: string; summary: string } {
  const clean = (value: string, limit: number) => value.replace(/\p{Cc}+/gu, " ").trim().slice(0, limit);
  // Summaries start with a verb ("Save a new analysis ..."); they follow "asks to".
  const text = clean(summary, 240);
  return { client: clean(client ?? "", 80) || "An AI client", summary: text.charAt(0).toLowerCase() + text.slice(1) };
}

/** Approval IDs not yet announced; `announced` is updated by the caller. */
export function unannouncedApprovals<T extends { approval_id: string }>(
  pending: readonly T[],
  announced: ReadonlySet<string>,
): T[] {
  return pending.filter((item) => !announced.has(item.approval_id));
}

/** One line for a session's grants. */
export function grantsLabel(grants: "all" | readonly ApprovalCategory[]): string {
  if (grants === "all") return "Everything allowed";
  if (grants.length === 0) return "No session grants";
  return "Allowed: " + grants.map((category) => CATEGORY_NOUN[category]).join(", ");
}

export const POLICY_ROWS: {
  category: ApprovalCategory;
  label: string;
  description: string;
  values: { value: string; label: string }[];
}[] = [
  {
    category: "work",
    label: "Work",
    description: "The assistant's own temporary work: tasks, calculations and figures.",
    values: [{ value: "allow", label: "Allow" }, { value: "ask", label: "Ask" }],
  },
  {
    category: "create",
    label: "Create",
    description: "Adds something new, such as saving a new analysis. Never changes an existing one.",
    values: [{ value: "allow", label: "Allow" }, { value: "ask", label: "Ask" }, { value: "off", label: "Off" }],
  },
  {
    category: "change",
    label: "Change",
    description: "Alters something that already exists, such as a name or an analysis. Nothing is ever deleted.",
    values: [{ value: "allow", label: "Allow" }, { value: "ask", label: "Ask" }, { value: "off", label: "Off" }],
  },
];
