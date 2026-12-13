# 134 — Fast tests and one preflight: measurements and review

**Spec:** [134 — Fast tests and one preflight](../134-fast-tests-and-one-preflight.md).

This document holds the before/after measurements each Part reports (Part A.3), the coverage
record (decision 10), the list of removed tests with what covers them, and the independent
review.

## Before (Part A.3)

Measured on 2026-12-11 on `main` at `152e1481` (0.29.0-alpha.80), 16 logical processors, no other
test run or build on the machine. The per-test profile comes from the new timing worker
(`scripts/test_worker.py`) run one process per module, exactly as the runner did before Spec 134.

### Local full preflight

`python scripts/preflight.py --no-cache` in a clean checkout of `152e1481`, five runs:

| Run | 1 | 2 | 3 | 4 | 5 | Median |
|---|---|---|---|---|---|---|
| Wall time | 439 s | 424 s | 410 s | 371 s | 381 s | **410 s** |
| Result | failed | failed | failed | failed | failed | |

Every run failed, each time only on load-sensitive tests, never on a product defect:

| Run | Failed modules |
|---|---|
| 1 | `test_import_search_header_pool`, `test_import_search_filters`, `test_import_search_damaged`, `test_import_search_headers` |
| 2 | `test_import_search_filters`, `test_import_search_headers` |
| 3 | `test_import_search_damaged`, `test_import_search_header_pool`, `test_import_search_filters`, `test_import_search_headers` |
| 4 | `test_import_search_damaged`, `test_import_search_filters`, `test_import_search_headers`, `test_mcp_access_guard` |
| 5 | `test_import_search_header_pool`, `test_import_search_filters`, `test_import_search_damaged`, `test_import_search_headers` |

The test stage alone took 410–430 s; the type check and bundle run beside it. During runs 2–5 a
few single-process test runs of this branch shared the machine (one core of sixteen), so these
numbers are, if anything, slightly high.

### GitHub preflight (push to `main`, 4 workers)

The last five green runs before the branch point:

| Run | Commit | Job | Preflight step |
|---|---|---|---|
| 48680099435 | `152e1481` | 10.7 min | 10.0 min |
| 48678860558 | `c7d191dc` | 12.2 min | 11.3 min |
| 48674227550 | `b8bf4697` | 12.8 min | 12.0 min |
| 48672130251 | `d64fec28` | 10.7 min | 9.9 min |
| 48623376293 | `304b9504` | 11.7 min | 10.7 min |
| **Median** | | **11.7 min** | **10.7 min** |

### Per-test profile (all backend modules and frontend files, 16 workers)

One full run of the shared test pool (backend modules and frontend files, no type check or
bundle): **270 s wall**.

| Where the backend module time went | Seconds |
|---|---:|
| Interpreter start and process overhead | 213 |
| Imports (app, test module and its helpers) | 1,206 |
| Class and module fixtures (`setUpClass`, `setUpModule`) | 259 |
| Test bodies (including `setUp`/`tearDown`) | 2,139 |
| **Total backend module time (192 modules)** | **3,817** |
| Frontend files (179 Node processes; Node reports 134 s of test time) | 352 |

These are the CPU-heavy wall times of 16 modules at once; the spec's 2,350 s came from a quieter
twelve-worker profile. The proportions agree: before Spec 134 a third of every module's time
was starting Python and importing the app.

Backend tests by duration (3,605 run, skips excluded; median 109 ms):

| Duration | Tests | Total |
|---|---:|---:|
| under 10 ms | 872 | 2 s |
| 10–100 ms | 860 | 41 s |
| 0.1–0.5 s | 1,244 | 290 s |
| 0.5–2 s | 427 | 424 s |
| 2–10 s | 166 | 712 s |
| over 10 s | 36 | 670 s |

Frontend tests (1,484; median 1 ms): 1,324 under 10 ms; 9 over 2 s take 115 s between them.

Ten slowest backend modules (wall time, including start-up):

| Module | Wall | Tests |
|---|---:|---:|
| `test_incremental_cache` | 187 s | 28 |
| `test_network_import` | 108 s | 104 |
| `test_analysis_engine` | 108 s | 161 |
| `test_mcp_bulk_raw` | 102 s | 84 |
| `test_mcp_sources_e2e` | 91 s | 18 |
| `test_import_search_live` | 88 s | 29 |
| `test_portable_analysis` | 88 s | 46 |
| `test_mcp_bridge_protocol` | 72 s | 58 |
| `test_benchmark_network_reads` | 71 s | 7 |
| `test_check_and_update` | 71 s | 39 |

Ten slowest tests:

| Test | Time |
|---|---:|
| `test_import_search_parity…test_batched_pass_matches_reference_snapshot` | 65.8 s |
| `test_incremental_cache…test_every_golden_source_grows_byte_identical_parsing_everything` | 55.6 s |
| `test_incremental_cache…test_every_golden_source_grows_byte_identical_with_record_reads` | 47.9 s |
| `test_benchmark_network_reads…test_select_splits_the_folder` | 25.6 s |
| `test_workbook_index…WorkbookIndexIOCountTests.test_counts` | 25.3 s |
| `test_time_capacity_workers…test_warm_pool_requires_distinct_worker_pids` | 23.3 s |
| `test_import_search…test_actual_spawn_scan_refresh_change_delete_offline_and_restart` | 22.4 s |
| `frontend/tests/mcpFamilyExportSources.test.ts` (one test) | 21.1 s |
| `test_mcp_client_approvals…test_the_question_lists_the_accepted_findings_and_offers_once_or_deny` | 20.4 s |
| `test_mcp_access_guard…test_a_client_key_reaches_only_the_connector_routes_and_the_bridge_works_end_to_end` | 20.0 s |

Load-induced failures seen while measuring: `test_import_search_filters` (a real three-second
regex worker limit) in both full runs, and `test_import_search_headers` (real header-reader
deadlines) in the coverage run, where coverage's tracing adds load.

### Coverage of `backend/app` before (decision 10)

**44,902 of 51,492 lines covered (87.2 %)**, all 174 files. Per-file covered-line counts are in
[`134-coverage-before.json`](134-coverage-before.json); the line lists stay in the ignored test
data folder. Measured with `python scripts/run_backend_tests.py --process-per-module --coverage
<file>` (coverage.py 7.13.0, in-process only: code that ran only in a child process a test
started is not counted, before or after).

## After Parts A–F (checkpoint, 2026-12-11)

Measured on `feature/fast-tests` at the commit that added this section, same machine, no other run.

### Full test pool (all backend modules and frontend files, 16 workers)

| Measure | Before | After |
|---|---:|---:|
| Wall time of the test pool | 270 s | **142 s** |
| Total backend module time | 3,817 s | 1,844 s |
| Interpreter start and imports | 1,419 s | 65 s |
| Class and module fixtures | 259 s | 123 s |
| Frontend files (wall, summed) | 352 s | 19 s |
| Median backend test | 109 ms | 80 ms |
| Median frontend test | 1 ms | 0.4 ms |
| Failures | load-induced in every run | none in three full runs |

Backend tests by duration after (3,626 run, skips excluded):

| Duration | Tests | Total |
|---|---:|---:|
| under 10 ms | 932 | 2 s |
| 10–100 ms | 1,025 | 45 s |
| 0.1–0.5 s | 1,120 | 262 s |
| 0.5–2 s | 434 | 429 s |
| 2–10 s | 94 | 431 s |
| over 10 s | 21 | 360 s |

Ten slowest backend modules after (wall under 16-way load; quiet times are about a third):

| Module | Before | After |
|---|---:|---:|
| `test_mcp_sources_e2e` | 91 s | 68 s |
| `test_benchmark_network_reads` | 71 s | 64 s (later 54 s) |
| `test_analysis_engine` | 108 s | 62 s |
| `test_mcp_bridge_protocol` | 72 s | 59 s |
| `test_incremental_cache` | 187 s | 56 s |
| `test_network_import` | 108 s | 56 s |
| `test_import_search` | — | 55 s |
| `test_portable_analysis` | 88 s | 52 s |
| `test_import_search_live` | 88 s | 50 s |
| `test_import_search_parity` | — | 49 s |

What each Part did:

- **A.** Per-test timing report, the time budget (`tests/test_time_budget.json`) and coverage
  option in the runner. The budget lists every test and module still over its limit with a
  reason; nothing is over ten times its limit in the local loaded run, so GitHub's enforcement is
  expected to pass (not yet seen on GitHub; see review M5).
- **B.** Backend modules run in long-lived workers that import the app once; frontend files share
  about a dozen per Node process. Start-up and imports: 1,419 s → 65 s; frontend 352 s → 19 s.
- **C.** Schema template copied with SQLite's backup API (53 set-up sites); synthetic-source caches
  built once per process (`tests/cache_assets.py`); one warmed process pool per module where
  production reuses its pool.
- **D.** Synthetic recordings in place of golden copies wherever data was not the point
  (`test_incremental_cache` 187 s → 15 s quiet; `test_check_and_update`, `test_network_import`,
  `test_benchmark_network_reads`). Every real-data guard stays: golden analysis, one golden
  byte-identity chain, every-golden-source staged/direct parity.
- **E.** Fake clock and fake children for the pattern-search limit; header-reader and live-watch
  doubles moved to a light module, so spawned children no longer import the test module (the
  cause of the load-induced failures).
- **F.** Duplicate test runs from shared base classes removed (`test_import_search_live`,
  `test_analysis_cache`). Tests removed or changed in kind are listed under "Removed tests" below
  (review M7).
- **H.** Machine-wide lock: one full suite at a time.
- **I.** Superseded GitHub runs cancel; documentation-only pushes skip the suite; release reuse
  accepts a documentation-only distance.

### Removed tests (decision 10)

| Removed or changed | What covers it now |
|---|---|
| `test_incremental_cache…test_every_golden_source_grows_byte_identical_with_record_reads` | `test_a_golden_source_grows_byte_identical_with_record_reads` (the smallest golden source, the same byte-identity comparison against a full rebuild at every growth point) and `test_a_synthetic_source_grows_byte_identical_with_record_reads` (row-group and page-boundary joints the golden files do not reach). |
| `test_incremental_cache…test_every_golden_source_grows_byte_identical_parsing_everything` | `test_a_synthetic_source_grows_byte_identical_parsing_everything`; the parse-everything path is the same code for every source, and every golden source still builds byte-identically staged and direct in `test_network_import`. |
| `test_mcp_bulk_raw…test_the_real_spawned_worker_builds_a_cell_with_rest_cv_null_status_and_nanoseconds` | Now `test_the_worker_builds_a_cell_with_rest_cv_null_status_and_nanoseconds`, the same worker function and assertions run in-process; `test_the_real_spawned_process_builds_the_file` remains the real spawned-process smoke. |
| The real pattern-search child returning a result (`test_validation_and_regex_worker`, now on a fake child) | `test_a_real_child_returns_the_matches` restores one real spawn that answers (review M6); `test_runaway_pattern_is_killed_in_a_real_child` keeps the real kill. |

### Coverage after (decision 10)

**44,970 of 51,526 lines (87.3 %)**, before 44,902 of 51,492 (87.2 %). Only three app files
changed (`config.py`, `import_search_filters.py`, `import_search_live.py`), and none lost
covered lines. In the 171 unchanged files, 44 lines are newly covered and these are not:

| File | Lines | Why |
|---|---|---|
| `family_compute.py` | 149, 159–161 | The cache-miss path. Covered in every replay of the modules that reach it: alone, after each of the modules its worker ran before it, and in the worker's exact order with coverage on. Missing only in the 16-worker run, with both coverage cores (sys.monitoring and the C tracer). |
| `time_capacity_compute.py` | 166, 178–181 | The same cache-miss path for Time/Capacity; same evidence. |
| `import_search_index.py` | 134, 443, 545, 595 (370 in one run) | Stop and cancel races in background threads; which of them run varies from run to run, before and after. |

Three real causes were found and fixed on the way. Helpers imported by bare name from `tests/` or
`scripts/` stayed loaded between modules, and each module now runs in a fresh copy of the
worker's starting context. A registry purge that only ran by chance now has a fake-clock test.

### Not yet reached

| Target | Now | Gap |
|---|---|---|
| Local full preflight ≤ 30 s | test pool 142 s | Fixtures and test bodies: 1,776 s of CPU across 16 workers. |
| Each test ≤ 100 ms | 1,669 tests over 100 ms | Mostly real cache builds (about 0.1 s each, the scientific floor), golden parsing and real child processes. |
| Each module ≤ 2 s | 108 modules over 2 s | As above. |

Remaining work, in order of time saved:

1. Part H.3 `preflight.py --quick` (required while the full run is over 30 s).
2. Part G: `test_library_database` with `sqlite_stat1` rows; `test_mcp_sources_e2e` and
   `test_portable_analysis` on prepared libraries; `test_mcp_bridge_protocol` on an in-process
   transport with one real smoke.
3. Real-process smokes, one per mechanism: `test_mcp_access_guard`, `test_mcp_client_approvals`,
   `test_import_search` (actual spawn), `test_time_capacity_workers` (warm pool), `test_workbook_index`.
4. Part F.1: fold the 16 `*_review*` modules into the modules they extend.
5. `test_time_capacity_reference`: the decision 15 asset cache for its 40 s fixture (it skips
   without `.local-regression/`, so it costs nothing on GitHub).

## After Parts G–H and the version bump (2026-12-11)

`python scripts/preflight.py` at `1168680a` (0.29.0-alpha.82), quiet machine: **passed in
131.5 s** (tests 130.5 s, type check 4.5 s, bundle 6.5 s). Before: 410 s median, every run failed.
An earlier full preflight on this branch passed in 169.8 s. Only one final run was measured, not
the spec's five; the load test (five preflights beside another suite) was not run.

Since the checkpoint:

- **G.1** `test_library_database` copies built-once libraries: about 12 s → 5 s quiet.
- **G.2** `test_mcp_sources_e2e` reuses built golden caches for its background-build stand-in:
  about 20 s → 11 s quiet; imports, attaches, merges and value parity still use the real files.
- **G.3** `test_mcp_bridge_protocol`: the end-to-end cases already used an in-process transport;
  copying the schema instead of `create_all` on a file database halves each case.
- **G** `test_portable_analysis`: unchanged payloads decoded once per test (the malformed-chain
  test 8.8 s → 2.4 s under load). Windows scans each new multi-megabyte file on its first open.
- **C** The 17 remaining `create_all` sites outside the migration tests copy the schema.
- **D** `test_benchmark_network_reads` checks the folder split in-process (29 s → 9 s under load).
- **H.3** `preflight.py --quick`: type check plus the modules a coverage-built map ties to the
  changed files; anything it cannot map runs the full preflight.

Last full test pool: 130 s wall, 1,687 s of backend module time (3,817 s before). The 30 s target
needs that time cut by about three quarters more; the remaining-work list above still applies,
apart from H.3, G.1 and the parts of G.2 done here.

## Independent review (Opus 5.5, extra-high effort)

Scope: `git diff origin/main...HEAD` at `ebd04214` (37 commits, 106 files), the spec, this
document, `AGENTS.md` and `docs/agent-knowledge/fast-tests.md`. Each finding below was checked
against the code; the ones marked "verified" were reproduced with the branch's own runner functions
or targeted runs (`run_backend_tests.py` on named modules only). No full suite or preflight was run.

### High

**H1 - A failing frontend shard can be reported as passing.**
`scripts/run_backend_tests.py:277-280` (`frontend_shard_results`). A file fails only when one of
its own JSON-lines items has `outcome == "fail"`, or when it has no items *and* the shard exited
non-zero. A non-zero Node exit with no failed item is copied into the text but `file_exit` stays
0. Verified with `run_frontend_shard` + `frontend_shard_results` on scratch files: Node exited 1
and every file was reported passing for (a) an uncaught exception thrown after the tests, (b) an
unawaited rejection inside a test, (c) `process.exitCode = 1`, (d) a `describe` body that throws.
(e) A file that calls `process.exit(0)` ends the shard: a later file with a failing assertion
produced no items, Node exited 0, and both files were reported passing with zero tests. Each of
these fails under the old per-file `node --test <file>`.
Fix: when the shard exit is non-zero and no item failed, fail the shard (a synthetic entry, or
every file in it) with the output; treat a file with zero top-level results as failed (or re-run
it alone); have `node_test_reporter.mjs` record `test:diagnostic`/run-level failures.

**H2 - Any targeted `--coverage` run overwrites the quick preflight's map with a partial one.**
`scripts/run_backend_tests.py:505` (`write_coverage_summary` always calls `write_test_map`),
read by `scripts/preflight.py:465-516`. The map records only the modules that ran. In this worktree
`.test-cellxplorer/test-map.json` maps 82 app files to just `tests.test_charge_balance` and
`tests.test_lean_reads`; verified: `quick_selection(["backend/app/services/analysis_engine.py"])`
selects those two modules and `preflight.py --quick` would report green. The full preflight
still gates finished work, which limits the damage, but the quick mode is the documented
day-to-day check (`AGENTS.md`) and its docstring promises "any doubt runs everything".
Fix: write the map only from a whole-suite coverage run (or merge into the existing map), store
the module list and commit in it, and have `read_test_map` refuse a map that lacks current test
modules or is older than the changed files.

### Medium

**M1 - Quick mode skips tests that read `docs/` and `frontend/`, and maps each script to one module.**
`scripts/preflight.py:485-489, 507-511`. (a) Every path under `docs/` is skipped, including
`docs/specs/workflow/spec_workflow.py` (`tests.test_spec_workflow`), `docs/mcp-question-set.json`
(`tests.test_mcp_question_set`) and the files in `docs_only_changes.TEST_READ_DOCS`. (b) A
`frontend/` change runs only the frontend tests, while at least 15 backend modules read frontend
files (`test_mcp_figure_style`, `test_mcp_cycles_completion`, `test_app_channels`,
`test_check_versions_script`, `test_updater_configuration`, `test_frontend_channel`, ...).
(c) `scripts/X.py` maps only to `tests.test_X`: a change to `scripts/docs_only_changes.py` skips
`tests.test_release_workflow`, which drives `resolve_preflight_reuse` into it;
`scripts/frontend_channel.py` skips `test_app_channels`/`test_release_workflow`.
Fix: reuse `docs_only_changes.is_docs_path` (with `TEST_READ_DOCS`) for the skip; map
`frontend/` changes to the backend modules that read frontend files (a grep-built list or the
coverage map of file reads); run everything for an unmapped script unless a test-map entry exists.

**M2 - A module that runs no tests passes.**
`scripts/test_worker.py:126`: `ok = import_error is None and result.wasSuccessful()`. Verified:
an empty module gives `ok True, tests_run 0`; on `origin/main` `python -m unittest <module>` exits
5 ("NO TESTS RAN") and the runner failed it. A renamed class, a stray `if False:` or a
`load_tests` that returns nothing now passes silently. Fix: require `testsRun > 0` (or an explicit
skip) unless the module opts out.

**M3 - Modules that bind their own data root before importing the app are no longer isolated in a worker, and keep analysis-result caches between runs.**
`scripts/test_worker_state.py:147-175` with `tests/test_golden_analysis.py`,
`test_golden_approval_checkpoints.py`, `test_mcp_family_golden_parity.py`,
`test_mcp_question_set.py`, `test_mcp_review2_golden.py`, `test_mcp_review3_timecap.py`. These set
`CELLXPLORER_DATA` to a fresh `mkdtemp` before importing `app`; in a worker the app is already
imported and rebound to the runner's per-module folder, so the assignment does nothing (verified:
`config.APP_DATA_DIR`, `cache.CACHE_DIR` and `analysis_cache._ROOT` all point at the runner folder).
Outside preflight that folder is persistent (`%TEMP%\cxt-<digest>\m<hash>`): it holds 92, 168, 16
and 6 analysis-result files for four of these modules, and re-running `tests.test_mcp_review3_timecap`
left all three of its result files untouched (served from the earlier run). The tests therefore
exercise the cache-hit path instead of the compute path on a re-run. Likely, not proven: this is
the cause of the "Coverage after" table's unexplained `family_compute.py` 149, 159-161 and
`time_capacity_compute.py` 166, 178-181 gap, which are exactly the miss/store lines skipped on a
`load_result` hit. Preflight itself uses a fresh temporary root, so the gate is unaffected.
Fix: empty the module data folder before each module (the unused `WorkerState.remove_data`), or
mark these modules `ISOLATED_PROCESS`, and re-measure the coverage table.

**M4 - Worker reset problems are invisible, and a failed reset keeps the worker serving.**
`scripts/test_worker.py:296-305`, `scripts/test_worker_state.py:211-271`. `leaks` is written only
into the JSON report; nothing prints or fails it (the last local report has no `leaks` key at
all). When `after_module` raises, the module still passes and the worker takes the next module
with environment, cwd, `sys.path`, warnings and logging not restored. No check exists for
leaked threads, child processes or executors (`threading.enumerate()`,
`multiprocessing.active_children()`). The `getattr(value, "cache_clear", None)` probe on every
module-level value calls `LazyModule.__getattr__`, which force-imports each lazy module during the
reset; an import error there aborts the rest of the reset. Fix: print leaks in the summary (fail
on GitHub), retire the worker after a failed reset, add thread/child checks, and skip
`LazyModule` instances (or only call `cache_clear` on `functools` wrappers).

**M5 - The time budget allows whole modules instead of naming tests, so a new slow test is not noticed.**
`tests/test_time_budget.json`. 124 of the 138 `tests` entries are module keys that give every test
in the module a large per-test limit (for example `tests.test_import_search_parity` 48,300 ms,
`tests.test_benchmark_network_reads` 29,000 ms, `tests.test_mcp_access_guard` 20,600 ms), and 174
of 206 entries share one boilerplate reason. Decision 14 asks for a reason per listed test, and
Part A.2's purpose is that a new slow test shows up; in these modules a new 20 s test passes
silently. The limits were measured on one loaded local run; enforcement (10x on GitHub) has not
run on GitHub because feature-branch pushes do not trigger preflight, so "nothing is over ten
times its limit, so GitHub's enforcement passes" (line 171) is a prediction.
Fix: list the individual slow tests with their own reasons, keep module-wide keys only for
documented exceptions, and run the workflow by `workflow_dispatch` on this branch before merging.

**M6 - No real child process returns a pattern-search result any more.**
`tests/test_import_search_filters.py:185-260`. The timing tests now use `_FakeClock`/`_FakeChild`;
the only real spawn is `test_runaway_pattern_is_killed_in_a_real_child`, which proves the kill.
The success path (child runs `_regex_job`, puts `(True, rows)` on the queue, parent reads it) is
no longer executed by any test, and coverage.py cannot see it from the parent. Decision 11 keeps
one real smoke per mechanism. Fix: add one real-child happy-path test on a tiny catalog
(budget-listed).

**M7 - This document misstates what was removed, against decision 10.**
Line 185 says "no test removed", but `tests/test_incremental_cache.py` removed
`test_every_golden_source_grows_byte_identical_with_record_reads` and
`..._parsing_everything` (now one golden source with record reads plus synthetic chains; the
record-reads-off path no longer sees any real recording), and `tests/test_mcp_bulk_raw.py`
turned the real-spawn raw build into an in-thread run (one real-process smoke remains at
`test_the_real_spawned_process_builds_the_file`). Decision 10 requires listing each with what
covers it. The coverage-gap explanation in "Coverage after" is probably wrong (see M3). The rest of
the honesty statements (targets not reached, one final preflight instead of five, no load test,
Part F.1 and the decision 15 asset cache not done) are accurate.
Fix: add the removed-test list with the covering tests, and correct lines 171, 185 and the
coverage table.

### Low

**L1 - Worker logging writes to a closed stream.** `scripts/test_worker.py:258`,
`scripts/test_worker_state.py:137`. `logging.basicConfig` in `app.main` binds the root
`StreamHandler` to the preload capture wrapper, which is closed after preload; `preload` then
snapshots that handler as the baseline. Every app log record prints "--- Logging error ---
ValueError: I/O operation on closed file" (verified: 59 module logs in the last run, 68 in
`tests.test_database_migrations`). Results are unaffected; failure logs are noisier.
Fix: rebind root `StreamHandler.stream` to the current `sys.stderr` in `before_module`.

**L2 - `cache_assets` keys ignore `frame.attrs` and patched cache settings.** `tests/cache_assets.py:45-50`.
`cache.build` output depends on `raw.attrs["biologic_gcpl"]` and on settings such as
`RAW_CACHE_ROW_GROUP_SIZE`; two calls differing only there would share one cached build. No
current collision found. Also: the copied template skips the `incremental_build.remember`
pointer, and in a worker `tests.*` is purged per module, so "once per process" is once per module.

**L3 - The test bundle cache misses new shadowing files.** `frontend/tests/support/testBundle.ts:129-134`.
The manifest hashes resolved inputs only; adding a file that a previous resolution would now
pick (for example `foo.ts` beside an imported `foo/index.ts`) does not invalidate the bundle.

**L4 - `before_module` runs under the previous module's coverage context.** `scripts/test_worker.py:278-279`.
Lines executed by the rebind are attributed to the previous module in the test map.

**L5 - Docs-only detection edges.** `scripts/docs_only_changes.py`. The completeness test only scans
`tests/*.py` and `scripts/*.py` for `docs/...md` literals (not root `.md`, backend or frontend
readers; none exist today). An unexpected exception in the check fails the job instead of falling
back to running the suite. The core logic (newest green ancestor, failure on an ancestor and
truncated diffs fall back) is sound.

**L6 - `db_template` is keyed by `id(metadata)`.** `tests/db_template.py:20`. An id reused after
garbage collection would return the wrong schema; latent, all callers pass `Base.metadata`.

**L7 - Quick mode with no usable git base checks only uncommitted files.** `scripts/preflight.py:447-462`.
A git failure gives no changed files and a green run with only the type check; with neither
`main` nor `origin/main` present, committed branch changes are ignored. Quick mode also skips the
Vite bundle. Fix: run everything when the merge base cannot be found.

**L8 - Lock release does not stop a killed holder's children** (uncertain impact).
`scripts/preflight_lock.py`. If the holding preflight is killed, its workers can keep running after
the lock is released, so the next suite may overlap them. Otherwise the lock (non-inheritable
handle, owner file, inherited-hold variable) looks correct.

### Verdict

The branch delivers a large, real speed-up (410 s failing median to 131 s passing) and the
docs-only skip, release reuse, lock and `db_template` changes look correct. The fixture rewrites I
read keep their assertions. It should not merge as is: H1 can turn a failing frontend test green
in preflight and on GitHub, and H2/M1 make the documented quick preflight run far fewer tests than
the change needs. M2-M4 weaken isolation guarantees the old one-process-per-module runner gave for
free and should be fixed with H1/H2; M5-M7 are budget, smoke and documentation corrections. The
spec's speed targets are not reached, as this document already says.

## Review triage and fixes (2026-12-11)

Fixed (high and medium):

| Finding | Fix | Test |
|---|---|---|
| H1 | A shard's non-zero exit with no failing test fails every file in the shard; a file with no results always fails; a failing test is charged to its own file. | `test_real_node_failures_outside_a_test_fail_the_shard` (real Node: `exitCode`, throw after the tests, throwing `describe`, `process.exit(0)`), `test_a_failing_test_is_charged_to_its_own_file` |
| H2 | Only a passing whole-suite `--coverage` run writes the test map, marked `"complete": true` with the module count; quick mode ignores any other map and runs everything. | `test_only_a_complete_map_is_used`, `test_only_a_passing_whole_suite_writes_the_map` |
| M1 | Documentation is skipped by `docs_only_changes.is_docs_path` (so Markdown tests read is not skipped). Non-`backend/app` files run every test module that names them, or names a script that uses them; frontend changes also run the backend modules that read frontend files; shared test helpers and unnamed files run everything. | `test_documents_tests_read_run_those_tests`, `test_a_script_used_by_another_runs_that_scripts_tests_too`, `test_frontend_changes_run_the_frontend_files_and_the_modules_that_read_them` |
| M2 | A module that runs no tests (and skips none) fails. | `test_a_module_without_tests_does_not_pass` |
| M3 | The runner empties each module's data folder before it runs, in worker and process mode. This also explains the coverage that came and went: `family_compute` 149/159–161 and `time_capacity_compute` 166/178–181 are now covered in the whole-suite run, and one line (`analysis_engine` "source changed" badge) that was only reached through an earlier run's leftovers now has its own assertion in `test_cached_result_gets_fresh_availability_badges`. | whole-suite coverage comparison |
| M4 | The worker reports threads and child processes a module leaves running (idle thread-pool workers excepted) and the runner prints them as `WARN … left behind`; a worker whose reset fails retires and its slot starts a fresh one; the `cache_clear` probe looks on the type, so it no longer imports lazy modules. | `test_a_thread_a_module_leaves_running_is_reported`, `test_a_worker_whose_reset_failed_retires_and_its_leaks_are_shown` |
| M5 | `tests/test_time_budget.json` names each slow test (921 entries) and keeps module entries only for modules over 6 s; reasons say what the test does that is slow. GitHub enforcement is described as expected, not seen. | budget check on the loaded run: nothing over ten times |
| M6 | `test_a_real_child_returns_the_matches` spawns a real pattern-search child that answers. | itself |
| M7 | "Removed tests" section above lists every removed or changed-in-kind test and what covers it. | — |

Left for the owner (low): L1 closed-stream logging noise in worker logs; L2 `cache_assets` keys
ignore `frame.attrs` and patched cache settings; L3 test-bundle cache misses newly shadowing files;
L4 `before_module` lines attributed to the previous module's coverage context; L5 docs-only
detection edges (non-`tests`/`scripts` readers, exceptions fail rather than fall back); L6
`db_template` keyed by `id(metadata)`; L7 quick mode with no usable git base checks only
uncommitted files and skips the Vite bundle; L8 a killed preflight's workers can outlive the lock.

After these fixes: full `python scripts\preflight.py` **PASSED** in 125.2 s (tests 124.3 s with 16
workers, type check 5.5 s, bundle 7.0 s), 374 test files/modules, no `left behind` warnings.
Whole-suite coverage of `backend/app`: 44,961 of 51,526 lines (87.3%; before 44,902 of 51,492).
Lines covered before and not in this run are timing races only: `import_search_index` 134, 370,
595 and `mcp_bridge` 398 (an event poll that reaches the backend before its call), each covered
in other runs. The 30 s local and 2 min GitHub targets remain unmet; see "Not yet reached".

## Cumulative implementation review of 134.1–134.3

The three follow-ups share `codex/134-preflight`. This section records an implementation
review and local qualification. The earlier independent review above predates these
follow-ups. The requested independent Opus 5.5 review remains open.

### Checks and corrections

- **134.1** keeps the three-field test records, attributes phases by position and
  reconciles the complete result set, including Node shard membership. The scheduling
  history is separate from the last diagnostic run. A failed worker cannot promote a
  partial run. Quick mode stays separate. Full preflight now always runs the frontend
  files, including on a matching policy fingerprint. The repeat-run regression checks
  that only TypeScript and Vite can be skipped. Explicit backend-only diagnostic
  selection remains available.
- **134.2** retains the original inputs and approvals. The [scientific evidence](../134.2-thirty-cycle-references.md#implementation-and-evidence-2026-12-12)
  records 68 cases and the comparison of 928 endpoints. The only dense reduction
  retains actual readings and checks cumulative inventory. The continuation keeps
  its full source chain and the 22–51 window. Rechecked changed parser identity,
  isolated copies, failed publication, concurrent acquisition and corruption.
  An empty-store run raised a Windows permission error during the continuation.
  The original error lacked an operation name. Publication now retries only Windows
  access and sharing conflicts for at most two seconds under the per-key lock.
  Cleanup uses the bounded repository helper. Persistent failures still fail the test.
  Diagnostics expose the operation and error code without source paths.
- **134.3** retains real process, watcher, installer denial, import, privacy and
  golden checks. Five catalog passes copy one deterministic input, each with a
  separate scan, in-flight change and full snapshot comparison. A loaded spawn
  could expire the two-second silence watchdog before the first frame. The
  cancellation tests now await delivery on a controlled indexer clock and
  measure real cancellation, including the 2.5 s bound. The stalled-header test
  advances past the deadline only after a real header and an empty receive.
- The nested folder tests originally skipped class setup. They now use a suite
  and assert that the case ran. A separate regression commits an edit in one
  populated library and reads the untouched row in another. Shared MCP fixtures
  include continuation review cases. Jobs, grants, tasks and saved-analysis
  lifecycle actions still run per test. Library database tests already clone
  closed templates. The profiler builds the first copy and validates independent
  raw, cycle and prepared caches for every hash. Workbook streaming retains all
  60,000 added rows and real byte counts. Portable imports copy the report, source
  and cache into an empty directory for each mutation.
- The cold run exposed an order-dependent path-length failure after the profiler.
  A replay showed stale service roots across module boundaries. The worker now
  rebases both the previous module root and the temporary fixture root. It also
  detaches startup logging from the closing capture stream, switches coverage
  context before module setup and keys SQLite schemas by the metadata object
  (earlier findings L1, L4 and L6). The synthetic input digest includes frame
  attributes. Arbitrary patched settings still require bypassing shared inputs.
- A diagnostic order exposed timing hooks that the profiler test installed
  on `unittest.TestCase` and left behind. The test restores its hooks and
  the runner regression uses a module-local clock. The two modules also
  passed together in a single worker. Another loaded 16-worker trial reached
  the real authenticated tools route's HTTP timeout. Kept its ten-second
  limit intact. The timed comparison in [134.3](../134.3-qualify-full-preflight.md)
  starts after these diagnostic runs, with power sampling enabled.

No product or migration files changed in the three follow-ups. No test was
deleted in 134.3. All batched installer cases still receive an individual outcome.
The warm-build test now requires fresh frontend results. The default worker-count
test checks the new cap and a smaller explicit budget. The legacy budget
defaults and GitHub ten-times enforcement remain in force.

### Coverage

The first instrumented run passed but reached 515 lines of the indexer against
518 before. Added deterministic stop-during-admission, superseded full and delta
batch, and post-spawn pause regressions. The repeat passed 5,185 checks with two
link skips and reached 525 lines in the indexer. It exercised the previously
intermittent indexer lines 134, 370 and 595 and bridge line 398.

| Backend | Covered statements | Statements | Coverage |
|---|---:|---:|---:|
| Parent baseline, 152e1481 | 44,902 | 51,492 | 87.20% |
| 134.3, full worker suite | 45,001 | 51,531 | 87.33% |

The [per-file comparison](134.3-coverage-after.json) records all 174 files and
the current 6,530 missing line numbers as inclusive ranges. No file fell below
its [baseline count](134-coverage-before.json). The baseline retains counts
only, so an exact historical line-by-line difference is unavailable here.
Both sets of per-file counts use executed lines, which sum to 308 more than
the coverage.py statement total in each run. Both measures increased by 99.

### Quiet local qualification

The [worker sweep](../134.3-qualify-full-preflight.md#implementation-and-worker-selection-2026-12-12)
precedes three added race regressions. The final default was exercised without
a jobs override. The first run with warm assets and an invalidated frontend
build took 127.02 s, with TypeScript at 1.94 s and Vite at 4.84 s. A further
150.22 s run overlapped local report analysis. The next five consecutive
invocations ran individually without another test suite or build. Windows
reported AC power and no energy saver throughout. The runs used the same
checkout, 12 slots and all available collections. Only type checking and
bundling hit the stage cache. The test ID and outcome sets matched exactly
across the five runs. All 197 backend modules and 179 frontend files ran,
with 5,185 passes and two Windows link skips per run. One untracked converter
module contributed 12 local passes. No test outcome was reused.

| Run | Launch to exit | Test pool | Process tree CPU | Last task and slot | Local warnings |
|---|---:|---:|---:|---|---:|
| 1 | 176.624 s | 175.166 s | 1,384.53 s | source_error_messages, 4 | 1,029 |
| 2 | 176.114 s | 174.726 s | 1,376.09 s | db_configuration, 7 | 995 |
| 3 | 173.870 s | 172.768 s | 1,372.75 s | database_identity, 10 | 1,023 |
| 4 | 163.770 s | 162.551 s | 1,350.56 s | smoke_packaged_backend_script, 0 | 926 |
| 5 | 163.573 s | 162.471 s | 1,365.92 s | smoke_packaged_backend_script, 8 | 934 |

**Median 173.87 s, range 163.57–176.62 s, spread 13.05 s. The 30 s target
was missed by 143.87 s.** The 134.2 single run took 137.52 s externally with
16 slots. These measurements do not establish an overall speedup over 134.2.
The original parent median of 410 s involved failures, so it is a historical
reference only. CPU totals for 134.2 were unavailable. Job-object user plus
kernel CPU time for the five complete preflights had a median of 1,372.75 s.
At 16 logical processors, 30 s allows at most 480 CPU-seconds. Scheduling
alone cannot close that difference at this measured workload.

Per-test distributions use the median duration of each passing test across
the five runs. The median of those durations was 18.8 ms (backend alone
64.2 ms). The default 100 ms goal and short exception list remain unmet.
Module durations include fixtures. Concurrent times overlap.

| Duration | 134.2 single run | 134.3 median per test |
|---|---:|---:|
| Under 10 ms | 2,345 | 2,351 |
| 10 to under 100 ms | 1,167 | 1,263 |
| 100 to under 500 ms | 1,188 | 1,135 |
| 0.5 to under 2 s | 355 | 322 |
| 2 to under 10 s | 99 | 101 |
| 10 s or more | 24 | 13 |

| Slowest modules, union of top tens | 134.2 (s) | 134.3 (s) |
|---|---:|---:|
| time_capacity_reference | 78.45 | 111.11 |
| installer_upgrade_gate | 97.99 | 66.51 |
| import_search_live | 51.95 | 53.22 |
| portable_analysis | 66.62 | 52.44 |
| incremental_cache | 55.50 | 52.07 |
| analysis_engine | 46.27 | 50.62 |
| import_search | 54.04 | 49.01 |
| mcp_bulk_raw | 47.03 | 45.69 |
| import_search_parity | 38.63 | 45.12 |
| benchmark_network_reads | 43.47 | 39.01 |

| Slowest individual checks, union of top tens | 134.2 (s) | 134.3 (s) |
|---|---:|---:|
| Five catalog parity passes | 38.27 | 44.73 |
| Private MB final charge, full and sampled | 22.65 | 21.52 |
| Warm pool with distinct worker PIDs | 25.62 | 20.94 |
| Spawn, refresh, change, delete, offline and restart | 13.87 | 15.86 |
| Real client key, connector and bridge | 18.53 | 15.77 |
| Concurrent bridge calls and approval | 13.44 | 15.35 |
| Network copy and phase privacy | 14.08 | 11.90 |
| Mutated golden approval inputs | 9.19 | 11.69 |
| Lifespan port publication and shutdown | 14.35 | 11.67 |
| Bounded BioLogic single-direction headers | 12.78 | 10.89 |
| Workbook index I/O counts | 21.17 | 1.25 |
| Stalled header and subsequent files | 16.08 | 6.59 |
| Installer task account, exit and cleanup | 14.69 | 5.15 |

### Remaining work toward 30 seconds

The five quiet runs spent a median of 1,672.49 worker-seconds in backend
modules, including 1,156.06 in method bodies and 150.16 in per-test setup.
These are elapsed times summed across concurrent workers. Use them to rank
work. The CPU figures above are the separate measure of processor demand.

| Group | Modules | Median worker-seconds | Of which in method bodies |
|---|---:|---:|---:|
| MCP | 39 | 450.49 | 230.07 |
| Import search | 10 | 207.36 | 193.36 |
| Time/Capacity references | 1 | 111.11 | 1.87 |

The reference verifier runs in class setup. Its four-worker standalone
warm time in 134.2 already used 29.97 s. The verifier already reuses
stitched data and measurements within each pairing. Profile copying and
view computation separately, then test reusing pairing-independent inputs
across pairings while checking the existing evidence byte for byte.
Further shortening the approved 30-cycle window would
leave most of the suite untouched. For MCP, separate the cost of library
creation and teardown from actual calls in bulk raw, source import,
bridge and access tests. For import search, profile each of the five
parity passes and live watcher operations inside the test bodies. Even
eliminating all per-test setup would leave most of the measured work.

### Clean Windows CI

These are four-worker manual runs of the standard preflight workflow on
the feature branch. The checkout has only the tracked tests and the public
references. The job includes checkout, dependencies, compilation and cleanup.
The test stage overlaps frontend compilation.

| Revision | Tests | Whole job | Result |
|---|---:|---:|---|
| [8467b797](https://github.com/mattiafelice-palermo/cellxplorer/actions/runs/48904729833) | 267.25 s | 309 s | 22 severe timing overruns |
| [9f4697f5](https://github.com/mattiafelice-palermo/cellxplorer/actions/runs/48906603590) | 130.28 s | 187 s | Docs-only workflow assertion counted four guards instead of five |
| [961df25b](https://github.com/mattiafelice-palermo/cellxplorer/actions/runs/48907267798) | 209.14 s | 278 s | Four severe timing overruns |
| [66cd6461](https://github.com/mattiafelice-palermo/cellxplorer/actions/runs/48908033500) | 156.20 s | 225 s | Passed, 148 local-budget warnings |

The initial signature check included 77.99 s for a cold Rust build and the
test itself. The workflow now builds the locked verifier alongside dependency
installation. Both real signature checks still execute. Temporary Windows
fixture I/O uses the runner temp directory. A regression checks that docs-only
pushes skip the verifier as well as the other installation and test steps.

Seven test exceptions and one module exception were removed after the local
sweep. CI added explicit allowances for 12 real PowerShell cases, the
installer module and a cold frontend bundle. This leaves 927 test and 69
module exceptions. The severe threshold still uses ten times the applicable
allowance. This is a net increase of six test exceptions. Raising an allowance
contributes no runtime savings.

The next five jobs used the same four-worker workflow and test selection.
The first two used the same revision. The third added a named Cycles
renderer allowance like the Time/Capacity card allowance. Earlier jobs
had spent 656, 689 and 708 ms on the first cold Cycles card render.
The first run below took 1,092 ms against the default 100 ms. Its whole
shard passed the functional checks. The cost stays in the test. The
allowance brings the total to 928 tests and 69 modules, seven more tests
than at the start of 134.3.

| Run | Tests | Whole job | Result |
|---|---:|---:|---|
| [1](https://github.com/mattiafelice-palermo/cellxplorer/actions/runs/48909809039) | 208.97 s | 275 s | Failed on the cold Cycles render |
| [2](https://github.com/mattiafelice-palermo/cellxplorer/actions/runs/48909862722) | 187.95 s | 247 s | Passed |
| [3](https://github.com/mattiafelice-palermo/cellxplorer/actions/runs/48910627516) | 214.87 s | 287 s | Passed |
| [4](https://github.com/mattiafelice-palermo/cellxplorer/actions/runs/48910912202) | 165.97 s | 228 s | Passed |
| [5](https://github.com/mattiafelice-palermo/cellxplorer/actions/runs/48911858133) | 164.57 s | 243 s | Passed |

**Median 187.95 s for tests and 247 s for the job.** Both targets were
missed, by 67.95 s and 7 s respectively. The ranges were 164.57–214.87 s
and 228–287 s. All five jobs ran 196 backend modules and 179 frontend
files. These are consecutive qualification attempts across corrections,
including the failed gate. Runs 1–2 used 24f83c32, runs 3–4 used 10bc07da
and run 5 used 46e014bd with the loopback fix below. The measurements
cannot establish a speedup for an individual change. No matching
five-run pre-change sample was available.

### Worker isolation and lock contention

The first contention test found the stale docs-only assertion and one
order-dependent path-length failure. In a fresh worker, running the MCP
question set immediately before the path-length tests reproduced a cache
tail of 165 characters instead of 185. The analysis cache first loaded in
the question set's temporary directory and kept paths there after cleanup.
The first attempt at restoration reloaded the module. The profiler correctly
detected that its function identities had changed. The fixture now moves
only path constants under the old cache root and clears the size tracker.
The regression checks the actual thumbnail index path inside and after
the fixture. The two-module replay now reports 185 in both modules.

A separate Windows access conflict killed a test reader and forced a third
process in a two-reader test. The doubles now poll again on a temporarily
locked request, as the real header reader does. The scheduler still enforces
the original deadline. The test still requires exactly two reader PIDs.

Five consecutive waiting runs then passed in 149.46, 169.88, 165.55,
169.46 and 164.15 s after lock acquisition. An additional waiter hit
Windows socket error 10053 while reading the reply to a POST to a
removed approval route in the real bridge smoke test. The test now
keeps a loopback HTTP connection open until both responses are read.
It sends the same JSON and requires a real 404 or 405 on the POST.
No connection failure counts as a rejection and there is no retry.

**Final lock check with the code at 46e014bd passed all six runs.** One
full preflight started first. Five more started together two seconds later.
Each waiter logged exactly one wait and one acquisition. All six ran 197
backend modules and 179 frontend files with identical test IDs and outcomes
(5,186 passes, two Windows link skips). The extra pass since the quiet runs
is the CI dependency check. The timelines accounted for every file, with
no overlapping work on a slot, missing phases or reported worker leaks.
Power samples remained on AC with energy saver off.

| Acquisition order | Launch to exit including queue | Preflight after lock | TypeScript and Vite | Last task and slot |
|---|---:|---:|---|---|
| Initial | 149.15 s | 149.02 s | 1.63 s and 3.99 s | installer_helper, 11 |
| Waiter 1 | 314.07 s | 166.35 s | Cached | db_configuration, 0 |
| Waiter 2 | 479.75 s | 165.66 s | Cached | frontend shard 6, 11 |
| Waiter 3 | 643.91 s | 163.73 s | Cached | db_configuration, 2 |
| Waiter 4 | 806.80 s | 162.50 s | Cached | release_notes_script, 10 |
| Waiter 5 | 969.36 s | 162.62 s | Cached | packaging_backend, 9 |

The five waiting runs had a median of 163.73 s after lock acquisition.
They measure contention and remain separate from the quiet launch-to-exit
sample. The requested independent Opus 5.5 reviewer was unavailable.
The branch remains open for review and owner approval. No merge or tag.

## Verified routine preflight

The owner approved reuse of unchanged results for local work on 2026-12-12.
Only a successful full run on this checkout can establish the baseline.
`python scripts/preflight.py --full` runs the whole suite, type check and
bundle. CI requests that mode explicitly. It also ignores local evidence
even if invoked without a flag. The existing documentation-only workflow
decision is separate.

Each routine run rechecks the four golden sources against their expected
scientific projections, including the 30-cycle comparisons. It exercises
all seven approval checkpoints and their negative controls. It also runs
the available private MB and continuation checks and every Node file.
The larger Time/Capacity matrix can reuse its last successful full result.
The command hashes all three private collections and the fixtures before
and after running. A change to a recording, parser, calculation, matrix
renderer, shared helper or tool identity requires fresh verification.
The command falls back to the full suite if it cannot establish the inputs.
No scientific expectation or tolerance changed.

### Coverage and individual checks

The complete instrumented run reached 44,994 of 51,531 backend statements
(87.31%). Each of the 174 files met or exceeded its [parent baseline](134-coverage-before.json).
Compared with the previous 134.3 sample, line execution varied in the one-row
paths in `biologic_gcpl.py` (1546, 1568, 2373) and `canonical_cycling.py` (478),
the indexer and live watcher (347 and 179), and the missing-file path in
`parsing.py` (851–852). The source monitor gained one line. The net change
was seven fewer statements than that sample and 92 more than the parent.
No production code changed.

The two real Windows link operations moved into `tests.test_symlink_handling`.
The original `ParentFolderResolverTests.test_a_leaf_link_falls_back_to_full_resolution`
from `test_network_import` and `ClientConfigTests.test_a_symlinked_config_stays_a_link`
from `test_mcp_review2_approvals` keep their setups, assertions and privilege
checks. Both retry on every invocation. Other modules with a skipped test
must run again too. No test was removed. The Node timing report now includes
nine previously unreported tests in nested suites.

### Launch-to-exit measurements

The same checkout, available collections and prepared inputs were used
throughout, with 12 workers and no job override. Power samples every two
seconds showed AC with energy saver off. An external timer included Python
startup, input hashing, cleanup, report verification and exit. CPU seconds
include descendants. The full command forced the build. The five following
launches of `python scripts/preflight.py` verified the existing build and
its output. These runs used the default mode, without `--quick`.

| Run | Wall time | CPU time | Fresh passes | Link skips | Last task and slot |
|---|---:|---:|---:|---:|---|
| Fresh full | 107.829 s | 1,004.80 s | 5,209 | 2 | Frontend shard 8, slot 1 |
| Routine 1 | 18.286 s | 135.95 s | 1,706 | 2 | MCP Cycles completion, slot 5 |
| Routine 2 | 16.794 s | 129.78 s | 1,706 | 2 | MCP Cycles completion, slot 5 |
| Routine 3 | 18.327 s | 134.27 s | 1,706 | 2 | MCP Cycles completion, slot 5 |
| Routine 4 | 17.179 s | 133.50 s | 1,706 | 2 | MCP Cycles completion, slot 5 |
| Routine 5 | 17.656 s | 134.81 s | 1,706 | 2 | MCP Cycles completion, slot 5 |

The routine median was **17.656 s**, with a 1.533 s spread and a median of
134.27 CPU seconds. Each invocation had a distinct report ID and matched
the full run's test names and outcomes for all 12 selected backend modules
and 179 frontend files. This includes the 33 golden tests and the approval
checks with eight deliberately incorrect inputs. The other 187 backend
modules accounted for 3,503 previously passing checks. The complete report
remained byte-for-byte unchanged. As in the previous local qualification,
the counts include an untracked local converter test module on the full run.

The full run took 105.24 s in the test stage, including 66.60 s for the
Time/Capacity reference module. TypeScript took 5.10 s and the bundle took
8.95 s in parallel. This is one fresh sample. The earlier 173.87 s median
remains the historical five-run full-suite measurement.

Two temporary changes exercised the default command separately. Adding an
assertion to an existing Python test module took 17.499 s. Its new test ID
appeared in the report as a pass among 1,739 fresh passes in 15 backend
modules and 179 frontend files. Adding a TypeScript source file outside the
matrix renderer took 20.376 s, including 7.33 s for the type check and 6.49 s
for Vite. It ran 22 backend modules and all frontend files, with 1,884 fresh
passes. Both had the same two link skips. Restoring the original files and
revalidating the original build took 19.299 s. A backend application change
still requires the full command's work and can exceed 30 s.

### Installer timing follow-up

The [first clean Windows job](https://github.com/mattiafelice-palermo/cellxplorer/actions/runs/48951485701)
on `4ded6929` passed the functional checks. The job failed because generating
16 installer scenarios took 1,251 ms against a severe cutoff of 1,000 ms.
The test stage took 212.73 s. The installer module took 29.9 s. The same
matrix case took 1,048 ms during the local full run.

Three probes now share a single PowerShell launch. Each runs in a separate
scope. They exercise the real timing wrapper and failure event, 16 installer
scenarios and a disposable profile-only worker. The driver boundary is
required before writing a functions-only script. The installer driver never
runs in these probes. Environment mutations, rejected launches, file locks,
timeout and exit-code checks retain their separate processes. The previous
400 ms timing-wrapper exception was removed. The module budget still counts
all setup, including the PowerShell launch.

All 36 checks had the same IDs and outcomes in the focused replay. The three
probes previously took 1.140 s combined in a focused run. Their shared
fixture took 0.444 s and the three Python assertion methods took 0.0008 s
combined. These are individual samples. The whole installer module varied
from 13.44 s in the earlier focused run to 16.24 s in the replay.

The fresh local preflight with the shared probes passed in 114.235 s
(1,002.97 CPU seconds, AC, energy saver off). The shared fixture took
0.661 s under load and the installer module took 41.98 s. The test stage
took 111.90 s, including the 71.69 s Time/Capacity matrix. Frontend shard 9
on slot 5 finished last. TypeScript took 1.56 s and Vite took 4.28 s.
All 5,209 passes and two link skips matched the IDs and outcomes above.

The five consecutive routine launches after that full pass used the same
inputs and 12-worker configuration. Each one ran 1,706 passing checks, retried
the two link checks and verified the unchanged frontend build. All five
finished on MCP Cycles completion in slot 5. Their individual reports matched
the full results for the 191 selected modules and files. Windows reported
mains power with energy saver off throughout.

| Routine run | Wall time | Process tree CPU |
|---|---:|---:|
| 1 | 18.666 s | 138.44 s |
| 2 | 18.667 s | 134.27 s |
| 3 | 18.226 s | 135.27 s |
| 4 | 17.527 s | 132.81 s |
| 5 | 17.455 s | 132.59 s |

The median was **18.226 s** (1.212 s spread) and 134.27 CPU seconds.

### Scientific result check and clean Windows rerun

On `2e62218c`, an independent local check added 1 mAh to the first
computed charge capacity of the Cycles baseline in two disposable result
copies. Both `test_cases_match_expected_projections` and
`test_routine_projections` rejected the modified value with a comparison
error identifying `charge_capacity_mah`. No source, expected file, approval
or tolerance was edited. The default command then passed on the original
inputs in 15.37 s. This extra launch is outside the five-run sample.

The [clean Windows rerun on 2e62218c](https://github.com/mattiafelice-palermo/cellxplorer/actions/runs/48952534785)
passed. The workflow invoked `python scripts/preflight.py --full` with
four workers. All 198 tracked backend modules and 179 frontend files
passed with the committed references. Private collections were available
only in the local runs. The installer module took 21.84 s. There were
104 budget warnings and no severe overruns. Tests took 141.76 s, exceeding
the 120 s CI target by 21.76 s. The whole job took 202 s, inside the 240 s
target. This is a single CI run. Independent review and owner approval
remain pending.

## 134.4 implementation evidence

**2026-12-12 · Benchmark revision `690ad664` · Independent review pending.**

[Child implementation and experiments](../134.4-fresh-preflight.md#third-implementation-checkpoint).
This change is limited to tests and test infrastructure. The application readiness issue is tracked
[separately in the backlog](../../future-improvements.md#investigate-missing-readiness-signals-in-pattern-search--2026-12-12-w50).

### Fresh local preflight

Five separate `python scripts/preflight.py --full` invocations ran to completion
with the default 12 workers on the local 16-logical-processor Windows machine.
A 30 s pause separated the launches. Elapsed times include launch through exit.
The driver recorded process-tree CPU through Windows job accounting and sampled
mains power and energy saver during each command. Every sample showed mains
power with energy saver off. None of the five overlapped another local test
suite or build. All four stages executed on every run. Each used verified
prepared inputs and recomputed test results. No result or frontend build was
reused.

| Run | Elapsed s | Tests s | Version s | TypeScript s | Vite s | CPU s | Processes | Warnings | Final wait mean / max s |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 1 | 113.873 | 110.83 | 0.10 | 1.81 | 4.31 | 1,000.55 | 361 | 503 | 0.47 / 0.79 |
| 2 | 107.214 | 104.77 | 0.08 | 1.66 | 4.00 | 974.88 | 362 | 448 | 0.40 / 0.65 |
| 3 | 128.712 | 125.62 | 0.09 | 1.48 | 3.80 | 1,117.94 | 361 | 812 | 1.36 / 1.94 |
| 4 | 156.276 | 153.06 | 0.10 | 1.66 | 4.09 | 1,230.02 | 375 | 1,005 | 0.92 / 1.63 |
| 5 | 158.611 | 155.11 | 0.08 | 1.67 | 4.10 | 1,144.83 | 369 | 1,113 | 1.42 / 2.07 |

**Median 128.712 s, range 107.214–158.611 s, spread 51.397 s.** The 75 s
milestone is 53.712 s away. The median exceeded the 134.3 single sample
of 114.235 s by 14.477 s. The preceding five-run series on `e728687f`
had a median of 100.244 s and a best time of 96.601 s. The difference
between series is larger than many of the focused improvements. The data
do not establish a sustained whole-command speedup or a cause for the
variation. Neither series met 75 s, 50 s or 30 s.

Every final report had a different run ID. Comparing multisets of file,
test ID and outcome found all 3,724 original backend passes, 19 additions,
the same two Windows link skips and 1,485 frontend passes. Every run had
5,228 passes across 199 backend modules and 179 frontend files. Twelve
local passes came from the untracked converter module and remain outside
the branch. There were no new skips, omissions or test removals.

### What the workers waited for

The median of the five mean waits at the end of the pool was 0.92 s.
Including the gaps between tasks and at pool startup and shutdown,
the mean unassigned time per slot ranged from 0.45 to 1.45 s. The timing calculation merges overlapping intervals within each
slot. The matrix reserves two other slots while distributing its cases.
Occupying a slot can include waiting for child processes or I/O.

The median run used about 8.69 CPUs on average. At that rate 75 s allows
about 651 CPU seconds, some 467 fewer than that run consumed. Finer
assignment alone cannot deliver that saving. The biggest individual test
remains the five real catalog passes. Further work should measure the
cost of imports and file preparation inside the child processes.
The isolated changes, including those that saved no time, are described
[in the child](../134.4-fresh-preflight.md#processes-and-file-activity).

| Local metric | 134.3 single full run | 134.4 median |
|---|---:|---:|
| Process tree CPU s | 1,002.97 | 1,117.94 |
| Processes | 440 | 362 |
| Backend setup s | 100.98 | 102.40 |
| Backend test bodies s | 788.34 | 883.94 |
| Backend fixtures s | 124.06 | 141.40 |
| Backend imports s | 20.62 | 18.57 |
| MCP modules s | 295.45 | 346.70 |
| Import search modules s | 137.31 | 127.89 |
| Backend median / p95 / p99 ms | 44.0 / 834.4 / 4,337.8 | 55.7 / 955.1 / 4,441.6 |
| Frontend median / p95 / p99 ms | 0.30 / 27.1 / 161.0 | 0.47 / 42.0 / 321.0 |
| Combined median / p95 / p99 ms | 13.6 / 587.9 / 3,501.8 | 21.0 / 744.4 / 3,234.9 |

The module and phase totals include overlapping waits. The distributions
use passing tests only. Each final bucket is the median of five counts,
so the column need not add to 5,228. The two tables after it include the
union of each side's ten slowest items. Ranks are for the final series.
Module names omit `tests.test_` and test names omit the class and `test_`.

| Duration | 134.3 | 134.4 |
|---|---:|---:|
| Under 1 ms | 1,700 | 1,512 |
| 1 to under 10 ms | 768 | 790 |
| 10 to under 50 ms | 902 | 932 |
| 50 to under 100 ms | 583 | 527 |
| 100 to under 500 ms | 944 | 1,103 |
| 0.5 to under 2 s | 227 | 306 |
| 2 to under 10 s | 78 | 82 |
| 10 s or more | 7 | 5 |

| Rank | Backend module | 134.3 s | 134.4 s |
|---:|---|---:|---:|
| 1 | `time_capacity_reference` | 71.69 | 63.30 |
| 2 | `installer_upgrade_gate` | 41.98 | 49.43 |
| 3 | `incremental_cache` | 35.36 | 36.95 |
| 4 | `portable_analysis` | 30.23 | 36.17 |
| 5 | `analysis_engine` | 28.95 | 35.52 |
| 6 | `mcp_bulk_raw` | 29.55 | 33.97 |
| 7 | `import_search_parity` | 24.91 | 30.08 |
| 8 | `import_search_live` | 36.51 | 29.95 |
| 9 | `start_webapp` | 33.14 | 29.07 |
| 10 | `network_import` | 23.29 | 27.64 |
| – | `import_search` | 27.96 | 21.02 |

| Rank | Backend check | 134.3 s | 134.4 s |
|---:|---|---:|---:|
| 1 | `import_search_parity.batched_pass_matches_reference_snapshot` | 24.75 | 29.93 |
| 2 | `private_mb_release.final_charge_in_full_and_sampled_analysis` | 14.28 | 17.93 |
| 3 | `installer_upgrade_gate.native_token_environment_excludes_inherited_profile_variables` | 11.17 | 13.32 |
| 4 | `import_search.actual_spawn_scan_refresh_change_delete_offline_and_restart` | 9.34 | 10.82 |
| 5 | `start_webapp.both_selected_ports_are_released` | 7.40 | 10.04 |
| 6 | `mcp_access_guard.a_client_key_reaches_only_the_connector_routes_and_the_bridge_works_end_to_end` | 11.95 | 9.63 |
| 7 | `app_startup.lifespan_starts_and_stops_cleanly` | 6.56 | 9.57 |
| 8 | `docs_only_changes.every_markdown_file_a_test_or_script_reads_is_listed` | 6.30 | 9.18 |
| 9 | `network_import.every_golden_source_builds_identically_staged_and_direct` | 7.41 | 8.82 |
| 10 | `biologic_closure.header_batch_is_bounded_with_single_direction_capability` | 8.70 | 8.64 |
| – | `time_capacity_workers.warm_pool_requires_distinct_worker_pids` | 17.87 | 7.98 |
| – | `mcp_connector.startup_republishes_the_port_keeps_keys_and_shutdown_removes_file` | 12.74 | 0.40 |
| – | `mcp_bridge_protocol.concurrent_calls_and_an_approval_from_a_script_started_bridge` | 11.02 | 8.54 |
| – | `benchmark_network_reads.spec_132_1_copy_and_phase_modes_are_private_and_read_only` | 9.69 | 5.77 |

### Routine and scientific verification

The separate routine command passed in 41.029 s, above the 30 s goal.
All 1,485 frontend tests and 225 fresh backend checks passed. The runner
retried both link checks and verified 3,518 prior backend passes. Golden calculations
and approval checks ran fresh. The Time/Capacity matrix and unchanged
build were reused. The last module was golden analysis. With only 12
backend modules eligible to run, the final wait averaged 7.77 s and
reached 16.83 s. The preceding routine sample on `e728687f` took 20.542 s.
These are single observations. The prior 18.226 s five-run routine median
belongs to 134.3.

Two isolated Python processes ran the 33 golden tests against one
disposable input cache. Starting empty took 7.275 s and published three
manifests. The warm run took 6.089 s and left the three manifest timestamps
unchanged. The reference asset tests also force a new parser identity and
check for a rebuild. The 68-case and committed-only verifier comparisons
were byte-identical to their respective controls. The 30-cycle policy,
scientific expectations, mutation checks and timing thresholds are intact.

### Coverage on the benchmark revision

The 12-worker coverage run passed all 378 backend modules and frontend files
in 180.657 s. It covered **45,008 of 51,531 statements (87.34%)** across all
174 application files. The [parent baseline](134-coverage-before.json)
covered 44,902 of 51,492 statements. On the per-file executed-line measure,
155 files matched their original count, 19 increased and none fell below it.
The sum of executed lines exceeds the statement total by 308 in both runs.

The [134.3 file counts and missing lines](134.3-coverage-after.json)
still apply to 168 files. These six rows give every change from that
snapshot. Paths are relative to `backend/app`. The two right columns give
line numbers newly exercised or missed on this run. Application code was
unchanged between these two measurements.

| File | Parent | 134.3 | 134.4 | Newly exercised | Newly missed |
|---|---:|---:|---:|---|---|
| `routers/files.py` | 2,750 | 2,756 | 2,757 | 190 | — |
| `services/import_search_headers.py` | 252 | 257 | 258 | 320 | — |
| `services/import_search_index.py` | 518 | 525 | 524 | — | 347 |
| `services/import_search_live.py` | 161 | 163 | 163 | 115 | 179 |
| `services/source_monitor.py` | 171 | 175 | 176 | 170 | — |
| `services/time_capacity_workers.py` | 805 | 805 | 810 | 338, 470–473 | — |

The index can break out of a receive loop on a changed scan generation
or a pause. The live watcher can return an empty batch while it waits for
a quiet interval. Earlier 134.4 coverage runs reached both branches. Their
execution depends on timing. The new bridge and background job tests
directly exercise the two late completions found during qualification.

### Clean Windows results for 134.4

**Two of five jobs passed.** All five used revision `690ad664` with four
workers, eight Node batches, 198 tracked backend modules, 179 frontend
files and committed reference inputs. All five attempts count towards
the medians, including failures. The tests and build overlap.
Job time includes dependency installation and excludes time in the queue.

| Windows run | Tests s | Preflight s | Job s | Over budget | Final wait mean / max s | Result |
|---|---:|---:|---:|---:|---:|---|
| [48970975877](https://github.com/mattiafelice-palermo/cellxplorer/actions/runs/48970975877) | 193.34 | 193.94 | 271 | 216 | 0.20 / 0.35 | Installer timing limit |
| [48970988951](https://github.com/mattiafelice-palermo/cellxplorer/actions/runs/48970988951) | 179.78 | 180.18 | 245 | 194 | 0.26 / 0.40 | Passed |
| [48971414234](https://github.com/mattiafelice-palermo/cellxplorer/actions/runs/48971414234) | 191.09 | 191.69 | 262 | 192 | 0.16 / 0.40 | Passed |
| [48971828201](https://github.com/mattiafelice-palermo/cellxplorer/actions/runs/48971828201) | 187.53 | 187.97 | 263 | 173 | 0.33 / 0.47 | Pattern-search startup |
| [48972447554](https://github.com/mattiafelice-palermo/cellxplorer/actions/runs/48972447554) | 200.38 | 200.97 | 273 | 197 | 0.23 / 0.38 | Pattern-search startup |
| **Median** | **191.09** | **191.69** | **263** | **194** | **0.23 / 0.40** | |

The test median exceeded the 120 s target by 71.09 s. The job median
exceeded the 240 s target by 23 s. For comparison, the [single 134.3
job](https://github.com/mattiafelice-palermo/cellxplorer/actions/runs/48952534785)
took 141.76 s in tests and 202 s overall. The [original five jobs](#github-preflight-push-to-main-4-workers)
had a median of 11.7 minutes overall.

In the first job all 377 files and modules passed. The real PowerShell
installer check `test_native_execution_strips_credentials_without_exposing_values`
took 1,144 ms against a budget of 100 ms. CI rejected the run above the
1,000 ms severe limit. The limit and assertion remain in force.

In jobs four and five, `test_runaway_pattern_is_killed_in_a_real_child`
reported a startup error after the parent waited 30 seconds for the
real child’s ready signal. The test expects the pattern deadline error. The same
failure occurred on earlier revisions. The [application issue](../../future-improvements.md#investigate-missing-readiness-signals-in-pattern-search--2026-12-12-w50)
remains open by owner decision. Both deadlines, both messages and the
real test are unchanged. The cause remains unconfirmed.

Timing goals and reliable Windows CI remain open. The branch awaits
independent review and owner approval before any merge.

### Machine lock under contention

One local `--full` command started first. Five more launched together
two seconds later. Each requested the default 12 workers. The table
uses completion order. Active time comes from each preflight’s internal
timer. Elapsed time starts at process launch and includes lock waits.

| Order | Lock | Tests s | Active s | Elapsed s | Result |
|---:|---|---:|---:|---:|---|
| 1 | Initial owner | 143.44 | 146.09 | 146.240 | Passed |
| 2 | Waited and acquired | 160.88 | 163.47 | 307.768 | Passed |
| 3 | Waited and acquired | 180.79 | 184.68 | 492.848 | Passed |
| 4 | Waited and acquired | 156.38 | 160.19 | 653.225 | Passed |
| 5 | Waited and acquired | 173.48 | 177.22 | 830.359 | Passed |
| 6 | Waited and acquired | 189.72 | 192.26 | 1022.921 | Failed |

All five waiting processes logged a wait and a subsequent start after
lock release. The six runs produced six distinct reports. They contained
the same test IDs as the benchmark. The first five passed all four stages.
In the sixth run the backend passed with the same two skips. In the
frontend, 1,482 passed and three toolbar checks failed. The lock serialized
the work. The series missed the zero-failure requirement.

The laptop switched to battery during the third active run. Power sampling
includes time waiting in the queue. Energy saver stayed off. These six
runs are excluded from the five-run benchmark.

### Test isolation after the load check

The last batch that failed included `plotNavigation.test.ts` before
`plotToolbar.test.ts`. Running those two files together reproduced the
three failures in 32 tests. The wheel helper left `globalThis.window`
pointing to the Node global object. The next file’s zoom latch called
`addEventListener` on that object. The failure depends on which files
share a Node process and reproduced without the other preflights.

Revision `8b9f84d2` detaches the simulated graph and restores the original
`window` and `Element` properties even on failure. The first wheel test
checks both descriptors after the helper returns. All 32 tests passed
together, and replaying the exact 24-file batch passed all 199 checks.
There were no changes to application code, file assignment or test limits.
The five-run benchmark, six-process load check and Windows CI series above
precede this test-only correction.

The subsequent `python scripts/preflight.py --full` on `8b9f84d2` passed
all four stages in 190.330 s on battery with energy saver off. The test
stage took 185.64 s. The 12 workers averaged 0.71 s of final idle time,
with a maximum of 1.18 s. There were 1,222 budget warnings. All 3,743
backend passes, the two existing Windows link skips and 1,485 frontend
passes matched the benchmark by ID and outcome. This single run verifies
the correction locally. The six-launch check and Windows CI were not
repeated after the correction.

## 134.5 local merge verification

On 2026-12-12, [child 134.5](../134.5-local-merge-checks.md) added the
[local test cost check and Git guard](../../local-merge-checks.md) on `codex/134-preflight`.
This is implementation evidence. Independent review, owner approval and activation in the
shared clone remain pending. The owner explicitly deferred activation to avoid affecting 135.

- `python -m unittest tests.test_merge_gate` passed 15 tests, including threshold boundaries,
  repeatability with identical evidence, startup accounting, selection, missing or inconsistent
  samples, named limits and single-use authorization.
- `python scripts/verify_merge_gate.py` passed 16 real disposable Git scenarios in 69.941 s.
  A direct fast-forward after a successful advisory check and a direct merge commit were
  refused. The checks verified unchanged main and the reason, recovery command and guide
  reference before Git's fatal error. A matching assertion failure produced *test falliti*.
  A checked fast-forward and a divergent two-parent merge landed their exact tested commits.
  A competing checked update to main invalidated the pending measurement.
- The same run exercised shared fixture failure, a Node case, missing results, a hung worker,
  slow new and modified methods, cumulative spending across two children, candidate policy
  relaxation, a tampered and then valid signed exception, preserved local edits and existing
  hook or alias conflicts. The signing key was disposable.
- Comparing `tests.test_preflight_lock` between main `aaf4985b` and `4076c02f` in real local
  clones produced five passing cases and a 9.526 ms addition. The advisory decision was
  **blocked** because those revisions also differ by 18 increased test limits and one increased
  module limit. These predate 134.5. Review those differences before activation. No policy
  approvals were manufactured and no full historical merge was attempted.
- `python scripts/preflight.py --full` passed all four stages in **105.20 s**. The test stage
  took 98.56 s on 12 workers across 378 files. There were 3,744 backend and 1,485 frontend
  passes. The five private-data and two Windows link skips remained, with 536 local timing
  warnings. No application changes, CI policy changes or remote CI runs were part of 134.5.

## 134.5 preflight priority

The owner merged 134 at `6ef418dd` and enabled the shared hook. On 2026-12-13 the Spec 135
advisory comparison held the normal preflight lock for its whole benchmark. A separate
`preflight.py --full` process had to wait. After the owner authorized stopping that comparison,
the waiting six-worker preflight ran in 154.11 s and passed. The owner paused the separate
checked merge to allow a verified upgrade. No approval was issued by either interrupted run.

The completed warm-up pair compared `77eb31b4` (199.933 s, 80 files, 1,599 tests) with
`6ef418dd` (185.991 s, 73 files, 1,560 tests). Six such pairs would take about 38.6 minutes
before preparation. The selector propagated a two-assertion change through tests that
imported unchanged data builders. It also matched method name prefixes and production
TypeScript imports. Replaying selection on those same trees now selects 29 candidate files
(430 tests) and 22 base files (391 tests). This is an inventory comparison, not a new
end-to-end timing. All 27 edited test files remain included.

The checker now serializes only with other cost checks. During the priority acceptance test
the normal preflight lock was acquired without waiting. The checker interrupted its private
worker, resumed after lock release, and completed a new warm-up and all five measured samples.
The installed-copy upgrade test retained the hook, alias and history, refused an unrecognized
edit and continued to block a direct fast-forward. All 19 policy tests and 18 real Git
scenarios passed. The existing preflight, bare suite, scientific assertions, timing limits
and signing requirements are unchanged.

The fresh `python scripts/preflight.py --full` on the 134 follow-up passed all four stages
in 117.79 s. The test stage took 96.21 s on 12 workers across 378 files. There were 3,748
backend passes, 1,485 frontend passes, seven existing skips and 504 local budget warnings.
This run used the separate 134 checkout. It is not a timing for the 135 branch or the
complete repeated merge benchmark.

### 134.5 individual test timing

The December 13 follow-up filters before executing test bodies. Each selected Python
method or Node case runs once for warm-up and five times for measurement. Only cases
that existed on the starting revision have baseline samples. The exact candidate still
needs a complete correctness preflight with the scientific checks. A successful explicit
full run at the clean feature tip can supply it. The complete report also supplies the
affected module totals. The local ledger, limits and owner signature requirements remain.

The 92 focused checks covered the two inventories, setup-only imports, full-run evidence
and module limits. All 21 disposable Git scenarios passed. Execution counters in the
Python and Node scenarios proved that an unchanged neighbor ran only once, an edited
case ran six times on the base and seven times on the candidate including full preflight,
and a new Python case ran seven times on the candidate alone. An unchanged failure
blocked a merge with no test edits. Upgrading the original manifest preserved the hook,
alias and ledger. No application or scientific calculation code changed.

The first full run passed in 169.85 s, but the cost check independently blocked a
198.642 ms median for the new receipt test. Its general preflight fixture constructed
an entire mock checkout for each case. The focused test now uses a single module
and controlled input hashes with real report publication and invalidation on disk.
The existing tests for the full input inventory and scientific evidence remain intact.

### 134.6 calibrated timing and owner review

The owner requested a three-case calibration and focused verification, with no additional
full suite run for this change. The existing five parallel reports supplied the full-run
reference medians. Two warmed five-observation sets at 100% maximum CPU with the lid
open supplied the serial medians. The brief switch to the existing custom plan ended
with Balanced restored after 3.76 seconds. Opening the lid subsequently allowed the
100% measurements on Balanced. No checker code changes power settings.

An illustrative replay of the saved 136 measurements at `7a81e17f` charged 279.763 reference
ms using restricted-profile observations, compared with the recorded 549.736 wall ms.
This replay used separately measured references. It cannot certify that proposal or
predict performance under a different load.

All 32 focused policy checks passed. Nine disposable Git scenarios passed, including
the stop after two attempts, signed retry, one-use override, mandatory correctness,
upgrade, concurrent main update, timeout, cumulative charge and direct fast-forward
rejection. The interactive desktop confirmation was not exercised on the owner's desktop.
The guard still requires one successful full preflight before moving main.

### 134.6 module warnings

The owner removed module duration as a blocking criterion. Both selected and full module
measurements stay visible. A module threshold crossing cannot trigger a timing retry,
and a module at fifteen times its threshold returned a successful CI timing status.
The individual test multiplier and cumulative cost rules are unchanged.

The 84 focused tests and five disposable Git scenarios passed. Replaying the four module
totals from the earlier Spec 136 rejection produced four warnings with no timing rejection.
The disposable merge with a 1 ms module threshold completed without a retry or override.
No additional full application suite was run for this policy change.
