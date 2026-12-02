# 120 — Stable series colours and one default-style resolver

**Status:** Complete. Review-clean (three rounds); the owner tested the branch and signed off on
drawing C-rate asymmetry lines on 2026-12-02. Released after Alpha.55, which carried only the
blank-plot fix (spec 121).
**Branch:** `feature/stable-series-colours`, from current `main`.
**Depends on:** None. Read 046 (series manager), 055.3 (Show only), 069 (cycle shading) and 117 (Shades).
**Review document:** [120 review](reviews/120-stable-series-colours-review.md).

Read [`../agent-knowledge/visual-style-guide.md`](../agent-knowledge/visual-style-guide.md) and
[`../agent-knowledge/state-and-performance.md`](../agent-knowledge/state-and-performance.md) first.

## Problem

Series appearance and the plots compute each series' default style separately, and the copies have
diverged. Default colours also depend on which series happen to be drawn. Observed on
Alpha.54 (`10ca1678`) with fixture data, except where marked *from code*:

| # | Observed | Cause |
|---|---|---|
| P1 | Time/Capacity: the editor lists every series as `#12b886`, opacity 0.35. The plot draws palette colours at opacity 1. One press of the opacity down arrow takes the line from 1 to 0.3. | `PlotStylePanel.seriesBaseFor` uses the voltage-channel index whenever `descriptor.channel` is set. That is also true for one selected channel, where the renderer colours by sample. Opacity uses `individual_opacity`; the renderer uses 1. |
| P2 | Cycles and C-rate: hiding the first Cell gives its colour to the next one, and so on. | Cycles assigns `ci++` after skipping hidden samples. C-rate indexes a list with hidden Cells removed. |
| P3 | Time/Capacity: after hiding a Cell, the live plot keeps its colours but the editor preview shifts them. | The live plot passes `preserveAnalysisSampleVisibility`. The editor preview does not. *From code:* saved-plot previews, portable figures and the CSV plan do not either. |
| P4 | *From code:* Steps, DCIR and Chargeability shift colours when a Cell or line is hidden. Time/Capacity shifts them when a single series is hidden. | Colours are indexed after visibility filtering, or assigned after a `continue`. |
| P5 | Cycles with replicates: member rows show colours that are not drawn, and each member's CE uses an unrelated colour. | The renderer keys a member by its group but its CE by `c<id>`, which takes the next slot. The editor numbers every row. |
| P6 | C-rate: the editor lists nine rows for six lines, in nine colours instead of three. Editing the extra Cell row changed nothing. | `rateCapabilitySeriesDescriptors` always emits block rows and Cell rows. Each view draws only one kind. |
| P7 | Time/Capacity: the row named after one replicate member recolours the whole group. | The key is `g<id>`, but the row takes its label and rule identity from the first member's trace. |

## Locked decisions

1. **A default colour belongs to the sample, not to what is visible.** Hiding or showing a sample
   or series, Show only, changing quantity or axis, navigating cycles, and reordering rows or the
   legend never change another series' default colour. (User, 2026-12-01.)
2. **In Cycles and Time/Capacity, removing a sample does not recolour the rest.** An added sample
   takes the lowest free slot. The other four tabs follow decision 1 but may renumber after a removal.
3. **The plot is the reference for opacity, width, dash and markers.** Where editor and plot
   disagree today, the editor changes. This spec changes no drawn opacity, width, dash or marker.
4. **One resolver** supplies default style to the live plot, editor list and fields, modal preview,
   legend preview, sidebar swatches, thumbnails, portable figures, image export and data export.
5. **Explicit choices still win.** The order stays base → rules → per-series override → colour link.
   `custom_colors`, `ce_custom_colors`, `ce_palette_mode`, `series_overrides`, `series_rules`,
   palettes and overflow mode keep their meaning.
6. **Presentation only.** No scientific value, cache identity, query key or `CALC_VERSION` changes.
   Colour edits and slot changes must not trigger recomputation.

## Design

### Slots

Add one optional top-level field to `AnalysisSpec`. It is analysis-wide and is not copied into
saved plots, so every plot and tab agrees:

```ts
color_slots?: Record<string, number>; // "c12" or "g3": one per selection entry
```

**Do not put slots inside `selection`, its entries or `presentation`.** `selection` is part of
`_scientific_spec` for every result family, so a slot there would invalidate scientific caches.
`presentation` is replaced whenever a saved plot opens or a new plot starts.

Create `plotting/colorSlots.ts`, pure, with no React, Plotly or network:

- `reconcileColorSlots(current, entries)` keeps slots for live keys, drops dead keys and gives each
  new key, in `selection.entries` order, the lowest free slot. It returns the same object when nothing
  changed. Invalid, negative, non-integer or duplicate stored values are treated as unassigned; the
  first valid holder in entry order keeps a duplicated slot.
- `effectiveColorSlots(spec)` returns the persisted map completed by the same rule, without writing.

Opening an analysis derives slots and must not mark it unsaved. Write the complete map:

- in the editor's `update` path when `selection.entries` changes. Reconcile from the map before
  the edit, so removing a sample first fixes the slots of those that remain;
- in the dead-group cleanup effect, which calls `setSpec` directly. If the server has already dropped
  the group, adopt its slots with its selection and saved plots, so the editor shows what a reload
  would. (Amendment from review 1.);
- in the payload of any analysis save, so the first save of an older analysis fixes its colours.

If the backend strips a deleted group from an analysis that was never saved with a map, the remaining
samples are numbered afresh once. Do not add a backend writer for this case.

### Colour source per family

| Family / line | Default colour slot |
|---|---|
| Cycles: standalone Cell, group mean | sample slot |
| Cycles: group member | its group's sample slot |
| Cycles: CE in `match` mode | the slot of its own primary; a member's CE uses its group's slot |
| Cycles: CE in `secondary` mode | CE palette at the primary's slot, instead of a draw counter |
| Time/Capacity voltage, dQ/dV and dV/dQ | sample slot |
| Time/Capacity, several voltage channels | unchanged: channel index 0/1/2 |
| Time/Capacity stacked current | its sample's colour, as today |
| Charge balance | sample slot + role offset × sample count, as today but over all samples |
| C-rate, blocks and asymmetry | position among the distinct Cells with blocks or comparison points in the unfiltered result, by Cell ID as today |
| Steps, DCIR | position in the full result, which follows the configured series order, before visibility filtering |
| Chargeability | position in the full `result.matches`, before visibility and axis filtering |

Charge balance uses `1 + max(sample slot)` as its sample count, so offsets never collide after a
removal. Slots index the palette through `paletteColorAt`, which keeps Repeat and Generate working.

C-rate does not use sample slots. Most Cells in an analysis may have no rate test, so slots would
leave gaps and let two of three drawn lines share a colour in a ten-colour palette. Steps, DCIR and
Chargeability can draw several lines per Cell, so they keep one colour per line.

A Cell selected both alone and in a replicate group shares the Cycles series key `c<id>`, so its last
occurrence decides the style of both, as today. T1 records this; changing the key is out of scope.

**Legacy `custom_colors`.** In Cycles and Time/Capacity a sample with a `custom_colors` entry has never
consumed a palette position. Keep that: the palette index is the sample's slot minus the number of
lower slots whose key has a custom colour. Charge balance and the other families never skipped, and
still do not. (Amendment from T1: without this, the samples after a custom-coloured one would change in
old saved plots, which is not one of the approved changes. Removing such a sample can shift the ones
after it in those old plots.)

**Known consequence.** A colour no longer moves to avoid a repeat. With ten colours and Repeat, hiding
every sample except the first and eleventh leaves two lines of one colour. Generate or a longer
palette avoids it. Do not add automatic reassignment.

### Resolver

Create `plotting/seriesBaseStyle.ts`, pure. One function per family returns the complete
`BaseSeriesStyle` (colour, width, dash, markers and opacity) for a descriptor. Inputs are the
`PlotStyle`, the effective slots and a small context: compact, derivative phase, selected channels,
balance view, grouped.

Required values, taken from today's renderers:

- Time/Capacity: opacity 1; `timeCapacityCurrentBaseStyle` and balance voltage exceptions stay;
  derivative discharge uses dash. The editor row uses the charge-phase base.
- Cycles: mean 1; standalone 0.95; group member `individual_opacity` and width `max(1, w − 1.2)`;
  CE uses the `ce_*` fields; compact values unchanged.
- C-rate, Chargeability, Steps and DCIR: `individual_opacity`.

Then remove `seriesBaseFor`'s own logic, `seriesPaletteSlots`, both renderer-local
`pick`/`pickCe` counters, `colorForCell`, the Steps and DCIR sidebar swatch maps, and
`sampleAppearance` in `timeCapacityDataExport.ts`. Each caller uses the resolver.
`paletteColorAt` must have no production callers outside the resolver and the palette editor.
A test enforces this.

Keep resolver objects memoised on style, descriptors and slots. Do not rebuild Plotly layout or
config objects for a slot lookup (see 037, "the actual cause of the lag").

### Descriptors

- **C-rate:** emit only the rows the current view draws: Cell rows for asymmetry, block rows
  otherwise. Build Cell rows from comparison points. (Amendment from T1: today they come from blocks
  with a finite Y, which asymmetry never has, so the asymmetry view draws no lines at all.) Stored overrides for the other kind stay in the spec untouched.
- **Time/Capacity groups:** the editor row reads `<group name> (<n> Cells)`. Add an editor-only
  `listLabel`; do not change `label`, trace names, legend text or hover text.
- **Rules on a group row:** the plot matches rules per member trace, and that stays. The row carries
  its member descriptors. Its match count, badge and effective values consider every member and show
  Mixed when members resolve differently.
- **Hidden samples:** the editor omits them, in every family, but their slots remain reserved.
  Hidden single series remain listed only where they are listed today.

## Tasks

### T1 — Characterise before changing

Add fixtures and table-driven tests that run each production trace builder and record
`key → colour, opacity, width, dash, marker` for: cells only; groups only; mixed; CE on with each
`ce_palette_mode`; several channels; derivative; stacked current; charge balance; C-rate blocks and
asymmetry; more series than colours in both overflow modes. Commit this first. Only differences
listed under "What users will see" may change in later tasks.

### T2 — Slots

`colorSlots.ts`, the `AnalysisSpec` type, the editor write paths and unit tests.

### T3 — Resolver in the renderers

Move all six families, one commit per family, each passing its T1 table.

### T4 — Editor and secondary surfaces

Series list, fields, legend preview, sidebar swatches, previews, thumbnails, portable and data
export. Add slots to every view signature that gates trace memoisation, including the Cycles,
Time/Capacity, simple-family and `familyPlotViewSignature` signatures, and to
`savedPlotPreviewSignature`. Bump `SAVED_PLOT_THUMBNAIL_RENDER_VERSION` to 11. Change nothing else
in the thumbnail signature scheme.

### T5 — Descriptors

C-rate rows, group rows and rule matching.

### T6 — Backend carriers

- `portable_analysis._remap_spec` remaps slot keys with `cell_map` and `group_map`, building a new
  dictionary so swapped IDs cannot overwrite each other, and drops unmapped keys.
- Duplicate already deep-copies the spec; cover it with a test.
- Tests prove that adding or changing `color_slots` leaves every family's scientific fingerprint and
  `saved_plot_data_signature` unchanged.
- No migration. Old specs have no field, and older app versions ignore it.

## What users will see

Explicit colours never change. Default colours change only in these cases:

1. a plot with hidden samples or series: the visible ones return to their own colours;
2. CE of replicate members: takes the group's colour;
3. Cycles plots that mix standalone Cells and groups where a Cell precedes a group, or that draw
   member CE: samples take slots in analysis order and are no longer pushed along;
4. CE in `secondary` mode where samples are hidden, or groups are present;
5. charge balance, Steps, DCIR and Chargeability where an earlier sample or line has nothing to draw:
   it now keeps its place;
6. an analysis entry whose Cell no longer exists, which also keeps its place.

State this in `CHANGELOG.md`. Cells-only Cycles and Time/Capacity plots with nothing hidden or missing,
and C-rate plots with nothing hidden, keep exactly their current colours.

## Tests

Focused, deterministic:

- **Parity:** for each T1 case, the editor's resolved value equals the live trace, preview,
  thumbnail, portable and data-export value. This is the main regression.
- **Invariance:** for each family, hide each sample and series in turn, use Show only, and reorder.
  Every remaining line keeps its colour. Include hiding an entire group.
- **Membership (Cycles, Time/Capacity):** remove first, middle and last; add after removal; remove
  and re-add; import entries; group deleted elsewhere; a member added to a group; one Cell alone and
  in a group.
- **Slots:** malformed, duplicate and missing values; same reference when unchanged; a derived map
  equals the map the next save writes.
- **Persistence:** opening does not dirty; saving writes the map; opening a saved plot, New plot,
  discarding a draft and reload keep it.
- **Identity:** Shades and Cycle shading start from the corrected base colour. Balance roles never
  collide after removal.
- **P6/P7:** row counts equal drawn series; a rule naming the second member is counted.

## Verification

```powershell
node --test frontend\tests\*.test.ts
cd frontend
npx.cmd tsc --noEmit
npx.cmd vite build
cd ..
python -m unittest discover tests
python scripts\preflight.py
```

Browser check in an isolated library, in light and dark, with three Cells, two replicate groups plus
one Cell, and fourteen Cells. Reproduce P1–P7, then confirm each is fixed. Compare the live plot,
editor, preview, saved card after reload, downloaded PNG and portable report after hiding the first
sample. Cover Steps and DCIR, which the review could not exercise.

**Harness warning:** a production bundle served on any port other than 8642 sends API calls to
`127.0.0.1:8642`, the user's live server. Use Vite with `VITE_BACKEND_PORT`, and block 8642 in the
browser. Keep `CELLXPLORER_DATA` on a short path: a long one exceeds Windows MAX_PATH and makes
result-cache writes return 500.

## Documentation

Record in `visual-style-guide.md` that default colours come from sample slots through the resolver
and that no family may index a visibility-filtered list. Record in `state-and-performance.md` that
slots stay outside `selection` and `presentation`. Add both new modules to the `AGENTS.md` tree.

## Out of scope

- The remaining review findings: Escape handling, own-colour notice, partial hex, keyboard swatches,
  palette naming and Update, legend reset, hint layering, overflow Apply, Shades scale loss, layout.
  They belong in a follow-up spec.
- Sample slots, and colours that survive removal, in C-rate, Steps, DCIR and Chargeability.
- New palettes, colour ramps, "dim others", colour-blind preview and Undo.
- Several-channel Time/Capacity colours, which identify the channel and so repeat across samples.
- Changing the 0.35 default opacity of C-rate, Chargeability, Steps and DCIR lines.

## Implementation record

Implemented in the task order above, one commit per task and one per plot family in T3.

Amendments made while implementing, beyond the two recorded in T1:

- Steps and DCIR positions come from the unfiltered result rather than the configuration. The result
  follows the configured order and omits lines whose Cell left the analysis, which have never consumed
  a palette position. Using the configuration would have changed plots outside the approved list.
- The editor rows and base styles for Cycles and Time/Capacity live in `seriesEditorModel.ts`, so the
  parity test exercises the code the panel uses.
- Series appearance no longer lists hidden samples in Time/Capacity, where a retained result kept them.
- The audit that each simple family applies the Cells opacity now checks the shared resolver.

- The editor's spec edits, saves and dead-group cleanup, the card view signatures, the retained
  Time/Capacity render spec and each tab's editor resolver are pure functions, so tests can exercise
  the wiring and not only the resolver (review 1).
- The native Time/Capacity export plan resolves without slots: it holds names and visibility only.

**Correction.** The first browser pass compared `graphDiv.data` in Time/Capacity and did not look at the
live drawing, which Alpha.54 left blank (fixed separately on this branch). Time/Capacity was rechecked
on drawn pixels: time, capacity, dQ/dV, stacked current and charge balance with each of two samples
hidden, removal, reload, an added sample, and a mixed group row. The stacked view does not redraw a
sample that is hidden and shown again; Alpha.54 does the same, so it is left for its own change.

Browser verification used an isolated library built from the public fixtures, with 8642 and 5173
blocked. P1-P7 were reproduced on Alpha.54 and confirmed fixed. After removing the first sample, the
live plot, reloaded saved plot, thumbnail, downloaded PNG and opened portable report agreed, Time/Capacity
agreed with Cycles, and an added sample took the freed colour. Steps and DCIR were checked through saved
plots. C-rate asymmetry drew no lines on Alpha.54 and three lines on this branch. Dark theme and
1366x768 were inspected for the group row.

Not exercised live: the installed desktop app, real app zoom, several voltage channels, and a legacy
plot with `custom_colors`. Automated tests cover the last two.
