# 126 — Driving CellXplorer analyses through MCP

**Status** — Revised 2026-12-04 after owner review; accepted for implementation on
`codex/spec-126-mcp-sessions`. This parent is not implementable on its own. Its children are
implemented in order on the shared branch, each with its own reviewed, pushed checkpoint.
The first delivery (126.1–126.4) is implemented, the 10-minute minimised-window run passed in an
installed build, and Codex is qualified as a real client. Amendment 2 adds children 126.5–126.15,
which complete the feature in four rounds.
**Merged to `main` 2026-12-06 by owner decision** with children 126.1–126.20 implemented, before
the final review and the remaining 126.15 real-client qualification items; those stay open, and
later work on this feature continues on a new branch from `main`.
Review document: [review 1](reviews/126-mcp-analysis-sessions-review.md).

**Amendment 5 (2026-12-05, owner request).** To finish an analysis without the desktop window the assistant may update one saved plot of an existing analysis from a task plot, draw Time/Capacity figures (after the D9 gate run on the MCP Test library's real recordings) and delete one analysis. D2 changes: deleting an analysis (its spec, tags, collection links and cached plot images, never cell data) is allowed, always asked in CellXplorer whatever the change category allows. Child 126.18 adds these.

**Amendment 6 (2026-12-05, owner request).** The connection gives the assistant a working guide at connect (and as a tool and resource), and a scientist who turned on "Approve in the AI client too" can also answer a deletion in the client's own question, which shows its consequences; never when the bridge was started by a script or shell. Approvals bind to the target's state, and a pending result says why the client did not ask and where to answer. Child 126.19 adds these and amends 126.18 decision 5.

**Amendment 7 (2026-12-05, owner decision).** "We never ever must have any request to be accepted in CellXplorer; all permission questions happen in the AI client." CellXplorer no longer asks anything in its own window: no approval cards, no header badge or count, no approval notification and no "Approve in the AI client too" switch. Every approval is a question in the AI client (Allow once, Allow <category> for this session, Deny; deletions and accepted findings once or Deny). A client that cannot show the question, or a bridge started by a script or shell, is refused at once, and an unanswered or dismissed question is withdrawn with nothing run. A session grant may now come from the client (reversing Review 2 R2-F1). D10's approval cards and 126.19 decisions 2, 3, 6 and 7 are superseded where they rely on the card. Child 126.20 makes these changes.

**Amendment 4 (2026-12-05, owner request).** After using the connection from Codex on a real
library, the owner decided that the assistant should know source paths and checksums (also in
bulk), should import files as new cells with or without continuations, attach continuations, merge
a separately imported continuation cell into the cell it continues, and search and drive the file
index. Child 126.17 adds these. D2 changes: source paths and checksums become an opt-in field
(*File paths and checksums*, off until ticked); importing and continuation work are create and
change calls behind D10; the one removal the assistant can cause is the empty shell of a cell whose
sources were merged into another, and only when nothing else uses it. Barcodes, remarks, device
identifiers, raw headers and the activity log stay withheld; the assistant still never deletes
data, source files or a cell that holds data. Child 126.17 is implemented (2026-12-05).

**Amendment 3 (2026-12-05, owner request).** After the first real-client qualification the owner
asked for fewer round trips and for full-resolution data the assistant can analyse itself. Child
126.16 adds batch forms of the task, values and style calls, a step table, lifetime numbers at any
threshold, and a raw data file per cell. The file is written by the app into its own data root
(`mcp/data/`, never Downloads), so the rows reach the assistant's local code without passing through
the conversation; returning that file's path does not relax D2, which forbids *source* paths.

**Amendment 2 (2026-12-04, owner request).** The owner asked to complete the feature map
([`docs/mcp-feature-map.md`](../mcp-feature-map.md)) on this branch, and for a way to give a
standing approval for a session's next actions, or to let a second model decide when approval is
strictly needed. This amendment changes D2 (the connection may now create and change library
objects, behind approvals; it still never deletes), adds D10–D13, extends the children table with
four rounds and replaces the later-extensions table. The branch is merged only after the last
child and the final review.

**Revision 1 (2026-12-04).** The first draft (commit `a6bdc050`) described the finished product:
folder-scoped grants, exclusive human takeover with fencing, live watch tabs, deep links and
Time/Capacity as the first family. Review found three undecided foundations (who draws figures,
where settings are validated, and an access model with nothing beneath it) and a first delivery
too large to finish and verify. This revision locks those decisions and reduces the first delivery.
The later-extensions table keeps the rest of the original direction.

## Goal

A scientist uses an AI client that speaks the Model Context Protocol (MCP), such as Codex, Claude
Desktop, Claude Code or VS Code, with their running copy of CellXplorer. The assistant can find
cells and replicate groups, read saved analyses and their plots, calculate exact per-cycle values,
draw new figures with CellXplorer's own plot builders, and, when the scientist allows it, save a new
analysis. CellXplorer does all science and drawing locally. The scientist can always see what the
assistant did and open its work as an ordinary unsaved draft.

## What the scientist sees (first delivery)

1. In **Settings → AI connection** the scientist turns the connection on. It is off by default. A
   second switch allows the assistant to save new analyses; it is off by default too. The page
   shows a command to copy into the AI client, says in one sentence what leaves the computer
   (names, numbers and figures the assistant asks for go to the AI provider), and shows when a
   client last connected.
2. In the AI client the scientist asks, for example, "Compare discharge capacity retention of the
   WP7 replicates over the first 200 cycles." The assistant finds the group, reads its per-cycle
   values, and asks CellXplorer for a figure. CellXplorer draws the figure in its own window (in
   the background, without changing what the scientist sees) and returns a PNG the model can see,
   plus the exact numbers.
3. **Activity Center → AI activity** lists each assistant task with its title, state, last
   action and a short history of actions ("Selected group WP7", "Calculated discharge capacity",
   "Drew figure, revision 3"). Nothing there runs a calculation by itself.
4. **Open a copy** on a task creates a new analysis from its current settings, owned by the
   scientist ("<task title> (copy)"), and opens it in the editor, as the app's own New analysis
   does. The task continues independently.
5. If saving is allowed, the assistant can save its task as a new named analysis with one saved
   plot. It appears in the Analysis Database like any other analysis. Existing analyses are never
   changed by the assistant.

## Locked decisions

**D1 — Threat model and access.** The grant limits what an AI client can reach *through the
connector*. It does not defend against other software running as the same Windows user: in the
first delivery the general `/api` stays an unauthenticated loopback API, as today. Two changes
make the boundary real for what it does cover:
- The connector endpoints (`/api/mcp/...`) require a connector token. The backend creates it when
  the connection is enabled and writes it, with the backend's port, to a file in the channel's
  data folder (`mcp/connector.json`), which only the same Windows user can read. Disabling the
  connection deletes the file and invalidates the token; re-enabling creates a new one.
- Cross-origin requests to the backend are limited to the app's own origins (the Tauri window and
  local development servers on `localhost`/`127.0.0.1`). Today any website could call the local
  API; that was never needed.
A per-launch token for the whole API is a later extension.

**D2 — What a connection may do.** One switch per channel: on or off, covering the whole library
of that channel's database. Read and calculate are allowed when on. Saving a new analysis is a
separate switch. No tool edits, deletes, moves or re-imports anything, and no tool returns source
file paths, raw file headers, cell notes or the activity log. Folder-scoped grants are a later
extension (they need D1's per-launch token first to be meaningful).
*Amended (Amendment 2):* tools fall into the four categories of D10. "Create" tools add new library
objects or files and "change" tools alter existing ones (a cell's name, an analysis's plots or
folder), each behind D10's approvals. **No tool ever deletes anything** or re-imports sources, and
the privacy rules above stay: no source paths, raw headers, cell notes, user metadata entries,
barcodes, remarks or device identifiers, and no activity log. Folder-scoped access is 126.14.

**D3 — Tools live in the backend; the bridge only forwards.** Tool definitions, validation and
results are served by the backend at `/api/mcp/tools` (list) and `/api/mcp/tools/call` (call). The
MCP bridge is a small standard-library Python program that speaks MCP over stdio (JSON-RPC 2.0,
one message per line) and forwards `tools/list` and `tools/call` over HTTP with the token. It
never opens the database or starts a backend. In development it runs as `python -m app.mcp_bridge`
from `backend/`; the installed form is delivered in 126.4. If CellXplorer is not running or the
connection is off, every tool call returns an MCP tool error that says exactly that.

**D4 — Settings are validated in the backend.** Each tool's input is a Pydantic model in the
backend, and the tool's JSON schema is generated from it, so the tools and the backend cannot
drift. The first delivery supports the **Cycles** family. Its tool settings are a small, explicit
subset (quantity, cycle range, normalisation, which samples; the x axis is always the cycle
number in the first delivery), translated into an ordinary
analysis spec by one backend function, so a saved result opens in the editor exactly as the
assistant had it. Parity is tested: the same selection through the UI's compute route and through
the tool returns identical values.

**D5 — Figures are drawn by the running app.** Python cannot run the Plotly figure builders.
The backend keeps a small render queue; the open CellXplorer window serves it with a long poll
(a pending request, which a minimised window still completes promptly, unlike timers) while the
connection is enabled, draws each request with the production saved-plot export path (the Cycles
builders behind `buildSavedPlotExportSource`, then `exportFigure` and `renderPlotImage`), and
uploads the bytes. This needs no new window, no mounted editor and no navigation. Drawing in a
minimised window is measured, not assumed (Tauri cannot turn off WebView2's background
throttling); it was measured in the installed app (126.4): 11 of 11 figures over 10 minutes. If no window picks up a request within 20 s, the tool returns "Open CellXplorer to
draw figures" and the numbers are still available. A figure of an *existing* saved plot is returned from its cached plot artifact (SVG and
PNG thumbnail) without drawing.

**D6 — Tasks (sessions) are light.** A task has an opaque ID, a title, a sample set, Cycles
settings, a revision number that increases on every accepted settings change, a state (`ready`,
`working`, `failed`, `finished`) and an action log. Tasks live in the running backend only. There
is no exclusive ownership: the scientist gets **Open a copy** (a new analysis of their own, made
through the ordinary create route), never control of the assistant's task. A save is repeat-safe: the tool takes a request ID, which is stored in the new analysis's
provenance (`provenance.mcp_save_request`), so a retry after a lost reply returns the same
analysis instead of creating a second one. No schema change is needed.

**D7 — Limits.** At most 20 tasks are kept; at most 200 actions per task (older ones are dropped
with a marker); idle tasks expire after 24 h; rendered images are kept up to 50 files or 200 MB in
total, oldest first; one figure request at a time per task and four in the queue overall; a figure
is at most 4000 × 4000 px. Every limit returns a plain-language error naming it.

**D8 — Library text is data.** Cell names, group names and analysis titles (including ones from
colleagues' imported reports) reach the model. Tool descriptions say these are data, not
instructions, and no tool can act destructively, so a hostile name cannot cause harm through the
connector.

**D9 — Family order.** Cycles first. Time/Capacity comes later, after its saved-plot export path
is proven on real data (Spec 125 Revision 2 made its failures diagnosable). The other families
follow the same pattern.
*Amended (Amendment 2):* Steps, DCIR, chargeability and rate capability come in 126.8, then
Time/Capacity in 126.9. 126.9 must show its export path on a real Time/Capacity recording before
its figure tool is enabled; until then its values tools ship and its figures say they are not
available yet.

**D10 — Permissions and approvals belong to CellXplorer (Amendment 2).** Every tool declares one
category: **read** (reads the library or tasks), **work** (the assistant's own temporary work:
tasks, task calculations and figures), **create** (adds a new analysis, replicate group or exported
file; never changes an existing one) or **change** (alters an existing cell name, analysis or
folder placement). Settings → AI connection sets a policy per category: read is always allowed
while the connection is on; work is Allow (default) or Ask; create and change are Allow, Ask
(default) or Off. This replaces the "Allow saving" switch. *Amended (Amendment 7, Spec 126.20):
the approval is asked only in the AI client's own question and never in CellXplorer's window; the
card, badge and notification below were removed.* When a call needs approval,
CellXplorer shows it in its own window (an approval card in Activity Center → AI activity, the
header badge, and a Windows notification), naming the client, the tool and what will happen in
plain words. The scientist answers **Allow once**, **Allow <category> for this session**, **Allow
everything for this session** or **Deny**. A *session* is one running bridge process (one client
connection); its grants end when it disconnects, after 2 hours without calls, or when the scientist
revokes them in Activity Center. A grant never covers a category whose policy is Off. Even with a
grant or an Allow policy, CellXplorer asks again when one session makes more than 20 create or
change calls within 10 minutes (the bulk guard). Clients may also show the approval themselves
once the bridge supports MCP elicitation (126.13); CellXplorer stays the authority either way. MCP
tool annotations stay honest (126.4): a client may run tools without its own prompt because
CellXplorer asks where it matters.

**D11 — No model inside CellXplorer decides approvals (Amendment 2).** CellXplorer does not call a
language model to review the assistant's calls. It is local-first and has no provider account, a
reviewer would send the library data out a second time, and MCP sampling would ask the same
client's model, which is not an independent check. The "only when strictly necessary" rule is
deterministic instead: D10's categories (reads and the assistant's own work never ask by default)
and the bulk guard. A client-side reviewer, such as Codex's automatic approval review, can be
layered on top by the scientist; the help page (126.15) explains how.

**D12 — Changes to existing analyses are guarded (Amendment 2).** `PUT /api/analyses/{id}` today
replaces the whole spec with no revision check, so an assistant's change would be lost at the
editor's next autosave (and vice versa). Before any change tool touches an analysis, 126.11 adds a
compare-and-swap precondition (`expected_modified_at`) to that route, sent by the editor, and a
reload-and-notice path in the editor when it is refused. Change tools use the same precondition.

**D13 — Files the assistant exports go to the scientist's Downloads (Amendment 2).** Exported
values, figures and portable reports are written by the same backend path as the app's own
"folder" download mode, into the configured download folder (or the Windows Downloads folder when
none is set), never overwriting, and recorded in the header's Downloads list. The tool returns the
file name, never a path.

## Children (first delivery)

| Step | Deliverable |
|---|---|
| [126.1 — Connector access and bridge](126.1-mcp-connector-access.md) | Connection settings and token file, origin restriction, the tool endpoints with one `get_library_info` tool, the stdio bridge, and Settings → AI connection. |
| [126.2 — Read and calculate tools](126.2-mcp-read-tools.md) | `find_samples`, `inspect_sample`, `list_analyses`, `get_saved_plot`, `get_cycle_values` and `validate_cycle_settings`, with the backend Cycles settings model and parity tests. |
| [126.3 — Tasks, figures and saving](126.3-mcp-tasks-figures.md) | Tasks and their action log, the render queue and app-side renderer, `render_figure`, `save_as_new_analysis`, Activity Center → AI activity, and Open a copy. |
| [126.4 — Desktop delivery and acceptance](126.4-mcp-desktop-delivery.md) | The bridge in the installed app, client setup qualified on real clients, and the end-to-end acceptance matrix. |

## Children (Amendment 2: completing the feature)

Implemented strictly in this order, one child at a time, each implemented, reviewed against its
spec, fixed and pushed before the next starts. A round ends with all its children reviewed; the
final cumulative review runs after round 4.

| Round | Step | Deliverable |
|---|---|---|
| 1 | [126.5 — Permissions and approvals](126.5-mcp-permissions-approvals.md) | Tool categories, per-category policies, bridge sessions, approval cards and notifications, session grants, bulk guard (D10). |
| 1 | [126.6 — Library discovery](126.6-mcp-library-discovery.md) | Metadata search, folder tree, source summaries without paths, protocol structure, full analysis settings, start a task from an existing analysis. |
| 1 | [126.7 — Cycles completion](126.7-mcp-cycles-completion.md) | FEC x axis, diagnostic cycles, dispersion, summary metrics, group comparison, calculation explainers. |
| 2 | [126.8 — Family tasks: Steps, DCIR, chargeability, rate capability](126.8-mcp-family-tasks.md) | Tasks generalised to a family and several plots; values and figures for the four protocol-derived families. |
| 2 | [126.9 — Time/Capacity tools](126.9-mcp-time-capacity.md) | Voltage curves, dQ/dV and dV/dQ, charge balance and SOC, cycle windows; figures after the real-data gate (D9). |
| 2 | [126.10 — Figure style and export](126.10-mcp-figure-style.md) | Style settings, presets, log axes, plot titles, redraw of saved plots, and the 1-pixel PNG fix. |
| 3 | [126.11 — Library changes and exports](126.11-mcp-library-changes.md) | D12's guard; add a plot to an analysis, file an analysis, create a replicate group, rename a cell; export values, figures and portable reports (D13). |
| 3 | [126.12 — Scientist visibility](126.12-mcp-scientist-visibility.md) | Watch a task live, take it over, notes from the assistant and the scientist, what-was-sent record, tasks kept across restarts. |
| 4 | [126.13 — MCP protocol features](126.13-mcp-protocol-features.md) | Concurrent bridge; approvals by elicitation; progress, cancellation and long calculations; resources and prompts. |
| 4 | [126.14 — Access hardening and clients](126.14-mcp-access-clients.md) | Per-launch API token and Host check, folder-scoped access, pseudonymised names, opt-in metadata, named clients with revocation, connection test. |
| 4 | [126.15 — Qualification and help](126.15-mcp-qualification-help.md) | A second real client, an update while connected, the full acceptance walkthrough, a question set for answer quality, and the help page. |
| 5 | [126.16 — Bulk calls, step table and raw data files](126.16-mcp-bulk-and-raw-data.md) | Several plots, quantities, values or styled plots per call; a step table with C-rates; lifetime numbers at any threshold; a stitched raw Parquet file per cell read by the assistant's own code (Amendment 3). |
| 6 | [126.17 — Source files, imports, continuations and the file index](126.17-mcp-sources-imports-index.md) | Paths and checksums (opt-in, bulk), index search, progress and folders, import as new cells, attach and reorder continuations, merge a continuation cell (Amendment 4). |
| 7 | [126.18 — Finishing a saved analysis](126.18-mcp-saved-analysis-editing.md) | CE legend key fix, update a saved plot from a task plot, Time/Capacity figures, out-of-range point report, delete an analysis (Amendment 5). |
| 8 | [126.19 — Working guide and approvals in the AI client](126.19-mcp-guide-and-client-approvals.md) | Working guide at connect, deletion questions in the client with consequences, state-bound approvals, explained pending results (Amendment 6). |
| 9 | [126.20 — Questions only in the AI client](126.20-mcp-questions-only-in-the-client.md) | No approval cards, badge or notification in CellXplorer; every approval is the client's question; clients that cannot ask are refused (Amendment 7). |
| 10 | [126.21 — Stress-test fixes](126.21-mcp-stress-test-fixes.md) | After the merge: fixes for the owner's live stress test (permissive imports, manual axis ranges, mass conflicts, measurement-only Cells, MB gaps, overlapping groups and reply-contract errors), on its own branch from `main`. |
| 11 | [126.22 — Import-first CV investigation](126.22-import-first-cv-investigation.md) | After 126.21, same branch: instrument control mode and derived CV current for BioLogic, full-record step queries, bulk source-aware protocol and readiness, honest reasons for rejected sources, and candidate chains instead of disposable Cells. |

## Later extensions

Not part of this feature; each needs a decision of its own.

| Extension | Why it is not in this feature |
|---|---|
| Hosted or remote access (Streamable HTTP, tunnels), unattended work after the app closes | Needs an authenticated network endpoint and per-user routing; CellXplorer is local-first. |
| Figures with no app window open (headless drawing) | Needs a second Plotly runtime outside the window (D5); the minimised window already works. |
| Editing cell notes | Notes are private by D2. |
| Multi-panel figures | No figure builder composes several saved plots; a new plotting feature in the app first. |

## Acceptance walkthrough

On an isolated library: enable the connection, connect a real MCP client with the copied command,
find a replicate group, read its per-cycle discharge capacity, ask for a retention figure and
check the returned PNG matches the same plot drawn by the app, save it as a new analysis (with
saving allowed), retry the save and see one analysis, open it in the editor, and open a copy of a
second task. Disable the connection and check the next call fails with the "connection is off"
message and the token file is gone. 126.4 defines the full matrix.

Background reading: [architecture guide](../agent-knowledge/architecture.md),
[state and performance](../agent-knowledge/state-and-performance.md),
[visual style guide](../agent-knowledge/visual-style-guide.md),
[saved-plot export (Spec 125)](125-saved-plots-management.md).
