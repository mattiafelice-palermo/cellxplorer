import { withTokenOptions } from "./apiAuth";
import { analysisDeadline, boundedAnalysisRead } from "./analysisRequest";
import { secondsResultInDays } from "./plotTimeUnits";
// Typed API client for the CellXplorer backend.
import { addDebugEvent, describeRequestBody } from "./debug";
import type { PlotTimeUnit } from "./plotTimeUnits";

export class ApiError extends Error {
  status: number;
  detail: unknown;
  constructor(status: number, message: string, detail?: unknown) {
    super(message);
    this.status = status;
    this.detail = detail;
  }
}

function errorMessage(detail: unknown, fallback: string): string {
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) {
    return detail
      .map((item) => {
        if (typeof item === "string") return item;
        if (item && typeof item === "object" && "msg" in item) return String(item.msg);
        return JSON.stringify(item);
      })
      .join("; ");
  }
  if (detail && typeof detail === "object") {
    if ("message" in detail) return String(detail.message);
    return JSON.stringify(detail);
  }
  return fallback;
}

let desktopApiBase: Promise<string> | null = null;

function isTauriRuntime(): boolean {
  return "__TAURI_INTERNALS__" in window;
}

export async function apiUrl(url: string): Promise<string> {
  if (/^https?:\/\//i.test(url)) return url;
  const host = window.location.hostname;
  const isLocalhost = host === "127.0.0.1" || host === "localhost";
  const isViteDev = Boolean(
    (import.meta as unknown as { env?: { DEV?: boolean } }).env?.DEV,
  );
  const servedByBackend =
    isLocalhost && window.location.port === "8642";
  const servedByVite =
    isViteDev && isLocalhost && window.location.port !== "8642";
  if (servedByBackend || servedByVite) return url;

  if (isTauriRuntime()) {
    desktopApiBase ??= import("@tauri-apps/api/core")
      .then(({ invoke }) => invoke<string>("backend_api_base"))
      .then((value) => value.replace(/\/$/, ""))
      .catch((error) => {
        desktopApiBase = null;
        throw error;
      });
    return `${await desktopApiBase}${url}`;
  }
  return `http://127.0.0.1:8642${url}`;
}

let desktopApiToken: Promise<string | null> | null = null;

/** The per-launch token of the desktop shell (Spec 126.14); null outside it (the dev proxy adds its own). */
async function apiToken(): Promise<string | null> {
  if (!isTauriRuntime()) return null;
  desktopApiToken ??= import("@tauri-apps/api/core")
    .then(({ invoke }) => invoke<string>("backend_api_token"))
    .catch((error) => {
      desktopApiToken = null;
      throw error;
    });
  return desktopApiToken;
}

/** Every request to the local API goes through here, so the token is added in one place. */
async function apiFetch(url: string, options: RequestInit | undefined, baseHeaders: Record<string, string>): Promise<Response> {
  return fetch(url, withTokenOptions(baseHeaders, options, await apiToken()));
}

async function request<T>(url: string, options?: RequestInit): Promise<T> {
  const ms = analysisDeadline(url, options?.method ?? "GET");
  return ms === undefined ? requestJson<T>(url, options) :
    boundedAnalysisRead(ms, options?.signal, (signal) => requestJson<T>(url, { ...options, signal }));
}

async function requestJson<T>(url: string, options?: RequestInit): Promise<T> {
  const targetUrl = await apiUrl(url);
  const isFormData = options?.body instanceof FormData;
  const method = options?.method ?? "GET";
  addDebugEvent("api:request", {
    method,
    url: targetUrl,
    body: describeRequestBody(options?.body),
  });
  const res = await apiFetch(targetUrl, options, isFormData ? {} : { "Content-Type": "application/json" });
  if (!res.ok) {
    let detail = res.statusText;
    let body: unknown = null;
    try {
      body = await res.json();
      const responseDetail =
        body && typeof body === "object" && "detail" in body
          ? (body as { detail: unknown }).detail
          : undefined;
      detail = errorMessage(responseDetail, detail);
    } catch {
      /* ignore */
    }
    addDebugEvent("api:error", { method, url: targetUrl, status: res.status, detail, body });
    throw new ApiError(res.status, detail, body);
  }
  addDebugEvent("api:response", { method, url: targetUrl, status: res.status });
  return res.json();
}

async function requestBlob(url: string, options?: RequestInit): Promise<Blob> {
  const targetUrl = await apiUrl(url);
  const method = options?.method ?? "GET";
  addDebugEvent("api:request", {
    method,
    url: targetUrl,
    body: describeRequestBody(options?.body),
  });
  const res = await apiFetch(targetUrl, options, { "Content-Type": "application/json" });
  if (!res.ok) {
    let detail = res.statusText;
    try {
      const body = await res.json();
      detail = errorMessage(
        body && typeof body === "object" && "detail" in body
          ? (body as { detail: unknown }).detail
          : undefined,
        detail,
      );
    } catch {
      /* ignore */
    }
    addDebugEvent("api:error", { method, url: targetUrl, status: res.status, detail });
    throw new ApiError(res.status, detail);
  }
  addDebugEvent("api:response", { method, url: targetUrl, status: res.status });
  return res.blob();
}

export const get = <T>(url: string, options?: Pick<RequestInit, "signal">) => request<T>(url, options);
export const post = <T>(url: string, body?: unknown, options?: Pick<RequestInit, "signal" | "headers">) =>
  request<T>(url, {
    method: "POST",
    body: body === undefined ? undefined : JSON.stringify(body),
    ...options,
  });
// A Vite session can outlive its Python backend. Older servers accept "d"
// but return seconds, so use their supported seconds protocol explicitly.
export interface AnalysisCapabilities {
  capabilities?: { time_capacity_days?: boolean; discharge_charge_pairing?: boolean; charge_discharge_pairing?: boolean; analysis_cache_only?: boolean };
}

let pendingHealth: { until: number; request: Promise<AnalysisCapabilities> } | undefined;
export function analysisHealth(): Promise<AnalysisCapabilities> {
  if (!pendingHealth || Date.now() >= pendingHealth.until) {
    const request = get<AnalysisCapabilities>("/api/health").catch((error) => {
      pendingHealth = undefined;
      throw error;
    });
    pendingHealth = { until: Date.now() + 60_000, request };
  }
  return pendingHealth.request;
}

export async function supportsDayCoordinates() {
  return (await analysisHealth()).capabilities?.time_capacity_days === true;
}

export async function postTimeCapacity<T extends TimeCapacityResult>(
  url: string, body: { spec: AnalysisSpec; [key: string]: unknown }, options?: Pick<RequestInit, "signal">,
): Promise<T> {
  const cfg = body.spec.computation.time_capacity;
  if (cfg?.time_unit !== "d" || cfg.x_axis !== "time" || cfg.view !== "voltage_current"
      || await supportsDayCoordinates()) {
    return post<T>(url, body, options);
  }
  const seconds = {
    ...body,
    spec: { ...body.spec, computation: { ...body.spec.computation, time_capacity: { ...cfg, time_unit: "s" } } },
  };
  for (const key of ["viewport_x_min", "viewport_x_max"] as const) {
    if (typeof body[key] === "number") Object.assign(seconds, { [key]: body[key] * 86400 });
  }
  return secondsResultInDays(await post<T>(url, seconds, options));
}

export const postForm = <T>(url: string, body: FormData) =>
  request<T>(url, { method: "POST", body });
export const put = <T>(url: string, body: unknown) =>
  request<T>(url, { method: "PUT", body: JSON.stringify(body) });
export const patch = <T>(url: string, body: unknown) =>
  request<T>(url, { method: "PATCH", body: JSON.stringify(body) });
export const del = <T>(url: string) => request<T>(url, { method: "DELETE" });
export const getBlob = (url: string) => requestBlob(url, { method: "GET" });
export const postBlob = (url: string, body?: unknown) =>
  requestBlob(url, {
    method: "POST",
    body: body === undefined ? undefined : JSON.stringify(body),
  });

export interface DownloadSettings {
  download_mode: "ask" | "folder";
  download_folder: string | null;
  export_filename_template: string;
}

export interface CacheSettings {
  warmup_enabled: boolean;
  only_when_hidden: boolean;
  idle_seconds: number;
  scientific_limit_bytes: number | null;
  analysis_limit_bytes: number | null;
}

export interface CacheCategoryStats {
  files: number;
  bytes: number;
  last_used_at: string | null;
}

export interface CacheOffender {
  kind: "scientific" | "analysis_artifacts";
  id: string;
  label: string;
  bytes: number;
  files: number;
  last_used_at: string | null;
  source_available: boolean;
  /** Spec 131 review round 7 (L3): the source is an online-only placeholder; its cache is kept like an offline one. */
  source_online_only?: boolean;
  source_path?: string | null;
  cell_id?: number | null;
  analysis_id?: number | null;
}

export interface DataPathLength {
  status: "ok" | "too_long";
  data_path_chars: number;
  longest_cache_path_chars: number;
  limit_chars: number;
  max_data_path_chars: number;
}

export interface CacheInventory {
  policy: CacheSettings;
  categories: Record<string, CacheCategoryStats>;
  total_bytes: number;
  free_bytes: number;
  offenders: CacheOffender[];
  /** Whether the data folder leaves room for the longest cache paths; null if it could not be checked. */
  path_length?: DataPathLength | null;
}

export interface CacheWarmupTask {
  id: string;
  analysis_id: number;
  analysis_title: string;
  plot_id: string;
  plot_title: string;
  tab: AnalysisTabKey;
  analysis_modified_at: string | null;
  plot_modified_at: string | null;
  expected_data_signature: string;
}

export interface DatabaseStatus {
  status:
    | "ready"
    | "migration_failed"
    | "database_too_new"
    | "database_unrecognized"
    | "database_corrupt";
  compatible: boolean;
  app_version: string;
  schema_revision: string | null;
  supported_revision: string;
  previous_revision: string | null;
  migration_performed: boolean;
  legacy_database: boolean;
  backup_path: string | null;
  message: string;
  database_instance_id: string | null;
}

export interface BetaBootstrapStatus {
  channel: "beta";
  setupState?: "choice-required" | "complete" | "blocked-error";
  decision: "copied" | "empty" | "current" | null;
  needsChoice: boolean;
  // Spec 138 D3: null when sourceInspectionDeferred (an acknowledged launch).
  betaPristine: boolean | null;
  betaHasExistingLibrary: boolean | null;
  acknowledgedAppVersion?: string | null;
  acknowledgedInstallInstanceId?: string | null;
  stableDatabaseExists: boolean | null;
  stableDatabaseCompatible: boolean | null;
  stableDatabasePath: string;
  copyBlockingReason?: string | null;
  setupError?: string | null;
  blockingReason: string | null;
  outstandingStageToken?: string | null;
  applyFailureMessage?: string | null;
  scientificPreparation?: {
    schemaVersion: number;
    status: "pending" | "running" | "complete" | "failed";
    reason?: string;
    jobId?: number;
    total?: number;
    completed?: number;
    failed?: number;
    createdAt?: string;
    updatedAt?: string;
  } | null;
  scientificPreparationPending?: boolean;
  sourceInspectionDeferred?: boolean;
}

export interface AlphaBootstrapSourceStatus {
  channel: "stable" | "beta";
  productName: "CellXplorer" | "CellXplorer Beta";
  databasePath: string;
  // Spec 138 D3: null when the status deferred the source inspection.
  exists: boolean | null;
  compatible: boolean | null;
  blockingReason: string | null;
  schemaRevision: string | null;
}

export interface AlphaBootstrapStatus {
  channel: "alpha";
  setupState?: "choice-required" | "complete" | "blocked-error";
  decision: "empty" | "copied-stable" | "copied-beta" | "current" | null;
  needsChoice: boolean;
  alphaPristine: boolean | null;
  alphaHasExistingLibrary: boolean | null;
  acknowledgedAppVersion?: string | null;
  acknowledgedInstallInstanceId?: string | null;
  sources: AlphaBootstrapSourceStatus[];
  setupError?: string | null;
  blockingReason: string | null;
  outstandingStageToken?: string | null;
  outstandingStageOperation?: "copy" | "reset-alpha" | null;
  applyFailureMessage?: string | null;
  scientificPreparation?: {
    schemaVersion: number;
    status: "pending" | "running" | "complete" | "failed";
    reason?: string;
    jobId?: number;
    total?: number;
    completed?: number;
    failed?: number;
    createdAt?: string;
    updatedAt?: string;
  } | null;
  scientificPreparationPending?: boolean;
  sourceInspectionDeferred?: boolean;
}

export interface BetaScientificPreparationStatus {
  pending: boolean;
  state: BetaBootstrapStatus["scientificPreparation"];
}

export interface BetaBootstrapStageCopyResult {
  token: string;
  sourceDatabaseInstanceId: string | null;
  sourceSchemaRevision: string | null;
  copiedImports: number;
  externalSourcePaths: number;
  replaceExistingBeta: boolean;
  restartRequired: boolean;
}

export interface AlphaBootstrapStageCopyResult {
  token: string;
  sourceChannel: "stable" | "beta";
  sourceDatabaseInstanceId: string | null;
  sourceSchemaRevision: string | null;
  copiedImports: number;
  externalSourcePaths: number;
  replaceExistingAlpha: boolean;
  replaceExistingLibrary: boolean;
  restartRequired: boolean;
}

export interface AlphaBootstrapStageEmptyResult {
  token: string;
  restartRequired: boolean;
}

export interface BetaBootstrapStartEmptyResult {
  decision: "empty" | "copied" | "current";
  restartRequired: boolean;
}

export interface BetaBootstrapDiscardResult {
  discarded: boolean;
  token: string;
}

export interface ElectrodeAreaPreset {
  id: string;
  name: string;
  area_cm2: number;
  description: string | null;
  is_default: boolean;
}

export interface ElectrodeAreaPresetSettings {
  presets: ElectrodeAreaPreset[];
}

export interface ActiveMaterialPreset {
  id: string;
  name: string;
  specific_capacity_mah_g: number;
  description: string | null;
  is_default: boolean;
}

export interface ActiveMaterialPresetSettings {
  presets: ActiveMaterialPreset[];
}

export interface PlotStylePreset {
  id: string;
  name: string;
  plot_family: PlotStylePresetFamily;
  style: Partial<PlotStyle>;
  is_default: boolean;
}

export type PlotStylePresetFamily =
  | "all"
  | "cycles"
  | "time_capacity"
  | "steps"
  | "crate"
  | "chargeability"
  | "dcir";

export interface PlotStylePresetSettings {
  presets: PlotStylePreset[];
}

export interface ColorPalette {
  id: string;
  name: string;
  kind: "categorical" | "sequential";
  colors: string[];
}

export interface ColorPaletteSettings {
  palettes: ColorPalette[];
}

export interface SourceMonitoringSettings {
  enabled: boolean;
  schedule_mode: "interval" | "scheduled";
  interval_value: number;
  interval_unit: "minutes" | "hours" | "days";
  scheduled_every_value: number;
  scheduled_every_unit: "days" | "weeks";
  daily_time: string;
  auto_update: boolean;
  scan_batch_size: number;
  stability_value: number;
  stability_unit: "seconds" | "minutes";
  retry_count: number;
  retry_delay_value: number;
  retry_delay_unit: "seconds" | "minutes" | "hours";
  next_run_at: string | null;
  last_started_at: string | null;
  last_finished_at: string | null;
  last_status: string | null;
}

export interface McpBridgeCommand {
  /** "cellxplorer", "cellxplorer-beta" or "cellxplorer-alpha". */
  server_name: string;
  /** True only for the one-time commands of a just-created key; they carry CELLXPLORER_CLIENT_KEY (Spec 126.14). */
  has_key?: boolean;
  /** True for the installed app's sidecar command; false for a development checkout. */
  installed: boolean;
  command: string;
  args: string[];
  env: Record<string, string>;
  cwd: string | null;
  codex_command: string;
  mcp_servers_json: string;
}

/** Spec 126.5: what each kind of assistant action needs. Read is always allowed. */
export type McpWorkPolicy = "allow" | "ask";
export type McpChangePolicy = "allow" | "ask" | "off";
export interface McpPolicies {
  work: McpWorkPolicy;
  create: McpChangePolicy;
  change: McpChangePolicy;
}

export interface McpSettings {
  enabled: boolean;
  policies: McpPolicies;
  connector_file: string;
  last_contact_at: string | null;
  last_client_name: string | null;
  port: number;
  /** What an AI client may reach and see (Spec 126.14). */
  access?: McpAccess;
  clients?: McpClient[];
  bridge: McpBridgeCommand;
  /** Present once, in the response that created a client key. */
  issued_key?: McpIssuedKey;
}

export interface McpAccess {
  scope: { mode: "library" | "folders"; folder_ids: number[] };
  hide_names: boolean;
  share: { channel: boolean; notes: boolean; user_metadata: boolean; paths: boolean };
}

export interface McpClient {
  id: string;
  name: string;
  created_at: string | null;
  last_call_at: string | null;
  active_sessions: number;
}

/** A client's key and the commands that carry it. Shown once; only a hash is kept. */
export interface McpIssuedKey {
  client: Pick<McpClient, "id" | "name">;
  key: string;
  bridge: McpBridgeCommand;
}

export interface McpSettingsUpdate {
  enabled?: boolean;
  policies?: Partial<McpPolicies>;
  scope?: { mode: "library" | "folders"; folder_ids?: number[] };
  hide_names?: boolean;
  share?: Partial<McpAccess["share"]>;
}

export interface McpTestStep {
  name: string;
  ok: boolean;
  detail: string;
}
export interface McpTestResult {
  ok: boolean;
  steps: McpTestStep[];
}

export type McpConfigTarget = "claude_desktop" | "codex";
export interface McpConfigDetect {
  claude_desktop: boolean;
  codex: boolean;
}
export interface McpConfigPreview {
  target: McpConfigTarget;
  client: string;
  path: string;
  file_exists: boolean;
  action: "add" | "replace";
  other_entries: string[];
  /** The entry that will be written, with the key masked. */
  entry: string;
  backup: string | null;
}
export interface McpConfigApplied {
  target: McpConfigTarget;
  client: string;
  path: string;
  backup: string | null;
  replaced: boolean;
}

export const getMcpSettings = () => get<McpSettings>("/api/mcp/settings");

// Spec 126.3: AI activity and the figure render queue.
export type McpTaskState = "ready" | "working" | "failed" | "finished" | "held";

export interface McpTaskAction {
  seq: number;
  at: string;
  revision: number;
  text: string;
  outcome: "ok" | "failed";
}

export interface McpTaskSummary {
  task_id: string;
  title: string;
  client_name: string | null;
  state: McpTaskState;
  revision: number;
  updated_at: string;
  last_action: McpTaskAction | null;
  saved_analysis_id: number | null;
  /** The scientist has taken the task over (Spec 126.12). */
  held?: boolean;
  /** Results returned to the AI client for this task, including dropped ones. */
  sent_count?: number;
}

export interface McpTaskList {
  tasks: McpTaskSummary[];
  working: number;
  /** Number of the newest create/change event, for desktop notifications (Spec 126.12). */
  latest_change_seq?: number;
}

// Spec 126.5: sessions and their grants. Approvals are asked only in the AI client (Spec 126.20).
export type McpApprovalCategory = "work" | "create" | "change";

export interface McpSessionRow {
  session_id: string;
  client_name: string | null;
  started_at: string;
  last_call_at: string;
  grants: "all" | McpApprovalCategory[];
  /** What this session was sent (Spec 126.12): results returned and their bytes. */
  sent?: { count: number; bytes: number };
}

export interface McpSessions {
  sessions: McpSessionRow[];
}

export interface McpTaskDetail {
  task_id: string;
  title: string;
  client_name: string | null;
  state: McpTaskState;
  revision: number;
  actions: McpTaskAction[];
  n_actions: number;
  earlier_actions_dropped: number;
  saved_analysis_id: number | null;
  /** The task's analysis spec; `saved_plots` holds every plot of the task (Spec 126.8). */
  spec: AnalysisSpec;
  /** The first plot of the task. */
  plot: SavedAnalysisPlot;
  plots?: Array<{ plot_key: string; family: McpTaskFamily; name: string }>;
  held?: boolean;
  n_notes?: number;
  n_comments?: number;
  /** The assistant's notes and the scientist's comments (Spec 126.12). */
  notes?: McpNote[];
  comments?: McpNote[];
}

export interface McpNote {
  id: number;
  at: string;
  text: string;
  label?: string;
}

export const getMcpTasks = () => get<McpTaskList>("/api/mcp/tasks");
export const getMcpTask = (taskId: string) => get<McpTaskDetail>(`/api/mcp/tasks/${encodeURIComponent(taskId)}`);

export type McpTaskFamily = "cycles" | "steps" | "dcir" | "chargeability" | "rate_capability" | "time_capacity";

export interface McpRenderRequest {
  id: string;
  /** "saved_plot" redraws an existing analysis's plot (Spec 126.10); "portable_report" builds an
   * analysis's portable HTML report (Spec 126.11); the default is a task's plot. */
  kind?: "task" | "saved_plot" | "portable_report";
  analysis_id?: number | null;
  plot_id?: string | null;
  family?: McpTaskFamily;
  task_id: string;
  revision: number;
  spec: AnalysisSpec;
  plot: SavedAnalysisPlot;
  result_key: string | null;
  /** A report request carries "html", which only the report builder reads. */
  format: "png" | "svg" | "pdf";
  width: number;
  height: number | null;
}

/** Long poll: claim the oldest queued figure request, or null after the wait (204).
 * A POST with a JSON body, so a browser sends it from another site only after a
 * CORS preflight that the backend refuses. */
export async function nextMcpRenderRequest(waitSeconds: number, signal?: AbortSignal): Promise<McpRenderRequest | null> {
  const res = await apiFetch(
    await apiUrl(`/api/mcp/render-queue/next?wait=${waitSeconds}`),
    { method: "POST", body: "{}", signal },
    { "Content-Type": "application/json" },
  );
  if (res.status === 204) return null;
  if (!res.ok) throw new ApiError(res.status, res.statusText);
  return res.json();
}

/** The family's own result shape; the caller knows it from the request's family. */
export const getMcpRenderResult = <T = ComputeResult>(requestId: string) =>
  get<T>(`/api/mcp/render-queue/${encodeURIComponent(requestId)}/result`);

/** Time/Capacity only (Spec 126.9): the full-detail rows of the claimed request's figure inside its x range,
 * at the image's resolution; the MCP-scoped twin of `/analyses/{id}/time-capacity/figure`. */
export const getMcpRenderFigureData = <T extends TimeCapacityResult = TimeCapacityResult>(
  requestId: string,
  body: { x_range: [number, number] | null; max_points_per_cell: number },
) => post<T>(`/api/mcp/render-queue/${encodeURIComponent(requestId)}/figure-data`, body);

/** Raw upload of a drawn figure; `variant: "model"` is the reduced PNG copy. */
export async function uploadMcpRenderImage(
  requestId: string,
  blob: Blob,
  options: { variant: "full" | "model"; contentType: string; width?: number; height?: number },
): Promise<void> {
  const query = new URLSearchParams({ variant: options.variant });
  if (options.width) query.set("width", String(options.width));
  if (options.height) query.set("height", String(options.height));
  const res = await apiFetch(
    await apiUrl(`/api/mcp/render-queue/${encodeURIComponent(requestId)}/image?${query}`),
    { method: "POST", body: blob },
    { "Content-Type": options.contentType },
  );
  if (!res.ok) throw new ApiError(res.status, res.statusText);
}

/** Spec 126.18: points the drawn figure leaves outside an axis range, sent before the image. */
export const postMcpRenderNotes = (requestId: string, notes: { outside_range: unknown[] }) =>
  post<{ accepted: boolean }>(`/api/mcp/render-queue/${encodeURIComponent(requestId)}/notes`, notes);
export const failMcpRender = (requestId: string, message: string) =>
  post<{ accepted: boolean }>(`/api/mcp/render-queue/${encodeURIComponent(requestId)}/failed`, { message });
export const putMcpSettings = (body: McpSettingsUpdate) => put<McpSettings>("/api/mcp/settings", body);
export const createMcpClient = (name: string) => post<McpIssuedKey>("/api/mcp/clients", { name });
export const newMcpClientKey = (clientId: string) =>
  post<McpIssuedKey>(`/api/mcp/clients/${encodeURIComponent(clientId)}/new-key`, {});
export const revokeMcpClient = (clientId: string) =>
  post<{ revoked: boolean; sessions_ended: number }>(`/api/mcp/clients/${encodeURIComponent(clientId)}/revoke`, {});
export const testMcpClient = (clientId: string) =>
  post<McpTestResult>(`/api/mcp/clients/${encodeURIComponent(clientId)}/test`, {});
export const detectMcpClientConfig = () => get<McpConfigDetect>("/api/mcp/client-config/detect");
export const previewMcpClientConfig = (body: { target: McpConfigTarget; client_id: string; key: string }) =>
  post<McpConfigPreview>("/api/mcp/client-config/preview", body);
export const applyMcpClientConfig = (body: { target: McpConfigTarget; client_id: string; key: string }) =>
  post<McpConfigApplied>("/api/mcp/client-config/apply", { ...body, confirm: true });
export const getMcpSessions = () => get<McpSessions>("/api/mcp/sessions");
export const revokeMcpSession = (sessionId: string) =>
  post<{ revoked: boolean }>(`/api/mcp/sessions/${encodeURIComponent(sessionId)}/revoke`, {});

// Spec 126.12: watch, take over, comments, what was sent, change notifications.
export interface McpTaskFigure {
  family: McpTaskFamily;
  plot_key: string;
  name: string;
  revision: number;
  figure_available: boolean;
  reason?: string;
  spec?: AnalysisSpec;
  plot?: SavedAnalysisPlot;
  result?: unknown;
}

export interface McpSentEntry {
  at: string;
  tool: string;
  session_id: string;
  client_name: string | null;
  task_id: string | null;
  bytes: number;
  names: string[];
  value_count: number;
  figures: number;
  figure_format: string | null;
  error: boolean;
}

export interface McpSentRecord {
  /** Label sent to the AI client ("Cell 12") -> the real name, for display in the app only (Spec 126.14). */
  real_names?: Record<string, string>;
  entries: McpSentEntry[];
  dropped: number;
  client_name: string | null;
}

export interface McpChangeEvent {
  seq: number;
  at: string;
  client_name: string | null;
  text: string;
  target_kind: "task" | "analysis" | "";
  target_id: string;
}

const taskUrl = (taskId: string) => `/api/mcp/tasks/${encodeURIComponent(taskId)}`;
export const getMcpTaskFigure = (taskId: string, plotKey: string) =>
  get<McpTaskFigure>(`${taskUrl(taskId)}/plots/${encodeURIComponent(plotKey)}/figure`);
export const takeOverMcpTask = (taskId: string, body: { analysis_id: number; expected_revision: number }) =>
  post<McpTaskDetail>(`${taskUrl(taskId)}/take-over`, body);
export const releaseMcpTask = (taskId: string) => post<McpTaskDetail>(`${taskUrl(taskId)}/release`, {});
export const handBackMcpTask = (taskId: string) => post<McpTaskDetail>(`${taskUrl(taskId)}/hand-back`, {});
export const commentOnMcpTask = (taskId: string, text: string) => post<McpNote>(`${taskUrl(taskId)}/comments`, { text });
export const getMcpTaskSentRecord = (taskId: string) => get<McpSentRecord>(`${taskUrl(taskId)}/sent-record`);
export const exportMcpTaskSentRecord = (taskId: string) =>
  post<{ file_name: string; entries: number }>(`${taskUrl(taskId)}/sent-record/export`, {});
export const exportMcpSessionSentRecord = (sessionId: string) =>
  post<{ file_name: string; entries: number }>(`/api/mcp/sessions/${encodeURIComponent(sessionId)}/sent-record/export`, {});
export const getMcpChanges = (after: number) => get<{ events: McpChangeEvent[]; latest: number }>(`/api/mcp/changes?after=${after}`);

export interface AutomationPauseState {
  paused: boolean;
  paused_until: string | null;
  seconds_remaining: number | null;
}

export interface DownloadEntry {
  id: string;
  filename: string;
  path: string;
  kind: string;
  bytes: number | null;
  created_at: string;
  exists: boolean;
  seen: boolean;
}

export interface SavedDownload {
  saved: boolean;
  filename: string;
  path: string;
  entry?: DownloadEntry;
}

export type SourceCheckFileStatus =
  | "queued"
  | "checking"
  | "online"
  | "changed"
  | "updating"
  | "ready"
  | "deferred"
  | "skipped"
  | "waiting_retry"
  | "offline"
  | "error"
  | "failed";

export type SourceCheckScope = "all_ordered_sources" | "tracked_tails";

export interface SourceCheckJob {
  id: number;
  status: "running" | "completed" | "failed";
  total: number;
  completed: number;
  online: number;
  changed: number;
  offline: number;
  deferred?: number;
  errors: number;
  hashed?: number;
  skipped_complete: number;
  changed_file_ids: number[];
  phase?: "checking" | "retry_wait" | "retrying" | "updating" | "completed";
  update_after_check?: boolean;
  update_total?: number;
  update_completed?: number;
  updated?: number;
  updated_file_ids?: number[];
  ready_cell_ids?: number[];
  update_errors?: { file_id: number; filename: string; error: string }[];
  requested_cell_ids: number[];
  /** Spec 132.3: set while this check waits for the automatic check to stop. */
  waiting_for_job_id?: number | null;
  workers: number;
  scan_mode?: "checksum" | "metadata";
  trigger?: "manual" | "tray" | "scheduled";
  source_scope?: SourceCheckScope;
  source_cell_ids?: number[];
  skipped_detached_source_ids?: number[];
  skipped_adoption_sources?: {
    file_id: number;
    reason: "detached" | "became_historical" | "registered_identity_changed" | "source_changed_again" | "online_only";
    message: string;
  }[];
  retry_count?: number;
  retry_delay_seconds?: number;
  retry_attempt?: number;
  retry_total?: number;
  retry_completed?: number;
  retry_next_at?: string | null;
  files: {
    file_id: number;
    filename: string;
    status: SourceCheckFileStatus;
    error: string | null;
  }[];
  started_at: string;
  completed_at: string | null;
  error: string | null;
}

// ------------------------------------------------------------------ types

export type MprReadMode = "safe" | "permissive";

export interface MprReadPresentation {
  read_mode?: MprReadMode;
  exploratory?: boolean;
  scientific_interpretation?: "pending" | "verified" | "exploratory" | "unavailable";
  interpretation_warnings?: {
    code: string;
    message: string;
    quantity?: string;
    count?: number;
    examples?: Record<string, number | string | boolean | null>[];
  }[];
}

export interface SourceFile extends MprReadPresentation {
  id: number;
  hash: string;
  path: string;
  filename: string;
  size: number;
  ext: string;
  nda_version: string | null;
  device_info: string | null;
  channel: string | null;
  barcode: string | null;
  remarks: string | null;
  start_time: string | null;
  active_mass_mg: number | null;
  nominal_capacity_mah: number | null;
  location_status: "online" | "offline" | "changed" | "changing";
  parse_status: "unparsed" | "parsing" | "parsed" | "metadata_only" | "error";
  parse_error: string | null;
  parser_version: string | null;
  metadata_only: boolean;
  canonical_cycling: boolean;
  capability_warning: string | null;
  source_format: string | null;
  technique: string | null;
  software_version: string | null;
  reference_electrode: string | null;
  voltage_capabilities: {
    capabilities?: Record<string, boolean>;
    voltage_roles?: Record<string, string | null>;
    reference_electrode?: string | null;
    voltage_v_origin?: string | null;
    voltage_v_derived?: boolean;
  } | null;
  voltage_v_origin: string | null;
  voltage_v_derived: boolean | null;
  row_count: number | null;
  cycle_count: number | null;
  registered: boolean;
  test_id: number | null;
  test_name: string | null;
  cell_id: number | null;
  cell_name: string | null;
  created_at: string;
}

export interface CellSummary {
  id: number;
  name: string;
  description: string | null;
  archived: boolean;
  cycling_status: "active" | "complete";
  tags: string[];
  scientific_metadata: Record<
    "active_mass_mg" | "nominal_capacity_mah" | "electrode_area_cm2",
    {
      source_value: number | null;
      override_value: number | null;
      legacy_value: number | null;
      effective_value: number | null;
    }
  >;
  scientific_presets: {
    active_material: {
      preset_id: string | null;
      name: string | null;
      specific_capacity_mah_g: number | null;
    };
    electrode_area_preset_id: string | null;
    electrode_area_preset_name: string | null;
  };
  n_files: number;
  total_cycles: number;
  /** True when every source has a parsed, known cycle count. */
  cycle_count_ready: boolean;
  /** True only when every source has a complete cycle/capacity summary. */
  summary_ready: boolean;
  total_charge_capacity_mah: number | null;
  total_discharge_capacity_mah: number | null;
  max_specific_discharge_capacity_mah_g: number | null;
  has_offline: boolean;
  has_changed: boolean;
  has_changing: boolean;
  has_parsing: boolean;
  has_metadata_only: boolean;
  has_summary_pending: boolean;
  has_summary_error: boolean;
  created_at: string;
  last_data_update_at?: string | null;
  /** Filesystem modification time of the Cell's ordered tail source file. */
  last_modified_at?: string | null;
  /** Compact source metadata used by the analysis sample picker facets. */
  source_facets?: {
    system: string;
    format: string | null;
    technique: string | null;
  }[];
  /** Optional picker column sets (Spec 133 Part A), present only when requested. */
  instrument?: string | null;
  channel?: string | null;
  barcode?: string | null;
  test_start?: string | null;
  folder_names?: string[];
  replicate_group_names?: string[];
  analysis_count?: number;
}

export interface RecordedMass {
  kind: "active_material" | "characteristic";
  value: number;
  unit: "mg" | "g";
}

export type CellSource = Omit<SourceFile, "test_id" | "test_name"> & {
  position: number;
  tracked_tail: boolean;
  recorded_masses?: RecordedMass[];
  maccor_scap?: number | null;
  maccor_mass_from_scap?: boolean;
};

export interface CellDetail extends CellSummary {
  metadata: Record<string, string>;
  sources: CellSource[];
}

/**
 * One source's complete parsed file header. Fetched on demand rather than with
 * the Cell detail: it is ~57 KB per source and is normally left collapsed.
 */
export interface CellSourceHeader {
  source_file_id: number;
  filename: string;
  header: Record<string, string | number | boolean | null>;
}

export interface ProtocolStep {
  number: number;
  type_id: number;
  type: string;
  direction: "charge" | "discharge" | "rest" | "control" | "other";
  current_ma: number | null;
  c_rate: number | null;
  c_rate_source: "explicit" | "inferred" | null;
  target_voltage_v: number | null;
  stop_voltage_v: number | null;
  stop_current_ma: number | null;
  stop_c_rate: number | null;
  stop_c_rate_source: "inferred" | null;
  time_limit_s: number | null;
  record_interval_s: number | null;
  record_voltage_delta_v: number | null;
  protection_upper_v: number | null;
  protection_lower_v: number | null;
  /** Source-declared controls preserved for BioLogic/GCPL protocol identity. */
  capacity_limit_mah?: number | null;
  hold_duration_s?: number | null;
  rest_duration_s?: number | null;
  final_voltage_test_v?: number | null;
  loop_body_inclusive?: boolean | null;
  loop_start_step: number | null;
  loop_count: number | null;
  summary: string;
  /** The same settings as `summary`, split into labelled values for display. */
  facts?: { key: string; label: string; value: string; note: string | null }[];
  /**
   * Limit conditions exactly as the file states them. Often the only thing
   * distinguishing steps that share a rate and a cutoff.
   */
  conditions?: {
    expression: string;
    name: string | null;
    value: number | null;
    comparator_id: number | null;
    jump_step: number | null;
    global_user_id?: number | null;
    stores_as?: string | null;
  }[];
}

export interface ProtocolGroup {
  id: string;
  kind: "sequence" | "repeated_block";
  label: string;
  start_step: number;
  end_step: number;
  repeat_count: number;
  control_step: number | null;
  /** How deeply this block is nested; 0 is the outermost tier. */
  depth: number;
  /** Steps this node owns directly. Nested blocks own the rest. */
  step_numbers: number[];
  /** Everything the node runs, including nested blocks — use this to select it. */
  all_step_numbers: number[];
  children: ProtocolGroup[];
  summary: string;
}

export interface FileProtocol {
  signature: string;
  /** Signatures from earlier protocol identity generations retained for saved targets. */
  legacy_signatures?: string[];
  n_steps: number;
  n_executable_steps: number;
  steps: ProtocolStep[];
  /** Nested block structure: loops contain the blocks and sequences they run. */
  groups: ProtocolGroup[];
  /** The basis for every C-rate shown, so a reader can convert back to mA. */
  nominal_capacity_mah?: number | null;
  nominal_capacity_inferred?: boolean;
  summary: {
    charge_cutoffs: { voltage_v: number; step_count: number }[];
    discharge_cutoffs: { voltage_v: number; step_count: number }[];
    protection_windows: { lower_v: number | null; upper_v: number | null }[];
    record_intervals_s: number[];
  };
  warnings: string[];
}

export interface CellProtocol {
  cell_id: number;
  cell_name: string;
  tests: {
    id: number;
    name: string;
    files: {
      id: number;
      filename: string;
      path: string;
      hash: string;
      /** Transitional alias used by older/local protocol payloads. */
      source_hash?: string;
      observed_steps: {
        step_index: number;
        execution_count: number;
        cycle_count: number;
        cycles: number[];
      }[];
      protocol: FileProtocol;
    }[];
  }[];
}

export interface ProtocolSegmentTarget {
  protocol_signature: string;
  step_indices: number[];
}

export interface ProtocolSegment {
  id: string;
  name: string;
  targets: ProtocolSegmentTarget[];
  /** Analysis-local provenance; scientific targets remain authoritative. */
  protocol_group_id?: string | null;
}

/**
 * A user-reviewed, analysis-local view over one or more source protocol
 * families. The analysis engine still receives the exact source signatures in
 * ProtocolSegmentTarget; this metadata only lets the editor expose a named
 * workflow grouping and map selections back to those source-local targets.
 */
export interface ProtocolFamilyGroup {
  id: string;
  name: string;
  family_signatures: string[];
  reference_signature: string;
  comparison_mode: "strict" | "workflow" | "custom";
  comparison_dimensions: {
    structure: boolean;
    termination: boolean;
    rates: boolean;
    timing: boolean;
    voltage: boolean;
    recording: boolean;
  };
  ignore_empty_rest_pause: boolean;
}

export interface ReplicateGroupSummary {
  id: number;
  name: string;
  description: string | null;
  cell_ids: number[];
  cells: Pick<
    CellSummary,
    | "id"
    | "name"
    | "description"
    | "archived"
    | "has_metadata_only"
    | "total_charge_capacity_mah"
    | "total_discharge_capacity_mah"
  >[];
  average_total_charge_capacity_mah: number | null;
  average_total_discharge_capacity_mah: number | null;
  folder_ids: number[];
  created_at: string;
}

export interface ReplicateGroupPreview {
  quantity: string;
  series: { cell_id: number; cell_name: string; x: number[]; y: number[] }[];
  aggregate: {
    cycle: number[];
    mean: number[];
    median: number[];
    q1: number[];
    q3: number[];
    min: number[];
    max: number[];
    std: (number | null)[];
    count: number[];
  };
  stats: {
    n_cells: number;
    n_plotted_cells: number;
    average_cycle_count: number | null;
    average_initial_capacity: number | null;
    average_max_capacity: number | null;
    average_final_capacity: number | null;
    average_total_charge_capacity: number | null;
    average_total_discharge_capacity: number | null;
  };
}

export interface GroupInfo {
  id: number;
  project_id: number;
  name: string;
  color: string | null;
  position: number;
  cell_ids: number[];
}

export interface ProjectNode {
  id: number;
  type: "project";
  folder_id: number | null;
  name: string;
  description: string | null;
  cell_ids: number[];
  groups: GroupInfo[];
  analyses: AnalysisRef[];
}

/** Cached cycling metrics shown in the project explorer's right-hand columns. */
export interface RowMetrics {
  /** null while the capacity summary is still being backfilled — not zero. */
  cycle_count: number | null;
  max_discharge_capacity_mah: number | null;
  /** Peak discharge capacity per gram of active material; null when no mass is known. */
  max_specific_discharge_capacity_mah_g: number | null;
  summary_pending: boolean;
}

export interface AnalysisRef {
  id: number;
  title: string;
  plot_count: number;
  saved_plots: AnalysisSavedPlotSummary[];
}

export interface FolderNode {
  id: number;
  type: "folder";
  name: string;
  parent_id: number | null;
  cell_ids: number[];
  cells: (Pick<CellSummary, "id" | "name" | "description" | "archived"> & RowMetrics)[];
  replicate_groups: (Pick<
    ReplicateGroupSummary,
    "id" | "name" | "description" | "cell_ids"
  > &
    RowMetrics & { member_count: number })[];
  children: FolderNode[];
  projects: ProjectNode[];
  analyses: AnalysisRef[];
}

export interface Tree {
  folders: FolderNode[];
  projects: ProjectNode[];
}

export interface TagInfo {
  id: number;
  name: string;
  n_cells: number;
  n_analyses: number;
}

export interface CollectionInfo {
  id: number;
  name: string;
  n_analyses: number;
}

// ------------------------------------------------- analyses (spec v4)

export interface SelectionEntry {
  kind: "cell" | "replicate_group";
  ref_id: number;
  label_override?: string | null;
}

export interface Exclusion {
  cell_id: number;
  /** Missing on legacy entries, which apply to every occurrence of the cell. */
  entry_kind?: SelectionEntry["kind"] | null;
  entry_ref_id?: number | null;
  reason?: string | null;
  excluded_at?: string;
}

export interface StepsSeriesSpec {
  id: string;
  cell_id: number;
  segment_id: string;
}

export interface StepsViewSpec {
  quantity: "time" | "cv_charge_time" | "voltage" | "capacity" | "block_duration";
  direction: "charge" | "discharge" | "total";
  include_rest: boolean;
  x_axis: "occurrence" | "cycle" | "time";
}

export interface DcirSegmentTarget {
  protocol_signature: string;
  rest_step_index: number;
  pulse_step_index: number;
  direction: "charge" | "discharge";
  current_ma: number | null;
  c_rate: number | null;
  rest_duration_s: number | null;
  pulse_duration_s: number | null;
}

export interface DcirSegment {
  id: string;
  name: string;
  targets: DcirSegmentTarget[];
  /** Analysis-local provenance; scientific targets remain authoritative. */
  protocol_group_id?: string | null;
}

export interface DcirSeriesSpec {
  id: string;
  cell_id: number;
  segment_id: string;
}

export interface DcirCandidateFilter {
  min_rest_s: number;
  max_pulse_s: number;
  min_ratio: number;
}

export interface DcirViewSpec {
  quantity: "absolute" | "relative";
  x_axis: "occurrence" | "cycle" | "time";
  candidate_filter: DcirCandidateFilter;
  /** Display-only unit of absolute DCIR; absent means mΩ. Data stays in mΩ. */
  unit?: "mohm" | "ohm";
}

export interface ChargeabilityComputationSpec {
  initial_soc_max_pct: number;
  final_soc_min_pct: number;
  min_current_ceiling_c: number;
  soc_tolerance_pct: number;
}

export interface ChargeabilityViewSpec {
  x_axis:
    | "time"
    | "soc_pct"
    | "capacity_mah"
    | "capacity_mah_g"
    | "capacity_mah_cm2";
  y_axis:
    | "c_rate"
    | "current_ma"
    | "current_ma_g"
    | "current_ma_cm2";
  time_unit: PlotTimeUnit;
}

export interface RateCapabilityFamilyPatternSpec {
  enabled: boolean;
  charge_structure: "auto" | "cc_cv" | "cccv" | "cc";
  fixed_rate_c: number | null;
  selected_rates_c: number[];
  monotonic: "ignore" | "prefer" | "require";
  scaffold: "ignore" | "prefer" | "require";
}

export interface RateCapabilityComputationSpec {
  min_points: number;
  cutoff_tolerance_v: number;
  rate_tolerance_fraction: number;
  families: {
    charge: RateCapabilityFamilyPatternSpec;
    discharge: RateCapabilityFamilyPatternSpec;
  };
}

export interface RateCapabilityViewSpec {
  x_axis: "c_rate" | "current_ma" | "current_ma_g" | "current_ma_cm2";
  y_axis:
    | "capacity_mah"
    | "capacity_mah_g"
    | "capacity_mah_cm2"
    | "retention_pct"
    | "asymmetry_ratio";
  show_charge: boolean;
  show_discharge: boolean;
  x_spacing: "equal" | "proportional";
  visualization: "line" | "bar";
}

export const ANALYSIS_TAB_KEYS = [
  "time_capacity",
  "cycles",
  "steps",
  "polarization",
  "crate",
  "chargeability",
  "dcir",
  "recap",
  "settings",
] as const;

export type AnalysisTabKey = (typeof ANALYSIS_TAB_KEYS)[number];

export interface SavedAnalysisPlot {
  id: string;
  tab: AnalysisTabKey;
  name: string;
  subtitle: string;
  description: string | null;
  /** Saved plots store visibility only; analysis-level sample entries remain global. */
  selection: {
    entries: SelectionEntry[];
    exclusions: Exclusion[];
    hidden_replicate_group_ids?: number[];
  };
  computation: AnalysisSpec["computation"];
  aggregation: AnalysisSpec["aggregation"];
  presentation: AnalysisSpec["presentation"];
  created_at: string;
  modified_at: string;
}

export type PlotPaletteKey =
  | "app"
  | "pastel"
  | "publication"
  | "presentation"
  | "okabe_ito"
  | "tableau"
  | "blues"
  | "viridis"
  | "monochrome"
  | "custom";

export type PlotExportFormat = "png" | "svg" | "pdf";
export type PlotAspectRatioKey =
  | "view"
  | "square"
  | "four_three"
  | "sixteen_nine"
  | "a4_portrait"
  | "a4_landscape"
  | "custom";

export interface PlotAxisStyle {
  /** Absent means linear, so saved plots are unchanged (Spec 126.10). */
  type?: "linear" | "log";
  mode: "auto" | "manual";
  min: number | null;
  max: number | null;
  tick_mode: "auto" | "step" | "count";
  dtick: number | null;
  tick_count: number | null;
  title_standoff: number;
  tick_label_standoff: number;
}

export interface PlotAxisScope {
  x_title?: string | null;
  y_title?: string | null;
  y2_title?: string | null;
  x_axis?: Partial<PlotAxisStyle>;
  y_axis?: Partial<PlotAxisStyle>;
  y2_axis?: Partial<PlotAxisStyle>;
}

export type PlotLineDash = "solid" | "dot" | "dash" | "longdash";
export type PlotReferenceAxisId = "x" | "y" | "y2" | "y3";
export interface PlotReferenceBinding {
  axis: PlotReferenceAxisId;
  quantity: string;
  units: string;
}
export interface PlotReferenceLine {
  id: string;
  enabled: boolean;
  binding: PlotReferenceBinding;
  position: number;
  span: { mode: "domain" | "bounded"; binding: PlotReferenceBinding; min: number; max: number };
  color: string;
  opacity: number;
  width: number;
  dash: PlotLineDash;
  layer: "below" | "above";
  label: {
    visible: boolean;
    text: string;
    include_value: boolean;
    include_units: boolean;
    placement: "line" | "free";
    along: number;
    side: "above" | "below" | "left" | "right";
    align: "left" | "center" | "right";
    angle: number;
    x: number;
    y: number;
    xshift: number;
    yshift: number;
    font_size: number;
    color: string;
    background: string;
    border_color: string;
    border_width: number;
    border_pad: number;
  };
}
export type PlotMarkerSymbol =
  | "circle"
  | "square"
  | "diamond"
  | "triangle-up"
  | "cross"
  | "x";
export type PlotMarkerMode = "none" | "points" | "lines_points";

/**
 * Per-series appearance. Every field is optional and an unset field falls
 * through to the layer beneath (rule, then the tab's base PlotStyle), so an
 * override only carries what the user actually changed.
 */
export interface SeriesStyleOverride {
  shades?: SeriesShades;
  /** Shared channel naming on the Cell/group source key; presentation only. */
  channel_naming?: {
    enabled: boolean;
    base_name: string;
    labels: { voltage: string; working_potential: string; counter_potential: string };
    invert_electrode_labels: boolean;
  } | null;
  /** Legend label. Unset keeps the series' own name. */
  name?: string | null;
  color?: string | null;
  line_width?: number | null;
  line_dash?: PlotLineDash | null;
  line_shape?: "linear" | "spline" | "hv" | null;
  marker_mode?: PlotMarkerMode | null;
  marker_symbol?: PlotMarkerSymbol | null;
  marker_size?: number | null;
  marker_open?: boolean | null;
  opacity?: number | null;
  /** Draw the series but keep it out of the legend box. */
  show_in_legend?: boolean | null;
  /** Hide the series entirely without removing it from the analysis. */
  hidden?: boolean | null;
  /** Per-series override of the tab-level secondary-colour-linking default. */
  link_color?: boolean | null;
}

export type SeriesRuleField = "label" | "cell_name" | "group_name" | "kind";

/**
 * Bulk styling for series matching a condition. Rules apply in array order,
 * later winning, and all of them lose to an explicit per-series override.
 */
export interface SeriesStyleRule {
  id: string;
  enabled: boolean;
  field: SeriesRuleField;
  operator: "contains" | "equals" | "starts_with" | "ends_with" | "matches";
  value: string;
  case_sensitive?: boolean;
  style: SeriesStyleOverride;
}

export interface CycleShadingConfig {
  enabled: boolean;
  mode: "lightness" | "saturation" | "both";
  first_lightness: number;
  last_lightness: number;
  first_saturation: number;
  last_saturation: number;
  reverse: boolean;
  progression: "smooth" | "stepped";
  bands: number;
  /** Frozen canonical scientific cycle bounds, never the selected window. */
  cycle_start: number;
  cycle_end: number;
  /** Source of the frozen bounds; full ranges change only on an explicit update. */
  range_source?: "full" | "manual";
  /** False only for an unconfirmed editor default when full bounds are unavailable. */
  range_confirmed?: boolean;
}

export interface PlotCycleShading {
  defaults?: CycleShadingConfig;
  /** Sample identities c<cell_id> / g<group_id>, shared by voltage channels. */
  samples?: Record<string, CycleShadingConfig>;
}

export interface ShadeScale {
  /** Older saved endpoint pairs use the custom palette and linear emphasis. */
  palette?: "series" | "custom";
  emphasis?: "linear" | "early" | "late" | "custom";
  /** Position of the halfway colour and opacity within the low/high range, for Custom. */
  midpoint_fraction?: number;
  low_color: string;
  high_color: string;
  low_opacity: number;
  high_opacity: number;
  mode: "continuous" | "intervals";
  interval: number;
  /** Omitted bounds use the complete Cell histories in this plot. */
  range?: [number, number];
}

export interface SeriesShades {
  enabled: boolean;
  quantity: string;
  scale?: ShadeScale;
}

export interface PlotStyle {
  shade_scales?: Record<string, ShadeScale>;
  /** Applied only to Voltage/Capacity; dormant in other views. */
  cycle_shading?: PlotCycleShading;
  /** Presentation-only thresholds, bound to exact axis quantity and units. */
  reference_lines?: PlotReferenceLine[];
  palette: PlotPaletteKey;
  palette_id?: string | null;
  palette_colors?: string[];
  /** How colours are chosen past the end of the palette. Absent means "repeat". */
  palette_overflow_mode?: "repeat" | "generate";
  custom_colors: Record<string, string>;
  line_width: number;
  line_dash: "solid" | "dot" | "dash" | "longdash";
  marker_mode: "none" | "points" | "lines_points";
  marker_size: number;
  marker_symbol: "circle" | "square" | "diamond" | "triangle-up" | "cross" | "x";
  /** Draw markers as open (outline only) rather than filled. */
  marker_open: boolean;
  individual_opacity: number;
  band_opacity: number;
  low_n_color: string;
  low_n_marker_symbol: "circle" | "square" | "diamond" | "cross" | "x" | "triangle-up";
  low_n_marker_size: number;
  show_grid: boolean;
  show_zero_line: boolean; // y axis only — an x zero line is meaningless on cycle plots
  show_frame: boolean;
  plot_bgcolor: string;
  paper_bgcolor: string;
  frame_color: string;
  frame_width: number;
  x_title: string | null;
  y_title: string | null;
  y2_title: string | null; // CE overlay axis
  /** A title drawn above the plot; absent or empty draws none (Spec 126.10). */
  plot_title?: string | null;
  x_axis: PlotAxisStyle;
  y_axis: PlotAxisStyle;
  y2_axis: PlotAxisStyle;
  axis_scopes?: Partial<Record<AnalysisTabKey, PlotAxisScope>>;
  tick_font_size: number;
  axis_title_size: number;
  legend_font_size: number;
  tick_marks: "none" | "outside" | "inside";
  tick_length: number;
  tick_width: number;
  /** CE overlay trace styling (cycles tab right axis). */
  ce_custom_colors: Record<string, string>;
  ce_palette_mode?: "match" | "secondary" | "single";
  ce_palette_id?: string | null;
  ce_palette_colors?: string[];
  ce_single_color?: string;
  ce_line_width: number;
  ce_line_dash: "solid" | "dot" | "dash" | "longdash";
  ce_marker_mode: "none" | "points" | "lines_points";
  ce_marker_size: number;
  ce_marker_symbol: "circle" | "square" | "diamond" | "triangle-up" | "cross" | "x";
  ce_marker_open: boolean;
  ce_opacity: number;
  /** Legacy single-field position; superseded by legend_mode/side/custom. */
  legend_position: "bottom" | "right" | "top" | "inside";
  legend_mode: "outside" | "inside" | "custom";
  legend_side: "top" | "bottom" | "left" | "right";
  legend_inside_position:
    | "top_left"
    | "top_center"
    | "top_right"
    | "center_left"
    | "center"
    | "center_right"
    | "bottom_left"
    | "bottom_center"
    | "bottom_right"
    | "custom";
  legend_orientation: "auto" | "h" | "v";
  legend_align: "start" | "center" | "end";
  legend_columns: number;
  legend_row_gap: number;
  legend_gap: number;
  legend_bg: string;
  legend_opacity: number;
  legend_border: boolean;
  legend_padding: number;
  export_transparent: boolean;

  /** Width allocated to each horizontal legend entry; 0 lets Plotly size it. */
  legend_entry_width: number;
  /** Paper coordinates (0..1) of the legend center when legend_mode=custom. */
  legend_custom_x: number;
  legend_custom_y: number;
  /** Data export preferences. */
  data_export_format: "csv" | "xlsx" | "parquet";
  data_precision: "standard" | "full";
  data_decimal_separator: "point" | "comma";
  data_delimiter: "comma" | "semicolon" | "tab";
  /** Spec 123 D9: keep every Nth row of a Time/Capacity data export (1 = all rows). */
  data_row_stride?: number;
  export_settings_version: number;
  export_format: PlotExportFormat;
  export_aspect_ratio: PlotAspectRatioKey;
  export_ppi: number;
  export_width: number;
  export_height: number;
  export_scale: number;
  export_include_title: boolean;
  /**
   * Per-series appearance, keyed by series identity (`c<cell_id>`,
   * `g<group_id>`, or `y2:coulombic_efficiency:<key>` for the CE overlay). Absent means
   * the plot renders exactly as it did before per-series styling existed.
   */
  series_overrides?: Record<string, SeriesStyleOverride>;
  /** Ordered bulk styling rules; see `seriesStyling.ts` for resolution order. */
  series_rules?: SeriesStyleRule[];
  /** Whether a secondary series (y2 axis or a named measure) inherits its primary's colour by default. Default true. */
  link_secondary_colors?: boolean;
  /** How a secondary series' legend name is derived by default. Default "derive". */
  secondary_name_mode?: "derive" | "independent";
  /** Suffix appended to the primary's name when deriving a secondary's name; null falls back to the descriptor's own suffix. */
  secondary_name_suffix?: string | null;
  /** Presentation order within each existing quantity/axis group. */
  series_order?: string[];
}

export interface ChargeBalanceReference {
  start_soc_pct?: number | null;
  basis?: "measured" | "mass";
  capacity_mah?: number | null;
  mass_mg?: number | null;
  specific_capacity_mah_g?: number | null;
}

export interface ChargeBalanceSettings {
  unit?: "mah" | "soc";
  show_voltage?: boolean;
  references?: Record<string, ChargeBalanceReference>;
}

export interface AnalysisSpec {
  spec_version: number;
  type: string; // "cycling" for now; protocol-specific types come later
  title: string;
  created_at: string;
  modified_at: string;
  selection: {
    entries: SelectionEntry[];
    exclusions: Exclusion[];
    hidden_replicate_group_ids?: number[];
  };
  /** Palette position owned by each sample, keyed `c<id>`/`g<id>`. Analysis-wide; see plotting/colorSlots.ts. */
  color_slots?: Record<string, number>;
  /**
   * Folders of the Analysis samples panel (Spec 133 E): display only, outside `selection` so they
   * never enter a cache identity. Keys `c<id>`/`g<id>`; a folder is `f:<id>` in `order`.
   */
  sample_folders?: { folders: { id: string; name: string; collapsed: boolean; members: string[] }[]; order: string[] };
  protocol_segments?: ProtocolSegment[];
  /** User-reviewed protocol-family groupings used by the protocol editor. */
  protocol_groups?: ProtocolFamilyGroup[];
  /** DCIR-only rest/pulse definitions. Never shared with other analysis tabs. */
  dcir_segments?: DcirSegment[];
  computation: {
    cycle_pairing?: "programmed" | "discharge_charge" | "charge_discharge";
    cycle_range: { start: number | null; end: number | null };
    exclude_check_cycles_every_n: number;
    retention_reference: { mode: "max_first_n" | "cycle"; n: number; cycle: number | null };
    formation_cycles: number;
    fec?: { convention: "combined_throughput" | "discharge" };
    polarization: {
      method:
        | "mean"
        | "first_first"
        | "last_last"
        | "last_charge_first_discharge"
        | "first_charge_last_discharge";
      direction: "charge_minus_discharge" | "discharge_minus_charge";
    };
    protocol_filter?: {
      excluded_segment_ids: string[];
      only_segment_ids: string[];
    };
    time_capacity?: {
      x_axis: "time" | "capacity_mah" | "capacity_mah_g" | "capacity_mah_cm2";
      time_unit: PlotTimeUnit;
      display_mode: "consecutive" | "overlap_reset" | "overlap_mirror";
      /** Missing on older saved plots: align each Cell at the selected range start. */
      time_reference?: "selected_range" | "test_start";
      stacked: boolean;
      current_left: "current_ma" | "current_density" | "c_rate";
      current_right: "none" | "current_ma" | "current_density" | "c_rate";
      electrode_area_cm2: number | null;
      view: "voltage_current" | "dqdv" | "dvdq" | "charge_balance";
      balance?: ChargeBalanceSettings;
      derivative_phase: "both" | "charge" | "discharge";
      derivative_specific: boolean;
      derivative_absolute_discharge: boolean;
      smoothing_window: number;
      cycle_start: number | null;
      cycle_end: number | null;
      cycles: number[];
      max_points_per_cell: number;
      /**
       * Stable internal quantity ID for the plotted/exported voltage
       * channel (Spec 040.4). Old saved specs lack this field and resolve
       * to "voltage" (the primary/cell voltage, unchanged default) through
       * the same `{ ...DEFAULT_TIME_CAPACITY, ... }` merge every other
       * field already uses. Only applies to the voltage/current plot;
       * derivative views (dQ/dV, dV/dQ) always use the primary voltage.
       */
      voltage_channel: "voltage" | "working_potential" | "counter_potential";
      /**
       * Voltage quantities rendered together by the voltage/current view.
       * Optional for compatibility with saved specs written before
       * multi-voltage selection; when absent, `voltage_channel` is used.
       */
      voltage_channels?: ("voltage" | "working_potential" | "counter_potential")[];
    };
    steps?: {
      series: StepsSeriesSpec[];
      mode: "union" | "contiguous";
      /** Legacy single-segment setting, normalized by the Steps UI/backend. */
      segment_id?: string | null;
    };
    dcir?: {
      series: DcirSeriesSpec[];
    };
    chargeability?: ChargeabilityComputationSpec;
    rate_capability?: RateCapabilityComputationSpec;
  };
  aggregation: {
    mode: "replicate_mean" | "none";
    dispersion: "std" | "sem" | "minmax" | "percentile";
    min_n_for_band: number;
  };
  presentation: {
    quantity: string;
    normalize_by_mass?: boolean;
    cycles_x_axis?: "cycle" | "fec";
    ce_overlay: boolean;
    show_individual_cells: boolean;
    legend: boolean;
    hidden_protocol_segment_ids?: string[];
    /**
     * Display-only visibility for user-visible series across plot families.
     * Keys are family-owned stable application identities; existing DCIR/Steps
     * identifiers remain supported. Kept out of the compute cache key (see
     * analysis_cache._scientific_spec) so toggling a line on or off never
     * triggers a recompute.
     */
    hidden_series_ids?: string[];
    /** Display-only: segment ids hidden across DCIR/steps series (all cells). */
    hidden_analysis_segment_ids?: string[];
    steps_view?: StepsViewSpec;
    dcir_view?: DcirViewSpec;
    chargeability_view?: ChargeabilityViewSpec;
    rate_capability_view?: RateCapabilityViewSpec;
    /**
     * Hide protocol diagnostic/support cycles detected from lower phase
     * capacity outliers. Presentation-only: the computed result and every
     * export keep the full data, so the choice is always reversible.
     */
    hide_diagnostic_cycles?: boolean;
    /**
     * With diagnostic cycles hidden, also close the gaps they leave: drop the
     * points from the axis and renumber the survivors 1..N (display only).
     */
    reindex_diagnostic_cycles?: boolean;
    /** Lower-capacity deviation from the local post-formation median. */
    diagnostic_tolerance?: number;
    /** Legacy single style shared by all tabs; superseded by plot_styles. */
    plot_style?: PlotStyle;
    /** One fully independent style per plot tab. */
    plot_styles?: Partial<Record<AnalysisTabKey, Partial<PlotStyle>>>;
    /** Dormant Time/Capacity axes for this plot only, outside transferable styles. */
    time_secondary_axes?: Record<string, { axis: PlotAxisStyle; title: string | null }>;
  };
  saved_plots?: SavedAnalysisPlot[];
  /**
   * At most one unsaved draft plot per plot tab. Kept outside `saved_plots` so
   * warmup, the command palette, and portable export cannot pick them up.
   */
  draft_plots?: Partial<Record<AnalysisTabKey, AnalysisDraftPlot>> | null;
  /** @deprecated Migrated into `draft_plots` on load. */
  draft_plot?: AnalysisDraftPlot | null;
}

/** Session-only draft snapshot (thumbnails / save dialog). Not persisted. */
export interface AnalysisDraftPlot {
  tab: AnalysisTabKey;
  name: string | null;
  selection: SavedAnalysisPlot["selection"];
  computation: AnalysisSpec["computation"];
  aggregation: AnalysisSpec["aggregation"];
  presentation: AnalysisSpec["presentation"];
  updated_at: string;
}

export interface AnalysisSavedPlotSummary {
  id: string;
  name: string;
  tab: string;
  subtitle: string;
  quantity: string;
}

export interface AnalysisEntryRef {
  kind: string;
  ref_id: number;
}

export interface AnalysisSummary {
  id: number;
  title: string;
  type: string;
  folder: { id: number; name: string } | null;
  n_entries: number;
  n_cells: number;
  n_replicate_groups: number;
  n_exclusions: number;
  quantity: string | null;
  saved_plots: AnalysisSavedPlotSummary[];
  entry_refs: AnalysisEntryRef[];
  has_provenance: boolean;
  /** A source file changed after this analysis was last computed. */
  sources_changed: boolean;
  computed_at: string | null;
  parser_version: string | null;
  calc_version: string | null;
  created_at: string;
  modified_at: string;
}

export interface AnalysisUsageMatchedRef {
  kind: "cell" | "replicate_group" | string;
  ref_id: number;
  name: string;
}

export interface AnalysisUsagePlot {
  id: string;
  name: string;
  tab: string;
  affected: boolean;
}

export interface AnalysisUsageItem {
  id: number;
  title: string;
  matched: AnalysisUsageMatchedRef[];
  remaining_entry_count: number;
  becomes_empty: boolean;
  plots: AnalysisUsagePlot[];
}

export interface AnalysisUsageResponse {
  analyses: AnalysisUsageItem[];
  empty_after: number[];
}

export interface AnalysisSourceSnapshot {
  previous?: boolean;
  revision: string;
  maximum: number;
  status: "preparing_data" | "needs_attention" | null;
  issues?: { cell_id: number; name: string; reason: "read_error" | "unfinished_update" }[];
}

export interface AnalysisFull extends AnalysisSummary {
  source_snapshot?: AnalysisSourceSnapshot;
  spec: AnalysisSpec;
  provenance: Provenance | null;
  selection_cells: (Pick<CellSummary, "id" | "name" | "description" | "archived"> & {
    source_count: number;
    metadata_only: boolean;
  })[];
  selection_groups: {
    id: number;
    name: string;
    description: string | null;
    cell_ids: number[];
    cells: (Pick<CellSummary, "id" | "name" | "description" | "archived"> & {
      source_count: number;
      metadata_only: boolean;
    })[];
  }[];
}

export interface PortableAnalysisEstimate {
  cells: number;
  sources: number;
  cache_bytes: number;
  runtime_bytes: number;
  runtime_embedded_bytes: number;
  plot_count: number;
  report_shell_bytes: number;
  estimated_per_plot_bytes: number;
  original_bytes: number;
  missing_originals: number;
  estimated_without_originals: number;
  estimated_with_originals: number;
}

export type PortableSourcePreflightStatus =
  | "current"
  | "changed"
  | "unavailable"
  | "changing"
  | "error";

export interface PortableSourcePreflightItem {
  source_id: number;
  filename: string;
  path: string;
  cell_id: number;
  cell_name: string;
  status: PortableSourcePreflightStatus;
  expected_size: number | null;
  expected_mtime_ns: string | null;
  message: string | null;
}

export interface PortableSourcePreflight {
  ready: boolean;
  sources: PortableSourcePreflightItem[];
  current: number;
  changed: number;
  unavailable: number;
  changing: number;
  error: number;
  affected_analysis_ids: number[];
  affected_analyses: number;
}

export interface PortableSourceUpdateResult {
  updated: number;
  updated_source_ids: number[];
  updated_cell_ids: number[];
  errors: { source_id: number; filename: string; error: string }[];
  preflight: PortableSourcePreflight;
}

export interface PortableAnalysisImportResult {
  analysis: AnalysisFull;
  warnings: string[];
}

export interface PortableSourceCandidate {
  source_file_id: number;
  filename: string;
  path: string;
  hash: string;
  cell_id: number | null;
  cell_name: string | null;
  matched_on: string[];
  comparison: "library_newer" | "embedded_newer" | "unknown";
  cycle_count: number | null;
  row_count: number | null;
  size: number;
  location_status: string;
}

export interface PortableSourceReview {
  source_id: string;
  filename: string;
  hash: string;
  status: "exact" | "possible_update" | "new";
  embedded: boolean;
  cycle_count: number | null;
  row_count: number | null;
  size: number;
  message: string;
  exact_match: PortableSourceCandidate | null;
  candidates: PortableSourceCandidate[];
  suggested_action: "use_library" | "import_embedded";
  suggested_library_source_id?: number;
}

export interface PortableCellReview {
  cell_id: string;
  name: string;
  status: "reuse" | "review" | "add";
  sources: PortableSourceReview[];
}

export interface PortableAnalysisInspection {
  token: string;
  filename?: string;
  analysis_title: string;
  created_at: string | null;
  includes_original_files: boolean;
  plot_count: number;
  cells: PortableCellReview[];
  sources: PortableSourceReview[];
  requires_resolution: boolean;
}

export interface ProvenanceSourceFile extends MprReadPresentation {
  hash: string;
  position: number;
  parser_version: string;
}

export interface Provenance {
  computed_at: string;
  /**
   * Human-facing summary: the shared parser identity when every
   * contributing source used the same one, or "mixed" when they differ
   * (Spec 040.3 — sources may legitimately carry distinct identities).
   * Per-source pinned identity lives in `sources[].files[]`.
   */
  parser_version: string;
  calc_version: string;
  sources: {
    cell_id: number;
    file_hashes: string[];
    source_descriptors?: SourceDescriptor[];
    files?: ProvenanceSourceFile[];
  }[];
}

export interface SourceDescriptor extends MprReadPresentation {
  source_file_id?: number | null;
  source_position: number;
  filename: string;
  source_hash: string;
  parser_version?: string;
  status?: "ready" | "missing";
  tracked_tail: boolean;
  local_cycle_start: number | null;
  local_cycle_end: number | null;
  local_cycle_count: number;
  display_only_source_cycles?: number[];
  global_cycle_start: number | null;
  global_cycle_end: number | null;
  start_timestamp?: string | null;
  end_timestamp?: string | null;
}

export interface Badge {
  entry_kind?: "cell" | "replicate_group";
  entry_ref_id?: number;
  kind: string;
  detail: string;
  source_id?: number;
  exploratory?: boolean;
  scientific_interpretation?: MprReadPresentation["scientific_interpretation"];
  limitations?: MprReadPresentation["interpretation_warnings"];
  cell_id?: number;
  cell_name?: string;
  /** Spec 123 D2: display x of the last supported charge-balance sample, when shown. */
  stop_x?: number;
  /** The balance is unknown from the Cell's first sample (Spec 123 review 1, F7). */
  unknown_from_start?: boolean;
  file?: string;
  /** Spec 131 B: last known path of a source that can't be found (source_offline only). */
  path?: string;
  added_cell_ids?: number[];
  removed_cell_ids?: number[];
}

export interface CellMetrics {
  n_cycles: number;
  max_discharge_capacity_mah?: number | null;
  mean_discharge_capacity_mah?: number | null;
  first_cycle_ce_pct?: number | null;
  mean_ce_pct?: number | null;
  mean_ee_pct?: number | null;
  mean_ve_pct?: number | null;
  last_cycle?: number;
  retention_last_pct?: number | null;
  discharge_loss_mah_per_cycle?: number | null;
  charge_loss_mah_per_cycle?: number | null;
  discharge_loss_pct_per_cycle?: number | null;
  cycles_to_80_pct?: number | null;
  total_duration_h?: number | null;
  mean_cycle_duration_h?: number | null;
  mean_charge_time_h?: number | null;
  mean_discharge_time_h?: number | null;
  cv_reached_cycles?: number | null;
  cv_reached_pct?: number | null;
  cv_charge_event_count?: number | null;
  mean_cv_charge_time_h?: number | null;
  median_cv_charge_time_h?: number | null;
  mean_cv_charge_capacity_mah?: number | null;
  median_cv_charge_capacity_mah?: number | null;
  mean_cv_charge_fraction_pct?: number | null;
}

export interface EnergyProvenanceEntry {
  basis: "measured" | "calculated" | "mixed" | "unavailable";
  reason: string | null;
  cumulative_basis: "measured" | "calculated" | "mixed" | "unavailable";
  cumulative_reason: string | null;
}
export type EnergyProvenance = Record<"charge" | "discharge", EnergyProvenanceEntry[]>;
export type EnergyQuantityProvenance = Record<string, Pick<EnergyProvenanceEntry, "basis" | "reason">[]>;

export interface CellSeries {
  cell_id: number;
  cell_name: string;
  label: string;
  group_id: number | null;
  group_name: string | null;
  excluded: boolean;
  exclusion_reason: string | null;
  archived: boolean;
  x: number[];
  quantities: Record<string, (number | null)[]>;
  metrics: CellMetrics;
  retention_reference_mah: number | null;
  fec_reference_mah?: number | null;
  energy_provenance?: EnergyProvenance;
  energy_policy?: string;
  active_mass_mg: number | null;
  segments: { file_hash: string; segment: number; cycle_start: number | null; cycle_end: number | null }[];
  source_descriptors?: SourceDescriptor[];
  source_cycle?: (number | null)[];
  source_position?: (number | null)[];
  source_filename?: (string | null)[];
  source_hash?: (string | null)[];
}

export interface AggregateSeries {
  energy_provenance?: EnergyProvenance;
  energy_quantity_provenance?: EnergyQuantityProvenance;
  group_id: number;
  group_name: string;
  x: number[];
  quantities: Record<
    string,
    { mean: (number | null)[]; band_low: (number | null)[]; band_high: (number | null)[]; n: number[] }
  >;
  max_n: number;
  dispersion: string;
  min_n_for_band: number;
}

export interface GroupMetrics {
  group_id: number;
  group_name: string;
  metrics: Record<string, { mean: number; sd: number | null; n: number } | number>;
}

export interface QuantityInfo {
  key: string;
  column: string;
  label: string;
}

export interface ComputeResult {
  computed_at: string;
  type: string;
  parser_version: string;
  calc_version: string;
  current_parser_version: string;
  current_calc_version: string;
  quantities: QuantityInfo[];
  cell_series: CellSeries[];
  aggregates: AggregateSeries[];
  group_metrics: GroupMetrics[];
  badges: Badge[];
  sources: Provenance["sources"];
  /** Server-owned scientific result identity used for artifact persistence. */
  data_signature?: string;
  cache_status?: "hit" | "miss";
}

export interface TimeCapacityTrace {
  shade_values?: Record<string, (number | null)[]>;
  shade_domains?: Record<string, [number, number]>;
  shade_recorded?: string[];
  shade_unknown_before?: Record<string, number[]>;
  charge_balance_mah?: (number | null)[];
  charge_throughput_mah?: (number | null)[];
  estimated_soc_pct?: (number | null)[];
  balance_reference_mah?: number | null;
  balance_start_soc_pct?: number | null;
  cell_id: number;
  cell_name: string;
  label: string;
  group_id: number | null;
  group_name: string | null;
  excluded: boolean;
  active_mass_mg: number | null;
  nominal_capacity_mah: number | null;
  electrode_area_cm2: number | null;
  cycle: (number | null)[];
  /** True for raw curve rows without a completed charge/discharge cycle. */
  display_only_cycle?: boolean[];
  /** Canonical plotted x coordinates calculated before display sampling. */
  display_x?: (number | null)[];
  /** Row indexes after an explicitly clipped-out x interval; ordinary decimation remains connected. */
  display_break_before?: number[];
  /** Explicit false proves this response retained every row in its selected viewport. */
  display_sampled?: boolean;
  /** Exact cycle x extents before display sampling, for safe viewport selection. */
  display_cycle_spans?: Record<string, [number, number]>;
  time_s: (number | null)[];
  capacity_mah: (number | null)[];
  capacity_mah_g: (number | null)[];
  capacity_mah_cm2?: (number | null)[];
  voltage_v: (number | null)[];
  /**
   * Row-aligned voltage arrays for the selected voltage quantities. The
   * legacy `voltage_v` array remains the first selected channel so older
   * consumers and derivative/export paths continue to work unchanged.
   */
  voltage_v_by_channel?: Partial<
    Record<
      "voltage" | "working_potential" | "counter_potential",
      (number | null)[]
    >
  >;
  current_ma: (number | null)[];
  /**
   * Display-only BioLogic CV current (Spec 131 Part A): the interval average
   * 3600 × ΔQ/Δt inside a constant-voltage hold with no recorded current.
   * Row-aligned with `current_ma`, never merged into it, absent for sources
   * that have none.
   */
  derived_cv_current_ma?: (number | null)[];
  phase: string[];
  status: (string | null)[];
  derivative_x: (number | null)[];
  derivative_y: (number | null)[];
  segments?: { file_hash: string; segment: number; cycle_start: number | null; cycle_end: number | null; display_only_source_cycles?: number[] }[];
  source_descriptors?: SourceDescriptor[];
  source_cycle?: (number | null)[];
  /** Compact ordinary Time/Capacity provenance table (Spec 050.15). */
  sources?: { position: number; filename: string; hash: string }[];
  /** Zero-based row-aligned indexes into `sources`; null means unresolved. */
  source_index?: (number | null)[];
  source_position?: (number | null)[];
  source_filename?: (string | null)[];
  source_hash?: (string | null)[];
  source_boundary_indices?: number[];
}

export interface TimeCapacityBackendProfile {
  profile_version: 1;
  request_id: string;
  result_cache: "hit" | "miss" | "unknown";
  raw_access: "indexed" | "legacy" | "mixed" | "not_applicable" | "unknown";
  backend_total_ms?: number;
  backend_compute_ms?: number;
  backend_serialize_ms?: number;
  response_bytes?: number;
  backend_stages_ms?: Record<string, number>;
  transform_stages?: Record<
    string,
    {
      elapsed_ms: number;
      input_rows: number;
      output_rows: number;
      cells: number;
      consumed_by: string[];
    }
  >;
  derivative_profile?: {
    cells: number;
    input_rows: number;
    segments_processed: number;
    eligible_segments: number;
    finite_input_rows: number;
    output_finite_rows: number;
    output_segments: number;
    phase_rows: Record<string, number>;
    stages_ms: Record<string, number>;
  };
  execution?: {
    mode: "serial" | "process";
    workers: number;
    reason: string;
    logical_cpus?: number | null;
    total_memory_bytes?: number | null;
    available_memory_bytes?: number | null;
    selected_rows?: number;
    ipc_input_bytes?: number;
    ipc_output_bytes?: number;
    effective_cores?: number;
    merge_ms?: number;
    parent_rss_before_bytes?: number | null;
    parent_rss_after_bytes?: number | null;
    worker_rss_before_bytes?: (number | null)[];
    worker_rss_after_bytes?: (number | null)[];
    worker_rss_samples?: {
      pid: number;
      rss_before_bytes?: number | null;
      rss_after_bytes?: number | null;
    }[];
    total_backend_rss_after_bytes?: number | null;
  };
  row_groups_read?: number | "full";
  row_groups_total?: number | "full";
  raw_rows_materialized?: number;
  selected_rows_before_transforms?: number;
  returned_points?: number;
  /** Unique resolved Cell/unit count; distinct from Plotly trace count. */
  resolved_cell_count?: number;
}

export interface TimeCapacityResult {
  paired_cycle_max?: number;
  /** Spec 122: the window the server chose for a default-window request, when it is final. */
  resolved_window?: { start: number; end: number };
  computed_at: string;
  type: string;
  parser_version: string;
  calc_version: string;
  current_parser_version: string;
  current_calc_version: string;
  settings: NonNullable<AnalysisSpec["computation"]["time_capacity"]>;
  cell_traces: TimeCapacityTrace[];
  badges: Badge[];
  /** Server-owned identity of the exact request/rendering result. */
  data_signature?: string;
  /** Stable source/capability identity shared by standard and full renders. */
  source_data_signature?: string;
  cache_status?: "hit" | "miss";
  /**
   * Data-driven per-selection availability for each voltage quantity (Spec
   * 040.4) — never fabricated, and never a static per-source-format
   * declaration. Absent on a stale pre-040.4 cached payload; treat as "no
   * electrode-potential data available" (equivalent to every key being
   * unavailable except "voltage") when missing.
   */
  voltage_channels?: Record<
    "voltage" | "working_potential" | "counter_potential",
    { available: boolean; label: string; role: string; reference_electrode?: string | null }
  >;
  rendering?: {
    viewport_width: number;
    configured_max_points_per_cell: number;
    max_points_per_cell: number;
    total_points: number;
    precision: "standard" | "full";
    compact: boolean;
  };
  /** Present only when the local, opt-in Time/Capacity profiler is enabled. */
  profiling?: TimeCapacityBackendProfile;
}

export interface TimeCapacityRefinementResult extends TimeCapacityResult {
  request_generation: string;
  overview_data_signature: string;
}

export interface ScanJob {
  id: number;
  kind: string;
  root: string;
  status: "running" | "completed" | "failed";
  found: number;
  done: number;
  new: number;
  relinked: number;
  changed: number;
  errors: string[];
  started_at: string;
}

export interface ActivityEvent {
  id: number;
  category: string;
  action: string;
  message: string;
  severity: "info" | "warning" | "error" | string;
  entity_type: string | null;
  entity_id: number | null;
  details: Record<string, unknown>;
  started_at: string;
  finished_at: string;
  created_at: string;
}

export interface AnalysisUpdateNotice {
  id: number;
  message: string;
  created_at: string;
  finished_at: string;
  cell_count: number;
  analyses: {
    id: number;
    title: string;
    cell_ids: number[];
    cells: { id: number; name: string }[];
    added_cycles: number | null;
    status: "ready" | "refreshing" | "paused" | "preparing_data" | "needs_attention" | "on_demand" | "removed" | "changed_since_update";
  }[];
}

export interface BackgroundJobItem {
  id: string;
  label: string;
  status: "queued" | "processing" | "ready" | "changed" | "offline" | "failed" | string;
  detail: string | null;
  error: string | null;
}

export interface BackgroundJob {
  id: number;
  kind: "capacity_summary" | "source_check" | "import_cache" | "import_register" | string;
  title: string;
  description: string;
  status: "running" | "paused" | "completed" | "failed" | "cancelled";
  registration_committed?: boolean;
  created_cell_ids?: number[];
  cache_handoff_complete?: boolean;
  cache_job_id?: number | null;
  total: number;
  completed: number;
  counters: Record<string, number>;
  items: BackgroundJobItem[];
  error: string | null;
  error_code?: string | null;
  error_details?: Record<string, unknown> | null;
  started_at: string;
  completed_at: string | null;
  resource_mode?: "foreground" | "background";
  workers?: number;
  transition_pending?: boolean;
  token?: string | null;
  stage?: "scan" | "inspect" | "register" | string;
  phase?: "sampling" | "starting_workers" | "reading" | "finalizing" | "completed" | "screening" | string;
  phase_current?: number;
  phase_total?: number;
  phase_detail?: string | null;
  progress_percent?: number;
  strategy?: "serial" | "multiprocessing" | string;
  sample_duration_seconds?: number;
  estimated_total_seconds?: number;
  estimate_scope?: "total" | "remaining" | string;
  worker_count?: number;
  current_item_id?: string | null;
  current_item_label?: string | null;
  total_bytes?: number;
  completed_bytes?: number;
  discovered_files?: number;
}

export interface AppSession {
  id: number;
  startup_mode: "manual" | "startup" | "development" | string;
  status: "running" | "closed" | "interrupted" | string;
  app_version: string | null;
  backend_pid: number | null;
  exit_reason: string | null;
  started_at: string;
  finished_at: string | null;
}

export interface DiagnosticsHealth {
  sampled_at: string;
  backend: { status: string; pid: number; database_ok: boolean };
  database: DatabaseStatus | null;
  storage: {
    data_path: string;
    log_path: string;
    database_bytes: number;
    cache_bytes: number;
    free_bytes: number;
    total_bytes: number;
    data_writable: boolean;
    cache_writable: boolean;
    logs_writable: boolean;
  };
  jobs: { running: number; failed: number };
  session: AppSession | null;
}

export interface DiagnosticsResources {
  sampled_at: string;
  process_count: number;
  cpu_percent: number;
  memory_bytes: number;
  read_bytes: number;
  written_bytes: number;
  uptime_seconds: number;
  processes: {
    pid: number;
    name: string;
    memory_bytes: number;
    read_bytes: number;
    written_bytes: number;
  }[];
}

export interface DiagnosticsLogs {
  backend: string[];
  crash: string[];
}

export interface Meta {
  app_version: string;
  database_schema_revision: string | null;
  supported_database_schema_revision: string;
  parser_version: string;
  calc_version: string;
  quantities: { value: string; label: string }[];
  source_extensions: string[];
}

export interface ImportPreview extends MprReadPresentation {
  recorded_masses?: RecordedMass[];
  maccor_scap?: number | null;
  maccor_mass_from_scap?: boolean;
  first_measurement?: string | null;
  last_measurement?: string | null;
  instrument_serial?: string | null;
  staged_name: string;
  source_path: string | null;
  filename: string;
  size: number;
  ext: string;
  hash: string;
  barcode: string | null;
  remarks: string | null;
  device_info: string | null;
  channel: string | null;
  start_time: string | null;
  active_mass_mg: number | null;
  nominal_capacity_mah: number | null;
  nda_version: string | null;
  source_format: string | null;
  technique: string | null;
  software_version: string | null;
  reference_electrode: string | null;
  parser_version: string | null;
  canonical_cycling: boolean;
  metadata_only: boolean;
  capability_warning: string | null;
  metadata: Record<string, string>;
  raw_metadata: Record<string, string>;
  metadata_error: string | null;
  voltage_capabilities: {
    capabilities?: Record<string, boolean>;
    voltage_roles?: Record<string, string>;
    reference_electrode?: string;
    voltage_v_origin?: string;
    voltage_v_derived?: boolean;
  };
  protocol_capabilities: Record<string, boolean>;
  protocol_warnings: string[];
  import_match: {
    kind: "exact_duplicate" | "possible_update";
    matched_on: string[];
    source_file_id: number;
    filename: string;
    path: string;
    hash: string;
    cell_id: number | null;
    cell_name: string | null;
    test_id: number | null;
    test_name: string | null;
    registered: boolean;
    location_status: string;
    parse_status: string;
  } | null;
  capacity_preview: {
    x: number[];
    y: number[];
    quantity: string;
    label: string;
  } | null;
  preview_error: string | null;
  /**
   * Opaque identity proof echoed back at registration. The backend no longer
   * sends the parsed file header here — it keeps that server-side under this
   * same fingerprint — so this object stays small enough to carry for a
   * thousand staged files.
   */
  inspection: {
    hash: string;
    size: number;
    mtime_ns: number | string;
    read_mode?: MprReadMode;
  };
}

export interface ImportInspectResult {
  files: ImportPreview[];
  failures: {
    path: string;
    filename: string;
    error: string;
    /** "online_only": not read, because reading would download it (Spec 131 E). */
    source_error_kind?: "unsupported" | "invalid" | "online_only";
    /** Size in bytes of a refused online-only file (review round 2, L3). */
    size?: number | null;
  }[];
}

export interface ImportFolderFile {
  path: string | null;
  relative_path: string;
  filename: string;
  size: number;
  /** Spec 129 I: a cloud-only placeholder; reading it downloads the file. */
  online_only?: boolean;
  /** Spec 129.1 B: found by the Review panel; its contents are checked at Continue. */
  needs_check?: boolean;
  selection_root: {
    kind: "folder" | "file";
    path: string;
    label: string;
  };
}

export interface ImportSkippedFile {
  path: string;
  relative_path: string;
  filename: string;
  reason: "registered" | "unsupported";
  detail?: string | null;
}

export interface ImportSkippedSummary {
  registered: number;
  unsupported: number;
  items: ImportSkippedFile[];
}

export interface ImportFolderSelectionResult {
  root_path: string | null;
  root_name: string | null;
  files: ImportFolderFile[];
  skipped?: ImportSkippedSummary;
}

export interface ImportBrowseEntry extends MprReadPresentation {
  path: string;
  name: string;
  kind: "folder" | "file";
  size: number | null;
  modified_at: string | null;
  /** Spec 129 I: a OneDrive/SharePoint placeholder whose bytes are not on this computer. */
  online_only?: boolean;
}

export interface ImportBrowseResult {
  current_path: string;
  parent_path: string | null;
  roots: { path: string; name: string }[];
  quick_access: ImportQuickAccessItem[];
  entries: ImportBrowseEntry[];
  /** Spec 129 D: the remembered folder did not answer; the default opened instead. */
  unreachable_path?: string;
  unreachable_reason?: "timeout" | "missing" | "not_a_folder" | "unreachable" | null;
}

export interface ImportQuickAccessItem {
  path: string;
  label: string;
  section: "quick" | "pinned" | "recent";
  pinned: boolean;
  available: boolean;
}

export interface ImportNavigationResult {
  items: ImportQuickAccessItem[];
  roots: { path: string; name: string }[];
  default_path?: string | null;
}

export interface ImportPreviewResult {
  capacity_preview: ImportPreview["capacity_preview"];
  preview_error: string | null;
  verified_hash?: string | null;
}

export interface ImportPreviewRequest {
  read_mode?: MprReadMode;
  staged_name: string;
  source_path?: string | null;
  expected_hash: string;
  expected_size: number;
  expected_mtime_ns: number | string | null;
}

export interface ImportRawDataResult {
  columns: string[];
  rows: Record<string, string | number | boolean | null>[];
  total_rows: number;
  offset: number;
  limit: number;
}

export type ContinuationInspectionStatus = "ready" | "pending" | "error";
export type ContinuationSourceKind = "existing" | "staged";
export type ContinuationFindingSeverity =
  | "info"
  | "warning"
  | "confirmation"
  | "blocking";

export interface ContinuationInspectSourceRequest {
  read_mode?: MprReadMode;
  staged_name: string;
  source_path?: string | null;
  inspection?: ImportPreview["inspection"] | null;
  allow_metadata_only?: boolean;
}

export interface ContinuationInspectRequest {
  sources: ContinuationInspectSourceRequest[];
  existing_test_id?: number | null;
  existing_cell_id?: number | null;
  proposed_order?: string[] | null;
}

export interface ContinuationPreviewRequest {
  discharge_first?: boolean;
  sources: ContinuationInspectSourceRequest[];
  proposed_order: string[];
  quantity?: "voltage" | "discharge_capacity_mah" | "charge_capacity_mah" | "capacity_bundle" | null;
  interpretation?: "source_chain" | "stitched";
  voltage_x_axis?: "time" | "capacity";
  cycle_start?: number;
  cycle_end?: number;
}

export interface ContinuationPreviewSegment {
  source_key: string;
  filename: string;
  x: number[];
  y: number[];
  current_ma?: (number | null)[];
  display_break_before?: number[];
  charge_capacity_x?: number[];
  charge_capacity_y?: number[];
  discharge_capacity_x?: number[];
  discharge_capacity_y?: number[];
  display_x_start?: number | null;
  display_x_end?: number | null;
  coulombic_efficiency_x?: number[];
  coulombic_efficiency_pct?: number[];
  global_cycle_start: number | null;
  global_cycle_end: number | null;
  source_cycle_start: number | null;
  source_cycle_end: number | null;
  source_cycle_count: number;
}

export interface ContinuationPreviewResult {
  /** Every cycle point is present in the unrestricted capacity bundle. */
  cycle_points_complete?: boolean;
  quantity: string;
  label: string;
  x_label?: string;
  interpretation?: "source_chain" | "stitched";
  cycle_count?: number | null;
  cycle_note?: string;
  detected_order?: "charge_discharge" | "discharge_charge";
  segments: ContinuationPreviewSegment[];
}

export interface ImportSourceListRequest {
  file_paths: string[];
  folder_paths: string[];
  job_token?: string;
}

export interface ImportPathInspectRequest {
  read_mode?: MprReadMode;
  paths: string[];
  job_token?: string;
  /** Keep network inspection copies for the import that follows (Spec 128.2 P4). */
  keep_copies?: boolean;
}

export interface ContinuationInspectSource extends MprReadPresentation {
  first_measurement?: string | null;
  last_measurement?: string | null;
  key: string;
  kind: ContinuationSourceKind;
  source_file_id: number | null;
  filename: string;
  source_path?: string | null;
  hash: string | null;
  start_time: string | null;
  end_time: string | null;
  local_cycle_start: number | null;
  local_cycle_end: number | null;
  local_cycle_count: number | null;
  protocol_signature: string | null;
  device_info: string | null;
  channel: string | null;
  nominal_capacity_mah: number | null;
  active_mass_mg: number | null;
  inspection_status: ContinuationInspectionStatus;
  inspection_error?: string | null;
  source_error_kind?: "unsupported" | "invalid" | null;
  cache_build_status?: "ready" | "started" | "building" | "failed" | "unavailable";
  location_status?: "online" | "offline" | "changed" | "changing" | null;
  parse_status?: "unparsed" | "parsing" | "parsed" | "metadata_only" | "error" | null;
  row_count?: number | null;
  canonical_cycling: boolean;
  metadata_only: boolean;
  capability_warning?: string | null;
  parser_warnings?: {
    code: string;
    severity?: "info" | "warning";
    scope: string;
    count: number;
    message: string;
    examples?: Record<string, number | string | boolean | null>[];
  }[];
}

export interface ContinuationFinding {
  id: string;
  code: string;
  severity: ContinuationFindingSeverity;
  source_keys: string[];
  title: string;
  message: string;
  details: Record<string, unknown>;
}

export interface ContinuationInspectResult {
  sources: ContinuationInspectSource[];
  suggested_order: string[];
  suggested_order_basis: "recorded_timestamps" | "header_start_times" | "selection_order";
  findings: ContinuationFinding[];
  inspection_complete: boolean;
  can_submit: boolean;
}

export function inspectContinuationSources(body: ContinuationInspectRequest) {
  return post<ContinuationInspectResult>("/api/imports/continuations/inspect", body);
}

export function previewContinuationSources(
  body: ContinuationPreviewRequest,
  options?: Pick<RequestInit, "signal">,
) {
  return post<ContinuationPreviewResult>("/api/imports/continuations/preview", body, options);
}

export function previewQuickNdaxVoltage(
  body: {
    source_path: string;
    voltage_x_axis: "time" | "capacity";
    cycle_start?: number;
    cycle_end?: number;
  },
  options?: Pick<RequestInit, "signal">,
) {
  return post<{ preview: ContinuationPreviewResult | null }>(
    "/api/imports/quick-voltage-preview", body, options,
  );
}

export function previewQuickNewareExcel(
  body: {
    source_path: string;
    quantity: "voltage" | "capacity_bundle";
    voltage_x_axis?: "time" | "capacity";
    cycle_start?: number;
    cycle_end?: number;
  },
  options?: Pick<RequestInit, "signal">,
) {
  return post<{ preview: ContinuationPreviewResult | null }>(
    "/api/imports/quick-excel-preview", body, options,
  );
}

export interface ImportSourceDraft {
  read_mode?: MprReadMode;
  staged_name: string;
  source_path?: string | null;
  filename: string;
  inspection?: ImportPreview["inspection"] | null;
  allow_metadata_only?: boolean;
}

export interface ImportFolderWatchDraft {
  enabled: boolean;
  folder_path: string;
  pattern_kind: "glob" | "regex";
  pattern: string;
  extensions: string[];
  source_formats: string[];
  ordering_rule: "timestamp_filename_hash" | "filename";
}

export interface ImportCellDraft {
  read_mode?: MprReadMode;
  staged_name?: string | null;
  source_path?: string | null;
  filename?: string | null;
  inspection?: ImportPreview["inspection"] | null;
  allow_metadata_only?: boolean;
  sources?: ImportSourceDraft[];
  cell_name: string;
  description?: string | null;
  metadata?: Record<string, string>;
  active_mass_mg_override?: number | null;
  nominal_capacity_mah_override?: number | null;
  electrode_area_cm2_override?: number | null;
  active_material_preset_id?: string | null;
  active_material_name?: string | null;
  active_material_specific_capacity_mah_g?: number | null;
  electrode_area_preset_id?: string | null;
  electrode_area_preset_name?: string | null;
  folder_watch?: ImportFolderWatchDraft | null;
}

export interface ImportCellsRequest {
  cells: ImportCellDraft[];
  job_token?: string;
  folder_id?: number | null;
  folder_ids?: number[];
  replicate_group_name?: string | null;
  replicate_group_description?: string | null;
}

export interface TestSourceSummary {
  file_id: number;
  position: number;
  filename: string;
  hash_prefix: string | null;
}

export interface SourceLifecycleMutationResult {
  cell: { id: number; name: string };
  sources: TestSourceSummary[];
  test?: { id: number; name: string; sources: TestSourceSummary[] };
  tracked_source_id: number | null;
  invalidated_analysis_ids: number[];
  queued_warmup_plots: number;
  cache_jobs: Record<string, unknown>;
  detached_source_id?: number;
}

export interface AttachContinuationsRequest {
  sources: ContinuationInspectSourceRequest[];
}

export interface ReorderSourcesRequest {
  file_ids: number[];
}

export interface DetachSourceRequest {
  confirm?: boolean;
  confirmation_token?: string | null;
}

export interface CellFolderWatchCandidate {
  id: number;
  path: string;
  filename: string;
  hash: string | null;
  first_seen_at: string | null;
  last_seen_at: string | null;
  stability_state: string;
  status: string;
  message: string | null;
  attempt_count: number;
}

export interface CellFolderWatch {
  id: number;
  cell_id: number;
  folder_path: string;
  enabled: boolean;
  pattern_kind: "glob" | "regex";
  pattern: string;
  extensions: string[];
  source_formats: string[];
  ordering_rule: "timestamp_filename_hash" | "filename";
  status: "active" | "paused" | "disabled";
  status_message: string | null;
  last_scan_at: string | null;
  last_status: string | null;
  last_error: string | null;
  folder_last_seen_at: string | null;
  consecutive_failures: number;
  candidates: CellFolderWatchCandidate[];
}

export interface CellFolderWatchResponse {
  watch: CellFolderWatch | null;
  global_monitor_enabled: boolean;
  automation_paused: boolean;
}

export interface FolderWatchPreviewResponse {
  files: Array<{ path: string; filename: string; relative_path: string }>;
  truncated: boolean;
  error: string | null;
}

export interface SourceChangeImpactAnalysis {
  id: number;
  title: string;
  plot_count: number;
  plots: Array<{ id: string; name: string; tab: string }>;
}

export interface SourceChangeImpactPreview {
  cell_id: number;
  cell_name: string;
  test_id?: number;
  test_name?: string;
  operation: "attach" | "reorder" | "detach";
  current_file_ids: number[];
  proposed_file_ids: number[];
  staged_filenames: string[];
  old_tracked_source_id: number | null;
  new_tracked_source_id: number | null;
  new_tracked_staged_name: string | null;
  new_tracked_filename: string | null;
  tracked_tail_changes: boolean;
  global_cycle_numbering_changes: boolean;
  destructive: boolean;
  reversible_by_reordering: boolean;
  analysis_count: number;
  saved_plot_count: number;
  analyses: SourceChangeImpactAnalysis[];
  confirmation_token: string;
  inspection: ContinuationInspectResult;
}

export interface SourceChangeImpactRequest {
  operation: "attach" | "reorder" | "detach";
  sources?: ContinuationInspectSourceRequest[];
  file_ids?: number[];
  detach_file_id?: number | null;
}

export function previewTestSourceChange(testId: number, body: SourceChangeImpactRequest) {
  return post<SourceChangeImpactPreview>(`/api/tests/${testId}/source-change/impact`, body);
}

export function attachContinuations(testId: number, body: AttachContinuationsRequest) {
  return post<SourceLifecycleMutationResult>(`/api/tests/${testId}/continuations`, body);
}

export function reorderTestSources(testId: number, body: ReorderSourcesRequest) {
  return post<SourceLifecycleMutationResult>(`/api/tests/${testId}/reorder`, body);
}

export function detachTestSource(testId: number, fileId: number, body?: DetachSourceRequest) {
  return post<SourceLifecycleMutationResult>(
    `/api/tests/${testId}/detach/${fileId}`,
    body ?? {},
  );
}

export function inspectCellContinuationSources(
  cellId: number,
  body: Omit<ContinuationInspectRequest, "existing_test_id" | "existing_cell_id">,
) {
  return post<ContinuationInspectResult>(`/api/cells/${cellId}/continuations/inspect`, body);
}

export function previewCellSourceChange(cellId: number, body: SourceChangeImpactRequest) {
  return post<SourceChangeImpactPreview>(`/api/cells/${cellId}/source-change/impact`, body);
}

export function attachCellContinuations(cellId: number, body: AttachContinuationsRequest) {
  return post<SourceLifecycleMutationResult>(`/api/cells/${cellId}/continuations`, body);
}

export function reorderCellSources(cellId: number, body: ReorderSourcesRequest) {
  return post<SourceLifecycleMutationResult>(`/api/cells/${cellId}/reorder`, body);
}

export interface CellMergeUse {
  kind: string;
  id?: number;
  name?: string;
  detail?: string;
  via?: string;
}

export interface CellMergePreview {
  cell: { id: number; name: string };
  other: { id: number; name: string };
  findings: ContinuationFinding[];
  blocking_findings: ContinuationFinding[];
  confirmation_findings: ContinuationFinding[];
  inspection_complete: boolean;
  suggested_order: string[];
  moves_sources: { source_file_id: number; filename: string }[];
  last_measurement_of_cell: string | null;
  first_measurement_of_other: string | null;
  /** Set when the merged cell would become active because the other cell is. */
  status_change?: string | null;
  /** Summary entries of the other cell that differ from this cell's and are not kept (information only). */
  entries_not_kept?: { key: string; value: string; kept_value: string | null }[];
  /** What the merge does with the other cell's notes (Spec 126.17 Amendment 1); never a blocker. */
  notes?: { kind: "none" | "remarks" | "appended"; message: string | null; preview: string | null };
  uses: CellMergeUse[];
  /** Folders holding a plain reference to the other cell; removed with it and not a blocker. */
  removed_from_folders?: { id: number; name: string }[];
  reasons: string[];
  can_merge: boolean;
}

export interface CellMergeResult {
  cell: { id: number; name: string };
  removed_cell: { id: number; name: string };
  moved_source_ids: number[];
  removed_from_folders?: { id: number; name: string }[];
  sources: { file_id: number; filename: string }[];
  /** Set when the merge was committed but refreshing the dependent analyses did not finish. */
  note?: string;
}

/** Spec 126.17: the continuation check and the list of what uses the other cell. Changes nothing. */
export function previewCellMerge(cellId: number, otherId: number) {
  return get<CellMergePreview>(`/api/cells/${cellId}/merge-from/${otherId}/preview`);
}

/** Moves the other cell's sources to the end of this cell's chain and removes the empty other cell. */
export function mergeCellFrom(cellId: number, otherId: number, acceptFindings: string[], confirmedFindingIds: string[]) {
  return post<CellMergeResult>(`/api/cells/${cellId}/merge-from/${otherId}`, {
    accept_findings: acceptFindings,
    confirmed_finding_ids: confirmedFindingIds,
  });
}

export function detachCellSource(cellId: number, fileId: number, body?: DetachSourceRequest) {
  return post<SourceLifecycleMutationResult>(
    `/api/cells/${cellId}/detach/${fileId}`,
    body ?? {},
  );
}

export function getCellFolderWatch(cellId: number) {
  return get<CellFolderWatchResponse>(`/api/cells/${cellId}/folder-watch`);
}

export function previewFolderWatch(body: ImportFolderWatchDraft) {
  return post<FolderWatchPreviewResponse>("/api/imports/folder-watch-preview", body);
}

export function updateCellFolderWatch(cellId: number, body: ImportFolderWatchDraft) {
  return put<CellFolderWatchResponse>(`/api/cells/${cellId}/folder-watch`, body);
}

export function deleteCellFolderWatch(cellId: number) {
  return del<CellFolderWatchResponse>(`/api/cells/${cellId}/folder-watch`);
}

export function retryCellFolderWatchCandidate(cellId: number, candidateId: number) {
  return post<CellFolderWatchResponse>(
    `/api/cells/${cellId}/folder-watch/candidates/${candidateId}/retry`,
    {},
  );
}

/** Spec 131 E: Settings → File search → Download without asking, kept on the server. */
export interface OnlineOnlyFileSettings {
  auto_download: boolean;
}

export const getOnlineOnlyFileSettings = () => get<OnlineOnlyFileSettings>("/api/settings/online-only-files");
export const updateOnlineOnlyFileSettings = (body: OnlineOnlyFileSettings) =>
  put<OnlineOnlyFileSettings>("/api/settings/online-only-files", body);

export function ignoreCellFolderWatchCandidate(cellId: number, candidateId: number) {
  return del<CellFolderWatchResponse>(
    `/api/cells/${cellId}/folder-watch/candidates/${candidateId}`,
  );
}
