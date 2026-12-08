import assert from "node:assert/strict";
import test from "node:test";

import { listingIsStale, OPENING_FOLDER_NOTICE_DELAY_MS, openingFolderText } from "../src/importListingPolicy.ts";

test("a previous folder's listing is never treated as the requested folder's", () => {
  // Placeholder data while the new folder loads: stale, whatever else is known.
  assert.equal(listingIsStale({ isPlaceholderData: true, hasOwnData: true, isError: false, hasEarlierListing: true }), true);
  // No data of its own yet, but an earlier listing would stand in: stale.
  assert.equal(listingIsStale({ isPlaceholderData: false, hasOwnData: false, isError: false, hasEarlierListing: true }), true);
  // The requested folder's own listing: current.
  assert.equal(listingIsStale({ isPlaceholderData: false, hasOwnData: true, isError: false, hasEarlierListing: true }), false);
  // First load with nothing to show: the first-load spinner handles it.
  assert.equal(listingIsStale({ isPlaceholderData: false, hasOwnData: false, isError: false, hasEarlierListing: false }), false);
  // A failed request keeps its own error view and recovery.
  assert.equal(listingIsStale({ isPlaceholderData: true, hasOwnData: false, isError: true, hasEarlierListing: true }), false);
});

test("the loading text names the folder being opened", () => {
  const sep = "\\";
  assert.equal(openingFolderText(["C:", "data", "Run_24"].join(sep)), "Opening Run_24…");
  assert.equal(openingFolderText(["", "", "nas", "share", "exports", ""].join(sep)), "Opening exports…");
  assert.equal(openingFolderText("C:/data/Run_24/"), "Opening Run_24…");
  assert.equal(openingFolderText(null), "Opening folder…");
});

test("a folder that opens within half a second never shows the opening spinner", () => {
  assert.equal(OPENING_FOLDER_NOTICE_DELAY_MS, 500);
});

test("review L5 / Spec 131 F5: Quick access shows a placeholder of the final size while loading", async () => {
  const { QUICK_ACCESS_PLACEHOLDER_ROWS, showQuickAccessPlaceholder } = await import("../src/importListingPolicy.ts");
  // Cold open: nothing has arrived yet.
  assert.equal(showQuickAccessPlaceholder(false, false), true);
  // Either answer brings the real entries, and the placeholder goes.
  assert.equal(showQuickAccessPlaceholder(true, false), false);
  assert.equal(showQuickAccessPlaceholder(false, true), false);
  assert.equal(QUICK_ACCESS_PLACEHOLDER_ROWS, 4, "the four standard shortcuts");
  const { readFileSync } = await import("node:fs");
  const picker = readFileSync(new URL("../src/components/ImportFilesystemPickerModal.tsx", import.meta.url), "utf8");
  const placeholder = picker.slice(picker.indexOf("showQuickAccessPlaceholder(Boolean(browseData)"));
  assert.ok(placeholder.length > 0, "the picker renders the placeholder from this policy");
  const end = placeholder.indexOf("{([\"quick\", \"pinned\", \"recent\"]");
  assert.ok(end > 0, "the placeholder comes before the real sections");
  const block = placeholder.slice(0, end);
  assert.match(block, /Quick access/);
  assert.match(block, /QUICK_ACCESS_PLACEHOLDER_ROWS/);
  assert.match(block, /<Skeleton h=\{26\}/, "each row is the height of a shortcut");
});
