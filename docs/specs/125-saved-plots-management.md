# 125 — Managing many saved plots

**Status:** Merged, including Revision 1 (header and selection layout); Revision 2 (preview failure reasons) on the branch; awaiting owner testing.
**Branch:** `feature/saved-plots-management`, from `main` at `859971b3`.
**Depends on:** 120 (series styles and the default-style resolver), 123 (full-detail image exports).
Read `docs/agent-knowledge/visual-style-guide.md` before any UI work, and the saved-plot and
autosave notes in `docs/agent-knowledge/state-and-performance.md` before touching
`AnalysisEditor.tsx`.

## Problem

The owner reported on 2026-12-03 that a colleague saved many plots in one analysis tab and the
Saved plots section became too long to navigate. The owner also reported two defects.

| # | Observed | Cause (from reading the code on `859971b3`) |
|---|---|---|
| P1 | The Saved plots list grows without limit, so finding a plot means scrolling the whole page. | `SavedPlotsPanel` renders every saved plot of the tab in a plain `Stack`. It also queues a thumbnail job for every plot, visible or not. |
| P2 | Plots can only be deleted or exported one at a time. | Every action is per card, and image export lives inside each open plot card. |
| P3 | Applying a style preset reset the CE overlay style the owner had set. | `applyPlotStylePreset` replaces the entire plot style with the preset's: CE colours, lines and markers, `series_overrides`, `series_rules`, palette, custom colours, titles, reference lines, legend and export settings. Only axis ranges and tick spacing can be kept (two checkboxes, off by default) and `series_order` is kept. |
| P4 | Applying a preset to set the axis-label size, tick-label size, border and grid "did nothing". The analysis had been imported from a portable report shared by a colleague. | Not explained by reading: the preset copies `tick_font_size`, `axis_title_size`, `show_grid` and the frame fields, and an imported analysis is an ordinary remapped analysis. To be reproduced (D5). |
| P5 | A PNG export at about 4000 px wide failed with an error. | Not yet reproduced. The width field has no upper limit; Chromium refuses canvases above 32 767 px a side or about 268 million pixels, and WebGL plots (Time/Capacity) are also bound by the GPU's maximum renderbuffer size. A failed full-detail fetch only falls back with a yellow notice, so a red error comes from drawing or saving the image (D9). |

## Owner decisions (2026-12-03)

1. All of this is one spec on one branch.
2. Preset behaviour must not change for existing users unless it is wrong. Applying a preset keeps
   today's result by default: everything is applied except axis ranges and tick spacing. The user
   can untick groups to apply less.
3. Many images are exported as one ZIP file (recommended and accepted), not a self-extracting
   archive.
4. "Apply style to selected" copies chosen style groups from a preset or from the open plot. There
   is no multi-plot edit panel with mixed values.

## Design

### D1 — A bounded, scrollable Saved plots list (P1)

- The Saved plots header (title, count, Save new plot, and the selection bar of D2) stays fixed.
  The card list below it scrolls inside the panel.
- The list's maximum height shows four and a half cards, so the cut card shows there is more. With
  five plots or fewer the list has no inner scroll and looks as today.
- Opening a plot scrolls its card into view inside the list (nearest edge, no page jump).
- Thumbnails are generated only for cards that are in, or within one card of, the visible part of
  the list. Today's priority for the open plot is kept. Cached thumbnails still show immediately.
- With more than eight plots in the tab, a name filter appears in the header. It filters by name,
  subtitle and description, case-insensitive, and is cleared when the tab changes.

### D2 — Selecting plots (P2)

- Each card gets a checkbox on its left. The header gets a select-all checkbox, indeterminate when
  some but not all of the shown cards are selected. Select-all acts on the cards the filter shows.
- Clicking the card body still opens the plot. Only the checkbox toggles selection. Shift-click on
  a checkbox selects the range from the last clicked checkbox, using the same rule as the import
  browser.
- Selection is per tab and is cleared when the tab changes or when the selected plots disappear.
  The editor mounts a new Saved plots panel on every visit to a tab, because a retained (frozen)
  tab would otherwise keep its selection and an unretained one would lose it.
- When at least one plot is selected, the header shows "N selected", then **Export images**,
  **Apply style**, **Delete** and a **Clear selection** control. The Save new plot button stays.

### D3 — Deleting several plots (P2)

- Delete opens a confirmation: "Delete N saved plots?", a list of their names (scrollable after
  eight), and "This cannot be undone." The buttons are **No** and **Delete**; **No** has focus, so
  Enter or Escape cancels. The existing single-plot delete gets the same focus.
- If the open plot is among them and has unsaved edits, the dialog says "The open plot … has
  unsaved changes, which will be lost."
- Deleting follows today's single-delete rule: if the open plot is deleted, the workspace moves to
  the first remaining saved plot of the tab, or to the empty state when none remains. The deletion
  is one spec save, not N.

### D4 — Style groups for presets (P3)

Every `PlotStyle` field belongs to exactly one group. A test enumerates the default style's fields
(including the nested axis fields) and fails when a field is in no group or in two.

| Group | Fields | Applied by default |
|---|---|---|
| Text sizes | tick, axis-title and legend font sizes | yes |
| Axes and frame | grid, zero line, frame, frame colour and width, tick marks, tick length and width, title and tick-label standoffs | yes |
| Backgrounds | plot and paper background | yes |
| Legend | every legend field | yes |
| Axis titles | x, y, y2 titles and the dormant per-tab `axis_scopes` | yes |
| Series appearance | palette, custom colours, line, markers, opacities, low-n styling, shading, CE overlay styling, `series_overrides`, `series_rules` | yes |
| Reference lines | reference lines | yes |
| Export settings | image and data export preferences | yes |
| Axis ranges | axis mode, min, max | no (today's "Apply ranges") |
| Tick spacing | tick mode, step, count | no (today's "Apply ticks") |

`series_order` is not a group: it stays as today (the plot's own order wins).

- The style panel's preset section shows the preset picker, then "Applies: everything except axis
  ranges and tick spacing" with a **Choose…** control that opens the group checklist. The two
  existing checkboxes become the last two rows of that checklist. With the default ticks the result
  is byte-identical to today's `applyPlotStylePreset`; a test proves this.
- The ticks reset to the defaults whenever the panel is opened, so a narrowed choice never applies
  silently later.

### D5 — Reproduce and fix "the preset did nothing" (P4)

Before changing presets, reproduce with isolated data: make an analysis, export it as a portable
report, import it, save a preset from another plot with different text sizes, grid and frame, and
apply it to a saved plot of the imported analysis. Check the live plot, the saved state after a
reload, and the thumbnail. Record the cause and the fix here. If it cannot be reproduced, record
exactly what was tried and ask the owner for the preset and the report.

**Result (2026-12-03, branch code, isolated data): not reproduced.** A Cycles analysis whose saved
plot still used the older shared `plot_style` (no per-tab style, as older shared analyses have) was
exported as a portable report with its Cells and imported back. A preset with tick labels 20,
axis titles 24, no grid and a 4 px frame was applied from the style panel to the imported saved
plot: the live plot changed at once (Plotly tick font 20, title 24, grid off), **Update** saved
`plot_styles.cycles` with those values, and they survived a reload. The same steps on the
original, not imported, analysis behaved the same. Asked the owner for the preset and the shared
report so the exact case can be replayed.

### D6 — Apply a style to selected plots (P2, P3)

**Apply style** opens a dialog:

- Source: a preset of this family, or "The open plot" when a plot of this tab is open.
- The D4 group checklist, with the same defaults.
- **Apply to N plots**.

It writes each selected saved plot's style for this tab with the same function as D4, in one spec
save. Thumbnails update through their normal signature change. If the open plot is a target, the
open view shows the new style at once and its existing unsaved edits stay unsaved edits on top. A
notification offers **Undo** for 15 seconds, which restores every target's previous style in one
save.

### D7 — A headless export figure for saved plots (P2)

Image export is built inside each plot card today. Batch export needs the same figure for plots
that are not open. One function per family builds the export figure from a saved plot's spec and
its computed result, using the builders the cards and thumbnails already use. Each card's own
export uses the same builders with the same arguments, and every image, single or batch, is drawn
by one function (`renderPlotImage`), so single and batch exports cannot drift. The node test runner
cannot import the `.tsx` card modules, so parity is checked in the browser instead: with equal
settings the batch PNG must be byte-identical to the card's own PNG.

Saved plots carry no on-screen zoom, so a batch image shows each plot as saved: its Manual axis
ranges, otherwise the full automatic extent. Time/Capacity plots fetch full-detail data per image
exactly as the single export does (Spec 123 D8). The layout reference size is the size of the
tab's plot area on screen, which is what a single export of the same plot uses, so the same
settings give the same image. Plots are rendered one at a time and the WebGL context of each render
is released before the next.

### D8 — Batch image export (P2)

**Export images** opens a dialog with the single export's controls (format PNG/SVG/PDF, aspect,
width, height, PPI, include title) and its preview. Under the preview, `‹ 2 / 7 ›` steps through
the selected plots; the arrows are buttons with labels, and the left and right arrow keys work
while the preview has focus.

- Settings start from the first selected plot's export settings and apply to every plot. A
  checkbox "Use each plot's own export settings" switches to the per-plot settings, and the preview
  then shows each plot's own size. The batch never writes its settings back into the plots.
- One plot gives one file, as today. Several give one ZIP named `<analysis> - <tab> plots.zip`
  containing `<plot name>.<ext>`; names are made safe for Windows and duplicates get ` (2)`,
  ` (3)`. The ZIP is written client-side with stored (uncompressed) entries; PNG, SVG and PDF need
  no recompression and no new dependency is added. Image sizes are not known before rendering, so
  the export stops with a message as soon as the rendered images pass 4 GB (no ZIP64), before
  anything is saved.
- If the open plot is among the selected and has unsaved edits, the dialog says that its saved
  version is exported.
- The ZIP goes through the normal download path, so it is one Save dialog, or one file in the
  default folder, and one entry in the download center.
- Progress shows "Rendering 3 of 7: <name>" with **Cancel**. Cancel stops after the current plot
  and saves nothing. If one plot fails, the others are still exported; the ZIP contains
  `export-errors.txt` and a notification names the failed plots.

### D9 — Large exports (P5)

Reproduce a PNG export at 4000 px and above on Cycles and Time/Capacity with several Cells, record
the error and fix its cause. Independently, before rendering, the export checks the requested
pixel size against the canvas limits and, for WebGL figures, the GPU's maximum renderbuffer size,
and says plainly what is too large and what the largest possible size is, instead of a generic
failure. The single and batch exports share this check.

**Result (2026-12-03, in-app browser, Chromium, isolated data): the owner's 4000 px failure was
not reproduced.** Cycles at 4000 × 4040 px (1.6 MB) and a stacked Time/Capacity WebGL plot at
4000 × 4834 px (1.9 MB, traces present) exported correctly. Two real defects were found instead:

- Above Chromium's canvas area limit (268 435 456 px) Plotly's `toImage` does not fail: it returns
  an empty image, which was saved as a broken PNG (16 000 and 20 000 px wide at a portrait shape;
  12 000 px was fine). Fixed: the size is checked before drawing, the width field turns red with
  "Too large to draw: … The largest width at this shape is N px", Download is disabled, and an empty
  result is reported instead of saved. The suggested largest width (15 403 × 17 425 px) draws.
- WebGL traces were drawn at twice the layout size and then scaled up, so large Time/Capacity PNGs
  had soft lines. They are now drawn at the export scale (Plotly's `plotGlPixelRatio`, 2–4, within
  the GPU's buffer limit), which is visibly sharper.

The desktop app (WebView2 with the GPU) may have lower limits than the in-app browser. Asked the
owner for the exact error text, tab and size to replay their case.

## Revision 1 — header and selection layout (owner feedback, 2026-12-04)

After testing the merged branch the owner asked for a quieter, aligned header. This revision
replaces the parts of D1 and D2 it contradicts.

- **Checkboxes** are 20 px with small (2 px) corners instead of 16 px round ones.
- **Checkbox column.** Each card's checkbox sits in a fixed-width column with a thin vertical line on
  its right. The header's select-all checkbox sits in a column of the same width and inset, with the
  same line, so it is exactly above the card checkboxes.
- **No selection row.** While plots are selected the header's subtitle reads "N of M selected"
  instead of the tab and count, and **Export images**, **Apply style** and **Delete** appear in the
  header, left of the save button.
- **Button style.** These actions use the analysis plot header's size (`xs`), as the style guide
  asks: Export images and Apply style `default`, Delete `light` red. The save button reads
  **Save as new plot**.
- **Clearing.** The separate clear-selection control is removed. The header checkbox clears the
  whole selection when anything is selected (also plots the filter hides); with nothing selected
  it selects every shown plot. It is checked when exactly the shown plots are selected, and
  indeterminate otherwise.
- **Save as new plot is hidden while plots are selected.** It saves the plot open in the editor,
  not the selection, so beside the selection actions it read as acting on them (owner decision,
  2026-12-04). Clearing the selection brings it back; the plot header's own save buttons stay.
- When the panel is narrow the actions wrap below the title rather than overflowing.

**Verified (2026-12-04, in-app browser, dark theme, 1440 and 1024 px):** header and card checkboxes
are both 20 px and line up within 0.3 px; with two plots selected the header reads "2 of 9
selected" and shows the three actions at the plot header's button size, without the save button; one click on the indeterminate
header checkbox clears the selection, the next selects all nine.

## Revision 2 — say why a plot cannot be previewed (owner report, 2026-12-04)

The owner saw "No preview: this plot has nothing to draw." for three Time/Capacity Estimated SOC
plots in the batch export dialog. The dialog showed that sentence both for a figure without traces
and for any error while building or drawing it, so the cause was hidden. It could not be reproduced
on isolated data: three charge-balance SOC plots (cycle windows 1–5, 1–all and 3–8, stacked, with
voltage, minutes/hours/days) all previewed and exported.

- The preview names the reason: a building or drawing error is shown with its message ("the plot
  could not be drawn. …") and logged to the console; a figure without traces says "this plot has
  nothing to draw", except an Estimated SOC plot with no calibrated shown sample, which says that no
  shown sample has an SOC calibration (the card asks for the calibration in that case).
- The export's `export-errors.txt` and notification carry the same reasons.
- If WebGL fails to draw a PNG preview or image, it is drawn again from the vector traces, which
  describe the same figure.

**Verified (2026-12-04, in-app browser, isolated data):** with three SOC plots, a working plot
previews; a simulated server error shows "No preview: the plot could not be drawn. Simulated server
failure"; a plot without calibration shows the calibration reason.

## Verification

- Node tests: group coverage and default equivalence (D4), group application, ZIP writer (a ZIP
  that Python's `zipfile` reads back byte-identically), unique file names, selection range policy,
  size-limit check. Figure parity (D7) in the browser: batch and card PNGs byte-identical.
- In-app browser at desktop width, isolated data: a tab with 12 saved plots (scroll, filter,
  lazy thumbnails, select all, shift range, batch delete with the open plot dirty, apply style with
  Undo, batch export of PNG/SVG/PDF to a ZIP whose contents are checked), and the D5 and D9
  reproductions.
- `python scripts\preflight.py`.

## Review document

Review document: [`reviews/125-saved-plots-management-review.md`](reviews/125-saved-plots-management-review.md).
