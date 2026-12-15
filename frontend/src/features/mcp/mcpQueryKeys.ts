// Spec 138 D4: a leaf module, so reading the AI connection settings does not
// pull the Settings page's AI connection tab into the boot bundle.
export const MCP_SETTINGS_QUERY_KEY = ["mcp-settings"];

export const MCP_SETTINGS_POLL_MS = 10_000;

/**
 * Spec 138.5 U3: the settings are polled only while the AI connection is on.
 * When it is off nothing outside this app's Settings can turn it on, and that
 * change writes the query data directly, so there is nothing to poll for. The
 * query still refreshes when the window becomes visible again. Until a first
 * answer arrives (a failed first request) it keeps polling as before.
 */
export function mcpSettingsRefetchInterval(query: { state: { data?: { enabled?: boolean } | undefined } }): number | false {
  const data = query.state.data;
  return data === undefined || data.enabled === true ? MCP_SETTINGS_POLL_MS : false;
}
