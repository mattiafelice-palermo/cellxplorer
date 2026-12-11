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
