# Fast tests

How the test suite is kept fast (Spec 134), and the facts that are easy to get wrong when adding
or changing a test.

## Test cost before merge

[Local merge checks](../local-merge-checks.md) use the same runner on both revisions. Pass an
explicit checkout root to the installed timing worker so both revisions supply their own
tests, state reset and application. The checker alternates the candidate and
base in one-worker runs. It scores the median of five measurements after a separate warm-up.
Use `python scripts/check_test_cost.py --base main --test tests.test_example` after committing
the change to the feature branch. The JSON report separates case time, shared setup, module
time and group wall time. Adding the whole module cost to the test costs would double count.
The timing manifest is private to the cost subprocess. Filter at unittest discovery and Node
test execution, then compare actual IDs to that manifest. A baseline with only additions
imports the existing file without running unrelated tests. Only the complete preflight
provides a whole-module measurement. Use the clean committed branch tip for that run so the
guard can match its record to the exact pair of commits. Routine reuse cannot certify a merge.

Spec 134.6 uses three reference cases. The serial comparison measures those cases on starting
main and uses the same factors on both sides. The parallel full report has a separate baseline.
Never infer the speed correction from processor utilization or a power-plan percentage.
Keep the raw evidence and treat uncertainty as a distinct result. On two failed attempts
the owner must decide. A timing override cannot substitute for full scientific evidence.

Never hold the normal preflight lock during a merge benchmark. The checker uses its own
lock and yields the current private worker to a normal full run. A stale owner record can
survive process termination, so check the OS lock before waiting. A bare production module
name in TypeScript or a Python method name starting with another test module's name cannot
establish a dependency. Follow actual test references and keep the conservative fallback for
uncertain shared fixtures. After a checker change use the verified `--upgrade` command to update
the installed copy. Calling an older branch's advisory script still runs that branch's code.

The installed Git hook, alias and measurement code live in the common Git directory so they
survive branch switches. A passing report grants no permission to update a branch. Only a
single-use verification bound to the exact old and new main commits can do that. On refusal,
inspect `git status` first because Git may have changed the index and working files already.

## How the runner runs tests

- `scripts/run_backend_tests.py` runs backend modules in long-lived workers
  (`scripts/test_worker.py --serve`) that import the app once. Between modules a worker restores
  the environment, points the app at the next module's data folder and clears registered
  singletons (`scripts/test_worker_state.py`). A module that truly needs a fresh interpreter
  declares `ISOLATED_PROCESS = True` with a comment saying why. `--isolation process` restores the
  old one-process-per-module behaviour for diagnosis.
- A process-wide registry with a `clear()` function can expose it as `reset_for_tests = clear`.
  The worker discovers that name on the owning module. For example, a remembered source
  rejection causes an extra identity check on later staged successes, even for unrelated
  files. Resetting `source_readability` between modules keeps network I/O counts reproducible.
- The runner empties a module's data folder before each run. Six golden/MCP modules set
  `CELLXPLORER_DATA` to their own folder before importing the app; in a worker the app is already
  imported, so they use the runner's folder, and leftovers from an earlier run used to change which
  code paths they reached (coverage that came and went between runs).
- Golden fixtures bind `config`, `cache`, `analysis_cache` and `scanner` together
  on entry and restoration. The question set can first import `analysis_cache`
  inside a temporary root. Without restoration the thumbnail index stays there
  even after the worker changes modules. Other services such as `cache_maintenance`
  may retain the prior module root. Rebase both roots before opening the next
  database. Equal-length names can hide leaks. Compare the paths themselves.
- Process-wide registries and memos in the app (remembered source rejections, header and plan
  memos, background-job and build-failure registries) are emptied between modules
  (`FRESH_PROCESS_STATE` and `reset_for_tests` in `scripts/test_worker_state.py`). One remembered
  rejection left by an earlier module made every later parse stat its source once more, which failed
  file-access counts on GitHub only. The worker also reports any module-level app collection a
  module leaves a different size (`app state left changed`); clear it there or list it in
  `APP_COLLECTIONS_THAT_GROW` if it only memoizes constant work. To replay a GitHub worker's
  order, use the four slots and the cold scheduling rules below. A clean checkout
  has no duration history.
- After each module the worker reports threads and child processes the module left running
  (`WARN … left behind` in the runner output; idle `ThreadPoolExecutor` workers are app-owned and
  not reported). A worker whose reset fails retires, and its slot starts a fresh one. A module that
  runs no tests fails, as `python -m unittest` does.
- The report (`--report`) names, for each module, its worker slot and the modules that worker ran
  before it (`worker.after`). Use that list to reproduce a failure that only appears in a worker.
  A quick way to replay a sequence is to feed module names to one `test_worker.py --serve`
  process.
- Frontend test files run in shards with
  `--experimental-test-isolation=none` (Node 22, which GitHub runs, rejects the newer
  `--test-isolation` spelling); `scripts/node_test_reporter.mjs` keeps results per file. A file that
  must run alone starts with `// test-isolation: process`.
  Restore browser globals in `finally`, deleting properties that were absent.
  A leaked `window` in the wheel tests made the toolbar's zoom latch try to
  register DOM listeners on Node's global object. Replay the order with
  `node --test --experimental-test-isolation=none frontend/tests/plotNavigation.test.ts frontend/tests/plotToolbar.test.ts`.
  The runner aims for at least twelve files per shared process and normally
  launches at most one batch per slot. Small parallel pools can take up to two
  batches per slot to limit long waits for a single Node process. At 179 shared
  files, four slots get eight batches and twelve slots get twelve.
- Both routine and full preflight submit every Node file. The reporter omits
  suite containers, so a file using only nested `describe` blocks can have
  zero depth-zero tests. Keep all leaf outcomes in the report.
- A persistent test interpreter collects garbage once and freezes its
  preloaded graph before the first test. Every reset still collects cycles
  created by the tests. Keep this optimization inside `--serve` so standalone
  tests, diagnostics and the desktop app keep their own collector policy.
- `frontend/tests/support/testBundle.ts` bundles app modules with Rolldown once and caches the
  bundle by input hash under `node_modules/.cache/cellxplorer-tests/`. Mantine, Tabler icons and
  dnd-kit are bundled (importing `@mantine/core` in Node costs seconds); React stays external.
- `tests/test_time_budget.json` holds the individual limit (100 ms), module warning threshold
  (2 s) and named exceptions. Only individual tests over ten times their limits fail GitHub
  timing enforcement. Module totals remain useful for scheduling and diagnosis. They cannot
  block a merge or trigger a confidence retry. Preserve the separate shared setup charge.
- `preflight.py --quick` runs the type check and the modules `.test-cellxplorer/test-map.json`
  maps to the changed files. Only a passing whole-suite `--coverage` run writes that map (marked
  `"complete": true`); quick mode ignores any other map and runs everything. The map comes from
  per-module coverage contexts (`switch_context` in `scripts/test_worker.py`). Files outside
  `backend/app` are matched by name instead: a test module that names a changed script, document
  or fixture runs, and so does one that names a script that uses the changed script; a frontend
  change also runs the backend modules that read frontend files. Shared test helpers, and any
  file nothing names, run everything. Documentation is skipped by the same rule as
  `scripts/docs_only_changes.py` (Markdown tests read is not documentation). Lines run while the worker imports the app
  belong to no module, so a change that only alters module-level constants can be missed: the
  full preflight per finished child stays the gate.
- One full suite at a time per machine (`scripts/preflight_lock.py`). Two at once doubled each
  other's time and made deadline tests fail.
- Clean Windows CI builds the locked updater verifier alongside dependency
  installation, using the same target directory as the signature test. Keep
  the target paths in sync. Otherwise the first real signature check also
  compiles the Rust dependencies. Count that build in the full job time.

## Routine verification and review (Spec 134)

- Run `python scripts/preflight.py --full` for review, a completed child or
  a merge. `--no-cache` is an alias. CI forces this path. All checks execute,
  including the available scientific matrix, type check and production build.
  Prepared inputs remain available. Neither mode edits approvals.
- The default local command always executes the golden comparisons, approval
  mutations, real MB and continuation checks where available and the UI
  consumers in `scripts/preflight_evidence.py`. A routine hit still runs
  `tests/test_symlink_handling.py` so missing Windows privileges are retried.
  It writes `.test-cellxplorer/routine-report.json`. The full timing report
  and history stay separate. A failed, interrupted or partial run cannot
  certify new inputs. Only the complete local gate can seed or renew evidence.
- The shared fingerprint covers working bytes, including untracked code, test
  helpers, fixtures, relevant docs, installed dependency identities and the
  contents of all three private input directories. No private paths are stored
  in the evidence. Custom corpus or report options bypass reuse. Backend code
  changes invalidate all results. For frontend edits, keep the private Node
  renderer's import closure in `MATRIX_UI` and add new cross-language consumers
  to `ALWAYS`. A change to an individual Python test also runs its dependents.
  Keep dynamically shared fixtures in helpers outside `test_*.py`.
- `.test-cellxplorer/preflight-evidence.json` is local to the checkout.
  The gate checks inputs again at the end and matches the runner's unique
  invocation ID and complete module/file inventory. A routine pass always
  retains the original full baseline. The coverage map and Git change list
  used by `--quick` never authorize reuse.

## Interpreting timings and scheduling (Spec 134.1)

- Full preflight defaults to at most 12 workers. `CELLXPLORER_PREFLIGHT_JOBS`
  selects an explicit count, still capped by the CPU budget. The standalone
  backend runner retains its own 16-worker default cap. Record AC and energy
  saver status when comparing runs on a laptop.
- `.test-cellxplorer/test-report.json` describes the latest run. Each backend report's
  `test_phases` aligns positionally with `tests`, including skips. The method budget
  still includes setup, body, teardown and cleanup. An expensive class fixture can
  dominate a module without appearing in the slowest-method list. Check `fixture_s`.
  The reference matrix always runs Neware. Additional local collections change its cost.
- With a private collection the runner reserves up to a quarter of its slots (at most
  four total) for the matrix until the module returns. The additional slots appear as
  `reserved` on the timeline. They are part of the module's wall time. Count it once.
- Only the last `max(1, jobs // 3)` slots can take modules listed in `CHILD_HEAVY`.
  These slots take eligible work from that list first, then ordinary work in
  duration order. A reference matrix at the head of the queue retains priority.
  This bounds simultaneous process pools and servers. Persistent workers use
  one Arrow compute thread and two I/O
  threads. The launcher limits nested numeric pools before importing scientific code.
  Windows child startup may take longer than a short scan silence watchdog. Wait for
  a committed transfer and control the indexer's clock independently of the real
  cancellation deadline. Test watchdog expiry separately with a stalled child.
- `timeline` uses seconds since the test pool started. Group by slot. Start and close
  events include worker lifecycle overhead. Multi-file Node shards have one actual
  `process_s` each. File durations are test times and omit shared Node startup.
  `idle_tail_s` measures time from each slot's last event to the end of the pool.
  The printed mean and maximum count reserved matrix slots as busy. They say
  nothing about CPU use inside a module that is waiting for its own children.
  Overlapping wall times are not CPU seconds. The preflight total includes temporary
  data cleanup and concurrent build stages.
- A sibling `*.history-*.json` holds up to five samples per file for a given checkout,
  worker count and presence of the optional collections. Successful complete worker
  suites train longest-first ordering by median. A frontend cache hit retains previous
  frontend samples. Targeted, failed, coverage and process-mode runs leave it alone.
  A custom `--report` has independent history. When neither history nor a legacy
  report exists, start the matrix first and use explicit module budget exceptions
  for a rough longest-first order. With the private corpus present, give its
  separate MB release verifier at least the default module estimate to avoid
  launching it among the last short tests. Other unknown files receive a one-second estimate.
  No test selection depends on timings.
- Preflight and test-asset locks work on a zero-length file. Lock byte zero
  directly on Windows. Initializing a sentinel byte before taking the lock
  races with another opener and can fail in `flush()` with access denied.
  The machine lock serializes commands. Each asset still needs a separate
  per-key lock between workers in the same command.
- A slot exception or an incomplete result set fails the pool before publishing a
  new history or coverage map. The last diagnostic report may then be from a prior run.

## Shared fixtures

- `tests/reference_assets.py` is for explicitly opted-in, checksum-verified scientific inputs.
  `.test-cellxplorer/assets` is local and can contain private measurements. Never upload
  it or share it through CI. Entries contain the prepared source cache and integrity
  manifest only. A per-key OS lock protects validation, rebuilding and atomic publication.
  Give each consumer an empty cache folder. A prefix intentionally has the same source
  hash as the original and must never be installed alongside it. The standalone verifier
  uses a separate cache root per case, including the continued Cell.
- Use `GoldenFixtureEnvironment.create(prepared=True)` for consumers of intact prepared
  sources, `routine=True` for the 30-cycle projection checks. Use the default for
  parser, patch, build, approval generation and byte-identity work. When comparing
  cold and warm runs, count source acquisitions, including identical source roles.
  A cold run can reuse one input within the run. All views and assertions execute again.
- The approval command always evaluates seven checkpoints. The mutation test
  takes its own fresh baseline in class setup. Keep each check's expected
  projection explicit in `_checkpoint_cases`. Both capacity and efficiency
  consume `cycles_baseline`. When changing the evaluator, compare all nine
  complete reports and their failure lists against a full recomputation.
- When preflight runs the Time/Capacity matrix, the verifier uses `--routine`
  for the 30-cycle inputs even in a fresh `--full` run. A routine preflight
  can reuse verified matrix results. Stitched rows belong to one source chain.
  Pairing measurements and the most recent row transforms belong to one
  pairing only. Give each consumer a separate copy. If the engine changes
  what it reads, update `_source_inputs` (source hash, cycle, display flag,
  ordered file identities and names) or `_capacity_inputs` (cycle, both
  capacity counters, standby and phases). Status uses the complete series.
  Phase classification reads status and current. Voltage roles depend on source
  hashes, all voltage channels, headers and resolved parser versions. Programmed
  fallback depends on ordered references, cycle rows and attributes, segment
  descriptors and missing sources. Keep these input checks aligned with the
  underlying transforms. Discard all snapshots at the end of each pairing.
  Compare the complete JSON separately for Neware alone and all available
  cases. The full-original HTML verifier runs without these substitutions.

- `tests/db_template.py`: `copy_schema(engine, metadata)` copies a schema built once per process
  with SQLite's backup API (about 5 ms instead of 40 ms for `create_all`). Copy SQLite files that
  use WAL with the backup API too, never with a plain file copy.
- `PopulatedDatabase` snapshots committed rows for a test class. Each call to
  `session(test)` restores a fresh engine and identity map. Re-query rows in that
  session and initialize file-backed jobs, tasks, approvals and mutable caches
  separately. A nested `TestCase.run()` bypasses class fixtures. Use a
  `unittest.TestSuite` for nested MCP tests that need the library and parser setup.
- In MCP calculation tests, cancellation can return before the calculation
  thread publishes its final status and closes its database connection.
  Release and join those threads before removing patches or clearing jobs.
  Snapshot the threads under `mcp_calc_jobs._cond` and join outside that lock.
  `background_jobs.clear_jobs()` restarts IDs at one. A late update can
  otherwise complete a different test's new job with the same ID.
- The ASGI startup test immediately requests shutdown. The asynchronous
  plotting warmup can have started shutting its pool down at the same time.
  Keep the parallel path on capable machines, wait for the test's children
  to exit and assert none remain. An ASGI completion message alone does
  not establish that the worker is ready for its next test module.
  A portable report can contain absolute source paths. Recreate its disposable
  directory at the same path for each test and copy the inputs from a separate
  template before editing them.
- Use `ParsedLibrary` when committed rows depend on the files produced by
  `scanner.ingest_path`. Keep the original sources alive for the class. Give
  every test a private copy of both the database and the parsed cache.
  MCP task tests can seed connector preferences in the class database.
  Publish the connector in each test's own directory with `rotate_on_startup`.
- `tests/cache_assets.py` prepares inputs with the real `cache.build`. The
  runner gives workers a unique `CELLXPLORER_TEST_FIXTURES` directory and
  removes it before the test stage ends. The worker unloads test helpers at
  each module boundary, so module globals cannot share builds across modules.
  `build_synthetic` fingerprints the complete frame, including labels, types
  and attributes. `build_source` checks the original file hash before sharing.
  Both validate the published files under a lock and copy them for each
  consumer. After copying, validate the raw layout in the destination too.
  The index memo uses both file identities. A copy has different identities
  and would make a later metadata-only request open the Parquet footer
  unless another test happened to read it first. Keep tests of the build
  itself on their own explicit build paths.
  Pass the caller's own `cache` module. Tests import the app both as `app.services` and as
  `backend.app.services`, which are separate module objects with separate `CACHE_DIR` values.
  Using the wrong one builds into a folder the test never patched.
- `tests/synthetic_neware.py` writes tiny valid `.ndax` recordings. Use it wherever a test needs
  "some valid source" rather than real data. Keep a golden file only where real data is the
  point (golden analysis, every-golden-source parity checks, one byte-identity chain).
- A tiny `cache.build` still costs about 0.1 s of real scientific work (per-cycle values,
  Time/Capacity derivation, parse, Parquet writes). Share builds across tests rather than
  building per test.

## Child processes in tests

- A spawned child imports the module that defines its target function. Doubles that tests run as
  real child processes live in `tests/header_reader_doubles.py`, which imports only light
  modules. A double defined in a test module makes every child import the whole test module (and
  the app behind it), which took longer than the tests' start deadlines on a busy machine.
  Keep even `unittest.mock` local to the double that needs it. Windows repeats the import
  during each isolation retry. Check dependencies with
  `python -X importtime -c "import tests.header_reader_doubles"`.
- Synchronize native tests with observable events. For example, wait for the
  watcher to report `connected` before killing its parent, or hold the scan
  until the indexer has queued the actual file event. A fixed delay can both
  waste time and release the scan before the watcher has subscribed.
- Keep one real process or real watcher smoke per mechanism. Test the scheduling rules with fake
  children and a fake clock: see `_FakeChild` and `_FakeClock` in
  `tests/test_import_search_filters.py` and the `_monotonic` / `_start_regex_child` seams in
  `backend/app/services/import_search_filters.py`.
- Process pools: share one warmed pool per module where production also reuses its pool
  (`_publish_shared_pool` in `tests/test_analysis_engine.py`).
- For MCP tests of HTTP access, bridge calls or connector lifespan, use
  `tests/mcp_test_server.py`. Only the plotting scheduler sees a two-CPU
  host. The server still runs real startup, access checks and connector
  publication. Keep the actual host and worker pools for app startup and
  parallel plot tests.

## Proven timing traps

- `source_location.RECENT_STAT_SECONDS` (5 s) shares one network stat between callers. A test
  that counts stats can see one more when the machine is slow enough that the window expires.
- The incremental build's cheap first check reads the previous cache's whole first Parquet row
  group (4096 rows). In a smaller file that group runs past the joint, so a change after the
  joint falls back to a full build. Tests of later-joint behaviour need a file larger than one
  row group, as a real recording is.
- The live-search debounce windows are `import_search_live.QUIET_SECONDS` and `BATCH_SECONDS`;
  tests patch them small rather than sleeping.
- Windows scans a newly written file on its first open: a multi-megabyte payload (the portable
  report's bundled Plotly runtime) cost 0.5 s per new copy, and freshly written `.html` files about
  30 ms per open. Decode or write such files once per test and reuse them; reopening an unchanged
  file is cheap.
- `create_all` on a file database commits every table and index on its own (about 0.45 s);
  `copy_schema` writes the same schema in one backup.
