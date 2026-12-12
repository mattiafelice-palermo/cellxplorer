import { isTransientApiError } from "./apiRetryPolicy.ts";
import type { DatabaseStatus } from "./api";

export class InvalidStartupStatus extends Error {}

// Keep this independent of the global query defaults. Internet connectivity
// says nothing about the local sidecar. Query itself resumes paused retries.
export function startupStatusOptions(read: (signal: AbortSignal) => Promise<DatabaseStatus>) {
  return {
    queryKey: ["database-status"],
    networkMode: "always" as const,
    staleTime: Infinity,
    retryDelay: 300,
    retry: (count: number, error: Error) =>
      count < (error.name === "TimeoutError" ? 5 : 60) &&
      !(error instanceof InvalidStartupStatus) && isTransientApiError(error),
    refetchOnWindowFocus: (query: { state: { error: Error | null } }) =>
      !!query.state.error && isTransientApiError(query.state.error) &&
      !(query.state.error instanceof InvalidStartupStatus),
    queryFn: async ({ signal }: { signal: AbortSignal }) => {
      const deadline = AbortSignal.any([signal, AbortSignal.timeout(5000)]);
      // Include desktop endpoint discovery, which can stall before fetch starts.
      const status = await new Promise<DatabaseStatus>((resolve, reject) => {
        deadline.throwIfAborted();
        deadline.addEventListener("abort", () => reject(deadline.reason), { once: true });
        read(deadline).then(resolve, reject);
      });
      if (typeof status?.compatible !== "boolean" ||
          (status.compatible ? status.status !== "ready" :
            !["database_too_new", "database_unrecognized", "database_corrupt", "migration_failed"].includes(status.status))) {
        throw new InvalidStartupStatus();
      }
      return status;
    },
  };
}
