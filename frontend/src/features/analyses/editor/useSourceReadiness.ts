import { useLayoutEffect, useState } from "react";
import { useQuery, useQueryClient, type UseQueryResult } from "@tanstack/react-query";
import { post, type AnalysisFull, type AnalysisSourceSnapshot, type AnalysisSpec } from "../../../api";
import { discardScientificResults, readinessOptions } from "../workspace/analysisQueryCache";

function references(spec?: AnalysisSpec | null) {
  return (spec?.selection?.entries ?? []).map(({ kind, ref_id }) => ({ kind, ref_id }));
}

/** The saved recipe already carries its registered revision. Only a different
 * draft selection needs a metadata request. Neither path opens a source file. */
export function useSourceReadiness(
  analysisId: number, spec: AnalysisSpec | null, analysis: UseQueryResult<AnalysisFull>, clearRendered: () => void,
) {
  const client = useQueryClient();
  const entries = references(spec);
  const scope = JSON.stringify([analysisId, entries]);
  const saved = analysis.data?.source_snapshot;
  const useSaved = Boolean(saved && JSON.stringify(references(analysis.data?.spec)) === JSON.stringify(entries));
  const draft = useQuery({
    ...readinessOptions(analysisId, entries),
    queryFn: ({ signal }) => post<AnalysisSourceSnapshot>("/api/analysis-readiness", entries, { signal }),
    enabled: !useSaved && entries.length > 0,
    retry: 1,
  });
  const query = useSaved ? analysis : draft;
  const current = useSaved ? saved : draft.data;
  const selected = entries.length > 0;
  const verified = selected && current && (!current.status || current.previous) ? current : undefined;
  const [accepted, setAccepted] = useState<{ scope: string; snapshot: AnalysisSourceSnapshot }>();
  const retained = accepted?.scope === scope ? accepted.snapshot : undefined;

  useLayoutEffect(() => {
    if (verified && verified.revision === retained?.revision) return;
    if (!verified && (!accepted || retained)) return;
    // A changed selection cannot inherit a plot. For the same selection keep
    // the entire editor intact until a different complete revision arrives.
    discardScientificResults(client, analysisId);
    clearRendered();
    setAccepted(verified ? { scope, snapshot: verified } : undefined);
  }, [accepted, analysisId, clearRendered, client, retained, scope, verified]);

  return {
    scope,
    waiting: selected && (query.isError || query.isFetching || Boolean(current?.status) ||
      !verified || verified.revision !== retained?.revision),
    readable: Boolean(retained && verified && verified.revision === retained.revision),
    updating: selected && current?.status === "preparing_data",
    failed: selected && current?.status === "needs_attention",
    unavailable: selected && query.isError,
    issues: current?.issues,
    retry: () => void query.refetch(),
    maximum: retained?.maximum || null,
    revision: retained?.revision,
  };
}
