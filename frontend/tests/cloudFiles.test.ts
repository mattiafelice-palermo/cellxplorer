import assert from "node:assert/strict";
import test from "node:test";

import { formatDownloadSize, isOnlineOnlyEntry, onlineOnlyDownload, onlineOnlyImportText } from "../src/cloudFiles.ts";

test("a file is online only from its listing, its hint or its index state", () => {
  assert.equal(isOnlineOnlyEntry({ path: "a.ndax", kind: "file", online_only: true }), true);
  assert.equal(isOnlineOnlyEntry({ path: "a.ndax", kind: "file" }, { online_only: true }), true);
  assert.equal(isOnlineOnlyEntry({ path: "a.ndax", metadata_state: "online_only" }), true);
  assert.equal(isOnlineOnlyEntry({ path: "a.ndax", kind: "file", online_only: false }), false);
  assert.equal(isOnlineOnlyEntry({ path: "runs", kind: "folder", online_only: true }), false);
});

test("the download total adds only online-only files", () => {
  const download = onlineOnlyDownload([
    { path: "a", kind: "file", size: 3 * 1024 * 1024, online_only: true },
    { path: "b", kind: "file", size: 9 * 1024 * 1024, online_only: false },
    { path: "c", kind: "file", size: 1024 * 1024 },
  ], (path) => (path === "c" ? { online_only: true } : undefined));
  assert.deepEqual(download, { count: 2, bytes: 4 * 1024 * 1024 });
  assert.equal(onlineOnlyImportText(download), "2 selected files are stored online only. Importing downloads them to this computer: 4.0 MB in total.");
  assert.match(onlineOnlyImportText({ count: 1, bytes: 2048 }), /^1 selected file is stored online only\. Importing downloads it .*2 kB/);
  assert.equal(formatDownloadSize(3 * 1024 * 1024 * 1024), "3.00 GB");
});
