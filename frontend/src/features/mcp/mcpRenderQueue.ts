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
