import assert from "node:assert/strict";
import test from "node:test";

import {
  ONLINE_ONLY_DONT_ASK_DESCRIPTION, ONLINE_ONLY_DONT_ASK_LABEL,
  formatDownloadSize, inspectionAllowsDownload, isOnlineOnlyEntry, onlineOnlyAutoDownloadValue, onlineOnlyDownload,
  onlineOnlyImportText, onlineOnlyPreviewSize, onlineOnlyRefusals, OnlineOnlyRefusedError, previewNeedsFreshCloudCheck,
  listedOnlineOnlyPaths, onlineOnlyPaths, previewRefusal, withAgreedPaths } from "../src/cloudFiles.ts";
import { readFileSync } from "node:fs";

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

test("downloading without asking is off until the server says it is on (review L2)", () => {
  assert.equal(onlineOnlyAutoDownloadValue(undefined), false, "not answered yet: off");
  assert.equal(onlineOnlyAutoDownloadValue(null), false);
  assert.equal(onlineOnlyAutoDownloadValue(false), false);
  assert.equal(onlineOnlyAutoDownloadValue(true), true);
  // No browser copy decides it, so an old "on" in this browser cannot download a file unasked.
  const hook = readFileSync(new URL("../src/components/OnlineOnlyDownload.tsx", import.meta.url), "utf8");
  assert.doesNotMatch(hook, /localStorage/);
  assert.match(hook, /return \[onlineOnlyAutoDownloadValue\(serverValue\), update\]/);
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

test("review round 2 L3: an inspection asks to download only after the user agreed or with the setting", () => {
  assert.equal(inspectionAllowsDownload(false, false), false, "a file the listing thought local is not allowed");
  assert.equal(inspectionAllowsDownload(true, false), true);
  assert.equal(inspectionAllowsDownload(false, true), true);
});

test("review round 2 L3: refused online-only files become one question with their total size", () => {
  assert.equal(onlineOnlyRefusals([]), null);
  assert.equal(onlineOnlyRefusals([{ path: "a", source_error_kind: "invalid" }]), null);
  const refused = onlineOnlyRefusals([
    { path: "a", source_error_kind: "online_only", size: 2 * 1024 * 1024 },
    { path: "b", source_error_kind: "unsupported" },
    { path: "c", source_error_kind: "online_only", size: 1024 * 1024 },
    { path: "d", source_error_kind: "online_only" },
  ]);
  assert.deepEqual(refused, { paths: ["a", "c", "d"], count: 3, bytes: 3 * 1024 * 1024 });
  assert.match(onlineOnlyImportText(refused!), /^3 selected files are stored online only.*3 MB in total/);
});

test("review round 2 L3: a refused preview becomes the ask-first notice, never a rejection", () => {
  assert.equal(previewRefusal(undefined), null);
  assert.equal(previewRefusal({ path: "a", source_error_kind: "invalid", error: "bad" }), null);
  const refusal = previewRefusal({ path: "a", source_error_kind: "online_only", error: "a is stored online only", size: 2048 });
  assert.ok(refusal instanceof OnlineOnlyRefusedError);
  assert.equal(refusal!.size, 2048);
  assert.equal(onlineOnlyPreviewSize(4096, 2048), 4096, "the listing's size when known");
  assert.equal(onlineOnlyPreviewSize(undefined, 2048), 2048);
  assert.equal(onlineOnlyPreviewSize(null, null), null);
});

test("review round 2 L3: no interactive inspection hard-codes the download permission", () => {
  for (const file of [
    "../src/pages/InboxPage.tsx",
    "../src/components/ImportFilesystemPickerModal.tsx",
    "../src/components/ContinuationManagementPanel.tsx",
  ]) {
    const source = readFileSync(new URL(file, import.meta.url), "utf8");
    assert.doesNotMatch(source, /allow_online_only_download:\s*true/, file);
  }
});

test("review round 5 (L2): Don't ask again says it also covers folder tracking and the AI connection", () => {
  assert.equal(ONLINE_ONLY_DONT_ASK_LABEL, "Don't ask again");
  assert.match(ONLINE_ONLY_DONT_ASK_DESCRIPTION, /Download without asking/);
  assert.match(ONLINE_ONLY_DONT_ASK_DESCRIPTION, /folder tracking and the AI connection will also download online-only files without asking/);
  assert.match(ONLINE_ONLY_DONT_ASK_DESCRIPTION, /Settings → File search/);
  const dialog = readFileSync(new URL("../src/components/OnlineOnlyDownload.tsx", import.meta.url), "utf8");
  assert.match(dialog, /description=\{ONLINE_ONLY_DONT_ASK_DESCRIPTION\}/);
});

test("review round 7 (L1): the agreement names the online-only files the user agreed to", () => {
  const listed = [
    { path: "C:/data/a.ndax", size: 10, online_only: true },
    { path: "C:/data/b.ndax", size: 20, online_only: false },
    { path: null, size: 30, online_only: true },
    { path: "C:/data/c.ndax", size: 30 },
  ];
  assert.deepEqual(listedOnlineOnlyPaths(listed), ["C:/data/a.ndax"]);
  assert.deepEqual(onlineOnlyPaths([{ path: "x", kind: "file" }], () => ({ online_only: true })), ["x"]);
  assert.deepEqual(withAgreedPaths(["a", "b"], ["b", "c"]), ["a", "b", "c"]);
  assert.deepEqual(withAgreedPaths(undefined, ["c"]), ["c"]);
  // A file refused although the user agreed to others is asked about; an agreed one never again.
  const failures = [
    { path: "C:/data/a.ndax", source_error_kind: "online_only", size: 10 },
    { path: "C:/data/b.ndax", source_error_kind: "online_only", size: 20 },
  ];
  assert.deepEqual(onlineOnlyRefusals(failures, ["C:/data/a.ndax"]), { paths: ["C:/data/b.ndax"], count: 1, bytes: 20 });
  assert.equal(onlineOnlyRefusals(failures, ["C:/data/a.ndax", "C:/data/b.ndax"]), null);
});

test("review round 7 (L1): no app inspection sends the all-files download permission", () => {
  for (const file of [
    "../src/pages/InboxPage.tsx",
    "../src/components/ImportFilesystemPickerModal.tsx",
    "../src/components/ContinuationManagementPanel.tsx",
  ]) {
    const source = readFileSync(new URL(file, import.meta.url), "utf8");
    assert.doesNotMatch(source, /allow_online_only_download/, file);
    assert.match(source, /allow_online_only_paths/, file);
  }
});
