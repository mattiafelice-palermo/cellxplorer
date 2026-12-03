# 126 — Driving CellXplorer analyses through MCP

**Status** — Proposed for owner review, 2026-12-04, on `codex/spec-126-mcp-sessions`. This parent describes the product. The four linked children are the implementation units on one shared feature branch.

The Model Context Protocol (MCP) connector lets a scientist use a chat client to request analyses from their running copy of CellXplorer. CellXplorer performs the calculations and renders the figures against the scientist's local library.

## What the scientist sees

A scientist has Cell 35 open and is editing an unsaved plot. In a connected chat they ask, “Compare cycles 22 and 51 of Cell 41 with mirrored discharge. Put current underneath.” CellXplorer accepts the request and its **AI activity** indicator shows one running task. The scientist keeps editing Cell 35. A second request to compare a group of WP7 replicates gets its own entry, even if it came from the same chat.

**See actions** shows the recorded operations for either task, including the selected cells, cycle pairing, progress and resulting plot. **Watch live** opens the latest figure and follows subsequent changes. A scientist who joins halfway through sees the current result immediately when it is available. Switching to the other session or closing the viewer leaves both tasks running. The chat receives the CellXplorer figure, numerical results and a way to reopen that exact revision. **Take over** hands the chosen draft to the scientist for further editing. An explicit save creates an ordinary named analysis and plot.

## Scope for review

| First desktop delivery | Later extensions |
|---|---|
| An optional connector bundled with the Windows app for local Codex and supported local ChatGPT desktop clients. The scientist enables it and selects which library data to share. | Hosted ChatGPT web access through an authenticated endpoint or a supported private tunnel, with per-user routing to the correct library. |
| Multiple named analysis tasks, background execution while the app runs, live actions, switchable views and human takeover. | An independently managed service for unattended work after the desktop app exits. |
| Find cells and replicate groups, inspect capabilities, run Time/Capacity, return native figures and numerical results, and explicitly save a new analysis. | Further analysis families, library-management tools and public plugin distribution. |

The user requested visibility, session switching, concurrent analyses, background work and figures returned to chat. **Proposed defaults** are background-first execution, a read-only live viewer, exclusive takeover, and a separate permission for saving new analyses. The action labels in this spec are proposed UI copy. The initial local transport and Time/Capacity scope keep the first end-to-end workflow testable.

## Shared design

1. **Connection, session and view have separate identities.** A paired client has a grant for one channel and database. A session is one named scientific task, with its own selection, plot settings, revision and action history. A client can own several sessions. A live view is the scientist's subscription to one session. Only an explicit local action changes the foreground tab.
2. **The backend owns the working state.** An accepted computation can finish while the client is disconnected or the UI is showing another page. The assistant can supply the next instruction when it reconnects. A viewer can recover from a missed event using a snapshot. Only the current owner can change a draft. A worker finishing an obsolete revision cannot replace the plot, publish a result to the wrong session or undo a takeover.
3. **Saving is deliberate.** Session drafts and action history last for the running application, subject to the bounded retention policy in 126.1. Saving records the selected revision as a normal new analysis with its shared sample set, plot settings and provenance. Existing analyses, the scientist's unsaved plots and the registered data sources keep their ownership. After a restart a saved result opens through its ordinary analysis and plot IDs. An unsaved session reference reports that it expired.
4. **The figure and its numbers come from CellXplorer.** Reuse the canonical science services and the native plot/export builders. An assistant can inspect a PNG, read exact results with units, ask for a different style, and request a vector export. Every result names its revision, source versions, scientific settings and any limits in the measurements. The original source files can stay on the lab computer. Returned images, tables and permitted metadata are shared with the connected client.
5. **Session count and worker count are independent.** Support at least two active tasks while the scientist uses an unrelated analysis. Apply a shared budget to compute and rendering. Report waiting work as queued. A background task requires no mounted analysis editor. A requested image can use a bounded offscreen instance of the production renderer. The current desktop must be running for this first delivery.

## Implementation sequence

| Step | Reviewable deliverable |
|---|---|
| [126.1 — Connections, ownership and execution](126.1-mcp-session-runtime.md) | Scoped connection grants, task state and commands, cancellation, bounded scheduling and reconnect. |
| [126.2 — Scientific tools and native figures](126.2-mcp-scientific-tools.md) | Cell discovery, exact Time/Capacity outputs, native PNG/SVG/PDF, revision links and explicit saving. |
| [126.3 — Activity Center and live views](126.3-mcp-live-activity.md) | Setup and connector status, action history, watching/switching, editing after takeover and returning to manual work. |
| [126.4 — Windows delivery and acceptance](126.4-mcp-desktop-delivery.md) | Installable bridge, client setup, channel isolation, real-client figure checks and the end-to-end matrix. |

Implement and review the children in this order. The scientific, access and user-ownership contracts apply to all four. An implementation record belongs to the child where work was performed.

## Acceptance walkthrough

Start with an isolated library, two paired clients and a scientist editing Cell 35. Launch the Cell 41 comparison and a replicate comparison concurrently. Follow each, leave both in the background, disconnect a client during a calculation, then reconnect and retrieve the original result. Revise the Cell 41 figure and verify that the earlier figure reference still identifies the earlier revision while retained. Take over during another edit and show that the scientist's version wins. Verify the Cell 35 draft before quitting. Save the taken-over analysis, restart the app and reopen the named plot. Compare scientific values, images, source order and sample membership before and after the save. The final child defines the fixtures and performance evidence.

Existing implementation boundaries are documented in the [architecture guide](../agent-knowledge/architecture.md), [workspace and performance guide](../agent-knowledge/state-and-performance.md), [visual style guide](../agent-knowledge/visual-style-guide.md) and [saved-plot export specification](125-saved-plots-management.md).
