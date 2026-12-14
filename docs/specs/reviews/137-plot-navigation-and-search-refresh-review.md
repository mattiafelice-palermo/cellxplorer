# 137 — Cumulative review of Specs 134.1 to 137

**13 December 2026 · Independent review (Opus 5.5, extra high) · Findings open**

[Spec 137](../137-plot-navigation-and-search-refresh.md) ·
[Spec 136](../136-alpha-startup-and-analysis-readiness.md) ·
[Spec 135](../135-startup-import-and-discharge-energy.md) ·
[Spec 134](../134-fast-tests-and-one-preflight.md)

**Range:** `aaf4985b..49c76c16`. `main` at `f9342460` (Alpha.97) differs from `49c76c16` only in
two test files, so every product finding applies there.

**Verdict:** not ready to release. C1 and C2 are high and are already in the published Alpha.96.
The review found no wrong numbers, lost saves or mixed source revisions.

"Re-run" means the reproduction was repeated separately after the review. "Read" means the code
path was checked again without repeating the run. Other findings rest on the reviewer's evidence.

## Code findings

| ID | Severity | Introduced | Status |
| --- | --- | --- | --- |
| C1 One incomplete Cell blanks the whole analysis | High | 136 | Open · re-run |
| C2 Endless preparation of a plot that cannot be prepared | High | 136, through older retry code | Open · read |
| C3 Lost changes are not rescanned for up to 24 hours | Medium | 136/137 | Open · re-run |
| C4 The merge guard breaks ordinary git commands on `main` | Medium | 134.5 | Open · re-run |
| C5 DCIR suggestions fail after a failed update | Low | 136 | Open |
| C6 "Needs attention" stays after the original file returns | Low | 136 | Open |
| C7 The tab-switch dialog can save the wrong opening range | Low | 136 | Open |
| C8 Legend names break inside decimal numbers | Low | 135.1 | Open |
| C9 A live update resets a zoomed right axis | Low | Not checked | Open |

### C1 · High · One incomplete Cell blanks the whole analysis

`backend/app/services/analysis_refresh.py:329-347` (`_WITHHELD`, `require_complete`), called by
every plot route, `cycles_compute.py`, `family_compute.py`, `time_capacity_compute.py`,
`mcp_time_capacity.py` and `portable_analysis.py`.

Delete a Cell that an analysis uses, or leave one Cell offline without a cache. All plot routes
now return HTTP 409 and the other Cells are not drawn. On the same library, `aaf4985b` returned the
other Cells with a `missing_reference` or `continuation_source_missing` badge. Hiding the sample
does not help. Only removing it does.

Spec 136 choice 12 covers missing required raw data. It does not mention deleted references or
withholding the remaining Cells.

**Suggested fix:** plot the complete Cells and badge the missing one. Keep refusing exports and
portable reports if the owner wants that. At minimum remove `missing_reference` from `_WITHHELD`.

### C2 · High · Endless preparation of a plot that cannot be prepared

`backend/app/services/cache_maintenance.py:975-980` clears the warm-up fingerprint on any error, so
the next idle pass prepares the same plot again. A saved plot refused by C1 is retried about every
two seconds. The reviewer measured about 28 activity rows a minute in three runs. Real jobs were
pushed out of Processing and the toolbar stayed on a failure count. Removing the missing sample
stopped it.

The retry code is older than this range. C1 is what makes a permanent error common.

**Suggested fix:** record a lasting unavailable state for a refused plot until its selection or
sources change. Fixing C1 alone leaves the loop possible for other permanent errors.

### C3 · Medium · Lost changes are not rescanned for up to 24 hours

`backend/app/services/import_search_live.py:20` (`SCAN_RETRY_DELAYS`) and `_recover`.

After four incomplete scans, for example because one subfolder cannot be read, the location waits
24 hours. During that time lost notifications, a watcher reconnect and a launch set to "Every
launch" queue no scan. The tooltip promises a scan after reconnecting or losing notifications.

**Suggested fix:** let these three events bypass the wait, or cap it at a few minutes.

### C4 · Medium · The merge guard breaks ordinary git commands on `main`

`.githooks/reference-transaction`, reproduced in a throwaway repository. With the guard installed,
`git pack-refs --all` and `git reset --hard` without movement exit 128. `git gc` fails because it
packs refs. `git stash` exits 1 although the stash is created.

`AGENTS.md` release step 6 also still commits the version bump directly on `main`, which the guard
refuses.

**Suggested fix:** accept a transaction where old equals new, allow ref packing, and update the
release steps.

### C5 to C9 · Low

- **C5** `routers/analyses.py:1354`, `DcirPlotCard.tsx:403-416`. After a failed update every plot
  route serves the previous data, but `/dcir-protocols` returns 409. Send the expected source
  revision and treat the route as an editor read.
- **C6** `analysis_refresh.py:207-274`. If the original identical file returns, Check leaves
  `needs_attention`, so exports and Duplicate stay blocked until Check and update runs.
- **C7** `AnalysisEditor.tsx:5528-5541`. "Save as new plot" in the tab-switch dialog works while
  the opening range is unresolved. It stored cycles 1–3 of a 193-cycle Cell. This misses Spec 136
  choice 14.
- **C8** `plotting/legendPlan.ts:46`. A name may break after any full stop, so "1.2 M LiPF6" can
  split into "1." and "2 M LiPF6". Image exports share the planner.
- **C9** After a live source update, Cycles keeps the X and left Y zoom but resets the right axis.

## Visual and usability findings

| ID | Severity | Introduced | Finding | Suggested fix |
| --- | --- | --- | --- | --- |
| V1 | Medium | 136, with C1 | Error text uses internal terms and names no Cell. Below it, "Add cells or replicates to start plotting" appears with Cells selected. Recap says "No samples selected." with three listed. Retry is cut to "Retr" in some widths. | One notice naming the Cell, with Check and Remove. Hide the empty-state text during an error. |
| V2 | Medium | 135.1 | With 69 Cells the Cycles card grows to 2,100 px for the legend, while the data area shrinks from about 370 to 208 px. The Y title runs into the info icon. | Keep the full data height whenever the legend extends the card (`legendPlan.ts:110`). |
| V3 | Low | Partly 137 | File search settings use "candidates", "headers", "recursive subscription" and "Fallback refresh interval", a nine-sentence tooltip and four status texts at once. | One status per location, a short tooltip, counts under details. |
| V4 | Low | 136 | The failed-update popover offers "Reload library details", which does not fix the problem. | Offer Check and update, and say the file could not be read. |
| V5 | Low | 135.1 | "Legend size" and "Legend font size" are the same setting in two places. | Keep it under Legend only. |
| V6 | Low | Not checked | A running job's progress turns red when an older failure is unseen, and its count appears twice. | Primary colour for running jobs, a separate red failed badge. |
| V7 | Low | Partly older | "Preparing cycle plot" shows blurred text, a progress bar and a spinner together. | One indicator. |
| V8 | Low | Partly 135.1 | The export panel shows the size twice, and a layers-only option sits under Download PNG. | One size. Move the option to the layers section. |
| V9 | Low | Not checked | "Overview budget · 4,000 points per cell" is unexplained. The extend-range icon overlaps a right-axis label. | Plain wording. Move the icon clear of the axis. |

### Older than this range

- "Save as" in the plot header and "Save as new plot" in Saved plots do the same thing.
- "Registration is being committed…" appears after the import has finished.
- Cell Database columns and the second badge are cut off at 1500 px.
- At 1280 × 800 the Style panel opens mostly off-screen.
- Analysis Database times appear one hour behind saved-plot times, probably UTC shown as local
  (`AnalysisDatabaseTable.tsx:130`).

## Checked and sound

- The Time/Capacity resize collapse stays fixed at four window widths and with Style open.
- Box zoom, Escape, wheel zoom, stacked panels, zero-width drags and signed axis minimums.
- Recipes save during updates. Failed updates keep the previous results usable and labelled.
- Long legend names on screen, double-click editing, and PNG layers that recombine to the full image.
- No migrations in the range and no change found that needed a `CALC_VERSION` bump.
- 13 focused backend modules and 4 frontend files passed. The full preflight was not run.

## Not covered

- Overlapping update batches on the same Cells, SVG and PDF export, transparent backgrounds and
  Shift + drag panning.
- C-rate and Chargeability with real content. Steps and DCIR were seen only in their empty states.
- `run_backend_tests.py` and the `test_worker*` changes, `ReleaseIntroduction`,
  `cellPreviewSession.ts` and `AnalysisWorkspaceTabs.tsx` were not read.
- The Windows title bar, splash and setup window were reviewed from code only.
- A real release or GitHub workflow run.

## Implementation follow-up for review

Branch `codex/137-cumulative-review` from `f9342460`, development Alpha.98.
The original review above records the findings before this follow-up.

- **C1, V1, V4.** A disconnected file with complete cached data remains visible with
  the existing offline callout. If required data really is missing, the editor recomputes
  using the other complete entries. A replicate group with an unavailable member is
  omitted as a unit. The notice identifies affected samples and offers removal or a
  targeted check where the Cell still exists. Exports of incomplete results stay blocked.
  Opening the editor does not request a source check.
- **C2, C3.** Idle warm-up remembers refused plots until inputs change or a retry is
  requested. A missing thumbnail write gets one retry. Reconnection, lost events and
  launch recovery bypass backoff while ordinary incomplete scans retain their delay.
- **C4.** The tracked hook permits same-tip updates and verified packing. Release
  changes go through a branch. The installed shared hook was left for reviewed upgrade.
- **C5–C7.** DCIR suggestions use the editor revision. Check can clear a failed
  update after verifying an unchanged checksum. New plot saves check range readiness
  on submission, including the keyboard and tab-switch paths.
- **C8, C9, V2, V5, V8, V9.** Keep decimal labels together, reserve original plot
  height when extending the paper and restore the Cycles right-axis zoom. Consolidate
  legend and layer controls, clarify overview sampling and move the range button.
- **V3, V6, V7.** Put location counts under Details. Separate active work from failure
  counts. Show a single preparation indicator for Cycles.
- **Earlier usability issues.** Keep one save action on drafts, use timeless import
  confirmation text, wrap Cell status badges, bring Style into view and interpret
  zone-less analysis timestamps as UTC for display, sorting and filtering.

### Checks on synthetic data

- Windows Edge using an isolated temporary database. A cached offline Cell and
  an online Cell both plotted with a missing third reference. Removing access to
  required cached data produced a named omission. With only a missing Cell the
  editor remained available with no plot, export or misleading selection hint.
  All six compute families returned offline notices on their first request.
  Steps and DCIR had no configured series. Chargeability had no matching events.
- During an intentionally held incremental update a draft could be saved while
  exports were disabled. Export controls returned when the batch completed.
- The Style panel fit inside 1280 × 800. At 1500 px both status badges were visible
  and a scrollbar provided access to all columns.
- A temporary Git repository allowed same-tip reset, stash, pack-refs and gc, and
  rejected a direct main commit and deletion with and without an expected old ID.
- Full preflight passed all four stages in 130.39 seconds, including version consistency,
  387 local test files and modules, type checking and production bundling. That local
  count includes an unrelated untracked test outside this branch.
- No installed application, live library, shared search folder, release or installer
  was used for these checks.

### Samples panel follow-up

Compact mode shows the first ten entries in panel order after sorting. Closed and empty
folders use no sample slots. A partial folder keeps its total, visibility control and full
membership. Search and bulk selection temporarily lift the limit. The panel state is local
to the editor and does not change the saved recipe.

An isolated Edge check plotted 65 synthetic Cells. With four in a closed folder the
preview showed ten entries, including eight of a fifteen-member folder, and **+51 more**.
Expanding, folding, reopening, searching for a member of the closed folder, clearing the
search and entering and leaving bulk selection kept all 65 traces. Opening and closing
folders updated the count. The focused panel and editor suites passed 27 tests.
