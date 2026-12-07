import assert from "node:assert/strict";
import test from "node:test";
import {
  batchDuplicateOf,
  conflictFileLabels,
  skippedCopiesWithSameName,
  draftConflictLabel,
  stagedFileDisplayName,
  duplicateRemovalPlan,
  duplicateRemovalTooltip,
  existingCellNameIndex,
  includedReviewDrafts,
  removedDraftSnapshot,
  restoreRemovedDrafts,
  reviewNameConflicts,
  serverNameConflicts,
} from "../src/importReviewConflicts.ts";

type Draft = {
  staged_name: string;
  filename: string;
  cell_name: string;
  hash: string;
  import_match: { kind: "exact_duplicate" | "possible_update"; registered?: boolean } | null;
};

function draft(name: string, hash: string, extra: Partial<Draft> = {}): Draft {
  return { staged_name: name, filename: `${name}.ndax`, cell_name: name, hash, import_match: null, ...extra };
}
const registered = { kind: "exact_duplicate" as const, registered: true };

test("an exact copy inside the batch keeps the first copy and labels the others", () => {
  const drafts = [
    draft("a", "H1"),
    draft("b", "h2"),
    draft("a-copy", "h1", { cell_name: "a" }),
    draft("old", "h3", { import_match: registered }),
    draft("old-copy", "h3", { import_match: registered }),
  ];
  const duplicates = batchDuplicateOf(drafts);
  assert.deepEqual([...duplicates], [["a-copy", { staged_name: "a", filename: "a.ndax", source_path: null }]]);
  assert.deepEqual(includedReviewDrafts(drafts).map((item) => item.staged_name), ["a", "b"]);
  const plan = duplicateRemovalPlan(drafts);
  assert.deepEqual(plan.alreadyImported, ["old", "old-copy"]);
  assert.deepEqual(plan.batchCopies, ["a-copy"]);
  assert.deepEqual(plan.all, ["a-copy", "old", "old-copy"]);
  assert.equal(duplicateRemovalTooltip(plan), "Removes 2 already imported and 1 extra copy in this batch. The first copy of each file stays.");
  // Removing the first copy promotes the next one.
  assert.equal(batchDuplicateOf(drafts.filter((item) => item.staged_name !== "a")).size, 0);
});

test("name conflicts name the existing Cell and the colliding staged files", () => {
  const drafts = [draft("x", "1"), draft("y", "2", { cell_name: "Taken" }), draft("z", "3", { cell_name: "x " })];
  const existing = existingCellNameIndex([{ id: 7, name: "Taken" }]);
  const conflicts = reviewNameConflicts(drafts, existing);
  assert.deepEqual(conflicts.byStagedName.get("y"), { kind: "existing", cellName: "Taken", cellId: 7 });
  assert.equal(draftConflictLabel(conflicts.byStagedName.get("y")!), "Name in use: “Taken”");
  assert.equal(draftConflictLabel(conflicts.byStagedName.get("z")!), "Same name as x.ndax");
  assert.deepEqual(conflicts.groups.map((group) => [group.kind, group.name, group.files.map((file) => file.staged_name)]), [
    ["batch", "x", ["x", "z"]],
    ["existing", "Taken", ["y"]],
  ]);
  // Every file that collides with a Cell goes; in-batch collisions keep their first file.
  assert.deepEqual(conflicts.removable, ["z", "y"]);
});

test("a 409 adds conflicts the cached library list missed", () => {
  const detail = {
    code: "cell_name_already_exists",
    message: "…",
    conflicts: [{ cell_name: "Raced", cell_id: 3, staged_names: ["r"], filenames: ["r.ndax"] }],
  };
  // ApiError.detail holds the whole response body.
  const reported = serverNameConflicts({ detail });
  assert.deepEqual(reported, [{ cell_name: "Raced", cell_id: 3, staged_names: ["r"] }]);
  assert.deepEqual(serverNameConflicts(detail), reported);
  assert.deepEqual(serverNameConflicts({ code: "other", conflicts: [] }), []);
  assert.deepEqual(serverNameConflicts("text"), []);
  const conflicts = reviewNameConflicts([draft("r", "1", { cell_name: "Raced" })], new Map(), reported);
  assert.equal(conflicts.byStagedName.get("r")?.kind, "existing");
});

test("undo puts removed drafts back where they were", () => {
  const drafts = [draft("a", "1"), draft("b", "2"), draft("c", "3"), draft("d", "4")];
  const removed = removedDraftSnapshot(drafts, ["b", "d"]);
  const remaining = drafts.filter((item) => !["b", "d"].includes(item.staged_name));
  assert.deepEqual(restoreRemovedDrafts(remaining, removed).map((item) => item.staged_name), ["a", "b", "c", "d"]);
  // A draft already back (or re-added) is not duplicated.
  assert.deepEqual(restoreRemovedDrafts(drafts, removed).map((item) => item.staged_name), ["a", "b", "c", "d"]);
});

test("a duplicate label names the kept file's folder when the file names match", () => {
  const kept = { staged_name: "a", filename: "New_cell_01.ndax", source_path: ["C:", "runs", "batch", "New_cell_01.ndax"].join(String.fromCharCode(92)) };
  assert.equal(stagedFileDisplayName(kept, "new_cell_01.ndax"), "batch" + String.fromCharCode(92) + "New_cell_01.ndax");
  assert.equal(stagedFileDisplayName(kept, "Other.ndax"), "New_cell_01.ndax");
  assert.equal(stagedFileDisplayName({ staged_name: "b", filename: "x.ndax" }, "x.ndax"), "x.ndax");
});

test("files with the same file name are told apart by their folder", () => {
  const a = { ...draft("a", "1", { cell_name: "Echo" }), filename: "Echo.ndax", source_path: "C:/runs/batch/Echo.ndax" };
  const b = { ...draft("b", "2", { cell_name: "Echo" }), filename: "Echo.ndax", source_path: "C:/runs/batch/same/Echo.ndax" };
  const c = draft("c", "3", { cell_name: "Taken" });
  const conflicts = reviewNameConflicts([a, b, c], existingCellNameIndex([{ id: 1, name: "Taken" }]));
  assert.equal(draftConflictLabel(conflicts.byStagedName.get("b")!, "Echo.ndax"), "Same name as batch\\Echo.ndax");
  const files = conflicts.groups.flatMap((group) => group.files);
  assert.deepEqual([...conflictFileLabels(files).values()], ["batch\\Echo.ndax", "same\\Echo.ndax", "c.ndax"]);
});

test("links add folders until same-named files differ", () => {
  const files = [
    { staged_name: "a", filename: "x.ndax", source_path: "D:\\A\\run\\x.ndax" },
    { staged_name: "b", filename: "x.ndax", source_path: "D:\\B\\run\\x.ndax" },
    { staged_name: "c", filename: "y.ndax", source_path: "D:\\A\\run\\y.ndax" },
  ];
  assert.deepEqual([...conflictFileLabels(files).values()], ["A\\run\\x.ndax", "B\\run\\x.ndax", "y.ndax"]);
});

test("removing a conflicting file also removes a skipped copy with the same Cell name", () => {
  const drafts = [
    draft("a", "H1", { cell_name: "Taken" }), draft("b", "h2"),
    draft("a-copy", "h1", { cell_name: "Taken " }), draft("a-renamed", "h1", { cell_name: "a - Copy" }),
  ];
  assert.deepEqual(skippedCopiesWithSameName(drafts, ["a"]), ["a-copy"]);
  assert.deepEqual(skippedCopiesWithSameName(drafts, ["b"]), []);
});
