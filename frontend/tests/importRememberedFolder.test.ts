import assert from "node:assert/strict";
import test from "node:test";

import { importStillUnreachableText, importUnreachableFolderText, startFolderFailureAction, START_FOLDER_RETRIES } from "../src/importRememberedFolder.ts";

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

test("Spec 129.1 A: the folder the dialog opens by itself never ends in the red error", () => {
  // A named start folder that cannot be listed falls back to the default folder.
  assert.equal(startFolderFailureAction({ automatic: true, path: "\\server\share\run", status: 500, retries: 0 }), "fall_back");
  assert.equal(startFolderFailureAction({ automatic: true, path: "C:\data", status: 403, retries: 0 }), "fall_back");
  // The default folder is retried while the backend has not answered, twice.
  assert.equal(startFolderFailureAction({ automatic: true, path: null, status: undefined, retries: 0 }), "retry");
  assert.equal(startFolderFailureAction({ automatic: true, path: null, status: 503, retries: 1 }), "retry");
  assert.equal(startFolderFailureAction({ automatic: true, path: null, status: undefined, retries: START_FOLDER_RETRIES }), "show");
  // A real answer about the default folder is shown, as is any folder the user opened.
  assert.equal(startFolderFailureAction({ automatic: true, path: null, status: 400, retries: 0 }), "show");
  assert.equal(startFolderFailureAction({ automatic: false, path: "C:\data", status: undefined, retries: 0 }), "show");
  assert.equal(importUnreachableFolderText("unlisted"), "The last folder you used could not be opened:");
  assert.equal(importStillUnreachableText("start_unlisted"), "Still could not be opened.");
});
