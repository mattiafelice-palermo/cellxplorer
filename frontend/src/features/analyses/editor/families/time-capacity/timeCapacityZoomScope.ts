// Spec 123 D3: which selection changes reset a Time/Capacity zoom.
//
// Adding or removing a sample changes what the plot is about, so a remembered
// zoom and Plotly's `uirevision` start over. Hiding a sample (a Cell exclusion,
// a hidden replicate group or series) is only visibility: it keeps the user's
// zoom and refits Auto axes through the wrapper's visibility relayout.

export interface ZoomScopeSelection {
  entries: readonly { kind?: unknown; ref_id?: unknown }[];
}

/**
 * A stable text identity of the plotted samples, ignoring what is hidden and
 * how a sample is labelled (review 2, G2: a rename is not a new sample).
 */
export function sampleMembershipSignature(selection: ZoomScopeSelection): string {
  return JSON.stringify(selection.entries.map((entry) => `${String(entry.kind)}:${String(entry.ref_id)}`));
}

/**
 * Review 2, G1: the visibility fit for Auto axes, without any axis that holds
 * the user's zoom or a retained viewport. A mouse zoom lives in zoom memory, not
 * always in the declarative layout, so hiding a sample must not refit it.
 * Manual axes never appear in the fit. The layout is deliberately not consulted:
 * Plotly writes its computed `range` back into the layout object it receives,
 * so a range there does not mean the user fixed the axis.
 */
export function autoFitForUnheldAxes(
  update: Readonly<Record<string, unknown>>,
  heldAxes: ReadonlySet<string>,
): Record<string, unknown> {
  return Object.fromEntries(Object.entries(update).filter(([key]) => !heldAxes.has(key.split(".")[0])));
}
