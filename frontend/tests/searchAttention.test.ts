import assert from "node:assert/strict";
import test from "node:test";

import {
  actionableAttentionCount, attentionFileFolder, attentionRelativeFolder, defaultAttentionReason, formatAttentionSize,
  attentionRetrySettled, attentionSnapshotUse, SEARCH_ATTENTION_INFO, searchRootHasAttentionFiles, visibleAttentionReasons,
} from "../src/searchAttention.ts";

test("only unreadable files and missing headers are actionable", () => {
  assert.equal(actionableAttentionCount({ unreadable: 2, metadata_unavailable: 3, excluded: 40, pending: 7, online_only: 5 }), 5);
  assert.equal(actionableAttentionCount({ unreadable: 0, metadata_unavailable: 0, excluded: 9, pending: 1, online_only: 0 }), 0);
  assert.equal(SEARCH_ATTENTION_INFO.excluded.actionable, false);
  assert.match(SEARCH_ATTENTION_INFO.pending.explanation, /No action needed/);
  assert.match(SEARCH_ATTENTION_INFO.unreadable.explanation, /Retry/);
});

test("the list opens on the first non-empty reason, actionable first", () => {
  assert.equal(defaultAttentionReason({ unreadable: 0, metadata_unavailable: 4, excluded: 2, pending: 0, online_only: 0 }), "metadata_unavailable");
  assert.equal(defaultAttentionReason({ unreadable: 0, metadata_unavailable: 0, excluded: 0, pending: 3, online_only: 0 }), "pending");
  assert.equal(defaultAttentionReason(undefined), "unreadable");
  assert.equal(defaultAttentionReason({ unreadable: 0, metadata_unavailable: 0, excluded: 0, pending: 0, online_only: 2 }), "online_only");
});

test("a location with only ready files offers no list", () => {
  assert.equal(searchRootHasAttentionFiles({ pending: 0, excluded: 0, metadata_unavailable: 0 }), false);
  assert.equal(searchRootHasAttentionFiles({ pending: 0, excluded: 1, metadata_unavailable: 0 }), true);
});

test("folder and size formatting", () => {
  const sep = "\\";
  assert.equal(attentionFileFolder(["", "", "nas", "share", "run", "a.ndax"].join(sep)), ["", "", "nas", "share", "run"].join(sep));
  assert.equal(attentionFileFolder("C:/data/b.mpr"), "C:/data");
  assert.equal(formatAttentionSize(512), "512 B");
  assert.equal(formatAttentionSize(3 * 1024 * 1024), "3 MB");
});

test("only reasons with files get a tab, plus the one on screen", () => {
  const totals = { unreadable: 0, metadata_unavailable: 3, excluded: 0, pending: 2, online_only: 0 };
  assert.deepEqual(visibleAttentionReasons(totals, "metadata_unavailable"), ["metadata_unavailable", "pending"]);
  assert.deepEqual(visibleAttentionReasons(totals, "unreadable"), ["unreadable", "metadata_unavailable", "pending"]);
});

test("folders are shown inside the search location", () => {
  const sep = String.fromCharCode(92);
  const root = ["C:", "data", "runs"].join(sep);
  assert.equal(attentionRelativeFolder([root, "a.ndax"].join(sep), root), "");
  assert.equal(attentionRelativeFolder([root, "batch", "b", "a.ndax"].join(sep), root + sep), ["batch", "b"].join(sep));
  assert.equal(attentionRelativeFolder(["c:", "DATA", "runs2", "a.ndax"].join(sep), root), ["c:", "DATA", "runs2"].join(sep));
});

test("a held view keeps its counts, and its rows only on its own reason and page", () => {
  const base = { retryActive: true, hasSnapshot: true, hasSnapshotFiles: true, sameView: true };
  assert.deepEqual(attentionSnapshotUse(base), { totals: true, files: true });
  assert.deepEqual(attentionSnapshotUse({ ...base, sameView: false }), { totals: true, files: false });
  // Rows saved while another view's placeholder rows were drawn are not kept.
  assert.deepEqual(attentionSnapshotUse({ ...base, hasSnapshotFiles: false }), { totals: true, files: false });
  // Once the hold ends the list is live again.
  assert.deepEqual(attentionSnapshotUse({ ...base, retryActive: false }), { totals: false, files: false });
});

test("a Retry is settled only when both lists were read after polling stopped", () => {
  assert.equal(attentionRetrySettled({ polling: true, pollingEndedAt: 0, totalsUpdatedAt: 5, filesUpdatedAt: 5 }), false);
  assert.equal(attentionRetrySettled({ polling: false, pollingEndedAt: 10, totalsUpdatedAt: 12, filesUpdatedAt: 9 }), false);
  assert.equal(attentionRetrySettled({ polling: false, pollingEndedAt: 10, totalsUpdatedAt: 12, filesUpdatedAt: 11 }), true);
});
