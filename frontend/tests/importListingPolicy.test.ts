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
