// Spec 126.3/126.12: the scientist's own copy of an AI task, made through the ordinary create route.
import type { QueryClient } from "@tanstack/react-query";

import { ApiError, post, type AnalysisFull, type McpTaskDetail } from "../../api";
import { clearAnalysisQueryCache } from "../analyses/workspace/analysisQueryCache";
import { copyTitle } from "./mcpPolicy";

/** Create "<title> (copy)" (or a numbered variant when the name is taken) from the task's current spec. */
export async function createTaskCopy(task: Pick<McpTaskDetail, "title" | "spec">): Promise<AnalysisFull> {
  for (let attempt = 1; attempt <= 25; attempt += 1) {
    try {
      return await post<AnalysisFull>("/api/analyses", {
        title: copyTitle(task.title, attempt),
        folder_id: null,
        spec: task.spec,
      });
    } catch (error) {
      if (!(error instanceof ApiError && error.status === 409)) throw error;
    }
  }
  throw new Error("Could not find a free name for the copy.");
}

/** Refresh every view that lists analyses after a copy was made. */
export async function afterTaskCopy(queryClient: QueryClient, analysis: AnalysisFull): Promise<void> {
  await clearAnalysisQueryCache(queryClient, analysis.id);
  void queryClient.invalidateQueries({ queryKey: ["analyses"] });
  void queryClient.invalidateQueries({ queryKey: ["tree"] });
}

/** The first plot of a copy, where "Open a copy" lands (not the editor's first tab). */
export function copyOpenView(analysis: AnalysisFull): { plot?: string; tab?: string; title: string } {
  const plotId = analysis.spec.saved_plots?.[0]?.id;
  return { ...(plotId ? { plot: plotId } : { tab: "cycles" }), title: analysis.title };
}
