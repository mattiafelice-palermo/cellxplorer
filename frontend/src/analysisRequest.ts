// Only bound read-only operations. A lost acknowledgement for an edit or a
// file write is ambiguous and must never prompt an automatic repeat.
export function analysisDeadline(url: string, method: string): number | undefined {
  if (method === "GET" && /^\/api\/(health|analyses\/\d+(\/previous-plot\/[^/]+)?)$/.test(url)) return 30_000;
  if (method !== "POST") return;
  if (url === "/api/analysis-readiness" ||
      /^\/api\/analyses\/\d+\/plot-artifacts\/[^/]+\/(thumbnail\/)?lookup$/.test(url)) return 30_000;
  if (/^\/api\/analyses\/\d+\/(compute|steps|dcir|chargeability|rate-capability|time-capacity(\/(prepare|refine|figure))?)$/.test(url)) {
    return 120_000;
  }
}

export async function boundedAnalysisRead<T>(
  ms: number, parent: AbortSignal | null | undefined, read: (signal: AbortSignal) => Promise<T>,
): Promise<T> {
  const controller = new AbortController();
  const cancel = () => controller.abort(parent?.reason);
  if (parent?.aborted) throw parent.reason;
  parent?.addEventListener("abort", cancel, { once: true });
  const timer = setTimeout(() => {
    controller.abort(new DOMException("The local analysis service took too long to respond. Please retry.", "TimeoutError"));
  }, ms);
  try {
    // Include token resolution and decoding the response body. Either can
    // still be outstanding after the HTTP connection has been established.
    const { signal } = controller;
    return await Promise.race([
      new Promise<never>((_, reject) => {
        signal.addEventListener("abort", () => reject(signal.reason), { once: true });
      }),
      read(signal),
    ]);
  } finally {
    clearTimeout(timer);
    parent?.removeEventListener("abort", cancel);
  }
}
