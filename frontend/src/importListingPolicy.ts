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

/**
 * How long a folder may take to open before "Opening X…" and its spinner appear.
 * The list is empty meanwhile, and the new rows are drawn the moment they arrive:
 * a folder that opens faster never shows a spinner, and nothing waits for this delay.
 */
export const OPENING_FOLDER_NOTICE_DELAY_MS = 500;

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

/**
 * Spec 131 F5: on a cold first open neither the listing nor the navigation shortcuts
 * have arrived, and Quick access would be an empty box. A placeholder of the four
 * standard shortcuts holds its place until either answers.
 */
export const QUICK_ACCESS_PLACEHOLDER_ROWS = 4;

export function showQuickAccessPlaceholder(listingLoaded: boolean, navigationLoaded: boolean): boolean {
  return !listingLoaded && !navigationLoaded;
}
