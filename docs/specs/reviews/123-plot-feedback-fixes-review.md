# 123 — Plot feedback fixes: review 1

Reviewed `git diff 02dc6ed2` plus the untracked files on `feature/plot-feedback-fixes` (2026-12-02).
The Python suite and preflight were not run (a preflight was running concurrently); the four
relevant frontend test files were run and pass (27 tests). **Verdict: not ready to merge.** The
backend science (D1), the balance-stop report (D2), DCIR units (D4), explainers (D6) and the
stride (D9) read correct. The D3 axis-fit work has two real defects in the "sample hidden" state:
hiding a Cell resets the zoom (F1), and while any sample is hidden the wrapper re-applies its fit
after every user zoom or pan (F2). Both contradict the spec, the knowledge base and the changelog.
The rest are smaller.

## Findings

### F1 — important — Hiding a Cell resets the zoom, because exclusions are the hidden state

`frontend/src/features/analyses/editor/families/time-capacity/TimeCapacityPlotCard.tsx:2877-2880`
(`sampleMembershipSignature`), used at `:2895` (`zoomSignature`) and `:2983` (`uirevision`).

`sampleMembershipSignature` is `{entries, exclusions}`. But `selection.exclusions` is where hiding
a Cell is stored: `setCellVisibilityInDraft` in `AnalysisEditor.tsx:3065-3085` pushes
`{cell_id, entry_kind, entry_ref_id, excluded_at}` on hide and removes it on show, and
`isCellHiddenInAnalysis` reads it. Removing a sample edits `entries` (and drops its exclusions).

Scenario: two Cells, drag-zoom into a region, then hide one Cell from the legend or sample list.
`exclusions` changes, so `zoomSignature` changes (the stored zoom no longer matches and
`zoom.apply` restores autorange once) and `uirevision` changes (Plotly drops the mouse range).
The zoom is lost. D3 says "Hiding a sample is not a membership change. It keeps a mouse zoom", the
knowledge doc says "Do not … make `uirevision` depend on hidden state", and the changelog says
"Hiding a cell refits automatic axes without losing your zoom". Hiding a replicate group
(`hidden_replicate_group_ids`) does keep the zoom, so the two hide paths now differ.
It also sends the `Plotly.react` on every hide/show that the implementation note says was removed.

Fix: build the membership signature from `selection.entries` only (kind and ref id, not the whole
objects). The source-regex test in `spec123PlotFeedback.test.ts` currently locks this defect in;
replace it with a behavioural one (see F8).

### F2 — important — With a hidden sample, every user zoom or pan is followed by the wrapper's fit relayout

`frontend/src/components/Plot.tsx:406-409` (reset of `appliedVisibilityLayoutRef` /
`appliedVisibilityLayoutKeyRef` in `handlePlotUpdated`).

react-plotly.js calls `onUpdate` for `plotly_relayout`, `plotly_relayouting`, `plotly_restyle` and
`plotly_doubleclick`, not only after `Plotly.react`. `handlePlotUpdated` therefore runs after every
user zoom. It already reset `appliedVisibilityRef`; it now also resets the applied layout key, so
the visibility effect sees `layoutChanged === true`, and with any hidden trace `changed.length > 0`,
so it calls `Plotly.relayout(graphDiv, traceVisibilityLayoutUpdate)` again.

The card only removes an axis from that update when the declarative `layout` carries a range for it
(`plotVisibilityLayoutUpdate`, `TimeCapacityPlotCard.tsx:3259-3262`). A mouse zoom does not put one
there: `zoom.apply` reads a ref, and the `layout` memo does not depend on anything a zoom changes
unless a refinement result arrives or is cleared. So the update still holds the full visible extent.

Scenario: Cells A and B, B hidden, x and y on Auto, no refinement shown. Drag-zoom on A.
Plotly applies the zoom and emits `plotly_relayout`; `handlePlotUpdated` bumps the generation; the
effect restyles B to opacity 0 again and relayouts `xaxis.range`/`yaxis.range` to the full visible
extent. The plot snaps back to the unzoomed view. Zoom memory still holds the user's range, so the
next layout rebuild jumps back in. During a pan drag the same restyle + relayout runs on every
`plotly_relayouting` tick.

Verified at wrapper level with the existing harness from `plotVisibilityLifecycle.test.ts`
(mount `[false, true]`, then `emitRelayout` + `emitUpdate` as react-plotly does): relayout calls go
1 → 2 on this branch and stay at 1 with `Plot.tsx` from `02dc6ed2`. The card-level consequence is
from reading the code; it was not run in the browser.

Fix: reset the applied layout key only when the update completes a figure replacement
(`completesReplacement`, i.e. after `Plotly.react`), not for event-driven `onUpdate` calls. Add the
wrapper test above with the assertion `relayout === 1`.

### F3 — minor — A user relayout that lands during the wrapper's own update is now dropped

`frontend/src/components/Plot.tsx:438-440`.

The early return keys on `internalVisibilityUpdateDepthRef > 0`, which is true for the whole
awaited restyle + relayout, not only for the wrapper's own event. Before, `props.onRelayout` was
always called. A user gesture that finishes inside that window (most likely just after a refined
figure arrives while a sample is hidden, when the restyle of large scattergl traces takes a while)
is never seen by the card: no zoom memory, no viewport cycle range, no refinement request. With F2
fixed the window is much rarer. Reference-label drags are not newly affected; they were already
skipped while the depth was above zero.

Fix: mark the wrapper's own relayout by its payload (compare the event keys with the update just
sent) or by a flag set only around the `Plotly.relayout` call, instead of the whole operation.

### F4 — minor — The image-export point budget is per Cell with a 20 000 floor and no share across Cells

`TimeCapacityPlotCard.tsx:986-989` (`timeCapacityExportPointBudget`),
`backend/app/routers/analyses.py:505-510`, `analysis_engine.py:4298-4299`.

The on-screen budget is divided across visible Cells (`time_capacity_display_budget`). The export
budget is not: every Cell gets at least 20 000 points. Scenario: an analysis with 60 visible Cells
exported as SVG or PDF at 1600 px gets 1.2 million vertices per series (voltage and current), where
the screen had a few thousand in total. The JSON response is tens of megabytes, `Plotly.toImage`
builds an SVG of similar size, and the route runs the serial full-raw path for every Cell (hidden
ones too, although their traces are then discarded) with no progress and no cancel. The export
blocks on this request before anything is shown. Nothing is scientifically wrong; the cost is
time, memory and file size.

Fix: cap the total (for example `max(4 × width, min(budget, 2 000 000 / visible Cells))`), skip
excluded units in the figure route, and show the existing export progress state while it loads.

### F5 — minor (uncertain) — The export range does not report where the curve leaves and re-enters it

`analysis_engine.py:5099-5105` and `:5241`.

The refinement window sets `window_break_rows` from the gaps in its row selection so the renderer
breaks the line where the curve leaves the x window and comes back
(`time_capacity_sampling_metadata`). The export selection drops rows the same way but leaves
`window_break_rows` unchanged, so two runs inside one renderer segment are joined by a straight
line. For the time axis and the balance view x is monotonic and there is one run, so nothing shows.
It can show where x is not monotonic within a segment: dQ/dV or dV/dQ zoomed to a voltage band, or
an overlap capacity view, if the renderer does not split charge from discharge. I did not confirm
a visible artefact; the neighbours kept on each side lie just outside the frame in most cases.

Fix: set `window_break_rows = rows[np.flatnonzero(np.diff(rows) != 1) + 1]` for the export
selection, as the refinement branch does, and add a dQ/dV case to the figure-export test.

### F6 — minor — A neutral-to-neutral MB operation change with a tiny recorded increment still ends the balance

`backend/app/services/charge_balance.py:99-105`.

A boundary transfer is accepted when `|dq| < 1e-7 mAh` or its sign matches the polarity of the old
or new operation. For rest → rest (an `Ns` change with zero current on both sides) both polarities
are 0, so only the magnitude test can pass. The adapter treats `|I| ≤ 1e-6 mA` as rest
(`biologic_mb.py:144`), so a rest interval longer than 0.1 h at that noise level records
`|dq| ≥ 1e-7 mAh`. Scenario: OCV step (30 min sampling) followed by a second rest sequence, with
`dq = 3e-7 mAh` on the boundary row: `measured` is False, the row is invalid, and the balance is NaN
from there on, the same symptom as P1. Inside a rest the same noise is ignored (the adapter allows
it only up to 1e-7, so this needs a boundary interval longer than the interior ones).
Not seen in the owner's three files (their boundary sums are consistent), so it is an edge case.

Fix: when both neighbouring operations are neutral, accept a finite transfer up to a noise bound
scaled by the interval (for example `1e-6 mA × Δt`), or state the limit in the knowledge doc and add
a test that pins the chosen behaviour.

### F7 — nit — The balance notice says "outside the shown cycles" when the balance is unknown from the first sample

`analysis_engine.py:4644-4646`, `BalanceEndNotice.tsx:10,27-31`.

`balance_stop_row` is `None` when the first row is already unsupported, so no `stop_x` is sent and
the popover lists the Cell under "the point is outside the shown cycles". It is not outside; there
is no supported sample at all. The text "The dotted line marks that point" is also shown when no
line is drawn for any Cell. Fix: send a distinct flag (for example `stop_x: null` with
`"stop": "none"`) and word the three cases separately.

### F8 — minor — Tests: the D3 tests assert source text, and several behaviours have no test

- `frontend/tests/spec123PlotFeedback.test.ts:79-88` matches regexes against the source of
  `TimeCapacityPlotCard.tsx` and `Plot.tsx`. It passes with F1 and F2 present and would fail on a
  correct refactor. Replace with: (a) a pure function for the membership signature tested with
  "hide changes nothing, remove changes it"; (b) the wrapper-harness case from F2; (c) a wrapper case
  showing a user relayout outside the internal update is forwarded and one inside the wrapper's own
  relayout is not.
- No route test for `POST /analyses/{id}/time-capacity/figure` (404, non-finite `x_range` → 422,
  `max_points_per_cell` bounds) or for `row_stride` bounds on the export route.
- `charge_balance`: no case for a same-polarity change (CC → CV charge, transfer counted in the
  half-cycle), for rest → rest (F6), or for a carried row that is otherwise invalid
  (`capacity_verified == False` on the boundary row, which `carried &= valid` must reject).
- Figure export: only the consecutive time axis is tested. Add the balance view and one
  non-monotonic x view (F5).
- `stop_x`: no case for a first-row stop (F7) or for the capacity (throughput) x axis.

### F9 — nit — Documentation details

- `docs/agent-knowledge/state-and-performance.md` (Spec 123 paragraph) and `CHANGELOG.md`
  0.29.0-alpha.60 state that hiding keeps the zoom. That is false until F1 and F2 are fixed.
- The same paragraph says the latch is armed by "a real pointer, wheel or modebar action". Only
  `pointerdown` arms it (`TimeCapacityPlotCard.tsx:4096-4099`); a wheel event does not.
- `AGENTS.md` tree: the continuation lines under `├── time-capacity/` lost their `│` guide when
  `└── dcir/` was added, so the listed files read as children of nothing. The entries themselves
  are accurate.
- `OutOfWindowCellsNotice` and `NegativeTimeNotice` listen for Escape on the window, so Escape
  pressed anywhere (closing a menu, a modal, a text field) also dismisses the notice. Acceptable,
  but it is broader than "like other popovers".

## Checked and fine

- D1 sign convention: `raw_dq_mAh` is signed with charge positive; the carried row enters the
  balance signed and the throughput as a magnitude. The boundary row's own counter is 0
  (`_step_capacity` zeroes the first increment), so the transfer is not double counted.
- D1 gaps: the column is NaN on the first row, after an EIS exclusion (`breaks`) and when capacity
  is limited; `trajectory` additionally keeps the `record_index` / `mpr_acquisition_segment` gap
  rule, and `carried &= valid` stops a carried row from overriding any earlier invalidation.
- Non-MB formats: every new branch is inside `"biologic_mb_time_s" in raw` or needs a finite
  transfer; a mixed MB + Neware chain has NaN in both columns for the Neware rows and is unchanged.
  The half-cycle rewrite (`half_delta`) is identical to the old `delta` when nothing is carried.
- Caches: the balance view always reads the full stitched raw (`indexed_path` is off for it), so
  the new column is not lost to `TIME_CAPACITY_OPTIONAL_COLUMNS`. Result keys include the per-source
  parser identity, so `gcpl22` separates new results; capacity columns and per-cycle values are
  unchanged, so not bumping `CALC_VERSION` leaves nothing stale. Analyses pinned to `gcpl21`
  provenance keep the old raw and the old stop until updated, which is the established behaviour.
- D2: `stop_x` is taken before downsampling from the row's own drawn x and only when that row is
  in the window and not masked. Balance shapes are appended after reference shapes and
  `shapePosition` stays off, so they cannot be dragged or shift reference-label indices.
- Zoom latch: the relayout of a drag or double-click is emitted before the 1.5 s timer can fire;
  `reset`, autoscale and a recorded zoom all disarm it. No listener is left on the window.
- No relayout loop: the wrapper's relayout is ignored by `handlePlotUpdated` while the depth is
  above zero, and the card's own autoscale refit is not pointer-driven, so it is not recorded.
  A relayout on the pure mount path (no hidden trace) is still not issued.
- D4: mΩ → Ω divides by 1000 with 12 significant digits; manual range, tick step and bound
  reference lines convert; data export stays in mΩ with the default header. The DCIR explainer
  matches `dcir.py` (ΔV signed by direction, median absolute pulse current).
- D8 values: the export path selects rows only; no value is recomputed. Request bounds
  (`max_points_per_cell` 1 000 to 250 000, finite `x_range`, `row_stride` 1 to 1000) are enforced
  in the backend. Hidden samples are not drawn in the exported image.
- D9: backend and browser stride agree (range first, then every Nth row, last row kept).

## Response to review 1 (2026-12-02)

| Finding | Outcome |
|---|---|
| F1 | Fixed. Membership is `selection.entries` only (`timeCapacityZoomScope.ts`); hiding a Cell, group or series no longer changes `zoomSignature` or `uirevision`. A behaviour test replaces the source-regex check that locked F1 in. |
| F2 | Fixed. `Plot.tsx` resets the applied visibility fit only when an update completes a new declarative figure, never after the user's own relayout. Regression test in `plotVisibilityLifecycle.test.ts` (fails on the previous code), plus a test that a new figure still refits. |
| F3 | Fixed. The wrapper withholds only the echo of its own fit (`isOwnRelayout`: every reported key carries the fit's value); a user relayout during the fit reaches the card. Harness test added. |
| F4 | Fixed in part. All Cells share a 1 000 000-point total (`timeCapacityExportPointBudget(width, cells)`, never below the server's 1 000 per Cell). Hidden Cells are still computed by the route; skipping them and a cancel/progress UI are left for later. |
| F5 | Fixed. Re-entries into the export range are added to `window_break_rows`. Test with overlapping capacity cycles (fails without the fix). |
| F6 | Kept by design and now tested: a non-zero increment between two rests has no polarity to confirm it, so the balance stops (fail-closed); a zero increment is carried. |
| F7 | Fixed. The badge carries `unknown_from_start`; the notice says "The dotted line marks that point" only when a line is drawn and names Cells whose balance is unknown from the first sample separately from those whose stop is outside the shown cycles. |
| F8 | Added: figure route bounds, 404, non-finite range and response size; `row_stride` bounds; same-polarity MB change, rest → rest, a rejected carried row; `unknown_from_start`; export re-entry break. |
| F9 | Fixed: knowledge doc and spec describe the latch as armed by a pointer press only, the hide/refit rules and the shared budget; AGENTS tree guides restored and the new file listed. The notices' window-level Escape listener is kept: they are transient hints, and Escape closing them from anywhere matches the owner's request that they never stay on top. |

## Review 2 (2026-12-02)

Reviewed `git diff 3a53e05e 29cc184e` and the response table above. The Python suite and preflight
were not run; `spec123PlotFeedback.test.ts` and `plotVisibilityLifecycle.test.ts` pass (23 tests).
**Verdict: one important finding left (G1); otherwise the review 1 fixes hold.** F2, F3, F4, F5 and
F7 are resolved as described. F1 is resolved as written (membership no longer contains
exclusions), but the behaviour it was meant to deliver, "hiding keeps a mouse zoom", still fails in
the most common order of actions, for a reason F2 already pointed at: the card decides which axes
the wrapper may refit from the declarative `layout`, and a mouse zoom does not reach that object.
F6, F8 and F9 are accepted as handled.

### G1 — important — Zoom, then hide: the wrapper's fit still overrides the zoom, because the filter reads `layout`, not the zoom state

`TimeCapacityPlotCard.tsx` `plotVisibilityLayoutUpdate` (the memo over `[layout, traceVisibilityLayoutUpdate]`).

The filter drops an axis from the fit only when `layout[axis].range` is set. A mouse zoom stores its
range in refs (`useZoomMemory.stored`, `stackedViewportRef`) and Plotly keeps it through
`uirevision`; the `layout` memo is not rebuilt, because none of its dependencies change on a zoom
(`plotViewportChangeKey` is not one, `refinementLifecycle` is a stable ref). It is rebuilt only when
a refined result arrives or is cleared, or the result, style or pan state changes. Hiding does not
rebuild it either: `scientificRenderSpec` depends on `[currentResult, viewSignature]`, and
`timeCapacityViewSignature` is visibility-neutral by design.

Scenario: two Cells, x and y on Auto, a view or zoom that does not produce a refinement (capacity
axis, a small Cell already at full detail, or a zoom not "worthwhile"). Drag-zoom, then hide one
Cell. `traceVisibility` changes, so `changed.length > 0`; the layout key changes with
`sampleVisibilitySignature`; `layout.xaxis.range` and `layout.yaxis.range` are still unset, so the
update holds the full visible extent for both axes and the wrapper relayouts to it. The zoom is
gone on screen, while zoom memory still holds it and re-applies it at the next layout rebuild.
Before the F1 fix this path was hidden by the zoom reset; now it is what the user gets.
The same root cause answers the coordinator's replacement question in one narrow case: a
replacement that does not rebuild `layout` (a config-only `Plotly.react`, for example when the
modebar button list changes) now counts as `completesReplacement`, resets the fit and refits a
zoomed axis. A replacement that brings new data or a refined result does rebuild `layout`, the zoom
is injected (`zoom.apply`, `retainedX`/`retainedY`), the axis is filtered out, and the held zoom
survives. That case is fine.

From reading the code; not run in the browser.

Fix: decide from the zoom state itself instead of the last built layout. For example give
`useZoomMemory` a `held(): { x: boolean; y: boolean }` reader for the current signature and have
`plotVisibilityLayoutUpdate` drop an axis when the declarative layout has a range **or** zoom
memory holds one for it **or** `stackedViewportRef` holds one for the current `zoomSignature`.
The memo re-runs on a hide because the visible extents change, so reading the refs there is
current; add `plotViewportChangeKey` to its dependencies to be safe. Add a card-level policy test:
"zoom held on x and y → hide yields an empty fit; zoom held on x only → fit contains only y".

### G2 — nit — Renaming a sample resets the zoom

`timeCapacityZoomScope.ts`: the signature is `JSON.stringify(selection.entries)`, and an entry
carries `label_override`. Editing a sample's label is not a membership change but changes
`zoomSignature` and `uirevision`. Fix: map entries to `${kind}:${ref_id}` before joining, as review
1 suggested.

### Checked and fine in round 2

- `isOwnRelayout` and Plotly's key forms: in the bundled plotly.js 2.35 `_relayout` builds the
  event data as a deep copy of the update object it was given (`extendDeepAll({}, aobj)`, taken
  before any implied edits), so the wrapper's own event has exactly the fit's keys and values
  (`"xaxis.range": [a, b]`, `"xaxis.autorange": false`). A user zoom reports `xaxis.range[0]` /
  `[1]` keys, which are not in the fit, and passes through. The only false match is a user
  autoscale that lands during a fit whose content is itself only `autorange: true`; negligible.
- The own-relayout ref is set only around `Plotly.relayout` and the event is emitted before that
  promise resolves, so the echo is always withheld and nothing else is.
- F2: an event-driven `onUpdate` no longer resets the fit (harness: relayout stays at 1); a
  replacement figure with a hidden sample refits once (harness: 2). No feedback loop: the echo's
  `onUpdate` is still ignored while the depth is above zero.
- F4: `timeCapacityExportPointBudget(width, cells)` caps the total at 1 000 000 and never goes
  below the route's 1 000 minimum. It counts hidden Cells too, which only makes it more
  conservative. Hidden Cells still being computed is accepted as deferred.
- F5: re-entries are taken on raw row indices before downsampling and merged with the balance
  breaks; `time_capacity_sampling_metadata` maps them to the next kept row, so a dropped re-entry
  row still yields a break.
- F7: `unknown_from_start` is set only when the first row is unsupported; the notice names the
  three groups separately and mentions the dotted line only when one is drawn.

## Response to review 2 (2026-12-02)

| Finding | Outcome |
|---|---|
| G1 | Fixed. `useZoomMemory` gains `held()`, and the card builds the held axes from it, the stacked viewport (now scoped by `zoomSignature`, so hiding keeps it), an accepted stacked refinement viewport, a live pan and a frozen pan y. `autoFitForUnheldAxes` drops held axes. A held x covers `xaxis` and `xaxis2` (matched stacked axes; the fit names `xaxis2`). The memo re-runs on every pointer-driven relayout (`plotViewportChangeKey`). |
| G1, follow-up found in the browser | The first G1 fix also kept the layout check ("drop an axis whose layout has a range"). That emptied the fit for every axis: Plotly writes its computed `range` back into the layout object it receives (keeping `autorange: true`), so after the first draw every Auto axis looked fixed, and hiding never refit; after an autoscale, the memoized layout also still carried the released zoom. The layout is no longer consulted; Manual axes were already absent from the fit (`fit()` returns for `mode !== "auto"`). |
| G2 | Fixed. Membership maps entries to `kind:ref_id`; renaming a sample keeps the zoom (test). |

Browser check (stacked charge balance, five Cells, hiding LFP-25C-01, the longest): with no zoom the
wrapper relayouts x to the remaining Cells (`xaxis2` 0–57 844 padded) and y to 57 mAh; after a
drag-zoom it relayouts only the unzoomed current axis, and x and y keep 13 470–46 138 / 37.6–91.2;
after a double-click autoscale it again relayouts x and y to the remaining Cells. Before the
follow-up the fit was `{"yaxis3.autorange": true}` alone. The in-app pane was hidden, so the browser
never fired animation frames and Plotly completed each relayout only at the next input; the check
therefore reads the relayout the wrapper issued.


## Review 3 (2026-12-03)

Reviewed `git diff 29cc184e 17284ee3` and the response to review 2. The Python suite and preflight
were not run by me; `spec123PlotFeedback.test.ts` and `plotVisibilityLifecycle.test.ts` pass
(24 tests). Nothing was run in the browser. **Verdict: ready to merge.** G1 and G2 are resolved.
Two small items remain (H1 minor, H2 nit); neither blocks.

### H1 — minor — A stacked viewport now survives switching the stacked view off and on

`TimeCapacityPlotCard.tsx:2897-2903` (reset of `stackedViewportRef` keyed on `zoomSignature`).

The reset used to key on `visibleAutoFitSignature`, which contains `stacked`. `zoomSignature` does
not. The ref is only written while stacked (`pointerDriven && cfg.stacked`), and is cleared by a
pointer autoscale, a navigation reset or a signature change. Scenario: stacked voltage/current,
drag-zoom, switch the current panel off (not stacked), do not autoscale, switch it on again. The
ref still matches `zoomSignature`, so `retainedX`/`retainedY` put the old zoom back and the fit
treats x and y as held, although the unstacked plot in between showed the full range. Before this
commit the toggle cleared it. Fix: add `cfg.stacked` to the key the reset compares
(for example `${zoomSignature}|${cfg.stacked}`), or to `zoomSignature` itself.

### H2 — nit — Held axes do not cover the stacked current panels

`plotVisibilityLayoutUpdate`: only `xaxis`, `xaxis2` and `yaxis` can be held. The stacked viewport
records y for `yaxis` only (`readRange("yaxis")`), so a box zoom drawn in the current panel keeps
its x on a hide but `yaxis2`/`yaxis3` are refit. This matches what the declarative layout already
does on any rebuild (it never retains `yaxis2`), so it is consistent, not a regression. Worth one
sentence in the knowledge doc so nobody reads it as a missed case.

### Answers to the three questions

(a) Held sources.
- Zoom memory, the stacked viewport, the stacked refinement viewport and the live pan mirror
  exactly what the `layout` memo injects (`zoom.apply`, `retainedX`, `refinementViewport`, `liveX`),
  so the fit and the declarative figure cannot disagree about x. None is over-broad: a pointer
  autoscale clears zoom memory and the stacked viewport and clears the displayed refinement, and
  each of those bumps `plotViewportChangeKey` or changes `activeRefinedResult`.
- `frozenY`: at the render of a hide it is still set, so the first fit omits `yaxis`. The
  `visibleAutoFitSignature` effect then clears it (y Auto). The second fit, now with `yaxis`, is
  not applied by the visibility effect on its own (no trace changed). It is applied because
  `frozenY` is a dependency of the `layout` memo: the layout is rebuilt, `Plotly.react` runs, the
  update completes a replacement, the wrapper resets its fit and, with a hidden trace present,
  refits all unheld axes including y. So y is refit after a hide, one figure update later. When the
  action was a show and nothing is hidden any more, no relayout follows, and none is needed: the
  rebuilt layout has no y range and Plotly's autorange then counts only shown traces. With y Manual
  `frozenY` is not cleared, and the fit has no `yaxis` entry anyway.
- Missing: only H2.

(b) Dependencies. Sufficient. The refs are read during render, and every way the held state can
change while a fit could be issued re-runs the memo: a pointer zoom or autoscale
(`plotViewportChangeKey`), a refined result arriving or leaving (`activeRefinedResult`), pan and
frozen y, a signature change. A non-pointer reset (`resetPlotViewportForNavigation`) does not bump
the key, but a fit is only issued on a visibility change or a replacement figure, and both produce
a new `traceVisibilityLayoutUpdate` (the visible extents are rebuilt from the traces), which
re-runs the memo with current refs. `refinementLifecycle` is a stable ref and adds nothing as a
dependency; harmless.

(c) Rest of the diff.
- Dropping the layout check is right: an Auto axis and a Plotly-written range cannot be told apart
  there, and Manual axes never enter the fit. A changed key with no visibility change issues no
  relayout (the wrapper requires a changed trace), so a zoom alone cannot trigger a fit.
- `held()` reads the same signature gate as `apply`, and returns false when zoom memory is
  disabled (stacked), where the stacked viewport takes over.
- G2: `kind:ref_id` is stable under rename and reorder-insensitive only to labels, as intended.
- Tests: `autoFitForUnheldAxes` and the membership signature have behaviour tests. The card wiring
  is again asserted by source regex; acceptable as a tripwire, but it would not catch H1.

## Response to review 3 (2026-12-03)

| Finding | Outcome |
|---|---|
| H1 | Fixed. The stacked viewport reset is keyed on `zoomSignature` plus the stacked flag, so stacked zoom → unstack → restack starts from Auto. |
| H2 | Documented in `state-and-performance.md`: only `yaxis` holds a stacked y zoom; the current panels refit on a hide as on any rebuild. |

