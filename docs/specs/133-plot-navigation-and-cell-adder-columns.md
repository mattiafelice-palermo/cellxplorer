# 133 — Plot navigation, double-click editing, Cell adder columns and sample folders

**Status:** Implemented (Parts A–E, 0.29.0-alpha.80) and merged to main on 2026-12-11 after the
review rounds and a passing preflight. Review document:
[`reviews/133-plot-navigation-and-cell-adder-columns-review.md`](reviews/133-plot-navigation-and-cell-adder-columns-review.md).
**Branch:** `feature/plot-navigation-and-cell-columns`, from `main` after Spec 132 merges.
**Version on completion:** the next alpha after Spec 132's last version (do not tag or publish).
**Source ideas:** `docs/future-improvements.md`, chosen by the owner on 2026-12-10:

| Part | Backlog idea |
|---|---|
| A | Richer columns and ordering in the Cell adder |
| B | Streamline the plot toolbar and navigation (the toolbar half) |
| C | Streamline the plot toolbar and navigation (the navigation half), extended with live panning |
| D | Click a plot element to edit its settings (as double-click) |
| E | Folders in Analysis samples (owner's request, 2026-12-10; not in the backlog) |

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
7. **Sample folders stay in the samples panel.** Folders organise one analysis's sample list
   only. They change no plot: no legend sections and no colour per folder in this spec.

Decisions made in this spec (the owner may override them in review):

8. **Mouse wheel.** On the main analysis plot the plain wheel zooms, centred on the pointer:
   over the plot area both axes, over the x-axis tick labels only x, over a y-axis only that
   y-axis. Small plots that live in scrolling lists (Cell previews, import previews) keep the
   wheel for page scrolling and zoom only with Ctrl + wheel, with a brief "Ctrl + wheel to zoom"
   hint on a plain wheel over the plot. Ctrl + wheel never zooms the whole app page.
9. **Double-click on empty plot area** keeps resetting the zoom, as Plotly does today.
10. Navigation is **display only**. Nothing here changes stored results, caches or scientific
   values; `CALC_VERSION` is not bumped and golden analysis tests stay unchanged.
11. Portable HTML reports and saved-plot thumbnails keep their current plot behaviour; the
    navigation of Parts B–D is not added to them. Part E's folders are still carried through a
    portable export and import.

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
- **Wheel zoom** as in decision 8, centred on the pointer, using the same redraw path. With two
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
  - empty plot area → resets the zoom (decision 9).
- A hovered target that can be double-clicked shows a light outline. The opened element gets a
  rectangle around it while its settings are open. Neither outline ever appears in exported
  images, thumbnails or portable reports.
- Escape, a click on empty space or closing the panel clears the selection. If the settings
  panel is collapsed, it opens.
- **Cycles:** the first click of a double-click must not leave a point selected or open the
  cycle point inspector. A single click keeps selecting points as today.
- Keyboard and accessibility: every target is also reachable from the settings panel as today;
  double-click is a shortcut, never the only way.

## Part E — Folders in Analysis samples

**Why.** An analysis with many Cells becomes a long flat list in the **Analysis samples** panel.
Folders let the user organise that list, for example by chemistry, batch or test condition.

**Where:** `SamplePanelView` in `AnalysisEditor.tsx` (about lines 3191–3877) and its DCIR-only
list helpers in `families/dcir/dcirSampleListPolicy.ts`; the spec normalizer `normalizeSpec`;
colour slots in `plotting/colorSlots.ts`; portable export and import in
`backend/app/services/portable_analysis.py` (`_remap_spec`); MCP `get_analysis` in
`mcp_discovery.py`; deletion clean-up in `analysis_usage.py`.

**Storage.**
- Folders live in a new top-level key of the analysis spec, beside `color_slots` and **outside
  `selection`**: the whole `selection` dict is part of the scientific cache identity
  (`analysis_cache.py`, `_scientific_spec`), so anything placed there would recalculate every
  plot. Suggested shape: `sample_folders: { folders: [{ id, name, collapsed }], order: [...] }`,
  where `order` is the panel's display order of folder and sample keys (`f<id>`, `c<id>`,
  `g<id>`, the keys `colorSlots.ts` already uses) and each folder lists its member keys.
- `selection.entries` keeps its order and meaning. Moving or reordering samples in the panel
  never reorders it, so results, caches and existing colours do not change.
- No database migration (the spec is a JSON column). Old analyses without the key show today's
  flat list. Bump `SPEC_VERSION` only if the portable import guard needs it to refuse the new key
  in an older app; record the choice.

**Design.**
- **Folders:** New folder, rename, collapse or expand, and a count of what is inside. One level
  only: no folder inside a folder. Deleting a folder moves its samples back to the top level and
  never removes them from the analysis.
- **Moving samples in:** drag a sample onto a folder, or select several and choose **Move to
  folder** (with **New folder…** in that menu). **Remove from folder** returns a sample to the
  top level.
- **Search, select and bulk actions on every tab.** Today's DCIR-only search, selection mode
  (checkboxes, Shift range, select all) and bulk Show / Hide / Delete apply to every tab, and
  include Move to folder. Search shows matching samples inside their folders, opening them.
- **One eye per folder** shows or hides all its samples in the current plot, using the existing
  per-plot visibility (exclusions and hidden replicate groups), so each saved plot keeps its own
  choice. When only some members are hidden, the folder's eye shows a mixed state.
- **Order by dragging** samples and folders in the panel. It changes only `sample_folders.order`.
- **Replicate groups** can be put in a folder like a Cell; their member rows stay nested under
  them as today.
- **Many samples:** collapsed folders render nothing inside. If a 500-sample analysis is slow to
  open or scroll in the panel, render only the visible rows; measure on a disposable synthetic
  analysis and report the numbers.
- **Everything else keeps working:**
  - new samples land at the top level, at the end of the display order;
  - removing a sample, or deleting its Cell or replicate group from the library, removes its
    key from folders and order (`analysis_usage.py`); an empty folder stays until deleted;
  - portable export keeps `sample_folders`, and import remaps its keys with the same id map as
    `color_slots`;
  - MCP `get_analysis` reports each sample's folder name (respecting the access scope and
    hidden names of Spec 126.14), and tools that add samples leave them at the top level.

**Out of scope:** folders affecting plots (legend sections or colours per folder, decision 7);
nested folders; folders shared between analyses (that is what replicate groups and library
folders are for).

## Out of scope

- Plot navigation in portable HTML reports and saved-plot thumbnails (decision 11).
- Cycle-data columns in the Cell adder (Part A).
- Selecting plot points to inspect raw data (a separate backlog idea); Part B must not remove
  anything it would need.
- Live panning in Cycle-aligned mode.
- Folders that change plots, nested folders, or folders shared between analyses (Part E).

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
- **Part E:** policy tests for folder create, rename, delete (samples return to the top level),
  move, reorder and the folder eye's mixed state; a test that panel moves and reorders leave
  `selection.entries`, colour slots and the analysis cache key unchanged; backend tests for
  deletion clean-up, portable export and import remapping, and MCP `get_analysis` folder names
  under access scope; the 500-sample panel timing.
- **Browser:** exercise every visible change in the in-app browser at desktop width, through the
  Vite dev server with `VITE_BACKEND_PORT` and a disposable `CELLXPLORER_DATA` (never the built
  frontend on another port, never the owner's library). Build a before/after page at
  `tmp/spec-133-before-after/index.html`, with screenshots per part and a short screen recording
  or frame strip for live panning.
- Golden analysis tests unchanged. Full `python scripts\preflight.py` with the exact result
  reported. No test removed or weakened.
- **Review cycle:** one commit and pushed checkpoint per part, in the order A, B, C, D, E. After
  Part E, an independent review on Opus 5.5 at extra-high effort over
  `main...feature/plot-navigation-and-cell-columns` with this spec's path (not the implementer's
  conclusions), recorded in `docs/specs/reviews/133-plot-navigation-and-cell-adder-columns-review.md`.
  Fix high findings and medium findings within this spec's scope; collect out-of-scope mediums
  and all lows for the owner. Screenshots only after the high findings are clean. Do not merge to
  `main` without the owner.
- Update the visual style guide (toolbar, wheel, double-click and sample-folder conventions),
  `state-and-performance.md` (live panning, the Time/Capacity margin, and sample folders kept
  outside the cache identity), `docs/portable-analysis-html.md` (the new spec key), the AGENTS.md tree for
  new files, `CHANGELOG.md` and every version declaration. Mark the three backlog entries as
  promoted to this spec in `docs/future-improvements.md`.

## Decisions taken during implementation

**Part A**
- **Which source.** Instrument, Channel and Barcode come from the tail source (the one still
  tracked); Test start from the first source. A value the source does not record shows "—".
- **Analyses** counts the analyses that hold the Cell directly or through a replicate group,
  each analysis once.
- **Column sets.** `GET /api/cells?picker_columns=` takes three sets: `source_details`
  (instrument, channel, barcode, test start: one query), `membership` (folder and replicate group
  names: two queries) and `analysis_use` (one query over `selection.entries`, plus one for the
  groups it names). Active mass, Nominal capacity, Sources, File type and Notes need no set: the
  picker list already carries them. An unknown set is refused (422).
- **No new index.** The four source-detail columns are short text stored before `header_meta`
  in the row, so reading them never walks the header's overflow pages; only an extra row lookup
  per source. Measured below, so no migration was added.
- **Columns control** is a popover of real checkboxes (with Reset to default), not a Mantine
  Menu: Menu forces `role="menuitem"`, which cannot announce a checked state.
- **A hidden column keeps nothing hidden.** Hiding a column clears its filter, and if the picker
  was sorted by it, the sort returns to Added, newest first (or none if Added is hidden too).
- The default column set is stored as no preference, so a later change of defaults reaches users
  who never changed theirs.
- **Timing** (`scripts/benchmark_cell_picker_columns.py`, 5,000 Cells, 1–3 sources each with a
  100 KB header, 200 analyses; route function plus JSON, median of warm runs): default columns
  525 ms before and 554 ms after in a first pair of runs; interleaved re-runs gave 562/727 ms
  before and 676/695 ms after, so the difference is within this machine's noise (the default path
  runs the same queries as before). Every optional column on: 604 ms. Final numbers are in the
  review document.

**Part B**
- **One module.** `plotting/plotToolbar.ts` (pure rules) and `plotting/usePlotToolbar.ts` (the hook
  every family card calls). The toolbar is Zoom, Pan | Zoom in, Zoom out, Fit to data, Back to my
  axis ranges | the family's own buttons. Plotly's hover-label and spike buttons were already off
  by default in Plotly 2 and stay off.
- **Tooltips** of Plotly's own buttons are renamed through Plotly's translation table
  (`config.locales`), so the buttons stay Plotly's: "Zoom — drag a box", "Pan — or Shift + drag".
- **Fit to data** autoscales every axis and, for that view only, lifts one-sided manual bounds.
  It clears the remembered zoom through its autorange event, as a double-click does, so each
  card's existing autoscale handling (Time/Capacity's fit to the shown samples, its refinement
  clean-up) still runs.
- **Back to my axis ranges** shows when the style sets a manual bound on x or y, or on the right
  axis when the figure draws one. It first forgets the remembered zoom and closes the pointer
  latch (Time/Capacity also drops its retained viewport and frozen y), then returns each axis to
  the card's figure: a manual range exactly, any other axis fitted to the data (to the shown
  samples when the card computes that fit; stacked Time/Capacity keeps Plotly's fit). Both resets
  relayout through Plotly's GUI path, so the view survives later redraws of the same figure.
- **Copy of the home ranges.** Plotly writes every zoom into the layout object it was given, so
  each card copies its axis ranges (`snapshotAxisRanges`) while building the figure.
- **Zoom memory withdrawal** (moved unchanged into `plotting/zoomMemory.ts` so it can be tested)
  now keeps an axis the figure pins to a manual range instead of forcing autorange on it; before,
  a manual range could be lost after a remembered zoom was withdrawn.
- Time/Capacity's PNG camera for batched strokes is removed with Plotly's own PNG button; the
  Export menu covers both.

**Part C**
- **Modules.** `plotting/plotNavigation.ts` holds the pure rules (which press pans, Alt's
  direction lock, pan and wheel ranges, the wheel target, the latest-wins frame scheduler);
  `plotting/plotNavigationRuntime.ts` attaches them to a drawn graph; `components/Plot.tsx` takes
  a `navigation` prop. Analysis cards pass `ANALYSIS_PLOT_NAVIGATION` (plain wheel zooms);
  the small previews (Cell preview, quick plot, replicate preview, file preview, import preview)
  pass `PREVIEW_PLOT_NAVIGATION` (only Ctrl + wheel zooms; a plain wheel scrolls the page and
  shows a short "Ctrl + wheel to zoom" hint, drawn like a Mantine tooltip).
- **Which drags are the app's.** Shift + drag in Zoom mode, a plain drag in Pan mode, and Alt +
  drag in either mode. A plain drag in Zoom mode stays Plotly's box zoom, Shift + drag with the
  Pan tool stays Plotly's box zoom, and Ctrl + drag stays the Cycles point selection. Only drags
  that start in the plot area are taken over; axis-end drags stay Plotly's. A press that never
  moves is handed back to Plotly, so clicks and double-click reset still work.
- **Wheel target.** Over the plot area: x and every y axis of that plot. Over the x tick labels
  (64 px band): that x axis. Left or right of the plot: that y axis only. Over a legend: nothing
  (the page scrolls).
- **Frames.** Each pointer move or wheel step sets the target view; one Plotly relayout runs per
  animation frame, and a target overtaken before it is drawn is dropped. Relayouts go through
  Plotly's GUI path, so a redraw of the same figure keeps the view. The card hears one completed
  relayout when the gesture ends (220 ms after the last wheel step), so zoom memory, Time/Capacity
  refinement and Cycles' viewport tracking see a single user zoom, as with a box zoom.
- **Continuous Time/Capacity margin** (`families/time-capacity/timeCapacityPanMargin.ts`). Only
  Continuous time (`time_reference: "test_start"`, x = time) keeps it; Cycle-aligned time and
  Consecutive capacity keep today's behaviour (decision 5). A detail request asks for the view
  plus one view width on each side (inside the test). During a pan or wheel zoom: while the view
  stays in the loaded detail nothing happens; within half a view of its edge (or when the view is
  much narrower than the one the detail was loaded for) one more request goes out, latest-wins,
  unless a request already on its way will hold the view; once the view leaves the loaded detail
  the plot shows the overview, which holds every region (coarser, never blank, never stale). A
  refill made during a gesture is a single request shown only when complete, so a partial first
  chunk never replaces the detail on screen, and one that lands while the gesture is still going
  is held and shown when it ends (if it holds the final view): drawing a few hundred thousand
  new points took one 160–180 ms task, over the 100 ms frame target. Until then the plot keeps
  the detail it has, or the overview once the view leaves it. Stacked plots wait for the end of the gesture
  (matched axes cannot keep a live view across a figure update).
- **Point budget of a margin request.** The refine route takes an optional `detail_width` (at
  most three times `viewport_width`) for the point budget only. `viewport_width` stays the
  overview's own width, because it identifies the overview a refinement belongs to: widening it
  instead made every response look stale. Display only: no calculation changes, no
  `CALC_VERSION` bump.
- **Plotly's GUI relayout.** The minified Plotly bundle does not export `_guiRelayout`, so
  `plotlyGuiRelayout` sets `_fullLayout._guiEditing` around a plain relayout, as Plotly's own
  wrapper does. This also makes Part B's Fit and Back buttons count as the user's view.
- **Benchmark.** `frontend/scripts/benchmark_plot_navigation.js` (in-page) and
  `frontend/scripts/benchmark_plot_navigation_run.mjs` (headless Edge or Chrome with the GPU, so
  the numbers do not depend on a window being on screen; a hidden pane runs at 1 frame a second).
  On the synthetic 72-Cell library, Intel Arc 140T GPU, 1440 × 900, two-second Shift + drag:
  Cycles median 16.7 ms, max 17.1 ms (zoomed to a quarter: max 16.9 ms); Continuous
  Time/Capacity overview median 16.7 ms, max 16.9 ms; zoomed to 1/16 with detail loaded, median
  16.7 ms, max 17.2 ms; a four-second pan travelling 2.5 plot widths each way (well past the
  margin), median 16.7 ms, max 50 ms. No blank region in any run. Before this part, Plotly's own
  pan did not redraw the data until release.
- **Review fixes.** In Continuous time every completed-gesture request is one request shown only
  when complete: chunks run in cycle order, so the first chunk of a margin-widened range was the
  off-screen left margin and blanked the view (3 s after a wheel zoom, 1 s after a pan release
  before the fix; 0 after). A wheel changes only the axes under the pointer, so a wheel over the
  x tick labels no longer pins y in zoom memory.
- **Seen, not changed:** a refine request near the end of the test can answer 409 "indexed
  consecutive display facts are unavailable"; the plot keeps the overview there. Listed for the
  owner.

**Part D**
- **Modules.** `plotting/plotEditTargets.ts` holds the pure rules (the targets, where each one
  opens, the double-click test, which Plotly axis is which style axis, a trace's series key);
  `plotting/plotEditRuntime.ts` finds the target under the pointer in the drawn graph and draws
  the outlines; `plotting/usePlotEditing.ts` is the card's state; `components/Plot.tsx` takes an
  `editing` prop. All six analysis cards use it; the small previews do not (they have no style
  panel).
- **Where each target opens.** Title → Axes, "Plot title" focused; an axis, its title or tick
  labels → Axes, that axis's title field focused ("Right axis title" for the CE or second
  current axis; every x of a stacked Time/Capacity plot is "X"); legend background → Legend;
  a series in the plot or its legend entry → Series appearance with that series selected; a
  reference line or its label → Reference lines with that line selected. A collapsed panel opens
  first. A series without a style key (none today) opens Series appearance on All series.
- **Which series a trace is.** Cycles, Chargeability, DCIR, C-rate and Steps traces carry
  `cellxplorer_series` (the style key, a display-only field Plotly ignores and exports never
  read); Time/Capacity traces already carry the key as their legend group. A press in the plot
  area is on a series when Plotly's hovered point is within Plotly's own hover distance (20 px),
  so a double-click edits a series wherever its hover label shows. Plotly clears its hover data
  when a press starts, so the second press of a double-click within 4 px of the first keeps the
  first press's target.
- **Double-click.** Two presses on the same target within Plotly's 300 ms window. The second
  press is taken in the capture phase on the plot's parent and stopped there, so neither Plotly
  (zoom reset, axis autorange, legend click) nor the app's pan sees it. A double-click on empty
  plot area is left to Plotly: it resets the zoom. Where shapes or labels overlap, the one drawn
  on top wins.
- **Outlines** are HTML boxes over the plot (`.cx-plot-edit-outline`, a 1 px half-strength
  primary border on hover, a 2 px primary border while the settings are open), never part of the
  figure, so exports, thumbnails and portable reports cannot show them. A series hovered in the
  plot area gets no hover outline (Plotly's hover label already names it); its selection
  outline is its legend entry. The selection clears on Escape, a click on empty plot area,
  closing the panel, or closing the series or reference-line editor.
- **Cycles.** A plain click selects its point only once the double-click window (300 ms) has
  passed; the second press of a double-click cancels it. So a double-click never selects a
  point or opens the inspector, and a single click selects as before, 300 ms later.
- **CSS zoom.** The app scales its surface with CSS `zoom` (1.1 at this width). Plotly's axis
  offsets are in the plot's own pixels while pointer and box positions are on screen, so both
  editing and Part C's pan divide by the scale (`cssZoomScale`). Before this, a pan moved the
  data about 10% further than the pointer at that zoom.
- **Fixed on the way:** the series editor's selection prune ran in the same commit as its open
  effect with the old, empty selection and undid the selection the open set; it now prunes the
  current selection.
- **Seen, not changed:** Series appearance takes about 1 s to appear with 144 series, from its
  button as from a double-click (the editor's own opening cost). Listed for the owner.


**Part E**

- **Storage.** `spec.sample_folders = {folders: [{id, name, collapsed, members}], order}` with
  sample keys `c<id>` / `g<id>` (the colour-slot keys) and `f:<id>` for a folder in `order`.
  Missing or invalid values read as no folders. `SPEC_VERSION` is not bumped: folders are display
  only, and an older app keeps the key untouched and ignores it.
- **New folder** goes first in the panel, with its name selected for typing ("New folder",
  "New folder 2", …). From the selection bar, **Move to → New folder…** creates it holding the
  selected samples.
- **Panel order** is a new sort and the default on every tab. It follows `sample_folders.order`;
  DCIR's sort used to default to A/Z, and A/Z, Z/A and the eye sorts are still there. In those
  sorts folders come first by name, and members are sorted inside each folder.
- **Dragging** works only in Panel order, with no search and selection mode off, so a drop
  always means one place. It starts after a 6 px move, so clicks, eyes and checkboxes keep
  working. Over a folder header, the top quarter places a sample above the folder and the rest
  puts it inside; elsewhere the row's upper or lower half decides before or after. Move to
  folder is the keyboard route.
- **Selecting a folder** in selection mode selects its shown members. The folder's eye uses the
  existing bulk Show/Hide, so it changes only the current plot's visibility.
- **Removals.** Removing a sample in the panel prunes its key. Deleting a Cell or replicate group
  from the library strips its key from every analysis's `sample_folders`; it never touches any
  other part of a spec. A replicate group removed because it became empty is stripped the same
  way. Empty folders stay.
- **MCP.** `get_analysis` adds a sample's `folder` name only when the sample is in a folder and
  within the client's scope; hidden names are scrubbed as elsewhere.
- **Many samples (measured).** On a disposable 500-sample analysis, drawing every row made the
  panel slow, so rows now draw only within 900 px of the screen, and a row off the screen keeps
  its last height. Turning dragging off (search, selection mode) used to swap the drag context
  for a plain fragment and remount every row; it now stays the same element. Production build,
  headless Edge, 1440×900 (`frontend/scripts/benchmark_sample_panel_run.mjs`), every row drawn
  → lazy rows:

  | Action | Every row drawn | Lazy rows |
  |---|---|---|
  | Panel shows all 500 | 5.0–5.6 s | 2.5–3.1 s |
  | Select all shown | 0.86–0.92 s | 67 ms |
  | Search "cell 01" | 0.40 s | 44 ms |
  | Clear search | 2.1 s | 0.20 s |
  | Page scroll, frame median / p95 | 16.7 / 24–40 ms | 16.6–25 / 22–35 ms |

  Each run had one slow scroll frame (279 ms with every row drawn, 281–581 ms lazy) at a
  different place each time; it looks like background work on the page, not row drawing. Search
  matches stay in the page; the browser's own find sees only drawn rows. A related-analyses
  popover closes if its row scrolls far off the screen.

### Owner follow-up: samples header and selection bar (2026-12-11)

- The header is one row ("Samples", count, search, order, select mode, new folder, "+"). Search
  is an icon that opens a field over the buttons, with an "N of M" match count; it stays open
  while focused or holding a query. The owner chose the icon over a faded always-visible field,
  which read as cut off ("Searc…") at the default panel width.
- The order Select (with emoji eye labels) became an icon button with a menu of flat Tabler
  icons. "Hidden first" is a new sort value, `hidden_first` (hidden samples first, names A to Z):
  the old `visible_first_desc` put visible samples first too, so it could not be labelled
  "Hidden first". `visible_first_desc` stays in the policy, untouched, but is no longer offered.
- Three icons were added to the pinned Tabler subset (`IconList`, `IconSortAscendingLetters`,
  `IconSortDescendingLetters`), regenerated with `scripts/tabler_subset.mjs` from the pinned
  3.44.0 package and with a fresh render reference; the existing icons are byte-identical.
- The selection bar fits on one line at the default panel width only without the icons on
  Show, Hide and Move to; Delete keeps its trash icon and is light red.

