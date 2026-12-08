# 131 — BioLogic CV current, honest source warnings and import fixes

**Status:** Planned.
**Branch:** `feature/cv-current-and-backlog-fixes`, from `main` at the commit that adds this spec.
**Version on completion:** `0.29.0-alpha.72` (do not tag or publish).
**Source ideas:** `docs/future-improvements.md`, chosen by the owner on 2026-12-08:

| Part | Backlog idea |
|---|---|
| A | Show BioLogic charge-CV current reconstructed from ΔQ/Δt, checked against EC-Lab |
| B | Replace the flood of "source offline" badges in the analysis header |
| C | Fix slow character deletion in the Load cells address bar, with Improve Cell-loading path navigation |
| D | Tell damaged files apart from unreadable ones in "Files not fully indexed" |
| E | Ask before continued-Cell folder tracking downloads online-only files (and the AI connection gap) |
| F | Small interface defects found in the Spec 129 review |

Read `AGENTS.md`, `docs/agent-knowledge/README.md`, `docs/agent-knowledge/visual-style-guide.md`
(Parts B, C, D, F) and `docs/agent-knowledge/canonical-cycling-data.md` (Part A) first. Each
backlog entry above holds more background; this spec decides what it leaves open.

## Owner decisions (2026-12-08)

1. Scope is exactly Parts A–F. "Repair non-consecutive specific-cycle plots" is left out.
2. Part B has **no relink action**; that stays a separate idea.
3. **The work runs unattended.** The owner is not available to answer questions while it is
   implemented. Where this spec leaves a choice open, take the more conservative option, record
   it under "Decisions taken during implementation" at the end of this spec, and continue. Do
   not stop to ask. Anything only the owner can provide (Part A's EC-Lab export) is reported as
   pending, never invented.

Decisions made in this spec (the owner may override them in review):

4. Part A's reconstructed current is **display and export only**. It never feeds Cycles, Steps,
   DCIR, Chargeability, Rate capability, cycle detection or any stored summary. Their results
   for every existing fixture stay identical (golden analysis tests unchanged).
5. One shared feature branch, one commit and pushed checkpoint per part, in the order
   A, B, C, D, E, F.

## Part A — BioLogic charge-CV current from ΔQ/Δt

**Problem.** EC-Lab shows current during the CV (constant-voltage) phase of a GCPL charge.
CellXplorer shows the voltage plateau but leaves the current panel of the Time/Capacity
voltage/current plot blank there. The MPR records a timestamp and the incremental charge
`dq` (mAh) for every row through CV, but no current column: the control field
(`raw_control_v_or_mA`, `biologic_gcpl.py`) holds mA during CC and the voltage set point during
CV, and today's mapping correctly refuses to read the set point as current.

**Code anchors.** `backend/app/services/biologic_gcpl.py` (record fields, `current_ma`,
`dq` at payload offset 58, control mode per row), `canonical_cycling.py` (the raw contract),
`cache.py` raw Parquet, `time_capacity_derived.py` / `time_capacity_compute.py` (prepared rows
and the current series), `TimeCapacityPlotCard.tsx` (the stacked voltage/current figure),
`timeCapacityDataExport.ts`, `mcp_time_capacity.py`, `CALC_VERSION` in `backend/app/config.py`
(`1.6.5` today).

**Design.**
1. Trace the path from the GCPL reader to the current panel first, for a Cell with zero
   summarized cycles and for a zoomed window inside a single hold. Record the trace in the
   implementation notes.
2. Recorded current always wins. Only for a row inside a verified CV interval with no recorded
   current, derive the signed interval average `3600 × dq_mAh ÷ elapsed_seconds` from the
   instrument's own charge increment and the original timestamp precision.
3. Assign each increment to its ending record. Use only intervals whose two endpoints lie in the
   same uninterrupted CV hold. Leave a gap (no value) across a CC-to-CV transition, a rest, a
   source change, an invalid or non-finite increment, and zero or negative elapsed time. Keep
   genuinely short intervals: some holds end with intervals of about 0.0002 s.
4. Store the derived values apart from recorded current, with their origin, so every consumer
   can tell them apart (a separate column or an origin flag; recorded values are never
   overwritten). Bump `CALC_VERSION` so Cells already imported gain the trace after updating.
5. Draw the derived current on the current panel in mA at the right time. Label its origin in the
   legend or hover, for example "CV current, interval average from ΔQ/Δt". Short holds must stay
   findable when zooming, and downsampling must keep each hold's final value. CSV export and the
   MCP Time/Capacity values carry the same origin label. Other families are unchanged
   (decision 4).

**Real files.** The two GCPL sources are named in the backlog entry (cells 217 and 219; 219 is
in its restart subfolder). Look for them read-only with a bounded filename search on the
network locations reachable from this machine (stop after 15 minutes; never hash or open other
files, never open `%USERPROFILE%\.cellxplorer*`). If found, import them into a disposable
`CELLXPLORER_DATA` from their original paths and check the landmarks below. Never copy them into
the repository. If they cannot be found, build synthetic GCPL fixtures that reproduce the same
shapes (`tests/biologic_mpr_fixture.py`) and report the real-file check as pending.

**Regression landmarks** (reconstructed independently from the MPR increments):
- Cell 217: ten short holds, each with two intervals wholly inside CV; all ten final averages
  below 0.512 mA; hold 2 from about 0.733 to 0.490 mA; hold 10 ends at about 0.187 mA.
- Cell 219: four holds lasting about 9.43, 10.00, 10.00 and 4.71 h; final averages about 5.77,
  3.72, 4.26 and 5.09 mA; holds 1 and 3 rebound after the initial taper, and nothing may smooth
  that away.

**EC-Lab parity.** Comparing against a real EC-Lab export of both files is part of the
acceptance, but only the owner can produce it. Write down exactly which export is needed (the
current variable as EC-Lab labels it, with time, `dq` and mode, and the precision needed for
0.2 ms intervals), add a script that compares such an export with CellXplorer per hold and
interval (matched and unmatched counts, maximum absolute difference, a one-record shift check),
and report EC-Lab parity as pending.

## Part B — One honest notice instead of a badge per offline source

**Problem and cause** (backlog entry, confirmed in code on 2026-12-07): `analysis_engine.py`
stores `location_status = "offline"` when `Path(f.path).exists()` fails during a calculation,
never sets it back when the file is found again, and `availability_badges` rebuilds every
cached view's badges from that stored status. Complete Cells are never rechecked
(`library._cell_source_files(include_complete=False)`, `source_monitor.py`). The header
(`BadgeBar` in `AnalysisEditor.tsx`) shows one orange badge per source, with a tooltip that
covers the title and an action the user cannot follow.

**Design.**
- **Backend:** when the calculation's existence check finds the file, clear a stored
  `"offline"` back to `"online"` (never touch `"changed"` or `"changing"`). Source checks
  include complete Cells whose sources are marked offline, so a manual or background check can
  clear the mark without rechecking every complete Cell.
- **Header:** one quiet notice per analysis instead of per-source badges, in plain words, for
  example "2 Cells use source files that can't be found. Plots use saved data." A click opens a
  small popover listing the affected Cells and their missing paths, and says that the plots
  remain correct. No relink action (decision 2), no dismissal.
- Apply the same grouping and plain wording to the other per-Cell header badges that repeat the
  same way (`source changed`, `cache missing`, `cell archived`). Tooltips and popovers never
  cover the analysis title. Follow the visual style guide for colour and size.

## Part C — Load cells address bar

**Problem.** In **Load cells**, deleting characters in the address bar lags visibly per key.
Suspected cause: `pathInput` is state of the whole `ImportFilesystemPickerModal.tsx` (about
2,170 lines), so each key press may re-render the folder listing.

**Design.**
- Profile one key press first (React profiler or render counts in a test) and record what
  re-renders. Then keep typing local to the address bar (its own component or memoised
  listing) so a key press does not re-render the listing. Check Delete, Backspace and ordinary
  typing, with a large local folder open.
- Path display keeps the **end** of the path visible, truncating the start with `…` when space
  is short. When the user starts editing, the caret goes to the end.
- Add **Forward** beside Back (Spec 088's history). Browser semantics: Back and Forward move
  through history; any new navigation (a click, Up, a typed path, a Quick access entry) clears
  the forward entries.

## Part D — Damaged files apart from unreadable ones

**Problem.** **Files not fully indexed** (`SearchAttentionModal.tsx`, `searchAttention.ts`) puts
a damaged file (a broken `.xlsx`, a truncated `.ndax`) under **Could not be read** with
**Retry**, next to files a briefly unavailable share failed to deliver. Retry helps only the
second kind.

**Design.**
- Record why a header read failed in the search catalog: an I/O error or timeout versus a
  format error (the reader's `error_kind` of `invalid` or `unsupported`, or an archive/format
  exception). The catalog is disposable, so its schema may change without a library migration;
  bump its own version so it rebuilds as it does today.
- Show damaged files under their own group (for example **Damaged or not a supported file**)
  without Retry. They are listed but do not count toward "Some files need attention", since the
  user cannot fix them from the app.
- Unchanged: online-only files keep their own group (Spec 129), and Retry behaves as today for
  unreadable files.

## Part E — No silent downloads of online-only files

**Problem.** Folder tracking (Spec 047.4, `cell_folder_watch.py`) inspects and hashes a new
matching file before appending it, which downloads an online-only OneDrive placeholder without
asking. The AI tools `check_files` and `import_cells` (`mcp_import_tools.py`) do the same.

**Design.**
- One server-side guard in the inspection path (using `cloud_files.path_cloud_only`): an
  online-only path is refused with a clear reason and its size unless the request explicitly
  allows the download or **Download without asking** (Spec 129, Settings → File search) is on.
  The interactive import and preview flows keep Spec 129's ask-first dialog and pass the
  permission after the user agrees.
- **Folder tracking:** a new online-only candidate is shown as waiting in the Cell's tracking
  panel with its size and an **Append** action that downloads and appends it. Nothing is
  downloaded until then (unless the setting is on).
- **AI connection:** `check_files` and `import_cells` refuse online-only paths with a reason
  naming the size, unless the setting is on. The AI client is told to ask the user to download
  the files or turn the setting on.

## Part F — Small interface defects from the Spec 129 review

1. Opening an analysis logs a React "update while rendering" warning: find and fix the cause.
2. Removing an import review card with its X drops keyboard focus to the page: move focus to the
   next card, or to the list heading when none is left.
3. The file checkboxes in step 2 of the import have no accessible name: name each after its file.
4. The blue of the similar-file notice and the step-2 information alerts is too close to the
   light blue marking online-only files: make them distinct within the style guide.
5. On a cold first open of **Load cells**, Quick access is an empty box for about a second: show
   a loading placeholder of the final size, or render the known entries at once.

## Verification

- **Part A:** focused tests for recorded-current precedence, CC/CV boundaries, gaps (rest, source
  change, invalid increment, non-positive elapsed time), the 0.2 ms final interval, downsampling
  keeping each hold's final value, the origin label in CSV and MCP values, and unchanged results
  for every other family (golden tests pass unchanged). The landmarks above, on the real files or
  synthetic equivalents. The EC-Lab comparison script with a synthetic export. Screenshots: cell
  217 zoomed into hold 2 with aligned voltage and current, and cell 219 showing a long hold and
  its rebound (or the synthetic equivalents, labelled as such).
- **Part B:** a source marked offline while unreachable returns to online and loses its notice on
  the next cached view once the path exists; complete Cells marked offline are rechecked; the
  notice counts Cells, not sources; frontend policy tests for the grouping and wording.
- **Part C:** render-count test showing a key press does not re-render the listing; path
  truncation and caret policy tests; Back/Forward history tests.
- **Part D:** classification tests for I/O, timeout and format failures; the group without Retry;
  the attention count excludes damaged files.
- **Part E:** the guard refuses online-only paths without permission and allows them with it or
  with the setting on; folder tracking holds a new online-only file as waiting; MCP refusals
  name the size and reveal no hidden names (existing MCP privacy tests pass). Use the existing
  cloud-file test seam; never download real OneDrive files.
- **Part F:** a test or a recorded browser check per item.
- **Browser:** exercise every user-visible change in the in-app browser at desktop width, through
  the Vite dev server with `VITE_BACKEND_PORT` and a disposable `CELLXPLORER_DATA` (never the
  built frontend on another port, never the owner's library). Build a before/after page at
  `tmp/spec-131-before-after/index.html` with a screenshot pair per visible change.
- Full `python scripts\preflight.py` with the exact result reported. No test removed or weakened.
- **Review cycle:** after Part F, an independent review on Opus 5.5 at extra-high effort over
  `main...feature/cv-current-and-backlog-fixes` with this spec's path (not the implementer's
  conclusions). Record each round in `docs/specs/reviews/131-cv-current-and-backlog-fixes-review.md`,
  check every finding against the code, fix the confirmed ones, and repeat until a round finds
  nothing above low severity. Then preflight, commit and push. Do not merge to `main`.
- Update `docs/agent-knowledge/` (canonical cycling data for Part A, state and performance where
  relevant), the AGENTS.md tree for new files, `CHANGELOG.md` and every version declaration
  (`0.29.0-alpha.72`). Mark the six backlog entries as promoted to this spec in
  `docs/future-improvements.md`.

## Decisions taken during implementation

(Filled in by the implementer, per owner decision 3.)
