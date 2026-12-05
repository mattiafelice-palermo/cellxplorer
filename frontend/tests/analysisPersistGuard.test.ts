import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

import {
  ANALYSIS_CHANGED_NOTICE,
  AnalysisPersistGuard,
  isNewerInstant,
  AnalysisReloadedError,
  canonicalJson,
  isAnalysisChangedError,
  persistGuardFor,
  type PersistedAnalysis,
} from "../src/features/analyses/editor/policies/analysisPersistGuard.ts";

const analysis = (modified_at: string, spec: unknown = { title: "A", plots: [1] }): PersistedAnalysis => ({
  modified_at,
  spec,
});

/** What `ApiError` carries for a refused write. */
const changed = () =>
  Object.assign(new Error("This analysis was changed elsewhere."), {
    status: 409,
    detail: { detail: { code: "analysis_changed", message: "x", modified_at: "t" } },
  });

test("only the analysis_changed refusal is a conflict", () => {
  assert.equal(isAnalysisChangedError(changed()), true);
  const other409 = Object.assign(new Error("exists"), { status: 409, detail: { detail: "An analysis named X already exists" } });
  assert.equal(isAnalysisChangedError(other409), false);
  assert.equal(isAnalysisChangedError(Object.assign(new Error("x"), { status: 500, detail: null })), false);
  assert.equal(isAnalysisChangedError(null), false);
  assert.equal(isAnalysisChangedError("analysis_changed"), false);
});

test("the notice is the one the spec names", () => {
  assert.equal(ANALYSIS_CHANGED_NOTICE.title, "This analysis was changed elsewhere and has been reloaded");
  assert.match(ANALYSIS_CHANGED_NOTICE.message, /not saved/);
  assert.equal(new AnalysisReloadedError().message, ANALYSIS_CHANGED_NOTICE.title);
});

test("canonical JSON ignores key order and undefined", () => {
  assert.equal(canonicalJson({ b: 1, a: [{ d: 1, c: 2 }] }), canonicalJson({ a: [{ c: 2, d: 1 }], b: 1, z: undefined }));
  assert.notEqual(canonicalJson({ a: 1 }), canonicalJson({ a: 2 }));
});

test("without a baseline nothing is sent as the precondition, and a save sets the baseline", async () => {
  const guard = new AnalysisPersistGuard();
  const sent: (string | null)[] = [];
  const outcome = await guard.run({
    send: async (expected) => (sent.push(expected), analysis("t1")),
    fetchCurrent: async () => assert.fail("no conflict"),
  });
  assert.equal(outcome.kind, "saved");
  assert.deepEqual(sent, [null]);
  assert.equal(guard.expectedModifiedAt, "t1");
});

test("every save carries the time the previous save returned, even when issued together", async () => {
  const guard = new AnalysisPersistGuard();
  guard.adopt(analysis("t0"));
  const sent: (string | null)[] = [];
  let n = 0;
  const send = (expected: string | null) =>
    new Promise<PersistedAnalysis>((resolve) => {
      sent.push(expected);
      setTimeout(() => resolve(analysis(`t${++n}`)), 5);
    });
  const [a, b, c] = await Promise.all([1, 2, 3].map(() => guard.run({ send, fetchCurrent: async () => assert.fail("no conflict") })));
  assert.deepEqual([a.kind, b.kind, c.kind], ["saved", "saved", "saved"]);
  assert.deepEqual(sent, ["t0", "t1", "t2"]);
});

test("bookkeeping moved elsewhere (same content): the save is repeated once and kept", async () => {
  const guard = new AnalysisPersistGuard();
  guard.adopt(analysis("t0", { v: 1 }));
  const sent: (string | null)[] = [];
  const outcome = await guard.run({
    send: async (expected) => {
      sent.push(expected);
      if (expected === "t0") throw changed();
      return analysis("t2", { v: 2 });
    },
    fetchCurrent: async () => analysis("t1", { v: 1 }),
  });
  assert.equal(outcome.kind, "saved");
  assert.deepEqual(sent, ["t0", "t1"]);
  assert.equal(guard.expectedModifiedAt, "t2");
});

test("real changes elsewhere: not retried, the server's analysis is returned, queued saves are dropped", async () => {
  const guard = new AnalysisPersistGuard();
  guard.adopt(analysis("t0", { v: 1 }));
  const sent: (string | null)[] = [];
  const send = async (expected: string | null) => {
    sent.push(expected);
    if (expected === "t0") throw changed();
    return analysis("t3", { v: 3 });
  };
  const fetchCurrent = async () => analysis("t1", { v: "assistant" });
  const [first, second] = await Promise.all([guard.run({ send, fetchCurrent }), guard.run({ send, fetchCurrent })]);
  assert.deepEqual(first, { kind: "reloaded", current: analysis("t1", { v: "assistant" }) });
  assert.deepEqual(second, { kind: "superseded" });
  assert.deepEqual(sent, ["t0"], "nothing overwrote the analysis, and the queued save never went out");
  // The editor now shows the server's analysis; the next edit is guarded by its time.
  assert.equal(guard.expectedModifiedAt, "t1");
  const next = await guard.run({ send, fetchCurrent });
  assert.equal(next.kind, "saved");
  assert.deepEqual(sent, ["t0", "t1"]);
});

test("a second refusal after the repeat reloads instead of looping", async () => {
  const guard = new AnalysisPersistGuard();
  guard.adopt(analysis("t0", { v: 1 }));
  let fetched = 0;
  const sent: (string | null)[] = [];
  const outcome = await guard.run({
    send: async (expected) => {
      sent.push(expected);
      throw changed();
    },
    fetchCurrent: async () => (fetched++ === 0 ? analysis("t1", { v: 1 }) : analysis("t2", { v: "other" })),
  });
  assert.equal(outcome.kind, "reloaded");
  assert.deepEqual(sent, ["t0", "t1"]);
  assert.equal(guard.expectedModifiedAt, "t2");
});

test("another failure is passed on and changes nothing", async () => {
  const guard = new AnalysisPersistGuard();
  guard.adopt(analysis("t0"));
  const boom = new Error("network");
  await assert.rejects(guard.run({ send: async () => Promise.reject(boom), fetchCurrent: async () => assert.fail("no fetch") }), boom);
  assert.equal(guard.expectedModifiedAt, "t0");
  // A failed save does not block the ones after it.
  const outcome = await guard.run({ send: async () => analysis("t1"), fetchCurrent: async () => assert.fail("no fetch") });
  assert.equal(outcome.kind, "saved");
});

test("with no synced content a conflict always reloads", async () => {
  const guard = new AnalysisPersistGuard();
  const outcome = await guard.run({
    send: async () => Promise.reject(changed()),
    fetchCurrent: async () => analysis("t1"),
  });
  assert.equal(outcome.kind, "reloaded");
});

test("one guard per analysis", () => {
  assert.equal(persistGuardFor(901), persistGuardFor(901));
  assert.notEqual(persistGuardFor(901), persistGuardFor(902));
});

test("the editor sends the precondition on every persist and reloads on a refusal", () => {
  const editor = readFileSync(new URL("../src/features/analyses/editor/AnalysisEditor.tsx", import.meta.url), "utf8");
  const start = editor.indexOf("const persistAnalysisSpec = (");
  const persist = editor.slice(start, editor.indexOf("const displayResult", start));
  assert.match(persist, /persistGuard\s*\.run\(/);
  assert.match(persist, /expected_modified_at: expectedModifiedAt/);
  assert.match(persist, /reloadAfterConflict\(outcome\.current\)/);
  assert.match(persist, /throw new AnalysisReloadedError\(\)/);
  assert.match(editor, /persistGuard\.adopt\(analysis\.data\)/);
  assert.match(editor, /notifications\.show\(\{ \.\.\.ANALYSIS_CHANGED_NOTICE/);
  // The only writers of the analysis spec from the editor go through the guarded save.
  const flow = readFileSync(new URL("../src/features/analyses/editor/portable/PortableReportFlow.tsx", import.meta.url), "utf8");
  assert.doesNotMatch(flow, /put<AnalysisFull>\(`\/api\/analyses/);
  assert.match(flow, /await persistAnalysis\(stableSpec, title\)/);
});

test("a resync after this editor's own Recompute takes the new time, after any save in flight", async () => {
  const guard = new AnalysisPersistGuard();
  guard.adopt(analysis("t1"));
  const order: string[] = [];
  let release!: () => void;
  const saving = guard.run({
    send: async () => {
      await new Promise<void>((resolve) => (release = resolve));
      order.push("save");
      return analysis("t2");
    },
    fetchCurrent: async () => assert.fail("no conflict"),
  });
  const resynced = guard.resync(async () => (order.push("fetch"), analysis("t3", { title: "A", plots: [1, 2] })));
  await new Promise((resolve) => setTimeout(resolve, 0));
  release();
  await Promise.all([saving, resynced]);
  assert.deepEqual(order, ["save", "fetch"]);
  assert.equal(guard.expectedModifiedAt, "t3");
  const sent: (string | null)[] = [];
  const next = await guard.run({
    send: async (expected) => (sent.push(expected), analysis("t4")),
    fetchCurrent: async () => assert.fail("no conflict"),
  });
  assert.equal(next.kind, "saved");
  assert.deepEqual(sent, ["t3"]);
});

test("the Recompute button writes through the guard with its precondition (Review 2, R2-F7)", () => {
  const editor = readFileSync(new URL("../src/features/analyses/editor/AnalysisEditor.tsx", import.meta.url), "utf8");
  const recompute = editor.slice(editor.indexOf("const recompute = useMutation"), editor.indexOf("const duplicate = useMutation"));
  assert.match(recompute, /persistGuard\.run\(/);
  assert.match(recompute, /expected_modified_at: expectedModifiedAt/);
  assert.match(recompute, /reloadAfterConflict\(outcome\.current\)/);
});

// R3-F7: an open, clean editor adopts a change made elsewhere.
test("a clean editor reloads quietly when the content changed elsewhere", () => {
  const guard = new AnalysisPersistGuard();
  guard.adopt(analysis("2026-12-05T10:00:00"));
  const changedElsewhere = analysis("2026-12-05T10:05:00+00:00", { title: "A", plots: [1, 2] });
  assert.equal(guard.observe(changedElsewhere, true), "reload");
  assert.equal(guard.expectedModifiedAt, "2026-12-05T10:05:00+00:00");
});

test("a bookkeeping-only change moves the baseline without a reload", () => {
  const guard = new AnalysisPersistGuard();
  guard.adopt(analysis("2026-12-05T10:00:00"));
  assert.equal(guard.observe(analysis("2026-12-05T10:05:00+00:00", { plots: [1], title: "A" }), false), "baseline");
  assert.equal(guard.expectedModifiedAt, "2026-12-05T10:05:00+00:00");
});

test("a mid-edit editor keeps its baseline so the refusal path decides", () => {
  const guard = new AnalysisPersistGuard();
  guard.adopt(analysis("2026-12-05T10:00:00"));
  assert.equal(guard.observe(analysis("2026-12-05T10:05:00+00:00", { title: "A", plots: [1, 2] }), false), "none");
  assert.equal(guard.expectedModifiedAt, "2026-12-05T10:00:00");
});

test("nothing happens for an unchanged time or an editor without a baseline", () => {
  const guard = new AnalysisPersistGuard();
  assert.equal(guard.observe(analysis("2026-12-05T10:00:00"), true), "none");
  guard.adopt(analysis("2026-12-05T10:00:00"));
  assert.equal(guard.observe(analysis("2026-12-05T10:00:00", { other: true }), true), "none");
});

test("an older refetch arriving after this editor's own write is ignored", () => {
  const guard = new AnalysisPersistGuard();
  guard.adopt(analysis("2026-12-05T10:05:00+00:00", { title: "A", plots: [1, 2] }));
  // A refetch that started before the save comes back with the older, stored (offset-less) row.
  assert.equal(guard.observe(analysis("2026-12-05T10:00:00", { title: "A", plots: [1] }), true), "none");
  assert.equal(guard.expectedModifiedAt, "2026-12-05T10:05:00+00:00");
  assert.equal(isNewerInstant("2026-12-05T10:00:01", "2026-12-05T10:00:00+00:00"), true);
  assert.equal(isNewerInstant("not a time", "2026-12-05T10:00:00"), false);
});

test("a save in flight is not clean", async () => {
  const guard = new AnalysisPersistGuard();
  guard.adopt(analysis("t1"));
  let release: (value: PersistedAnalysis) => void = () => undefined;
  const run = guard.run({
    send: () => new Promise<PersistedAnalysis>((resolve) => (release = resolve)),
    fetchCurrent: async () => analysis("t1"),
  });
  assert.equal(guard.busy, true);
  assert.equal(guard.observe(analysis("t2", { title: "A", plots: [1, 2] }), true), "none");
  await new Promise((resolve) => setTimeout(resolve, 0));
  release(analysis("t3"));
  await run;
  await Promise.resolve();
  assert.equal(guard.busy, false);
});

test("the editor wires the quiet adoption and the compute-returned baseline", () => {
  const source = readFileSync(
    new URL("../src/features/analyses/editor/AnalysisEditor.tsx", import.meta.url),
    "utf8",
  );
  assert.match(source, /persistGuard\.observe\(analysis\.data, clean\) === "reload"/);
  assert.match(source, /reloadAfterConflict\(analysis\.data, \{ quiet: true \}\)/);
  assert.match(source, /computed\.analysis_modified_at/);
});
