import assert from "node:assert/strict";
import test from "node:test";

import {
  formatDownloadSize, isOnlineOnlyEntry, loadOnlineOnlyAutoDownload, onlineOnlyDownload, onlineOnlyImportText,
  saveOnlineOnlyAutoDownload, previewNeedsFreshCloudCheck } from "../src/cloudFiles.ts";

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
  assert.equal(onlineOnlyImportText(download), "2 selected files are stored online only. Importing downloads them to this computer: 4 MB in total.");
  assert.match(onlineOnlyImportText({ count: 1, bytes: 2048 }), /^1 selected file is stored online only\. Importing downloads it .*2 KB/);
  assert.equal(formatDownloadSize(3 * 1024 * 1024 * 1024), "3 GB");
});

test("downloading without asking is off until the user turns it on", () => {
  const values = new Map<string, string>();
  const storage = { getItem: (key: string) => values.get(key) ?? null, setItem: (key: string, value: string) => void values.set(key, value) };
  assert.equal(loadOnlineOnlyAutoDownload(storage), false);
  assert.equal(loadOnlineOnlyAutoDownload(null), false);
  saveOnlineOnlyAutoDownload(storage, true);
  assert.equal(loadOnlineOnlyAutoDownload(storage), true);
  saveOnlineOnlyAutoDownload(storage, false);
  assert.equal(loadOnlineOnlyAutoDownload(storage), false);
  const broken = { getItem: () => { throw new Error("blocked"); }, setItem: () => undefined };
  assert.equal(loadOnlineOnlyAutoDownload(broken), false);
});

test("a preview checks the file freshly unless the listing or a header hint just looked at it", () => {
  // A listing entry carries a fresh stat.
  assert.equal(previewNeedsFreshCloudCheck({ kind: "file", online_only: false }, undefined), false);
  // An indexed result has no fresh stat; a catalog-built hint does not count.
  assert.equal(previewNeedsFreshCloudCheck({ kind: "file" }, undefined), true);
  assert.equal(previewNeedsFreshCloudCheck({ kind: "file" }, { from_index: true }), true);
  // A hint from the header-hints request is fresh.
  assert.equal(previewNeedsFreshCloudCheck({ kind: "file" }, {}), false);
  assert.equal(previewNeedsFreshCloudCheck({ kind: "folder" }, undefined), false);
  assert.equal(previewNeedsFreshCloudCheck(null, undefined), false);
});
