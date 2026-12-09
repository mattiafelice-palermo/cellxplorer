import type { ImportPathBreadcrumb } from "./importPathBreadcrumbs.ts";

/**
 * Spec 131 C: the Load cells address bar keeps the END of a path visible and
 * folds the start into "…" when space is short. Widths are estimated in
 * characters from the bar's measured width; the bar also scrolls to its end,
 * so an underestimate never hides the current folder.
 */

/** Generous average width of a 14 px UI character, so the estimate errs towards folding. */
export const IMPORT_PATH_CHAR_PX = 8;
/** A crumb label is capped at 240 px by its button style. */
const MAX_LABEL_CHARS = 30;
/** Button padding (6 px each side) of one crumb, in characters. */
const CRUMB_PADDING_CHARS = 2;
/** The "›" separator and its gaps, in characters. */
const SEPARATOR_CHARS = 2;
/** The "…" button and its separator, in characters. */
const ELLIPSIS_CHARS = 5;

export type ImportPathDisplay = {
  /** Leading crumbs folded into "…"; empty when the whole path fits. */
  hidden: ImportPathBreadcrumb[];
  /** Trailing crumbs shown after "…"; always includes the current folder. */
  shown: ImportPathBreadcrumb[];
};

export function importPathCharBudget(widthPx: number): number {
  if (!Number.isFinite(widthPx) || widthPx <= 0) return Number.POSITIVE_INFINITY;
  return Math.floor(widthPx / IMPORT_PATH_CHAR_PX);
}

function crumbChars(crumb: ImportPathBreadcrumb): number {
  return Math.min(crumb.label.length, MAX_LABEL_CHARS) + CRUMB_PADDING_CHARS;
}

/**
 * Fold leading crumbs until the rest fits `budgetChars`. The current folder
 * is always shown, even alone over budget (its label then ends in an ellipsis).
 */
export function truncateImportPathBreadcrumbs(
  breadcrumbs: readonly ImportPathBreadcrumb[],
  budgetChars: number,
): ImportPathDisplay {
  const total = breadcrumbs.reduce((sum, crumb, index) => sum + crumbChars(crumb) + (index ? SEPARATOR_CHARS : 0), 0);
  if (total <= budgetChars || breadcrumbs.length <= 1) return { hidden: [], shown: [...breadcrumbs] };
  let used = ELLIPSIS_CHARS;
  let first = breadcrumbs.length;
  while (first > 0) {
    const cost = crumbChars(breadcrumbs[first - 1]) + (first < breadcrumbs.length ? SEPARATOR_CHARS : 0);
    if (first < breadcrumbs.length && used + cost > budgetChars) break;
    used += cost;
    first -= 1;
  }
  return { hidden: breadcrumbs.slice(0, first), shown: breadcrumbs.slice(first) };
}

/** Where the caret goes when editing starts: the end, the part users change. */
export function importPathEditCaret(value: string): { start: number; end: number } {
  return { start: value.length, end: value.length };
}

/** Focus the path field with the caret at the end and the end scrolled into view. */
export function placeImportPathCaretAtEnd(input: HTMLInputElement): void {
  const { start, end } = importPathEditCaret(input.value);
  input.focus();
  input.setSelectionRange(start, end);
  input.scrollLeft = input.scrollWidth;
}
