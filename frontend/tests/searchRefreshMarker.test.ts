import assert from "node:assert/strict";
import test from "node:test";
import { progressRefetchDelay, SEARCH_REFRESH_HEADER, searchQueryKeyId, searchRefreshHeaders } from "../src/importSearch.ts";

const key = (text: string, page = 0) => searchQueryKeyId(["indexed-source-search", text, {}, page, { roots: [] }]);

test("a refetch of the last successful query key is marked as an automatic refresh", () => {
  assert.deepEqual(searchRefreshHeaders(key("cell"), key("cell")), { [SEARCH_REFRESH_HEADER]: "1" });
});

test("a changed query key, a first fetch or a user retry is foreground work", () => {
  assert.deepEqual(searchRefreshHeaders(key("cell"), key("cells")), {});
  assert.deepEqual(searchRefreshHeaders(key("cell", 0), key("cell", 1)), {});
  assert.deepEqual(searchRefreshHeaders(null, key("cell")), {});
  assert.deepEqual(searchRefreshHeaders(key("cell"), key("cell"), true), {});
});

test("progress refetches never outpace the refresh interval", () => {
  assert.equal(progressRefetchDelay(null, 5000), 0);
  assert.equal(progressRefetchDelay(4000, 5000), 1000);
  assert.equal(progressRefetchDelay(1000, 5000), 0);
});
