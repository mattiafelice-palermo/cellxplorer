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
  reason; nothing is over ten times its limit, so GitHub's enforcement passes.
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
  `test_analysis_cache`); no test removed.
- **H.** Machine-wide lock: one full suite at a time.
- **I.** Superseded GitHub runs cancel; documentation-only pushes skip the suite; release reuse
  accepts a documentation-only distance.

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
