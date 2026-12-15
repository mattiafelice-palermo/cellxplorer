# Spec 138 — Startup Memory, Maintenance Short-Circuit, Bootstrap Status, Frontend Boot Split & Cycle-Energy Compute Speedups

**Status:** Implemented on `feature/perf-batch-138` (approved with amendments A1–A4, owner review 2026-12-15); awaiting review, not merged
**Review document:** [Review 1](reviews/138-startup-memory-cache-frontend-and-analysis-speedups-review.md), [children 138.1–138.5](reviews/138.1-138.5-children-review.md)
**Children** (on this branch, merged together with 138): [138.1 parsing and cache build](138.1-parsing-and-cache-build-compute.md), [138.2 search](138.2-search-discovery-indexing-and-query.md), [138.3 startup and installer](138.3-startup-and-installer-size.md), [138.4 MCP](138.4-mcp-latency.md), [138.5 UI and idle work](138.5-ui-responsiveness-and-idle-work.md)
**Base commit:** `main` @ `91ee47c4` (`0.29.0-alpha.99`)
**Target branch:** `feature/perf-batch-138` (branch from `main`; do **not** merge automatically — push branch for review after preflight passes)
**Scope:** Five targeted, 100% parity-preserving optimizations (**D1–D5**) selected by the owner after full-app profiling.

---

## Hard Rules & Non-Goals

1. **Zero network disk access during development, benchmarks, or tests.** Use only committed fixtures (`data/`, `tests/`) and disposable temporary `CELLXPLORER_DATA` directories cleaned up in `finally`.
2. **Keep `time_capacity_workers` warm pool behavior unchanged.** Do **NOT** remove or make lazy the 6-worker startup warmup in `backend/app/main.py` (`time_capacity_workers.start_time_capacity_worker_pool`). D1 caps OpenBLAS thread/memory reservation per process without altering worker counts or eager startup.
3. **Keep `plotly.js-dist-min` unchanged.** Do **NOT** swap Plotly packages or introduce custom Plotly builds in this spec (Item 5 is explicitly deferred). D4 eliminates eager boot preloading and moves Plotly behind lazy chunks / idle prefetch, while shipping the exact same `plotly.js-dist-min` package.
4. **Full scientific, functional, and security parity.** All existing Spec 126/126.14/128/132/136/137 invariants, Alpha/Beta bootstrap safety checks, offline cache protections, MCP render behavior across all routes, and exact analysis JSON outputs (including `energy_provenance`, `energy_quantity_provenance`, `cycle_duration_h`, `energy_efficiency_pct`, and `missing`) must match `main` byte-for-byte / JSON-identically.

---

## Measured Baseline (`main` @ `91ee47c4`, Local Profiling)

| Area | Measured Baseline on `main` | Target After D1–D5 |
|---|---|---|
| **Process virtual commit (NumPy / OpenBLAS)** | Unset `OPENBLAS_NUM_THREADS`: `19` OS threads, `27.0 MB` WS, **`499.8 MB` PrivateBytes** per process (~4.20 GB idle commit across main backend + 6 `time_capacity_workers`) | `OPENBLAS_NUM_THREADS=1`: `4` OS threads, **`17.7 MB` PrivateBytes** (**-482 MB commit & -15 threads/process**; ~0.8 GB total commit with all 6 warm workers intact) |
| **`cache_maintenance.enforce_scientific_limit`** | Calls `_source_labels(db)` **before** checking `total <= limit_bytes`, hydrating all `SourceFile` ORM + `header_meta` blobs and running serial SMB `os.stat()` on every `online` source (~48 s for 300 SMB sources every 5 min) | **0 SQL queries & 0 `os.stat` calls** whenever `total <= limit_bytes`; scalar projection + bounded parallel stat when eviction runs |
| **`beta_bootstrap.build_status` / `build_alpha_status`** | Copies full Stable/Beta DB+WAL+SHM to temp, opens 4 SQLite connections/edition, runs full `PRAGMA integrity_check`, and runs `rglob("*")` + 6 `COUNT(*)` on **every** launch even when `acknowledged_for_install == True` | **0 DB copies & 0 `integrity_check` scans** on acknowledged launches (`defer_source_inspection=true`); 1 connection + mtime/size cache + early-exit `_library_is_pristine` when inspecting |
| **Frontend boot (`frontend/dist/index.html`)** | Eagerly `<link rel="modulepreload">`s **68 JS chunks (>6.2 MB)** including `plotly.min` (**4,528,078 B**), `StepsPlotCard` (**580,610 B**), `AiConnectionSettings`/`BetaInstallCoordinator` (**100,871 B**), and `Plot` (**54,860 B**) | Neither `plotly.min`, `StepsPlotCard`, nor `Plot` in `index.html` modulepreloads; initial entry + preloaded JS **< 1.8 MB** |
| **Analysis compute (10 cells × 78,677 rows `dcir_source.ndax`)** | **361–423 ms warm** (up to **974 ms cold**) across all 9 families (`cycle_energy.resolve` = ~60% via `iterrows()` + `.at[]`; `stitch_cycles` = ~10%; double `resolve_selection` N+1 `db.get`) | **< 100 ms warm** across 10 cells (3.5–5× speedup) with JSON-identical outputs across all 9 families |

---

## P0 — Reproducible Local Baseline Capture (Before Any Edits)

Before touching production code, capture a reproducible baseline script/snapshot on `main` (`91ee47c4`):

1. **D1 baseline:** Measure single-process `WS`, `PrivateBytes`, and OS thread count importing `numpy` with `OPENBLAS_NUM_THREADS` unset vs `1`.
2. **D2 baseline:** Measure SQL query count (`SQLALCHEMY_ECHO`/engine `before_cursor_execute` listener) and `source_location.stat_or_none` call count inside `enforce_scientific_limit(db, limit_bytes)` under a mock over-budget/under-budget local cache.
3. **D3 baseline:** Time `beta_bootstrap.build_status(db)` / `build_alpha_status(db)` and count `_integrity_error` + temp snapshot invocations when `acknowledged_for_install=True`.
4. **D4 baseline:** Build `frontend` (`npm run build`) and record exact count and total bytes of `<script>` + `<link rel="modulepreload">` chunks in `frontend/dist/index.html`.
5. **D5 Parity Snapshot Capture:** Create `scripts/capture_analysis_parity.py` (or extend benchmark script in `scripts/`) on `main` using local fixtures (`dcir_source.ndax`, multi-source `.ndax`/`.txt`, replicate group with missing/unavailable member, and synthetic/fixture Bio-Logic GCPL `bm:` verified cache) and record full serialized JSON outputs of `analysis_engine.compute(db, spec, {})` for all 9 families:
   - `cycles`, `time_capacity`, `dcir`, `rate_capability`, `chargeability`, `charge_balance`, `cycle_energy`, `cycle_throughput`, `diagnostic_cycles`.

Save baseline numbers into this spec (or commit alongside the parity harness) before starting D1.

---

## D1 — Cap OpenBLAS/BLAS Thread Pools (`OPENBLAS_NUM_THREADS=1`)

### Problem & Evidence
- Measured in standalone Windows Python (`python -c` importing `numpy` via `GetProcessMemoryInfo`):
  - `OPENBLAS_NUM_THREADS` unset: `OS_threads = 19 | WS = 27.0 MB | PrivateBytes = 499.8 MB`
  - `OPENBLAS_NUM_THREADS=1`: `OS_threads = 4 | WS = 26.0 MB | PrivateBytes = 17.7 MB` (**-482.1 MB PrivateBytes and -15 threads/process**)
- Measured on packaged `dist\cellxplorer-backend\cellxplorer-backend.exe` idle (+4 s after `/api/health`, empty DB):
  - Main backend: `177.7 MB` WS / `628.5 MB` PrivateBytes
  - 6 eagerly spawned `time_capacity_workers`: `6 × (~135.5 MB WS / ~596 MB PrivateBytes)` = `813.6 MB` WS / `3.58 GB` PrivateBytes
  - Total idle commit charge: **~4.20 GB** on an empty DB.
- CellXplorer performs 1D array/vector operations and Parquet I/O, not large multi-threaded dense `DGEMM` linear algebra; OpenBLAS’s 15 thread-pool arenas are pure overhead.

### Exact Changes
1. **`packaging/backend_entry.py` (top of `main()`, lines 63–65):**
   - Set default single-threaded BLAS env vars **before** `multiprocessing.freeze_support()` and before any `app.*` or `numpy` import so every spawned child (`time_capacity_workers` and `import_search_headers` workers) inherits them automatically:
     ```python
     os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
     os.environ.setdefault("OMP_NUM_THREADS", "1")
     os.environ.setdefault("MKL_NUM_THREADS", "1")
     ```
2. **`backend/app/main.py` (lines 1–10, before third-party/app imports):**
   - Add the same `os.environ.setdefault(...)` helper/statements at module top so dev servers (`uvicorn app.main:app`), test runners, and direct module launches behave identically while still honoring explicit overrides (`setdefault`).
3. **`src-tauri/src/main.rs` (sidecar spawn at lines 776–792):**
   - When constructing `app.shell().command(backend_exe)`, set `.env("OPENBLAS_NUM_THREADS", ...)` / `OMP_NUM_THREADS` / `MKL_NUM_THREADS` defaulting to `"1"` if not already present in `std::env::var_os(...)`.

### Locked Invariants / Non-Goals
- Do **NOT** change `time_capacity_workers` pool sizing, warm-up timing (`main.py:97`), or `choose_execution` logic. All 6 workers still pre-warm eagerly as designed by Specs 050.14 / 052.4.
- Keep `os.environ.setdefault` (never overwrite an explicit caller environment variable).

### Parity & Required Verification
- Unit test verifying `backend_entry` / `app.main` sets `OPENBLAS_NUM_THREADS="1"`, `OMP_NUM_THREADS="1"`, `MKL_NUM_THREADS="1"` when unset, and preserves explicit overrides when pre-set.
- Local runtime measurement confirming child process `PrivateBytes` drops by ~450+ MB/process and OS thread count drops by ~15/process on a fresh `app.main` + worker pool startup.

---

## D2 — Budget-First `enforce_scientific_limit` & Lean `_source_labels`

### Problem & Evidence
- `backend/app/services/cache_maintenance.py:1250-1267` runs `configure_from_database()` at startup and `enforce_scientific_limit()` every 300 s forever.
- Inside `enforce_scientific_limit(db, limit_bytes)` (`lines 373-402`):
  - Line `377` calls `labels = _source_labels(db)` **before** checking `if total <= limit_bytes: return 0` at line `392`!
  - `_source_labels(db)` (`lines 175-203`) executes `db.query(SourceFile, Cell)...all()` — hydrating **every** `SourceFile` ORM instance in the library (including huge `SourceFile.header_meta` overflow blobs, ~50+ MB SQLite reads for ~300–500 cells) — and serially calls `_source_file_state(source.path)` (`os.stat`) for every `online` source (~48 s of serial SMB RTTs for 300 network files) even when the cache is nowhere near its limit, all while holding `SessionLocal()` open.
- Additionally, `inventory(db)` (`line 251`) executes `db.query(Analysis).all()`, hydrating full `Analysis.spec` and `Analysis.provenance` JSON columns solely to read `(row.id, row.title)`.

### Exact Changes in `backend/app/services/cache_maintenance.py`
1. **Budget-first short-circuit in `enforce_scientific_limit(db: Session, limit_bytes: int | None) -> int`:**
   - If `limit_bytes is None`, return `0` immediately.
   - First scan `_scientific_directories()` (`_directory_stats(directory)`) to accumulate `total` and `(modified or 0, size, directory)`.
   - **If `total <= limit_bytes`: return `0` immediately** — zero database queries, zero `pending_hashes()` / `retained_hashes()` scans, zero `os.stat` calls on source files.
   - Only when `total > limit_bytes`:
     - Fetch `pending = cache.pending_hashes()` and `retained = retained_hashes(db)`.
     - Collect candidate hashes on disk excluding `pending` and `retained`: `candidate_hashes = {d.name for _, _, d in dirs if d.name not in pending and d.name not in retained}`.
     - Query **scalar** source info ONLY for `candidate_hashes` (do not read `header_meta`), without running `os.stat` yet on all of them!
     - Sort candidate directories oldest-first (`sorted(candidates)`) and walk until `total <= target` (`target = int(limit_bytes * 0.9)`):
       - Skip if `directory.name in pending` or `directory.name in retained`.
       - If referenced by a live `SourceFile` whose `location_status == "online"`, check source availability **lazily** (or prefetch a small batch in parallel on `source_location.recent_network_stat` for network paths) and protect the cache if the source is present and not `online_only`; otherwise protect if `source` exists and is offline/online-only (`source_available == False`), and evict orphaned or source-available directories identically to today!
       - Also ensure `_maintenance_loop` does not keep `db` checked out during pure filesystem scans if avoidable, or keeps DB transactions minimal.
2. **Lean `_source_labels(db: Session, *, hashes: set[str] | None = None) -> dict[str, dict[str, Any]]`:**
   - Replace `db.query(SourceFile, Cell)` with an explicit scalar column projection:
     `db.query(SourceFile.id, SourceFile.hash, SourceFile.path, SourceFile.filename, SourceFile.location_status, Cell.id, Cell.name)`.
     Never select `SourceFile.header_meta` or hydrate full ORM objects.
   - Accept optional `hashes: set[str] | None = None`. When `hashes is not None`:
     - If `not hashes`, skip the `SourceFile` query completely; otherwise chunk `SourceFile.hash.in_(...)` (e.g. batches of 400).
     - Both `inventory(db)` and `cleanup_eligible_scientific(db)` pass `hashes={d.name for d in sci_dirs}` so uncached sources on disk/network are never touched.
   - For `location_status == "online"` sources whose paths are network paths (`_is_network_path(path)` / `network_paths`), submit `source_location.recent_network_stat(path)` concurrently across the existing bounded per-share thread pool (`NETWORK_STAT_WORKERS = 8`, 5 s cache) instead of serial `os.stat`, preserving exact `S_ISREG` and `cloud_files.stat_cloud_only` semantics (still returning `(False, False)` for offline/non-regular/erroring files).
3. **Lean `inventory(db)` (`line 251`):**
   - Replace `db.query(Analysis).all()` with `db.query(Analysis.id, Analysis.title).all()`.

### Edge Cases & Locked Invariants
- Preserve exact duplicate-hash behavior if multiple `SourceFile` rows share one hash (match today's dict population/override order cleanly or order deterministically).
- Preserve `retained_hashes(db)` precedence: a retained hash always sets `source_available = False` so neither automatic enforcement nor eligible cleanup deletes a previous-revision cache still open in an editor.
- Note in `inventory(db)`: since `sci_dirs` already exists cleanly from scanning `_scientific_directories()` first, reuse that directory list instead of iterating `_scientific_directories()` twice.

### Parity & Required Verification
- Test: under-budget cache (`total <= limit_bytes`) triggers **0 SQL queries** (asserted via SQLAlchemy `before_cursor_execute`) and **0 `source_location` / `os.stat` calls** during `enforce_scientific_limit`.
- Test: over-budget cache (`total > limit_bytes`) produces identical evictions and protects orphaned vs offline vs cloud-only vs `pending` vs `retained` directories identically to `main`.
- Test: SQL query executed by `_source_labels` does not reference `header_meta`, and `inventory` SQL does not reference `analyses.spec` or `analyses.provenance`.

---

## D3 — Fast Alpha/Beta Startup Status (`beta_bootstrap.py`)

### Problem & Evidence
- `BetaBootstrapCoordinator.tsx:81` and `WhatsNewCoordinator.tsx:30` both query `/api/{alpha|beta}-bootstrap/status` (deduplicated via `[`${channel}-bootstrap-status`]`) on **every** Alpha/Beta startup.
- In `backend/app/services/beta_bootstrap.py`:
  - `build_status` (`lines 1011-1075`) unconditionally runs `beta_is_pristine(db)` (`line 1031`) and `inspect_stable_database()` (`line 1032`).
  - `build_alpha_status` (`lines 1090-1151`) unconditionally runs `alpha_is_pristine(db)` (`line 1110`) and **both** `inspect_source_database("stable", ...)` and `inspect_source_database("beta", ...)` (`lines 1111-1114`).
- Even when the install is already acknowledged (`acknowledged_for_install == True` → `setupState == "complete"`, `needsChoice == False`), every launch:
  1. Copies the entire Stable and Beta `cellxplorer.db` + `-wal` + `-shm` into a temp folder (`_create_source_snapshot`, `lines 132-165`),
  2. Opens **4 separate SQLite connections** per source edition (`_integrity_error`, `_existing_tables`, `_read_revision`, `_read_instance_id`),
  3. Runs a full **`PRAGMA integrity_check`** across every page/overflow page of both databases (`line 539`),
  4. Runs `rglob("*")` + 6 `COUNT(*)` queries in `_library_is_pristine` (`lines 459-469`).

### Exact Changes
1. **Fail-closed deferred inspection flag (`backend/app/routers/beta_bootstrap.py` & `backend/app/services/beta_bootstrap.py`):**
   - Add `defer_source_inspection: bool = False` query parameter on `GET /api/beta-bootstrap/status` and `GET /api/alpha-bootstrap/status`, forwarded to `build_status(db, defer_source_inspection=...)` and `build_alpha_status(db, defer_source_inspection=...)`. Default `False` preserves 100% compatibility for existing tests and manual callers.
   - Inside `build_status` and `build_alpha_status`:
     - Evaluate `marker`, `setup_error`, `apply_failure`, `acknowledged_for_install = ...`, and `outstanding = ...` **before** touching source databases or `_library_is_pristine`.
     - **ONLY** when `defer_source_inspection is True and setup_error is None and acknowledged_for_install is True and outstanding is None`:
       - Do **NOT** call `inspect_source_database` / `inspect_stable_database` and do **NOT** call `_library_is_pristine`.
       - Return `"setupState": "complete"`, `"needsChoice": False`, `"blockingReason": None`, `scientificPreparation` / `scientificPreparationPending`, `"sourceInspectionDeferred": True`, `"betaPristine": False` / `"betaHasExistingLibrary": True` (and `"alphaPristine": False` / `"alphaHasExistingLibrary": True` cleanly matching acknowledged state), and lightweight existence-only or deferred `"sources"` metadata (`exists`: stat check or deferred).
     - **Fail-closed guarantee:** If `acknowledged_for_install` is `False`, or `setup_error` is non-null, or `outstanding` is non-null, **ignore `defer_source_inspection`** and run the complete full inspection inline in the same response.
2. **Frontend callers (`BetaBootstrapCoordinator.tsx:81` & `WhatsNewCoordinator.tsx:30`):**
   - Pass `?defer_source_inspection=true` when `!gateRequiredOnLaunch` (keeping the exact same query key `[`${bootstrapChannel}-bootstrap-status`]` so React Query deduplicates them cleanly). Double-check all consumers of `status` in `BetaBootstrapCoordinator.tsx` and `WhatsNewCoordinator.tsx` to verify that when `setupState === "complete"` and `!needsChoice`, nothing relies on `stableDatabaseCompatible`, `sources[].compatible`, or `alphaPristine`. (If `!gateRequiredOnLaunch` and backend unexpectedly returns `needsChoice: true` because e.g. a marker wasn't acknowledged, the backend automatically ignored `defer_source_inspection=true` and returned full source inspections!)
3. **Optimize source inspection & pristineness checks for ALL callers (first launch, unacknowledged, and tests):**
   - **Coalesce 4 SQLite connections into 1 in `_inspect_database_direct` (`beta_bootstrap.py:512-580`):** Open a single read-only SQLite connection (`sqlite3.connect(f"file:{path}?mode=ro", uri=True)` or standard read connection matching existing error handling) to run the integrity check, read `sqlite_master` table names, read `alembic_version`, and read `app_settings` (`database_instance_id`). Preserve exact exception mapping (`corrupt` vs `unrecognized` vs `too_new`).
   - **Cache `inspect_source_database` by source `(db, wal)` stat fingerprint:** Maintain a small thread-safe in-memory cache (invalidated automatically when `(path, db_size, db_mtime_ns, wal_exists, wal_size, wal_mtime_ns)` changes) so repeated polls / concurrent calls during wizard flows don't re-copy & re-scan an unchanged DB.
   - **Short-circuit `_library_is_pristine` (`beta_bootstrap.py:459-469`):** Replace the 6 `func.count(...)` queries with early-exit `EXISTS` checks (`db.query(Model.id).limit(1).first() is not None`), returning `False` immediately on the first non-empty table, and optimize `imports_has_payload` with an early-exit `os.scandir` recursive walker returning `True` on the first payload file instead of `rglob("*")`.

### Parity & Required Verification
- All existing `beta_bootstrap` / `alpha_bootstrap` backend & frontend tests pass untouched.
- New tests verifying:
  1. `build_status(db, defer_source_inspection=True)` / `build_alpha_status(db, defer_source_inspection=True)` on an acknowledged DB perform **0** `_create_source_snapshot` / `integrity_check` / `_library_is_pristine` calls.
  2. When unacknowledged (`acknowledged_for_install=False`) OR `outstanding` stage token exists OR marker is corrupt, `defer_source_inspection=True` still runs full source inspection fail-closed and blocks/prompts identically.
  3. `_inspect_database_direct` using 1 connection returns exact parity across missing, empty, corrupt, unrecognized, too-new-schema, and valid DB+WAL fixtures, and cache invalidates cleanly on DB/WAL modification.

---

## D4 — Break Frontend Boot Bundle Leaks (`>6.2 MB` → `<1.8 MB` Eager Entry JS)

### Problem & Evidence
- Built `frontend/dist/index.html:122-194` currently emits **68 eager `<link rel="modulepreload">` tags (>6.2 MB of JS)** downloaded and parsed before first paint, including:
  - `plotly.min-*.js` (**4,528,078 B / 4.32 MiB**)
  - `StepsPlotCard-*.js` (**580,610 B**)
  - `AiConnectionSettings`/`BetaInstallCoordinator` (**100,871 B**)
  - `Plot-*.js` (**54,860 B**)
- Confirmed root causes in `frontend/src/`:
  1. `App.tsx:49` statically imports `McpRenderHost` (`features/mcp/McpRenderHost.tsx:17-29`), which statically imports `MCP_SETTINGS_QUERY_KEY` from `AiConnectionSettings.tsx`, plus `savedPlotExportSource.ts`, `plotExport.ts` → `plotly.js-dist-min`, `plotStyle.ts`, `analysisPlotPolicy.ts`, and `savedPlotStyleBatch.ts`.
  2. `App.tsx:47, 50` statically imports `DiagnosticsModal` and `NavigationWarmupDebugButton` (`timeCapacityWarmupDebug.ts` is bundled into `StepsPlotCard` chunk or vice-versa via shared Vite Rollup chunk graph; audit with `npx vite build` bundle visualizer/chunk check).
  3. `App.tsx:46, 52` and `QuickSettingsMenu` / coordinators eagerly import closed modal UI (`CommandPalette`, `DiagnosticsModal`, `BetaBootstrapCoordinator`'s modal body when `!gateRequiredOnLaunch`, `ActivityCenter`, `AppUpdateModal`, `BetaInstallModal`).
- Note: `frontend/src/pages/LibraryPage.tsx` should also be verified for accidental static imports pulling Plotly/editor chunks (audit `vite` chunk graph after splitting!).

### Exact Changes
1. **Extract leaf constant/helper modules to sever accidental chunk coupling:**
   - Move `MCP_SETTINGS_QUERY_KEY` out of `frontend/src/components/AiConnectionSettings.tsx:26` into a tiny leaf module (e.g., `frontend/src/features/mcp/mcpQueryKeys.ts`) and re-export from `AiConnectionSettings.tsx` if any external tests import it from there.
   - Audit why `StepsPlotCard` chunk is pulled into `index.html` (check Vite Rollup manual/shared chunk edges between `NavigationWarmupDebugButton` / `DiagnosticsModal` / `timeCapacityWarmupDebug.ts` / `timeCapacityPerformanceProfile.ts` / `App.tsx`) and ensure the leaf debug store (`timeCapacityWarmupDebug.ts`, 54 lines, zero imports) stays in a tiny shared chunk instead of merging into `StepsPlotCard`!
2. **Split `McpRenderHost` (`frontend/src/features/mcp/McpRenderHost.tsx`) into a tiny watcher + lazy runtime:**
   - Keep a tiny (< 3 KB) `McpRenderHost` mounted unconditionally in `App.tsx` whenever `databaseStatus.data?.compatible === true` so MCP render requests work seamlessly from **any** page (Library, Projects, Inbox, Settings).
   - The lightweight watcher queries `getMcpSettings` (`MCP_SETTINGS_QUERY_KEY`); **only when `settings.enabled` is true (or even better, lazily load `McpRenderHostRuntime` on first claimed render request or once `mcp.enabled === true`)** dynamically `import("./McpRenderHostRuntime")` (which holds `plotExport`, `savedPlotExportSource`, `SavedPlotPreviews`, `plotly.js-dist-min`, etc.).
3. **Lazy-load closed modals (`React.lazy` + conditional mount):**
   - `CommandPalette`, `DiagnosticsModal` (`App.tsx:46-47, 685-699`), `ActivityCenter`, and update/install modals — keep them dynamically imported (`lazy(...)`) inside a `<Suspense fallback={null}>` boundary so they never ship in initial entry modulepreloads when closed.
4. **Preserve Analysis tab-switch speed via post-paint idle prefetch (`App.tsx:69, 94-100`):**
   - Keep `prefetchAnalysisEditor()` + `scheduleWebGlWarmup()` on hover/focus of the Analysis sidebar nav item (`App.tsx:601-602`), and schedule a post-paint idle prefetch via `requestIdleCallback` (with fallback `setTimeout(..., 1500)`) **only after** `databaseStatus.data?.compatible === true` (first screen painted) so `index.html` contains **zero** eager `<link rel="modulepreload">` for Plotly or `AnalysisEditor`, while switching to Analyses after launch remains instant.

### Locked Invariants / Non-Goals
- Do **NOT** change `plotly.js-dist-min` (`frontend/package.json` or imports inside `Plot.tsx` / `plotExport.ts` / plot cards).
- MCP render queue must remain active from all routes when MCP is enabled.
- `vite.config.ts` `cssTarget: "chrome123"` and native `light-dark()` checks remain intact.

### Parity & Required Verification
- Add a frontend build-output policy test (`node --test`) that inspects `frontend/dist/index.html` after `npm run build` and asserts:
  1. Zero `<link rel="modulepreload">` or `<script>` tags reference `plotly`, `StepsPlotCard`, `Plot-`, or `DiagnosticsModal`.
  2. Total compressed/uncompressed JS bytes referenced directly in `index.html` (`<script src>` + `<link rel="modulepreload">`) is **< 1.8 MB** (down from >6.2 MB).
- Run `npm run build`, `npx tsc --noEmit`, all existing `frontend` policy/unit tests (including MCP render & navigation warmup tests).

---

## D5 — Vectorize & Cache `cycle_energy.resolve`, Fast-Path Single-Source `stitch_cycles`, and Batch `resolve_selection`

### Problem & Evidence
- Profiled locally on 10 real cached `dcir_source.ndax` cells (78,677 rows / 221 cycles each) across all 9 analysis families (`analysis_engine.compute`):
  - 1 cell: `36.9–48.2 ms` warm (`125.4 ms` cold).
  - 10 cells: **`360.6–422.9 ms` warm** (`371.9–973.6 ms` cold).
- `cProfile` on 10-cell `rate_capability` (`399.9 ms`), `charge_balance` (`408.6 ms`), `chargeability` (`422.9 ms`), and `cycle_energy` (`203.2 ms`):
  - **`cycle_energy.resolve` (`backend/app/services/cycle_energy.py:197-263`) = ~60% of total compute** (`0.59–0.66 s` under cProfile!):
    - Calls `frame.iterrows()` (`2,220` iterations for 10 × 221 cycles) + `result.at[...]` / `cumulative.at[...]` (`4,420` DataFrame indexing calls) + `pd.Series.__init__` / `__finalize__` **unconditionally on every `compute()`**, even though `_descriptor(ref)` returns `None` for 100% of Neware & Maccor files (`not candidates and not durations`)!
    - Line `218` also uses `local.iterrows()` when building cycle mapping.
  - **`stitch.stitch_cycles` (`backend/app/services/stitch.py:488-518`) = ~10% of total compute**:
    - Calls full `_stitch_ordered` (`_has_interleaved_gcpl_pair`, `pd.concat`, `sort_values`, multi-segment bookkeeping) even on 1-source cells (`len(ordered_sources) == 1`).
  - **`analysis_engine.resolve_selection` (`backend/app/services/analysis_engine.py:1554-1598`)**:
    - Called **twice** per `compute()` (once inside `ensure_canonical_cycling_available` / caller validation, once inside `compute`).
    - Executes N+1 `db.get(Cell, ref_id)` and `db.get(ReplicateGroup, ref_id)` + `link.cell_id` queries (emitting `20` separate primary-key `SELECT` statements per 10 cells!).

### Exact Changes
1. **Vectorize & fast-path `cycle_energy.resolve` (`backend/app/services/cycle_energy.py:197-263`):**
   - Replace `local.iterrows()` at line `218` with NumPy column extraction:
     `src_cycles = local["source_cycle"].to_numpy() if "source_cycle" in local.columns else local["cycle"].to_numpy()`, `dst_cycles = local["cycle"].to_numpy()`, zipped directly.
   - Pre-extract required columns from `frame` and `cumulative` once as NumPy `float64` arrays (`cycles`, `charge_energy_mwh`, `discharge_energy_mwh`, `charge_capacity_mah`, `discharge_capacity_mah`, `cycle_duration_h`, `cum_charge_energy_mwh`, `cum_discharge_energy_mwh`) instead of `frame.iterrows()` and per-cell `.at[]` / `row.get()`.
   - **No-candidate fast path (`if not candidates and not durations:` — applies to all non-verified-GCPL / all Neware & Maccor cells):**
     - Neither `result` nor `cumulative` is modified (keep clean copies or return `(frame, qualified, provenance)` with zero `.at[]` mutations since downstream copies `metric_frame = stitched.copy()` and `cycle_throughput.add_columns(cumulative_inputs, ...)` creates its own copy — verify mutability of all callers!).
     - Compute per-direction `finite_mask = np.isfinite(vals)` and `prefix_finite = np.isfinite(cum_vals)` vectorized in NumPy, convert to `.tolist()` Python booleans, and construct `provenance[direction]` in tight pure-Python loops with zero pandas calls inside the loop!
   - **Vectorized general path (when `candidates` or `durations` is non-empty, i.e. Bio-Logic GCPL `bm:`):**
     - Operate purely on the extracted NumPy buffers and plain Python tuples/lists; write updated `charge_energy_mwh`, `discharge_energy_mwh`, `cycle_duration_h`, `energy_efficiency_pct` back into `result` and `cumulative` **once per modified column** (vectorized slice assignment, zero `.at[]` inside loops!).
     - Preserve exact `cross_source_gcpl_cycle_ids` duration guard (`cycle not in cross_source and len(spans) == 1 and spans[0] is not None`), `rtol=1e-7, atol=1e-9` measured-capacity reconciliation, negative net directional energy rejection (`"negative net directional energy"`), `"measured"`/`"calculated"`/`"mixed"`/`"unavailable"` provenance, and exact `cumulative_reason` propagation!
2. **Single-source fast path in `stitch_cycles` (`backend/app/services/stitch.py:488-518`):**
   - Before entering full `_stitch_ordered` when `len(ordered_sources) == 1`:
     - Handle `_has_interleaved_gcpl_pair` / `load_cycles` missing (`None` → preserve exact `([], [], [file_hash])` and empty `segments` shape `_stitch_ordered` produces).
     - When `loaded` is non-empty and valid for single-source passthrough (single segment, no unpaired CP half issue), construct the exact same `stitched` DataFrame (`sorted` by `cycle` only if not already monotonic, setting `segment=0`, `source_cycle` if needed, `attrs`), single `segments` entry, and `missing=[]` without multi-frame `concat` or unnecessary copies!
     - Double-check all `segments[0]` keys (`segment`, `file_hash`, `parser_version`, `source_cycle_count`, `global_start`, `global_end`, `cycle_mapping`, etc.) and `attrs` (`raw_timestamp_start`, `cycle_count`, etc.) against `_stitch_ordered` so parity is 100% exact.
3. **Bulk-load & deduplicate `resolve_selection` (`backend/app/services/analysis_engine.py:401-475, 1554-1598, 3050+`):**
   - In `resolve_selection(db, spec)`:
     - Collect all `cell` ref IDs and `replicate_group` ref IDs up front (skip `None`).
     - Bulk-fetch `Cell` rows via `db.query(Cell).filter(Cell.id.in_(cell_ids)).all()` (guarding non-empty set) and `ReplicateGroup` rows with `selectinload(ReplicateGroup.cell_links)` in one query, then bulk-fetch any additional `Cell` IDs referenced by `group.cell_links`.
     - Map by ID and iterate `spec["selection"]["entries"]` in exact original order, preserving `missing`, `seen` deduplication, `link.position` sorting, and `label_override` precedence!
   - Eliminate the redundant second `resolve_selection(db, spec)` call between `ensure_canonical_cycling_available` / `compute` (e.g., pass resolved units or cache on a request-scoped context/argument with zero change to external `compute(db, spec, provenance)` / `ensure_canonical_cycling_available(db, spec)` signatures).

### Edge Cases & Pitfalls to Watch
- **Empty / partial columns:** `frame` may lack `"charge_energy_mwh"`, `"discharge_energy_mwh"`, or `"cycle_duration_h"`, or contain `object`/`Nullable Float` pandas dtypes with `None`/`pd.NA`. Coerce safely (`pd.to_numeric(..., errors="coerce").to_numpy(dtype="float64")` or extract safely without mutating dtypes when columns are absent).
- **`cumulative_inputs` mutability:** Check whether `cycle_throughput.add_columns` mutates `cumulative_inputs`; if `fast path` skips copying `qualified`, ensure no caller mutates `qualified` in place in a way that affects anything else (`qualified.copy()` at `cycle_energy.resolve` is tiny for 200 rows; `.copy()` on `frame`/`qualified` is fine—it was `iterrows()` + `.at[]` that cost 600 ms!).
- **Strict Bio-Logic GCPL parity:** Run every existing `gcpl` / `cycle_energy` / `reconcile` / `paired_candidates` test unchanged AND include GCPL in the P0/D5 JSON parity suite.

### Parity & Required Verification
- **Strict JSON parity gate:** Run the P0 snapshot comparison harness across all 9 families and all 4 test cohorts (Neware single-source, multi-source stitched, Bio-Logic GCPL verified with calculated/mixed/unavailable cycles & `cross_source_gcpl_cycle_ids`, replicate groups with missing cells). Diff must be **empty** (100% identical serialized JSON).
- **Benchmark target:** 10-cell warm `analysis_engine.compute` across `cycles`/`chargeability`/`charge_balance`/`rate_capability`/`cycle_energy` drops from **361–423 ms warm** → **< 100 ms warm**.

---

## P6 — Final Verification, Preflight & Delivery

1. Re-run the P0 local benchmark suite on the finished branch and fill in a Before vs. After comparison table (D1 memory/threads, D2 query/stat count, D3 bootstrap status ms & DB copies, D4 `dist/index.html` modulepreload count & KB, D5 10-cell compute ms across all 9 families).
2. Check for any path-length issues (run full preflight from a short checkout path if the worktree path hits Windows 260-char limits, as seen in Spec 127).
3. Run full preflight (`PREFLIGHT PASSED — 4/4 stages`), frontend `tsc --noEmit`, `npm run build`, and frontend `node --test` policy/unit tests after the final commit.
4. Bump alpha version cleanly with `CHANGELOG.md` entry, update `docs/specs/README.md` and `docs/agent-knowledge/state-and-performance.md` (documenting Spec 138 benchmarks & invariants).
5. Push branch to `origin/feature/perf-batch-138` and do **NOT** merge to `main`. Clean up any temporary `CELLXPLORER_DATA` / benchmark directories.

---

## Copy-Paste Prompt for Implementing Agent

> Implement **Spec 138** on a new branch `feature/perf-batch-138` branched from `main` (`91ee47c4`). Read `docs/specs/138-startup-memory-cache-frontend-and-analysis-speedups.md` (and `docs/agent-knowledge/state-and-performance.md`) carefully before starting.
>
> **Strict constraints:**
> - **NEVER** access any network share or mapped network drive. All benchmarks/tests must use local fixtures and disposable temp `CELLXPLORER_DATA` dirs.
> - **Scope is strictly D1–D5:**
>   - **D1:** Set `OPENBLAS_NUM_THREADS=1` and `MKL_NUM_THREADS=1` (never `OMP_NUM_THREADS`; see Amendment A2) via `setdefault` at entry (`packaging/backend_entry.py` and `backend/app/main.py`). **Keep `time_capacity_workers` 6-worker eager startup unchanged.**
>   - **D2:** Budget-first short-circuit in `cache_maintenance.enforce_scientific_limit`, scalar column projection + `hashes` filtering + bounded network stat pool in `_source_labels`, and scalar `(Analysis.id, Analysis.title)` in `inventory`.
>   - **D3:** Add fail-closed `defer_source_inspection` fast path on `/api/{alpha|beta}-bootstrap/status` for acknowledged launches + single-connection `_inspect_database_direct` + stat-keyed inspection cache + short-circuit `_library_is_pristine`.
>   - **D4:** Break boot bundle leaks (`>6.2 MB` / 68 eager modulepreloads → `<1.8 MB`) by extracting `MCP_SETTINGS_QUERY_KEY`, fixing any `StepsPlotCard`/debug chunk leak, making `McpRenderHost` a tiny watcher with lazy `McpRenderHostRuntime`, lazy-loading closed modals, and idle-prefetching `AnalysisEditor`/`scheduleWebGlWarmup`. **Keep `plotly.js-dist-min` unchanged.**
>   - **D5:** Vectorize `cycle_energy.resolve` (eliminating `iterrows()` / `.at[]`), fast-path single-source `stitch_cycles`, and bulk-load + deduplicate `resolve_selection`.
>
> **Process:**
> 1. Capture the **P0 local baseline** and **all-9-family JSON parity snapshot** on `main` first (no code edits yet) and verify your baseline capture repeats deterministically.
> 2. Implement D1–D5 with unit, invariant, and build-policy tests for every item.
> 3. Run code review + local post-change benchmarks + full preflight (`PREFLIGHT PASSED`) + frontend build/tests after final edits.
> 4. Update docs, `CHANGELOG.md`, version bump, and spec index; push to `origin/feature/perf-batch-138` (do **not** merge to `main`), and report Before vs. After measurements and preflight status.

---

## Results (measured 2026-12-15, 16 logical CPUs, on mains power)

Measured with `scripts/benchmark_spec138.py` in disposable folders, running `main` (`91ee47c4`) and
the branch alternately, two rounds each; the figures are the mean of the two rounds. The first P0
capture was taken on battery power, where every time was about 2–3× longer; it was discarded and
the baseline repeated on mains power so both columns share the same conditions.

The parity snapshot (`scripts/capture_analysis_parity.py`, 40 outcomes: 4 cohorts × 10 entry
points) was captured twice on `main`; the two captures were identical after replacing the
disposable data folder with `<DATA>`. The branch compares equal to it: **40 outcomes, 0 differ**.
No entry point raised, so the DCIR missing-data error of the open review finding is not reached by
these cohorts (a missing-cache member and a chain with one missing source produce
`cache_missing` / `continuation_source_missing` notices instead); it is unchanged by this spec.

| Item | `main` (before) | Branch (after) |
|---|---|---|
| D1 backend process (`app.main` + NumPy/PyArrow) | 585.7 MB private, 125.3 MB working set, 22 threads | 103.6 MB private, 124.4 MB working set, 7 threads |
| D1 one `time_capacity_workers` child | 509.0 MB private, 41.5 MB working set, 20 threads | 26.8 MB private, 40.5 MB working set, 5 threads |
| D1 `pyarrow.cpu_count()` / `OMP_NUM_THREADS` | 16 / unset | 16 / unset (backend and child) |
| D2 `enforce_scientific_limit`, 300 online sources / 120 cached, under budget | 86.7 ms, 2 SQL (selecting `header_meta`), 300 stats | 20.5 ms, 0 SQL, 0 stats |
| D2 same, over budget (7.7 MB removed in both) | 94.0 ms, 2 SQL (selecting `header_meta`), 300 stats | 31.9 ms, 2 scalar SQL, 117 stats |
| D3 Beta status, acknowledged, 12.2 MB source library with WAL | 48.8 ms; per call 1 snapshot copy, 1 integrity check | deferred (launch): 0.4 ms, no copy or check; full: first 56 ms, then 0.9 ms (cached) |
| D3 Alpha status, same | 101.8 ms; per call 2 snapshot copies, 2 integrity checks | deferred (launch): 0.5 ms, no copy or check; full: first 90 ms, then 1.2 ms (cached) |
| D4 `dist/index.html` | 1 script + 67 modulepreloads, 6,212,115 B boot JS, Plotly preloaded | 1 script + 91 modulepreloads, 841,744 B boot JS, Plotly not preloaded |

D4 preloads more, smaller files: shared code that used to sit inside large eager chunks is now split
into its own small chunks. The spec's target is the eager byte count (< 1.8 MB), which `vite build`
now enforces; the preload count was not a target.

D5, 10 Cells cloned from `dcir_source.ndax` (ms; warm = median of 7 after one cold call; SQL
statements per call):

| Family | Cold | Warm | Warm change | SQL |
|---|---|---|---|---|
| `cycles` | 648 → 302 | 530 → 249 | −53% | 73 → 24 |
| `cycle_energy` | 506 → 255 | 521 → 246 | −53% | 73 → 24 |
| `cycle_throughput` | 495 → 244 | 500 → 241 | −52% | 73 → 24 |
| `diagnostic_cycles` | 568 → 239 | 576 → 280 | −51% | 73 → 24 |
| `time_capacity` | 454 → 550 | 425 → 457 | +7%, noise | 37 → 18 |
| `charge_balance` | 1155 → 1133 | 1140 → 1133 | −1% | 83 → 44 |
| `dcir` | 254 → 281 | 264 → 269 | +2% | 46 → 27 |
| `rate_capability` | 1026 → 1087 | 1051 → 1128 | +7%, noise | 37 → 18 |
| `chargeability` | 53 → 35 | 44 → 44 | 0% | 37 → 18 |

Single runs on this machine vary by about ±10%. A separate interleaved check with 15 warm calls per
run gave `time_capacity` 595 / 606 ms on `main` against 551 / 639 ms on the branch, and
`rate_capability` 1466 / 1418 ms against 1567 / 1338 ms: no consistent direction.

The four Cycles-family entry points halve. The **< 100 ms warm target is not met**: the spec's
profile attributed about 60% of the time to `cycle_energy.resolve`, which is now gone from the
profile. What remains is Parquet reads (`cache.load_cycles`), pandas column insertion in
`stitch.apply_cycle_mapping`, `add_derived_columns` and `cycle_throughput`, and, for
`time_capacity`, `charge_balance` and `rate_capability`, each family's own algorithm
(`rate_capability.extract_pair_executions` alone is about 40% of its time). None of these is in
D5's list of changes.

## Amendments (owner review, 2026-12-15)

An independent check of this spec against the code approved it with the following corrections.
Where an amendment and the text above disagree, the amendment wins.

- **A1 — Privacy.** The repository must not contain share paths, folder or file names, or
  researcher names. The Copy-Paste Prompt's network-share example has been replaced by "any network
  share or mapped network drive"; the same applies to every benchmark, test and document written
  for this spec.
- **A2 — D1 sets only BLAS thread variables.** Do **not** set `OMP_NUM_THREADS`. Apache Arrow sizes
  its global CPU thread pool from `OMP_NUM_THREADS`/`OMP_THREAD_LIMIT`, so setting it to 1 would make
  every Parquet read single-threaded across the whole app. Set only `OPENBLAS_NUM_THREADS=1` (plus
  `MKL_NUM_THREADS=1`, which is harmless) with `os.environ.setdefault`, before any NumPy import, in
  `packaging/backend_entry.py` and `backend/app/main.py`. Prove that `pyarrow.cpu_count()` is
  unchanged in the backend and in a spawned `time_capacity_workers` child. Skip the
  `src-tauri/src/main.rs` change: the sidecar's entry point is `backend_entry`, which already sets
  the variables before any import, so a Rust change is redundant. D1's "Exact Changes" items 1–2
  and its unit test therefore cover `OPENBLAS_NUM_THREADS` and `MKL_NUM_THREADS` only, and item 3
  is withdrawn.
- **A3 — D4 build-output check is not a Node test over `frontend/dist`.** `frontend/dist` can be
  stale or missing during quick runs, so a test that reads it is not hermetic. The
  `index.html` modulepreload/size assertion runs right after `vite build` (a check script the
  preflight build stage calls), and a unit test covers its parsing logic on a small synthetic HTML
  string, keeping new tests near 10 ms per the Spec 134 rules.
- **A4 — D4 lazy modals keep visual parity.** Lazy-loading `CommandPalette`, `DiagnosticsModal`,
  `ActivityCenter` and the update/install modals must not change how they look or open. Their
  chunks are prefetched at idle after first paint, together with the `AnalysisEditor` prefetch, so
  a first Ctrl+K does not drop keystrokes, and Mantine's open transition is kept. Every lazy modal,
  the AI render path from a non-Analysis page with the AI connection on, and the Analysis tab switch
  are checked in the in-app browser at desktop width, light and dark, using only the Vite dev
  server with `VITE_BACKEND_PORT` and a disposable `CELLXPLORER_DATA` (never port 8642).

### Implementation notes from the review

- **D3:** in the deferred response, leave the source-specific fields `null` and set
  `sourceInspectionDeferred: true` rather than inventing `betaPristine: false` /
  `betaHasExistingLibrary: true`. The UI reads `betaHasExistingLibrary` /
  `stableDatabaseCompatible` only on the choice screen, which a deferred response never reaches.
  The fail-closed rules stay exactly as written.
- **D5 parity snapshot:** on `main`, DCIR returns an error when one Cell's data is missing (an open
  review finding at the DCIR per-source `raw["segment"] == source_index` lookup in
  `analysis_engine.py`). The harness records that case as an expected error rather than preserving
  it as a result; it is not fixed in this spec unless it falls out naturally, and then it is called
  out separately.
- **D2:** keep the Spec 129/131 rule that online-only cloud placeholders are never read or
  downloaded, and keep the existing `retained_hashes` and `pending` protection.
