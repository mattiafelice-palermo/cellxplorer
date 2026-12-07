import assert from "node:assert/strict";
import test from "node:test";

import { isPreviewNotReadyError, previewStillPreparing } from "../src/importPreviewReadiness.ts";

const notReady = { status: 409, detail: { code: "continuation_cache_incomplete", message: "The voltage preview is not ready" } };

test("only the backend's cache-not-ready answer counts as not ready", () => {
  assert.equal(isPreviewNotReadyError(notReady), true);
  assert.equal(isPreviewNotReadyError({ status: 409, detail: "The source changed while its preview was being prepared." }), false);
  assert.equal(isPreviewNotReadyError({ status: 409, detail: { code: "continuation_preview_failed" } }), false);
  assert.equal(isPreviewNotReadyError({ status: 500, detail: { code: "continuation_cache_incomplete" } }), false);
  assert.equal(isPreviewNotReadyError(new Error("boom")), false);
  assert.equal(isPreviewNotReadyError(null), false);
});

test("a not-ready answer keeps the preview loading only while the inspection runs", () => {
  assert.equal(previewStillPreparing(notReady, false, false), true);
  // Once the inspection is complete, the request runs again; a not-ready answer then is a real error.
  assert.equal(previewStillPreparing(notReady, true, false), false);
  // A failed inspection shows its own error.
  assert.equal(previewStillPreparing(notReady, false, true), false);
  assert.equal(previewStillPreparing(new Error("boom"), false, false), false);
});
