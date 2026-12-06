/**
 * Spec 129 H: the Load cells list draws only the listing of the folder the user asked
 * for. While a new folder loads, React Query keeps the previous listing as placeholder
 * data; drawing it made another folder flash before the right one appeared.
 */

export interface ListingState {
  /** The query's data comes from the previous request (React Query placeholder data). */
  isPlaceholderData: boolean;
  /** The current request has data of its own. */
  hasOwnData: boolean;
  /** The current request failed; the error view handles the last good listing. */
  isError: boolean;
  /** An earlier successful listing exists that would otherwise be drawn. */
  hasEarlierListing: boolean;
}

/** True while the listing on hand belongs to an earlier folder than the one requested. */
export function listingIsStale(state: ListingState): boolean {
  if (state.isError) return false;
  if (state.isPlaceholderData) return true;
  return !state.hasOwnData && state.hasEarlierListing;
}

/** "Opening Run_24…" for the loading state, from the requested path. */
export function openingFolderText(path: string | null | undefined): string {
  const name = (path ?? "").replace(/[\\/]+$/, "").split(/[\\/]/).pop();
  return name ? `Opening ${name}…` : "Opening folder…";
}
