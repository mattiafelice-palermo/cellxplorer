import { useLayoutEffect, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { post, type AnalysisSpec } from "../../../api";
import { discardScientificResults, readinessOptions } from "../workspace/analysisQueryCache";

type Snapshot = {
  revision: string;
  maximum: number;
  status: "preparing_data" | "needs_attention" | null;
};

/** The selection, source revision and programmed extent must travel together.
 * The library picker can be stale or still loading when a notice is opened. */
export function useSourceReadiness(
  analysisId: number, spec: AnalysisSpec | null, visible: boolean, clearRendered: () => void,
) {
  const client = useQueryClient();
  const entries = (spec?.selection.entries ?? []).map(({ kind, ref_id }) => ({ kind, ref_id }));
  const enabled = visible && entries.length > 0;
  // Derive the new key before rendering any controls, not in an effect.
  const [session, setSession] = useState({ enabled, activation: 0 });
  if (session.enabled !== enabled) {
    setSession({ enabled, activation: session.activation + Number(enabled) });
  }
  const query = useQuery({
    ...readinessOptions(analysisId, entries, session.activation),
    queryFn: ({ signal }) => post<Snapshot>("/api/analysis-readiness", entries, { signal }),
    enabled,
    refetchOnMount: "always",
    refetchInterval: (q) => q.state.data?.status === "preparing_data" ? 500 : 3000,
    retry: 1,
  });
  const [accepted, setAccepted] = useState<string | null>(null);
  const current = query.data;
  const revision = query.isFetchedAfterMount && !query.isError && current && !current.status
    ? current.revision : null;
  useLayoutEffect(() => {
    if (!enabled || revision === accepted) return;
    // Drop retained plots before any new family mounts. Cancelled query
    // responses must not put an earlier revision back into the live editor.
    discardScientificResults(client, analysisId);
    clearRendered();
    setAccepted(revision);
  }, [accepted, analysisId, clearRendered, client, enabled, revision]);
  return {
    waiting: enabled && (!revision || revision !== accepted),
    updating: (session.activation > 0 && !query.isFetchedAfterMount) || Boolean(current?.status),
    failed: query.isError || current?.status === "needs_attention",
    retry: query.refetch,
    maximum: current?.maximum || null,
    revision: revision ?? undefined,
  };
}
