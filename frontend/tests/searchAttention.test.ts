import assert from "node:assert/strict";
import test from "node:test";

import {
  actionableAttentionCount, attentionFileFolder, defaultAttentionReason, formatAttentionSize,
  SEARCH_ATTENTION_INFO, searchRootHasAttentionFiles,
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
  assert.equal(formatAttentionSize(3 * 1024 * 1024), "3.0 MB");
});
