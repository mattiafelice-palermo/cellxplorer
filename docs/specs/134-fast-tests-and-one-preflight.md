# 134 — Fast tests and one preflight

**Status:** Children 134.1–134.5 landed at `6ef418dd`. The local guard is active in the owner's clone.
Parent open for timing targets, reliable Windows CI, independent review and owner approval.
**Review document:** [134-fast-tests-and-one-preflight-review.md](reviews/134-fast-tests-and-one-preflight-review.md).
**Branch:** `codex/134-preflight`, continuing `feature/fast-tests` at f043d1ee including its CI fix.
**Version on completion:** the next alpha after the branch point (do not tag or publish).
**Requested by:** the owner, 2026-12-11: "The pre-flight and testing in the latest releases has
become huge time consumer. I'd like their time to be reduced by 90%." Also: "in general all
tests should run in ms each, unless really justified".

Read `AGENTS.md`, `docs/agent-knowledge/README.md` and
`docs/agent-knowledge/scientific-regression-testing.md` first. This spec changes how the suite
runs and how tests are built. It does not change what the application does. No production code
changes are expected except small seams that let tests inject a clock, a cache or a file system,
and each seam must leave production behaviour identical.

## Calibrated merge costs, 2026-12-13

[134.6 — Calibrated merge costs and owner review](134.6-calibrated-merge-costs.md)
adds reference measurements, bounded retries for uncertainty and owner control after two
failed attempts. Only timing and confidence findings can be waived.

## Local merge follow-up, 2026-12-12

[134.5 — Local merge checks and test costs](134.5-local-merge-checks.md)
adds a local admission check for test changes. The owner approved the
separate pattern-search handoff fix and four measured process budgets
after 134.4. The full preflight and CI failure rules remain in force.

## Full-suite follow-up, 2026-12-12

The owner requested [134.4 — Run the complete preflight in 30 seconds](134.4-fresh-preflight.md)
as a single child covering repeated calculations, fixture size, integration
setup, process overhead and qualification. Target 30 s for `--full` with
every test executed afresh. Keep the routine command's policy below.

The [five full benchmark runs on `690ad664`](reviews/134-fast-tests-and-one-preflight-review.md#1344-implementation-evidence)
passed at a median of 128.712 s. The first 75 s milestone remains open.
A single routine run took 41.029 s. The earlier routine result below is
specific to 134.3.

## Owner amendment, 2026-12-12

The 30 s target now applies to routine local preflight with verified reuse of
unchanged checks. Review and CI run all tests fresh. This supersedes the earlier
prohibition on local test-result reuse for routine verification only. Keep the
golden calculations and approval comparisons live. Check the original private
inputs before reusing the larger matrix. See the [134.3 follow-up](134.3-qualify-full-preflight.md#routine-preflight).
Five routine runs took [18.23 s median](reviews/134-fast-tests-and-one-preflight-review.md#verified-routine-preflight)
after the installer timing follow-up. The fresh local full run took 114.24 s.

## Owner amendment, 2026-12-11

The original parts below provide context for these checkpoints.
- [134.1 — Reliable preflight timings and scheduling](134.1-preflight-timings-and-scheduling.md) — implemented, awaiting review.
- [134.2 — Thirty-cycle scientific references and reusable test assets](134.2-thirty-cycle-references.md) — implemented, review at parent completion.
- [134.3 — Reduce repeated work and qualify the full preflight](134.3-qualify-full-preflight.md) — implemented. The [five-run local median](reviews/134-fast-tests-and-one-preflight-review.md#quiet-local-qualification) was 173.87 s against 30 s.
- [134.4 — Run the complete preflight in 30 seconds](134.4-fresh-preflight.md) — implemented. All tests run fresh with `--full`. Timing and Windows CI issues remain open.

Implement in order on one branch. Keep each pushed checkpoint separate. No merge
between children. The owner selected 30 cycles per Cell for routine scientific
references, superseding the full-span requirement for those inputs. Keep original
source files intact, preserve scientific behaviors and retain all available private
cases under decision 15. Verify any change in scope against full originals.
The 30 s target applies to the complete local preflight with valid reusable test
assets. Report cold time separately. Do not cache test outcomes.

## Why: measurements (2026-12-11, `main` at `c7d191dc`)

The whole suite is 192 backend modules (3,632 tests) and 179 frontend test files (about 1,500
checks), plus the TypeScript check and the Vite bundle.

| Where | Today |
|---|---|
| Local full preflight, quiet machine, 16 workers | about 240 s |
| Local full preflight, two or three suites at once | 10–18 min, with load-induced failures |
| GitHub preflight (4 workers) | 11–13 min per push to `main`, about 720 s of it in tests |
| Total test CPU per run | about 2,800 s on GitHub, about 2,350 s of backend module time locally |
| Runs per spec | typically 3–5 full preflights (Spec 133: four), plus re-runs after load flakes |
| Runs per release | a local `--no-cache` preflight, then GitHub runs it again for every push to `main` |

Per-test profile (local, 12 workers, `python -m unittest --durations 0` per module):

| Duration per test | Tests | Total |
|---|---:|---:|
| under 10 ms | 929 | 2 s |
| 10–100 ms | 1,175 | 55 s |
| 0.1–0.5 s | 1,066 | 227 s |
| 0.5–2 s | 325 | 321 s |
| 2–10 s | 125 | 536 s |
| over 10 s | 12 | 225 s |
| process start, imports, class/module set-up | n/a | 989 s (42% of all module time) |

What makes it slow:

1. **One Python process per module.** Each of the 192 modules starts Python and imports the app
   (about 1.9 s quiet, 3–5 s under load: FastAPI alone is 0.4 s, `app.db` 0.3 s). With set-up
   this is 42% of all module time.
2. **Rebuilding the world before every test.** Import tests parse real Neware files (0.5–2 MB,
   20,000–79,000 rows each) and build their Parquet caches in `setUp`. `test_mcp_sources_review6`
   takes 82 s on GitHub for 4 tests. Library tests build a fresh migrated database with thousands
   of rows per test. The 0.1–0.5 s band (1,066 tests) is mostly creating a database per test.
3. **Real waits and real processes.** Real header-reader timeouts, process spawns, Windows change
   notifications, bridge subprocesses and sleeps. These are also the tests that fail under load.
4. **Benchmarks and measurements inside the unit suite.** Tests that time a run, or exercise
   benchmark and profiling scripts on real folders (`test_benchmark_network_reads` 43 s,
   `test_profile_analysis_families` 33 s, `test_import_search_parity` 38 s for one test).
5. **Review-round modules.** 16 `*_review*` modules (155 tests, 197 s) repeat the full end-to-end
   set-up of the module they extend, for a few regression checks each.
6. **Running it too often, and at the same time.** Full preflight after every small fix, several
   sessions at once on one machine, then re-runs because the overload broke timing tests.

GitHub's four slowest modules: `test_library_database` 339 s, `test_mcp_sources_e2e` 269 s,
`test_mcp_bridge_protocol` 187 s, `test_network_import` 163 s. The same modules take 34 s, 52 s,
46 s and 68 s locally; GitHub's runner is up to ten times slower on file-heavy work.

## Targets

| Measure | Today | Target |
|---|---|---|
| Local full preflight, quiet, 16 workers | about 240 s | **≤ 30 s** |
| GitHub preflight job | 11–13 min | **≤ 2 min** of tests (≤ 4 min job) |
| Each test | see above | **≤ 100 ms**, median ≤ 20 ms, unless on the justified list |
| Each module | up to 105 s | ≤ 2 s, unless it holds a justified test |
| Full preflights per spec | 3–5 | 1 per finished child, plus re-runs only for real failures |
| GitHub suite runs per release | 2 or more | **1** |
| Load-induced failures | regular | none in 5 runs with two suites at once |
| Behaviour covered | today's | the same: no removed behaviour without a recorded covering test |

All timings are measured on a quiet machine (no other test run, build or session work), five
runs, reporting the median.

## Owner decisions (2026-12-11)

1. **Do the strategies proposed on 2026-12-11:**
   - run less, at the right time;
   - one preflight at a time on the machine;
   - shared, built-once fixtures;
   - measurement tests out of preflight;
   - no local `--no-cache` preflight before a release.
2. **Cut tests that are useless:** duplicates, tests of throwaway diagnostic scripts, and
   measurements that belong in benchmarks.
3. **Fake pauses instead of real ones:** an injectable clock instead of real sleeps and timeouts.
4. **Small synthetic files instead of real files** wherever the test is not about real-data
   science. Synthetic files can be tiny.
5. **Inject the cache for synthetic sources** instead of rebuilding it in every test.
6. **The four slowest modules down to milliseconds per test.**
7. **One GitHub run per release instead of two.**
8. **Every test runs in milliseconds unless it is really justified.** Each exception is listed
   with its reason.
15. **The private-corpus reference test stays in full preflight** (owner answer, 2026-12-11:
    "Keep, use asset cache"). `tests/test_time_capacity_reference.py` keeps its real files from
    `.local-regression/` and all its assertions; it gets fast through the decision-9 test-asset
    cache, not by leaving preflight. Where `.local-regression/` is absent (a worktree, GitHub), it
    skips as before.

## Spec decisions

These are the implementer's working rules; the owner may amend them.

9. **Scientific guard stays real.** The golden corpus (`tests/fixtures/golden_analysis`) and the
   few parser tests that prove a real format keep their real files. They get fast another way:
   their parsed results and caches are kept in a persistent test-asset cache, keyed by fixture
   checksum, parser identity (`reader_identity.py`) and `CALC_VERSION`. A run reuses it in
   milliseconds; any parser or calculation change rebuilds it, so the slow path runs exactly when
   it should. Locally the cache lives under the test data root; on GitHub it uses `actions/cache`
   with the same key.
10. **Coverage must not drop.** Line coverage of `backend/app` is measured with `coverage.py`
    before and after (dev-only dependency). No file may lose covered lines except lines removed
    from the product. Deleted tests are listed in the review document, each with the test that
    covers its behaviour or the reason the behaviour no longer needs a test.
11. **Never cut these:** tests that guard scientific results, data safety and migrations,
    privacy and security (AI access scope, window token, hidden names), and the
    release/updater safety gates. They may be made faster, merged or moved, but they keep their
    assertions.
12. **Timing assertions leave the unit suite.** A test may not assert that something is "faster
    than" a wall-clock limit. Such checks move to the benchmark scripts under `scripts/`, which
    report numbers instead of failing under load. A timeout that is part of product behaviour is
    tested with the fake clock.
13. **Isolation is the test's job, not the runner's.** A module must not depend on process-wide
    state left by another module (environment, module globals, `CELLXPLORER_DATA` bound at
    import, singletons). Modules that truly need a fresh process (for example, those testing
    import-time configuration) declare `ISOLATED_PROCESS = True` and the runner gives them one.
14. **The justified list is short and explicit.** `tests/test_time_budget.json` lists each test
    allowed over 100 ms, with its reason and its limit. Expected entries: one real-process smoke
    per mechanism (bridge, spawned header reader, Windows change notification, backend
    lifespan), the real installer signature check, and the first build of the test-asset cache.
    Everything else meets the budget.

## Part A — Measure and enforce

1. Add per-test durations to `scripts/run_backend_tests.py` (and to the frontend runner where Node
   reports them):
   - a JSON report under the test data root with module wall time, set-up time and per-test time;
   - the slowest-test list printed at the end, as now for modules.
2. Add `tests/test_time_budget.json` (decision 14). After a run, the runner prints every test over
   its budget.
   - Locally this is a warning only.
   - On GitHub a test over 10× its budget fails the job, so new slow tests are noticed without
     load-induced flakes.
3. Add a "before" snapshot of today's profile and coverage to the review document. Every later
   Part reports its own before/after numbers against that snapshot.

## Part B — One process per worker

1. The runner keeps one long-lived Python worker per job slot. Each worker imports the app once
   and runs many modules in turn. Modules with `ISOLATED_PROCESS = True` still get their own
   process.
2. Every module gets a fresh data root and its own temporary folders, as today. The worker resets
   the documented process-wide state between modules:
   - environment;
   - `CELLXPLORER_DATA`-derived paths;
   - registered singletons such as `mcp_calls.reset_for_tests`.
3. A failure is reported as it is. The runner must not hide interaction failures by re-running a
   module alone. Leaks it uncovers are fixed in the tests (decision 13).
4. Measure: process start and import overhead goes from about 989 s of module time to under 60 s.

## Part C — Built-once fixtures

1. **Template database.** The migrated schema is created once per run and saved as a file. A test
   that needs an empty library copies that file (milliseconds) instead of running `create_all` or
   the migration chain. Migration tests keep running the real chain.
2. **Shared prepared libraries.** Modules that import the same Cells in `setUp`, such as the
   `test_mcp_sources_*` family, prepare that state once per module in `setUpClass`. Each test then
   gets a copy of the prepared data folder.
3. **Injected caches for synthetic sources** (decision 5). A synthetic source's raw and per-cycle
   Parquet caches are written directly with the production cache writer's layout and keys. No
   parse or rebuild runs in the test.
   - A single parity test proves an injected cache equals what the production build makes for the
     same synthetic file.
4. **Test-asset cache for real files** (decision 9).

## Part D — Small synthetic sources

1. Add a synthetic Neware `.ndax` writer to the test support code: a few dozen rows and two or
   three cycles, with charge, discharge and rest steps. Extend the existing zip-member writer in
   `tests/test_range_reads.py`.
   - A parity test proves the production parser reads it, and that its cycles and summaries match
     the values the writer intended.
   - BioLogic (`tests/biologic_mpr_fixture.py`), Maccor and structured Excel already have
     synthetic writers; reuse them.
2. Move every test that uses a real golden file only as "some valid source" onto synthetic files.
   That covers imports, attach, merge, MCP sources, network import, incremental cache mechanics,
   Check and update, and range reads.
   - Real files stay only in the golden corpus tests and the real-format parser tests (decision 9).
3. Tests about incremental growth or byte-identical rebuilds use a synthetic source that grows by
   a few rows, not the golden sources (`test_incremental_cache` takes 30 s per golden test
   today).
   - One golden byte-identity check stays, on the test-asset cache.

## Part E — Fake time and fewer real processes

1. Add an injectable clock and sleep where product code waits or times out. Follow the existing
   `Clock`/`Sleep` pattern in `scripts/resolve_preflight_reuse.py`. Cover:
   - header-reader deadlines;
   - regex worker limits;
   - import-search scheduling and recovery intervals;
   - AI approval and call deadlines;
   - bridge waits;
   - cache warmup idle delays.
   Production passes the real clock, so behaviour is identical.
2. Tests use the fake clock. No test sleeps longer than 10 ms in real time.
3. Real processes, real Windows change notifications and real sockets each keep one smoke test,
   with tiny limits (≤ 50 ms where a limit is involved), listed in the time budget. All other
   behaviour is tested in-process. The bridge uses an in-process transport, and header readers use
   a fake reader.

## Part F — Prune and consolidate

1. Fold the 16 `*_review*` modules into the module they extend, using its shared fixtures. Drop
   checks that duplicate an existing assertion (decision 10 records each one).
2. Tests of diagnostic and benchmark scripts (`test_benchmark_network_reads`,
   `test_profile_analysis_families`, `test_profile_test_suite`, `test_benchmark_test_runners`,
   `test_time_capacity_ablation`, `test_sample_running_backend`, …) shrink to what protects the
   owner. That means argument handling, read-only behaviour, privacy of the output (no paths or
   names) and disposable-folder cleanup, on fakes or tiny folders.
3. Timing assertions move to benchmarks (decision 12).
4. Anything else found useless during Parts C–E is cut only under decisions 10 and 11.

## Part G — The four slowest modules

1. **`test_library_database`.** Query-plan tests need SQLite's statistics, not thousands of rows.
   Write `sqlite_stat1` rows directly into the template database, so the plans are the ones a large
   library gets. Parity tests of the merged query use small seeded libraries (tens of Cells).
2. **`test_mcp_sources_e2e`.** Synthetic sources, injected caches and one prepared library per
   module (Parts C–D).
3. **`test_mcp_bridge_protocol`.** In-process transport and fake clock (Part E). One real bridge
   smoke remains.
4. **`test_network_import`.** Synthetic files, a fake network-path seam (the existing
   `network_paths` seam) and the fake clock.

Target: each test in these modules runs in milliseconds, and each module in about a second, apart
from the listed smoke tests. The same treatment then applies to every module over 2 s in the
Part A report.

## Part H — Running it less, and never twice at once

1. **One preflight at a time.** `scripts/preflight.py` (and a bare `run_backend_tests.py`) take a
   machine-wide lock. A second run waits and says so ("Another preflight is running in …; waiting")
   instead of competing.
2. **Agent rules in `AGENTS.md`:**
   - While working, run the modules you changed and the modules that test the code you changed.
   - Run full preflight once when a spec child is finished, and again only after a real failure or
     a later code change.
   - Review fixes get targeted runs and one final full preflight.
   - No local `--no-cache` preflight before a release (Part I).
3. **Quick mode.**
   - If Parts A–G bring the full run under 30 s, there is no separate quick mode: the full run is
     the quick check.
   - Otherwise, add `preflight.py --quick`, which runs the TypeScript check plus the modules mapped
     to the changed files. The map is built from a coverage run, and a change to a core file
     (models, migrations, config, database, the runner) runs everything.

## Part I — One GitHub run per release

1. **Superseded runs cancel.** `preflight.yml` uses a concurrency group on `main`, so a newer push
   cancels an older run still in progress. The release only needs the tagged commit.
2. **Docs-only pushes skip the suite.** A push to `main` whose changes since the last green
   preflight are only documentation (`docs/**`, `*.md` except where a test reads them, and the
   changelog) records a quick pass, without running the suite.
3. **Release reuse accepts a docs-only distance.** `scripts/resolve_preflight_reuse.py` accepts the
   newest green preflight on an ancestor of the tag when everything between it and the tag is
   docs-only under the same rule. The release changelog commit then no longer triggers a second
   full run. Add tests for the rule in `tests/test_release_workflow.py` and the resolver tests.
4. **The release checklist** in `AGENTS.md` and `change-playbooks.md` drops the local
   `--no-cache` preflight. Push the release commit on `main` and its annotated tag atomically
   with `scripts/push_release.py`. Independent builds can run alongside GitHub preflight.
   The release must resolve the Windows result or pass the existing fallback before staging.
   A failed Windows job still blocks publication.

## Verification

1. Before/after tables in the review document, on a quiet machine, five runs each:
   - local full preflight;
   - GitHub preflight job;
   - per-test distribution;
   - the ten slowest modules and tests;
   - total test CPU.
2. Coverage of `backend/app` before and after, per file, under decision 10.
3. **Load test:** five full preflights while another full test run is going. Expected: zero
   failures, with the second one waiting on the lock.
4. **Golden corpus:** `python -m unittest tests.test_golden_analysis` passes cold (empty
   test-asset cache) and warm. A deliberately changed parser identity forces the rebuild.
5. Full preflight passes, the frontend build and type check pass, and `node --test` passes.
6. Independent review (Opus 5.5, extra-high effort) in
   `docs/specs/reviews/134-fast-tests-and-one-preflight-review.md`. Triage follows the usual
   rules.

## Out of scope

- Changing what the application computes or shows.
- The frontend type check and Vite bundle times (24 s and 11 s on GitHub), beyond running them in
  parallel as today.
- Packaging and installer builds.

## Constraints

- Never open, write or migrate the owner's real data under `%USERPROFILE%\.cellxplorer*`. Tests
  use a disposable `CELLXPLORER_DATA`.
- No share paths, folder or file names, or researcher names in fixtures or reports.
- Don't weaken assertions to make a test pass. Removal follows decisions 10 and 11 only.
- Don't merge to `main` without the owner's approval.
