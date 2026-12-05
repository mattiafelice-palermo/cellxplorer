/**
 * The editor's write guard (Spec 126.11, D12). Pure policy, no React and no network of its own.
 *
 * Every save of an analysis names the `modified_at` the editor last saw (`expected_modified_at`);
 * the backend refuses it with 409 `analysis_changed` when something else wrote the analysis since,
 * for example an AI assistant adding plots. The guard then asks the server for the analysis and:
 *
 * - if its spec is the one this editor last loaded or saved, only bookkeeping moved (filing,
 *   a provenance refresh): the save is repeated once with the new time, so the user's edit is kept;
 * - otherwise the analysis really changed elsewhere: the save is not retried, the guard reports
 *   `reloaded` with the server's analysis, and the editor reloads it and tells the user. Saves
 *   queued behind it are dropped (`superseded`), because they were made from the old content.
 *
 * Saves are serialized so each one carries the time returned by the one before it.
 */

export const ANALYSIS_CHANGED_NOTICE = {
  title: "This analysis was changed elsewhere and has been reloaded",
  message: "Your latest edit was not saved. Reapply it if you still need it.",
} as const;

export interface PersistedAnalysis {
  modified_at: string;
  spec: unknown;
}

export type GuardOutcome<T extends PersistedAnalysis> =
  | { kind: "saved"; saved: T }
  | { kind: "reloaded"; current: T }
  | { kind: "superseded" };

export interface GuardedSave<T extends PersistedAnalysis> {
  /** Writes the analysis; `expectedModifiedAt` is null when the editor has no baseline yet. */
  send: (expectedModifiedAt: string | null) => Promise<T>;
  /** Reads the analysis as the server has it now. */
  fetchCurrent: () => Promise<T>;
}

/** Thrown to the editor's callers when a save did not happen because the analysis was reloaded. */
export class AnalysisReloadedError extends Error {
  constructor() {
    super(ANALYSIS_CHANGED_NOTICE.title);
    this.name = "AnalysisReloadedError";
  }
}

/** A refused write, from the `ApiError` shape (`status`, and the response body as `detail`). */
export function isAnalysisChangedError(error: unknown): boolean {
  if (!error || typeof error !== "object") return false;
  const { status, detail } = error as { status?: unknown; detail?: unknown };
  if (status !== 409 || !detail || typeof detail !== "object") return false;
  const inner = (detail as { detail?: unknown }).detail;
  return Boolean(inner && typeof inner === "object" && (inner as { code?: unknown }).code === "analysis_changed");
}

/** JSON with sorted keys, so two specs compare equal whatever order their keys arrived in. */
export function canonicalJson(value: unknown): string {
  if (Array.isArray(value)) return `[${value.map(canonicalJson).join(",")}]`;
  if (value && typeof value === "object") {
    const record = value as Record<string, unknown>;
    return `{${Object.keys(record)
      .sort()
      .filter((key) => record[key] !== undefined)
      .map((key) => `${JSON.stringify(key)}:${canonicalJson(record[key])}`)
      .join(",")}}`;
  }
  return JSON.stringify(value) ?? "null";
}

export type ExternalChangeDecision = "none" | "baseline" | "reload";

/**
 * What an open editor does when the refetched analysis carries another `modified_at` than the one it
 * knows (R3-F7, for example an AI assistant added plots while the editor sat open).
 *
 * - `none`: nothing moved, or something did but the editor is mid-edit: its next save is refused and
 *   the guard's refusal path decides.
 * - `baseline`: only bookkeeping moved (filing, provenance): take the new time, keep the view.
 * - `reload`: the content changed and the editor is clean: adopt the server's analysis quietly.
 */
/**
 * Whether ISO instant `a` is later than `b`. The backend stores naive UTC (no offset) and a save's
 * response carries an offset, so a time without one is read as UTC. Unparseable: not newer.
 */
export function isNewerInstant(a: string, b: string): boolean {
  const parse = (value: string) => Date.parse(/(Z|[+-]\d{2}:?\d{2})$/.test(value) ? value : `${value}Z`);
  const left = parse(a);
  const right = parse(b);
  return Number.isFinite(left) && Number.isFinite(right) && left > right;
}

export function externalChangeDecision(input: {
  knownModifiedAt: string | null;
  syncedSpecJson: string | null;
  current: PersistedAnalysis;
  clean: boolean;
}): ExternalChangeDecision {
  const { knownModifiedAt, syncedSpecJson, current, clean } = input;
  if (knownModifiedAt === null || syncedSpecJson === null) return "none";
  if (current.modified_at === knownModifiedAt) return "none";
  // Only a newer version is news: a refetch that started before this editor's own save or Recompute
  // can arrive afterwards with the older analysis, which must never replace the newer baseline.
  if (!isNewerInstant(current.modified_at, knownModifiedAt)) return "none";
  if (canonicalJson(current.spec) === syncedSpecJson) return "baseline";
  return clean ? "reload" : "none";
}

export class AnalysisPersistGuard {
  private known: string | null = null;
  private syncedSpec: string | null = null;
  private generation = 0;
  private pending = 0;
  private tail: Promise<unknown> = Promise.resolve();

  /** True while a save or resync is queued or running. */
  get busy(): boolean {
    return this.pending > 0;
  }

  /** Decide what to do with a refetched analysis; `baseline` is applied here. */
  observe(current: PersistedAnalysis, clean: boolean): ExternalChangeDecision {
    const decision = externalChangeDecision({
      knownModifiedAt: this.known,
      syncedSpecJson: this.syncedSpec,
      current,
      clean: clean && !this.busy,
    });
    if (decision !== "none") this.adopt(current);
    return decision;
  }

  /** The analysis as the editor now holds it: just loaded, just saved, or just reloaded. */
  adopt(analysis: PersistedAnalysis): void {
    this.known = analysis.modified_at;
    this.syncedSpec = canonicalJson(analysis.spec);
  }

  get expectedModifiedAt(): string | null {
    return this.known;
  }

  /**
   * Take the server's analysis as the baseline after this editor itself wrote it by another route
   * (the Recompute button saves the spec through the compute route). Queued behind any save, so a
   * write in flight finishes first; a later save then carries the new time instead of being refused.
   */
  resync(fetchCurrent: () => Promise<PersistedAnalysis>): Promise<void> {
    this.pending += 1;
    const turn = this.tail.then(async () => this.adopt(await fetchCurrent()));
    this.tail = turn.finally(() => {
      this.pending -= 1;
    }).then(
      () => undefined,
      () => undefined,
    );
    return turn;
  }

  run<T extends PersistedAnalysis>(save: GuardedSave<T>): Promise<GuardOutcome<T>> {
    const generation = this.generation;
    this.pending += 1;
    const turn = this.tail.then(() => this.execute(save, generation));
    this.tail = turn.finally(() => {
      this.pending -= 1;
    }).then(
      () => undefined,
      () => undefined,
    );
    return turn;
  }

  private async execute<T extends PersistedAnalysis>(
    save: GuardedSave<T>,
    generation: number,
  ): Promise<GuardOutcome<T>> {
    if (generation !== this.generation) return { kind: "superseded" };
    try {
      return await this.write(save);
    } catch (error) {
      if (!isAnalysisChangedError(error)) throw error;
    }
    const current = await save.fetchCurrent();
    if (this.syncedSpec !== null && canonicalJson(current.spec) === this.syncedSpec) {
      // Only bookkeeping moved; the content is still the one this editor started from.
      this.known = current.modified_at;
      try {
        return await this.write(save);
      } catch (error) {
        if (!isAnalysisChangedError(error)) throw error;
        return this.reload(await save.fetchCurrent());
      }
    }
    return this.reload(current);
  }

  private async write<T extends PersistedAnalysis>(save: GuardedSave<T>): Promise<GuardOutcome<T>> {
    const saved = await save.send(this.known);
    this.adopt(saved);
    return { kind: "saved", saved };
  }

  private reload<T extends PersistedAnalysis>(current: T): GuardOutcome<T> {
    this.adopt(current);
    this.generation += 1;
    return { kind: "reloaded", current };
  }
}

const guards = new Map<number, AnalysisPersistGuard>();

/** One guard per analysis, kept as long as the editor's workspace state is. */
export function persistGuardFor(analysisId: number): AnalysisPersistGuard {
  let guard = guards.get(analysisId);
  if (!guard) {
    guard = new AnalysisPersistGuard();
    guards.set(analysisId, guard);
  }
  return guard;
}
