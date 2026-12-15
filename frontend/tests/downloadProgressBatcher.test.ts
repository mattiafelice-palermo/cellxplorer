import assert from "node:assert/strict";
import test from "node:test";

import {
  accumulateDownloadProgress,
  createDownloadProgressBatcher,
  type AppUpdateDownloadEvent,
} from "../src/appUpdater.ts";

// Spec 138.5 U3: update download progress reaches the app state at most every 150 ms.
function harness() {
  let clock = 0;
  const timers: Array<{ at: number; run: () => void } | null> = [];
  const emitted: AppUpdateDownloadEvent[] = [];
  const batcher = createDownloadProgressBatcher((event) => emitted.push(event), {
    now: () => clock,
    setTimer: (run, delay) => (timers.push({ at: clock + delay, run }), timers.length - 1) as never,
    clearTimer: (handle) => { timers[handle as unknown as number] = null; },
  });
  const advance = (ms: number) => {
    clock += ms;
    timers.forEach((timer, index) => {
      if (timer && timer.at <= clock) { timers[index] = null; timer.run(); }
    });
  };
  return { batcher, emitted, advance };
}

const chunk = (chunkLength: number): AppUpdateDownloadEvent => ({ event: "progress", data: { chunkLength } });

test("many chunks become one update per interval and the total is unchanged", () => {
  const { batcher, emitted, advance } = harness();
  batcher.push({ event: "started", data: { contentLength: 4000 } });
  for (let i = 0; i < 40; i++) {
    batcher.push(chunk(100));
    advance(10);
  }
  batcher.push({ event: "finished" });
  // 400 ms of chunks: the first at once, then one per 150 ms, then the rest before "finished".
  assert.deepEqual(emitted.map((event) => event.event), ["started", "progress", "progress", "progress", "progress", "finished"]);
  const state = emitted.reduce(accumulateDownloadProgress, { downloadedBytes: 0, totalBytes: null as number | null });
  assert.deepEqual(state, { downloadedBytes: 4000, totalBytes: 4000 });
});

test("held progress is sent by its timer, and dropped when the download fails", () => {
  const { batcher, emitted, advance } = harness();
  batcher.push(chunk(5));
  batcher.push(chunk(7));
  assert.equal(emitted.length, 1);
  advance(150);
  assert.deepEqual(emitted[1], chunk(7));
  batcher.push(chunk(1));
  advance(10);
  batcher.push(chunk(2));
  batcher.cancel();
  advance(500);
  assert.equal(emitted.length, 2);
});
