# 133 — Plot navigation, double-click editing and Cell adder columns

**Status:** Open. Not started. Implement after Spec 132 is closed and merged (one feature branch
at a time).
**Branch:** `feature/plot-navigation-and-cell-columns`, from `main` after Spec 132 merges.
**Version on completion:** the next alpha after Spec 132's last version (do not tag or publish).
**Source ideas:** `docs/future-improvements.md`, chosen by the owner on 2026-12-10:

| Part | Backlog idea |
|---|---|
| A | Richer columns and ordering in the Cell adder |
| B | Streamline the plot toolbar and navigation (the toolbar half) |
| C | Streamline the plot toolbar and navigation (the navigation half), extended with live panning |
| D | Click a plot element to edit its settings (as double-click) |

Read `AGENTS.md`, `docs/agent-knowledge/README.md`, `docs/agent-knowledge/visual-style-guide.md`
and `docs/agent-knowledge/state-and-performance.md` (Time/Capacity windows, zoom memory, the
Cell picker's covering index) first. Each backlog entry above holds more background; this spec
decides what it leaves open.

## Owner decisions (2026-12-10)

1. **Added, not Created.** The Cell adder's "Created" column is the date the Cell was registered
   in the database (`Cell.created_at`). It is renamed **Added**, shown by default, and the adder
   sorts by it, newest first, until the user picks another sort.
2. **Columns button** is an icon button with a "Columns" tooltip in the header cell above the
   checkbox column, left of "Cell". The checkbox column becomes slightly wider and its
   checkboxes are centred.
3. **Double-click edits.** Double-clicking a plot element opens its settings. Double-clicking a
   series (or its legend entry) opens the series editor with that series already selected.
4. **Live panning.** Shift + drag pans with the data drawn as the plot moves, not only after the
   mouse is released. The app replaces Plotly's own pan to do this.
5. **Not in Cycle-aligned.** Time/Capacity plots in **Cycle-aligned** time (and **Consecutive**
   capacity, which works the same way) keep today's behaviour: panning moves only within what is
   drawn, and the cycle slider loads other cycles. Each Cell there has its own origin at its
   first selected cycle, so data beyond the edge would mean "more cycles" with a different shift
   per Cell; the earlier buffered-panning attempt (`timeCapacityPanningEnabled()`, switched off)
   failed on exactly this.
6. **Alt + drag** pans along one direction only, locked to the direction of the first movement.

Decisions made in this spec (the owner may override them in review):

7. **Mouse wheel.** On the main analysis plot the plain wheel zooms, centred on the pointer:
   over the plot area both axes, over the x-axis tick labels only x, over a y-axis only that
   y-axis. Small plots that live in scrolling lists (Cell previews, import previews) keep the
   wheel for page scrolling and zoom only with Ctrl + wheel, with a brief "Ctrl + wheel to zoom"
   hint on a plain wheel over the plot. Ctrl + wheel never zooms the whole app page.
8. **Double-click on empty plot area** keeps resetting the zoom, as Plotly does today.
9. Navigation is **display only**. Nothing here changes stored results, caches or scientific
   values; `CALC_VERSION` is not bumped and golden analysis tests stay unchanged.
10. Portable HTML reports and saved-plot thumbnails are out of scope; they keep their current
    behaviour.

## Part A — Columns in the Cell adder

**Where:** the Cell picker table in `AnalysisEditor.tsx` (`renderCellSortHeader`,
`CELL_PICKER_SELECTION_COLUMN_WIDTH`, about line 2655) and the picker endpoint in
`backend/app/routers/library.py` (`_cell_picker_source_summaries`).

**Design.**
- Rename **Created** to **Added** (same field). Default sort: Added, newest first.
- Default visible columns: Cell, Cycles, Max mAh/g, Added, Last modified (today's set).
- A **Columns** icon button (Tabler columns icon, tooltip "Columns") in the header cell above
  the checkboxes opens a compact menu of checkboxes, one per optional column, plus **Reset to
  default**. Cell is always shown. The choice is remembered per user (local preference, like
  the other picker widths), not per analysis.
- Every visible column keeps the current sort, filter and resize behaviour.
- **Optional columns**, all from data the database already stores, with no source file or
  Parquet read per row:
  - Active mass and Nominal capacity (effective values, as the Cell Database shows them);
  - Sources (number of source files);
  - File type (Neware, BioLogic, Maccor, Excel; several when mixed);
  - Instrument and Channel (from the tail source's header fields);
  - Barcode;
  - Test start (the first source's recorded start time);
  - Folder and Replicate group (names; several joined when the Cell is in more than one);
  - Analyses (how many analyses use the Cell; the backlog's "already used elsewhere");
  - Notes (first line, truncated).
- **Performance rule.** The picker's query plan stays on its covering index (Spec 128.1,
  migration 0009). Optional columns are fetched only when shown, in one batched query per
  column set, never per row. Measure the picker's first page on a disposable synthetic
  library of at least 5,000 Cells with every optional column on, before and after; the default
  column set must not get slower.

**Out of scope:** columns that need cycle data (first-cycle capacity, retention, average
Coulombic efficiency). Record them in the backlog if they would be useful.

## Part B — A simpler plot toolbar

**Where:** each family card's Plotly `config` (for example `TimeCapacityPlotCard.tsx` about
line 3288, `CyclePlotCard.tsx`) and the shared `components/Plot.tsx` wrapper. Put the toolbar
definition in one shared module under `features/analyses/editor/plotting/` so every analysis
plot uses the same set.

**Design.**
- Remove **lasso select**, **box select** and Plotly's **download as PNG**. The app's own image
  export stays. Ctrl + drag point selection in Cycles is the app's own code and is unaffected.
- Replace **Home** and **Autoscale** with two actions:
  - **Back to my axis ranges**, shown only when the plot has manually set axis ranges;
  - **Fit to data**, which autoscales to the data without changing or discarding those ranges.
- Keep Zoom (box zoom, the default drag), Pan, Zoom in and Zoom out. Keep family-specific
  buttons that exist today (Time/Capacity's grid toggle and fit-y). Tooltips name the shortcuts
  ("Pan — or Shift + drag").
- Both reset actions follow the zoom memory rules (Spec 123 zoom scope, `zoomArmLatch.ts`): a
  reset is not a user zoom to remember, and saved plot ranges are never overwritten by it.
- Icons, tooltips and placement follow the visual style guide; the toolbar keeps showing on
  hover as today.

## Part C — Live panning, wheel zoom and axis-locked panning

**Where:** a shared navigation module used by `components/Plot.tsx`, with the Time/Capacity
window loading in `families/time-capacity/` (`timeCapacityViewportBuffer.ts`, the default
window of Spec 122, refinement).

**Design.**
- **Own pan handler.** Shift + drag (and the Pan tool) is handled by the app instead of Plotly,
  so the plot redraws while it moves. Updates are throttled to the display frame rate with
  latest-wins; a frame that cannot be drawn in time is skipped, never queued.
- **Plots whose data is all in the browser** (Cycles, DCIR, Rate capability, Chargeability,
  Steps, Time/Capacity overlap modes): panning only redraws.
- **Continuous Time/Capacity:** the app keeps a margin of data loaded on each side of the view
  (start with one view width per side) so a pan shows data at once, and requests more, with
  latest-wins, as the view nears the edge of what is loaded. While a farther region loads, the
  plot shows what it has; it never shows stale data as if it were current (Spec 123's stale-plot
  rule). The same loading serves wheel zoom-out.
- **Cycle-aligned and Consecutive capacity:** today's behaviour (decision 5).
- **Wheel zoom** as in decision 7, centred on the pointer, using the same redraw path. With two
  y-axes, wheel over the plot area zooms x and both y-axes; over one y-axis only that axis.
- **Alt + drag** pans along x or y only, chosen by the first few pixels of movement.
- Pan, wheel zoom and Alt + drag count as user zooms for the zoom memory, exactly as a box zoom
  does today.

**Performance targets**, measured with a script under `scripts/` on a disposable synthetic
analysis (a Continuous Time/Capacity plot of 72 Cells and a Cycles plot of 72 Cells): during a
two-second pan, the median frame under 33 ms and no frame over 100 ms on the development
machine, and no blank region visible for more than 250 ms in Continuous Time/Capacity. Report
the numbers; if a target is missed, report why and what was tried rather than weakening it.

## Part D — Double-click a plot element to edit it

**Where:** `components/Plot.tsx` (Plotly events), `plotting/PlotStylePanel.tsx` (sections
`reference_lines`, `lines`, `axes`, `fonts`, `frame`, `legend`) and
`plotting/SeriesStyleModal.tsx` (the series editor).

**Design.**
- Double-click targets and where they open:
  - plot title → the section holding the title settings;
  - an axis, its title or its tick labels → **Axes**, at that axis;
  - legend background → **Legend**;
  - a series or its legend entry → the **series editor** with that series selected;
  - a reference line or its label → **Reference lines**, at that line;
  - empty plot area → resets the zoom (decision 8).
- A hovered target that can be double-clicked shows a light outline. The opened element gets a
  rectangle around it while its settings are open. Neither outline ever appears in exported
  images, thumbnails or portable reports.
- Escape, a click on empty space or closing the panel clears the selection. If the settings
  panel is collapsed, it opens.
- **Cycles:** the first click of a double-click must not leave a point selected or open the
  cycle point inspector. A single click keeps selecting points as today.
- Keyboard and accessibility: every target is also reachable from the settings panel as today;
  double-click is a shortcut, never the only way.

## Out of scope

- Portable HTML reports and saved-plot thumbnails (decision 10).
- Cycle-data columns in the Cell adder (Part A).
- Selecting plot points to inspect raw data (a separate backlog idea); Part B must not remove
  anything it would need.
- Live panning in Cycle-aligned mode.

## Verification

- **Part A:** backend tests for each optional column (values, batching, no per-row query) and
  that the default query still uses the covering index; frontend policy tests for column
  visibility, its stored preference and Reset; the 5,000-Cell before/after timing.
- **Part B:** a test that every analysis plot's config comes from the shared toolbar module;
  policy tests for the two reset actions against manual ranges and zoom memory.
- **Part C:** policy tests for pan direction locking, wheel target (plot area, x axis, y axis),
  the Cycle-aligned exclusion and the Time/Capacity margin requests (latest-wins, no stale data);
  the frame-time script's before/after numbers.
- **Part D:** policy tests mapping each target to its section; the Cycles single- versus
  double-click rule; outlines absent from exports.
- **Browser:** exercise every visible change in the in-app browser at desktop width, through the
  Vite dev server with `VITE_BACKEND_PORT` and a disposable `CELLXPLORER_DATA` (never the built
  frontend on another port, never the owner's library). Build a before/after page at
  `tmp/spec-133-before-after/index.html`, with screenshots per part and a short screen recording
  or frame strip for live panning.
- Golden analysis tests unchanged. Full `python scripts\preflight.py` with the exact result
  reported. No test removed or weakened.
- **Review cycle:** one commit and pushed checkpoint per part, in the order A, B, C, D. After
  Part D, an independent review on Opus 5.5 at extra-high effort over
  `main...feature/plot-navigation-and-cell-columns` with this spec's path (not the implementer's
  conclusions), recorded in `docs/specs/reviews/133-plot-navigation-and-cell-adder-columns-review.md`.
  Fix high findings and medium findings within this spec's scope; collect out-of-scope mediums
  and all lows for the owner. Screenshots only after the high findings are clean. Do not merge to
  `main` without the owner.
- Update the visual style guide (toolbar, wheel and double-click conventions),
  `state-and-performance.md` (live panning and the Time/Capacity margin), the AGENTS.md tree for
  new files, `CHANGELOG.md` and every version declaration. Mark the three backlog entries as
  promoted to this spec in `docs/future-improvements.md`.

## Decisions taken during implementation

(None yet.)
