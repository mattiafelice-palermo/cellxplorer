import assert from "node:assert/strict";
import test from "node:test";

import { folderChoices, lastCallText, scopeSummary, scopeUpdate, SHARE_FIELDS } from "../src/features/mcp/mcpAccessPolicy.ts";
import { sentNamesWithRealNames } from "../src/features/mcp/mcpVisibilityPolicy.ts";

test("folders become indented choices, parents before children", () => {
  const folders = [
    { id: 1, name: "Cathodes", children: [{ id: 3, name: "NMC", children: [] }] },
    { id: 2, name: "Anodes", children: [] },
  ];
  assert.deepEqual(folderChoices(folders), [
    { id: 1, label: "Cathodes" },
    { id: 3, label: "Cathodes / NMC" },
    { id: 2, label: "Anodes" },
  ]);
});

test("scope updates: the whole library, chosen folders, and no empty folder choice", () => {
  assert.deepEqual(scopeUpdate("library", [4]), { scope: { mode: "library" } });
  assert.deepEqual(scopeUpdate("folders", [4, 5]), { scope: { mode: "folders", folder_ids: [4, 5] } });
  assert.deepEqual(scopeUpdate("folders", []), { scope: { mode: "folders", folder_ids: [] } });
});

test("the scope summary says what the assistant can reach", () => {
  const share = { channel: false, notes: false, user_metadata: false, paths: false };
  assert.match(scopeSummary(undefined, 3), /whole library/);
  assert.match(scopeSummary({ scope: { mode: "library", folder_ids: [] }, hide_names: false, share }, 3), /whole library/);
  assert.match(scopeSummary({ scope: { mode: "folders", folder_ids: [] }, hide_names: false, share }, 3), /cannot reach any/);
  assert.match(scopeSummary({ scope: { mode: "folders", folder_ids: [1] }, hide_names: false, share }, 3), /1 of 3 folders/);
  assert.match(scopeSummary({ scope: { mode: "folders", folder_ids: [1] }, hide_names: false, share }, 1), /1 of 1 folder /);
});

test("every opt-in field is listed once and none is a barcode, remark or device field", () => {
  assert.deepEqual(SHARE_FIELDS.map((field) => field.key), ["channel", "notes", "user_metadata", "paths"]);
});

test("last call text", () => {
  const now = Date.parse("2026-01-01T12:00:00Z");
  assert.equal(lastCallText({ last_call_at: null }, now), "Never used");
  assert.equal(lastCallText({ last_call_at: "2026-01-01T11:59:50Z" }, now), "Used just now");
  assert.equal(lastCallText({ last_call_at: "2026-01-01T11:30:00Z" }, now), "Used 30 min ago");
  assert.equal(lastCallText({ last_call_at: "2025-12-30T12:00:00Z" }, now), "Used 2 d ago");
});

test("the app shows the real name beside a label the client was sent", () => {
  assert.equal(sentNamesWithRealNames(["Cell 12", "Group 3"], { "Cell 12": "LFP-07" }), "Cell 12 (LFP-07), Group 3");
  assert.equal(sentNamesWithRealNames(["LFP-07"], undefined), "LFP-07");
  assert.equal(sentNamesWithRealNames([], {}), "");
});
