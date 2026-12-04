# 126 — Driving CellXplorer analyses through MCP: review 1

Independent read-only review of `main...2bffd3ee` on `codex/spec-126-mcp-sessions` (children
126.1–126.4, 2026-12-04). The reviewer found the token handling, tool authentication, the
read-only guarantee, cache-key parity with the editor, task revisions, the render queue's claim and
upload checks, the stdio bridge and the render host sound. Three important defects and a set of
smaller ones were reported. Each was checked against the code before acting; the resolution of
each is recorded below.

## Findings

### F1 — important — The figure long poll stopped file-search indexing

Every `/api/` request outside a short exemption list counts as foreground work while it runs, and
indexing waits for a quiet second. The figure long poll is always pending while the AI connection
is on, and Activity Center's badge polls the task list every 3 s, so indexing and the folder watcher
never started.

**Resolved.** `/api/mcp/render-queue/…`, `/api/mcp/tasks…` and `/api/mcp/settings` are exempt in
`index_admission.foreground_request`; tool calls still count as foreground work. Test added.

### F2 — important — A second backend on the same data root broke the connection

Lifespan startup runs before uvicorn binds its port, so a second backend (for example `run.py`
next to the app) rotated the token and rewrote `connector.json`, failed to bind, and then deleted
the file on shutdown. The running backend kept working, but the bridge found no file.

**Resolved.** `connector.json` records the owning backend's PID. Startup leaves a file alone while
its owner is still running (a hard-killed owner's file is replaced as before), and shutdown removes
the file only if this process wrote it. Tests cover a live owner (the test runner's parent), a
finished process and shutdown.

### F3 — important — Unexpected exception text reached the model

A handler fault returned `str(error)`, and a failed task calculation wrote the same text into the
task's action log. A `FileNotFoundError` or SQL error can carry a source path or row values, which
D2 keeps away from the AI provider.

**Resolved.** Anything other than a `ToolInputError` returns a fixed message that points to the
application log, and the action log says "Calculation failed: internal error". The exception stays
in the log. Tests check that a path in the exception reaches neither the result nor the task.

## Smaller points

- **F4 — Other websites could still send requests.** CORS only hides responses; a `no-cors` POST
  with no content type still ran, and FastAPI parses it as JSON. A GET claim could also be sent
  from any page. Resolved: a middleware answers 403 to any non-preflight request whose `Origin` is
  not one of the app's own; the claim is now `POST /api/mcp/render-queue/next` and must be JSON.
  A `Host` allowlist against DNS rebinding of the general unauthenticated `/api` was not added: it
  is outside this feature (D1), and a rebinding page's POSTs carry its own origin and are refused.
- **F5 — A closed window's long poll could take a figure.** Resolved in two layers. After a claim
  the route checks whether the client is still connected and, if not, puts the request back
  (verified under a real uvicorn server). That alone was not enough: reloading the page while a
  figure was requested still failed after 60 s in the development app, because the Vite proxy keeps
  the backend connection open after the browser aborts. So a claim must also be acknowledged: the
  window fetches the figure's result at once, and a claim not acknowledged within 5 s goes back to
  the queue, with waiting polls re-checking every second. Live: the same reload race now returns
  the figure after 13 s. Tests added for both layers.
- **F6 — An analysis saved by the AI did not appear in open lists.** Resolved: the header badge's
  task poll compares the saved-analysis IDs and refreshes the analysis, folder tree and activity
  queries when a new one appears (policy test added).
- **F7 — A request ID was matched across all tasks.** Resolved: a repeat save must match both the
  request ID and the task; the lookup uses `json_extract` instead of loading every analysis. Test
  added for a reused ID in a later task.
- **F8 — Viewing a task in Activity Center kept it alive and moved it to the top.** Resolved: the
  app reads a task without refreshing its idle time, and rows are ordered by their last action.
  Test added.
- **F9 — An app update stops connected bridges.** The installer stops every process under the
  installation folder, which includes `cellxplorer-backend.exe --mcp-bridge`. Documented in
  `docs/windows-packaging.md`; a client that restarts its server immediately during the quiet
  checks is not yet tested and belongs with the 126.4 installed-app run.
- **F10 — Tests that proved less than they claimed.** Resolved: the parity tests run the compute
  route with `recompute` so it calculates on its own; the value cap is exercised through
  `get_cycle_values` (group mean, members and a cell); "reads do not write" now watches every
  INSERT/UPDATE/DELETE. That last test found `get_library_info` could create the library identity,
  now read-only. The shared Cycles compute path's `source_files.location_status` refresh is the
  same availability bookkeeping as opening the analysis in the editor and is accepted.
- **F11 — Status lines claimed more than the evidence.** Resolved: the parent, 126.3, 126.4 and the
  specs index now say real-client qualification and the minimised-window run are open (the
  minimised-window run has since passed in an installed build; see 126.4); the parent's
  D4 no longer lists an x axis setting; 126.2 and 126.3 record that the text block repeats the JSON
  and that the header badge polls while the connection is on. The PNG parity evidence compares
  against the export builders used by the card's export, not against a click on the card's button;
  the 126.3 record already says so.

## Nits

- **Resolved:** `render_figure` releases its database connection before the up-to-80 s wait; the
  image upload is refused on `Content-Length` before the body is read; a connect timeout is
  reported as "did not answer in time" and a cut-off reply as a tool error instead of `-32603`; a
  blank title is refused; `update_task` rechecks `finished` after validation; "Open saved analysis"
  reads the analysis first (tab title; a deleted analysis gets a notice); the AI tab falls back to
  Updates when it disappears; a queued figure is no longer withdrawn with "Open CellXplorer" while
  a window is drawing an earlier one (it waits one more draw and then says the app is busy).
- **Accepted:** a finished task can still be read, drawn and saved ("finished" is a label for the
  scientist, and saving a finished task is useful); turning the connection off keeps the
  "Allow saving" choice, which the switch shows when it is turned on again; a hard-killed backend
  leaves a still-valid `connector.json` until the next start, which D1 already accepts; the
  180 s bridge budget does not cover every cold calculation, and a retry then reads the cache.
- **Resolved:** `hidden_in_plot` for a directly selected cell was also true when the cell was
  hidden only inside a group entry. Exclusions name their entry, as in
  `analysis_engine.exclusion_for_unit`; the flag now matches the cell's own entry or a legacy
  cell-wide exclusion (test added).
