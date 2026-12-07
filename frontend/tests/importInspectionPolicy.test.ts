import assert from "node:assert/strict";
import test from "node:test";

import {
  countNewImportableInspectionFiles,
  formatSkippedFolderSourcesSummary,
  importInspectionCandidateMatchesSearch,
  importInspectionFailurePathSet,
  mergeImportInspectionFailures,
  importSelectableInspectionPaths,
} from "../src/importInspectionPolicy.ts";

test("folder gate counts only newly importable identities in the current inspection batch", () => {
  const existing = [{ hash: "staged-hash", source_path: "C:\\data\\staged.ndax", import_match: null }];
  const registered = {
    hash: "registered-hash",
    source_path: "C:\\data\\registered.ndax",
    import_match: { kind: "exact_duplicate" as const, registered: true },
  };
  const stagedAgain = { hash: "different-hash", source_path: "c:/DATA/STAGED.ndax", import_match: null };

  assert.equal(countNewImportableInspectionFiles([registered], existing, true), 0);
  assert.equal(countNewImportableInspectionFiles([stagedAgain, registered], existing, true), 0);
  assert.equal(countNewImportableInspectionFiles([stagedAgain], existing, true), 0);
  assert.equal(countNewImportableInspectionFiles([stagedAgain], existing, false), 1);
  assert.equal(countNewImportableInspectionFiles([stagedAgain, { ...stagedAgain, source_path: "C:\\DATA\\STAGED.ndax" }], [], false), 1);
});

const failures = [{ path: "C:/data/Broken.xlsx", filename: "Broken.xlsx", error: "Unreadable" }];

test("failed inspection paths are case-insensitive and remain identifiable", () => {
  assert.deepEqual([...importInspectionFailurePathSet(failures)], ["c:/data/broken.xlsx"]);
  assert.deepEqual(
    importSelectableInspectionPaths(
      ["C:/data/good.xlsx", "c:/data/broken.xlsx"],
      failures,
    ),
    ["C:/data/good.xlsx"],
  );
});

test("failed rows remain searchable by filename or relative path", () => {
  assert.equal(importInspectionCandidateMatchesSearch("Broken.xlsx", "batch/Broken.xlsx", "broken"), true);
  assert.equal(importInspectionCandidateMatchesSearch("Broken.xlsx", "batch/Broken.xlsx", "batch"), true);
});

test("sequential inspection retries accumulate exclusions without duplicates", () => {
  const next = mergeImportInspectionFailures(
    failures,
    [{ path: "C:/data/SECOND.xlsx", filename: "SECOND.xlsx", error: "Changed" },
      { path: "c:/data/broken.xlsx", filename: "broken.xlsx", error: "Different message" }],
  );
  assert.deepEqual(next.map((failure) => failure.path), ["C:/data/Broken.xlsx", "C:/data/SECOND.xlsx"]);
});

test("a retry removes only failed selected rows and preserves intentional deselections", () => {
  assert.deepEqual(
    importSelectableInspectionPaths(
      ["C:/data/first.xlsx", "C:/data/second.xlsx"],
      [{ path: "C:/data/second.xlsx", filename: "second.xlsx", error: "Unreadable" }],
    ),
    ["C:/data/first.xlsx"],
  );
});

test("skipped folder screening summary formats zero, single, and mixed skip counts", () => {
  assert.equal(formatSkippedFolderSourcesSummary(null), null);
  assert.equal(formatSkippedFolderSourcesSummary({ registered: 0, unsupported: 0 }), null);
  assert.equal(
    formatSkippedFolderSourcesSummary({ registered: 0, unsupported: 1 }),
    "Skipped 1 unsupported file",
  );
  assert.equal(
    formatSkippedFolderSourcesSummary({ registered: 2, unsupported: 0 }),
    "Skipped 2 already-imported files",
  );
  assert.equal(
    formatSkippedFolderSourcesSummary({ registered: 2, unsupported: 3 }),
    "Skipped 5 files (3 unsupported, 2 already imported)",
  );
});

test("Continue after excluded files reuses the files already inspected", async () => {
  const { reuseImportInspection, orderInspectedFiles } = await import("../src/importInspectionPolicy.ts");
  const a = String.raw`C:\Data\a.ndax`;
  const b = String.raw`C:\Data\b.ndax`;
  const c = String.raw`C:\Data\c.ndax`;
  const bad = String.raw`C:\Data\bad.xlsx`;
  const kept = [
    { source_path: a, id: "a" },
    { source_path: b, id: "b" },
    { source_path: null, id: "orphan" },
  ];
  // Same remaining selection, spelled differently: nothing is read again.
  assert.deepEqual(reuseImportInspection(["c:/data/b.ndax", a], kept),
    { reused: [kept[1], kept[0]], toInspect: [] });
  // A file selected again after the banner, or one never inspected, is read.
  assert.deepEqual(reuseImportInspection([a, bad, a], kept), { reused: [kept[0]], toInspect: [bad] });
  assert.deepEqual(reuseImportInspection([a], []), { reused: [], toInspect: [a] });
  // Reused and new results come back in selection order.
  const fresh = { source_path: c, id: "c" };
  assert.deepEqual(orderInspectedFiles([c, a, b], [kept[0], kept[1], fresh]).map(file => file.id), ["c", "a", "b"]);
});
