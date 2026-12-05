// Spec 126.3: the long-poll loop that serves the backend's figure render queue.
// The drawing itself is injected so the loop is testable without a browser.

import { pollBackoffMs } from "./mcpPolicy.ts";

export interface RenderQueueDeps<R> {
  next: (signal: AbortSignal) => Promise<R | null>;
  draw: (request: R, signal: AbortSignal) => Promise<void>;
  sleep: (ms: number, signal: AbortSignal) => Promise<void>;
  /** An HTTP status that means "the connection is off"; waits longer before asking again. */
  statusOf?: (error: unknown) => number | null;
}

const OFF_RETRY_MS = 5000;

/**
 * Serve requests one at a time until `signal` aborts. A network or server
 * error backs off (1 s doubling to 30 s) and retries; a 403 (connection off)
 * waits 5 s. Errors from `draw` are the drawer's to report; they never stop the loop.
 */
export async function serveRenderQueue<R>(deps: RenderQueueDeps<R>, signal: AbortSignal): Promise<void> {
  let failures = 0;
  while (!signal.aborted) {
    try {
      const request = await deps.next(signal);
      failures = 0;
      if (request === null) continue;
      try {
        await deps.draw(request, signal);
      } catch (error) {
        if (signal.aborted) return;
        console.warn("AI figure request failed", error);
      }
    } catch (error) {
      if (signal.aborted) return;
      failures += 1;
      const off = deps.statusOf?.(error) === 403;
      await deps.sleep(off ? OFF_RETRY_MS : pollBackoffMs(failures), signal);
    }
  }
}

/**
 * Whether a refused render call only means the request is no longer waiting (answered, withdrawn or
 * timed out), which needs no report. Any other 404/409, such as a deleted analysis, is a real
 * failure the caller should be told about instead of waiting out the timeout.
 */
export function isStaleRenderRequest(status: number | null, message: string): boolean {
  if (status !== 404 && status !== 409) return false;
  return /no longer|no such figure request/i.test(message);
}
