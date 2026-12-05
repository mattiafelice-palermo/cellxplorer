// The per-launch API token (Spec 126.14): the desktop shell makes one per launch and the backend
// refuses /api requests without it, so only the CellXplorer window can call the local API.
// Pure helpers live here (no DOM, no Tauri) so the header rule is testable.

export const API_TOKEN_HEADER = "X-CellXplorer-Token";

/**
 * Request headers with the token applied LAST, so no caller-supplied header can replace or drop it.
 * Header names compare case-insensitively, as HTTP does: a caller's `x-cellxplorer-token` is removed.
 */
export function withApiToken(
  base: Record<string, string>,
  callerHeaders: HeadersInit | undefined,
  token: string | null,
): Record<string, string> {
  const merged: Record<string, string> = { ...base };
  for (const [name, value] of headerEntries(callerHeaders)) merged[name] = value;
  if (token) {
    for (const name of Object.keys(merged)) {
      if (name.toLowerCase() === API_TOKEN_HEADER.toLowerCase()) delete merged[name];
    }
    merged[API_TOKEN_HEADER] = token;
  }
  return merged;
}

function headerEntries(headers: HeadersInit | undefined): Array<[string, string]> {
  if (!headers) return [];
  if (typeof Headers !== "undefined" && headers instanceof Headers) return [...headers.entries()];
  if (Array.isArray(headers)) return headers.map(([name, value]) => [name, String(value)]);
  return Object.entries(headers).map(([name, value]) => [name, String(value)]);
}

/**
 * `fetch` options with the token header applied last. Callers pass their own options; the returned
 * object never lets `options.headers` replace the merged headers (the earlier spread order did).
 */
export function withTokenOptions(
  baseHeaders: Record<string, string>,
  options: RequestInit | undefined,
  token: string | null,
): RequestInit {
  const { headers: callerHeaders, ...rest } = options ?? {};
  return { ...rest, headers: withApiToken(baseHeaders, callerHeaders, token) };
}
