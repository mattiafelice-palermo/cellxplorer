import assert from "node:assert/strict";
import test from "node:test";

import { importStillUnreachableText, importUnreachableFolderText } from "../src/importRememberedFolder.ts";

test("each probe outcome has its own plain explanation", () => {
  assert.match(importUnreachableFolderText("timeout"), /did not respond within 3 seconds/);
  assert.match(importUnreachableFolderText("missing"), /no longer exists/);
  assert.match(importUnreachableFolderText("not_a_folder"), /no longer a folder/);
  assert.match(importUnreachableFolderText("unreachable"), /could not be reached/);
  assert.match(importUnreachableFolderText(null), /could not be reached/);
});

test("a failed Retry repeats the same reason", () => {
  assert.equal(importStillUnreachableText("missing"), "Still not found.");
  assert.equal(importStillUnreachableText("not_a_folder"), "Still not a folder.");
  assert.equal(importStillUnreachableText("timeout"), "Still not reachable.");
  assert.equal(importStillUnreachableText("unreachable"), "Still not reachable.");
});
