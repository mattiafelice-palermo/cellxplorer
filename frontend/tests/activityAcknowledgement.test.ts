import assert from "node:assert/strict";
import test from "node:test";
import { acknowledgeFailures, readSeenFailures, unseenFailures } from "../src/activityAcknowledgement.ts";

const failed = (id: number, started_at = "2026-12-13T10:00:00Z") => ({ id, started_at, status: "failed" as const });

test("one identity per failure, including lower IDs and restarts, persisted per library", () => {
  const values = new Map([["cellxplorer-acknowledged-failed-job-id", "999"]]);
  const storage = { getItem: (key: string) => values.get(key) ?? null,
    setItem: (key: string, value: string) => { values.set(key, value); } };
  const jobs = [{ ...failed(1), status: "running" as const }, failed(2), failed(3), failed(2)];
  const first = unseenFailures(jobs, readSeenFailures("a", storage));
  assert.equal(first.length, 2);
  const seen = acknowledgeFailures("a", [], first, storage);
  assert.deepEqual(readSeenFailures("a", storage), seen);
  assert.deepEqual(unseenFailures(jobs, seen), []);
  assert.deepEqual(unseenFailures(jobs, readSeenFailures("b", storage)), first);
  const later = [failed(1), failed(2, "2026-12-13T11:00:00Z")];
  assert.equal(unseenFailures([...jobs, ...later], seen).length, 2);
  const all = acknowledgeFailures("a", seen, unseenFailures(later, seen), storage);
  assert.deepEqual(unseenFailures([...jobs, ...later], all), []);
  assert.deepEqual(unseenFailures([], seen), []);
});

test("broken or denied storage leaves bounded in-memory acknowledgement usable", () => {
  for (const raw of ["", "oops", "42", "{}", "[null,1]"]) {
    assert.deepEqual(readSeenFailures("a", { getItem: () => raw, setItem() {} }), []);
  }
  const denied = () => { throw new Error("disabled"); };
  const storage = { getItem: denied, setItem: denied };
  assert.deepEqual(readSeenFailures("a", storage), []);
  const jobs = Array.from({ length: 130 }, (_, i) => failed(i));
  const seen = acknowledgeFailures("a", [], unseenFailures(jobs, []), storage);
  assert.equal(seen.length, 100);
  assert.deepEqual(unseenFailures(jobs.slice(-30), seen), []);
});
