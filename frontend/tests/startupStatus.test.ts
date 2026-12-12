import assert from "node:assert/strict";
import test from "node:test";
import { QueryClient, QueryObserver, focusManager } from "@tanstack/react-query";
import { startupStatusOptions, InvalidStartupStatus } from "../src/startupStatus.ts";

test("a hidden launch pauses after a refusal and recovers on focus", async () => {
  const client = new QueryClient();
  client.mount();
  focusManager.setFocused(false);
  let calls = 0;
  const observer = new QueryObserver(client, {
    ...startupStatusOptions(async () => {
      if (++calls === 1) throw new TypeError("not listening");
      return { compatible: true, status: "ready" };
    }),
    retryDelay: 0,
  });
  const seen: string[] = [];
  const unsubscribe = observer.subscribe(s => {
    seen.push(s.status);
    if (s.fetchStatus === "paused") queueMicrotask(() => focusManager.setFocused(true));
  });
  try {
    const result = await observer.refetch();
    assert.equal(result.isSuccess, true);
    assert.equal(calls, 2);
    assert.ok(seen.includes("pending"));
    assert.ok(!seen.includes("error"));
  } finally {
    unsubscribe();
    client.clear();
    client.unmount();
    focusManager.setFocused(undefined);
  }
});

test("failed contact stays distinct from a real compatibility decision", async () => {
  const status = { compatible: false, status: "database_too_new" };
  const policy = startupStatusOptions(async () => status);
  const context = { signal: new AbortController().signal };
  assert.equal(await policy.queryFn(context), status);
  await assert.rejects(startupStatusOptions(async () => ({})).queryFn(context), InvalidStartupStatus);
  assert.equal(policy.retry(0, { status: 401 }), false);
  assert.equal(policy.retry(0, new InvalidStartupStatus()), false);
  assert.equal(policy.retry(60, new Error()), false);
  assert.equal(policy.retry(0, new Error()), true);
});
