import assert from "node:assert/strict";
import test from "node:test";

import { reviewCheckNote, reviewFindingText } from "../src/importReviewPolicy.ts";

test("names how many files of each kind are checked at Continue", () => {
  const files = [
    ...Array.from({ length: 385 }, (_, index) => ({ filename: `book_${index}.xlsx`, needs_check: true })),
    ...Array.from({ length: 1293 }, (_, index) => ({ filename: `cell_${index}.ndax` })),
    { filename: "run.MPR", needs_check: true },
    { filename: "export.csv", needs_check: true },
  ];
  assert.equal(
    reviewCheckNote(files),
    "385 Excel files, 1 CSV file and 1 BioLogic .mpr file are checked when you continue. Those that aren't supported cycling data are left out then.",
  );
});

test("a single file reads naturally and nothing to check says nothing", () => {
  assert.equal(
    reviewCheckNote([{ filename: "a.xlsx", needs_check: true }, { filename: "b.ndax" }]),
    "1 Excel file is checked when you continue. It is left out then if it isn't supported cycling data.",
  );
  assert.equal(reviewCheckNote([{ filename: "b.ndax" }, { filename: "c.xlsx" }]), null);
  assert.equal(reviewCheckNote([{ filename: "Cell.012", needs_check: true }]),
    "1 Maccor channel file is checked when you continue. It is left out then if it isn't supported cycling data.");
});

test("the walk shows its running count once there is one", () => {
  assert.equal(reviewFindingText(null), "Finding files in the selected folders…");
  assert.equal(reviewFindingText(0), "Finding files in the selected folders…");
  assert.equal(reviewFindingText(1234), "Finding files in the selected folders… 1,234 found");
});
