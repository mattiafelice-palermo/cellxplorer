import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
// Loaded here, not in the test: the first file of a Node process to need the compiler pays about a second.
import ts from "typescript";

import {
  cleanupStagedReplicateGroups,
  continuedImportIsBlocked,
  exactDuplicateCount,
  focusAfterDraftRemoval,
  includedSeparateCellDrafts,
  latePreviewBelongsToStagedDraft,
  removeAllRegisteredDuplicates,
  removeStagedDraft,
  separateImportRequestEntries,
} from "../src/importDraftPolicy.ts";

function draft(staged_name: string, kind: "duplicate" | "update" | "ready" = "ready") {
  return {
    staged_name,
    source_path: `C:/data/${staged_name}`,
    filename: staged_name,
    import_match:
      kind === "duplicate"
        ? { kind: "exact_duplicate" as const, registered: true }
        : kind === "update"
          ? { kind: "possible_update" as const, registered: true }
          : null,
  };
}

const groups = [
  { id: "g", name: "Replicates", description: "", staged_names: ["a", "b", "c"] },
  { id: "h", name: "One", description: "", staged_names: ["b", "d"] },
];

test("registered exact duplicates are excluded but possible updates remain", () => {
  const drafts = [draft("a", "duplicate"), draft("b", "update"), draft("c")];
  assert.equal(exactDuplicateCount(drafts), 1);
  assert.deepEqual(includedSeparateCellDrafts(drafts).map((item) => item.staged_name), ["b", "c"]);
  assert.deepEqual(separateImportRequestEntries(drafts), [
    { staged_name: "b", source_path: "C:/data/b", filename: "b" },
    { staged_name: "c", source_path: "C:/data/c", filename: "c" },
  ]);
});

test("remove active first, middle, last, and only rows chooses nearest row", () => {
  assert.equal(removeStagedDraft([draft("a"), draft("b"), draft("c")], [], 0, "a").activeIndex, 0);
  assert.equal(removeStagedDraft([draft("a"), draft("b"), draft("c")], [], 1, "b").activeIndex, 1);
  assert.equal(removeStagedDraft([draft("a"), draft("b"), draft("c")], [], 2, "c").activeIndex, 1);
  assert.equal(removeStagedDraft([draft("a")], [], 0, "a").activeIndex, null);
});

test("removal preserves other drafts and cleans one-member groups", () => {
  const result = removeStagedDraft([draft("a"), draft("b"), draft("c")], groups, 1, "a");
  assert.deepEqual(result.drafts.map((item) => item.staged_name), ["b", "c"]);
  assert.deepEqual(result.groups.map((group) => group.staged_names), [["b", "c"]]);
});

test("remove all only removes registered duplicates", () => {
  const result = removeAllRegisteredDuplicates(
    [draft("a", "duplicate"), draft("b", "update"), draft("c", "duplicate"), draft("d")],
    groups,
    2,
  );
  assert.deepEqual(result.drafts.map((item) => item.staged_name), ["b", "d"]);
  assert.deepEqual(result.groups.map((group) => group.staged_names), [["b", "d"]]);
  assert.equal(removeAllRegisteredDuplicates([draft("a")], [], 0).drafts.length, 1);
});

test("continued mode blocks duplicate identity and late preview cannot restore removed row", () => {
  const drafts = [draft("a", "duplicate"), draft("b")];
  assert.equal(continuedImportIsBlocked(drafts), true);
  assert.equal(latePreviewBelongsToStagedDraft(drafts, "a"), true);
  assert.equal(latePreviewBelongsToStagedDraft([draft("b")], "a"), false);
  assert.deepEqual(cleanupStagedReplicateGroups(groups, new Set(["a"])), []);
});

test("an unowned source can be reused in either import mode", () => {
  const sources = [{ ...draft("retained"), import_match: { kind: "exact_duplicate" as const, registered: false } }];
  assert.equal(continuedImportIsBlocked(sources), false);
  assert.deepEqual(includedSeparateCellDrafts(sources), sources);
});

test("removing a review card moves focus to the next card, the previous one, or the heading", () => {
  const names = ["a.ndax", "b.ndax", "c.ndax"];
  assert.deepEqual(focusAfterDraftRemoval(names, "a.ndax"), { kind: "card", stagedName: "b.ndax" });
  assert.deepEqual(focusAfterDraftRemoval(names, "b.ndax"), { kind: "card", stagedName: "c.ndax" });
  // The last card has no next one: its neighbour above takes focus.
  assert.deepEqual(focusAfterDraftRemoval(names, "c.ndax"), { kind: "card", stagedName: "b.ndax" });
  // No card left: the list heading.
  assert.deepEqual(focusAfterDraftRemoval(["a.ndax"], "a.ndax"), { kind: "heading" });
  assert.deepEqual(focusAfterDraftRemoval([], "a.ndax"), { kind: "heading" });
  // A name no longer in the list still lands on a card.
  assert.deepEqual(focusAfterDraftRemoval(names, "gone.ndax"), { kind: "card", stagedName: "a.ndax" });
});

test("review L5 / Spec 131 F3: every import checkbox has an accessible name, files named after the file", () => {
  const path = new URL("../src/pages/InboxPage.tsx", import.meta.url);
  const source = ts.createSourceFile("InboxPage.tsx", readFileSync(path, "utf8"), ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);
  const names: string[] = [];
  const visit = (node: any) => {
    if ((ts.isJsxSelfClosingElement(node) || ts.isJsxOpeningElement(node)) && node.tagName.getText(source) === "Checkbox") {
      const named = node.attributes.properties.find((attribute: any) =>
        ts.isJsxAttribute(attribute) && ["aria-label", "label", "aria-labelledby"].includes(attribute.name.getText(source)));
      assert.ok(named, `Checkbox at line ${source.getLineAndCharacterOfPosition(node.getStart(source)).line + 1} has no accessible name`);
      names.push(named.initializer?.getText(source) ?? "");
    }
    ts.forEachChild(node, visit);
  };
  visit(source);
  assert.ok(names.length >= 3);
  // The step-2 file rows are named after their file, and folders say they are folders.
  assert.ok(names.includes("{candidate.filename}"), names.join(", "));
  assert.ok(names.some((name) => name.includes("Folder ${row.node.name}")), names.join(", "));
});

test("Shift+click on review cards ticks the whole range from the last clicked card", async () => {
  const { toggleReviewCardSelection } = await import("../src/importDraftPolicy.ts");
  const order = ["a", "b", "c", "d"];
  let ticked = toggleReviewCardSelection(order, new Set(), null, "a", false);
  assert.deepEqual([...ticked].sort(), ["a"]);
  ticked = toggleReviewCardSelection(order, ticked, "a", "c", true);
  assert.deepEqual([...ticked].sort(), ["a", "b", "c"]);
  // Upwards from a later anchor, keeping ticks outside the range.
  ticked = toggleReviewCardSelection(order, new Set(["a"]), "d", "c", true);
  assert.deepEqual([...ticked].sort(), ["a", "c", "d"]);
  // No anchor (or a removed one): Shift+click is a plain toggle.
  assert.deepEqual([...toggleReviewCardSelection(order, new Set(), "gone", "b", true)], ["b"]);
  assert.deepEqual([...toggleReviewCardSelection(order, new Set(["b"]), null, "b", false)], []);
});
