import { useQuery } from "@tanstack/react-query";
import { useEffect } from "react";

import {
  ApiError,
  failMcpRender,
  getMcpSettings,
  nextMcpRenderRequest,
  type McpRenderRequest,
} from "../../api";
import { failureMessage } from "./mcpPolicy";
import { MCP_SETTINGS_QUERY_KEY, mcpSettingsRefetchInterval } from "./mcpQueryKeys";
import { serveRenderQueue } from "./mcpRenderQueue";

const POLL_SECONDS = 25;

// Spec 138 D4: the drawing code (plot export, Plotly) stays out of the boot
// bundle. It is fetched as soon as the connection is on, before any request.
let runtime: Promise<typeof import("./McpRenderRuntime")> | null = null;
function loadRuntime() {
  runtime ??= import("./McpRenderRuntime").catch((error: unknown) => {
    runtime = null;
    throw error;
  });
  return runtime;
}

async function drawRequest(request: McpRenderRequest): Promise<void> {
  let draw: (request: McpRenderRequest) => Promise<void>;
  try {
    draw = (await loadRuntime()).drawRequest;
  } catch (error) {
    await failMcpRender(request.id, failureMessage(error)).catch(() => undefined);
    return;
  }
  await draw(request);
}

function sleep(ms: number, signal: AbortSignal): Promise<void> {
  return new Promise((resolve) => {
    const timer = window.setTimeout(resolve, ms);
    signal.addEventListener(
      "abort",
      () => {
        window.clearTimeout(timer);
        resolve();
      },
      { once: true },
    );
  });
}

/**
 * Serves the AI figure queue while the AI connection is on. It draws in the
 * background with the production export path: no navigation, no dialogs and
 * no mounted editor. Only one request is drawn at a time.
 */
export function McpRenderHost() {
  const settings = useQuery({
    queryKey: MCP_SETTINGS_QUERY_KEY,
    queryFn: getMcpSettings,
    refetchInterval: mcpSettingsRefetchInterval,
    refetchOnWindowFocus: true,
  });
  const enabled = settings.data?.enabled === true;
  useEffect(() => {
    if (!enabled) return undefined;
    void loadRuntime().catch(() => undefined);
    const controller = new AbortController();
    void serveRenderQueue<McpRenderRequest>(
      {
        next: (signal) => nextMcpRenderRequest(POLL_SECONDS, signal),
        draw: (request) => drawRequest(request),
        sleep,
        statusOf: (error) => (error instanceof ApiError ? error.status : null),
      },
      controller.signal,
    );
    return () => controller.abort();
  }, [enabled]);
  return null;
}
