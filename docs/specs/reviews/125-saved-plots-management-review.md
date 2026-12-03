# 125 — Managing many saved plots: review 1

Independent read-only review of `main...3179421a` on `feature/saved-plots-management`
(2026-12-03). No data-loss or corruption path was found in the saved-plot logic: batch delete,
apply-style and the open plot's clean/dirty state, the default preset groups (byte-identical to the
old preset application), the panel's selection and lazy thumbnails, and the ZIP format all read
correct. Four defects and some smaller points were found. All findings below were checked against
the code before acting; the resolution of each is recorded.

## Findings

### F1 — important — Undo was lost when clicked while the apply-style save was in flight

The Undo button hid its notification before calling the undo, which refuses while a save is
running. The yellow "try again" notice then had nothing left to retry.

**Resolved.** The undo returns whether it ran, and the notification is hidden only when it did.

### F2 — important — Batch export with no plot open on the tab used the wrong shape

With the empty workspace shown there is no plot to measure, so the view size was null and the
default "Current view" aspect gave a wide strip at screen scale, unlike the card's own export.

**Resolved.** `tabPlotViewSize` uses the plot on screen, else the last size measured on that tab,
else the empty workspace's width minus the card's padding (25 px, measured against a card) and the
card's fixed plot height (Cycles 500, other families 470, Time/Capacity its layout height).

### F3 — important — Selection across tabs depended on the memory setting

The reviewer found that panels unmount on tab change, so the D2 promise (as amended in stage 3)
that a tab keeps its selection did not hold. Checked: with "keep mounted" the retained, frozen tab
does keep its panel and selection; without it the panel unmounts and loses them. Either way the
behaviour depended on an unrelated setting.

**Resolved.** The editor mounts a new Saved plots panel on every visit to a tab, so selection and
filter always start empty. D2 is restored to "cleared when the tab changes". The now-dead reset
effect in the panel was removed.

### F4 — important — SVG exports changed their nominal size

The shared `renderPlotImage` drew SVG without `scale`, so the file's `width`/`height` became the
layout size (for example 495 px) instead of the export size, and opened smaller in other programs
than in released versions.

**Resolved.** SVG passes `scale` again: verified `width="2000…" height="2020…"` with
`viewBox="0 0 495 500"`.

## Smaller points

- **Batch Time/Capacity fell back to overview data silently.** Resolved: a yellow notification
  names the plots whose image uses the on-screen detail, as the card does.
- **Time/Capacity full detail was fetched twice per plot.** Resolved: the preview builds from the
  overview (as the card's preview does) and only the export fetches full detail.
- **Undo restored `presentation.plot_styles` wholesale.** Resolved: Undo restores only the batch's
  tab style, and keeps a newer `modified_at` when the plot was saved again since (test added).
- **Undo after discarding the open plot's edits leaves its live style alone.** Accepted: the saved
  plots are restored and nothing is lost; the open plot keeps what the user now has.
- **Pre-existing: a confirmed delete could do nothing while a save was in flight**, and the panel
  then cleared the selection. Resolved: the dialog calls the current handler, a save in flight shows
  "Try deleting again", and the selection is kept when nothing was deleted.

## Verification after fixes

Type check clean; 1182/1182 node tests; in the in-app browser: selection cleared after leaving and
returning to Cycles, SVG nominal size restored, size estimate within 1 px of the card's plot.
