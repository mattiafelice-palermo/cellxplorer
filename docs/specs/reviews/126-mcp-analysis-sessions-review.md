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

# 126 — Driving CellXplorer analyses through MCP: review 2

Independent read-only review of `main...bf7b71ef` on `codex/spec-126-mcp-sessions`, cumulative
over the whole feature with the focus on children 126.5–126.15 (2026-12-05). The reviewer found
the approval state machine, call cancellation, calculation jobs, task locking, client keys, the
window-token and Host guards, the config-file refusal paths and the route refactors sound. It
reported seven important defects and a set of smaller ones. Each was confirmed with a failing
test or a probe before it was fixed; the resolutions are below.

**Incident during the review.** A reviewer probe called `export_values` on a fresh data root and
wrote a 336-byte synthetic `TC task.csv` into the real Downloads folder (exports go to the
`download_folder` setting, else the user's Downloads; there is no environment override). The
reviewer deleted it, and its absence was confirmed. `docs/agent-knowledge/architecture.md` now
says that any test or probe that can export must set `download_folder` first.

## Findings

### R2-F1 — important — A client key could answer its own approvals

"Approve in the AI client too" was on by default, and `client-decision` needed only the client
key and the caller's own session. A client that can run commands could read its key, start a call
with an elicitation form and answer `all` itself, granting everything for the session. Resolved:
the setting is off unless the scientist turned it on (`mcp_connector.approve_in_client` is
`== "1"`). An answer from the client may only be Allow once or Deny: the bridge's form offers just
those two, `client-decision` returns 422 for any grant, and `mcp_approvals.decide(via="client")`
refuses grants as well. Session and "allow everything" grants are given only in CellXplorer. The
Settings switch and the help say that turning it on trusts the client program.

### R2-F2 — important — "Hide real names" was defeated by short assistant strings

Kept strings (task titles and plot names) shielded every name that contained them, so a task
titled "ll" made every later result show real cell names. Resolved: `Access.scrub_text` matches
names on the whole text and leaves a match alone only when it lies entirely inside an
assistant-written span; a value is kept as written only in the assistant's own fields (title,
plot name, subtitle, note, comment).

### R2-F3 — important — Source file names were returned while names were hidden

`inspect_sample`, `get_protocol` and the `cellxplorer://cell/{id}` resource returned file names
that usually contain the cell's name. Resolved: while names are hidden they read
"Source N.ext" (`Access.source_name`).

### R2-F4 — important — Figures of a shared analysis showed unshared samples

`get_saved_plot`, `render_saved_plot` and the saved-plot image resources did not apply the
entry-level scope check that `start_task_from_analysis` applies. Resolved: `mcp_access.figure_problem`
withholds the figure (a note in `get_saved_plot`, a refusal in the other two). Rows of samples
outside the shared folders no longer carry their IDs.

### R2-F5 — important — Time/Capacity values hid the engine's decimation

Values were shaped from the compact overview, already cut to at most 14,400 points over all cells,
yet reported `downsampled: false` and the decimated point counts. With many cells whole cycles
disappeared and voltage ranges were wrong (golden cell 101 cycle 11: 3.46–3.46 V instead of
2.80–3.65 V). Resolved: when the engine sampled the overview, `mcp_time_capacity.shape_values`
takes per-cycle facts from the full-detail rows of the image export (the session is passed in
explicitly). If those are unavailable, the result is flagged as a sample and lists cycles without
values. Tested against the exact golden rows at the default and at 800 points.

### R2-F6 — important — `capacity_reached` was a running total

It was the cumulative coordinate of the consecutive capacity axis (1.99, 3.97, 5.94 mAh for three
~1 mAh cycles). Resolved: replaced by `capacity_span`, the cycle's span on that axis, which equals
charge plus discharge throughput; tested against the golden cycle values.

### R2-F7 — important — Recompute overwrote plots the AI had added

The compute route wrote the editor's spec back without a precondition. Resolved: the route
accepts `expected_modified_at` and refuses a stale write with 409 `analysis_changed`, checked
again under the write lock after a long computation. The editor's Recompute goes through the
persist guard's `run`, like a save: serialized with saves, repeated once when only bookkeeping
moved, and otherwise the server's analysis is reloaded with the "changed elsewhere" notice.

## Smaller points

- **R2-F8 — the bridge test that failed under load was a test-ordering bug.** The helper discarded
  messages read while waiting for a reply, so a cancel notification sent before the reply was
  lost. The product's order is valid either way. The helper now keeps a backlog, which fixes this
  and every similar test in the file.
- **R2-F9 — a client prompt could open after the approval was answered.** The bridge records
  resolved approval IDs and checks them under the same lock that registers a prompt.
- **R2-F10 — AI changes did not refresh open views.** Every change event now invalidates the
  queries of what it touched (`changeInvalidationKeys`), whatever the notification preference.
  The poll advances only after the events arrive, retries after a failure, and collapses more than
  three toasts into one.
- **R2-F11 — metrics tools accepted settings they ignore.** They now refuse them by name, including
  `exclude_check_cycles_every_n=1`. `compare_groups` keeps member counts and notes. The
  unfinished-last-cycle note names `cycles_to_80_pct` only when it is that cycle, and the
  definition says what the engine does when the whole range is already below 80 %.
- **R2-F12 — exports.** `export_values` reports `downsampled`, `truncated` and `engine_sampled`;
  `max_points` is bounded at 10,000; thinning keeps each bucket's ends and finite extremes.
- **R2-F13 — name scrubbing rewrote numbers.** Machine fields (IDs, `*_at`, durations) are never
  scrubbed; number-only names shorter than four characters are replaced only as a whole value,
  and longer ones not inside dates, times or decimals. Accepted limit: a cell named "12" is not
  hidden when it appears inside a longer free-text sentence.
- **R2-F14 — tasks were shared between clients.** A task stores its client; other clients get
  "Unknown task" and do not list it. Tasks from before this change are visible to the app only.
- **R2-F15 — a name oracle in `create_replicate_group`.** A name taken by a group outside the scope
  is refused with a neutral message and no ID.
- **R2-F16 — a task figure drawn before names were hidden stayed readable.** Such a figure is
  refused while names are hidden; the assistant is told to redraw it.
- **R2-F17 — client config files.** Comments next to CellXplorer's entry are kept; `.bak` holds the
  user's original and is never overwritten, later backups are timestamped (last three) without
  CellXplorer's key; a symlinked config is written through to its target (not exercised here:
  creating symlinks needs a permission this machine lacks); the copied `codex mcp add` command
  single-quotes arguments for PowerShell.
- **R2-F18 — frontend flows.** A refused Take over deletes the copy it made (not when only the
  response was lost); the render host reports failures other than "no longer claimed"; revoking one
  client leaves another's new key visible; New key asks first; a handled conflict no longer marks
  the editor dirty.
- **R2-F19 — approvals and task content.** The approval hash of a tool with a `task_id` includes
  the task's revision. The bulk guard checks and counts a run in one step (35 concurrent claims
  give exactly 20).
- **R2-F20 — the window token is in the sidecar's environment.** Accepted limit: any process of the
  same Windows user can read it, as it can read the database.
- **Nits resolved:** the task module's docstring; a busy calculation no longer fails the task; the
  app's change toast shows real names (the sent record stays scrubbed); the prompt's `cycles`
  argument is quoted; `mcp_calc_jobs.calculate` documents its `db.close()`; the
  `same_protocol_as_cell` limit counts only shared cells; the rate comparison's 5,000-point cut is
  flagged; Revoke follows the style guide's destructive button; the `scopeUpdate` policy is the one
  the component uses.

## Answers to the reviewer's questions

- `tasks.json` rewritten whole: kept (at most 20 tasks, atomic writes).
- `db.close()` inside `calculate`: kept, now documented.
- Out-of-scope task refusal: kept; it names nothing.
- `hide_diagnostic_cycles` on the metrics tools: now refused (R2-F11).

## Verification

`python -m unittest discover tests -p "test_mcp*.py"`: 624 tests OK (1 skipped, the symlink case).
`node --test frontend\tests\*.test.ts`: 1267 pass. `python scripts\check_mcp_question_set.py`: 20 of
20; `--check-doc`: current. Browser (isolated library, 1400x900): the approve-in-client switch is
off with the new text, Revoke is red, New key asks "Make a new key?". `python scripts\preflight.py`:
PREFLIGHT PASSED, exit 0, first run (305 test files/modules, 4/4 stages).

# 126 — Driving CellXplorer analyses through MCP: review 3

Independent read-only re-review of the review-2 fixes (`bf7b71ef..2b6764a3`) and their
interaction with the rest of the feature (2026-12-05). The reviewer found no blocker in the
science or the approval model and confirmed R2-F1, F2, F4, F6–F8, F11, F12, F15–F17 as fixed. It
reported two important and five minor findings, all follow-ons of the review-2 fixes; each was
fixed with a test.

## Findings

- **R3-F1 — important — badges still carried real source file names.** `mcp_cycles.plain_badges`
  returned `file` for offline, changed, exploratory-MPR and protocol badges, which every values
  tool includes. Resolved: while names are hidden the file reads "Source N.ext" (position in the
  cell's chain), a file name inside the detail text is replaced the same way, and an unresolvable
  file is dropped.
- **R3-F2 — important — the R2-F5 fix removed the bound on Time/Capacity answers.** Exact
  per-cycle facts are kept, and the returned curves now share a total budget (15,000 points by
  default, `max_total_points` to change it; `max_points` stays the per-series ceiling). Golden
  cell 101, all 193 cycles, defaults: 4.25 MB before, 474 KB after. The full-detail pass goes
  through the call path (`mcp_calc_jobs.run_inline`, with progress and cancellation), the row
  grouping is vectorised, and a six-entry cache keyed on the data signature, selection,
  computation, settings and budgets answers repeats.
- **R3-F3 — minor — a client prompt did not reappear after a timed-out wait.** The backend sends
  `approval_resolved` only when an approval was answered or withdrawn, and the bridge keys its
  resolved set by call and approval and clears it when the call ends.
- **R3-F4 — minor — the task-figure resource ignored client ownership.** It now answers "Unknown
  task" to another client.
- **R3-F5 — minor — export file names carried real names.** While names are hidden, a portable
  report is saved and reported as "Analysis N.html" and value and figure exports as
  "CellXplorer export - <task> - <plot>"; the file on disk has the reported name.
- **R3-F6 — minor — an "Allow once" could run on a task changed during the wait.** The revision is
  checked again after the approval, and an approval whose task revision moved is withdrawn so it no
  longer counts toward the per-session limit.
- **R3-F7 — minor — an open editor kept showing the old analysis after an AI change.** A clean
  editor (no unsaved edits, no save or Recompute in flight, no plot being drafted) now adopts a
  newer analysis quietly; a bookkeeping-only change moves only the baseline; mid-edit the refusal
  path still decides (`externalChangeDecision`, `AnalysisPersistGuard.observe`). Reviewer's
  addition: only a strictly newer `modified_at` counts, so a refetch that started before the
  editor's own save cannot replace the newer version. Covered by policy tests; not driven in the
  browser.
- **Nits resolved.** Recompute takes its new baseline from the compute response
  (`analysis_modified_at`, `analysis_spec`, returned only when the request carries
  `expected_modified_at`, as a copy so a cached result is never changed) instead of a later GET; a call refused for another
  client's task no longer enters that task's sent record; a call refused after the bulk-guard claim
  gives its slot back. Accepted: the first `.bak` is the user's file byte for byte, so it holds a
  key only if the user had already pasted CellXplorer's entry by hand.

## Verification

`python -m unittest discover tests -p "test_mcp*.py"`: 644 tests OK (1 skipped, the symlink case).
`node --test frontend\tests\*.test.ts`: 1274 pass. `python scripts\check_mcp_question_set.py`: 20 of 20.
Preflight: the first run failed in `tests.test_analysis_family_workers` and
`tests.test_profile_analysis_families`: the compute route added the new baseline fields to every
provenance-saving compute and wrote them into the result, which can be the cached object. Fixed as
described above; the two modules and `tests.test_mcp_review2_editor` passed (30 tests), then
`python scripts\preflight.py`: PREFLIGHT PASSED, exit 0 (308 test files/modules, 4/4 stages).

# 126 — Driving CellXplorer analyses through MCP: review 4

Independent read-only re-review of the review-3 fixes (`2b6764a3..c7b5cfa7`), 2026-12-05. The
reviewer confirmed R3-F1 to R3-F7 and the nits as fixed: approvals, the bridge, export naming,
task-figure ownership, the compute-route baseline and the editor's quiet adoption, with no science
defect and no way for the editor to lose unsaved or just-saved work or to loop. One important and
two minor findings remained, all in the new Time/Capacity answer cache and budget.

- **R4-F1 — important — the Time/Capacity answer cache froze badges, including real file names.**
  A repeat call after "Hide real names" was turned on returned the badges rendered while names
  were shown. Resolved: badges are never cached; every call, hit or miss, renders them from the
  current result under the current setting. Test: toggling hiding between two identical calls.
- **R4-F2 — minor — the cache froze source-availability badges** (offline, changed), which are
  outside the data signature. Resolved by the same change; test: a second call without the badge
  returns none.
- **R4-F3 — minor — exports were cut to the 15,000-point answer budget.** A file is not sent to the
  assistant, so `export_values` now asks for up to 200,000 points over all curves (its own
  `max_total_points` input), reports `total_budget_applied`, and its note names the total budget
  when that was the limit.
- **Nits.** The total budget is shared only over the series that can be returned (400), not 800.
  Accepted: the per-series floor of 4 points can exceed a tiny `max_total_points`; the phase
  coding in `_groups` stays a comprehension (output matched the old loop); the post-gate revision
  check can refuse a call that needed no approval in a tiny window (the tool's own
  `expected_revision` would refuse it anyway); two identical in-flight calls that join one
  approval share one client prompt entry (predates this work); a quiet reload returns a clean
  editor to its opening view (nothing is lost).

Verification: `tests.test_mcp_review4` (5 tests) plus the related Time/Capacity, privacy, export
and science modules, 102 tests OK. `python scripts\preflight.py`: PREFLIGHT PASSED, exit 0, first run (4/4 stages).

# 126 — Driving CellXplorer analyses through MCP: review 5

Independent read-only re-review of the review-4 fixes (`c7b5cfa7..9e4a3aff`), 2026-12-05. The
reviewer confirmed R4-F1 to R4-F3 as fixed and found nothing else in the cached Time/Capacity
answer that depends on state outside its key (names, scope, client, data, settings, time). No
security, privacy or data-safety defect. One important finding, one minor and two nits.

- **R5-F1 — important — dQ/dV and dV/dQ curves past the 400th row group came back with 4 points.**
  The point budget was shared over the first 400 row groups, but a rest phase (no derivative) or an
  empty direction is a group that is never returned, so on golden cell 101 (193 cycles) 111 of 362
  series from cycle 134 on were cut to 4 points, even at 200,000 points with no budget note.
  Resolved: `_shape` first decides which series will be returned (finite values, then the 400 cap),
  shares the budget over exactly those with their returned sizes, and indexes the shares by
  returned series; `total_budget_applied` uses the same list. Tests: 200 cycles of
  charge/rest/discharge return 400 series of full length at 200,000 points and an even 20 points
  each at 8,000 (both failed before the fix).
- **R5-F2 — minor — the answer cache was bounded by entry count, not size.** An export-sized result
  (up to 200,000 points) could hold tens of MB per entry. Resolved: only answers within the default
  budget (15,000 points) are cached. Test: an export-sized call leaves the cache empty.
- **R5-F3 — nit — nothing checked that `export_values` asks for the export budget.** Test added:
  with `_get_task_values` patched, `_export_values` passes 200,000.
- **R5-F4 — nit, accepted — a ragged export table is built in full.** At the default 2,000 points
  per series it is at most 4.8M cells; only the 10,000-point maximum with 400 very uneven series
  reaches about 200 MB for a moment. Streaming rows would remove it; left as is.

Verification: `tests.test_mcp_review4` (9 tests) OK. All `test_mcp*` modules with
`tests.test_analysis_family_workers` and `tests.test_profile_analysis_families`: 689 tests OK (1
skipped, the symlink case) once a keyword typo in the new cache test was corrected.
`python scripts\preflight.py`: PREFLIGHT PASSED, exit 0, first run (4/4 stages).

# 126 — Driving CellXplorer analyses through MCP: review 6

Independent read-only re-review of the review-5 fixes (`9e4a3aff..a24ac6d9`), 2026-12-05. The
reviewer confirmed R5-F1 to R5-F3: a 400-run fuzz over all four views found the budget shared
exactly over the returned series with none on the floor, non-derivative answers were byte-identical
to the old module, and on golden cell 101 (193 cycles) no curve came back at 4 points in any view.
It found no security, privacy, ownership or approval defect. One important finding (older than
review 5), one minor and two nits; all fixed with tests (`tests/test_mcp_review6.py`).

- **R6-F1 — important — a Time/Capacity export silently dropped every curve past the 400th.** The
  cap was reported only in the answer's free-text note, which the export result did not carry, so
  a file for three 193-cycle cells held 400 of 579 curves and read as complete. Resolved: a capped
  answer carries `series_capped` and `series_omitted`, and `export_values` refuses it before
  writing anything ("export fewer cycles or samples, in several files if needed"), like the
  row-limit refusal. The export result also carries `cycles_without_values` and the "Some values
  are empty" note.
- **R6-F2 — minor — a false "Only the first 400 series" note.** On dQ/dV over exactly 200 cycles
  ending in a rest, the cap was flagged with nothing left out. Resolved: the sizing pass counts
  every returnable series and the cap is reported only when that count exceeds 400, with both
  numbers.
- **R6-F3 — nit — "Some values are empty" could describe a cell not in the answer.** Current
  columns are now built only for traces that return series.
- **R6-F4 — nit — the sizing pass kept every trace's arrays.** A trace that returns no series now
  keeps none, and current columns are built per trace during shaping.

Verification: `tests.test_mcp_review6` (6 tests) and the updated cap assertion in
`tests.test_mcp_time_capacity`; all `test_mcp*` modules with `tests.test_analysis_family_workers`
and `tests.test_profile_analysis_families`: 686 tests OK (1 skipped, the symlink case);
`python scripts\check_mcp_question_set.py`: 20 of 20.
`python scripts\preflight.py`: PREFLIGHT PASSED, exit 0, first run (4/4 stages).

# 126 — Driving CellXplorer analyses through MCP: review 7

Independent read-only re-review of the review-6 fixes (`a24ac6d9..46a496ab`), 2026-12-05.
**Verdict: clean for merge.** The reviewer confirmed R6-F1 to R6-F4 (a 300-run fuzz always
returned `min(returnable, 400)` series, with `series_capped` exactly when more were returnable),
and its sweep of the answer cache, the dispatch gate, client ownership, approvals and export
naming found no important defect. Two minor points and a nit were fixed anyway, with tests in
`tests/test_mcp_review6.py`.

- **R7-F1 — minor — a cell ending exactly at the 400th series lost its `cycles_without_values`.**
  A valueless group met after the cap marked the cell as cut. Resolved: only a group that would
  have been returned does. A cell that really is cut still reports none (by design).
- **R7-F2 — minor — the capped-export refusal was not actionable in Continuous time**, where the
  cycle window is ignored. Resolved: `cap_advice` says so and tells the assistant to set
  `time_reference` to `selected_range` first; the answer carries it as `series_cap_advice` and the
  export refusal quotes it.
- **R7-F3 — nit — the refusal said "one per sample and cycle" also for dQ/dV and dV/dQ,** where a
  curve is per sample, cycle and phase. Resolved in `cap_advice`.

Verification: all `test_mcp*` modules with `tests.test_analysis_family_workers` and
`tests.test_profile_analysis_families`: 689 tests OK (1 skipped, the symlink case);
`python scripts\check_mcp_question_set.py`: 20 of 20;
`python scripts\preflight.py`: PREFLIGHT PASSED, exit 0, first run (4/4 stages).

# 126 — Driving CellXplorer analyses through MCP: real-client qualification defects

Found while qualifying an installed test build (separate identity "CellXplorer MCP Test", own data
root) with Codex 0.165.0 (`codex exec`, GPT-6.1 Terra, priority tier), 2026-12-05. The full
qualification record belongs to Spec 126.15; these are the defects it surfaced and their fixes.

- **D1 — important — the second policy change failed with `UNIQUE constraint failed:
  app_settings.key`.** Sessions use `autoflush=False`, so `db.get` did not see a row added
  earlier in the same request and a second `add` followed. Resolved: `mcp_connector._set` and
  `mcp_clients._save` flush after adding (`0e428b37`).
- **D2 — important — a killed client left its session active.** A bridge that is killed never
  closes stdin, so the session stayed "connected" with its grants until idle expiry. Resolved:
  the bridge reports its pid and creation time with each call; the backend checks liveness at
  most every 5 s per session and ends a session whose bridge is clearly gone through the
  explicit-end path. Unknown verdicts or failing checks never end a session. While reviewing
  this, a re-entry was found: listing approvals looks up sessions, which could end a dead
  bridge's session and remove answered approvals from the dictionary being iterated
  (`RuntimeError`). Resolved by iterating a snapshot (`c912026a`).
- **D3 — minor — Steps charge time of discharge steps was silently all zeros.** Resolved: the
  direction is optional and taken from the chosen steps' kind; an explicit direction that
  contradicts every chosen step is refused, naming the steps' kind.
- **D4 — nit — a refused Time/Capacity figure was logged as succeeded.** Now "failed".
- **D5 — minor — Steps and DCIR segments required a name.** Names are optional ("Step 71",
  "Steps 28–29", "Pulse 28–29"), made unique, and saved like explicit names.

Verification: `tests.test_mcp_qualification_fixes` (20 tests; the re-entry test fails without the
snapshot); `python scripts\preflight.py`: PREFLIGHT PASSED, exit 0, first run (4/4 stages).
