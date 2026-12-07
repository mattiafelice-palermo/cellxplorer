/**
 * Spec 129: the Load cells preview may ask for the voltage plot before the file's
 * inspection has prepared its cache (an NDAX the quick reader cannot read, for
 * example a split or auxiliary layout). The backend then answers 409
 * `continuation_cache_incomplete`. While the inspection is still running that
 * answer only means "not yet", and the preview keeps loading; the request runs
 * again once the inspection completes. It was drawn as "Voltage preview
 * unavailable" until the plot replaced it a few seconds later.
 */

const NOT_READY_CODE = "continuation_cache_incomplete";

/** True when `error` is the backend's "cache not prepared yet" answer. */
export function isPreviewNotReadyError(error: unknown): boolean {
  if (!error || typeof error !== "object") return false;
  const { status, detail } = error as { status?: unknown; detail?: unknown };
  return status === 409
    && typeof detail === "object" && detail !== null
    && (detail as { code?: unknown }).code === NOT_READY_CODE;
}

/** True while a "not ready" answer should show as loading rather than as an error. */
export function previewStillPreparing(error: unknown, inspectionComplete: boolean, inspectionFailed: boolean): boolean {
  return !inspectionComplete && !inspectionFailed && isPreviewNotReadyError(error);
}
