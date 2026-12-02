// Spec 123 D3: which selection changes reset a Time/Capacity zoom.
//
// Adding or removing a sample changes what the plot is about, so a remembered
// zoom and Plotly's `uirevision` start over. Hiding a sample (a Cell exclusion,
// a hidden replicate group or series) is only visibility: it keeps the user's
// zoom and refits Auto axes through the wrapper's visibility relayout.

export interface ZoomScopeSelection {
  entries: readonly unknown[];
}

/** A stable text identity of the plotted samples, ignoring what is hidden. */
export function sampleMembershipSignature(selection: ZoomScopeSelection): string {
  return JSON.stringify(selection.entries);
}
