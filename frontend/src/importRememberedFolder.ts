/**
 * Spec 129 D: wording for the notice shown when the folder the import picker
 * remembered from the last visit did not answer, so the default folder opened.
 */
export type UnreachableFolderReason =
  | "timeout" | "missing" | "not_a_folder" | "unreachable"
  // Spec 129.1 A: the folder answered but could not be listed.
  | "unlisted" | "start_unlisted"
  | null;

export function importUnreachableFolderText(reason: UnreachableFolderReason): string {
  switch (reason) {
    case "timeout":
      return "The last folder you used did not respond within 3 seconds:";
    case "missing":
      return "The last folder you used no longer exists:";
    case "not_a_folder":
      return "The last location you used is no longer a folder:";
    case "unlisted":
      return "The last folder you used could not be opened:";
    case "start_unlisted":
      return "The starting folder could not be opened:";
    default:
      return "The last folder you used could not be reached:";
  }
}

/** After a Retry that failed again; matches the reason shown. */
export function importStillUnreachableText(reason: UnreachableFolderReason): string {
  switch (reason) {
    case "missing":
      return "Still not found.";
    case "not_a_folder":
      return "Still not a folder.";
    case "unlisted":
    case "start_unlisted":
      return "Still could not be opened.";
    default:
      return "Still not reachable.";
  }
}

/**
 * Spec 129.1 A: what to do when a folder listing fails. The folder Load cells
 * opens by itself never ends in the red error: a named folder falls back to
 * the default folder with the orange notice, and the default folder itself is
 * retried while the backend has not answered (just after launch). The red
 * panel stays for folders the user opened.
 */
export const START_FOLDER_RETRIES = 2;
export const START_FOLDER_RETRY_DELAY_MS = 1000;
export type StartFolderFailureAction = "fall_back" | "retry" | "show";

export function startFolderFailureAction({ automatic, path, status, retries }: {
  /** The listing is the one the dialog opened by itself, not a user navigation. */
  automatic: boolean;
  /** The folder that failed; null is the default folder. */
  path: string | null;
  /** HTTP status of the failure; undefined when the backend did not answer. */
  status: number | undefined;
  /** Automatic retries of the default folder made so far. */
  retries: number;
}): StartFolderFailureAction {
  if (!automatic) return "show";
  if (path) return "fall_back";
  const noAnswer = status === undefined || status >= 500;
  return noAnswer && retries < START_FOLDER_RETRIES ? "retry" : "show";
}
