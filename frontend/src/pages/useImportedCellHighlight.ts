import { useCallback, useEffect, useRef } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  importedCellHighlightKey, importRevealDecision, importRevealListReady, type ImportedCellHighlight,
  type ImportRevealDecision,
} from "../importedCellHighlight";

/**
 * Highlights Cells that an import just created. The table never changes page
 * by itself (Spec 129 B): when no imported Cell is on the current page, the
 * returned `elsewhere` decision lets the Library offer to show them.
 */
export function useImportedCellHighlight(
  rows: readonly { cell: { id: number } }[], page: number, size: number, setPage: (page: number) => void,
  list: { updatedAt: number; fetching: boolean },
) {
  const body = useRef<HTMLTableSectionElement>(null);
  const qc = useQueryClient();
  const { data: batch } = useQuery<ImportedCellHighlight | null>({
    queryKey: importedCellHighlightKey, queryFn: () => null, enabled: false,
  });
  useEffect(() => {
    if (!batch) return;
    const clear = () => qc.setQueryData(importedCellHighlightKey, null);
    const remaining = batch.expiresAt - Date.now();
    if (remaining <= 0) { clear(); return; }
    const timer = window.setTimeout(clear, remaining);
    return () => window.clearTimeout(timer);
  }, [qc, batch]);

  const live = Boolean(batch && batch.expiresAt > Date.now());
  // Once a list fetched after the import has settled, later background
  // refetches (every 2 s while Cells parse) must not hide the notice again.
  const settledFor = useRef<number | null>(null);
  if (batch && importRevealListReady(batch, list.updatedAt, list.fetching)) settledFor.current = batch.queuedAt ?? 0;
  const listReady = Boolean(batch) && settledFor.current === (batch?.queuedAt ?? 0);
  const decision: ImportRevealDecision = live && batch
    ? importRevealDecision(rows, batch.reveal, page, size, listReady)
    : { kind: "none" };
  const decisionKind = decision.kind;
  const decisionId = decision.kind === "here" ? decision.id : null;

  useEffect(() => {
    if (!batch || batch.expiresAt <= Date.now() || !body.current) return;
    if (decisionKind === "here" && decisionId !== null) {
      body.current.querySelector(`[data-cell-row-id="${decisionId}"]`)?.scrollIntoView({ block: "nearest", inline: "nearest" });
      qc.setQueryData<ImportedCellHighlight | null>(importedCellHighlightKey, current => current && { ...current, reveal: [] });
    } else if (decisionKind === "none" && batch.reveal.length && listReady) {
      // The refreshed list does not hold the imported Cells (a search or
      // filter hides them): nothing to reveal.
      qc.setQueryData<ImportedCellHighlight | null>(importedCellHighlightKey, current => current && { ...current, reveal: [] });
    }

    const pending = new Set(batch.pending);
    const observer = new IntersectionObserver(entries => {
      const seen = new Set<number>();
      for (const entry of entries) {
        if (!entry.isIntersecting) continue;
        const row = entry.target as HTMLTableRowElement;
        row.dataset.importHighlight = "true";
        seen.add(Number(row.dataset.cellRowId));
        observer.unobserve(row);
      }
      if (seen.size) qc.setQueryData<ImportedCellHighlight | null>(importedCellHighlightKey, current => {
        if (!current) return current;
        const pending = current.pending.filter(id => !seen.has(id));
        return pending.length || current.reveal.length ? { ...current, pending } : null;
      });
    });
    for (const row of body.current.rows) {
      if (pending.has(Number(row.dataset.cellRowId))) observer.observe(row);
    }
    return () => observer.disconnect();
  }, [batch, rows, page, size, qc, decisionKind, decisionId, listReady]);

  const elsewhere = decision.kind === "elsewhere" ? decision : null;
  const showImported = useCallback(() => {
    if (elsewhere) setPage(elsewhere.page);
  }, [elsewhere, setPage]);
  const dismiss = useCallback(() => {
    qc.setQueryData<ImportedCellHighlight | null>(importedCellHighlightKey, current => current && { ...current, reveal: [] });
  }, [qc]);
  return { body, elsewhere, showImported, dismiss };
}
