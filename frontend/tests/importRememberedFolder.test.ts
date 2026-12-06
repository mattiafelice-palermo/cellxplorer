import assert from "node:assert/strict";
import test from "node:test";

import { importUnreachableFolderText } from "../src/importRememberedFolder.ts";

test("each probe outcome has its own plain explanation", () => {
  assert.match(importUnreachableFolderText("timeout"), /did not respond within 3 seconds/);
  assert.match(importUnreachableFolderText("missing"), /no longer exists/);
  assert.match(importUnreachableFolderText("not_a_folder"), /no longer a folder/);
  assert.match(importUnreachableFolderText("unreachable"), /could not be reached/);
  assert.match(importUnreachableFolderText(null), /could not be reached/);
});
