/**
 * Spec 129 D: wording for the notice shown when the folder the import picker
 * remembered from the last visit did not answer, so the default folder opened.
 */
export type UnreachableFolderReason = "timeout" | "missing" | "not_a_folder" | "unreachable" | null;

export function importUnreachableFolderText(reason: UnreachableFolderReason): string {
  switch (reason) {
    case "timeout":
      return "The last folder you used did not respond within 3 seconds:";
    case "missing":
      return "The last folder you used no longer exists:";
    case "not_a_folder":
      return "The last location you used is no longer a folder:";
    default:
      return "The last folder you used could not be reached:";
  }
}
