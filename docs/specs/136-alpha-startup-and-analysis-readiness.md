# 136 — Alpha startup, analysis readiness and cycle navigation

**Bugfix · 13 December 2026 · Windows Alpha 0.29.0-alpha.95 · baseline `923e8e44`**

The owner reported six problems during the first minutes after an upgrade. Investigate them
together under the same startup workload, then verify each fix independently. The highest
priority is scientific correctness. **Never display an incomplete calculation as the current
result.** A legitimately short experiment and an intentional three-cycle viewport must still work.

Review document: [Investigation and verification for all six reports](reviews/136-alpha-startup-and-analysis-readiness-review.md).
Implemented on `codex/136-analysis-readiness` for Alpha.96. The [handoff log](136-agent-coordination.md)
records the formal review cycle. The incident evidence below remains the original baseline.

## Owner correction after Alpha.96

This supersedes review R5's proposed activation check and the image fallback. Preserve
the full interactive editor on ordinary opens, tab switches, updates and failures.
Opening or returning to a tab must never initiate source checking. Honor manual actions
and the Settings schedule. Drop the editor polling timer. A normal open uses the
registered revision and extent delivered with the recipe.

While the incremental update is running, keep the last complete dataset navigable,
including on a cold open. Show a compact status chip inside the editor. Switch to
the new revision after the whole update succeeds. Preserve the selected view and
withhold publication when the visible result is historical or incomplete. On failure,
continue using the last complete inputs and identify the affected Cells. When no
complete inputs can be proven, keep the controls available and leave only the data
area unavailable. Never substitute an image for the editor.

### New data outside the X range

In Cycles and Time/Capacity, compare successive complete overviews of the same view.
Refit automatic X when new data arrives. Preserve an explicit upper limit or mouse zoom
and point to the right end of the X axis when a visible series grows beyond that limit.
Offer **Extend range** and **Keep current**. Extend only the upper bound in the current
view. Preserve the lower bound, Y settings and cycle selection. Leave saving the plot
to the user. Dismissal leaves a small control to reopen the notice. Ordinary tab
switches, an already cropped plot and viewport refinements must not trigger notices.

### Verification of the correction

The production web bundle ran in headless Edge against a temporary backend, synthetic
Neware data and a separate browser profile. With two analyses open, 20 returns after
route activation retained the same editor and plot nodes. The request trace contained
no source maintenance, readiness or previous-plot requests during those switches.
The test waited for both the selected tab and the route because the workspace paints
before it commits the URL.

With incremental reading enabled, the test held the second source during a scheduled
update. The previous 19-cycle dataset remained navigable from 1–12 through 8–19.
Reloading during the hold restored an interactive 1–12 plot. Releasing the update
made 9–20 available without another reload. In a separate failure case, reopening
and advancing to 2–13 still worked. These checks compared plotted cycle IDs and
control positions. They did not exercise an installed desktop package.

In isolated Edge runs with the production web bundle, an update from 19 to 45 cycles
left manual X at 1–10 until Extend was clicked. The notice could be dismissed and
reopened. Time/Capacity Auto X expanded from 969 to 2,295 minutes without a notice.
Mouse zoom retained both axes through adoption on both plots. Extending a zoom
preserved the lower X bound and Y range.

### First click on New

Keep the pre-136 plot layout in all six families. Range discovery uses the ordinary
Time/Capacity card and reserves the space for navigation while the range is unknown.
The highlighted family and the New action use the same committed selection. The old
delay between the two predated Spec 136 and could start a Time/Capacity draft even
after a different tab had lit up.

In a temporary Edge profile with synthetic data, the pre-136 Time/Capacity workspace
went from 420 to 686 to 746 px. The regression inserted a 46 px status row in place
of the card. With delayed responses and New clicked on the frame after tab selection,
all six families now stay at least 420 px high and open their own full cards. The
45-cycle example first displays cycles 16–45. A settled Cycles tab did not reproduce
the collapse independently.

## Remaining behaviour choices

This list compares Alpha.95 (`923e8e44`) with Spec 136 through `8ee90656` after
the editor corrections and the layout fix above. It excludes Spec 137's later
startup scan, mouse navigation, axis editing and failure acknowledgement changes.
The recommendations are for review. These behaviours are unchanged by the layout fix.

| ID | What changes for the user | Recommendation |
|---|---|---|
| 1 | An incomplete folder listing keeps the searchable catalog and any working file watcher. Automatic retries back off for 30 seconds, 2 minutes, 10 minutes, then a day. The delay survives restart. Manual refresh bypasses it. | Keep. Accessible folders remain useful. A recovered folder can take longer to reconcile automatically. |
| 2 | Repairing missing raw data keeps an existing cycle summary only if the new calculation matches exactly. Diagnostics distinguish actual writes from probes and reuse. | Keep. This avoids redundant writes without relaxing validation. |
| 3 | Reading a Cell's plot index can proceed while an unrelated Cell writes its cache. Previously that contention could force a much larger read. | Keep. This reduces one source of lag. It does not establish the cause of the reported minute-long delay. |
| 4 | An unseen What's New waits for startup dialogs to close and rechecks dismissal. A long dialog used to suppress it for that launch. | Keep if the introduction should appear once. Manual opening still works. |
| 5 | Saved-plot preparation starts a Processing job on a calculation cache miss. An interrupted handoff used to leave a job running without a calculation. | Keep. Activity more closely tracks real work. |
| 6 | Opening and metadata or preview lookups have a 30-second limit per request. Scientific reads have 120 seconds. Retry is available. The backend may finish after a timeout. | Review the durations for large datasets. Keep a way out of a stalled read. Writes are not automatically repeated. |
| 7 | Opening an analysis reads the registered Cell information with the recipe. A changed draft selection can request library metadata. Source jobs, imports, library changes and update notices refresh that information. | Keep. Only explicit actions and configured schedules should check source files. A location badge can reflect the last check. |
| 8 | Update notices consider the entire analysis selection, including replicate members. While relevant changes are unresolved they show preparation or attention and withhold the added-cycle count. | Keep. The first file to finish cannot speak for the whole analysis. |
| 9 | During replacement the editor can use the previous complete rows and matching metadata, including on reopen. Cleanup protects the old cache while needed. The selection advances together. | Keep. This costs temporary disk space and allows continued navigation. |
| 10 | A compact Updating chip appears after 350 ms. A failed update identifies affected Cells. With no complete input set, the controls stay available and the plot area waits. | Keep a clear distinction between previous and current results. The wording and delay are optional. |
| 11 | While the analysis is waiting, saving edits, updating saved plots, duplication, preview generation and exports can pause. Unsaved edits need the tab to stay open. | Review whether to allow separate draft-only saves. Keep publication of historical or incomplete data blocked. |
| 12 | Results, saved figures, portable reports and affected MCP operations check the selected inputs and reject incomplete or superseded work. Missing required raw data cannot count as a genuine empty protocol match. An unrelated offline Cell does not invalidate the selection. | Keep. This protects scientific correctness even when an update finishes during a request. |
| 13 | Old Steps, DCIR, Chargeability and C-rate result entries require fresh computation. Old rendered assets can regenerate. Cycles and Time/Capacity results can be reused with valid evidence. | Keep. This is a one-time compatibility cost for affected entries. It does not require rebuilding every raw file. |
| 14 | A new Cycle-aligned plot waits for the confirmed range and opens on up to the latest 30 cycles. A deliberate saved subset or a genuine three-cycle experiment stays short. | Keep. The last-30 intent predates Spec 136. Discovery rows stay hidden. |
| 15 | Rapid cycle navigation allows the newest queued range to proceed after 150 ms even if an older request is still running. A retained plot is labelled during replacement. Save and export wait for the requested view. | Keep. An older reply cannot overwrite the user's last choice. |
| 16 | Time/Capacity zoom keeps the complete overview while detail loads. Only matching, complete batches replace it. A failed refinement leaves the overview available. | Keep. Partial detail must never look like the full selection. |
| 17 | In Cycles and Time/Capacity, automatic X refits on update. A manual upper limit or zoom stays put. If a visible series grows beyond it in a comparable view, Extend range or Keep current is offered. Extension changes the draft and preserves the cycle selection. | Keep automatic fitting. The prompt is optional. Dismissing it leaves a way to reopen it. |
| 18 | The backend still remembers recent overview references and can store one previous image per saved plot. The previous-plot endpoint remains. The editor no longer requests either fallback. | Candidate for removal after checking other callers. This storage is separate from the complete Cell inputs in item 9. |

Alpha.96's activation check, editor polling and replacement screen with a read-only
image are gone. Incremental reading remains enabled. Spec 136 did not change
`CALC_VERSION` or introduce the Time/Capacity result schema transition from 20 to 21.

## Incident evidence

The previous long-running session used Alpha.61. A short Alpha.81 session migrated the database
to revision 0009 and ended without a clean shutdown. Alpha.95 started at 10:10:52 Paris time.
The following are observations from that morning, not established causes.

- The scheduled source monitor checked 457 Cells, updated 13 changed sources and recorded zero
  errors. A separate search catalog already contained 8,822 entries from before the launch.
  One location reported unreadable headers. Another reported an incomplete folder scan and
  subsequently returned to scanning. The app was still writing to the search index.
- File creation times showed 54 new raw and 54 new per-cycle Parquet files. Counting files
  does not establish how many unique sources were rebuilt or why. One raw-cache read warned
  about missing requested columns. Check the actual exception before diagnosing corruption.
- Alpha.61, .81 and .95 share `CALC_VERSION = 1.6.5`, raw layout 3 and Time/Capacity derived
  cache version 1. Search catalog schema changed from 7 to 8 by .81. The Time/Capacity
  **analysis result** schema changed from 20 to 21 in .95 to retain turns in consecutive-time
  overviews. Distinguish each layer's invalidation rules.

Use synthetic or maintained fixtures and an isolated app data root. Preserve the owner's
database, caches, index, sources and dismissal state. Use CellXplorer MCP for instrument
evidence. Keep private names, source paths and values out of committed diagnostics.
Read [the knowledge index](../agent-knowledge/README.md) and
[UI guide](../agent-knowledge/visual-style-guide.md) before implementation.

## 1. Repeated folder scans

Trace `LiveRoots.reconcile`, `require_recovery`, `tick` and `refresh_deadline` in
`backend/app/services/import_search_live.py` through the queue and final status in
`import_search_index.py` and root state in `import_search_catalog.py`. Record the trigger,
location ID, generation, attempt, next eligible retry and terminal reason. Separate a due
refresh, watcher recovery, header retries, manual requests and the Cell source monitor.

**Acceptance** — A persistently inaccessible subfolder cannot keep a whole root in a tight
rescan loop. Bound retries, back off between attempts, coalesce duplicate requests and retain
last-known searchable results with an actionable incomplete status. One root cannot starve the
others. Test an unreadable header separately from a failed directory listing, pause/resume,
restart, a genuine watcher event, manual retry and recovery after access returns. Use a fake clock.

## 2. Unexplained cache rebuilds

Trace `source_monitor.py`, `reader_identity.py`, `cache.py`, `incremental_build.py`,
`cache_maintenance.py` and `analysis_cache.py` under `backend/app/services/`. Follow one
source from metadata check through cache admission to publication. Count distinct inputs and
outputs separately. Attribute writes to a reason such as changed bytes, missing artifact,
incompatible layout, reader transition, repair, incremental append or requested plot refresh.
Distinguish a read or timestamp touch from a rebuild. Inspect the missing-column warning.
Investigate the 54 versus 13 discrepancy without assuming those counts cover the same interval.

**Acceptance** — In a controlled upgrade and second unchanged launch, valid compatible raw and
per-cycle caches are reused. A Time/Capacity result schema change alone never rebuilds raw
cycling data. A real append, invalid file or incompatible cache produces the correct targeted
work and a recorded reason. Verify incremental output against an independent full parse.
Do not bump versions, clear caches or relax validation to conceal an unexplained miss.

## 3. Update notice opened an apparently incomplete analysis

The owner opened an update notice immediately. Only three cycles appeared and cycle scrolling
was disabled. More cycles appeared later. Reproduce opening before, during and after a source
update. Compare incremental reading enabled and disabled on identical input. Check continuation
stitching, cache publication, saved plots, prior thumbnails, data readiness, selected cycle bounds
and late responses independently. Determine whether the three cycles were the actual result
extent, a default window or a stale artifact.

Trace `analysis_updates.py`, `analysis_engine.py`, `time_capacity_compute.py` and
`backend/app/routers/analyses.py` through `frontend/src/analysisUpdateNotifications.ts`,
`AnalysisUpdateIndicator.tsx` and `AnalysisEditor.tsx`. Compare the source revisions used for
the update notice, complete available cycle extent, requested range, returned plot and controls.

**Acceptance** — Delay the tail of a known longer run after three cycles. At every observable
frame, show a clear preparation state or an explicitly identified previous complete result.
Never silently present a truncated result, mix revisions, or allow partial data to be saved or
exported as complete. Publish the correct extent, plot and navigation together once ready,
without reopening. A failed refresh must explain what happened and allow recovery. Test a
genuine three-cycle run, a selected subset, multiple sources, two successive updates and
out-of-order responses. Preserve ordinary scientific exclusions and complete cycle identities.

## 4. What’s New failed to open

Check [Spec 135.3](135.3-tide-whats-new.md), `frontend/src/whatsNew.ts`,
`components/WhatsNewCoordinator.tsx`, its startup coordinator and `frontend/tests/whatsNewStartup.test.ts`.
Trace the packaged flag, version, Alpha channel, `tide-v1` seen key, baseline Alpha.87,
bootstrap status, update dialog, delayed setup and modal ownership. Determine whether the
launch was eligible and whether an eligible opening opportunity was lost.

**Acceptance** — On a packaged eligible upgrade with the introduction unseen, it opens once
when blocking setup and dialogs finish, even if they outlast the initial wait. A deferred
introduction cannot be silently marked seen. Respect an existing valid dismissal and manual
reopening. Test a clean profile, a previously dismissed profile and an interrupted upgrade
without clearing the owner's storage.

## 5. Another analysis stayed loading

Reproduce the separately reported slow analysis using its verified identity in the private
session. Do not equate similarly named analyses. Follow `GET /api/analyses/{analysis_id}`,
saved artifact lookup, `POST /api/analyses/{analysis_id}/compute-jobs`, job state and first
usable plot in `AnalysisEditor.tsx` and `RetainedAnalysisPanel.tsx`. Time subscription, queue,
disk access, computation, response and render. Compare cold and warm opens with scanning and
source updates separately enabled, together and idle.

**Acceptance** — A ready analysis opens without waiting for unrelated work. Required preparation
shows useful progress. Errors, abandoned jobs and lost responses resolve to recoverable states
instead of an indefinite spinner. Switching analyses cancels or ignores superseded work.
Record time to first usable complete plot, not just the end of the loading indicator.

## 6. Cycle-aligned scroll lag

For the first few minutes, moving the scrollbar left the plot unchanged for roughly one minute,
then it jumped to the selected position. Later interaction was more responsive. Trace
`TimeCapacityCycleNavigation.tsx`, `timeCapacityCycleNavigationPolicy.ts`,
`TimeCapacityPlotCard.tsx`, `timeCapacityRefinementLifecycle.ts` and the viewport buffer in
`frontend/src/features/analyses/editor/families/time-capacity/`. Follow the Time/Capacity
prepare, figure and refine requests through admission, worker scheduling and Plotly rendering.

**Acceptance** — Measure input to visible control response and input to correct plotted range
separately. Exercise rapid drags, reverse direction and release with cold and warm caches,
background activity, delayed replies and an older reply arriving last. The control tracks input,
pending work is visible, the final selection wins and no stale response moves the plot back.
Verify displayed cycle IDs and values against direct selection. A responsive thumb alone is
insufficient. Compare median and worst latency under the same workload before and after.

## Order and verification

1. Capture one timestamped startup timeline linking the six observations. Use bounded diagnostics
   with anonymous IDs. Establish an idle baseline and isolate the background triggers.
2. Prove the complete-result invariant first. Address scan and cache causes, analysis loading
   and navigation contention, then the introduction gate. Report an independent finding for
   each symptom, including any that could not be reproduced.
3. Add focused backend and frontend regressions with controlled delays. Exercise the packaged
   Windows upgrade and first minutes of interaction on an isolated profile. Capture before/after
   evidence and version identities in the review. Distinguish automated tests from observed UI.
4. Follow [the branch and verification workflow](../../AGENTS.md#merge-su-main) when implementation
   starts. Run `python scripts/preflight.py --full` on the feature branch. Keep performance
   measurements separate from preflight. No release, live-library edits or migration changes
   are part of this planning request.
