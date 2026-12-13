import type { BackgroundJob } from "./api";

type Job = Pick<BackgroundJob, "id" | "started_at" | "status">;
type StorageLike = Pick<Storage, "getItem" | "setItem">;
const limit = 100;
const key = (library: string) => `cellxplorer-seen-failures:${library}`;

// Numeric high-water marks can't identify a job across restarts or out-of-order
// completions. Leave the old key alone and show retained failures once.
export function readSeenFailures(library: string | null, storage?: StorageLike): string[] {
  if (!library) return [];
  try {
    const raw = JSON.parse((storage ?? window.localStorage).getItem(key(library)) ?? "[]");
    if (Array.isArray(raw)) return raw.filter(id => typeof id === "string" && id.length <= 96).slice(-limit);
  } catch { /* Private or unavailable storage. */ }
  return [];
}

export function unseenFailures(jobs: readonly Job[], seen: readonly string[]) {
  const identities = new Set(jobs.filter(job => job.status === "failed").map(job => `${job.id}:${job.started_at}`));
  for (const id of seen) identities.delete(id);
  return [...identities];
}

export function acknowledgeFailures(library: string, seen: string[], presented: string[], storage?: StorageLike) {
  const next = [...new Set([...seen, ...presented])].slice(-limit);
  try { (storage ?? window.localStorage).setItem(key(library), JSON.stringify(next)); }
  catch { /* Still keep the new identities in memory. */ }
  return next;
}
