# Architecture and lifecycle

## Process layout

CellXplorer has three layers:

1. A React and Mantine frontend in `frontend/src`.
2. A FastAPI and SQLAlchemy backend in `backend/app`.
3. A Tauri Windows shell in `src-tauri` that serves the bundled frontend and launches the frozen
   Python backend sidecar from `packaging/backend_entry.py`.

Browser development can serve the built frontend through `run.py`, or use the separate Vite and
FastAPI processes documented in `docs/local-development.md`. The desktop backend selects an
available loopback port; frontend requests must use the desktop endpoint discovery helpers rather
than assuming port `8642`.

## Stable, Beta, and Alpha application channels (Specs 021/053.1/053.2)

The same source tree builds three isolated Windows products from channel-specific configuration:

| Property | Stable | Beta | Alpha |
|---|---|---|---|
| Product name | CellXplorer | CellXplorer Beta | CellXplorer Alpha |
| Tauri identifier | `com.cellxplorer.desktop` | `com.cellxplorer.desktop.beta` | `com.cellxplorer.desktop.alpha` |
| Deep link | `cellxplorer://` | `cellxplorer-beta://` | `cellxplorer-alpha://` |
| Frontend build env | `VITE_CELLXPLORER_CHANNEL=stable` | `VITE_CELLXPLORER_CHANNEL=beta` | `VITE_CELLXPLORER_CHANNEL=alpha` |
| Mantine primary | `teal` | `betaBlue` | `alphaPurple` |

Build a channel with `.\scripts\build-app.ps1 -Channel stable|beta|alpha`. Each frontend build writes
`frontend/dist/.cellxplorer-channel.json`; packaging verifies the stamp so a Stable-built dist cannot
be bundled into another channel. The PyInstaller sidecar is shared; Rust passes
`CELLXPLORER_CHANNEL` to it. Packaged backend startup requires a valid channel and fails closed on
missing or unsupported values.

All editions use separate default data roots after Specs 022/053.1: Stable
`%USERPROFILE%\.cellxplorer`, Beta `%USERPROFILE%\.cellxplorer-beta`, and Alpha
`%USERPROFILE%\.cellxplorer-alpha`. `CELLXPLORER_DATA` overrides any root exactly for tests and
development. Rust passes the resolved root to the sidecar as `CELLXPLORER_DATA`.

Beta and Alpha first-launch setup share the implementation in
`backend/app/services/beta_bootstrap.py`, `backend/app/routers/beta_bootstrap.py`,
`src-tauri/src/beta_bootstrap.rs`, and `frontend/src/components/BetaBootstrapCoordinator.tsx`.
Beta retains its released Stable-copy contract and `beta-bootstrap.json` marker. Alpha uses
`alpha-bootstrap.json` and `alpha-bootstrap-apply-error.json` in its own root and offers exactly
Copy Stable library, Copy Beta library, Start empty, and Keep current Alpha library
as illustrated direct-action cards (Specs 081/105; the user reversed Spec 104).
Copying over an existing library and starting empty require separate confirmation.
Only verified installed source editions are offered, using
native registry evidence rather than data-directory presence; unknown detection
does not imply absence. A verified sole Alpha/Beta edition can acknowledge its
current or pristine library through the guarded `complete-single-edition` path,
which rechecks recovery/stage state and never copies or resets data. Stable has
no bootstrap chooser. A copy is a one-time SQLite-backup
snapshot: it receives a new database instance UUID, rewrites only managed import paths into the
Alpha `imports/` tree, preserves external paths, and records the source channel. Source databases
are inspected through a private sidecar-preserving snapshot so opening a live WAL database cannot
change the source `-wal` or `-shm`; the source root is never written and no synchronization follows.
The historical `beta.scientific_preparation` app-setting key is intentionally shared by both
destinations; its name is compatibility history, not a Beta-only data boundary.

Alpha Start empty uses an explicit second dialog and an initially unchecked data-loss
acknowledgement. `/api/alpha-bootstrap/stage-empty` requires a strict boolean, creates a
migrated empty database with a new instance UUID, and leaves the active database untouched.
Only `apply_alpha_empty_bootstrap` may activate that operation; copy activation rejects it.
Before and after stopping the backend, Rust verifies typed logical SQLite and managed-import
inventory fingerprints so session bookkeeping/WAL checkpoints do not invalidate consent but
library edits do. The Python/Rust typed digest shares a golden fixture including embedded NUL,
Unicode, integer, float, NULL and blob values. Activation retains the previous database and
managed imports under `backups/alpha-reset-<token>/`; marker failure restores them. Original
external sources and other channel roots are not reset. Regenerable caches are not erased;
the new database identity prevents restoring the previous database-scoped startup UI state.

Stable self-updates read `release-channels/stable/latest.json`; Beta self-updates read
`release-channels/beta/latest.json`; Alpha self-updates read
`release-channels/alpha/latest.json`. All three use the shared `PendingAppUpdate` state and
standard Rust check/download/install commands. Stable may optionally notify about and install the
separate Beta product through dedicated Rust commands and `BetaInstallCoordinator`; it never
updates an installed Beta copy, and Alpha never enters this flow. Rust validates exact channel
SemVer before accepting a pending update: Stable is `MAJOR.MINOR.PATCH`; Beta accepts legacy
`MAJOR.MINOR.PATCH-beta.N` and compact `MAJOR.MINOR.PATCH-betaNNN`; Alpha accepts only
`MAJOR.MINOR.PATCH-alpha.N`, with no other prerelease or build metadata. Alpha sequence numbers
use the exact dotted form with no leading zero. Once a Beta line publishes a compact version, keep
that form for the rest of the same core version: SemVer orders `beta.12` below `beta011`, while
`beta012` correctly follows `beta011`.

Windows `install_app_update` reports terminal native preparation failures as
`{message, handoff: "aborted", backendStopped: false}` only after disarming that
attempt. This proves no final exit authorization was sent and that the updater did
not stop the backend; it does not assert general backend health or that every relay
process has already exited. Duplicate active owners, unclassified IPC failures and
other platforms remain unknown. The frontend permits Close/X only for the confirmed
aborted result, retains its verified-byte retry state, and keeps active handoff
non-dismissible. Diagnostic session bookkeeping must not block native preparation.

NSIS pre-install/uninstall hooks kill only processes whose executable path is under the installation
directory being changed — never by shared image name alone — so all three products can run side by
side.

See `docs/windows-packaging.md` for the full identity matrix and build commands.

## Startup sequence

Importing `backend/app/main.py` performs database inspection and forward migration before Uvicorn
begins accepting requests. Once compatibility is established, the backend creates or reads a
durable database instance UUID, registers routes, and starts lightweight runtime services.
Scientific libraries and capacity-summary backfilling are warmed in a daemon thread after the API
is listening.

The Tauri frontend can become visible before the PyInstaller sidecar is reachable. The frontend
therefore renders its normal shell immediately, retries connectivity and transient server errors,
and lets the backend compatibility middleware remain authoritative. Do not reintroduce a global
startup gate merely to hide short sidecar startup time.

The desktop shell creates the main WebView hidden. Only manual launch creates a second,
undecorated `splash` WebView. Vite emits `splash.html` from the part of `frontend/index.html`
before the React root, with the same branding replacements. Keep that part self-contained.
It must never start another query client or issue API requests. The browser build uses the
sibling of `#root` directly. The desktop main WebView skips that animation and mounts the app
while inert. `useLaunchSplash.ts` relays only passive phase titles from the existing setup
coordinator via BroadcastChannel. A dialog, recovery screen or completed check releases the
shell exactly once. Native `finish_startup` does nothing without a splash, including on
`--hidden` launches and later tray restores. Keep handoff independent of list loading and warmup.

TanStack Query's `networkMode: "always"` bypasses connectivity checks but still pauses retries
when the main document is hidden. During native launch only, explicitly enable focus and
restore the normal visibility policy on handoff. Otherwise a single early connection refusal
can leave both windows waiting for each other. Test with the main document hidden for the
entire startup, including a refused request, and verify one handoff without a focus event.
The Alpha and Beta icon files already contain lettering. Use the plain mark as a mask
and a separate text label at UI sizes to avoid a second badge. For the native window and
tray, use the small frames extracted from the channel ICO by `src-tauri/build.rs`.
Passing the 256 px artwork to the runtime icon APIs shrinks the entire channel name into
the space reserved for a single initial.

For the database-status query, TanStack Query distinguishes a pending result from an active
fetch. After a refused first request, hiding the page can pause retries. A paused query can have
no data and `isLoading === false` while `isPending === true`. Test launch recovery by refusing the
first status request, holding the document hidden through the retry delay, restoring the service
and dispatching the visibility change. Check the alert **during** the pause as well as after the
second request. Testing only the final visible screen misses a premature connection error.

## AI connector boundary (Spec 126.1)

AI clients (MCP) reach the library only through `/api/mcp/...`, and only while Settings → AI
connection is on (off by default, `mcp.enabled` in `AppSetting`).

- **Connector file and client keys (Spec 126.14).** `<data root>/mcp/connector.json` holds only
  `version`, `port`, `pid`, `channel`, `library_id` and `app_version`, written atomically; it carries
  no secret. Each connected AI client has its own key (`cxk_...`), stored only as a SHA-256 in
  `AppSetting` `mcp.clients` (`services/mcp_clients.py`); the key is returned once, inside the commands
  the scientist copies (`CELLXPLORER_CLIENT_KEY`). The bridge sends it as `Authorization: Bearer`;
  the backend names the session's client from it, and a session belongs to one client. Disabling the
  connection deletes the file and every key; revoking a client ends its sessions. A bridge without a
  key stops with a message that says so; it never runs without one.
- **Routes.** `/api/mcp/settings`, sessions (`GET /api/mcp/sessions`, revoke, sent-record export),
  tasks and render-queue routes serve the app window. The connector routes (`require_connector`) are
  exactly `api_guard.CONNECTOR_PATTERNS` (a test compares them with the router): tools, call
  events/cancel, resources, prompts, session end, and `approvals/{id}/client-decision`. That last one
  is the only approval route there is (Spec 126.20: CellXplorer never asks in its own window, so there
  is no app decision route or pending list); it is bound to the key's session. Tool failures are MCP
  `isError` results, not HTTP errors.
- **Tools live in the backend** (`services/mcp_tools.py`): a Pydantic input model per tool, with the
  schema generated from it. Tools never edit, delete or move data, and never return source paths,
  headers, notes or the activity log. Library names reach the model, so descriptions say they are data.
- **Read tools share the Cycles compute path** (Spec 126.2). `services/cycles_compute.py` owns the
  cache-miss computation (`compute_cycles_miss`, used by the compute route, which keeps the fast
  byte-splicing path, jobs and provenance) and `compute_cycles_result(db, spec, provenance)` for
  callers without an `Analysis` row (same cache key and store). The Cycles quantity list is
  `analysis_engine.SELECTABLE_QUANTITIES` (what the Cycles tab's Quantity select shows); the per-gram
  form is the `<key>_specific` entry. `mcp_cycles.cycles_spec()` builds the spec the editor would.
  A handler may return `_extra_content` (image/resource items) which the registry appends to `content`.
- **A task holds up to 8 plots of any of five families** (Spec 126.8). `mcp_tasks.Task.plots` is a list of
  `TaskPlot` (key `p1`, `p2`, ...; the first plot's figure id keeps the pre-126.8 form). Per-family
  settings models live in `mcp_families.py`, and `family_compute.compute_family_result` is the one
  compute path for the Steps, DCIR, Chargeability and Rate capability routes and the tools. The protocol
  segments and the series ids that a saved plot's `hidden_series_ids`, `hidden_analysis_segment_ids` and
  `series_overrides` refer to are spec-level, so segments carry optional `segment_id`/`series_id` to
  survive a round trip from an analysis. Pydantic cannot put `$ref`s into `json_schema_extra`, so a
  tool's `settings` schema is patched by `ToolSpec.schema_hook` after `model_json_schema()`. The render
  host draws each family through `savedPlotExportSource.*ExportSource`, the same builders as image export.
- **MCP Time/Capacity (Spec 126.9).** `time_capacity_compute.py` holds the miss-path compute and the
  full-detail figure rows that the `/time-capacity` and `/time-capacity/figure` routes and the tools share
  (no row needed). `scientific_spec` mirrors the card's request (exclusions, hidden groups and, for
  continuous time, the cycle window cleared), so the tool's overview and the card hit the same cache key
  (`analysis_cache.time_capacity_keys`, compact, width 1200, standard). `mcp_time_capacity.py` shapes
  the compact overview into columnar curves and thins them with a hard cap (the engine's downsampler can
  overshoot). The overview is decimated for real data (at most 14,400 rows over all cells), so when a trace
  is `display_sampled` the per-cycle facts (ranges, `n_source_points`, the cycle list) come from a
  full-detail pass (`compute_exact`, the image export's rows, run through `mcp_calc_jobs.run_inline` with
  progress and cancellation). The returned curves then share a total budget (`DEFAULT_TOTAL_POINTS`,
  15,000; `max_points` is the per-series ceiling), and a small LRU keyed on the data signature, selection,
  computation and settings answers repeats (Review 3). The host draws a figure from the overview plus rows from
  `POST /render-queue/{id}/figure-data`,
  the twin of the saved-plot export. Figures are off while `config.MCP_TIME_CAPACITY_FIGURES` is False;
  `render_figure` then says so and values still work. A Time/Capacity result has no `sources`, so a
  Time/Capacity-only save pins none. Shading is preserved through kept presentation (`plot_styles`).
- **MCP figure style is the app's `PlotStyle` (Spec 126.10).** `mcp_style.FigureStyle` is a validated
  subset; `set_figure_style` writes a complete, normalised style onto the task plot (`TaskPlot.style`),
  and `build_plot` stores it as `presentation.plot_style` and `plot_styles[tab]`, so the figure, a save and
  an opened copy agree. Two frontend rules decide meaning and are ported to Python, not re-invented:
  `normalizePlotStyle` resets every `export_*` field unless `export_settings_version` is 4 (writes always set
  4; a legacy base is normalised first), and `applyPlotStyleGroups` defines a preset. The defaults, group
  table and field owners come from `node frontend/scripts/export_style_groups.mjs` into
  `backend/app/assets/mcp_style_groups.json` (bundled by `package.json` `build:backend` and listed in
  `audit_backend_bundle.py`); the script's `--apply` and `--normalize` modes are the parity oracle in
  `tests/test_mcp_figure_style.py`. A new `PlotStyle` field must be given a group in
  `PLOT_STYLE_FIELD_GROUPS` (it does not compile otherwise) and the JSON regenerated. `PlotAxisStyle.type`
  and `PlotStyle.plot_title` are optional and absent for every existing plot (linear, no title); the title is
  applied once in `withReferenceLines`, which ends every family's layout builder, and `axisLayout` carries
  the log type (manual limits become powers of ten; tick steps are skipped on a log axis). A log axis with
  zero or negative data empties the export figure through `SavedPlotExportSource.emptyReason`. `render_saved_plot`
  queues a `kind: "saved_plot"` request (IDs, no task); the window draws it with
  `buildSavedPlotExportSource`, and its `/result` call only acknowledges the claim.
- **Export size is exact** (Spec 126.10). `resolveExportPlan` takes the scale from the rounded layout width
  (`exactExportScale`, nudged up 1e-12 because Plotly truncates `side x scale`) and, for a custom height,
  searches the nearest integer layouts for one whose height is exact too (`fitCustomCanvas`).
- **Analyses are written with a compare-and-swap, and the editor decides what a refusal means** (Spec 126.11,
  D12). `PUT /api/analyses/{id}` takes an optional `expected_modified_at`; a different instant is a 409 with
  `detail.code == "analysis_changed"` (instants compare as UTC whether or not they carry an offset: the
  response of a save has one, the stored row does not). Without the field nothing changed, including the
  absence of a lock. Two writers must use it: the editor's `persistAnalysisSpec` (through
  `policies/analysisPersistGuard.ts`, one guard per analysis, saves serialized so each carries the time
  returned by the one before) and the MCP `add_plots_to_analysis` tool (re-reads, re-merges and retries once).
  On a refusal the guard fetches the analysis: the same spec as this editor last loaded or saved means only
  bookkeeping moved (filing, a provenance refresh), so the save is repeated once; a different spec means a
  real change elsewhere, so the save is dropped, the editor reloads the server's analysis (`setSpec(null)`
  re-runs the load effect) and shows the notice. A new code path that writes an analysis spec from the
  editor must go through `persistAnalysisSpec`, or the guard's baseline goes stale and the next save is
  refused. Title-only and filing PUTs stay unguarded; they change `modified_at`, which the guard absorbs.
- **Adding plots to an existing analysis keeps its views** (Spec 126.11). Samples belong to the analysis
  (`selection.entries`); each plot's `selection` holds only what it hides. `mcp_library_tools.merge_plots_into_spec`
  appends the task's new samples and hides them in every earlier plot *and* in the analysis-level view (which
  mirrors one plot, so the editor opens it with no edit), and hides the analysis's other samples in the new
  plots. Plot IDs come from task, plot key and revision, so a repeated call adds nothing. With no earlier plot
  the first new plot defines the analysis-level view (the 126.10 rule).
- **Exports go through one download path** (Spec 126.11, D13). `services/download_files.py` writes under a free
  name and records the file in the Downloads history; `POST /api/downloads` and the MCP export tools both use
  it. The tool resolves the configured download folder, else the Windows Downloads known folder, and returns
  the file name only. A portable report is the third `render_queue` kind (`portable_report`): the window runs
  `buildPortablePlotSnapshots`, posts them to `portable-export` with no source files, and uploads the HTML.
  Replicate-group creation rules live in `services/replicate_groups.py` for the route and the tool.
- **A new Cycles setting touches five places** (Spec 126.7). Add the field to `mcp_cycles.CycleSettings`,
  write it in `cycles_spec()` only when the card writes it (absent-by-default keys stay absent so an
  untouched plot equals a new analysis's spec), add its keys to `mcp_cycles._EXPRESSED` (otherwise a task
  started from an analysis reports it as "kept"), read it back in `mcp_task_tools._settings_from_plot`,
  and add it to `CycleSettingsPatch` and `mcp_tasks.describe_settings_change`. Then extend the parity
  test against the compute route. Diagnostic cycles are judged by the frontend detector in the card;
  `services/diagnostic_cycles.py` is its twin and `tests/test_mcp_cycles_completion.py` runs both over
  `tests/fixtures/mcp_diagnostic_series.json` (through `frontend/scripts/diagnostic_cycle_marks.mjs`).
- **Explainer text is generated, not copied** (Spec 126.7). `backend/app/assets/mcp_explainers.json` is
  written by `node frontend/scripts/export_explainers.mjs` from `plotExplainers.ts` (Node loads the plain
  `.ts` directly; `plotEquations.ts` imports must keep their `.ts` extension and the explainer files must
  stay erasable TypeScript). Change an explainer, rerun the script; `frontend/tests/mcpExplainers.test.ts`
  and the backend test fail while the JSON is stale. A new Cycles quantity must be added to
  `CYCLE_EXPLAINER_QUANTITIES`. The JSON is bundled by the `--add-data` in `package.json` `build:backend`.
- **The bridge only forwards** (`backend/app/mcp_bridge.py`, stdlib only; also `--mcp-bridge` in
  `packaging/backend_entry.py`, dispatched before any backend or uvicorn import). It must not
  import `app.db`, `app.main` or `app.config` (a test checks this), and re-reads the token file on
  every call so a restart is picked up. A 401 retries once with a fresh read (the backend refused
  before running anything), then asks for the connection to be turned off and on.
- **Installed bridge command** (Spec 126.4). `mcp_connector.bridge_command()` gives the frozen
  sidecar `cellxplorer-backend.exe --mcp-bridge` with `CELLXPLORER_CHANNEL` and `CELLXPLORER_DATA`
  in `env`, so a client always reaches the library it was configured from; a source checkout gets
  `python -m app.mcp_bridge` with `cwd=backend`. Server names are per channel (`cellxplorer`,
  `cellxplorer-beta`, `cellxplorer-alpha`) so the channels can be configured side by side.
- **The sidecar is a windowed executable.** Python may start it with `sys.stdin`/`stdout`/`stderr`
  set to None even when the client passed pipes; `main()` reopens the inherited descriptors (or the
  Win32 standard handles). `log()` must never call `print(file=None)`, which writes to stdout, the
  protocol stream.
- **Permissions and approvals belong to CellXplorer** (Spec 126.5, D10). Every `ToolSpec` has a
  required `category` (`read`/`work`/`create`/`change`; `read` <=> `read_only`) and, unless read, a
  `describe(args)` sentence. Policies are `mcp.policy.work|create|change` in `AppSetting`
  (`mcp_connector.get_policies`; the old `mcp.allow_save` is only carried over once). `call_tool`
  gates after validation: policy `off` refuses, `allow` or a session grant runs, otherwise
  `mcp_approvals.await_decision` blocks the worker thread (the DB session is closed first) up to
  60 s. Sessions (`mcp_sessions`, in memory, one per bridge process via `session_id`) hold grants
  and the bulk-guard run times; calls without a valid ID share one anonymous session per client
  name. An unanswered approval stays 10 minutes and is consumed once by the next identical call
  (tool + SHA-256 of the canonical arguments). No model decides anything (D11). The app routes
  (`/api/mcp/approvals`, `/decision`, `/sessions/{id}/revoke`) are exempt from indexing admission
  like the task poll, and the header poll runs in the background under Tauri so the
  `ai_approval` notification fires while minimised.
- **Paged lists** return `next_offset` (None on the last page) rather than an end index.
- **CORS** admits only `tauri://localhost`, `http(s)://tauri.localhost` and `http(s)://localhost` /
  `127.0.0.1` on any port. The general `/api` remains an unauthenticated loopback API.
- **CORS hides responses; it does not stop requests.** A page on another site can still send a
  `no-cors` POST with no content type, and FastAPI parses a typeless body as JSON. `main.py`
  therefore answers 403 to any non-preflight request whose `Origin` is not the app's own. A
  state-changing route must not be a GET: a cross-site GET carries no `Origin`.
- **Lifespan startup runs before uvicorn binds the port.** A second backend on the same data root
  runs startup, fails to bind and runs shutdown, so startup/shutdown side effects on shared files
  must check ownership: `connector.json` records its owner's PID; a live owner's file is left
  alone and shutdown removes only a file this process wrote.
- **A disconnect check is not enough for a long poll behind a proxy.** The Vite dev proxy keeps the
  backend connection open after the browser aborts, so `request.is_disconnected()` stays false. The
  render queue therefore also requires the claiming window to acknowledge (fetch the result) within
  5 s, or the claim returns to the queue.
- **Long polls must be exempt from indexing admission.** Every `/api/` request counts as foreground
  work for its duration (`index_admission.foreground_request`). A request that is always pending
  (the figure long poll) or a frequent poll would stop indexing for good; add such routes to the
  exemption list.
- **Unexpected exception text never reaches the model.** Only `ToolInputError` messages are
  returned; anything else gets `mcp_tools.UNEXPECTED_ERROR`, since exception text can carry
  source paths or SQL.
- **Figures: the backend queues, the open app draws** (Spec 126.3). Python cannot run the Plotly
  builders, so `render_figure` computes the result (cached), puts a request in
  `services/mcp_render_queue.py` (max 4 queued, one per task) and waits 20 s for a window to claim it
  (60 s more once claimed). `McpRenderHost` (mounted in `App.tsx` while the database is ready; it serves
  only while the connection is on) is a small watcher: the drawing code lives in `McpRenderRuntime.ts`,
  which it imports as soon as the connection is on, so Plotly stays out of the boot bundle (Spec 138 D4). It
  long-polls `GET /api/mcp/render-queue/next?wait=25` (an `async def` route waiting on an asyncio
  future, so it holds no threadpool thread; 204 on timeout), fetches the cached result, draws it with
  the production export path (`cyclesExportSource` -> `resolveExportPlan` -> `exportFigure` ->
  `renderPlotImage`, vector fallback if WebGL fails) and uploads raw bytes (`POST .../image`, with a
  `variant=model` reduced PNG first when a side exceeds 1600 px). An upload for a task whose revision
  moved is discarded. Files live under `<data root>/mcp/renders/` (50 files / 200 MB, oldest first,
  cleared at startup). The request's `plot` is a `SavedAnalysisPlot` with no invented style: only the
  scientist's default Cycles preset is written; otherwise the plot has no `plot_styles`, which
  `savedPlotStyle`, the editor's `currentPlotStyle` and a new plot's default all resolve to the same
  `DEFAULT_PLOT_STYLE`. The request's width sets `export_width`; a height switches the aspect to
  `custom`; the styling reference is a 1000 x 500 card (`CARD_VIEW_SIZE`).
- **Tasks and saving.** Tasks (`services/mcp_tasks.py`) live in memory and, since Spec 126.12, in
  `<data root>/mcp/tasks.json` (20 tasks, 200 actions, 24 h idle expiry, injectable clock). `save_as_new_analysis` is repeat-safe through
  `provenance.mcp_save_request.request_id` and never edits an existing analysis. The app-side
  routes (`GET /api/mcp/tasks[/{id}]`, render-queue routes) take no token like the rest of the UI
  API; the render-queue routes also answer 403 while the connection is off. Activity Center ->
  AI activity lists tasks; Open a copy creates an ordinary analysis through `POST /api/analyses`.
- **Scientist visibility** (Spec 126.12). All of it is local and none of it needs a schema change.
  *Persistence:* `mcp_tasks.load_from_disk()` (called from the lifespan, after the connector token)
  loads `mcp/tasks.json` and only then turns writing on (`_persist`), so tests that never load never
  write; every task change rewrites the whole file atomically (`os.replace`); a task that was
  `working` loads as `failed` ("Interrupted by a restart") without refreshing its idle time; an
  unreadable file is renamed `tasks.corrupt-<time>.json` and logged, one unreadable task is skipped.
  Settings are stored as `model_dump(mode="json")` and re-validated with `mcp_families.parse_settings`,
  so a changed settings model needs a tolerant default. Sessions, grants and approvals are never
  written. *Hold:* `Task.held` (+ `held_copy_id`, the scientist's copy) makes `state` `held`;
  `mcp_tools._dispatch` refuses every non-read call that names a held `task_id` with
  `HELD_MESSAGE` before any approval is asked. The app routes `take-over` (needs the copy's analysis
  and the revision it copied), `release` and `hand-back` live in `routers/mcp.py`; hand back reads the
  copy's saved plots through `mcp_task_tools.settings_from_saved_plot` (matched by plot order and
  family) and validates them before one new revision. *Notes:* assistant notes and scientist comments
  share `Task.notes` (50, 2,000 characters); the action log never carries their text; `get_task` and
  the app's task detail return them (counts only elsewhere). *What was sent:*
  `services/mcp_sent_record.py` describes every result returned by `call_tool` (tool, size of the
  serialized result, names under `name`/`title`/`sample_names`, how many numbers, figures by format);
  never values or text. Task records ride in `tasks.json` (200 per task); session records are in memory
  for 24 h. Exports go through `mcp_library_tools.save_export` (D13) and return only a file name.
  *Notifications:* `services/mcp_changes.py` keeps 50 events in memory; the 3 s task poll carries
  `latest_change_seq`, the app fetches `GET /api/mcp/changes?after=` and calls the Tauri command
  `show_ai_change_notification` (kind `cellxplorer-ai-change`, target validated in Rust and in
  `changeTarget`). The first observation only records the number, so a restart never replays changes.
  *Watch:* `AiTaskWatch.tsx` polls `GET /api/mcp/tasks/{id}` every 2 s; the live figure comes from
  `GET /api/mcp/tasks/{id}/plots/{key}/figure` (spec, saved-plot view and computed result; Time/Capacity
  follows the figure gate), is keyed by revision, and is built by `mcpFamilySource.ts`, the same
  builders the render host uses. App reads use `touch=False`, so watching never keeps a task alive.
- **Protocol features** (Spec 126.13). *Bridge:* `mcp_bridge.Bridge.serve` is the stdin reader; `initialize`
  and `ping` run inline, `tools/call` goes to at most 4 worker threads (more wait in a queue), other
  requests to light workers, so replies may come back in any order. Client responses (to the bridge's
  `elicitation/create`) are routed by `cx-` id. `notifications/cancelled` cancels in-flight and queued
  calls, which then get no reply. At end of input the bridge drains requests already read (5 s), marks
  calls cancelled, ends the session and joins its threads. It stays standard-library only. *Calls:*
  `tools/call` carries `call_id`, `elicitation_form` (form elicitation from protocol 2025-06-18) and
  `progress`; `mcp_calls` registers the call, `mcp_calls.CURRENT` carries it into handlers and waits
  register cancel hooks (`add_hook`), so a cancel wakes an approval wait, withdraws a queued figure and
  cancels a calculation. A cancel that arrives before its call is remembered (tombstone). The bridge
  long-polls `GET /api/mcp/calls/{id}/events` only when it has a progress token or can elicit.
  *Approvals (Spec 126.20, owner decision: nothing is ever asked in CellXplorer's window):* owned by
  `mcp_approvals`; the only question is the client's form elicitation, and its answer arrives at `POST
  /approvals/{id}/client-decision` (once, category, deny or dismiss; needs the same session; logged with
  via `ai_client`). The assistant cannot answer one. `mcp_tools._client_block` refuses a call that needs
  approval at once when it cannot be asked: no call ID, no form elicitation, or a bridge whose parent
  program is in `process_identity.SCRIPT_HOSTS` (every category); nothing waits and nothing is stored.
  An approval lives only while a call waits on it (`WAIT_SECONDS`, 140 s, inside the 150 s call
  deadline): unanswered, dismissed (client `cancel`, error or unusable answer) or cancelled, it is
  withdrawn and the result says nothing ran. `decline` is Deny. "category" grants the session (the
  client is the trust boundary). One-time approvals (`always_ask` deletions, and calls carrying accepted
  findings) offer once/deny only. The question's lines are the accepted findings plus
  `ToolSpec.client_details` (cell names and file base names, never folder paths; `details` with real
  paths stay on the server for the audit). A deletion's approval is bound to `target_state` (hash of the
  analysis) as well as its arguments, re-read after Allow; a newer state supersedes the waiting
  approval. Tests answer through `tests/mcp_client_answer.py` (`client_call`, `ClientAnswers`), which
  answers each `approval_wait` event as the scientist would. *Codex behaviour (desktop 26.1123, codex 0.173, verified through `codex app-server`):* Codex
  asks its own "Allow the … MCP server to run tool …?" (an elicitation with `_meta.codex_approval_kind:
  "mcp_tool_call"`) before non-read-only tools, then forwards CellXplorer's form question unchanged; a
  question left open 75 s did not time the call out. Codex declines MCP questions itself under approval
  policy `never`. Its model may improvise a script that starts the bridge when the connection drops
  (2026-12-05); the working guide (`app/mcp_guide.py`, `initialize.instructions`, `get_working_guide`,
  `cellxplorer://guide`) forbids that, and the script-parent check refuses such a bridge every approval.
  A call cancelled while it waits withdraws the approval when it was the last waiter, and a change is
  never applied afterwards (`_dispatch` checks `call.cancelled` before the held check, after the gate
  and before the handler; a change already running completes). *Long calculations:*
  `mcp_calc_jobs.calculate` runs a cold family compute as a `background_jobs` job (kind
  `mcp_calculation`, at most 2, reused by spec hash, 30 s retention) and waits `min(150 s, budget left)`;
  `StillCalculating` leaves the task `ready`. The 180 s bridge timeout is unchanged; `Call.budget_left`
  is the reserve. *Resources:* `mcp_resources` reads go through `mcp_tools.call_tool`
  (`inspect_sample`, `get_analysis`, `get_saved_plot`), so privacy and the sent record are the tools';
  task figures over 2 MB are returned by `render_figure` as `resource_link`.
- **Opening an analysis on a plot from outside the workspace.** The editor applies `?plot=<id>` /
  `?tab=<key>` once and strips them. A bare `navigate("/analyses/<id>?plot=…")` from the app shell
  to an analysis that has no workspace tab yet loses the link (the editor remounts without it and
  opens on Time/Capacity). Register the tab first, as the Analysis Database does:
  `openAnalysisWorkspaceTab({id, title, path})`, `markAnalysisWorkspaceMounted`,
  `showAnalysisWorkspaceView`, then navigate in the next animation frame
  (`BackgroundActivityController`'s `onOpenAnalysis`).
- **A PNG can be one pixel smaller than its plan.** `resolveExportPlan`'s `scale` is
  `pixelWidth / layoutWidth` with float error (0.9999…), and the canvas truncates, so a 1000 px
  export can be 999 px wide. The AI renderer reports the size read from the PNG header
  (`pngDimensions`), never the planned size.
- Tests drive the app through raw ASGI because `httpx` (needed by `TestClient`) is not a runtime
  dependency.
- **MCP exports write to the real Downloads folder unless told otherwise.** `export_values`,
  `export_figure` and `export_portable_report` write to the `download_folder` setting or, when it is
  unset, the user's own Downloads folder (`mcp_library_tools.download_folder`). There is no
  environment override, and a fresh `CELLXPLORER_DATA` root has no setting. Any test or probe that can
  export must first set `download_folder` to a temporary folder in that database. A review probe that
  skipped this wrote a file into the real Downloads folder.

## Persistent data ownership

Canonical user data lives outside the installation directory, normally under
`%USERPROFILE%\.cellxplorer`:

- `cellxplorer.db` is the canonical relational state.
- `cache/` contains regenerable parsed and derived Parquet data.
- `imports/`, `logs/`, and `backups/` contain app-managed supporting data.
- `downloads-history.json` is a disposable, atomically written registry of exported files
  (`services/download_registry.py`): UX metadata only, never scientific data.

## Global search and shortcuts

`components/CommandPalette.tsx` (Ctrl+K) searches cells, analyses, saved plots, replicate groups,
and folders entirely client-side: it reads the startup-persisted `["cells",""]`,
`["analyses",""]`, `["replicate-groups"]`, and `["tree"]` queries from the React Query cache, so it
never issues a request. Ranking uses `src/fuzzySearch.ts`, a local scorer tuned for
delimiter-heavy names (`ME_20260512_LFP_LPMoL_611_FM+CYFC_25C`): exact/prefix/substring beat
word-boundary hits, which beat scattered subsequences. Do not swap in a generic fuzzy library
without re-checking that typing `611` still ranks the `_611_` cell first.

Results navigate through one-shot URL parameters, each consumed and stripped by its page:
`/?cell=<id>` and `/?replicate=<id>` (LibraryPage), `/analyses/<id>?tab=<key>&plot=<id>`
(the AnalysisPage route adapter passes the id to AnalysisEditor, which restores the saved plot and
its tab), and `/projects?folder=<id>` (ProjectsPage
selects the folder and expands its ancestor chain). Saved plots are searchable because
`analysis_dict` includes a compact `saved_plots` array (id, name, tab) in the list summary; keep
that field small — the full spec must not be sent to the index.

Application shortcuts live in one keydown listener in `App.tsx`: Ctrl+K toggles the palette,
Ctrl+B collapses the navbar, and Ctrl +/-/0 plus Ctrl+wheel control UI zoom. Ctrl+A is
deliberately never bound so "select all" keeps working in every input.

## App shell utilities

The header strip hosts Activity, Downloads, a quick-settings menu (`QuickSettingsMenu.tsx`), and
Debug. Quick settings covers reload interface and desktop-only restart. Manual restart and Beta
bootstrap apply both launch the internal `--relaunch-after-pid <pid>` helper from
`src-tauri/src/relaunch.rs` before stopping the backend. The helper runs before Tauri and
`tauri_plugin_single_instance`, waits on the exact old Windows process handle, and launches a clean
ordinary process only after teardown completes. Never replace it with a fixed sleep or
`AppHandle::restart()`, which can race the single-instance lock. Quick settings also owns Appearance
(Auto/Light/Dark via Mantine `defaultColorScheme="auto"`) and pause of background automation.

Chrome surfaces that need a subtle raised/hover fill must use
`light-dark(var(--mantine-color-gray-0), var(--mantine-color-dark-6))` (or the primary
equivalent for selection). Numbered Mantine shades such as `gray.0` / `teal.0` do **not**
flip with the colour scheme.

Pause is durable in `app_settings.automation_paused_until` (`services/automation.py`,
`GET|POST /api/automation/pause`). It stops *starting* scheduled source-monitor work and gates
`CacheWarmupCoordinator`; user-triggered checks and imports keep working. Expiry is implicit from
the timestamp — do not clear it with a timer. Dark mode themes chrome only; Plotly surfaces stay
light because plot colours are persisted scientific presentation data.

Production builds suppress the browser context menu except on text inputs and
`[data-native-menu]`; `import.meta.env.DEV` keeps Inspect Element available.

## Downloads and exports

Every export (plot PNG/PDF/SVG, CSV/XLSX data, portable HTML, diagnostics) funnels through
`frontend/src/downloads.ts` `saveDownload`. It honors the `download_mode` setting — `folder`
(auto-saved server-side via `POST /api/downloads`, which records the entry) or `ask` (native
Tauri save dialog, then `POST /api/downloads/history` to record the chosen path) — and on the
plain web build falls back to a browser download recorded without an actionable path. After a
successful save it dispatches a `cellxplorer:download` window event carrying the entry.
`components/DownloadsButton.tsx` (header, beside Activity) listens for that event to auto-open its
popover, and lists history from `GET /api/downloads/history`. File actions are desktop-only:
`open_download` / `reveal_download` Tauri commands (main.rs; reveal uses `explorer /select`), and
delete goes through `DELETE /api/downloads/history/{id}?delete_file=…`. The web build shows history
but hides open/reveal/delete-file. Any new export path must call `saveDownload` to appear here.
Several files from one action go out as one stored (uncompressed) ZIP built in the app
(`plotting/storedZip.ts`, no ZIP64, so under 4 GiB), so an `ask` download mode shows one Save
dialog rather than one per file.

Original cycler source files normally remain at their source paths. The database stores their provenance,
checksums, parser state, and relationships. An installer upgrade or normal uninstall must not
delete the data directory. Destructive removal is an explicit, separately confirmed choice.

Supported source dispatch is centralized in `backend/app/services/parsing.py` (Spec 040.2): a small
static registry of `SourceFormatDescriptor`s (`FORMAT_NEWARE_BINARY` = `.nda`/`.ndax`,
`FORMAT_NEWARE_EXCEL` = `.xlsx`, `FORMAT_BIOLOGIC_MPR` = verified BioLogic `.mpr` layouts) drives one
shared extension -> format_id decision table that admission, inspection, `parse_timeseries`,
`read_header_metadata`, scanners, pickers, and parser identity all use. `.nda`/`.ndax` use the
shared NewareNDA boundary, structured Neware `.xlsx` files use
`backend/app/services/neware_excel.py`, and `.mpr` uses the independently authored
`biologic_mpr.py` reader plus `biologic_gcpl.py` canonical adapter. Verified GCPL-family MPRs are
canonical cycling sources; recognized CP/OCV layouts provide voltage curves with CP
current-polarity pairing. MB uses `biologic_mb.py`: measured current/dQ, source half-cycle
pairs, whole frequency-identified Ns execution exclusion and acquisition breaks. Unknown or unsupported MPR
layouts remain rejected. `.mpt` remains validation ground truth, not an admitted source format.
`parsing.recognize_source(path)` is the content-aware recognition function (Excel additionally
requires `neware_excel.is_supported_workbook`'s bounded header check, so a generic `.xlsx` is never
recognized by extension alone); `parsing.source_parser_descriptor(path)` exposes each format's
`adapter_revision` and `canonical_raw_version`. Since Spec 040.3, `parsing.parser_identity(path)`
builds a compact per-source identity from that descriptor
(`<prefix>:<adapter_revision>:r<canonical_raw_version>`, e.g. `nb:v2026.06.11:r1` /
`nx:6:r1`, both well inside `SourceFile.parser_version`'s 30-character bound), and
`parsing.current_parser_identity_for_extension(ext)` answers the same question with no file I/O from
a stored extension alone — the mechanism every list/current-cache-status check uses. Cache build
(`cache.build`, `cache.build_write_behind`, `cache.schedule_build`), current-cache checks
(`scanner._has_current_scientific_cache`, `routers/library.py:source_file_needs_cache`), stitching
(`stitch.CachedSourceRef`, one hash+identity pair per ordered source), and analysis
provenance/cache-key resolution (`analysis_engine.resolve_source_parser_versions`, reused by
`analysis_cache.result_key`) all key on this per-source identity rather than one process-global
bundle, so two formats' cache/provenance never collide or cross-invalidate merely because they
happen to be registered at the same time. `parsing.PARSER_VERSION` remains only as a legacy
compatibility fallback for a source that predates 040.3 and has no stored `parser_version`. This is a
static registry, not a plugin framework: no dynamic loading, no importlib discovery, no base-class
hierarchy. Excel sources are normalized into the same canonical raw, protocol and versioned raw/cycle
cache contracts, so scientific services remain format-neutral.

MB is additive under the existing MPR parser identity: no previously supported
reader output changed, so neither parser identities nor `CALC_VERSION` advances.
`biologic_mb_time_s` preserves MB native time without the exploratory-only
`mpr_elapsed_time_s` phase semantics. `mpr_acquisition_segment` carries EIS gaps
through full/selective projections, source previews, downsampling and derivative
calculation/rendering. Reusable navigation arrays cannot represent those gaps,
so their admission gate bypasses these sources. Keep the MB cycle provenance in
the raw-index whitelist to avoid reparsing every valid cache hit. Positive EIS
exclusion counts persist as informational parser diagnostics.

Disposable search catalog version 3 retries only pre-upgrade unsupported MPR
header facts once. It preserves recognized metadata, memberships and all
scientific artifacts. New reader support must not leave old negative discovery
facts permanently hiding newly supported sources.

The normal source lifecycle carries one server-issued immutable `SourceFingerprint` (hash, size,
and `mtime_ns`) from inspection through registration, cache preparation, scanner work, and
cache-result publication. The browser may echo only that typed identity receipt; normalized headers
remain in the server-owned inspection cache and are reread when evicted. Registration and
continuation attachment perform a final full identity pass immediately before commit, while later
worker/result guards use stat-only checks against the established receipt (whose hash remains
server-owned). Successes and failures are both applied only when the source path and stored
identity still match; stale or missing results are reported as discarded rather than changing a
newer SourceFile. The scanner carries the same immutable identity in each job and applies stale
guards before either success or failure mutation. Recognized BioLogic `.mpr` files expose bounded
header/protocol metadata; verified CP and OCV layouts remain metadata-only. Files in the verified
GCPL family may be promoted to canonical cycling data. When an explicit full-cycle field is absent,
`biologic_gcpl.py` may promote a source after validating a non-repeating episode or a deterministic
protocol/observed-`Ns` loop; half-cycle progression is diagnostic-only and never supplies an
arithmetic cycle formula. Active preconditioning, branching, contradictory directions, ambiguous
flags, or unsupported layouts still fail closed. `.mpt` remains excluded from user import, while
paired MPR/MPT evidence remains the real-file semantic-closure gate.

A Cell's ordered sources may legitimately carry different parser identities (a binary source
continued by a structured Excel export is the reference case, proven end to end by
`tests/test_mixed_parser_integration.py`, Spec 040.5). `analysis_engine.display_parser_version`
renders the human-facing summary in every compute result and saved provenance record: the shared
identity when every contributing source used one, or the literal string `"mixed"` when they differ —
never one source's value silently standing in for the others. Per-source truth always remains in
`sources[].files[]` (`{hash, position, parser_version}`). The frontend's Analysis settings-tab
Provenance panel (`AnalysisEditor.tsx`) renders that per-source breakdown as a tooltip on the "mixed"
text via the pure `parserSourceBreakdown` helper in
`frontend/src/features/analyses/editor/policies/parserProvenancePolicy.ts` (`frontend/tests/parserProvenancePolicy.test.ts`)
rather than showing a bare, unexplained "mixed" — it joins `sources[].files[]` against the same
entry's `source_descriptors` for a human-readable filename per source. This reads the analysis'
*saved* provenance (`Analysis.provenance`, populated once by `engine.build_provenance` from the
Cycles-family compute, which always carries `sources[]`); the live per-tab `displayResult` used by
the "Rendering at parser ..." line below it is not extended the same way because `TimeCapacityResult`
does not carry a `sources[]` field today — a live-render breakdown for that line would need a
backend/type change and is deferred.
The workbook's `record` sheet is the point-level source of truth; optional `step` and `cycle`
summaries validate parser-derived execution and cycle projections rather than replacing them.
Metadata inspection reads bounded workbook surfaces without scanning the large record sheet, and
exports that omit semantic condition expressions remain explicitly non-applicable to
Chargeability recognition.

The import filesystem picker keeps navigation and recursive selection separate. Its quick-access
standard locations come from `backend/app/services/windows_known_folders.py`, which calls the
Unicode Windows Known Folder API for redirected Desktop/Documents/Downloads and falls back to
home-relative names independently when the API is unavailable or one lookup fails. The response
shape and pinned/recent path persistence remain owned by `routers/files.py`.

The database has a stable instance UUID stored in `AppSetting`. Frontend startup snapshots are
accepted only when both this UUID and the schema revision match, preventing cached summaries from
one database being shown for another.

## Analysis frontend ownership

Analysis routes are adapters around feature-owned views. `frontend/src/pages/AnalysisPage.tsx`
reads the route id or explicit embedding override and renders
`frontend/src/features/analyses/editor/AnalysisEditor.tsx`; it owns no editor state or helpers.
`frontend/src/pages/AnalysesIndexPage.tsx` similarly adapts router/search parameters to
`features/analyses/database/AnalysesIndexView.tsx`. Feature modules do not import route pages.

The analysis feature ownership is split by responsibility:

- `features/analyses/database/` owns the analysis collection, table, summaries, and sample preview;
- `features/analyses/editor/AnalysisEditor.tsx` owns the remaining single-analysis controller and
  screen composition;
- `features/analyses/editor/families/` owns family-specific cards and result presentation;
- `features/analyses/editor/plotting/` owns shared plot presentation, exports, runtime, and style;
- `features/analyses/editor/policies/` owns draft, saved-view, visibility, and multi-source rules;
- `features/analyses/editor/artifacts/` owns saved previews, draft cards, artifacts, and warmup;
- `features/analyses/editor/portable/` owns portable-report orchestration and sharing;
- `features/analyses/workspace/` owns tabs, mounted-editor composition, navigation state, and
  analysis query-cache policy.

The workspace embeds `AnalysisEditor` directly, so the stable direction is
`route page -> feature editor` and `workspace -> feature editor`; the editor then composes the
family, policy, plotting, artifact, portable, protocol, recognition, and workspace owners.

## Plugins and new-analysis links (Spec 139)

`AppChannel::deep_link_kind` in the shell sorts the channel's own links into portable imports, new
analyses and plugin installs. The last two share one event; the window tells them apart and passes them on
unread. A cold start keeps the link until `take_pending_deep_link`. `services/deep_links.py` decodes them;
`services/analysis_links.py` and `services/plugins.py` check what is inside.

- A plugin (`services/plugins.py`, [format](../plugins.md)) is data, never code, stored in `app_settings`. A link
  is used only when the plugin named by its `source` is installed, and the plugin gives the folders. Never open
  a folder or server that came from a link before the user agreed to it: a stranger's network address can
  receive the Windows sign-in. An install link carries a plugin and changes nothing until it is confirmed.
  Nothing in the app may name a particular program.
- The link is untrusted. Size, cell count and every field are bounded there, and its `path` is never
  opened. Only validated relative names are joined to the plugin's folders and the ones the user gave CellXplorer.
- `read` answers from the database. `locate` touches the disk on daemon threads with a deadline, because
  an unreachable share can hold one call for 40 seconds. Neither imports, creates or downloads anything.
- A file name alone never identifies a file. It needs the relative path, or the same recorded device,
  unit, channel and test. Several candidates are shown as ambiguous.
- The dialog confirms and then uses the ordinary inspect, register and analysis routes. A header that
  cannot be read (`metadata_error`) is no failure to `inspect-paths`; the dialog must treat it as one,
  or a damaged file becomes a Cell without data.
- A browser preview has no shell. In development, dispatch `cellxplorer:dev-deep-link` with the link.

## Loading states

Almost every read is served from cache in well under 250ms. A progress indicator shown for that long
is worse than none: the appear/disappear registers as a flicker, and a spinner *means* "this is
slow". `useDelayedFlag` in `features/analyses/editor/AnalysisEditor.tsx` gates them — nothing for
the first 250ms, then a
400ms floor once shown, because without the floor a 300ms load merely flashes at a new threshold.

Hold the container's height whether or not the indicator is showing, so a fast result lands without
reflow. Note that a route can carry more than one indicator: the page-level spinner that fires while
the analysis record itself loads is separate from each plot's, and it is usually the most visible.

## Destructive removal vs analyses

Before cell delete or replicate explode/ungroup, the UI calls `POST /api/analyses/usage`
(`services/analysis_usage.py`) and shows `DestructiveImpactModal`. Analyses left with no
samples are never auto-deleted; the user may opt in via an unchecked checkbox, after which
empty ids are recomputed and deleted.

Cell delete still leaves dangling cell refs as `missing_refs` at resolve time. Replicate
explode/ungroup/delete **does** strip those `replicate_group` entries (and related
exclusions/hidden ids) from analysis specs via `strip_replicate_groups_from_analyses`, so the
editor is not left showing a dead replicate the user already acknowledged in the modal.

Project-tree replicate conversions are backend transactions, not frontend request chains.
`POST /api/replicate-groups` accepts `folder_ids` plus exact `remove_folder_cells` references so
creating, filing, and replacing the selected cell references commit together.
`POST /api/replicate-groups/explode` derives group members server-side, replaces every folder
reference to each group with its cells, strips the group from analyses, and deletes the group in
one commit. Keep these workflows atomic when their UI changes.

## Draft plots

Drafts are **session-only**. They live in the open analysis editor (including keep-mounted
navigate-away) and are never written to the server. Closing the analysis tab, or opening
another plot while a draft is active, prompts **Save** or **Discard**. Killing the app loses
the draft. Server PUTs use `buildStablePersistSpec` so unsaved draft/edited-plot view settings
are not persisted; `selection.entries` (membership) still are. Any legacy `draft_plots` /
`draft_plot` fields are stripped on load and on persist. Portable export also strips them.

Plot sessions are **per family tab**. Opening an analysis or switching to a plot tab uses
`resolveColdOpenWorkspace`: keep a live draft on that tab if one exists; else open a saved
plot on that tab (preferring the last one opened there); else show the empty “No plot yet”
surface. A draft titled “Unsaved plot” appears only after **New**. Never show another tab’s
saved plot under that label. Switching tabs while a draft or dirty saved plot is active
prompts save/discard. **New** lives in `PlotHeader` (right of export). Draft card thumbnails
reuse the saved-plot preview renderer under ids `__draft__:<tab>`, stay in the React Query
memory cache only (`isDraftPreviewPlotId` skips artifact lookup/store), and must not enter
the idle warmup queue or the server plot-artifact API (those endpoints 404 for non-saved
ids and previously retry-stormed until the frontend died).

## Domain ownership

The user-facing scientific hierarchy is:

```text
Cell -> ordered SourceFiles
```

A Cell is the physical scientific object users select and analyse. It owns one ordered chain of
original cycler source files. Interruptions, restarts, channel moves, and restarted protocols with removed
or changed steps remain successive sources in that same chain.

The relational schema still contains `Test` and `TestFile` for compatibility:

```text
Cell -> exactly one internal Test row -> ordered TestFile links -> SourceFiles
```

Every Cell has exactly one internal Test row storing the chain. `Test` is not a user-facing
procedure, grouping, selection, analysis, lifecycle, or monitoring concept. Do not expose Test
names, Target Test selectors, per-Test cards, per-Test tails, or per-Test ordering. Do not create a
second Test merely because a continuation protocol differs. A protocol difference is a source
boundary finding only.

Analysis provenance follows the same Cell-level contract: new scientific results carry the Cell ID,
ordered source hashes, positions, and descriptors, never Test IDs or Test counts. The canonical
resolver rejects zero or multiple internal rows before cache-key, compute, staleness, Library, or
tracked-tail work can flatten an invalid hierarchy.

## Protocol-derived analysis safety (Spec 034.8)

Steps, DCIR, Chargeability, and Rate capability use source-local protocol steps and are fail-closed
when any selected Cell has more than one ordered source. The single backend decision lives in
`analysis_engine.protocol_analysis_guard`; it must run before cache reads, recognition, computation,
or background-job creation. Mixed selections fail as a whole with the structured
`multi_source_protocol_mapping_required` 422 response. Cycles and Time / capacity remain the
supported alternatives.

Saved plot artifact and thumbnail routes use the same guard, so an old pre-guard scientific result
cannot be relabeled as a current preview. The idle warmup coordinator skips guarded protocol plots,
and the frontend mirrors the decision from typed `source_count` values in
`multiSourceAnalysisPolicy.ts`. A future reviewed mapping may use
`(source protocol signature, source-local step index) -> semantic operation`; numeric step IDs,
step types, and C-rate alone are not valid mappings.

Normal writes prevent a second Test row and focused backend tests cover that invariant. Lifecycle
mutations reject a Cell that already violates it. Read-only source monitoring may defensively
flatten malformed legacy rows by their stored compatibility order so a damaged Cell still yields
at most one monitored tail; that fallback is never exposed as a second chain or product mode.

Replicate groups and folders hold references to Cells rather than copies of scientific data.
Analyses own one shared sample set; saved plots own configuration and per-view visibility.

Multi-source continuation stitching lives in `backend/app/services/stitch.py` (Spec 034.1). One
canonical helper maps each **observed** source-local cycle label to exactly one dense global cycle
in stable numeric order; it never infers missing local labels from `max - min + 1`. Stitched cycle
and raw frames retain `source_cycle`, `segment`, and `source_hash`. Segment metadata includes
`source_cycle_start`, `source_cycle_end`, `source_cycle_count`, dense global `cycle_start` /
`cycle_end`, and `incomplete_boundary_unknown: true` (no boundary splice inference). Missing ordered
source caches fail closed: later sources are not remapped as a compact continuation after a gap.
Completeness metadata is exposed through `stitch.stitch_metadata(frame)` and `frame.attrs`. Raw
rows keep source record order; never sort globally by timestamp.

Cycles and Time/Capacity consumers enrich those stitched frames with a path-free ordered source
descriptor list: source file ID, filename, 1-based position, local/global ranges, known start/end
timestamps, and whether the source is the tracked tail. A missing source yields an explicit
`continuation_source_missing` badge and no partial scientific series for that Cell. The analysis
cache version covers the additive provenance arrays, and Plotly boundary markers, hover metadata,
thumbnails, image exports, CSV, and Excel all derive from the same source-aware result. Data exports
use source filenames and hashes only; absolute source paths never leave the backend result contract.

Read-only continuation compatibility inspection lives in
`backend/app/services/continuations.py` (Spec 034.2). `POST /api/imports/continuations/inspect`
reuses header/hash work from import preview, enriches timing and local cycle ranges from existing
caches when available, and returns `pending` plus a background cache build when parse caches are
not ready yet. A source is not complete until both raw timing and current cycle evidence are
available; partial, building, or failed enrichment cannot be submitted. Cache preparation is
deduplicated per source hash/parser/calc version, with a retry cooldown after failures. Findings
and suggested order are deterministic; blocking covers identity violations while protocol,
channel, and local cycle differences remain visible but non-blocking.

Spec 034.3 lifecycle mutations inspect the complete proposed Cell source chain. Canonical
frontend/API operations are Cell-level and the backend resolves the single internal Test row.
Existing Test-level routes may remain only as internal wrappers; they must not enable multiple-Test
product behavior. The same complete-chain proposal drives findings, tracked-tail impact, and final
mutation validation. Staged registration rechecks the inspected hash before writes, and request keys
must be non-empty and unique before inspection or cache work.

Scheduled source monitoring checks only the final source in each active Cell chain. Manual integrity
operations may inspect every ordered source. Each running check captures an immutable scope and
execution contract; incompatible requests start separately instead of changing an existing job.
Before scheduled adoption, the source must still be attached to the Cell, still be final, retain its
captured registered hash, and match the checked stable physical signature. Internal Test IDs may
remain in diagnostics but never define or expose a separate tail.

Backend services own parsing and deterministic scientific calculations. React components own
editing state and visualization state. Server-state copies in React Query are disposable views of
backend records, never an alternative source of truth.

## Desktop updates

Signed application updates are owned by the Tauri shell, not FastAPI. Rust holds the pending update
object and verified installer bytes in `src-tauri/src/app_updates.rs` and exposes three narrow
commands: `check_app_update`, `download_app_update`, and `install_app_update`. The frontend must
not call the generic updater plugin API or store manifest URLs, signatures, or raw installer bytes.

The configured identifier selects the self-update channel. Stable, Beta, and Alpha share the
standard updater state machine but accept only their exact channel version shape before pending
state can change. Alpha has its own identifier, data root, deep-link scheme, updater endpoint, icon,
and native/installer brand. Stable's separate Beta-discovery commands are Stable-only, use the
Rust-owned Beta endpoint and the distinct `PendingBetaInstall` newtype, and stop offering first
installation once the exact Beta uninstall registration is present. Alpha never enters the Beta
bootstrap or Stable-owned Beta-install paths.

Automatic background discovery may emit one native Windows notification per new version when the
user preference is enabled. Display and body-click activation are owned by Rust
(`src-tauri/src/update_notifications.rs` via `notify-rust`); the frontend listens once for
`app-update-notification-activated` and opens the existing update modal. Clicking that notification
restores and focuses the existing `main` window, then opens the modal. It never starts download or
install. Manual **Check for updates** opens the modal directly and never shows a discovery toaster.
Closing the main window to the tray keeps the process alive for later checks; an explicit **Quit**
ends the process, so no further checks or notifications occur afterward.

Every checked update is built with the updater plugin's Windows `on_before_exit` hook, which sets
the shell quitting flag and runs the existing PyInstaller sidecar process-tree cleanup through
`prepare_exit_for_update` in `src-tauri/src/main.rs`. Check and download never stop the backend.
NSIS install and uninstall hooks then perform a separate path-scoped cleanup against the exact
target `$INSTDIR`; the reusable PowerShell predicate rejects sibling installations and protects
the helper's ancestor chain. They must not use the stock shared executable-name shutdown check,
because Stable, Beta, and Alpha intentionally share image names while remaining independently
installable. Pre-hook install errors can return to the frontend with the backend still alive. Once
`on_before_exit` runs on Windows, Tauri exits the process regardless of whether `ShellExecuteW`
successfully opened the installer — there is no post-hook frontend recovery path. User database,
caches, and source files are not touched by update infrastructure.

Both Standard self-update and Stable-owned Beta installation finish the backend session immediately
before installer launch. Session-finish failure is debug-logged and follows the existing updater
policy of continuing to the verified installer. Automatic Beta discovery uses the same preference
interval as Standard updates; schedule-change events cancel and recreate its timers rather than
disabling recurrence. Alpha uses the standard self-update menu and settings path with its dedicated
endpoint and exact `-alpha.N` validation.

For packaging artifacts, signing keys, and the bootstrap-release limitation, see
`docs/windows-packaging.md`.

For schema and cache-version rules, see `docs/database-migrations.md` and the core data rules in
`AGENTS.md`.

## Local API protection and AI access limits (Spec 126.14)

- **Window token.** The Tauri shell makes a random token per launch (`src-tauri/src/backend_token.rs`),
  passes it to the sidecar as `CELLXPLORER_API_TOKEN` and gives it to its own window through the
  `backend_api_token` command. `backend/app/api_guard.py` then requires `X-CellXplorer-Token` on every
  `/api` request except `/api/health` and the connector routes (`403`). Frontend `api.ts` sends it on
  every request (`apiAuth.ts` applies it last; a test scans that no source calls `fetch` outside
  `apiFetch`). Without the variable (`python run.py`, the isolated preview configs) nothing is
  required and one warning is logged. `start-webapp` makes a dev token and the Vite proxy adds the header
  (`CELLXPLORER_DEV_API_TOKEN`, deliberately not `VITE_`-prefixed).
- **Host check.** The request's `Host` name must be `127.0.0.1`, `localhost`, `[::1]` or
  `tauri.localhost` on any port (`421` otherwise), which stops DNS rebinding for GET requests that
  carry no `Origin`. It compares the host name only, because the dev proxy changes the port.
  `CELLXPLORER_ALLOWED_HOSTS` adds names for special setups and tests.
- **Folder scope, hidden names, shared fields** (`services/mcp_access.py`, settings in `AppSetting`).
  `call_tool` builds an `Access` per call and holds it in a contextvar. Out of scope looks exactly
  like "No cell/group/analysis/folder with ID N." Layers: `find_problem` walks every tool input for
  library IDs (`SCOPED_ID_FIELDS`; `test_every_id_field_of_every_tool_is_scoped` fails when a tool adds
  an ID field nobody listed), `mcp_cycles._resolve_samples`, and handler listing filters. A group
  brings its member cells. Resources, prompts, tasks, background calculations, figures and exports go
  through the same tool path. With names hidden every result is passed through `Access.scrub`
  ("Cell 12"; text the assistant wrote is kept), and progress messages, the approval prompt text
  and figure data for a task figure are scrubbed too. The app's own screens use real names; the
  sent record stores what was sent and the app adds `real_names`. Cached saved-plot figures cannot be
  relabelled, so they and `render_saved_plot` are refused while names are hidden.
- **Client setup** (`mcp_client_config.py`, `mcp_client_test.py`). Config files are found through
  `CELLXPLORER_CLAUDE_DESKTOP_CONFIG` / `CELLXPLORER_CODEX_CONFIG` (tests point both at temporary
  files; production only checks existence to detect a client). A write needs the scientist's confirm,
  keeps `<file>.bak`, preserves other entries (Codex TOML: only `[mcp_servers.<name>]` changes) and is
  refused when the file does not parse. "Test" runs the client's bridge command with a 120 s internal
  key and a scripted `initialize`, `tools/list` and `get_library_info`; it cannot check the key stored
  inside the AI client.
