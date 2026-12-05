# CellXplorer AI connection (MCP): feature map

Status on 2026-12-05, branch `codex/spec-126-mcp-sessions` (Spec 126, not yet merged).
`[x]` is implemented and tested; `[ ]` is not built yet. Items marked *(risk)* change or export the
scientist's data and need an explicit permission design before they are built.
The open items are planned in Spec 126 Amendment 2, children 126.5–126.15 (see
`docs/specs/README.md`); the permission design for *(risk)* items is 126.5 (D10).

## 1. Connection and setup

- [x] AI connection switch per channel (Stable, Beta, Alpha), off by default
- [x] Separate "Allow saving new analyses" switch, off by default
- [x] The connector file holds no secret; each client's key is shown once and kept only as a hash
- [x] Settings → AI connection shows the command to copy (`codex mcp add` and `mcpServers` JSON)
- [x] Settings shows when a client last connected
- [x] Installed bridge inside the app's own backend program (no Python needed)
- [x] Different server names per channel, so several editions can be used in one client
- [x] A second backend on the same library cannot break the connection
- [x] Tool annotations (`readOnlyHint` and others): Codex runs the tools without asking by default
- [x] Settings explains Codex's stricter `writes` approval mode (ask before anything but reading)
- [ ] Approval guidance for other clients (Claude Desktop, VS Code) once they are qualified
- [x] "Add to Claude Desktop / Codex" writes the client's settings after a preview and confirmation, keeping a backup (VS Code later)
- [x] "Test" button per client: runs its bridge with a scripted initialize, tool list and library read
- [x] Named clients with their own keys (stored hashed), last call, active sessions, new key and revocation
- [x] Help page for scientists (Settings → AI connection → "How it works"): what the assistant can do, what leaves the computer, approvals, Codex and Claude Desktop setup, example questions

## 2. Security and privacy

- [x] Only the app's own origins may call the backend; other websites are refused
- [x] No tool returns source file paths, raw file headers, cell notes or the activity log
- [x] Unexpected errors return a fixed message; paths and SQL text stay in the app's log
- [x] Library text (cell, group, analysis names) is labelled as data, not instructions
- [x] No tool deletes cells, source files or source data; tools that create or change library objects ask first (create/change policies)
- [x] Deleting an analysis (`preview_analysis_deletion`, `delete_analysis`; Spec 126.18): the title must match, it always asks (no grant or Allow covers it) and only once, in the client's question with what it removes (Specs 126.19/126.20; a client that cannot ask, or a bridge started by a script or shell, cannot delete), and an analysis that changed before the answer is not deleted
- [x] Update one existing saved plot from a task plot (`update_saved_plot`: style, or style and settings; Spec 126.18) without touching the other plots or the samples
- [x] Limits: 20 tasks, 200 actions per task, 24 h idle expiry, figure queue and size limits
- [x] Per-launch token for the whole local API (the window has it; other programs are refused), connector routes use client keys
- [x] Host check against DNS rebinding for the whole API
- [x] Folder-scoped access (the assistant sees only chosen folders, including resources, tasks, figures and exports)
- [ ] Permission per capability (for example values yes, figures no)
- [x] Hide real names from the AI provider: "Cell 12", "Group 3", "Analysis 8" in results, figures, progress and approval text
- [x] Opt-in sharing of channel, cell notes and user metadata entries (off by default; barcodes, remarks and device IDs never)
- [x] Per-task and per-session record of what was sent to the AI provider (tool, size, names, counts, figures; never values), exportable as JSON into Downloads

## 3. Finding and reading the library

- [x] `get_library_info`: library identity, channel and counts
- [x] `find_samples`: cells and replicate groups by part of their name, with paging
- [x] `inspect_sample`: a cell's or group's summary
- [x] `list_analyses`: saved analyses by part of their title, with paging
- [x] `get_saved_plot`: an existing saved plot's cached image without redrawing
- [x] Search by metadata (active material, mass, nominal capacity, area, cycles, format, system, technique, dates, status, tags, folder, group, same protocol); instrument and channel stay private
- [x] `browse_folders`: the folder tree one level at a time, with unfiled counts
- [x] Source list of a cell without paths (formats, systems, techniques, dates, counts, availability)
- [x] `get_protocol`: step structure of a cell source, without path or hash
- [x] `get_analysis`: samples, per-plot visibility and every saved plot's settings (all six families)
- [x] `start_task_from_analysis` (Cycles, Steps, DCIR, Chargeability and Rate capability plots; settings the task cannot express are kept)

## 4. Calculations, by analysis family

### Cycles
- [x] Per-cycle values: capacity, specific capacity, coulombic efficiency, retention and the other Cycles quantities
- [x] Cycle range, retention reference (max of first n cycles, or a given cycle)
- [x] Replicate mean and spread, with or without individual cells
- [x] Normalisation by active mass
- [x] `validate_cycle_settings`: check settings before calculating
- [x] Values identical to the Cycles tab (parity tests)
- [x] X axis other than cycle number (equivalent full cycles, both conventions)
- [x] Diagnostic-cycle handling (hide detected cycles, tolerance, reindex) and every other Cycles card setting (dispersion, minimum cells for a band, skip every Nth, cycle pairing, CE overlay)
- [x] Summary metrics: cycles to 80 % retention, fade per 100 cycles, first-cycle loss (`get_cycle_metrics`)

### Time/Capacity
- [x] Voltage against time or capacity for chosen cycles (`family: "time_capacity"`; `get_task_values` returns columnar curves, 2,000 points per series by default, up to 10,000 with `max_points`)
- [x] Cycle windows, pairing, charge balance, state of charge, current axes and area (settings; shading is kept from a saved plot, not settable)
- [x] dQ/dV and dV/dQ (split by cycle and phase, smoothing window)
- [x] Time/Capacity figures: on since Spec 126.18 ran the real-data gate (`config.MCP_TIME_CAPACITY_FIGURES`)

### Other families
- [x] Steps (`family: "steps"`: segments and targets, quantity, direction, x axis; values capped at 5,000 per series)
- [x] DCIR (`family: "dcir"` and `find_dcir_pulses` to see the candidate pulses before choosing)
- [x] Chargeability (`family: "chargeability"`)
- [x] Rate capability (`family: "rate_capability"`)

### Across families
- [x] Comparison between groups (differences with uncertainty; `compare_groups`, no significance claims)
- [x] Explain how a value was calculated (`explain_quantity`: Cycles, Time/Capacity and DCIR explainers, generated from the app's own)

## 5. Assistant tasks

- [x] `start_task`, `update_task` with revision check, `get_task`, `list_tasks`, `get_task_values`, `finish_task`
- [x] Action log per task, readable by the scientist
- [x] Tasks expire and are limited, with plain-language errors
- [x] Tasks survive an app restart (`mcp/tasks.json` in the data folder; a task that was working loads as failed, expiry still applies)
- [x] Several plots or families in one task (up to 8; `add_task_plot`, `remove_task_plot`, `plot_key`; saved into one analysis)
- [x] A note from the assistant shown to the scientist (`add_task_note`, work)
- [x] Scientist comments that the assistant can read back (`get_task` labels them; 50 notes and comments per task)

## 6. Figures

- [x] PNG, SVG and PDF drawn by the app's own plot builders
- [x] The scientist's window, tab and zoom are not disturbed
- [x] Works with the window minimised (10-minute installed-app run: 11 of 11 figures)
- [x] Queue limits and an "Open CellXplorer" message when no window is open
- [x] Style control: colours and palettes, line widths, markers, per-sample lines, fonts, legend, plot and axis titles, axis ranges, log axes (`set_figure_style`, `get_figure_style`; the same style the app shows and saves)
- [x] Apply the scientist's saved style presets, by style group as the app does (`list_style_presets`, `apply_style_preset`)
- [x] Log axes and a plot title in the app itself (Axes section of the style panel), kept in saved plots and exports
- [ ] Multi-panel figures
- [x] Redraw an existing saved plot at a chosen size and format (`render_saved_plot`, Time/Capacity included); points outside a manual axis range are reported
- [ ] Figures when no app window is open (headless drawing)
- [ ] Measured with the window covered by another app
- [x] The 1-pixel PNG export truncation is fixed in the app's own export (scale from the rounded layout; a 1000 px request is 1000 px wide)

## 7. Saving and handing over

- [x] `save_as_new_analysis`: a new analysis with one plot, safe to retry
- [x] Saved analysis records that the assistant made it (provenance and activity entry)
- [x] Open lists refresh when the assistant saves
- [x] Open a copy: the scientist gets the task as their own analysis
- [x] Add the task's plots to an existing analysis (`add_plots_to_analysis`, change; new samples are hidden in the earlier plots, a write guard refuses and retries once if the analysis changed meanwhile)
- [x] Put an analysis in a chosen folder (`file_analysis`, and `folder_id` on `save_as_new_analysis`)
- [x] Create a replicate group (`create_replicate_group`, create; the app's own rules)
- [x] Rename a cell (`rename_cell`, change, `destructiveHint`; the old name stays in the activity log). Editing notes stays out (notes are private)
- [x] Export values as CSV or Excel into the scientist's Downloads folder (`export_values`; never overwrites, listed in the header's Downloads)
- [x] Export a figure (`export_figure`) and a portable HTML report without source files (`export_portable_report`) into Downloads
- [x] The editor never silently overwrites an analysis changed elsewhere (`expected_modified_at` on `PUT /api/analyses/{id}`; the editor reloads it and says so)
- [ ] Import new source files *(risk)*

## 8. What the scientist sees

- [x] Activity Center → AI activity: tasks, state, last action, history
- [x] Badge in the header while tasks exist
- [x] Watch live: the task's figure drawn with Plotly from its latest result, plots as tabs, the action log, updated every 2 s while open (never changes the task)
- [x] Take over a task (state `held`: the assistant's work and change calls are refused), hand back the scientist's plot settings as a new revision, or release it
- [x] Windows notification when the assistant creates or changes something (`ai_change`, own preference, click opens the task or analysis)

## 9. MCP protocol features

- [x] stdio transport, JSON-RPC 2.0, `tools/list` and `tools/call`
- [x] Structured results plus a text summary
- [x] PNG as image content; SVG and PDF as resources
- [x] Progress notifications for long calculations
- [x] Cancellation of a running call (withdraws its approval, queued figure and background calculation)
- [x] Several calls at once (up to 4), replies in any order
- [x] Approvals asked only in the AI client by MCP elicitation: Allow once, Allow <category> for this session or Deny (deletions and accepted findings once or Deny); Codex 0.173 forwards them to the conversation (Specs 126.19/126.20)
- [x] Nothing is asked in CellXplorer's window: no approval cards, badge or notification (Spec 126.20)
- [x] A client that cannot show the question (no form elicitation, or a bridge started by a script or shell) is refused at once with what would make it work; an unanswered or dismissed question is withdrawn and nothing runs (Spec 126.20)
- [x] Working guide at connect (`initialize.instructions`), as `get_working_guide` and as `cellxplorer://guide` (Spec 126.19)
- [x] Resources: cells, groups, analyses, saved-plot figures and task figures as `cellxplorer://` resources
- [x] Prompts: compare retention, summarise a cell, rate capability, explain a quantity
- [x] Resource links for task figures over 2 MB instead of inline bytes
- [ ] Remote access (Streamable HTTP), work after the app is closed

## 10. Reliability

- [x] The bridge reconnects after the token changes, without restarting the client
- [x] A window that closes mid-figure gives the figure back to the queue
- [x] Clear messages when the app is closed or the connection is off
- [ ] Update the app while a client keeps the bridge connected
- [x] Long cold calculations beyond the 180 s budget (background job with progress; "Still calculating" after 150 s)

## 11. Qualification

- [x] Unit, parity and privacy tests; preflight passes
- [x] Installed-app checks: bridge, two libraries side by side, saving, limits, minimised window
- [x] Codex qualified as a real client (all tools, PNG seen by the model, SVG/PDF as resources, repeat-safe save)
- [ ] A second real client (Claude Desktop or VS Code) qualified
- [ ] Full acceptance walkthrough with a real client (replicate group, turning the connection off)
- [x] A set of 21 typical scientist questions with checked answers (`docs/mcp-question-set.md`; `scripts\check_mcp_question_set.py` checks them against the tools in-process). Running them through a real client is pending the scientist's approval (126.15)
