import assert from "node:assert/strict";
import { test } from "node:test";

import {
  THUMBNAIL_MEMORY_LIMIT,
  forgetThumbnails,
  lastThumbnail,
  rememberThumbnail,
  thumbnailMemoryKey,
} from "../src/features/analyses/editor/artifacts/thumbnailMemory.ts";

test("a card keeps the last thumbnail it showed (Spec 132.6 D3)", () => {
  forgetThumbnails();
  const key = thumbnailMemoryKey(1, "plot-a");
  assert.equal(lastThumbnail(key), null);
  rememberThumbnail(key, "data:image/png;base64,old");
  rememberThumbnail(key, "data:image/png;base64,new");
  assert.equal(lastThumbnail(key), "data:image/png;base64,new");
  assert.equal(lastThumbnail(thumbnailMemoryKey(2, "plot-a")), null);
});

test("the memory is bounded and drops the least recently shown first", () => {
  forgetThumbnails();
  for (let index = 0; index < THUMBNAIL_MEMORY_LIMIT; index += 1) {
    rememberThumbnail(thumbnailMemoryKey(1, `plot-${index}`), `image-${index}`);
  }
  // Showing plot-0 again makes it the most recent.
  rememberThumbnail(thumbnailMemoryKey(1, "plot-0"), "image-0b");
  rememberThumbnail(thumbnailMemoryKey(1, "one-more"), "image-more");
  assert.equal(lastThumbnail(thumbnailMemoryKey(1, "plot-0")), "image-0b");
  assert.equal(lastThumbnail(thumbnailMemoryKey(1, "plot-1")), null);
  assert.equal(lastThumbnail(thumbnailMemoryKey(1, "one-more")), "image-more");
  forgetThumbnails();
});
