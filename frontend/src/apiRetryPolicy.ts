export function isTransientApiError(error: unknown): boolean {
  // An analysis deadline already allows for slow work. Repeating it under
  // the startup connection policy can hide the Retry action for an hour.
  if (error instanceof Error && error.name === "TimeoutError") return false;
  if (
    typeof error !== "object" ||
    error === null ||
    !("status" in error) ||
    typeof error.status !== "number"
  ) {
    return true;
  }
  return (
    error.status === 408 ||
    error.status === 425 ||
    error.status === 429 ||
    error.status >= 500
  );
}
