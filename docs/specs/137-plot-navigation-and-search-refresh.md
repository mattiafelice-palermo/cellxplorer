# 137 — Plot navigation, axis ranges, search refresh and Processing failures

**Implementation for review · 13 December 2026 · Baseline 7a81e17f (Alpha.96)**

This is one implementation batch. The planning change contains only this document and its
index entry. Start implementation on a fresh branch from the main commit containing this plan.
Follow [the visual style guide](../agent-knowledge/visual-style-guide.md) and the
[spec lifecycle](README.md#lifecycle).

Review document: [Cumulative review and follow-up](reviews/137-plot-navigation-and-search-refresh-review.md).

## What was observed

Checks used the original components with synthetic traces and jobs, a simulated watcher and
read-only inspection of saved Alpha settings. They did not exercise an installer upgrade.

| Report | Baseline evidence |
| --- | --- |
| Escape during a box zoom | The box remained and releasing the mouse still applied the zoom. |
| Dragging across stacked panels | The box stayed within the starting panel. The panels have different vertical scales. |
| Thin rectangles | A long drag only 2 px high zoomed X alone. A tall drag 2 px wide zoomed Y alone. Plotly expands the short dimension. |
| Current reduced to spikes | The saved Performance analysis had manual Y2 limits of 86–101 in Cycles and unstacked Time/Capacity. Enabling lower current reused those limits and clipped a synthetic ±100 mA signal. The origin of the saved limits is unknown. |
| Negative CE minimum | Typing `-0.25` in the shared number control produced `25`. Intermediate strings were lost. |
| Indexing after launch | Connecting a watcher queued recovery even with a just-completed scan and either 24-hour or manual fallback. The catalog survives restarts and compatible updates. |
| Processing shows “1 failed” | Viewing and reopening Processing left the chip visible. The tab counted all retained failures independently of the header. |

The following design choices resolve open questions for implementation. Keep the two vertical
scales independent, retain the current startup default with an opt-in reuse period, and clear
failure indicators on viewing Processing. Record any subsequent product decision here.

## 1. Cancel a zoom and respect the rectangle

Start at `frontend/src/components/Plot.tsx` and the analysis editor under
`frontend/src/features/analyses/editor/`. Trace the shared handlers in
`plotting/plotNavigation.ts`, `plotNavigationRuntime.ts`, `plotRuntime.ts` and `zoomMemory.ts`
through `families/time-capacity/TimeCapacityPlotCard.tsx` and `timeZoomMotion.ts`.
Plotly owns the native box gesture today. Keep one owner per gesture and use the existing
range, history and refinement path for a completed zoom.

- While dragging a zoom box, Escape immediately removes the preview and cancels that gesture.
  Further movement and release, including outside the plot, must have no effect until a fresh
  press. Leave ranges, zoom memory, undo history, saved state and detail requests untouched.
  A subsequent normal drag works immediately. Idle Escape keeps its current meaning.
- Apply the usual click-versus-drag test to the gesture as a whole. Once a drag qualifies,
  honor both nonzero dimensions, however narrow. A click or a genuinely zero-area rectangle
  does nothing. Never substitute a full axis. Use the same coordinates for preview and commit,
  including app scaling, reversed axes and supported logarithmic axes.
- Anchor to the starting subplot. Clamp the rectangle at its plot edges even when the pointer
  crosses the gap. Apply matched X to both panels and Y only to the starting panel and its
  applicable overlay axes. Preserve the other Y range through redraw and data refinement.
  A single vertical box across voltage and current would give the same pixels two meanings.
  Do not add a cross-panel mode in this batch.
- Clean up previews, capture and listeners on cancellation, lost capture, blur and unmount.
  Keep ordinary pan, wheel, Shift mode reversal, Alt actions, Ctrl point selection in Cycles
  with its own Escape, double-click editing/reset and manual bounds working. Leave unrelated
  keyboard and dialog handling alone. Exclude transient overlays from exports.

**Acceptance.** Exercise real press/move/key/release sequences in a browser on single and
stacked plots. Try both drag directions, both starting panels, an edge crossing, 2 × 100 and
100 × 2 px, a click, a zero dimension and Escape followed by more movement. Compare actual
axis ranges to the drawn corners within pixel precision. Check that cancellation causes zero
zoom commits and a successful gesture commits once. Cover app zoom at 100% and a scaled value.

## 2. Give stacked current an independent range

Trace `currentPlotStyle` and `writeScopedStyle` in `plotting/plotStyle.ts`, `axisLayout` in
`plotting/plotAxisLayout.ts`, `TimeCapacityPlotCard.tsx` and `timeCapacityZoomScope.ts`.
Testing whether the old range intersects the new data misses partial clipping.

- When adding a lower current panel, start its current axis in linear auto range. Fit all
  finite values of the visible current series over the displayed X domain, including negative
  discharge, zero when present, and positive charge. Use the established padding and safe
  constant/empty-series behavior. Check voltage and charge-balance views.
- Scope bounds and live zoom to the plotted quantity, units and panel. Changing to a different
  current representation, including C-rate or current density, must not inherit unrelated
  numbers. Preserve valid main-panel ranges, shared X, CE settings, unrelated tabs and plots.
  Removing current must restore the prior axis configuration where applicable.
- A deliberate manual current range must survive redraw, refinement, save and reopen in the
  same context. Prefer that matching range on return. Respect existing saved current plots
  whose intent cannot be inferred. Keep reset/auto available. Never infer CE from the numbers
  86 and 101, rewrite all saved plots or discard a style template.

**Acceptance.** Start unstacked with Y2 fixed at 86–101 and a trace spanning −100 to +100 mA.
Stack current, verify both extrema are visible, set an intentional narrower range, save,
reopen, change units and toggle stacking. Check the original CE range, an independent plot,
hidden series, flat data, reset, thumbnails and exported figures against the editor. No
scientific calculation, resampling policy or cache version change is required.

## 3. Preserve signed numeric edits

Inspect `frontend/src/components/DebouncedInputs.tsx`, `plotting/PlotStylePanel.tsx` and
`plotting/ReferenceLinesEditor.tsx`. Audit other callers of the shared control and document
which signed fields were checked. Include X, Y and Y2 limits, CE minimum and maximum, current,
voltage, charge balance, reference positions and span endpoints wherever signed values apply.

- Keep the exact local draft while editing, including `-`, `-0.` and partial decimals.
  A debounce pause must neither erase a partial edit nor publish a spurious number or reset.
  Commit valid finite numbers through the existing change path, including paste, Enter and
  blur. Clearing an optional bound returns to auto. An incomplete invalid edit on commit
  restores the prior value or shows validation without applying it.
- Retain ordering, logarithmic positivity and domain checks. Keep counts, cycle identifiers,
  widths, durations and other genuinely constrained controls within their existing limits.

**Acceptance.** Type `-0.25` character by character with pauses beyond the debounce, replace
an existing value, paste a negative, enter zero, clear, blur a lone minus, and save/reopen.
Verify the plotted and persisted number, including on CE. Exercise representative positive-only
and integer controls. No stored measurements or scientific validation rules change.

## 4. Make startup folder walks configurable

The persistent search catalog and the folder traversal serve different purposes. A walk
discovers changes made while the app was closed. Unchanged paths with matching size,
`mtime_ns`, metadata version and reusable header state can reuse their metadata. A progress
count of candidates alone does not demonstrate a rebuild or re-read of every header.

In `backend/app/services/import_search_live.py`, inspect `LiveRoots._recover` and
`refresh_deadline`. Connected roots normally respond to filesystem events. The default
fallback for unavailable monitoring is 24 hours plus a stable per-location stagger of
0–1,799 seconds, subject to retries. “Manual only” disables the fallback timer. Initial
watcher connection, reconnect, overflow and incomplete scan recovery have separate triggers.
Keep this distinction visible in Settings.

### Per-location policy

In **Settings → File search → Refresh settings**, add **Scan on startup** next to
**Fallback refresh interval**. Offer **Every launch** (existing default), **Reuse for 1 day**,
**Reuse for 3 days** and **Reuse for 7 days**. Explain that live changes are still watched,
changes made while closed may be missing until the next scan, and **Rescan** checks now.
Show the last successful scan and any pending catch-up time or reason for waiting. Keep the
default fallback for new locations independent. Update help that describes connected scans.

Extend the root object in `GET` and `PUT /api/import-search/settings` with
`startup_reuse_hours` in `{0, 24, 72, 168}`. Missing means 0 (every launch). Validate writes
and preserve values across unrelated settings edits, restarts and upgrades. Keep
`refresh_hours` independent. Use existing root status for the last success and expose any
additional pending deadline as a nullable UTC timestamp. Preserve existing clients and root
IDs. Use the existing settings storage and disposable catalog.

1. Start monitoring eligible locations promptly and keep cached search results available.
   At initial connection only, defer the ordinary recovery walk if a compatible complete
   scan succeeded less than the chosen interval ago. No traversal, header work or running
   job for a skipped walk. A version change alone must not invalidate compatible state.
2. Measure from the last successful full traversal. Launches, watcher events, failed or
   partial attempts do not extend the window. A deferred startup creates one pending
   catch-up at expiry while open or on the next eligible launch. A successful intervening
   full scan satisfies it. Do not start a recurring timer for a continuously connected
   root after catch-up. Coalesce simultaneous triggers and respect the existing queue.
3. Keep explicit rescans and Refresh all via `POST /api/import-search/refresh`, rebuild,
   earlier due fallback, and genuine recovery effective. Never defer required work for new,
   reconfigured or invalid catalogs, lost notifications, reconnect after a monitoring gap,
   overflow or incomplete scans. Preserve pause, disabled roots, network load safeguards,
   retry backoff and Spec 136 handling of inaccessible folders. An offline root keeps its
   last known results. Avoid synchronous network I/O on startup and status polling.

Coordinate `backend/app/routers/import_search.py`, `services/import_search_index.py`,
`import_search_live.py`, `import_search_catalog.py` and `import_search_worker.py` with
`frontend/src/importSearch.ts`, `components/FileSearchSettings.tsx` and
`components/SearchIndexProgress.tsx`. Leave imported Cell monitoring, cache preparation
and scientific data independent.

**Acceptance.** Use a fake clock, fake watcher, isolated catalog and counted traversal/header
calls. Test a legacy config, two roots with different policies, immediate restart, repeated
launches, exact expiry while open and closed, events during deferral, manual refresh before
expiry, and fallback including manual only. Verify connected default startup walks once and
reuses unchanged headers. Cover settings round trips, incompatible metadata, incomplete
scans, pause/resume, offline/reconnect, overflow and failure/retry. Verify that a file added
while closed appears on the promised catch-up and that no duplicate scan follows.

## 5. Clear the failure chip when Processing is viewed

In `frontend/src/components/ActivityCenter.tsx`, `BackgroundActivityController.tsx` and
`frontend/src/activityAcknowledgement.ts`, replace the separate retained-failure count and
highest-ID acknowledgement with one set of unseen failures. Inspect job identity and retention
in `backend/app/services/background_jobs.py`. Jobs can finish out of order and IDs can restart.

- Count each unseen failure once. Use the same unread state for the header and Processing
  chip. When the visible Processing tab successfully presents failures, acknowledge those
  failures, including newly presented failures while the tab stays open. Remove the chip
  immediately and show the usual active count if work is running.
- Keep each failed row, status, timestamps and expandable error details available under normal
  retention. Opening Updates or AI, a hidden tab, a loading state or a failed fetch cannot
  acknowledge unseen jobs. Keep update notices and other badges independent.
- Persist bounded identities scoped to the library, for example job ID plus immutable start
  timestamp. Handle legacy storage, unavailable storage and backend restarts safely. An older
  running job that fails later must still alert. Do not delete jobs or introduce polling.

**Acceptance.** Simulate one failure alongside indexing. Open Updates, then Processing, close,
reopen and reload. Check the header, chip, running count and retained error details. Repeat
with multiple failures, a later failure with a smaller ID, ID reuse after restart, a failed
fetch and another library.

## Delivery and verification

1. Record the fresh implementation branch below. Work through gestures, current ranges,
   numeric editing, search policy and failure acknowledgement in order. Add focused regression
   tests alongside each change. Keep the implementation together for review.
2. Follow existing compact Mantine control and badge geometry. Check light, dark and Auto,
   keyboard focus, accessible names and Escape, readable contrast and non-color status cues.
   Test narrow desktop widths, scaled UI and long network paths with full text accessible.
   Keep refresh controls stable during loading, prevent duplicate saves and show a recoverable
   error with the last confirmed settings if saving fails.
3. Use synthetic data and isolated test roots. Run focused backend pytest and frontend behavior
   checks, then `npm run build` in `frontend` (TypeScript and Vite). Record browser checks,
   measured results and any unverified desktop cases. Avoid the user's live library and shares.
4. Run the repository cost check against main on committed changes and
   `python scripts/preflight.py --full`. Push the implementation branch for review. Keep
   implementation merge, installer changes and release outside this handoff.

## Implementation record

Branch `codex/137-plot-navigation-and-search-refresh` from main `8f780d7a`.

Development version 0.29.0-alpha.97. No tag or installer. The implementation is one review batch.

### Decisions and evidence

1. The shared navigation runtime owns mouse and pen boxes on numeric plot areas. The 4 px
   gesture threshold applies to total motion in graph pixels. The preview and commit share
   one clamped rectangle. Capture loss, blur, cancellation and detach discard the preview.
   Only release submits a GUI relayout. The Time/Capacity card retains the opposite panel
   and overlay ranges explicitly across replacements. Ctrl selection stays with Cycles.
2. On an explicit stacking, view or left-current change, store the old axis and title on
   that plot and restore a matching entry or start linear Auto. Leave saved Y2 untouched
   on load. The optional right current has an independent automatic scale. The shared
   layout used by previews and exports pads finite current values by 4% with the existing
   flat-data fallback. Preserve main zoom separately from secondary units and bounds.
3. DebouncedInputs uses Mantine's decimal string. Partial edits wait, explicit empty
   optional fields clear, and invalid final edits revert. Reviewed X/Y/Y2 bounds for CE,
   voltage, charge balance and current, reference positions, span endpoints, rotation and
   offsets. Checked the constrained callers in cycle and Time/Capacity settings, SOC
   calibration, image export, legends, series shades, ticks and plot headings.
4. Store the opt-in period in each root setting. Old clients can omit it on unrelated edits.
   A catalog with no evidence of compatible discovery and metadata settings needs one
   confirming scan. A healthy subscription then has only its deferred catch-up, measured
   from full success. A successful manual scan satisfies it. Events leave the deadline
   alone. The fallback interval and network acknowledgement remain independent.
5. The header and Processing use one unseen set keyed by library, ID and start timestamp.
   The existing poll requests up to the backend retention limit of 30 jobs. Keep up to
   100 seen identities per library. A legacy high-water mark cannot identify a failure,
   so retained failures may appear once again. Storage errors leave in-memory state usable.

### Verification

- `python -m pytest -q tests/test_import_search_startup.py tests/test_import_search_live.py::PolicyTests --durations=6 --tb=short` passed 11 tests. Synthetic local discovery with a fake header reader
  counted two walks and one header for two default launches, no increase on a deferred launch,
  then one walk and one new header at expiry. Fake clock and watchers covered restart, retry,
  pause, notification loss, offline recovery, manual refresh and fallback.
- `node --test frontend/tests/{plotNavigation,timeCapacityTraceRenderer,spec123PlotFeedback,plotAxisLayout,activityAcknowledgement,importSearch}.test.ts` passed 74 tests (paths supplied individually).
  The shared renderer produced −108 to +108 mA and −54 to +54 C on the synthetic ±100 mA
  trace. A manual −5 to +20 mA survived JSON round trip and unit and stacking changes.
- `npm.cmd run build` in frontend and `python scripts/check_versions.py` passed.
- Temporary isolated React fixtures used production components and synthetic data.
  Headless Edge measured five gestures including both 2 px strips, crossings from both
  panels and Shift in Pan mode at 100% or 125%. Drawn corners and final ranges agreed
  within 1 screen pixel. Each successful box committed once. Escape followed by outside
  release and zero height committed nothing. Checked click, double-click reset and Escape
  inside a modal. With 520 ms between keys, minus, negative zero and trailing decimal did
  not publish. A synthetic CE axis reopened at −0.25 after reload. Also checked replacement,
  negative insertion, zero, clear, invalid blur and a positive integer minimum.
- The in-app browser verified independent startup and fallback selections, Updates and AI
  preserving the failure, Processing reverting to the active count, retained timestamps
  and error text and reload. Edge checked Light, Dark and Auto at 860 px and 125% zoom,
  a long synthetic path, keyboard operation, save failure and retry, failed job fetch,
  lower IDs arriving while open, ID reuse and independent libraries.
- Not exercised in the live Alpha window, installed WebView, real database or on a share.
  Save/reopen used serialized specs and browser fixture storage. Preview/export checks
  used the shared renderer, without a desktop thumbnail or image-file comparison.

### Review checkpoint

The checks below ran on [implementation 611ad72a](https://github.com/mattiafelice-palermo/cellxplorer/commit/611ad72a7d23c9dfbe68f2f82e600605a979211c)
against main at `8f780d7a`. The [branch diff](https://github.com/mattiafelice-palermo/cellxplorer/compare/8f780d7a...codex/137-plot-navigation-and-search-refresh)
includes the subsequent verification record. Independent review is pending.

- `python scripts/check_test_cost.py --base main --json .test-cellxplorer/cost137.json`
  passed. Spec 137 added 299.662 ms of the 500 ms allowance. Three existing wheel timer
  tests produced timing warnings. No exception was used.
- `python scripts/preflight.py --full` passed all four stages in 138.93 s, including
  version consistency, all 387 local test files and modules, frontend type checking and
  the production bundle. The local count includes the pre-existing untracked
  `tests/test_convert_neware_protocol.py`, which remains outside the branch.
