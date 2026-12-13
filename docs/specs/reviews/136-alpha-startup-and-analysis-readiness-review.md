# Spec 136 · Startup, analysis readiness and cycle navigation

13 December 2026 · Windows · Alpha.95 source baseline `923e8e44`

[Plan and acceptance criteria](../136-alpha-startup-and-analysis-readiness.md)

## What the two reproductions establish

The same three-cycle screen had two different causes in controlled runs. Neither needed a
fault in the incremental reader. The original session did not capture the requested range,
the displayed source revisions and the update state together, so its specific cause is unknown.

| Experiment | Baseline | Section 3 change |
|---|---|---|
| Completed 12-cycle run, delay the library picker and start a draft from an update | First plot showed 1–3 with navigation pending, then 1–12 | First plotted frame showed 1–12 while the picker was still delayed |
| Explicit saved subset of that run | 1–3 | 1–3 with navigation available |
| Three recorded cycles | 1–3 | 1–3 with the full-range explanation |
| Two changed Cells, pause the second adoption, open the notice | Ready appeared after the first commit. A saved 1–12 view showed only 1–3. Full-series CSV returned HTTP 200 with one new and one previous source | The last complete plot remained available with “Updating” and “Previous results · Read-only”. Direct live plot, save and CSV requests returned HTTP 409 |
| Release the second adoption with 45 cycles | Plot eventually caught up | The same open editor displayed 1–12 and Next displayed 13–24 |
| Fail the second adoption | Risk of permanently mixing revisions | The previous plot stayed visible with recovery instructions. A successful check and retry restored the live plot |

## What stays available during an update

The editor uses the most recent complete plot for the same view. A retained figure has no
live actions. When opening a notice, a separate read-only lookup can reuse a matching
Time/Capacity overview or a previously validated saved-plot image. If neither exists,
the editor shows preparation. A failed refresh offers recovery. Saving, navigation and
exports resume with the current result. The API still rejects requests that race an
update, including requests from older clients.

Saved Time/Capacity images use the overview for layout and a second request for detailed
rows. A complete adoption between these requests could pass both individual readiness
checks. The detail request now carries the overview's scientific signature. The API
rejects mismatches before computing rows. Both the live and saved image paths propagate
a revision conflict instead of substituting an overview. The figure route regression
exercises a superseded signature and an accepted matching signature.

In the desktop-width in-app browser, opening the notice showed the read-only label and
the previous curves. The new range appeared automatically and the next window worked.
Separate browser runs covered an already-open analysis, a cold open from the notice,
a failed adoption and a three-second delay in the replacement query after both sources
were ready. The last case retained the previous plot throughout the delay.

## Reproduction method

Use synthetic Neware inputs, a disposable data root and an isolated browser profile. Start
both Cells at three cycles, save a shared Cycle-aligned plot with a 1–12 window, append four
rest rows to A and extend B to 45 cycles. Run the scheduled tracked-tail metadata check.
Pause B at the parser boundary after A has committed. Open Activity Center and click the
analysis. Observe each animation frame, request the complete CSV, then release B. Repeat
with incremental record reads enabled, with record reads disabled and with a forced full
parse and derivation. A separate experiment delays only the picker response after a completed
update. Test saved 1–12, saved 1–3 and a new Time/Capacity draft independently.

The Windows production frontend bundle and FastAPI backend were exercised in headless Edge.
These runs did not install a desktop package or inspect the owner's data. Each final CSV
contained the adopted hashes and every expected row for A (184 rows, three cycles) and
B (2,430 rows, 45 cycles). Excluding generated ZIP hashes, the exported values and cycle
identities matched in all three modes and after failure recovery. The baseline interim CSV
had only 162 rows for B. Single-source and continuation reader comparisons at 12 and 19
cycles matched independent full parsing. Incremental reading remains enabled.

## Regression coverage

- `test_check_and_update.py` observes readiness inside real sequential and overlapping checks.
- `test_analysis_updates.py` covers notice state, publication, failure recovery, group
  membership, overlapping batches, a delayed response across two revisions, continuations
  and matching or missing historical plots.
- `test_portable_analysis.py` rejects a report with a withheld series before repeating
  the Excel round trip with the matching reader cache.
- `test_analysis_updates.py` also distinguishes a stale default-window hint from a requested subset.
- `timeCapacityDefaultWindow.test.ts` checks which provisional rows can populate a settled
  query. `analysisQueryCache.test.ts` resolves a discarded request after a newer result.
  `plotVisibilityLifecycle.test.ts` verifies that transient figures cannot replace the last
  settled figure and that read-only figures carry no live callbacks.

The initial Section 3 Windows preflight passed all four stages in 129.47 seconds with eight workers.
All 201 backend modules and 185 frontend files passed. The runner reported 280
test or module timing warnings across the suite. This was a correctness run, not
the separate measured merge-cost check.

## Startup timeline and limits of the evidence

Alpha.95 started at 10:10:52 Paris time on 13 December. In the first minutes the owner
reported repeated scans, a missing introduction, an update opening on three cycles,
a second analysis remaining busy and delayed cycle navigation. Navigation improved later.
The scheduled monitor recorded 13 changed sources among 457 Cells. The independent index
retained 8,822 entries, one incomplete location returned to scanning, and a wider file
timestamp interval contained 54 raw and 54 summary files. No shared event ID or finer
ordering ties these observations together. The similarly named cache-invalidation entry
does not identify the slow analysis. No private analysis or installed profile was opened.

## 1. Incomplete folder listings

An incomplete traversal used to tear down a working notification subscription. Reconnection
requested a full reconciliation again. The retry history lived in memory, and successful
delta handling could clear the recovery count. A failed traversal now keeps the subscription,
last searchable entries and incomplete status. Automatic retry follows 30 seconds, 2 minutes,
10 minutes, then at most daily. Manual refresh bypasses the delay. A successful listing
resets it even if individual headers are unreadable. A new search location or a genuine gap
in monitoring can still require a scan.

The fake clock in `test_import_search_live.py` exercises pause, restart, duplicate refresh,
other locations and usable deltas. A separate worker-message test checks that incomplete
listings cannot prune old memberships and distinguishes header warnings from recovery.
The existing Windows watcher tests exercise real file notifications in temporary folders.

## 2. Source cache accounting

The source monitor checks registered metadata before adopting changed bytes. The reader
identity and compatible calculation versions govern admission. Preparation, layout
conversion and maintenance can run independently of adoption. A usage touch changes a
timestamp. A Time/Capacity result miss changes a different cache. Calculation 1.6.5,
raw layout 3 and prepared generation 1 remained unchanged.

An isolated Windows run used 14 generated Neware inputs, with one unchanged control.
Times below are seconds from the start of the fixture run. Counts use publication events,
independent of file creation timestamps.

| Elapsed | Operation | Distinct inputs | Raw writes | Cycle writes |
|---|---|---:|---:|---:|
| 3.65 | First import | 14 | 14 | 14 |
| 4.39 | Open with result schema 20 | 14 | 0 | 0 |
| 4.78 | Switch to 21, clear in-memory layout memo | 14 | 0 | 0 |
| 5.14 | Repeat with 21 | 14 | 0 | 0 |
| 10.45 | Grow 12 to 19 cycles | 13 | 13 | 13 |
| 10.77 | Recheck unchanged inputs | 14 | 0 | 0 |
| 10.85 | Missing summary | 1 | 0 | 1 |
| 11.06 | Missing raw, matching summary | 1 | 1 | 0 |
| 11.12 | Damaged layout index | 1 | 1 | 0 |

All 13 incremental results matched independent full parses and per-cycle calculations
exactly. Restoring missing raw data previously rewrote an existing summary. The fix
preserves it only after exact comparison and replaces a mismatch. A request for an absent
optional column produced `ArrowInvalid` on a valid Parquet file. The diagnostic now checks
the schema before naming absent columns. The original exception was not recorded. Neither
this probe nor the controlled run explains all 54 pairs.

## 5 and 6. Opening and scrolling

The production Alpha web bundle ran in headless Windows Edge at 1520 × 980 with an isolated
FastAPI backend. A generated 45-cycle Cell contained 270,000 rows. Each condition opened a
fresh result directory after browser warmup, then made three slider drags with a reversal
and release. The final windows started at 27, 8 and 31. The scan repeatedly enumerated
384 synthetic filenames and applied catalog batches. The cache workload held another
source's publication at index construction for 1.7 seconds. These are controlled stresses,
not a replay of a private network share. The comparison starts after the Section 3 changes.

All values are milliseconds, before → after. Open measures the first frame with the expected
12 cycles. Each movement column gives median / worst from input to visible change.

| Workload | Open | Range control | Correct plot |
|---|---:|---:|---:|
| Idle | 1166 → 1791 | 43 / 60 → 62 / 63 | 340 / 622 → 319 / 357 |
| Scan | 1340 → 1278 | 134 / 135 → 66 / 77 | 318 / 616 → 328 / 469 |
| Cache | 1340 → 1177 | 35 / 121 → 63 / 64 | 621 / 746 → 246 / 548 |
| Both | 1354 → 1680 | 41 / 78 → 68 / 154 | 629 / 716 → 420 / 455 |

Before the lock change, cache alone and both each missed 14 of 14 index probes.
Afterwards all 8 and 7 respective probes succeeded. A busy unrelated writer previously
forced full reads. The effect on first open varied. For 67,500 rows both workloads
together gave median plot times of 217 → 236 ms and worst times of 343 → 316 ms.
Scanning alone did not reproduce a minute-long stall. These small samples cannot establish
a general startup speedup or the cause of the original delayed opening.

In a separate cold open the first overview request started at 1953 ms, replied at 2293 ms
and drew at 2759 ms. A warm reload drew at 1279 ms. The active editor uses a compute
token and opens activity only on a cache miss. Previously saved-plot preparation could
create a job before dispatching the computation, leaving activity running on interruption.
It now uses the same token path. Analysis metadata and readiness reads have a 30-second
deadline and scientific reads have 120 seconds. Retry remains available. Backend work
already running can finish after a client disconnects.

The final bundle also ran against a deliberately unanswered analysis GET. “Opening
analysis…” yielded to Retry at 30.10 seconds. Retry drew all 12 requested cycles in
0.76 seconds. With 67,500 foreground rows, a separate run blocked a real update to an
unrelated generated Cell inside index construction until **after** the foreground plot
was drawn. Each cold run used a new result directory. Each warm run reused that directory.

| Concurrent work | First usable plot, cold / warm (ms) |
|---|---:|
| Idle | 1356 / 828 |
| Folder scan | 893 / 805 |
| Source adoption | 1120 / 813 |
| Both | 930 / 1097 |

With both tasks active on the cold open, the analysis GET ran at 321–406 ms, readiness
at 425–439 ms and the overview at 561–735 ms. The frame followed at 930 ms. These
request intervals include scheduling, backend work and transfer. They do not measure
disk and compute time independently. Each condition is a single observation.

For the delayed-response check, hold cycles 13–24 after the server replies. Request
25–36 and release the old response last. The control changed, the pending badge appeared
and the final plot drew within 644 ms of the first action. No recorded frame reverted
to 13–24. All 7,117 plotted cycle and voltage pairs matched a direct request in order.
The in-app browser also showed a previous read-only result during adoption, the live
1–12 view and disabled export with “Updating plot…” during a four-second delay. Export
returned on the settled 13–24 view.

## 4. What’s New

Alpha.95 is above the Alpha.87 baseline. The unseen `tide-v1` introduction used to lose
the entire launch when another dialog stayed open for three seconds. The coordinator now
waits for setup and modal ownership, checks dismissal again and records it only on close.
With a temporary Edge profile, the production bundle and simulated Tauri and bootstrap
responses, a 4.5-second dialog left the key unset. The introduction opened after the
dialog closed. Dismissal persisted across reload. Coordinator tests also interrupt the
wait with an update modal. Manual opening remains independent of the startup gate.

The owner's dismissal and setup state remain unknown. A second installed Alpha can
activate an existing window via the shell's single-instance handler. The packaged
check below used a separate identifier to protect the running application.

## Combined verification

The final Windows `python scripts/preflight.py --full` passed all four stages in 175.04
seconds with eight workers. Version consistency, all 201 backend modules, all 185 frontend
test files, TypeScript and the production bundle passed. The test runner reported 533
suite-wide test or module timing warnings. No budget or exception changed. These are
correctness checks, separate from the five-run cost check for a proposed merge.

## Review of the first branch push

GPT-6.3 Astra at Max reviewed `e7d1b5b3` and rechecked the fixes. A split cached
response now needs a valid badge list. Only a genuine inline legacy result can be
upgraded without a sidecar. A publication generation prevents reuse of older figures
and portable snapshots while keeping verified Cycles and Time/Capacity cache files.
Steps, DCIR, Chargeability and Rate capability each have a new result generation because
their older negative results could hide missing raw reads. Missing protocol-step evidence
blocks both inclusion and exclusion. A completed checksum pass releases provisional
offline participants without clearing an earlier confirmed failure. Returning to a
mounted analysis starts an independent readiness check.

The second review found no remaining blocker in these fixes. The focused missing-raw
regression exercises the common family warning and protocol filters. It does not inject
a raw failure into every family end to end. The Windows full preflight passed all four
stages and 386 modules/files in 234.46 seconds, with a concurrent disposable package build.
This run is functional evidence only. The merge check measures cost separately.

## Packaged Windows verification

The Windows x64 release build used the scientific and frontend code from `10e9a769`,
version `0.29.0-alpha.96`, with incremental reading enabled. The disposable build
used a distinct bundle identifier in the Tauri configuration, channel lookup and NSIS
templates. This isolates single-instance activation and WebView storage. The unsigned
installer built successfully. The test ran the release executable and bundled frozen
backend directly. It did not install, sign or test the updater. No private profile
or live library was used.

The Alpha.95 source at `923e8e44` created disposable profiles with two synthetic
recordings, saved plots and caches. The native Alpha.96 shell opened What's New
on the first launch. Dismissal persisted on relaunch. Check and update changed
one of two Cells from 3 to 45 cycles. The Activity notice reported 42 added cycles.
The saved 1-3 plot opened with forward navigation available. The scrollbar moved
it to 42-44 and Next reached 43-45. The second analysis displayed its saved 1-12
window from 51 cycles. Switching back retained 43-45. These are UI observations,
not frame timing measurements.

The frozen Alpha backend ran separate checks with disposable data and a window token.

- All four original raw and cycle files survived upgrade. Cached plots hit. Removing
  the badge field from a split result forced a fresh calculation and the next request
  hit. After growth the log recorded exactly one incremental raw and cycle build.
  The unchanged Cell retained both file IDs and byte digests. Cache reads can change
  modification times, so timestamps alone cannot count rebuilds.
- A superseded request returned HTTP 409. With a stale three-cycle hint, the default
  window covered 16-45. An explicit 1-3 request stayed at 1-3. Six requests for 12
  cycles in both directions matched the cycle and voltage pairs of the full 45-cycle
  selection in order. The three misses took 60-81 ms and the three hits 23-44 ms.
  These are loopback request times for a small synthetic dataset.
- After list access was denied on one disposable child, the catalog retained all 41
  entries. An accessible new file raised that count to 42. The first retry completed
  about 31 seconds later and scheduled the second for 120 seconds. Restoring access
  and refreshing returned the root to ready with zero failures.
- A persisted interrupted two-Cell adoption blocked live plotting, save, CSV, image
  rows and portable export with HTTP 409. The title was unchanged. A subsequent
  successful source check restored the two traces.

These checks do not establish which events coincided in the original private session.

The final test-only revision reuses a populated SQLite snapshot and existing scientific
fixtures, scopes the mocked import completion to the parity case, and exercises two
lock holders against one prepared source. Astra rechecked the changes for coverage.
The full Windows preflight passed all four stages, 201 backend modules and 185 frontend
files in 187.73 seconds with eight workers. It reported 627 suite-wide timing warnings.
No application code, version, test limit or policy changed after the packaged checks.

## Independent review of handoff `5955dbb6`

The first review of `e7d1b5b3` preceded workflow initialization. This entry assigns
IDs to the five issues from that review. **Current** describes the original defect.
I checked each fix in `10e9a769` against the handoff, including the test changes in
`de0a7b23`. The coordination log records the time of this formal review.

### R1 · P1 · Missing evidence in cached results

**Affected files** — `backend/app/services/analysis_cache.py` and `tests/test_analysis_cache.py`.

**Current** — Losing the sidecar let the fallback reader treat a split body as complete
even when the missing badges had warned of a withheld source.

**Target** — Require valid completeness evidence on both cache read paths.

**Acceptance criteria** — Missing, malformed and withheld badge lists give a cache miss.
Genuine inline legacy entries and valid split entries remain usable.

**Disposition** — Resolved. Both paths use `_complete_badges`. The split-body regression
in `test_analysis_updates.py` covers both readers. The frozen backend also recomputed
after removal of the badge field and reused the repaired entry.

### R2 · P1 · Previously rendered images

**Affected files** — `backend/app/services/analysis_cache.py`, `portable_analysis.py`
and `frontend/src/features/analyses/editor/artifacts/SavedPlotPreviews.tsx`.

**Current** — An older figure could have the same source fingerprint as a complete
figure. A portable snapshot made from that image carried no badges to recheck.

**Target** — Only accept figures published under the completeness checks as current.

**Acceptance criteria** — An old signature fails current image lookup and portable
validation. Verified images still work. Compatible raw caches remain reusable.

**Disposition** — Resolved. Current lookups, prepared markers and portable validation
share the new publication signature. Scientific cache paths preserve the underlying key.
The portable identity regression rejects the older signature and accepts the current one.

### R3 · P1 · Missing raw evidence in protocol calculations

**Affected files** — `analysis_engine.py`, `analysis_refresh.py`, `analysis_cache.py`,
`chargeability.py` and `rate_capability.py` in `backend/app/services/`.

**Current** — Missing step data could change an inclusion or exclusion filter.
Steps, DCIR, Chargeability and Rate capability could return a negative match when
required raw data was unreadable.

**Target** — Withhold results whose requested calculation could not be evaluated.

**Acceptance criteria** — Missing evidence blocks publication on a hit or miss.
Genuine empty matches remain valid. Ambiguous older family results cannot be reused.

**Disposition** — Resolved. The gate covers both protocol mapping warnings. All four
family paths report missing required reads and use new result generations. I checked
the four call sites and the shared warning and filter tests. The test coverage limit
described above still applies.

### R4 · P1 · Unrelated offline Cells after a checksum pass

**Affected files** — `backend/app/routers/library.py` and `backend/app/services/analysis_refresh.py`.

**Current** — If another Cell updated first, an unfinished offline check could leave
a permanent failure marker on an unchanged Cell with usable cached data.

**Target** — Release provisional participants after a completed check while retaining
confirmed update failures.

**Acceptance criteria** — Both completion orders leave the unrelated Cell available.
A subsequent inconclusive check cannot clear an earlier confirmed failure.

**Disposition** — Resolved. The owner of a finished batch passes confirmed IDs into
settlement. The regression checks both orders and reopens the session to verify that
the earlier failure persists. An interrupted batch still fails closed.

### R5 · P2 · Returning to an open analysis

**Affected files** — `editor/useSourceReadiness.ts` and `workspace/analysisQueryCache.ts`
under `frontend/src/features/analyses/`.

**Current** — A retained tab could reuse its previous successful check before a fresh
reply arrived, exposing old results with live controls.

**Target** — Require a fresh check each time the tab becomes visible.

**Acceptance criteria** — A delayed response from an earlier activation cannot enable
the current editor. A fresh response restores the verified view.

**Disposition** — Resolved. Readiness keys include the activation. The query regression
delivers the old reply during a new check and verifies that only the new reply qualifies.
The packaged tab switch also preserved the selected range.

All five findings are closed. The standalone review can advance to cumulative review.

## Cumulative review of `56b1f8d2`

GitHub and the local checkout agree on merge base `923e8e44`. I checked the branch
against all six reports, the regression changes and the recorded Windows evidence.
Two display paths still need fixes under section 3. I identified these by tracing
the code. The packaged checks above did not exercise these particular zoom cases.

### R6 · P1 · Missing input during viewport refinement

**Affected files** — `backend/app/routers/analyses.py` in
`refine_time_capacity_analysis` and `backend/app/services/analysis_engine.py`.

**Current** — A complete overview can remain cached after an offline Cell loses its
raw cache. The registered revision does not change. Shaded consecutive voltage plots
can use the serial path during zoom. It reports the missing input in badges and
returns an empty trace for that Cell. The refinement route assigns the overview's
signature and returns the result without checking those badges. The editor accepts
that signature and replaces the complete plot.

**Target** — Apply the same completeness check to refinement as to the overview
and figure export before publishing the response. Keep the valid overview usable.

**Acceptance criteria** — With the revision unchanged, a refinement carrying a
withheld-input badge returns HTTP 409 with `source_data_incomplete`. A complete
refinement keeps its overview signature and request generation. Add a focused route
regression covering both outcomes.

### R7 · P1 · Partial capacity zoom displayed as the full selection

**Affected files** — `TimeCapacityPlotCard.tsx` in `requestRefinement` and
`timeCapacityRefinementPolicy.ts` under the editor's `families/time-capacity/`.

**Current** — When a capacity zoom spans more than four cycles, the first response
can contain just four. The loop merges the replies received so far, assigns the
full target range and displays it immediately. The parent still considers the
overview ready. A slow follow-up leaves a truncated graph on screen. The merge
also uses the first response's identity when accepting subsequent chunks.

**Target** — Keep the full overview or a labelled previous complete plot visible
until all requested chunks are available and verified against the same current
overview and request generation. Only then publish the refined range and coverage.

**Acceptance criteria** — Delay the second chunk of a longer capacity zoom. The
first chunk alone must never replace the complete view or become the basis of an
export. A failed, superseded or mismatched later reply cannot publish the partial
sequence. A successful sequence shows the full requested selection in order.
Cover these cases with a focused regression.

R1 through R5 remain resolved. Return R6 and R7 to the implementer and repeat
cumulative review after the fixes.

## Final cumulative review of `1b81a27d`

GitHub and the local checkout agree on the reviewed commit and the Alpha.95 merge
base `923e8e44`. The two returned findings are resolved.

- **R6** — The refinement route now calls `require_complete` before assigning the
  overview signature. The route regression checks the 409 response, verifies that
  the withheld result received no overview identity and checks the signature and
  generation of a successful retry. The implementer also verified this with the rebuilt
  unsigned Alpha.96 backend. Taking a synthetic recording and its raw cache offline
  left the registered revision unchanged. The shaded zoom returned
  `source_data_incomplete` and recovered all 12 cycles when the data returned.
- **R7** — The card awaits the entire sequence before changing the displayed detail
  or its coverage. Each reply must match the requested bounds, source, overview
  and generation. The card checks the active request again before display. The
  frontend regression delays the second batch, checks ordered completion and
  exercises failure, cancellation and mismatched replies. The frozen backend
  returned the expected 1–4 and 5–12 batches. No native frame timings are claimed
  for that experiment.

I rechecked all six reports against the branch, including retry persistence and
catalog retention, targeted cache repair, revision checks from notice to export,
startup dismissal, recovery from lost reads and navigation under load. R1 through
R5 remain closed. The feature keeps incremental reads enabled and calculation
version 1.6.5. The release declarations, change notes, spec index and knowledge
guide reflect the Alpha.96 work.

The handoff records 24 passing analysis update tests, 43 passing frontend tests
and all four preflight stages passing in 190.66 seconds across 386 modules and files.
It reports 606 timing warnings. I reviewed those results and the implementation
without running another suite. The checks used isolated data. They cannot establish
the cause of every symptom in the original session. Installation, signing and updater
delivery remain outside the packaged smoke check.

**Decision** — Review complete. No high or in-scope medium findings remain.
The branch is ready for the checked merge. Merge verification and main CI are
separate gates.

### Observations for the owner

Two low-priority items are deferred for owner decision. No out-of-scope medium
items were identified.

1. **Low · Missing raw data in individual families.** The protocol regression
   exercises the shared warning and filter behavior. A future change could omit
   the warning from one of the four family call sites without breaking that test.
   Consider a small parameterized test for Steps, DCIR, Chargeability and Rate
   capability that distinguishes missing data from a genuine empty match.
2. **Low · Future cache version coverage.** The plot-schema check in
   `test_scientific_cache_compatibility.py` runs when a fixed fixture version
   matches `CALC_VERSION`. It runs today at 1.6.5. A later version bump could skip
   that branch silently. Consider adding an explicit current-version fixture or
   asserting that the schema transition was exercised when changing the version.
