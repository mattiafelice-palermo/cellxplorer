import assert from "node:assert/strict";
import test from "node:test";

import type { ImportPreview } from "../src/api.ts";
import {
  FOLDER_APPEND_PREPARING_STATE,
  FOLDER_APPEND_STALL_MS,
  finishedFolderAppends,
  folderAppendStalled,
  folderCandidateView,
  nextFolderAppendStallAt,
  trackFolderAppendsSince,
  folderWatchAppendPending,
  folderTrackingEligibility,
  compareFolderTrackingCandidates,
  formatFolderTrackingCadence,
  folderTrackingInlineSummary,
  folderTrackingPatternMatches,
  validateFolderTrackingPattern,
} from "../src/folderTrackingPolicy.ts";

function source(
  path: string,
  filename: string,
  ext = "ndax",
  sourceFormat: string | null = null,
): ImportPreview {
  return {
    staged_name: filename,
    source_path: path,
    filename,
    ext,
    source_format: sourceFormat,
  } as ImportPreview;
}

test("folderTrackingEligibility offers a default watch for one source", () => {
  const eligibility = folderTrackingEligibility([source("C:/data/part-01.ndax", "part-01.ndax")]);
  assert.equal(eligibility.eligible, true);
  assert.deepEqual(eligibility.defaultWatch, {
    enabled: true,
    folder_path: "C:\\data",
    pattern_kind: "glob",
    pattern: "*",
    extensions: ["ndax"],
    source_formats: [],
    ordering_rule: "timestamp_filename_hash",
  });
});

test("folderTrackingEligibility accepts same-folder sources with one format", () => {
  const eligibility = folderTrackingEligibility([
    source("C:/data/part-01.ndax", "part-01.ndax", "ndax", "neware-ndax"),
    source("C:/data/part-02.ndax", "part-02.ndax", "ndax", "neware-ndax"),
  ]);
  assert.equal(eligibility.eligible, true);
  assert.deepEqual(eligibility.sourceFormats, ["neware-ndax"]);
});

test("folderTrackingEligibility accepts mixed supported formats in one folder", () => {
  assert.match(
    folderTrackingEligibility([
      source("C:/data/part-01.ndax", "part-01.ndax"),
      source("C:/other/part-02.ndax", "part-02.ndax"),
    ]).reason ?? "",
    /one parent folder/,
  );
  const eligibility = folderTrackingEligibility([
    source("C:/data/part-01.ndax", "part-01.ndax", "ndax", "format-a"),
    source("C:/data/part-02.mpr", "part-02.mpr", "mpr", "format-b"),
  ]);
  assert.equal(eligibility.eligible, true);
  assert.deepEqual(eligibility.extensions, ["mpr", "ndax"]);
  assert.deepEqual(eligibility.sourceFormats, ["format-a", "format-b"]);
});

test("folder tracking validates glob and regex patterns", () => {
  assert.equal(validateFolderTrackingPattern("glob", "*.ndax"), null);
  assert.equal(validateFolderTrackingPattern("regex", "^part-\\d+\\.ndax$"), null);
  assert.match(validateFolderTrackingPattern("regex", "[") ?? "", /Invalid regular expression/);
  assert.equal(folderTrackingPatternMatches("part-01.ndax", "glob", "*.ndax"), true);
  assert.equal(folderTrackingPatternMatches("part-01.ndax", "regex", "^part-\\d+\\.ndax$"), true);
  assert.equal(folderTrackingPatternMatches("part-01.mpr", "glob", "*.ndax"), false);
});

test("folderTrackingInlineSummary states the selected folder and extensions", () => {
  assert.equal(
    folderTrackingInlineSummary({
      folder_path: "C:\\data",
      extensions: ["mpr", "ndax"],
    }),
    "data · matching .mpr, .ndax files",
  );
});

test("folder tracking candidate ordering matches timestamp then natural filename then hash", () => {
  const candidates = [
    { filename: "part-10.ndax", start_time: "2026-08-20T10:00:00", hash: "b" },
    { filename: "part-2.ndax", start_time: "2026-08-20T10:00:00", hash: "c" },
    { filename: "part-1.ndax", start_time: "2026-08-20T09:00:00", hash: "a" },
  ];
  assert.deepEqual(
    [...candidates].sort((left, right) => compareFolderTrackingCandidates(left, right)).map((item) => item.filename),
    ["part-1.ndax", "part-2.ndax", "part-10.ndax"],
  );
  assert.equal(
    compareFolderTrackingCandidates(
      { filename: "same.ndax", start_time: null, hash: "a" },
      { filename: "same.ndax", start_time: null, hash: "b" },
    ) < 0,
    true,
  );
});

test("formatFolderTrackingCadence uses singular units for one interval", () => {
  assert.equal(
    formatFolderTrackingCadence({
      schedule_mode: "interval",
      interval_value: 1,
      interval_unit: "days",
      scheduled_every_value: 1,
      scheduled_every_unit: "weeks",
    }),
    "every day",
  );
  assert.equal(
    formatFolderTrackingCadence({
      schedule_mode: "interval",
      interval_value: 3,
      interval_unit: "hours",
      scheduled_every_value: 1,
      scheduled_every_unit: "weeks",
    }),
    "every 3 hours",
  );
  assert.equal(
    formatFolderTrackingCadence({
      schedule_mode: "scheduled",
      interval_value: 3,
      interval_unit: "hours",
      scheduled_every_value: 1,
      scheduled_every_unit: "weeks",
    }),
    "on the global schedule (every week)",
  );
});

test("an online-only folder candidate offers Append instead of Retry (Spec 131 E)", () => {
  assert.deepEqual(folderCandidateView("online_only", true), { label: "Online only", onlineOnly: true, canAppend: true, canRetry: false });
  // Review round 2 (M2): Append only where the backend allows it (the earliest waiting file).
  assert.deepEqual(folderCandidateView("online_only", false), { label: "Online only", onlineOnly: true, canAppend: false, canRetry: false });
  assert.deepEqual(folderCandidateView("online_only"), { label: "Online only", onlineOnly: true, canAppend: false, canRetry: false });
  assert.deepEqual(folderCandidateView("waiting_for_earlier", true), { label: "Waiting", onlineOnly: false, canAppend: false, canRetry: false });
  // Review round 4 (H1): a file read while the others wait keeps its Append; nothing to retry.
  assert.deepEqual(folderCandidateView("read_waiting_for_order", true), { label: "Waiting", onlineOnly: false, canAppend: false, canRetry: false });
  assert.deepEqual(folderCandidateView("download_approved"), { label: "Appending", onlineOnly: true, canAppend: false, canRetry: false });
  assert.deepEqual(folderCandidateView("malformed"), { label: "malformed", onlineOnly: false, canAppend: false, canRetry: true });
  // Review round 6 (L2): a file waiting to settle (also one holding later files) keeps Retry;
  // the server keeps its hold on Retry.
  assert.equal(folderCandidateView("pending_stability").canRetry, true);
});

test("the panel keeps checking while an Append runs and notices when it ends (Spec 131 E)", () => {
  assert.equal(folderWatchAppendPending([{ status: "online_only" }]), false);
  assert.equal(folderWatchAppendPending([{ status: "download_approved" }]), true);
  assert.equal(folderWatchAppendPending(null), false);
  const before = [{ id: 1, status: "download_approved" }, { id: 2, status: "online_only" }, { id: 3, status: "download_approved" }];
  assert.deepEqual(finishedFolderAppends(before, [{ id: 2 }, { id: 3 }]), [1]);
  assert.deepEqual(finishedFolderAppends(before, before), []);
});

test("an Append that never finishes stops the checking and offers Append again (review round 3, L2)", () => {
  const candidates = [{ id: 1, status: "download_approved" }, { id: 2, status: "online_only" }];
  const since = trackFolderAppendsSince(new Map(), candidates, 1_000);
  assert.deepEqual([...since], [[1, 1_000]]);
  // Later polls keep the first moment; a candidate no longer approved is dropped.
  assert.deepEqual([...trackFolderAppendsSince(since, candidates, 5_000)], [[1, 1_000]]);
  assert.deepEqual([...trackFolderAppendsSince(since, [{ id: 1, status: "online_only" }], 5_000)], []);
  const limit = FOLDER_APPEND_STALL_MS;
  assert.equal(folderWatchAppendPending(candidates, since, 1_000 + limit - 1), true);
  assert.equal(folderAppendStalled(1, since, 1_000 + limit - 1), false);
  assert.equal(folderWatchAppendPending(candidates, since, 1_000 + limit), false);
  assert.equal(folderAppendStalled(1, since, 1_000 + limit), true);
  assert.equal(folderAppendStalled(2, since, 1_000 + limit), false);
  assert.equal(nextFolderAppendStallAt(since, 1_000), 1_000 + limit);
  assert.equal(nextFolderAppendStallAt(since, 1_000 + limit), null);
  assert.deepEqual(folderCandidateView("download_approved", true, false), { label: "Appending", onlineOnly: true, canAppend: false, canRetry: false });
  assert.deepEqual(folderCandidateView("download_approved", true, true), { label: "Not appended", onlineOnly: true, canAppend: true, canRetry: false });
  assert.deepEqual(folderCandidateView("download_approved", false, true), { label: "Not appended", onlineOnly: true, canAppend: false, canRetry: false });
});

test("a file an Append left preparing offers Retry, keeps the checking while tracking runs and refreshes the Cell when appended (review round 9, M1)", () => {
  const preparing = { id: 4, status: "attach_failed", stability_state: FOLDER_APPEND_PREPARING_STATE };
  assert.deepEqual(
    folderCandidateView("attach_failed", false, false, FOLDER_APPEND_PREPARING_STATE),
    { label: "Preparing", onlineOnly: false, canAppend: false, canRetry: true },
  );
  assert.equal(folderCandidateView("attach_failed", false, false, "stable").label, "attach_failed");
  // Only the watcher can append it without a Retry, so the panel checks only while tracking runs.
  assert.equal(folderWatchAppendPending([preparing], new Map(), 0, FOLDER_APPEND_STALL_MS, true), true);
  assert.equal(folderWatchAppendPending([preparing], new Map(), 0, FOLDER_APPEND_STALL_MS, false), false);
  assert.equal(folderWatchAppendPending([{ id: 5, status: "attach_failed", stability_state: "stable" }], new Map(), 0, FOLDER_APPEND_STALL_MS, true), false);
  // The Append's start time carries over, so the checking still stops at the stall limit.
  const since = trackFolderAppendsSince(new Map(), [{ id: 4, status: "download_approved" }], 1_000);
  const carried = trackFolderAppendsSince(since, [preparing], 2_000);
  assert.deepEqual([...carried], [[4, 1_000]]);
  assert.equal(folderWatchAppendPending([preparing], carried, 1_000 + FOLDER_APPEND_STALL_MS, FOLDER_APPEND_STALL_MS, true), false);
  // Appended later by the watcher: the Cell's views are refreshed.
  assert.deepEqual(finishedFolderAppends([preparing], []), [4]);
  assert.deepEqual(finishedFolderAppends([preparing], [{ id: 4 }]), []);
});
