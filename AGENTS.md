# CellXplorer agent guide

## What this repository is

CellXplorer is a local-first Windows application for battery scientists to import, organize,
inspect, and analyze Neware `.nda`, `.ndax`, and structured Neware Excel `.xlsx` cycling data,
plus Maccor record exports in text, CSV and structured Excel, verified Maccor 4608 numbered channel files,
and BioLogic GCPL-family `.mpr` sources. Verified BioLogic CP and OCV variants provide voltage
curves; CP may infer complete cycles from charge/discharge polarity pairs, while OCV contributes no
cycle summary. GCPL raw curves remain available when a source has only one active direction; cycle
summaries require both charge and discharge, and zero-current Rest/OCV rows are neutral. The
verified GCPL contract includes explicit cycle identity, a bounded declared/observed-`Ns` loop
reconstruction path, and storage-local cycle labels for deterministic non-repeating episodes,
including a header-proven neutral setup/control preamble. Ambiguous loops retain verified measurements and step capacities with no complete cycles.
Invalid capacity counters leave independently verified current and cycles available. Conflicting
settings and data, instrument errors, and unsupported layouts still fail shared validation.
Verified BioLogic MB layouts provide voltage/time and voltage/capacity, excluding entire
frequency-identified EIS executions and preserving acquisition gaps. MB capacity uses measured
increments inside ordinary operations; unassignable boundary intervals are omitted. The charge
balance crosses an ordinary operation change only with the boundary row's recorded increment
(Spec 123); EIS gaps still end it. Classic MB
LOG/settings offsets are not GCPL metadata. See Spec 099 and `biologic_mb.py`.
BioLogic `.mpt` files remain validation artifacts rather than user-imported sources. MPR/MPT parity
is deferred future validation, not a Parent 041 merge blocker under the user's 2026-08-16
amendment.
The UI is React + Mantine, the API is FastAPI + SQLAlchemy, and the desktop installer is a Tauri
shell that launches a bundled Python backend sidecar. Arbitrary Excel workbooks remain unsupported.

Read `README.md` for the short overview, `spec.md` for the original domain model, and the files in
`docs/` for parser and Windows packaging notes. The current code and tests take precedence where
the original specification is stale.

## Agent knowledge base

Read `docs/agent-knowledge/README.md` before substantial work. It indexes the stable architectural
knowledge, performance invariants, and change playbooks that are easy to miss by reading one module
in isolation. The detailed migration, portable-report, parser, and packaging manuals remain in
their existing files under `docs/` and are linked from that index.

Before creating or changing any frontend surface, read
`docs/agent-knowledge/visual-style-guide.md`. It is the canonical contract for colors, typography,
spacing, control sizes, dark-mode behavior, plot presentation, feedback states, and accessibility.
An explicit user decision or a design decision marked locked in an active spec may override it;
otherwise new UI must follow it.

When work reveals a durable fact that would save a future agent meaningful investigation, update
the relevant knowledge document in the same change. Record architectural constraints, ownership
boundaries, proven failure modes, and verification techniques. Do not turn the knowledge base into
a chronological work log, copy chat transcripts into it, or document guesses that have not been
confirmed by code or tests.

## Branch workflow

Implement features **sequentially**, one branch at a time:

1. Before starting a new feature, check whether a feature branch is already open. If one exists,
   finish it (preflight, merge to `main`) before creating another branch.
2. Create a dedicated branch from current `main` before implementing a new feature or spec.
   Do not build feature work directly on `main`.
3. Use a short, descriptive name such as `feature/cell-table-pagination`.
4. When a spec or review follow-up batch is **complete**, commit the work on the feature branch,
   run preflight, and **push to `origin`**. Reviewers and other agents cannot read local-only
   changes. Use `git push -u origin HEAD` the first time on a branch, then `git push` on later
   commits. Do not finish a completed spec without pushing unless the user explicitly asks you
   not to.
5. Run `python scripts\preflight.py --full` on the branch before merging (and as part of step 4 when
   landing a completed spec).
6. Follow **Merge su main** when the feature is complete. GitHub preflight runs automatically
   on `main`. Feature-branch pushes do not trigger it.

This keeps overlapping edits out of the same files and reduces merge conflicts.

## Merge su main

After review, enable the local guard once per clone from the reviewed checkout with
`python scripts/merge_checked.py --install`. It affects every linked worktree. Preserve existing
hooks and aliases. If installation reports a conflict, resolve the integration with the owner.
See [local merge checks](docs/local-merge-checks.md) for setup, reports and individual exceptions.

1. Keep the full branch preflight and approval steps above. On the feature branch use
   `python scripts/check_test_cost.py --base main --json .test-cellxplorer/cost.json` to check
   committed changes. Add `--test <module-or-test-id>` for focused feedback.
2. From a clean checkout of local `main`, run **`git merge-checked <branch>`**. This command
   verifies the exact proposed commit in temporary clones. It accepts fast-forwards and
   conflict-free two-parent merges. Use `--spec NNN` for a numbered feature with no number in
   the branch or spec changes. Never split the same parent's cost across different IDs.
3. Keep new tests near 10 ms. The default limits are 100 ms per test and 2,000 ms per module.
   The initial parent allowance is 500 ms of cumulative additional work, including shared setup.
   The checker uses five measured runs after warm-up. Failures, timeouts, missing evidence,
   excessive costs and stale verification block the update. Only the owner can approve a
   measured exception. Do not waive a failure or change the policy to pass a check.
4. **After any rejection, run `git status` before retrying.** A direct merge may already have
   changed the working files or index even though `main` did not move. Preserve user edits,
   inspect the report and fix the source branch or obtain a specific owner decision. Never
   automatically reset or stash. Run the checked command again from a clean `main`.

## Feature specs and reviews

Implementation plans live in `docs/specs/`; review follow-ups live in `docs/specs/reviews/`.
See [`docs/specs/README.md`](docs/specs/README.md) for the full lifecycle.

Large cross-cutting features may use a non-implementable parent
`docs/specs/NNN-<name>.md` plus sequential implementable children
`docs/specs/NNN.S-<name>.md`. The parent and all of its children are one feature and therefore use
one shared feature branch. Read the parent before the assigned child, implement children
sequentially, and create a focused commit/pushed review checkpoint for each child before starting
the next. Do not merge the shared branch to `main` until the parent feature and its final
integration verification are complete. A child may refine but must not contradict decisions
locked by its parent. Child reviews preserve the full identifier:
`docs/specs/reviews/NNN.S-<name>-review.md`.

When the user provides a spec or review (typically from `%USERPROFILE%\\Downloads` or as a chat
attachment), **copy it into the repository immediately** — do not implement from the Downloads
path alone:

| Kind | Copy to |
|---|---|
| New or updated standalone/parent spec | `docs/specs/NNN-<name>.md` |
| New or updated child spec | `docs/specs/NNN.S-<name>.md` |
| Review / follow-up tasks | `docs/specs/reviews/NNN[.S]-<name>-review.md` |

Normalize Windows duplicate suffixes such as `(1)` to the canonical filename, update the spec index
in `docs/specs/README.md`, and add `Review document:` cross-links in the related spec. The
repository copy is the source of truth from then on.

When implementation for a numbered spec/child (or a review follow-up tranche named in the review
doc) is complete and preflight passes, **commit and push the feature branch to `origin` in the
same session**. The remote branch is what reviewers read; do not leave finished spec work
uncommitted or unpushed.

## Core data rules

- The user-facing scientific hierarchy is `Cell -> ordered SourceFiles`. A Cell is the primary
  object users select and analyze, and interruptions/restarts remain successive sources in that
  single Cell chain.
- The existing `Test` and `TestFile` tables are compatibility storage only. Every Cell uses exactly
  one internal Test row whose `TestFile.position` values store the source order. Do not expose Test
  names, selectors, cards, tails, or per-Test lifecycle behavior, and do not create another Test
  because a restart protocol differs.
- Multiple Tests per Cell were never an implemented, approved, or existing legacy state. Prevent a
  second Test row, treat any attempted creation as an invariant violation, and cover this with
  focused backend tests. Do not add migration, normalization, flattening, or preservation logic for
  a hypothetical multi-Test database.
- Continuation import, attach, reorder, detach, provenance, and monitoring are Cell-level. The final
  source in the Cell chain is the only tracked tail. Existing Test-level routes may remain only as
  internal compatibility wrappers while callers migrate.
- Source files stay at their original paths. The database stores paths and checksums; parsed raw and
  per-cycle data live in regenerable Parquet caches.
- Parser-derived metadata, source paths, checksums, and cycling data are read-only in the UI. Cell
  names and cell notes are user-editable.
- The complete parsed file header belongs to `SourceFile.header_meta`, one JSON document per source.
  `CellMetadata` holds Cell-level facts only: the curated header summary, user entries, and
  `override.*` values. Never expand a header into `CellMetadata` rows — it is both scientifically
  wrong for a multi-source Cell and the change that made large imports appear frozen. See
  `docs/agent-knowledge/state-and-performance.md`.
- Replicate groups are references to cells. Deleting one cell removes only that membership; a
  non-empty replicate group persists.
- Folders organize references to cells, replicate groups, and analyses. Moving or copying a folder
  reference must not duplicate scientific data.
- An analysis owns one shared sample set. Saved plots store plot configuration and per-plot
  visibility, not independent sample membership. Newly added analysis samples default to visible in
  existing saved plots; removed samples disappear from their thumbnails and restored state.
- Scientific calculations should be deterministic and live in backend services. Bump
  `CALC_VERSION` in `backend/app/config.py` when the meaning of cached derived data changes.

## Persistent user data

Stable user state defaults to `%USERPROFILE%\.cellxplorer`; Beta user state defaults to
`%USERPROFILE%\.cellxplorer-beta`; Alpha user state defaults to `%USERPROFILE%\.cellxplorer-alpha`.
`CELLXPLORER_DATA` overrides any root exactly:

- `cellxplorer.db`: canonical SQLite database
- `cache/`: versioned Parquet caches
- `imports/`: app-managed imported-file storage when used

Never clear, replace, seed, or migrate the user's real database unless the user explicitly asks.
Tests set `CELLXPLORER_DATA` to `.test-cellxplorer`, which is ignored by Git.

Production databases are versioned through the packaged migration registry under
`backend/app/migrations/`. Any persistent schema change needs a new forward-only revision and
focused data-preservation tests. Never edit a released migration. `Base.metadata.create_all()` is
still used by isolated tests and the `0001` historical baseline, not as a substitute for future
production migrations. See `docs/database-migrations.md`.

## Important locations

- `backend/app/models.py`: SQLAlchemy schema, including internal Test/TestFile compatibility storage
- `backend/app/routers/`: `/api` endpoints
- `backend/app/services/parsing.py`: shared source dispatch and the only direct NewareNDA integration
- `backend/app/services/canonical_cycling.py`: canonical raw cycling-data contract and validation
  (Spec 040.1); see `docs/agent-knowledge/canonical-cycling-data.md`
- `backend/app/services/source_format_errors.py`: format-neutral source-rejection error taxonomy
  every adapter's errors derive from (Spec 040.2)
- `backend/app/services/biologic_mpr.py`: independent BioLogic MPR reader with verified GCPL/CP/OCV layouts (Spec 041.1)
- `backend/app/services/biologic_gcpl.py`: direct GCPL-to-canonical cycling adapter (Spec 041.2)
- `backend/app/services/biologic_mpr_exploratory.py`: explicit permissive measurement-only fallback (Spec 084)
- `backend/app/services/exploratory_plotting.py`: native-clock and discontinuity handling for unverified curves
- `backend/app/services/biologic_cp_ocv.py`: CP/OCV voltage-curve adapter with current-polarity cycle inference
- `backend/app/services/neware_excel.py`: bounded structured Neware Excel metadata/raw mapping
- `backend/app/services/maccor_text.py` and `maccor_binary.py`: bounded Maccor text and native 4608 readers
- `backend/app/services/maccor_records.py`: Maccor Rec#/Cyc# text, CSV and Data worksheet reader
- `backend/app/services/maccor_metadata.py`: Maccor startup SCap and unit-labelled active mass
- `backend/app/services/maccor_cycling.py`: shared Maccor direction, counters and cycle completeness
- `backend/app/services/cache.py` and `calc.py`: cache and per-cycle derivations
- `backend/app/services/time_capacity_derived.py`: shared exact phase/capacity transforms and prepared-row contract (Spec 050.6)
- `backend/app/services/cache_maintenance.py`: cache budgets, inventory, cleanup, and warmup queue
- `backend/app/services/analysis_engine.py`: analysis computation
- `backend/app/services/continuations.py`: continuation compatibility inspection (Spec 034.2) and lifecycle submit validation helpers (Spec 034.3)
- `backend/app/services/cell_folder_watch.py`: continued-Cell folder discovery, candidate state, and deterministic append decisions (Spec 047.4)
- `backend/app/services/import_inspection.py`: bounded file inspection workers and immutable batch identity matching (Spec 035.7)
- `backend/app/services/import_file_hints.py`: optional concurrent header-only import-browser hints; never parses cycling rows or blocks file selection
- `backend/app/services/portable_analysis.py`: versioned single-HTML analysis export/import
- `frontend/src/pages/LibraryPage.tsx`: cell and replicate databases
- `frontend/src/pages/ProjectsPage.tsx`: folder tree and previews
- `frontend/src/pages/AnalysisPage.tsx`: route/override adapter for analysis editing
- `frontend/src/features/analyses/editor/AnalysisEditor.tsx`: single-analysis editor controller and composition
- `frontend/src/features/analyses/editor/artifacts/CacheWarmupCoordinator.tsx`: idle saved-plot cache preparation
- `frontend/src/api.ts`: typed frontend API client
- `packaging/`, `src-tauri/`, and `docs/windows-packaging.md`: Windows desktop packaging
- `docs/portable-analysis-html.md`: portable report format, security, and round-trip rules

## Maintained repository tree

This is the source-oriented repository map. It intentionally excludes generated dependencies and
outputs such as `node_modules/`, `frontend/dist/`, `build/`, `dist/`, `src-tauri/target/`,
`tmp/`, Python bytecode, and test application data.

```text
Cellxplorer/
├── backend/
│   ├── requirements.txt
│   ├── requirements-dev.txt        Development-only tools (coverage.py for the Spec 134 coverage guard)
│   └── app/
│       ├── main.py, config.py, db.py, models.py, responses.py
│       ├── mcp_guide.py            AI assistant working guide: connect instructions, get_working_guide, cellxplorer://guide (Spec 126.19)
│       ├── api_guard.py            Per-launch window token and Host check for the local API (Spec 126.14)
│       ├── assets/                 Bundled browser assets for portable reports; mcp_explainers.json, mcp_style_groups.json
│       │                           is generated from the frontend explainers (Spec 126.7)
│       ├── migrations/             Forward-only database migration registry and revisions;
│       │                           0008 adds the Cell-list covering index and its statistic (Spec 128);
│       │                           0009 the sample picker's covering expression index (Spec 128.1);
│       │                           0010 the activity index Analysis update notices read in order (Spec 138.5)
│       ├── routers/                FastAPI `/api` endpoint modules
│       │   ├── automation.py       Pause/resume for background automation
│       │   ├── import_search.py    Indexed discovery and root-management API (Spec 060)
│       │   ├── analysis_links.py   New-analysis links from other programs: read, locate, name check (Spec 139)
│       │   ├── plugins.py          Install, list and remove plugins (Spec 139)
│       │   ├── mcp.py              AI connection settings and bridge tool endpoints (Spec 126.1)
│       │   └── beta_bootstrap.py   Shared Beta/Alpha first-launch setup routes (Specs 022/053.3)
│       └── services/               Parsing, caches, calculations, analysis, imports, jobs
│           ├── analysis_usage.py   Destructive-removal impact preview for analyses/plots
│           ├── analysis_updates.py Durable adopted-source update notices and cheap readiness summaries
│           ├── beta_bootstrap.py   Shared Beta/Alpha first-launch library bootstrap (Specs 022/053.3)
│           ├── automation.py       Durable automation_paused_until helpers
│           ├── mcp_connector.py    AI connection state and connector file; client keys live in mcp_clients (Spec 126.1/126.14)
│           ├── mcp_clients.py      Named AI clients, hashed keys, revocation, internal test keys (Spec 126.14)
│           ├── mcp_access.py       Folder scope, hidden names and opt-in fields for what an AI client reaches (Spec 126.14)
│           ├── mcp_client_config.py Preview/write of the Claude Desktop and Codex configuration entries (Spec 126.14)
│           ├── mcp_client_test.py  Settings "Test": scripted bridge run (Spec 126.14)
│           ├── mcp_tools.py        MCP tool registry and get_library_info (Spec 126.1)
│           ├── mcp_read_tools.py   MCP find/inspect/list/saved-plot/cycle-value tools (Spec 126.2)
│           ├── mcp_cycles.py       Cycles settings model, quantity list, cycles_spec() and kept plot settings (Spec 126.2/126.6)
│           ├── mcp_discovery.py    MCP cell facts and filters, folder browsing, protocol memo, get_analysis (Spec 126.6)
│           ├── mcp_step_table.py   MCP get_step_table: one row per protocol step, stitched clock, C-rate (Spec 126.16)
│           ├── mcp_raw_data.py     MCP get_raw_data_file: separate low-priority build of a per-cell Parquet, reuse, cleanup (Spec 126.16)
│           ├── mcp_cycle_metrics.py MCP summary metrics and group comparison (Spec 126.7)
│           ├── mcp_explain.py     MCP explain_quantity over the generated explainer JSON (Spec 126.7)
│           ├── mcp_families.py     MCP Steps/DCIR/Chargeability/Rate capability settings, validation, values, find_dcir_pulses (Spec 126.8)
│           ├── mcp_time_capacity.py MCP Time/Capacity values: columnar curves, downsampling, duration/range facts (Spec 126.9)
│           ├── time_capacity_compute.py Shared Time/Capacity miss compute, overview and figure rows for routes and MCP (Spec 126.9)
│           ├── family_compute.py   Shared Steps/DCIR/Chargeability/Rate capability compute path for routes and MCP (Spec 126.8)
│           ├── mcp_tasks.py        AI tasks, revisions, action log, hold, notes, limits and tasks.json persistence (Spec 126.3/126.12)
│           ├── mcp_sent_record.py  Local record of what each AI result sent: sizes, names, counts, never values (Spec 126.12)
│           ├── mcp_changes.py      Create/change events for desktop notifications (Spec 126.12)
│           ├── mcp_sessions.py     In-memory bridge sessions, session grants and bulk guard (Spec 126.5)
│           ├── mcp_approvals.py    Approvals asked in the AI client, waiting calls and decisions (Specs 126.5/126.20)
│           ├── mcp_task_tools.py   Task, render_figure and save_as_new_analysis tools (Spec 126.3)
│           ├── mcp_sources.py      MCP list_sources, check/attach/merge/reorder continuations (Spec 126.17)
│           ├── mcp_file_inspect.py MCP opaque file_ref values and bounded file inspection (Spec 126.17)
│           ├── mcp_import_tools.py MCP check_files, import_cells, get_import_job (Spec 126.17)
│           ├── mcp_index_tools.py  MCP file-index status, search, add folder, refresh (Spec 126.17)
│           ├── cell_merge.py       Merge one Cell's sources onto another's chain; MCP and app route (Spec 126.17)
│           ├── mcp_style.py        FigureStyle model, Python ports of normalizePlotStyle/applyPlotStyleGroups (Spec 126.10)
│           ├── mcp_style_tools.py  set/get_figure_style, style presets, render_saved_plot (Spec 126.10)
│           ├── mcp_library_tools.py MCP add_plots_to_analysis, file_analysis, create_replicate_group, rename_cell and the export tools (Spec 126.11)
│           ├── mcp_analysis_tools.py MCP update_saved_plot, preview_analysis_deletion and always-asked, state-bound delete_analysis (Specs 126.18/126.19)
│           ├── mcp_exports.py      Task values as CSV/XLSX tables, units in headers (Spec 126.11)
│           ├── download_files.py   Never-overwriting write into the download folder plus Downloads history, shared by POST /downloads and MCP exports (Spec 126.11)
│           ├── replicate_groups.py Replicate-group creation rules shared by the route and the MCP tool (Spec 126.11)
│           ├── sample_folders.py   Analysis samples panel folders: keys, strip on deletion, portable remap, MCP names (Spec 133)
│           ├── mcp_render_queue.py Figure render queue, long-poll claim and render files (Spec 126.3)
│           ├── mcp_calls.py        In-flight tool calls: event channel, progress, cancel hooks (Spec 126.13)
│           ├── mcp_calc_jobs.py    Long task calculations as background jobs with a bounded wait (Spec 126.13)
│           ├── mcp_resources.py    cellxplorer:// resources served through the read tools (Spec 126.13)
│           ├── mcp_prompts.py      Four ready-made MCP prompts (Spec 126.13)
│           ├── cycle_sampling.py   Bounded original-row selection for time overviews and detail (Spec 135.2)
│           ├── cycles_compute.py   Cycles compute without an Analysis row, shared by route and MCP (Spec 126.2)
│           ├── chargeability.py    Semantic chargeability matching and curve extraction
│           ├── rate_capability.py  Rate-sweep recognition and CC capacity extraction
│           ├── canonical_cycling.py Canonical raw cycling-data contract/validation (Spec 040.1)
│           ├── time_capacity_derived.py Shared exact Time/Capacity transforms/prepared-row contract (Spec 050.6)
│           ├── incremental_build.py Grown Neware source built from its previous cache: path pointer, joint, record reads, fall-backs (Spec 132.4)
│           ├── analysis_family_workers.py Compact cross-family worker boundary and merge (Spec 050.23)
│           ├── time_capacity_workers.py Owner-resolved ordinary Time/Capacity execution and bounded pool (Spec 050.14)
│           ├── time_capacity_reusable.py Bounded immutable per-Cell navigation arrays (Spec 058)
│           ├── source_format_errors.py Format-neutral source-rejection error taxonomy (Spec 040.2)
│           ├── reader_identity.py  Science-equivalent reader-change registry and which reading each path uses (Spec 131.1)
│           ├── biologic_mpr.py    Independent BioLogic MPR reader with verified GCPL/CP/OCV layouts (Spec 041.1)
│           ├── biologic_gcpl.py   Direct BioLogic GCPL canonical mapper (Spec 041.2); gcpl23 adds display-only derived CV current (Spec 131)
│           ├── biologic_mpr_exploratory.py Per-source permissive measurement-only fallback (Spec 084)
│           ├── exploratory_plotting.py Native exploratory clocks and acquisition discontinuities
│           ├── biologic_cp_ocv.py BioLogic CP/OCV voltage curves and polarity cycle inference
│           ├── neware_excel.py     Structured Neware Excel raw parser (Spec 039.1)
│           ├── maccor_text.py      Maccor tab-separated record and reduced time-curve reader
│           ├── maccor_records.py   Maccor Rec#/Cyc# record and workbook reader
│           ├── maccor_binary.py    Maccor 4608 channel header and 264-byte record decoder
│           ├── maccor_cycling.py   Shared Maccor canonical record mapping
│           ├── import_inspection.py Bounded import inspection and identity snapshot helpers (Spec 035.7)
│           ├── import_file_hints.py Optional concurrent header-only import-browser hints
│           ├── import_search_catalog.py Disposable SQLite filename/metadata catalog (Spec 060); pooled connections and read cache (Spec 138.2)
│           ├── library_generation.py Commit counter plus database file state: when library read caches are stale (Spec 138.2 S5)
│           ├── import_search_filters.py Whole-catalog filters, current library snapshot and bounded regex (Spec 064)
│           ├── import_search_index.py Search preferences and cancellable scan coordination
│           ├── import_search_headers.py Bounded, independently killable header readers; threads per reader (Specs 097/127.1)
│           ├── header_io.py Header-only Windows fingerprint queries and buffered opening with portable fallbacks (Spec 098)
│           ├── range_reads.py      Read-through file object: tail in one request, merged prefetch, for ZIP headers over SMB (Spec 130)
│           ├── lean_reads.py       Source opens without CPython's extra handle query; identity from the open handle (Spec 132.1)
│           ├── import_search_live.py Bounded live roots, recovery and fallback scheduling (Spec 063)
│           ├── import_search_watch.py Stoppable recursive Windows change subscriptions (Spec 063)
│           ├── import_search_worker.py Spawned source discovery and header enrichment
│           ├── filesystem_cleanup.py Bounded strict cleanup for owned disposable trees
│           ├── analysis_links.py   Checking untrusted new-analysis links and finding their files (Spec 139)
│           ├── plugins.py          Plugin files: data only, checked format, stored in app_settings (Spec 139)
│           ├── deep_links.py       Bounded decoding shared by links from other programs (Spec 139)
│           ├── network_paths.py    Network-location classification (UNC, mapped drives) and its test seam (Spec 128)
│           ├── cloud_files.py      OneDrive/SharePoint online-only placeholder detection from stat attributes; Download without asking setting (Specs 129/131)
│           ├── power_state.py      Mains power, energy saver and processor idle: when background work may overlap (Spec 132.3)
│           ├── source_location.py  Stored location status and the stored stat that proves the registered file (Spec 131 review round 2)
│           ├── database_maintenance.py SQLite freelist VACUUM/incremental vacuum and list-index statistics (Spec 128)
│           ├── data_path_length.py Startup/Settings check that the data folder leaves room for the longest cache path (Spec 128)
│           ├── import_search_diagnostics.py Opt-in local JSONL scan tracing
│           ├── import_search_transport.py Atomic local scan-batch spool
│           ├── windows_known_folders.py  Windows Known Folder API with per-folder fallbacks (Spec 035.3)
│           ├── continuation_preview.py  Display-only stitched cycle inference for Spec 047 previews
│           ├── cell_folder_watch.py     Per-Cell continued-import folder tracking (Spec 047.4)
│           ├── time_capacity_profiling.py Opt-in aggregate diagnostics for Spec 050.4
│           ├── scientific_preparation.py
│           │                       Durable post-copy cache-preparation state
│           └── time_capacity_path.py
│                                   Indexed Time/Capacity raw planning and selective access (Spec 050.3)
├── frontend/
│   ├── package.json, vite.config.ts, tsconfig.json, index.html
│   ├── scripts/                    export_explainers.mjs (writes the MCP explainer JSON) and
│   │                               diagnostic_cycle_marks.mjs (detector runner for parity) (Spec 126.7);
│   │                               export_style_groups.mjs (style defaults/groups JSON and parity runner) (Spec 126.10);
│   │                               benchmark_plot_images.js (in-page saved-plot image timing and pixel parity) (Spec 132.5);
│   │                               benchmark_plot_navigation.js / _run.mjs (live-pan frame times in headless Edge) and
│   │                               benchmark_sample_panel_run.mjs (500-sample panel timing) (Spec 133)
│   ├── public/                     Static application assets, including whats-new/ MP4, poster and captions
│   ├── vendor/tabler-icons-react/   Pinned licensed subset of used icons and upstream SVG parity references
│   ├── src/
│   │   ├── main.tsx, App.tsx, app.css
│   │   ├── apiAuth.ts              Window-token header for every API request (Spec 126.14)
│   │   ├── bootBundlePolicy.ts     Boot bundle check vite build runs: no lazy-only chunk, at most 1.8 MB (Spec 138)
│   │   ├── preloadableLazy.tsx     Lazy component that renders directly once preloaded; mount-once-opened hook (Spec 138)
│   │   ├── analysisLink.ts         New-analysis link policy: files to import, sample order, failed files (Spec 139)
│   │   ├── closedDialogs.ts        Closed dialogs loaded lazily and preloaded at idle (Spec 138)
│   │   ├── api.ts                  Typed backend client
│   │   ├── components/             Reusable UI and analysis/cell components
│   │   │   ├── AiConnectionSettings.tsx  Settings → AI connection tab: access, clients, setup (Specs 126.1/126.14)
│   │   │   ├── DebouncedInputs.tsx, numericDraft.ts  Signed numeric drafts and finite commits (Spec 137)
│   │   │   ├── ActivityCenter.tsx   Updates notices and retained Processing job details
│   │   │   ├── AnalysisUpdateIndicator.tsx  Persistent unread badge and anchored notification bubble
│   │   │   ├── CellPreviewPlot.tsx Shared controls, legend, and Plotly surface for cell previews
│   │   │   ├── cellPreviewPlotModel.ts Shared voltage/capacity layouts, traces, and CE range
│   │   │   ├── ImportSourcePreview.tsx Staged source voltage and cycle preview
│   │   │   ├── MprReadStatus.tsx Persistent per-source MPR reading/interpretation status
│   │   │   ├── CellQuickPlot.tsx Cycle summaries and recorded-voltage fallback for zero-cycle Cells
│   │   │   ├── IndexedSourceSearch.tsx Virtualized indexed discovery in the import picker (Spec 060)
│   │   │   ├── IndexedSearchFilters.tsx Searchable filter sections and saved searches (Spec 064)
│   │   │   ├── SearchIndexProgress.tsx Shared discovery/header progress bar
│   │   │   ├── FileSearchSettings.tsx Chosen roots, indexing and refresh controls
│   │   │   ├── DesktopTitleBar.tsx Desktop caption controls after startup (Spec 135.2)
│   │   │   ├── NavigationWarmupDebugButton.tsx Temporary Cell-preparation progress/debug panel
│   │   │   ├── DestructiveImpactModal.tsx
│   │   │   ├── FolderTree.tsx
│   │   │   ├── PlaceInFoldersModal.tsx
│   │   │   ├── QuickSettingsMenu.tsx
│   │   │   ├── AppUpdateCoordinator.tsx
│   │   │   ├── LocalInstallerSettings.tsx Signed local update selection and verification (Spec 080)
│   │   │   ├── BetaBootstrapCoordinator.tsx Shared Beta/Alpha first-launch setup (Specs 022/053.3)
│   │   │   ├── WhatsNewCoordinator.tsx Startup gating, dismissal and lazy mounting of What's new
│   │   │   ├── ReleaseIntroduction.tsx Tide tour, performance, fixes and bundled search guide (Spec 135.3)
│   │   │   ├── releaseContent.ts, ReleaseExample.tsx, ReleaseTide.tsx Tour copy, synthetic examples and wave
│   │   │   ├── AppUpdateModal.tsx
│   │   │   ├── MergeCellModal.tsx   Merge another Cell into this one: preview, findings, uses (Spec 126.17)
│   │   │   ├── NewAnalysisFromCellsModal.tsx  Cell Database New analysis: name, create and open (Spec 129)
│   │   │   ├── SearchAttentionModal.tsx  Files a search location has not fully indexed, by reason (Spec 129)
│   │   │   ├── LinkedAnalysisModal.tsx  Confirm and create an analysis from another program's link (Spec 139)
│   │   │   ├── PluginSettings.tsx, PluginInstallModal.tsx  Installed plugins; confirm one from a link or file (Spec 139)
│   │   │   ├── OnlineOnlyDownload.tsx  Online-only cloud icon, download confirmation and its server-held Settings switch (Specs 129/131)
│   │   │   ├── ImportAddressBar.tsx  Load cells path editor (local draft) and end-keeping breadcrumb bar (Spec 131)
│   │   │   ├── FolderTrackingSettingsModal.tsx  Continued-Cell folder tracking settings (Spec 047.4)
│   │   │   └── ImportProgressPanel.tsx  Staged import scan, inspection, and registration progress (Spec 035.6)
│   │   ├── features/               Feature-owned frontend modules
│   │   │   ├── mcp/                AI figure render host, queue loop, AI activity policy; Watch panel, watch figure,
│   │   │   │                       task copy and visibility policy (Specs 126.3/126.12)
│   │   │   │                       and AiSessions.tsx sessions, grants and Revoke (Specs 126.5/126.20); mcpAccessPolicy.ts (Spec 126.14); mcpConnectPolicy.ts (choice list and default connection name, Spec 126.16);
│   │   │   │                       AiHelp.tsx and mcpHelpContent.ts, the "How it works" help of Settings → AI connection (Spec 126.15);
│   │   │   │                       mcpAxisRange.ts, points a drawn figure leaves outside a manual axis range (Spec 126.18);
│   │   │   │                       McpRenderHost.tsx watcher and lazy McpRenderRuntime.ts drawing, mcpQueryKeys.ts (Spec 138)
│   │   │   └── analyses/
│   │   │       ├── database/       Analysis Database collection and preview workflow
│   │   │       ├── editor/
│   │   │       │   ├── AnalysisEditor.tsx  Single-analysis editor controller and composition
│   │   │       │   ├── RetainedAnalysisPanel.tsx  Frozen family views and bounded idle preparation
│   │   │       │   ├── artifacts/  Saved previews, artifacts, draft cards, and cache warmup;
│   │   │       │   │               SavedPlotsPanel.tsx (scrolling list, selection, batch actions),
│   │   │       │   │               ApplyStyleToPlotsModal.tsx, BatchImageExportModal.tsx and
│   │   │       │   │               savedPlotExportSource.ts (headless export figures) (Spec 125);
│   │   │       │   │               plotImages.ts (portable SVG and thumbnails), fastPlotFrame.ts and
│   │   │       │   │               fastPlotImages.ts (frame-and-place fast path for points, lines and
│   │   │       │   │               points, and per-point looks) (Specs 132.3/132.5), hoverThumbnail.ts
│   │   │       │   │               (hover thumbnail made on first hover) and thumbnailMemory.ts (last
│   │   │       │   │               image a card showed, for the waiting look) (Spec 132.6);
│   │   │       │   │               warmupSchedule.ts (cache preparation timer that stops on an empty queue, Spec 138.5)
│   │   │       │   ├── families/   Analysis-family adapters and diagnostic-cycle policy
│   │   │       │   │   ├── time-capacity/ Time/Capacity navigation includes
│   │   │       │   │   │                   timeCapacityWarmupPolicy.ts and
│   │   │       │   │   │                   useTimeCapacityProgressiveWarmup.ts (Spec 058)
│   │   │       │   │   │                   timeCapacityWarmupDebug.ts (temporary diagnostics)
│   │   │       │   │   │                   timeCapacityRefinementReveal.ts (bounded rendered-frame crossfade)
│   │   │       │   │   │                   timeCapacityDefaultWindow.ts (one-request default window, Spec 122)
│   │   │       │   │   │                   timeCapacityBalanceStop.ts and BalanceEndNotice.tsx (balance end, Spec 123)
│   │   │       │   │   │                   timeCapacityZoomScope.ts (samples that reset zoom memory, Spec 123)
│   │   │       │   │   │                   timeCapacityDerivedCurrent.ts (CV current origin label and units, Spec 131)
│   │   │       │   │   │                   timeCapacityPanMargin.ts (Continuous time pan margin, Spec 133)
│   │   │       │   │   │                   displayQuality.ts, useDisplayQuality.ts and timeZoomMotion.ts (Spec 135.2)
│   │   │       │   │   └── dcir/  DCIR card and policies, including dcirUnitPolicy.ts (mΩ/Ω display, Spec 123)
│   │   │       │   ├── plotting/   Shared plot presentation, export, runtime, and style modules,
│   │   │       │   │               including plotEntrance.ts (first-draw entrance, Spec 122)
│   │   │       │   │               and plotWarmup.ts (idle WebGL shader warm-up, Spec 122),
│   │   │       │   │                colorSlots.ts (palette position owned by each sample),
│   │   │       │   │                seriesBaseStyle.ts (the only default-style resolver) and
│   │   │       │   │                seriesEditorModel.ts (Series appearance rows) (Spec 120),
│   │   │       │   │                zoomArmLatch.ts (user-zoom pointer latch), plotEquations.ts and
│   │   │       │   │                PlotEquationView.tsx (element-built MathML explainers) (Spec 123),
│   │   │       │   │                plotStyleGroups.ts and PlotStyleGroupPicker.tsx (style groups),
│   │   │       │   │                ImageExportControls.tsx (shared export controls), imageSizeLimits.ts
│   │   │       │   │                (canvas limits) and storedZip.ts (in-app ZIP writer) (Spec 125),
│   │   │       │   │                plotToolbar.ts/usePlotToolbar.ts (one toolbar), zoomMemory.ts (remembered
│   │   │       │   │                zoom), plotNavigation.ts/plotNavigationRuntime.ts (live pan, wheel and box zoom) and
│   │   │       │   │                plotEditTargets.ts/plotEditRuntime.ts/usePlotEditing.ts (double-click to edit) (Spec 133)
│   │   │       │   ├── SourceAvailabilityNotices.tsx  One header notice per kind for offline, changed, not-prepared and archived Cells (Spec 131)
│   │   │       │   ├── SampleFolderRows.tsx  Analysis samples folder header, drag rows and lazy row drawing (Spec 133)
│   │   │       │   ├── SamplePanelControls.tsx  Samples header search (icon that opens a field over the buttons) and order menu (Spec 133)
│   │   │       │   ├── policies/   Analysis draft, plot, visibility, multi-source, and sample-picker policies;
│   │   │       │   │                sourceAvailabilityNotice.ts (groups those badges by kind and Cell, Spec 131),
│   │   │       │   │                analysisPersistGuard.ts (expected_modified_at save guard and reload decision, Spec 126.11),
│   │   │       │   │                analysisSpecLifecycle.ts (editor edits, saves and dead-group cleanup) (Spec 120),
│   │   │       │   │                savedPlotSelection.ts and savedPlotStyleBatch.ts (Spec 125),
│   │   │       │   │                cellPickerColumns.ts (Cell adder Columns menu and Added column) and
│   │   │       │   │                sampleFolders.ts (folder layout and every move, pure) (Spec 133)
│   │   │       │   ├── protocol/   Protocol selection, normalization, and read-only structure views
│   │   │       │   ├── portable/   Portable report estimate, preflight, export, and share flow
│   │   │       │   ├── recognition/ Recognition job progress hooks and presentation
│   │   │       │   └── performance/ Time/Capacity opt-in interaction profiling
│   │   │       └── workspace/      Analysis tabs, mounted editors, and query-cache policy;
│   │   │                           tabPointerDrag.ts (one set of window listeners, one measure per tab, Spec 138.5)
│   │   ├── appChannel.ts           Stable/Beta/Alpha channel branding (Specs 021/053.1)
│   │   ├── whatsNew.ts             Channel-scoped feature announcement and release eligibility policy
│   │   ├── appUpdater.ts           App update state, Tauri commands, dev mock (Spec 018)
│   │   ├── updateNotifications.ts  Native Windows update notification adapter (Spec 020)
│   │   ├── analysisCellPreviewPolicy.ts Cycle preview range navigation policy
│   │   ├── importFilePickerPolicy.ts Import-browser metadata filters and sorting policy
│   │   ├── mprReadMode.ts          Per-source Safe/Permissive selection and mixed-mode inspection
│   │   ├── mprWarningExample.ts    Original-record and reason formatting for MPR diagnostics
│   │   ├── importSearch.ts          Indexed search result contract and staging policy
│   │   ├── importBrowserSelection.ts Pure folder/file row and range-selection policy (Spec 035.1)
│   │   ├── importPathBreadcrumbs.ts  Windows path parsing and edit-mode policy (Spec 035.2)
│   │   ├── importFolderHistory.ts  Successful-folder Back/Forward navigation for the import picker (Specs 088/131)
│   │   ├── importPathDisplay.ts    End-of-path folding, character budget and caret-at-end policy (Spec 131)
│   │   ├── importRememberedFolder.ts  Unreachable remembered-folder notice wording; start-folder fall-back/retry (Specs 129/129.1)
│   │   ├── importReviewPolicy.ts     Review panel's running count and files-checked-at-Continue note (Spec 129.1)
│   │   ├── importListingPolicy.ts    Draws only the requested folder's listing while the next loads (Spec 129)
│   │   ├── importReviewConflicts.ts  Import-review duplicate/conflict labels and one-click removal (Spec 129)
│   │   ├── cloudFiles.ts           Online-only file labels and download-size confirmation (Spec 129)
│   │   ├── searchAttention.ts      Attention reasons, explanations and Retry policy for search locations (Spec 129)
│   │   ├── importProgress.ts         Truthful staged import progress policy (Spec 035.6)
│   │   ├── notificationPreferences.ts  Independent notification preferences and native batch baseline
│   │   ├── aiChangeNotifications.ts    Native Windows AI-change notification adapter (Spec 126.12)
│   │   ├── analysisUpdateNotifications.ts  Desktop data-update toast and activation bridge
│   │   ├── activityAcknowledgement.ts  Unseen Processing failures per library and job start (Spec 137)
│   │   ├── analysisUpdateNoticePolicy.ts  Database-scoped update acknowledgement and counts
│   │   ├── useImportJobProgress.ts   Tokenized staged import progress polling (Spec 035.6)
│   │   ├── useFocusAfterRemoval.ts   Focus the next import review card after its X, kept until applied (Spec 131 F2)
│   │   ├── cellMergePolicy.ts        Merge-cell choices, confirmation state and wording (Spec 126.17)
│   │   ├── cellAnalysisCreate.ts     New-analysis name and sample order from a Cell selection (Spec 129)
│   │   ├── continuationPolicy.ts     Continuation ordering, findings, and submission policy
│   │   ├── continuedImportWorkspacePolicy.ts  Continued-import workspace projection and source identity policy (Spec 047)
│   │   ├── continuedImportPreviewPolicy.ts  Combined continuation preview request/trace policy (Spec 047.2)
│   │   ├── folderTrackingPolicy.ts      Continued-Cell folder watch eligibility and matching policy (Spec 047.4)
│   │   ├── librarySelectionScope.ts  Page-versus-result selection policy (Spec 035.12)
│   │   ├── cellMetadataDisplay.ts  Cell-level metadata display filter (hides raw/override keys)
│   │   ├── destructiveImpact.ts    Stable callbacks for deferred destructive confirmations
│   │   ├── folderPlacement.ts      Pure placement-picker state (additive folder dialog)
│   │   └── pages/                  Inbox, Library, Projects, Analysis, Settings views
│   └── tests/                      TypeScript policy, trace-renderer and Plot visibility-lifecycle regressions;
│                                   support/testBundle.ts bundles app modules once with Rolldown and caches them by input hash (Spec 134);
│                                   mantineCascadeLayer.test.ts keeps Mantine in its cascade layer (Spec 129.1);
│                                   importAddressBar.test.ts (key presses never re-render the picker), sourceAvailabilityNotice.test.ts,
│                                   timeCapacityDerivedCurrent.test.ts and importNoticeColors.test.ts (Spec 131);
│                                   fastPlotFrame.test.ts (which traces the fast image path reduces and splits, Specs 132.3/132.5);
│                                   thumbnailMemory.test.ts (bounded last-shown thumbnails, Spec 132.6);
│                                   cellPickerColumns, plotToolbar, plotNavigation, plotEditTargets, sampleFolders and
│                                   sampleRowDrawing tests (Spec 133)
│                                   displayQuality.test.ts (device tiers, budget and box zoom, Spec 135.2)
│                                   bootBundlePolicy.test.ts and preloadableLazy.test.ts (Spec 138)
│                                   cellAnalysisCreate.test.ts (new analyses from Cells, imports and links, Specs 129/139)
│                                   tabPointerDrag.test.ts, warmupSchedule.test.ts, cacheWarmupCoordinator.test.ts and
│                                   downloadProgressBatcher.test.ts (Spec 138.5)
├── tests/                          Python backend and domain tests
│   ├── test_time_budget.json       Per-test (100 ms) and per-module (2 s) time budget and its justified exceptions (Spec 134)
│   ├── biologic_mpr_fixture.py     Synthetic BioLogic MPR/GCPL byte fixtures (Specs 041.1/041.2)
│   ├── golden_analysis_support.py  Golden corpus harness, comparator, fixture installer
│   ├── test_golden_approval_checkpoints.py  Fail-closed scientific/privacy approval checks
│   ├── test_golden_analysis.py     Full-source golden analysis regression tests
│   ├── fixtures/
│   │   ├── mcp_diagnostic_series.json  Synthetic series for the detector/Python-twin parity test (Spec 126.7)
│   │   ├── golden_analysis/        Committed Neware sources + specs + expected JSON (Spec 015)
│   │   └── rate_capability_corpus.json  Synthetic positive/negative protocol families
│   ├── test_analysis_usage.py      Impact preview for cell/group removal
│   ├── test_analysis_updates.py    Durable update batching, counts and preparation-state regressions
│   ├── test_automation.py          Automation pause endpoint and source-monitor skip
│   ├── test_mcp_connector.py       AI connection token file, endpoints, bridge and CORS (Spec 126.1)
│   ├── test_mcp_read_tools.py      MCP read tools, route parity and privacy (Spec 126.2)
│   ├── test_mcp_tasks.py           MCP tasks, render queue, saving and app routes (Spec 126.3)
│   ├── test_mcp_approvals.py       MCP policies, approvals, session grants and bulk guard (Spec 126.5)
│   ├── test_mcp_discovery.py       MCP metadata search, folders, protocol, get_analysis, start from analysis (Spec 126.6)
│   ├── test_mcp_cycles_completion.py MCP Cycles settings, diagnostics, metrics, comparison, explainers (Spec 126.7)
│   ├── test_mcp_figure_style.py    MCP figure style, presets, frontend parity, saved-plot redraw (Spec 126.10)
│   ├── test_mcp_library_changes.py MCP library changes and exports, plus the PUT /analyses write guard (Spec 126.11)
│   ├── test_mcp_visibility.py      MCP hold/hand back, notes, what was sent, change events, task persistence (Spec 126.12)
│   ├── test_mcp_protocol.py        MCP call events, elicitation, cancellation, calc jobs, resources, prompts (Spec 126.13)
│   ├── test_mcp_access_guard.py    Window token, Host check, client keys, Test runner, client config files (Spec 126.14)
│   ├── test_mcp_access_scope.py    Folder scope, hidden names, opt-in fields across every AI path (Spec 126.14)
│   ├── test_mcp_question_set.py    The 21-question set against the tools over the golden fixtures, generated doc, help numbers (Spec 126.15)
│   ├── test_mcp_bridge_protocol.py Concurrent bridge, elicitation, progress, cancel, EOF shutdown and a source-run smoke (Spec 126.13)
│   ├── test_mcp_family_tasks.py    MCP multi-plot tasks, family settings, parity, values, find_dcir_pulses (Spec 126.8)
│   ├── test_mcp_time_capacity.py   MCP Time/Capacity settings, parity, downsampling, figure gate, provenance (Spec 126.9)
│   ├── test_mcp_review2_privacy.py Review 2: hidden names, source labels, figure scope (Spec 126)
│   ├── test_mcp_review2_science.py Review 2: metrics settings, export markers, thinning, group oracle (Spec 126)
│   ├── test_mcp_review2_golden.py  Review 2: Time/Capacity values against exact golden rows (Spec 126)
│   ├── test_mcp_review2_editor.py  Review 2: Recompute compare-and-swap (Spec 126)
│   ├── test_mcp_review3_privacy.py Review 3: badge source labels, task-figure ownership, export names (Spec 126)
│   ├── test_mcp_review3_timecap.py Review 3: Time/Capacity total point budget, exact pass, cache (Spec 126)
│   ├── test_mcp_review3_approvals.py Review 3: timed-out waits, task revision during approval (Spec 126)
│   ├── test_mcp_review4.py         Review 4: Time/Capacity cache never freezes badges, export point budget (Spec 126)
│   ├── test_mcp_review6.py         Review 6: truthful Time/Capacity series cap; capped exports refused (Spec 126)
│   ├── test_mcp_qualification_fixes.py Defects found while qualifying on the installed test build (Spec 126)
│   ├── test_mcp_sources_imports.py MCP paths, file index, imports, continuations, merge (Spec 126.17)
│   ├── test_mcp_sources_e2e.py     MCP imports, attach, reorder, merge, privacy and prechecks with real golden files (Spec 126.17)
│   ├── test_mcp_sources_review2.py MCP network-path, precheck, index-search privacy, import-token and merge regressions (Spec 126.17 review 2)
│   ├── test_mcp_sources_review3.py MCP restart job-ID reuse, mixed-slash network paths, unseen findings and preparation-wait regressions (Spec 126.17 review 3)
│   ├── test_mcp_sources_review4.py MCP memo-only prechecks, post-wait refresh, call deadline, card findings and folder-reference regressions (Spec 126.17 review 4)
│   ├── test_mcp_sources_review5.py MCP client-prompt, late-attach, hidden-name reason and memo-only header regressions (Spec 126.17 review 5)
│   ├── test_mcp_sources_review6.py MCP attach pre-commit writes, late add_index_folder and app-attach callback regressions (Spec 126.17 review 6)
│   ├── test_mcp_sources_notes.py   Merge keeps or appends notes instead of refusing; AI import fills notes from Remarks (Spec 126.17 Amendment 1)
│   ├── test_mcp_saved_analysis.py  CE legend keys, update_saved_plot, analysis deletion, out-of-range reports (Spec 126.18)
│   ├── mcp_client_answer.py        Test helper: tool calls from an asking client, answered as the scientist would (Spec 126.20)
│   ├── mcp_test_server.py          Real MCP server with serial plot scheduling for connector integration tests (Spec 134.4)
│   ├── test_mcp_client_approvals.py Working guide, questions only in the client, refusals, script bridges, state binding, dismiss (Specs 126.19/126.20)
│   ├── test_mcp_bulk_raw.py        MCP batch plots/quantities/style, thresholds, step table, raw data file and its load rules (Spec 126.16)
│   ├── test_mcp_family_golden_parity.py MCP family values against the routes on the golden corpus (Spec 126.8)
│   ├── test_chargeability.py       Formula matching and raw-curve scientific tests
│   ├── test_rate_capability.py     Sweep, CC-only, and common-rate normalization tests
│   ├── test_neware_excel.py         Structured Neware Excel parser and analysis integration tests (Specs 039.1/039.4)
│   ├── test_maccor_text.py          Maccor discovery, record semantics and cache regressions
│   ├── test_maccor_binary.py        Synthetic Maccor hardware, record and admission regressions
│   ├── test_canonical_cycling.py    Canonical raw cycling-data contract/validation tests (Spec 040.1)
│   ├── test_import_file_hints.py    Optional header-only import-browser hint tests
│   ├── test_import_search.py        Catalog, worker lifecycle, freshness and recovery tests (Spec 060)
│   ├── test_import_search_filters.py Global filters, source facts, relationships, presets and regex limits (Spec 064)
│   ├── import_search_parity_support.py Synthetic corpus and normalized catalog snapshot for indexing parity (Spec 127)
│   ├── test_import_search_parity.py Catalog parity with the pre-Spec-127 snapshot in fixtures/import_search_parity_expected.json
│   ├── test_import_search_batching.py Short candidate snapshot, batched header publication, cancellation parity (Spec 127)
│   ├── test_import_search_header_pool.py Several headers in flight per reader process, per-file blame (Spec 127.1)
│   ├── test_filesystem_cleanup.py Readonly, transient and persistent cleanup cases
│   ├── test_start_webapp.py Native occupied-port and decline behavior
│   ├── test_import_search_diagnostics.py Local trace isolation and metadata omission
│   ├── test_import_search_headers.py Bounded reader deadlines, crash isolation and cancellation
│   ├── test_header_io.py Header I/O fallbacks, source-change guards and resource ownership
│   ├── test_range_reads.py         Read-through reader, `.ndax` header parity and read-request counts (Spec 130 B)
│   ├── test_lean_reads.py          Lean opens: identity equals stat, same bytes and errors, one open per copy and preview (Spec 132.1)
│   ├── test_check_and_update.py    Check copy reused by the update, size-and-date skip, held-copy budget, once-per-job plot queue (Spec 132.2);
│   │                               share checks per file, updates while copying, takeover of the scheduled check (Spec 132.3)
│   ├── test_hover_thumbnail_routes.py Hover thumbnail on first hover, stale thumbnails, row-only prepared state (Spec 132.6)
│   ├── test_incremental_cache.py   Incremental build of a grown source equals a full rebuild byte for byte; every fall-back (Spec 132.4)
│   ├── test_sample_running_backend.py The running-backend sampler summarises code locations only (Spec 132.1)
│   ├── test_workbook_index.py      One open per indexed workbook: opens/requests before and after, parity gate (Spec 130 C)
│   ├── test_benchmark_network_reads.py The network-read benchmark stays read-only, private and disposable (Spec 130 A1)
│   ├── test_network_import.py      Network registration pool, hash-before-write, staged cache builds, inspection reuse (Spec 128);
│   │                               folder resolver, parse workers, inspection copy pool and trust (Spec 128.2)
│   ├── test_cell_picker_columns.py Cell adder optional columns: values, batched queries, no header reads (Spec 133)
│   ├── test_sample_folders.py      Sample folders: storage, deletion strip, portable remap, MCP names, cache identity (Spec 133)
│   ├── test_analysis_compute_speed.py Column-wise cycle energy, one-source stitch and one selection walk equal the originals (Spec 138 D5)
│   ├── test_parsing_compute_speed.py Maccor chunk and duration fast paths, columnar phase capacity, first cycles, search header reads (Spec 138.1)
│   ├── test_import_search_speed.py Parallel network discovery, catalog writes and pooling, library snapshot reuse, page-only query paths (Spec 138.2)
│   ├── test_workbook_archive_metadata.py Search-only Excel header read from the open archive equals calamine; every unsure case falls back (Spec 138.2 S3)
│   ├── test_folder_watch_speed.py Folder watching: one listing per folder, joined paths equal resolve(), names filtered first (Spec 138.2 S6)
│   ├── test_idle_work.py           Idle search and source monitors read and commit nothing; pause wakes them; job item index (Spec 138.5)
│   ├── test_mcp_speed.py           AI connection: technique from the covering index, bulk loads, one serialisation, access policy cache (Spec 138.4)
│   ├── test_library_database.py    Cell-list query parity, covering-index plans, migrations 0008/0009, picker tail mtimes, freelist maintenance (Specs 128/128.1)
│   ├── test_data_path_length.py    Data-folder path-length check and the test runner's short data root (Spec 128)
│   ├── test_cloud_files.py         Online-only placeholders: no reads in indexing, hints, listing or source checks (Spec 129)
│   ├── test_online_only_downloads.py No silent downloads of online-only files: shared guard, server setting, MCP refusals (Spec 131)
│   ├── test_import_search_damaged.py Damaged versus unreadable search files: failure kinds, catalog groups, attention count (Spec 131)
│   ├── test_biologic_cv_current.py  Derived CV current rule, 217/219-like landmarks, trace, export and MCP origin (Spec 131)
│   ├── test_compare_eclab_cv_current.py EC-Lab comparison script against a synthetic export (Spec 131)
│   ├── test_import_search_startup.py Startup scan reuse, fake clock and watcher, counted local discovery (Spec 137)
│   ├── test_import_search_live.py   Native changes, safe deltas, fallback and interval gates (Spec 063)
│   ├── test_biologic_mpr.py          Independent BioLogic MPR reader tests (Spec 041.1)
│   ├── test_biologic_gcpl.py         BioLogic GCPL canonical mapping tests (Spec 041.2)
│   ├── test_biologic_cp_ocv.py       BioLogic CP/OCV curve and cycle-inference tests
│   ├── test_biologic_metadata.py     BioLogic GCPL settings/log/protocol tests (Spec 041.3)
│   ├── test_biologic_closure.py       Synthetic MPR/cache/analysis closure regressions (Spec 041.6)
│   ├── test_parser_dispatch.py     Format-neutral dispatch and adapter-identity tests (Spec 040.2)
│   ├── test_source_format_errors.py Format-neutral source-rejection error-taxonomy tests (Spec 040.2)
│   ├── test_parser_identity.py     Per-source parser identity grammar and cache-invalidation tests (Spec 040.3)
│   ├── test_reader_identity.py     Science-equivalent change registry, composite identities, synthetic Neware fallback (Spec 131.1)
│   ├── test_mixed_parser_integration.py  Real mixed binary/Excel Cell chain through cache/stitch/
│   │                                analysis_engine/Parent-034-guard/cache-key resolution (Spec 040.5)
│   ├── test_rate_capability_corpus.py  End-to-end synthetic detector corpus
│   ├── test_raw_cache_layout.py    Versioned raw row-group/index and selective-read tests (Spec 050.2)
│   ├── test_cycle_sampling.py      Time display sampling, fallback and point budget (Spec 135.2)
│   ├── test_time_capacity_path.py  Indexed Time/Capacity planning and selective-read tests (Spec 050.3)
│   ├── test_time_capacity_plan_memo.py Bounded source-plan reuse and live invalidation (Spec 059)
│   ├── test_downsample_indices.py Exact extrema/index parity for batched downsampling (Spec 059)
│   ├── test_scientific_preparation.py Post-copy and manual cache-preparation tests
│   ├── test_windows_known_folders.py Known Folder resolver and quick-access fallback tests (Spec 035.3)
│   ├── test_stitch.py              Dense multi-source cycle/raw stitching (Spec 034.1)
│   ├── test_continuations.py       Continuation inspect, ordering, and lifecycle validation (Specs 034.2/034.3)
│   ├── test_app_channels.py        Stable/Beta/Alpha identity and build contract tests (Specs 021/053.1)
│   ├── test_installation_process_scope.py  PowerShell install-root ownership contract tests (Spec 054.1)
│   ├── test_alpha_bootstrap.py     Alpha Stable/Beta copy and isolation tests (Spec 053.3)
│   ├── test_build_alpha_icons.py   Alpha icon determinism and frame contract tests (Spec 053.1)
│   ├── test_check_versions_script.py Version declaration consistency checker tests
│   ├── test_bump_version_script.py   Version bump script tests
│   ├── test_updater_configuration.py  Read-only Tauri updater config and wiring checks
│   ├── test_update_recovery_fixture.py  Relay fixture synchronization, locks, fixed deadlines and failure cleanup
│   ├── test_release_notes_script.py Release-note parser tests (Spec 019)
│   ├── test_release_tag_script.py  Exact Stable/Beta/Alpha tag parser tests
│   ├── test_release_workflow.py    Release/channel workflow contract tests
│   ├── test_docs_only_changes.py   Documentation-only pushes and release reuse across them (Spec 134 I)
│   ├── test_preflight_script.py    Preflight command unit tests
│   ├── test_preflight_lock.py      Machine-wide preflight lock: wait message, inheritance, release (Spec 134 H)
│   ├── test_merge_gate.py          Test selection, timing scores and authorization rules (Spec 134.5)
│   ├── test_cost_policy.json       Cumulative spec allowance and deadlines for the local merge check
│   ├── synthetic_neware.py         Tiny synthetic Neware .ndax writer for tests needing any valid source (Spec 134 D)
│   ├── db_template.py              SQLite schema, populated library and parsed cache copies for isolated tests (Specs 134 C / 134.4)
│   ├── cache_assets.py             Private copies of verified synthetic and real cache inputs shared within one test run (Spec 134.4)
│   ├── reference_assets.py         Verified canonical test inputs, 30-cycle selection and private per-key publication (Spec 134.2)
│   ├── test_reference_assets.py    Asset isolation, invalidation, recovery and concurrent publication
│   ├── header_reader_doubles.py    Light header-reader doubles the import-search tests spawn (Spec 134 E)
│   ├── test_synthetic_neware.py    The synthetic writer parses to the planned rows, cycles and header (Spec 134 D)
│   ├── test_profile_test_suite.py  Exhaustive profiler regression tests (Spec 048.2)
│   ├── test_profile_analysis_families.py Cross-family route profiler contract tests (Spec 050.17)
│   ├── test_time_capacity_profiling.py Opt-in Time/Capacity diagnostics tests (Spec 050.4)
│   ├── test_analysis_family_workers.py Cross-family worker jobs (Spec 050.23); plugins and new-analysis links (Spec 139)
│   ├── test_time_capacity_workers.py Ordinary Time/Capacity worker-boundary and gate tests (Spec 050.14)
│   ├── test_time_capacity_reusable.py Reusable-array parity, identity, safety, and bounds (Spec 058)
│   ├── test_time_capacity_ablation.py  Spec 050.13 ablation/parity contract tests
│   └── test_benchmark_test_runners.py Persistent-runner isolation tests (Spec 048.2)
├── docs/
│   ├── biologic-mpr-format.md      Independent MPR binary-format notebook (Spec 041.1)
│   ├── mcp-feature-map.md          AI connection (MCP) feature checklist (Spec 126)
│   ├── mcp-question-set.md/.json   20 scientist questions with checked answers; the doc is generated from the JSON (Spec 126.15)
│   ├── plugins.md                  Plugin file format for authors of other programs (Spec 139)
│   ├── specs/                      Numbered feature specs (`NNN-*.md`) and `reviews/` follow-ups
│   └── agent-knowledge/            Durable architecture and change playbooks
│       ├── chargeability-analysis.md
│       ├── rate-capability-analysis.md
│       ├── scientific-regression-testing.md
│       ├── fast-tests.md            How the suite stays fast: workers, shared fixtures, budget (Spec 134)
│       └── visual-style-guide.md
├── scripts/                        Development and Windows build launchers
│   ├── build_beta_icons.py         Derive Beta icon assets from Stable source art (Spec 021)
│   ├── build_alpha_icons.py        Derive Alpha icon assets from Stable source art (Spec 053.1)
│   ├── build_installer_helper.py   Build/digest the candidate-owned windowless installer helper (Spec 075.1)
│   ├── audit_backend_bundle.py     Complete frozen payload inventory and runtime-only gate (Spec 075.2)
│   ├── verify_packaged_science.py  Frozen/source parser, cycles, Parquet and asset parity (Spec 075.2)
│   ├── check_installer_helper.py   Disposable NSIS helper hash/pinning fixtures (Spec 075.1)
│   ├── installer_helper/           Small Rust GUI helper and native argv/process-isolation tests (Spec 075.1)
│   ├── build_golden_analysis_corpus.py  Export/refresh-expected/verify golden corpus (Spec 015)
│   ├── benchmark_test_runners.py  Diagnostic A/B/C backend runner benchmark (Spec 048.2)
│   ├── check_versions.py           Read-only version declaration consistency check
│   ├── check_local_installer.py    Signed harmless local-update verifier fixtures; never installs
│   ├── check_mcp_question_set.py   Runs docs/mcp-question-set.json in-process over the golden library; renders the doc (Spec 126.15)
│   ├── bump_version.py             Synchronized SemVer bump + CHANGELOG prepend
│   ├── preflight.py                Routine local verification and fresh --full review/CI checks
│   ├── check_test_cost.py          Local comparison of committed revisions using the unified runner
│   ├── test_cost_policy.py         Test selection, budgets and deterministic scoring
│   ├── merge_checked.py            Installer and git merge-checked command for .githooks/reference-transaction
│   ├── verify_merge_gate.py        Disposable-repository acceptance checks for local merges
│   ├── preflight_evidence.py       Local input fingerprints and evidence from one complete pass (Spec 134)
│   ├── preflight_lock.py           One full preflight at a time on a machine; preflight and the bare runner wait (Spec 134 H)
│   ├── node_test_reporter.mjs      Per-file JSON-lines results when frontend files share a Node process (Spec 134)
│   ├── profile_raw_cache_layout.py Diagnostic raw Parquet row-group benchmark (Spec 050.2)
│   ├── profile_analysis_family_concurrency.py Five-family S1/P4/P8 route benchmark (Spec 050.23)
│   ├── profile_analysis_families.py Cross-family production-route profiler (Spec 050.17)
│   ├── profile_test_suite.py       Exhaustive backend/frontend timing profiler (Spec 048.2)
│   ├── tabler_subset.mjs           Generate/check used icon inventory and pinned source hashes
│   ├── verify_tabler_subset.mjs    Check every subset icon against upstream SVG references
│   ├── summarize_native_timings.py Read worker-measured native matrix phase markers
│   ├── profile_time_capacity_refinement.py Focused adaptive-refinement S25 measurement (Spec 050.15)
│   ├── profile_import_search.py     Disposable indexed-search catalog benchmark (Spec 060)
│   ├── benchmark_index_headers.py   Read-only real-folder serial/parallel parity and rescan benchmark
│   ├── benchmark_header_pass.py     Disposable local header pass with a simulated search refresh (Spec 127)
│   ├── profile_network_import.py    Disposable whole-import I/O accounting and SMB latency model (Spec 128)
│   ├── benchmark_network_reads.py   Link ceiling vs import inspection, .ndax header, workbook reads, per-file open/stat costs, copy variants and phase reads on a real folder (Specs 130/132.1)
│   ├── sample_running_backend.py    Read-only stack and I/O sampler of a running backend (Spec 132.1)
│   ├── benchmark_cell_picker_columns.py Disposable 5,000-Cell Cell-adder list timing, default and every column (Spec 133)
│   ├── spec133_synthetic_library.py Disposable synthetic library for the Spec 133 plot and panel benchmarks
│   ├── profile_check_and_update.py  Disposable 72-Cell library: Check and update of grown network sources and reopening analyses, per-phase time/CPU/stack profile and file-info check call sites (Specs 132.2/132.3)
│   ├── profile_incremental_build.py Disposable grown-source builds: full vs incremental per stage, prototype and implementation parity (Spec 132.4)
│   ├── capture_import_search_parity.py Captures the indexing parity snapshot on a reference commit (Spec 127)
│   ├── capture_analysis_parity.py   All-family analysis JSON snapshot over four cohorts, --write / --compare (Spec 138)
│   ├── benchmark_spec138.py         Disposable startup memory, cache budget, bootstrap status, boot bundle and compute benchmark (Spec 138)
│   ├── benchmark_spec138_1.py       Parsing and cache-build timings and exact parity snapshot, --write / --compare (Spec 138.1)
│   ├── benchmark_spec138_2.py       Disposable discovery, catalog-write, query-route and folder-watch timings with simulated latency (Spec 138.2)
│   ├── benchmark_installer_compression.py Setup size and silent extraction time per NSIS compressor, disposable copy-only installers (Spec 138.3 B6)
│   ├── benchmark_spec138_4.py       Disposable 5,000-Cell AI tool latency and statement counts (Spec 138.4)
│   ├── profile_import_search_filters.py Disposable whole-catalog filter/relationship benchmark (Spec 064)
│   ├── smoke_import_search.py       Frozen-backend indexing/recovery smoke in disposable data
│   ├── profile_time_capacity_path.py Indexed versus legacy Time/Capacity path profiler (Spec 050.3)
│   ├── profile_time_capacity_ordinary_latency.py Ordinary warm Time/Capacity latency profiler (Specs 050.12/050.14)
│   ├── profile_time_capacity_composition.py Spec 050.11 execution-strategy composition benchmark
│   ├── profile_time_capacity_ablation.py Spec 050.13 ordinary-path ablation/composition benchmark
│   ├── profile_rust_derivative_kernel.py Rust/Rayon derivative-kernel benchmark (Spec 050.10)
│   ├── rust_derivative_kernel/ Isolated Cargo/Rayon benchmark target (Spec 050.10)
│   ├── rust_time_capacity_display/ Benchmark-only coarse native display boundary (Spec 050.13)
│   ├── release_notes.py            Extract exact-version notes from CHANGELOG.md (Spec 019)
│   ├── release_tag.py              Exact Stable/Beta/Alpha SemVer tag validation
│   ├── compare_eclab_cv_current.py EC-Lab text export vs derived CV current, per hold and interval (Spec 131)
│   ├── release_channel_policy.py   Future-Stable Beta/Alpha release gate (Specs 023/053.2)
│   ├── release_channels.py         Manifest-only three-channel branch contract gate (Specs 023/053.2)
│   ├── resolve_preflight_reuse.py  Release reuse of the exact-SHA or documentation-only-distance main preflight
│   ├── docs_only_changes.py        Whether a commit differs from the newest green preflight only in documentation (Spec 134 I)
│   ├── verify_updater_manifest.py  Channel-aware latest.json validation
│   ├── verify_time_capacity_reference.py  Full HTML evidence or the bounded routine matrix and anonymous timings (Spec 134.2)
│   ├── run_backend_tests.py        Unified bounded backend/frontend test runner for preflight; deep checkouts get a short temp data root;
│   │                               slot timeline, scheduling history, time budget, coverage and long-lived workers (Spec 134.1)
│   ├── test_worker.py              Runs test modules and records setup, body, teardown and cleanup times (Spec 134.1)
│   └── test_worker_state.py        Process-wide state a long-lived worker resets between modules (Spec 134)
├── .github/workflows/              GitHub Actions CI and release automation
│   ├── preflight.yml               Clean Windows preflight on main pushes
│   └── release.yml                 Signed Stable/Beta/Alpha publishing on v* tags (Specs 019/023/053.2)
├── packaging/                      PyInstaller entry point, pinned build tools and runtime-only Arrow hook
│   └── runtime_smoke.py            Explicit isolated frozen scientific/runtime verification (Spec 075.2)
├── src-tauri/                      Tauri shell, Rust entry point, icons, NSIS configuration
│   ├── examples/local_installer_probe.rs Read-only production local-payload verifier; never installs
│   ├── installer_helper.nsh        Fresh signed-payload helper extraction, digest and replacement locks
│   ├── tauri.conf.json              Stable base configuration
│   ├── tauri.beta.conf.json         Beta identity overlay (Spec 021)
│   ├── tauri.alpha.conf.json        Alpha identity overlay (Spec 053.1)
│   ├── icons/, icons-beta/, icons-alpha/ Channel-specific bundle/runtime assets
│   └── src/
│       ├── app_channel.rs          Stable/Beta/Alpha identity and version helpers (Specs 021/053.1/053.2)
│       ├── beta_bootstrap.rs       Shared Beta/Alpha activation and rollback (Specs 022/053.3)
│       ├── app_updates.rs          Pending-update state and narrow updater commands (Spec 017)
│       ├── local_installer.rs      Signed local payload identity verification for the shared updater (Spec 080)
│       ├── beta_installer.rs       Channel-scoped install identity lookup (Specs 023/053.3)
│       ├── backend_token.rs        Per-launch API token for the window and the sidecar (Spec 126.14)
│       ├── relaunch.rs             Parent-process-aware desktop relaunch helper
│       ├── update_notifications.rs Windows app/data update and AI change toasts and activation events (Specs 020/061/126.12)
│       └── window_frame.rs         Re-apply the DWM frame on resize only when decorated/maximised changed (Spec 138.5)
├── run.py                          Runs FastAPI with the built frontend
├── README.md                       Project overview and quick-start commands
├── spec.md                         Original domain specification
├── CHANGELOG.md                    User-facing version history
└── AGENTS.md                       This guide
```

Keep this tree accurate. When a change creates, deletes, moves, renames, or meaningfully
repurposes a tracked source, test, documentation, packaging, or configuration file/folder,
update this section in the same change when the map would otherwise become misleading. Do not add
one-off generated output, caches, build artifacts, or temporary files to the tree.

## Development commands

Use the repository helper scripts for the normal Windows workflows:

```powershell
.\scripts\start-webapp.cmd
.\scripts\build-app.cmd
```

`start-webapp.cmd` starts FastAPI and Vite together, configures the Vite API proxy, opens the
frontend, and cleans up both child processes on `Ctrl+C`. It accepts `-BackendPort`,
`-FrontendPort`, and `-NoBrowser`.

`build-app.cmd` installs npm dependencies when needed, builds the frontend, builds and copies the
PyInstaller sidecar, and creates the NSIS installer. It accepts `-SkipInstall`, `-SkipFrontend`,
`-SkipBackend`, and `-SkipInstaller` for incremental work. See `docs/local-development.md`.

Run the built frontend through FastAPI:

```powershell
python run.py
```

The app is then available at `http://127.0.0.1:8642`. Frontend source changes require a rebuild:

```powershell
cd frontend
npm.cmd run build
```

While working, run only the test modules your change touches (Spec 134). Name them, as module or
file, frontend files included:

```powershell
python scripts\run_backend_tests.py tests.test_cache tests\test_calc.py frontend\tests\colorSlots.test.ts
```

Or let the quick preflight pick them: it type-checks the frontend and runs the test modules
mapped to the files changed since `main` (plus uncommitted and new files). Anything it cannot map
(models, migrations, config, the runner, test helpers, a file outside the map) runs the full
preflight instead. The map comes from a coverage run; build or refresh it with
`python scripts\run_backend_tests.py --coverage .test-cellxplorer\coverage.json`:

```powershell
python scripts\preflight.py --quick
```

For routine local verification, run `python scripts\preflight.py`. It always runs golden
comparisons, approval checks and every Node file. It can reuse unchanged backend results
from a successful full run on this checkout. Report fresh and reused checks separately.
Shared changes, including backend code and scientific inputs, trigger a fresh full run.

Run the full canonical preflight **once per finished spec child** (or standalone spec, or review
tranche), not after every edit:

```powershell
python scripts\preflight.py --full
```

Only one full preflight runs at a time on a machine. Preflight and a bare
`run_backend_tests.py` (the whole suite) take a machine-wide lock; a second one prints
"Another preflight is running in …; waiting" and starts when the first ends. Do not work around
the lock: two suites at once double each other's time and made time-sensitive tests fail.

Each test is meant to take milliseconds. The runner reports every test's time, warns about tests
over 100 ms and modules over 2 s, and fails GitHub runs at ten times those limits. A test that
needs longer is listed with its reason in `tests/test_time_budget.json`. A module that cannot share
a worker process declares `ISOLATED_PROCESS = True` with a comment saying why.

Report the exact preflight result in your work summary. Do not claim verification passed when
preflight was not run, and do not remove or weaken tests to make preflight green.

Before release, verify every maintained version declaration matches:

```powershell
python scripts\check_versions.py
```

To bump every maintained declaration and prepend a changelog section:

```powershell
python scripts\bump_version.py --patch --notes "Short release note."
python scripts\bump_version.py 0.15.4 --notes-file notes.txt
```

Then run preflight and push the release tag.

## Release workflow

Use this sequence for user-facing Stable, Beta, or Alpha releases unless a spec says otherwise (for
example a coordinated release train that defers tagging until several specs land). Alpha is fully
isolated and uses the same signed draft-verify-publish workflow with an exact dotted
`vMAJOR.MINOR.PATCH-alpha.N` tag.

1. Finish and merge feature work to `main`, or confirm `main` already contains the release scope.
2. Create a release branch from clean current main with `git switch -c codex/release-<version> main`.
   Bump every maintained version declaration and prepend `CHANGELOG.md`:
   ```powershell
   python scripts\bump_version.py --patch --notes "Short release note."
   python scripts\bump_version.py 0.16.2-beta.1 --notes "Beta release note."
   ```
3. Verify declarations: `python scripts\check_versions.py --expected-version <version>`
4. Before tagging, verify the pre-provisioned orphan `release-channels` branch contains only its
   README and valid channel manifests. Before the first published Alpha release, Alpha may be the
   sole absent pointer; once Alpha is published all three pointers are required. Never initialize
   the branch from `main`.
5. Do not run a local `--no-cache` preflight for the release (Spec 134). The GitHub `main` run is the
   release gate: the release reuses the tagged commit's green run, or the newest green run on an
   ancestor when only documentation changed since, and otherwise runs its own `--no-cache` fallback.
6. Commit the version bump on the release branch. Follow **Merge su main** above, including
   branch preflight, push and review. From clean local main run
   `git merge-checked codex/release-<version>`. Verify the merged version, then push and tag:
   ```powershell
   git tag -a v<version> -m "CellXplorer <version>"
   git push origin main
   git push origin v<version>
   ```
Tags must pass `python scripts\release_tag.py --tag v<version>`. Stable uses `vX.Y.Z`; Beta
prereleases use `vX.Y.Z-beta.N` (or the established compact form); Alpha prereleases use
`vX.Y.Z-alpha.N`. Beta and Alpha cores must be greater than the highest published exact Stable tag.
The tag commit must be reachable from `main`.
7. Publishing is triggered by `.github/workflows/release.yml` on tag push. Monitor the Actions run;
   if a tag push fails early (for example preflight cancel), fix on a branch, merge through the same checks, push, delete and
   re-create the tag on the fixed commit, then push the tag again.
8. Confirm GitHub Release assets: channel-specific NSIS installer, matching `.sig`, and
   `latest.json`. Beta and Alpha tags are true GitHub prereleases; Stable remains GitHub's latest
   normal release. Verify only the selected public raw channel pointer changed and every other
   pointer plus README retained its blob identity.
9. Do not publish the first channel release until both build-only workflow choices and the complete
   disposable installed/update matrix are recorded and the branch is re-reviewed.

Detailed packaging, signing, and updater notes live in
[`docs/agent-knowledge/change-playbooks.md`](docs/agent-knowledge/change-playbooks.md) and
[`docs/windows-packaging.md`](docs/windows-packaging.md).

Run the lightweight TypeScript policy tests directly when relevant:

```powershell
node --test frontend\tests\*.test.ts
```

The Vite build may need elevated sandbox permission on Windows because esbuild traverses paths
outside the workspace. This is an execution-environment issue, not necessarily a source failure.

## Implementation conventions

- Follow `docs/agent-knowledge/visual-style-guide.md` for all frontend work. Preserve the quiet,
  compact Mantine design, and reuse current controls and Tabler icons.
- Use React Query for server state. After a mutation, update or invalidate every affected view
  (cell lists/details, folders, replicates, analyses, and activity when applicable).
- Validate domain constraints in the backend even when the frontend prevents invalid input.
- Log meaningful user mutations through `backend/app/services/activity_log.py`; do not put raw
  cycling data or private note contents into activity details.
- Keep expensive parsing, checksum, and cache rebuilding off the request/UI critical path. Existing
  batch parsing and source checks use background work or multiprocessing patterns worth reusing.
- Metadata display should include all available values and remain collapsed by default.
- Avoid broad refactors in `AnalysisEditor.tsx` unless the task requires them; it owns sensitive
  saved-plot/autosave behavior. Keep tab-specific logic isolated in the feature modules.
- Portable HTML is an untrusted, checksummed container. Import must never execute its JavaScript.
  Each exported plot keeps the serialized Plotly figure for interactive browsers and a frozen SVG
  from that same final figure for restricted previews such as Teams. Keep CSV data in the figure
  rather than adding another numerical cache copy.
- Embedded portable-report sources are downloaded individually or as a ZIP organized with one
  folder per cell. Preserve that hierarchy when multi-source cells are added later.
- The worktree may contain user changes. Never reset or discard unrelated modifications.

## Verification expectations

For backend/domain changes, add focused unit tests and run the full Python suite. For frontend
changes, run the TypeScript build and relevant direct tests. For interaction or layout changes,
verify the actual flow in the in-app browser at desktop width. A successful installer build is not
required for ordinary app changes; rebuild it only when requested.

Before packaging, follow `docs/windows-packaging.md` and `docs/tauri-packaging-lessons.md`. The
expected NSIS artifact is under `src-tauri/target/release/bundle/nsis/`.

## Versioning policy

When committing completed user-facing work, update the application version and `CHANGELOG.md`
without waiting for a separate user request. Follow SemVer pragmatically:

- patch for compatible bug fixes, reliability improvements, and internal-only changes;
- minor for backward-compatible features or meaningful workflow additions;
- major for deliberate compatibility breaks in the database, portable-report format, or public
  behavior that cannot be migrated safely.

Keep the backend, root/frontend package manifests and lockfiles, Tauri configuration, and the
CellXplorer Cargo package entry on the same version. Do not bump versions for intermediate edits
that are not being committed as a completed change.
