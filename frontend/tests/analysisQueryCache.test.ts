import assert from "node:assert/strict";
import test from "node:test";
import { readFileSync } from "node:fs";
import { QueryClient, QueryObserver } from "@tanstack/react-query";
import { analysisDeadline, boundedAnalysisRead } from "../src/analysisRequest.ts";
import { isTransientApiError } from "../src/apiRetryPolicy.ts";

import {
  extendZoom, hiddenGrowth, seriesEnds, type RangeSnapshot,
} from "../src/features/analyses/editor/plotting/updatedRange.ts";

test("lost analysis responses settle, abort transport and permit retry without timing out writes", async () => {
  const path = "/api/analyses/27";
  assert.equal(analysisDeadline(path, "GET"), 30_000);
  assert.equal(analysisDeadline(path, "PUT"), undefined);
  assert.equal(analysisDeadline(path + "/time-capacity", "POST"), 120_000);
  assert.equal(analysisDeadline(path + "/time-capacity/export", "POST"), undefined);
  assert.equal(analysisDeadline(path + "/plot-artifacts/abc/lookup", "POST"), 30_000);
  let transport: AbortSignal | undefined;
  await assert.rejects(boundedAnalysisRead(1, undefined, (signal) => {
    transport = signal;
    return new Promise(() => {});
  }), (error: Error) => error.message.includes("too long") && !isTransientApiError(error));
  assert.equal(transport?.aborted, true);
  const parent = new AbortController();
  const pending = boundedAnalysisRead(60_000, parent.signal, () => new Promise(() => {}));
  parent.abort();
  await assert.rejects(pending, { name: "AbortError" });
  assert.equal(await boundedAnalysisRead(1000, undefined, async () => "ready"), "ready");
});

import {
  discardScientificResults,
  readinessOptions,
  refreshRegisteredSources,
  invalidateAnalysisQueries,
  invalidateSourceScientificQueries,
  refreshPersistedAnalysisQueries,
  sourceUpdateCellId,
} from "../src/features/analyses/workspace/analysisQueryCache.ts";

test("source replacement keeps the server cell target when selection moves", () => {
  const currentSelectionId = 8;
  const response = { cell_id: 7 };
  assert.equal(sourceUpdateCellId(response), 7);
  assert.notEqual(sourceUpdateCellId(response), currentSelectionId);
});

test("scientific invalidation covers results, previews, artifacts, and database thumbnails", async () => {
  const queryClient = new QueryClient();
  const keys = [
    ["analysis-database-thumbnail", 7, "plot-1"],
    ["saved-plot-preview", 7, "plot-1", "preview"],
    ["plot-artifact", 7, "plot-1", "preview"],
    ["time-capacity", 7],
  ] as const;
  for (const key of keys) queryClient.setQueryData(key, { ready: true });

  await invalidateAnalysisQueries(queryClient);

  for (const key of keys) {
    assert.equal(queryClient.getQueryState(key)?.isInvalidated, true, String(key));
  }
  queryClient.clear();
});

test("source invalidation covers affected cell variants and replicate previews", async () => {
  const queryClient = new QueryClient();
  const affected = [
    ["cell-protocol", 7],
    ["cell-protocol", 7, "with-observed-steps"],
    ["cell-source-header", 7, 41],
    ["cell-cycles", 7],
    ["replicate-preview", 12],
  ] as const;
  const unaffected = [
    ["cell-protocol", 8],
    ["cell-source-header", 8, 42],
    ["cell-cycles", 8],
    ["replicate-preview", 13],
    ["analysis", 7],
  ] as const;
  for (const key of [...affected, ...unaffected]) {
    queryClient.setQueryData(key, { ready: true });
  }

  await invalidateSourceScientificQueries(queryClient, {
    cellIds: [7],
    replicateGroupIds: [12],
  });

  for (const key of affected) {
    assert.equal(queryClient.getQueryState(key)?.isInvalidated, true, String(key));
  }
  for (const key of unaffected) {
    assert.notEqual(queryClient.getQueryState(key)?.isInvalidated, true, String(key));
  }
  queryClient.clear();
});

test("source invalidation cancels superseded active reads and refetches them", async () => {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  let calls = 0;
  const observer = new QueryObserver(queryClient, {
    queryKey: ["cell-protocol", 7],
    queryFn: ({ signal }) => {
      calls += 1;
      if (calls === 1) {
        return new Promise<{ version: string }>((resolve) => {
          signal.addEventListener("abort", () => resolve({ version: "stale" }), {
            once: true,
          });
        });
      }
      return Promise.resolve({ version: "fresh" });
    },
  });
  const unsubscribe = observer.subscribe(() => undefined);
  await new Promise((resolve) => setTimeout(resolve, 0));
  assert.equal(calls, 1);

  await invalidateSourceScientificQueries(queryClient, { cellIds: [7] });
  await new Promise((resolve) => setTimeout(resolve, 0));

  assert.equal(calls, 2);
  assert.deepEqual(queryClient.getQueryData(["cell-protocol", 7]), {
    version: "fresh",
  });
  unsubscribe();
  queryClient.clear();
});

test("analysis invalidation cancels a superseded active result before refreshing it", async () => {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  let calls = 0;
  const observer = new QueryObserver(queryClient, {
    queryKey: ["time-capacity", 7],
    queryFn: ({ signal }) => {
      calls += 1;
      if (calls === 1) {
        return new Promise<{ version: string }>((resolve) => {
          signal.addEventListener("abort", () => resolve({ version: "stale" }), {
            once: true,
          });
        });
      }
      return Promise.resolve({ version: "fresh" });
    },
  });
  const unsubscribe = observer.subscribe(() => undefined);
  await new Promise((resolve) => setTimeout(resolve, 0));
  assert.equal(calls, 1);

  await invalidateAnalysisQueries(queryClient, 7);
  await new Promise((resolve) => setTimeout(resolve, 0));

  assert.equal(calls, 2);
  assert.deepEqual(queryClient.getQueryData(["time-capacity", 7]), {
    version: "fresh",
  });
  unsubscribe();
  queryClient.clear();
});

test("persisted analysis refresh updates detail/index without scientific invalidation", async () => {
  const queryClient = new QueryClient();
  const saved = { id: 7, title: "Saved title", spec: { selection: { entries: [] } } };
  const scientificKeys = [
    ["compute", 7],
    ["time-capacity", 7, "compatible", "range-20"],
    ["steps", 7, "steps-signature"],
    ["dcir", 7, "dcir-signature"],
    ["chargeability", 7, "chargeability-signature"],
    ["rate-capability", 7, "rate-signature"],
    ["saved-plot-preview", 7, "plot-1", "preview"],
    ["plot-thumbnail", 7, "plot-1", "preview"],
    ["plot-artifact", 7, "plot-1", "preview"],
  ] as const;
  for (const key of scientificKeys) queryClient.setQueryData(key, { ready: true });
  queryClient.setQueryData(["analysis", 7], { id: 7, title: "Old title" });
  queryClient.setQueryData(["analysis", 8], { id: 8, title: "Other title" });
  queryClient.setQueryData(["analyses"], [{ id: 7, title: "Old title" }]);

  await refreshPersistedAnalysisQueries(queryClient, 7, saved);

  assert.deepEqual(queryClient.getQueryData(["analysis", 7]), saved);
  assert.equal(queryClient.getQueryState(["analyses"])?.isInvalidated, true);
  assert.deepEqual(queryClient.getQueryData(["analysis", 8]), { id: 8, title: "Other title" });
  for (const key of scientificKeys) {
    assert.notEqual(queryClient.getQueryState(key)?.isInvalidated, true, String(key));
  }
  queryClient.clear();
});

test("analysis invalidation scopes editor saves but globally refreshes mounted analyses", async () => {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  const calls = new Map<number, number>();
  const firstResolvers = new Map<number, (value: { version: string }) => void>();
  const observers = [1, 2].map(
    (analysisId) =>
      new QueryObserver(queryClient, {
        queryKey: ["time-capacity", analysisId],
        queryFn: ({ signal }) => {
          const call = (calls.get(analysisId) ?? 0) + 1;
          calls.set(analysisId, call);
          if (call === 1) {
            return new Promise<{ version: string }>((resolve) => {
              firstResolvers.set(analysisId, resolve);
              signal.addEventListener("abort", () => resolve({ version: "cancelled" }), {
                once: true,
              });
            });
          }
          return Promise.resolve({ version: "fresh" });
        },
      }),
  );
  const unsubscribers = observers.map((observer) =>
    observer.subscribe(() => undefined),
  );
  await new Promise((resolve) => setTimeout(resolve, 0));
  assert.deepEqual([...calls.entries()], [[1, 1], [2, 1]]);

  await invalidateAnalysisQueries(queryClient, 1);
  await new Promise((resolve) => setTimeout(resolve, 0));
  assert.equal(calls.get(1), 2);
  assert.equal(calls.get(2), 1);

  firstResolvers.get(2)?.({ version: "initial" });
  await new Promise((resolve) => setTimeout(resolve, 0));
  await invalidateAnalysisQueries(queryClient);
  await new Promise((resolve) => setTimeout(resolve, 0));
  assert.equal(calls.get(1), 3);
  assert.equal(calls.get(2), 2);
  assert.deepEqual(queryClient.getQueryData(["time-capacity", 1]), {
    version: "fresh",
  });
  assert.deepEqual(queryClient.getQueryData(["time-capacity", 2]), {
    version: "fresh",
  });

  unsubscribers.forEach((unsubscribe) => unsubscribe());
  queryClient.clear();
});

test("an older reply cannot restore plots or thumbnails discarded during a source refresh", async () => {
  const client = new QueryClient();
  const old = ["time-capacity", 7, "same-range", "revision-a"];
  const latest = ["time-capacity", 7, "same-range", "revision-b"];
  let finish!: (value: string) => void;
  const late = client.fetchQuery({ queryKey: old, queryFn: () =>
    new Promise<string>(resolve => { finish = resolve; }) }).catch(() => undefined);
  client.setQueryData(["plot-thumbnail", 7, "p"], "previous");
  client.setQueryData(["analysis", 7], "recipe");
  client.setQueryData(["compute", 8], "unrelated");
  discardScientificResults(client, 7);
  client.setQueryData(latest, "complete");
  finish("late");
  await late;
  assert.equal(client.getQueryData(old), undefined);
  assert.equal(client.getQueryData(latest), "complete");
  assert.equal(client.getQueryData(["plot-thumbnail", 7, "p"]), undefined);
  assert.equal(client.getQueryData(["analysis", 7]), "recipe");
  assert.equal(client.getQueryData(["compute", 8]), "unrelated");
  client.clear();
});

test("switching tabs reuses the plot and registered selection without a request", async () => {
  const client = new QueryClient();
  const options = readinessOptions(4, [{ kind: "cell", ref_id: 1 }]);
  let requests = 0;
  client.setQueryData(options.queryKey, "same");
  const plot = ["time-capacity", 4, "plot", "same"];
  client.setQueryData(plot, "interactive");
  const observer = new QueryObserver(client, {
    ...options, queryFn: async () => { requests++; return "new"; },
  });
  const unsubscribe = observer.subscribe(() => {});
  try {
    for (let i = 0; i < 3; i++) {
      observer.setOptions({ ...observer.options, enabled: false });
      observer.setOptions({ ...observer.options, enabled: true });
    }
    assert.equal(requests, 0);
    assert.equal(observer.getCurrentResult().data, "same");
    await refreshRegisteredSources(client, 4);
    assert.equal(requests, 1);
    assert.equal(observer.getCurrentResult().data, "new");
    assert.equal(client.getQueryData(plot), "interactive");
  } finally {
    unsubscribe();
    client.clear();
  }
});

test("a real source event supersedes even an unfinished first selection request", async () => {
  const client = new QueryClient();
  const first = Promise.withResolvers<string>();
  let calls = 0;
  const observer = new QueryObserver(client, {
    ...readinessOptions(4, [1]),
    queryFn: () => ++calls === 1 ? first.promise : Promise.resolve("new"),
  });
  const unsubscribe = observer.subscribe(() => {});
  try {
    await refreshRegisteredSources(client, 4);
    first.resolve("late");
    await first.promise;
    assert.equal(observer.getCurrentResult().data, "new");
  } finally {
    unsubscribe();
    client.clear();
  }
});

test("the selected plot tab and the New action use the same committed family", () => {
  const editor = readFileSync(new URL("../src/features/analyses/editor/AnalysisEditor.tsx", import.meta.url), "utf8");
  const header = editor.slice(editor.indexOf("function AnalysisTabHeader("), editor.indexOf("const DEFAULT_STEPS_COMPUTATION"));
  assert.match(header, /<Tabs value=\{value\} onChange=\{selectTab\}/);
  assert.match(header, /const selectTab = [^{]+\{\s*if \(nextValue\) onCommit\(nextValue as AnalysisTabKey\);/);
});

test("the full analysis editor owns update feedback without an activation check or image fallback", () => {
  const editor = new URL("../src/features/analyses/editor/", import.meta.url);
  const hook = readFileSync(new URL("useSourceReadiness.ts", editor), "utf8");
  const view = readFileSync(new URL("AnalysisEditor.tsx", editor), "utf8");
  assert.doesNotMatch(hook, /workspaceVisible|activation|refetchInterval|setInterval/);
  assert.match(hook, /enabled: !useSaved && entries.length > 0/);
  assert.doesNotMatch(view, /PreviousAnalysisPlot|PreviousFigureContext|previous-plot|holdPrevious/);
  assert.match(view, /visible: workspaceVisible && \(readiness.readable \|\| !hasSamples\)/);
  assert.match(view, /publishable: !readiness.waiting/);
});

test("the editor can save a recipe while publication and previews are paused", () => {
  const editor = new URL("../src/features/analyses/editor/", import.meta.url);
  const view = readFileSync(new URL("AnalysisEditor.tsx", editor), "utf8");
  const save = view.slice(view.indexOf("const persistAnalysisSpec ="), view.indexOf("const displayResult ="));
  assert.match(save, /spec: persistableSpec\(persistSpec\),\s*configuration_only: true,/);
  assert.match(save, /expected_modified_at: expectedModifiedAt/);
  assert.doesNotMatch(save, /readiness.waiting|expected_source_revision/);
  assert.doesNotMatch(view, /Saving is paused|!readiness.waiting && leavePrompt/);
  const commit = view.slice(view.indexOf("const commitSavedPlot ="), view.indexOf("const startNewPlotReset ="));
  assert.match(commit, /activeTab === "time_capacity" && !timeCapacityReady[\s\S]*?return;/);
  assert.match(view, /disabled=\{activeTab === "time_capacity" && !timeCapacityReady\} onClick=\{commitSavedPlot\}/);
  assert.match(view, /publishable: !readiness.waiting && !omitted.length/);
  assert.match(view, /allowPreviewGeneration=\{!readiness.waiting/);
  assert.match(view, /recompute: true,\s*expected_source_revision: readiness.revision/);
  const header = readFileSync(new URL("plotting/PlotHeader.tsx", editor), "utf8");
  assert.match(header, /const canExport = publishable && dataReady/);
  assert.match(header, /const plotExportEnabled = publishable &&/);
});

function snapshot(revision: string, right: number, scope = "cycles"): RangeSnapshot {
  return { scope, revision, ends: new Map([["short", right], ["long", 600]]) };
}

test("only new hidden growth on a comparable revision prompts, even behind a longer Cell", () => {
  const prior = snapshot("a", 450);
  const updated = snapshot("b", 470);
  assert.equal(hiddenGrowth(prior, updated, 430), 470);
  assert.equal(hiddenGrowth(prior, updated, null), null); // Auto or lower limit only
  assert.equal(hiddenGrowth(prior, updated, 470), null);
  assert.equal(hiddenGrowth(prior, updated, 500), null);
  assert.equal(hiddenGrowth(undefined, updated, 430), null);
  assert.equal(hiddenGrowth(prior, snapshot("a", 470), 430), null);
  assert.equal(hiddenGrowth(prior, snapshot("b", 470, "other window"), 430), null);
  assert.equal(hiddenGrowth(updated, snapshot("c", 470), 430), null);
  assert.equal(hiddenGrowth(updated, snapshot("c", 460), 430), null);
  assert.equal(hiddenGrowth(updated, snapshot("c", 480), 430), 480);
});

test("series endpoints ignore gaps, hidden traces and new visibility, and combine split segments by Cell", () => {
  const trace = (id: number, end: number) => ({
    cellxplorer_series: "group", cellxplorer_analysis_sample: { cell_id: id },
    x: [1, end, 900, Infinity, 700], y: [3, 4, null, 3, NaN],
  });
  const ends = seriesEnds([
    trace(1, 25), trace(2, 120), trace(1, 10), { ...trace(2, 230), visible: false },
    { ...trace(1, 800), visible: "legendonly" }, { x: [500], y: [1] },
  ]);
  assert.deepEqual([...ends.values()], [25, 120]);
  const next = seriesEnds([trace(1, 32), trace(2, 120), trace(3, 700)]);
  assert.equal(hiddenGrowth({ scope: "time", revision: "a", ends },
    { scope: "time", revision: "b", ends: next }, 20), 32);
});

test("extension keeps the lower bound and never shrinks the zoom or confuses logarithmic coordinates", () => {
  assert.deepEqual(extendZoom([3.5, 10], 45, false), [3.5, 45]);
  assert.deepEqual(extendZoom([-1, 1], 1000, true), [-1, 3]);
  assert.equal(extendZoom([-1, 1], 0, true), null);
  assert.equal(extendZoom([3, 10], 9, false), null);
  assert.equal(extendZoom([], 10, false), null);
});
