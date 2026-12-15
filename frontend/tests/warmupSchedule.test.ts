import assert from "node:assert/strict";
import test from "node:test";

import { createWarmupQueueWatcher, nextWarmupDelay } from "../src/features/analyses/editor/artifacts/warmupSchedule.ts";

// Spec 138.5 U3: one timer for the moment a request can be made, none once the queue is empty.
const base = { now: 100_000, lastPoll: 0, lastInteraction: 0, idleMs: 30_000, forced: false, immediate: false, busy: false, queueEmpty: false };

test("the next request waits for the idle period and the gap after the last one", () => {
  assert.equal(nextWarmupDelay(base), 0);
  assert.equal(nextWarmupDelay({ ...base, lastInteraction: 90_000 }), 20_000);
  assert.equal(nextWarmupDelay({ ...base, lastPoll: 99_000 }), 500);
  // An empty answer pushes the next poll 30 s out, as before.
  assert.equal(nextWarmupDelay({ ...base, lastPoll: 130_000 }), 31_500);
});

test("an empty queue, a running task or a request in flight sets no timer", () => {
  assert.equal(nextWarmupDelay({ ...base, queueEmpty: true }), null);
  assert.equal(nextWarmupDelay({ ...base, busy: true }), null);
  assert.equal(nextWarmupDelay({ ...base, busy: true, forced: true }), null);
});

test("refresh cache now runs at once; continue-now skips only the gap, not the idle wait", () => {
  assert.equal(nextWarmupDelay({ ...base, queueEmpty: true, lastInteraction: 99_000, forced: true }), 0);
  assert.equal(nextWarmupDelay({ ...base, lastPoll: 99_900, immediate: true }), 0);
  assert.equal(nextWarmupDelay({ ...base, lastPoll: 99_900, immediate: true, lastInteraction: 95_000 }), 25_000);
});

test("a changed analysis list, saved analysis or data update restarts the queue; the first answer does not", () => {
  const changed = createWarmupQueueWatcher();
  const first = { plots: 1 };
  assert.equal(changed('["analysis",1]', "analysis", first), false);
  assert.equal(changed('["analysis",1]', "analysis", first), false);
  assert.equal(changed('["analysis",1]', "analysis", { plots: 2 }), true);
  for (const root of ["analyses", "analysis-updates"]) {
    changed(`["${root}"]`, root, []);
    assert.equal(changed(`["${root}"]`, root, [1]), true);
  }
  changed('["cells",""]', "cells", []);
  assert.equal(changed('["cells",""]', "cells", [1]), false);
});
