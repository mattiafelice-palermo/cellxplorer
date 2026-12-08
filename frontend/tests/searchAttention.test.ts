import assert from "node:assert/strict";
import test from "node:test";

import {
  actionableAttentionCount, attentionFileFolder, attentionRelativeFolder, defaultAttentionReason, formatAttentionSize,
  attentionKeepsWaiting, attentionTotalsUsable, SEARCH_ATTENTION_INFO, searchRootHasAttentionFiles, visibleAttentionReasons,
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

test("cached totals from before the list opened are not drawn", () => {
  assert.equal(attentionTotalsUsable(5, 10), false);
  assert.equal(attentionTotalsUsable(10, 10), true);
  assert.equal(attentionTotalsUsable(0, 0), false);
});

test("the waiting-files poll stops once the waiting count stays the same", () => {
  assert.equal(attentionKeepsWaiting({ count: 3, unchanged: 0 }), true);
  assert.equal(attentionKeepsWaiting({ count: 3, unchanged: 4 }), true);
  assert.equal(attentionKeepsWaiting({ count: 3, unchanged: 5 }), false);
  assert.equal(attentionKeepsWaiting({ count: 0, unchanged: 0 }), false);
  assert.equal(attentionKeepsWaiting({ count: -1, unchanged: 0 }), false);
});

test("damaged files have their own group without Retry and never count as needing attention", () => {
  // Spec 131 D.
  const info = SEARCH_ATTENTION_INFO.damaged;
  assert.equal(info.actionable, false);
  assert.match(info.explanation, /^Damaged or not a supported file/);
  assert.doesNotMatch(info.explanation, /Retry checks/);
  assert.equal(info.explanation.includes("\n"), false);
  const totals = { unreadable: 1, metadata_unavailable: 0, damaged: 6, excluded: 0, pending: 0, online_only: 3 };
  assert.equal(actionableAttentionCount(totals), 1);
  assert.equal(actionableAttentionCount({ ...totals, unreadable: 0 }), 0);
  // Retryable reasons first, then damaged, before the no-action groups.
  assert.equal(defaultAttentionReason({ ...totals, unreadable: 0 }), "damaged");
  assert.deepEqual(visibleAttentionReasons(totals, "unreadable"), ["unreadable", "damaged", "online_only"]);
  // Online-only files keep their own group (Spec 129).
  assert.equal(SEARCH_ATTENTION_INFO.online_only.label, "Online only");
  assert.equal(SEARCH_ATTENTION_INFO.unreadable.actionable, true);
  // A location whose only failures are damaged files still offers the list.
  assert.equal(searchRootHasAttentionFiles({ pending: 0, excluded: 0, metadata_unavailable: 0, damaged: 2 }), true);
});
