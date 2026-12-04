# 126 — Driving CellXplorer analyses through MCP

**Status** — Revised 2026-12-04 after owner review; accepted for implementation on
`codex/spec-126-mcp-sessions`. This parent is not implementable on its own. Its four children are
implemented in order on the shared branch, each with its own reviewed, pushed checkpoint.
All four are implemented, the 10-minute minimised-window run passed in an installed build, and
Codex is qualified as a real client. A second client and an app update with a bridge connected
remain open.
Review document: [review 1](reviews/126-mcp-analysis-sessions-review.md).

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

## Children (first delivery)

| Step | Deliverable |
|---|---|
| [126.1 — Connector access and bridge](126.1-mcp-connector-access.md) | Connection settings and token file, origin restriction, the tool endpoints with one `get_library_info` tool, the stdio bridge, and Settings → AI connection. |
| [126.2 — Read and calculate tools](126.2-mcp-read-tools.md) | `find_samples`, `inspect_sample`, `list_analyses`, `get_saved_plot`, `get_cycle_values` and `validate_cycle_settings`, with the backend Cycles settings model and parity tests. |
| [126.3 — Tasks, figures and saving](126.3-mcp-tasks-figures.md) | Tasks and their action log, the render queue and app-side renderer, `render_figure`, `save_as_new_analysis`, Activity Center → AI activity, and Open a copy. |
| [126.4 — Desktop delivery and acceptance](126.4-mcp-desktop-delivery.md) | The bridge in the installed app, client setup qualified on real clients, and the end-to-end acceptance matrix. |

## Later extensions

| Extension | Depends on |
|---|---|
| Time/Capacity tools (cycle windows, pairing, mirroring, charge balance, SOC, shades) | Proven Time/Capacity export path on real data |
| Steps, DCIR, chargeability and rate-capability tools | The Cycles pattern |
| Folder-scoped grants, several named clients per channel, revocation per client | Per-launch API token |
| Watch live (a read-only view following a task) and exclusive takeover | Tasks with a push channel to the window |
| MCP progress notifications and resource links for large files | Client support, qualified per client |
| Hosted or remote access (Streamable HTTP, tunnels), unattended work after the app closes | Authenticated endpoint and per-user routing |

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
