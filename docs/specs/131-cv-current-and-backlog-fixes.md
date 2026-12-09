# 131 — BioLogic CV current, honest source warnings and import fixes

**Status:** Implemented on the feature branch; awaiting owner review (not merged).
**Child spec:** [131.1 — simplify](131.1-simplify-cv-current-and-online-only.md).
**Review document:** [131 review](reviews/131-cv-current-and-backlog-fixes-review.md).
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
- **Folder tracking** (*superseded by 131.1: no Append action; the file waits with its size and
  advice to download it in OneDrive, and ordinary tracking adds it once local*): a new online-only
  candidate is shown as waiting in the Cell's tracking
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

Recorded per owner decision 3 (the more conservative option where the spec left a choice open).

**Part A — CV current**
1. The cache refresh uses the GCPL **parser identity** (`gcpl22` → `gcpl23`) instead of
   `CALC_VERSION`. The raw Parquet is keyed by parser identity, and a `CALC_VERSION` change reuses
   the cached raw file, so it could never add the new column; it would also recompute every
   format. Spec 123 used the same mechanism for its MB column. Saved analyses pinned to the old
   identity keep their old view until recomputed.
2. The derived values live in a separate column, `derived_cv_current_ma`, written only when at least
   one value exists, so every other source's responses stay byte-identical. `current_ma` is never
   written.
3. The record at the CC-to-CV transition gets no value: its interval crosses the transition.
4. A block whose charge increments disagree with its capacity counter derives nothing (CV identity
   is then uncertain).
5. A verified CV discharge hold (`CCCV_DChg`) is included, with a negative value; the rule is the
   same signed interval average.
6. Wrong-sign increments, acquisition breaks and replay omissions inside a hold leave a gap.
7. Current-density and C-rate panels convert the derived value exactly as they convert recorded
   current.
8. Reusable navigation arrays (Spec 058) skip sources with the column rather than extending their
   format; the AI raw-data file (Spec 126.16) keeps its recorded columns only. (Reach stated in
   review round 7, 66: every GCPL source with a verified CV hold, which is nearly every BioLogic
   GCPL Cell with a CCCV charge, uses the indexed reader for Time navigation.)
9. Downsampling keeps each hold's final row and the gap row after it, and hold starts while they
   fit, within an eighth of the point budget (amended in review round 1, see 33). "Each hold's
   final value" is guaranteed while the holds fit that share and, beyond it, in any zoomed window
   narrow enough to hold them; two holds are never joined.
10. The real cell 217/219 files were not found by a bounded 14-minute filename search of the one
    reachable network drive. The landmarks are checked on synthetic equivalents; the real-file
    check and EC-Lab parity are pending (export described in `scripts/compare_eclab_cv_current.py`).

**Part B — source notices**
11. Only the `offline` sources of complete Cells are rechecked, not every source of those Cells.
12. A rechecked complete-Cell source found changed becomes `changed`, but an update-after-check job
    never adopts it (complete Cells stayed out of automatic updates before).
13. Colours follow the guide's meaning table: can't be found = red, changed = orange, not prepared
    and archived = gray. Only the four kinds the spec names are grouped; other badges keep one
    badge each, with tooltips opening below the title.
14. The missing path travels only in the app's own badge; the AI (MCP) badge view keeps its field
    list, so paths are never sent to an AI client.

**Part C — address bar**
15. Starting an edit puts the caret at the end instead of selecting the whole path.
16. The start of the path folds into a "…" button (tooltip with the hidden part; click opens the
    editor); the middle is never cut. The fold uses a character budget plus scrolling to the end.
17. A Back or Forward that lands on a different folder than asked counts as a new visit and clears
    Forward. Refresh and failed requests keep both directions.

**Part D — damaged files**
18. The failure kind is a separate catalog column (catalog version 7 → 8, in place), not a new
    `metadata_state` value, so the parity snapshot's fields are unchanged.
19. Unknown kinds, old rows, reader-process exits and files changing during a read count as
    unreadable (retryable). Any `OSError` in the cause chain wins over a format error, because
    adapters wrap access failures in format errors. `struct.error`, `ValueError` and `KeyError` are
    too ambiguous to call damage.
20. Damaged files are still re-read on each scan, as all unavailable files are today; only the
    Retry button is withheld.

**Part E — online-only files**
21. **Download without asking** is now stored on the server (it must govern folder tracking and the
    AI connection). An existing browser value of "on" is not copied over, because the setting's
    meaning widened; it starts off. Review round 1: the browser keeps no copy at all, and the
    setting counts as off until the server answers.
22. The guard is enforced at the entry points that could download silently: the inspect-paths
    route (refuses unless the request carries the user's agreement or the setting is on), folder
    tracking and the AI tools. The interactive previews and continuation reads, already behind
    Spec 129's question, are unchanged so nothing that worked after the user agreed is refused.
    Amended in review round 2 (41): the app sends the agreement only when the user agreed.
    Amended in review round 7 (64): the agreement names the files the user agreed to.
23. *Superseded by 131.1 (no Append).* **Append** records the approval and checks that one tracked folder at once in a background
    thread; a waiting file is not a failed attempt and goes ahead on its own once downloaded.
    Review round 1: Append runs even with source monitoring off, automation paused or the watch
    turned off; then it checks only the approved file. An approval the check could not reach
    returns to waiting with the reason, so the panel stops polling. Amended in review round 2 (37):
    Append is offered only on the earliest waiting file, and later files wait for it.
24. `check_files` returns online-only files as failed rows (the rest are still checked);
    `import_cells` refuses the whole call before asking the user.

**Part F — interface defects**
25. The information notices become neutral gray; the online-only light blue stays (a Spec 129
    owner decision).
26. Removing the last card moves focus to the card above; only an empty list focuses the heading.
27. Quick access shows a placeholder of the final size on a cold open.

**Verification**
28. In-app browser checks and the before/after screenshots could not be made: starting the
    disposable dev servers needs an interactive approval, and the run was unattended. They are
    pending for the owner (see the review document for the exact checks).

**Review round 1** (findings in the review document)
29. The GCPL bump re-reads every BioLogic source at startup. Background preparation and the startup
    identity bring-forward never read an online-only file (unless Download without asking is on);
    such a source keeps its identity and cache, and the job lists it as skipped.
30. Because `gcpl23` changes no science of `gcpl22` (it only adds the display column), an unpinned
    render of a source with no `gcpl23` cache yet reads its registered `gcpl22` cache
    (`analysis_engine.usable_parser_identity`): new analyses, recompute and the Cell Database
    preview keep online-only, unreachable and not-yet-prepared BioLogic sources, with the grouped
    newer-parser notice. The rule is limited to an explicit list of science-equivalent bumps
    (only this one). Amended in review round 2 (40): only while the file cannot be read now
    without a download. Known limitation: other parser bumps, such as Spec 123's, still leave a
    source that cannot be re-read out of new analyses until its cache is rebuilt.
31. Source checks never hash an online-only file unless Download without asking is on. A
    placeholder whose size and modified time equal the recorded ones is the registered file and
    becomes online (a `changed` mark stays) whatever its earlier status (amended in review round 2,
    36: only when the recorded stat is the registered file's); one whose stat moved
    keeps its status and recorded stat unread. This tightens Spec 129, which read such a
    placeholder; a change in the cloud is found once the file is local. The Spec 129 tests that
    expected the read now expect no read.
32. `newer_parser` (per source) and `continuation_source_missing` (per Cell) join the grouped header
    notices: the earlier file reader in neutral gray, Cells left out in red. `newer_calc` is a
    single analysis-wide badge and stays one badge. Steps/DCIR "no match" badges keep their own
    card summaries.
33. MCP Time/Capacity values give CV hold ends at most half of each series' points; the rest is the
    unchanged envelope sample. When not every hold end fits, an even spread is kept and the
    response says how many (`cv_hold_ends` and a note). In the app's display decimation, hold rows
    take at most an eighth of the budget, like the overlap endpoints.
34. Complete Cells' sources stuck in `changing` are rechecked like offline ones, and
    `skipped_complete` counts only complete Cells with nothing rechecked. (Amended in review
    round 5, 54: scheduled checks recheck them at most daily, 50 per round.)
35. The "…" button of the Load cells path bar is named "Edit path" (it opens the editor); its
    tooltip shows the hidden start of the path.

**Review round 2** (findings in the review document)
36. A stored stat proves the registered file only while the source is not `changed`
    (`source_location.py`): leaving `changed` for `offline` or `changing` forgets the stat, and
    scientific preparation stores a stat only for an online source. A calculation puts an `offline`
    source back online only when the file's size and modified time equal that stat (and the
    registered size); the same rule governs an online-only placeholder in a source check. There is
    no registered modified time in the schema and no migration was added, so a source with no
    stored stat (never checked, or changed before it went missing) stays `offline`, with its
    notice, until a source check hashes it; that check finds a change again. A calculation may
    still mark a `changed` source `offline` while its file is missing (the "can't be found" notice
    is the truthful one then); the change is found again by the next hashing check.
37. *Partly superseded by 131.1: the hold stays; Append and `can_append` are gone.* Folder tracking keeps the order across a waiting online-only file. With filename ordering,
    every later new file (by the natural filename order) waits, shown as **Waiting** with the
    earlier file's name; earlier files go ahead. With the default start-time ordering every other
    new file waits, because the unread file's start time is unknown. Among waiting files the
    natural filename order decides which is earliest; only that one offers **Append** (the server
    refuses another with 409). After an Append, the files it held back follow in the same check,
    also with monitoring off.
38. Startup and the prepare request never stat a network source for the online-only pre-filter;
    such a source is left to the background worker, which checks it before reading.
39. A preparation job restores a skipped online-only source's earlier summary state exactly.
40. The `gcpl22` reading is kept only for a file that cannot be read now without a download
    (missing, or online only with Download without asking off); a local file is rendered at
    `gcpl23` and read again by the render, as before Spec 131. The newer-reader notice says so.
    (Amended in review round 5, 52: only an `online` file whose stat is the registered one;
    in review round 6, 57: never a network file.)
41. Interactive inspections (Load cells import, folder review, both previews, Add continuation)
    send the download permission only after the user agreed in the Spec 129 question or with
    Download without asking on. A file the listing thought local but the server refused as online
    only is asked about with the size the server reports, then read with permission; declining
    leaves it listed with the reason. Previews show the Spec 129 notice for it. (Amended in
    review round 7, 64: the permission names those files, not the whole request.)
42. The derived CV current series uses the sample's resolved current appearance (dash, width,
    markers on/off and size), like the recorded current; its origin stays in its name and hover.
43. MCP Time/Capacity values keep each current panel's derived values independently; hold ends
    come from whichever panel has them.
44. A figure or export window spends the hold-row share on the holds inside it.

**Review round 3** (findings in the review document)
45. Amends 40: the choice between `gcpl22` and `gcpl23` runs on request paths, so it never stats
    a share. A source stored as `offline` keeps `gcpl22` with no stat. A network path is decided
    from its stored status alone: `online` renders at `gcpl23` (the compute path rebuilds the
    cache from the share, as before Spec 131), anything else keeps `gcpl22`. Only a local path
    pays one stat (online-only placeholders are local). The identity changes only when the stored
    status, the caches or the local file change, so result-cache keys do not flip between requests.
    (Amended in review round 6, 57: a network path keeps `gcpl22` whatever its stored status.)
46. *Kept by 131.1 without the approved-file exception of 50.* Folder tracking decides the hold before reading a file: a file held behind an earlier waiting
    file is not hashed, opened or copied until it can follow. (Amended by 50: an appended file is read
    before it is held.) A held file therefore has no hash,
    and a duplicate among held files is found only when it is read.
47. *Kept by 131.1 for `online_only` and `waiting_for_earlier`; the Append parts are gone.* Each folder check that read the whole listing drops waiting entries (online only, appending,
    waiting) whose file is no longer in the folder, so a deleted or renamed file stops blocking
    Append. An incomplete listing drops nothing. An Append's check lists the whole folder too, so
    appending a file that has gone drops it and the next file offers Append.
48. *Superseded by 131.1 (no Append).* At startup an Append left unfinished (`download_approved`) goes back to waiting with "Append
    again to retry"; an approved file can be appended again. The panel stops checking an Append
    that shows no outcome after 10 minutes and shows it as **Not appended** with Append (a long
    download that is still running finishes on its own; Append again only queues a second check).
49. An update-after-check job skips a changed tail that is now an online-only placeholder unless
    Download without asking is on: it stays `changed`, the job reports it skipped (reason
    `online_only`, the size in the message). The per-file "Update from source" action is unchanged.

**Review round 4** (findings in the review document)
50. *Superseded by 131.1 (no Append; under start-time ordering nothing is read until every waiting file is local).* Amends 46: with the default start-time ordering, an appended (approved) online-only file is
    read (downloaded and inspected) even while other online-only files still wait unread, because
    only reading it makes its start time known. If others still wait unread it is then held as
    `read_waiting_for_order` ("Waiting"), keeping its approval and hash: later checks do not read
    it again, a restart does not undo it, and it is never refused as online only again. Append
    moves to the next unread file; once every file is read they attach in start-time order in one
    check. Files the user has not appended are still never read. A read file that changes on disk
    loses its approval (it waits for stability again, then follows as an ordinary local file).
    (Amended in review round 5, 53: while it waits to settle it still holds the later files.)
51. *Superseded by 131.1 (no Append, no folder-pass lock).* The scheduled folder pass takes the folder lock without waiting: while an Append's check (which
    may be downloading) holds it, that round's folder pass is skipped (debug log) so the source
    monitor's scheduled checks are not delayed; the next round checks the folders.

**Review round 5** (findings in the review document)
52. Amends 40 and 45: an unpinned render uses `gcpl23` for a registered `gcpl22` source only when
    its stored status is `online` and, on a local path, its size and modified time still equal
    its recorded stat of the registered content (and reading it downloads nothing). A `changed`
    or `changing` source, or an `online` one whose bytes moved since its last check or that has
    no recorded stat, keeps the `gcpl22` reading until a source check or an update from source
    decides; a render therefore never re-reads (and never marks as a parse error) a changed
    file because of the bump. A network path is still decided from its stored status alone. The
    newer-reader notice says changed files keep the earlier reading until updated from source.
    (Amended in review round 6, 57: a network path always keeps `gcpl22`.)
53. *Kept by 131.1 for online-only and waiting files; the approved and read-and-waiting parts are gone.* Amends 37 and 50: a waiting folder-tracking file (online only, approved, read and waiting,
    or waiting for an earlier file) whose size or modified time changes waits to settle again
    and still holds every later file, also in an Append's narrow check and when it changes while
    being read. The mark is kept in the candidate's `stability_state` (`pending_holds_order`);
    no schema change.
54. Amends 34: a scheduled (background) source check rechecks a complete Cell's `offline` or
    `changing` source at most once per 24 hours, using the stored `last_source_check_at`, and at
    most 50 such sources per round, least recently checked first. Manual checks recheck them all.
    A recheck that ends in an error or as online only does not stamp `last_source_check_at`, so
    such a source stays due (a cheap local stat in the online-only case).
55. The Load cells download dialog's "Don't ask again" says that it turns on Download without
    asking and that folder tracking and the AI connection will then also download online-only
    files without asking.
56. A render that must rebuild a missing cache (Cycles, Time/Capacity, Chargeability, Rate
    capability; the Cell Database cycle preview and replicate cycle frame) never reads a local
    online-only placeholder unless Download without asking is on. The Cell is left out with a
    `source_online_only` badge, grouped in the header as a light-blue notice naming the files
    ("stored online only; download it or turn on Download without asking, then Recompute").
    Network paths keep the earlier existence check (placeholders are local). A result computed
    while the file was not read stays cached under the same key, so after downloading the file
    the user recomputes, as the notice says.

**Review round 6** (findings in the review document)
57. Amends 40, 45 and 52 (a deliberate change of the round-3 decision): for a science-equivalent
    bump (`gcpl22` → `gcpl23`), a source on a network path keeps its registered `gcpl22` reading
    whenever that cache exists, whatever its stored status, `online` included; request paths make
    no stat of it. A stored `online` does not say the share file is unchanged, and the
    request-thread reparse would hash it over SMB and, if it grew, mark it a parse error. The
    startup identity bring-forward (whose worker checks the file before reading) or Update from
    source builds `gcpl23`. The newer-reader notice says a network file keeps the earlier reading
    until the app checks and reads it again in the background at startup, or it is updated from
    source.
58. File search: a header read that fails with a format error is listed as damaged only if the
    file's size and modified time still equal the listing's; a file that changed during the read
    (a workbook half saved) is a read failure with Retry, as on the normal path.
59. Folder tracking: Retry on a file that holds later files back while it waits to settle keeps
    the hold (`pending_holds_order`), so a later file is not appended ahead of it. The panel keeps
    offering Retry on such a file.
60. *Kept by 131.1 for `online_only`, `waiting_for_earlier` and settling holders.* Folder tracking: saving a watch's settings, and each folder check, drop waiting entries
    (online only, appending, read and waiting, waiting, or settling while holding) that the
    watch's extensions or filename pattern no longer match, so they hold nothing back. Names
    only; no file is touched. Other entries (failed, ignored) are left as they are.
61. The online-only guard of inspections (`import_inspection.online_only_refusal` without a
    caller's stat) and of the AI tools (`refuse_online_only`) makes no stat of a network path
    (UNC or mapped drive); placeholders are local OneDrive/SharePoint files. The inspection then
    reads a network file as before. `refuse_online_only` keeps its `before_approval` argument for
    its callers; it no longer changes anything.

**Review round 7** (findings in the review document)
62. Continuation inspection of a registered chain source (Files tab, folder tracking, Add
    continuation, the AI continuation tools, Cell merge) reads its timing and cycle range from the
    registered science-equivalent cache (`gcpl22`) whenever there is no `gcpl23` cache, whatever
    the file's state, local and readable included (`analysis_engine.inspection_parser_identity`,
    no stat). This is broader than renders (decision 52), which re-read a local readable file:
    an inspection draws nothing but timing, which is identical, so it never waits for a rebuild,
    and folder tracking no longer marks a new file `attach_failed` ("still preparing") after the
    bump. When a registered source has no usable cache at all, a local online-only placeholder
    is not built (that would download it) unless Download without asking is on: its inspection
    ends as an error with the online-only reason (terminal, so the Files tab stops polling; the
    chain cannot be submitted until the file is downloaded). Otherwise the build is scheduled as
    before, keyed on the stored identity, so no header is read on the request thread; a network
    file's cache is still built in the background, as before Spec 131. Network paths are not
    stat'ed for the online-only check (placeholders are local).
63. *Kept by 131.1 for the scheduled pass; the Append's check is gone.* Folder tracking commits before each file read (an Append's read is a download) and before
    each chain inspection, in the scheduled pass and in an Append's check alike, so no SQLite
    write transaction is open while a file downloads. A check that fails part-way keeps what it
    had written before the failure (candidate marks), instead of rolling the whole check back.
64. The inspect-paths route takes `allow_online_only_paths`, the files the user agreed to
    download; another online-only file in the same request is refused with its size and goes
    through the ask-again question. Paths match case- and separator-insensitively. The boolean
    `allow_online_only_download` still allows every file for older callers; no app caller sends
    it. Download without asking still allows every file.
65. Cache cleanup, the automatic size limit and a single item's cleanup treat a source whose file
    is an online-only placeholder like an offline one: never evicted automatically, and a single
    item's cleanup asks for confirmation. Settings → Storage labels it **Online only** (blue)
    instead of **Offline**. The check reuses the one stat the availability check already made;
    it applies even with Download without asking on (eviction would make the next render download).
66. Decision 8 stays: the reusable navigation arrays still skip sources with the derived CV
    current. Including the column needs a format bump and the hold-row decimation (decision 9) in
    the reusable path, which is not cheap and safe in a review fix. The reach is every GCPL
    source with a verified CV hold; those Cells use the indexed reader for Time navigation (as
    every source did before Spec 058's arrays were prepared).

**Review round 8** (findings in the review document)
67. Family workers never check source files: their source copies carry no path, and a stat of
    `""` fails, which flagged every source of a promoted (4+ Cell) Cycles miss offline. `compute`
    without a session skips the source check and emits no availability badges; the owner runs the
    same check (`analysis_engine.apply_source_status`, the serial rule: stat, mark `offline`, put a
    found `offline` file back `online` when its stat is the registered one, `source_changed`)
    after merging, so serial and worker results carry the same availability badges (order may
    differ) and the Part B reset works for multi-Cell analyses. Steps, DCIR, Chargeability, Rate
    and Time/Capacity computes never statted sources (their availability badges come from stored
    status), so nothing changes there.
68. One cause, one notice (amends decisions on the online-only notice): a source whose missing
    cache was not rebuilt because it is online only gets only `source_online_only` (no
    `cache_missing`, and no `continuation_source_missing` when every missing source of the chain
    is online only). A source that can't be found gets no `cache_missing`; it keeps
    `source_offline` and the chain notice, since the offline notice says the plots use saved data
    and only the chain notice says the Cell is left out. A missing cache at a pinned older identity
    keeps `cache_missing` as before. Cycles and Time/Capacity both; the `cache_missing`
    explanation now says Recompute prepares it when its source file can be read.
69. MCP `list_sources`/`inspect_sample` source times use `inspection_parser_identity` (decision
    62), so a source registered by the science-equivalent earlier reader reports its times.
70. The file preview of a CP source with electrodes follows the request-path rules: while
    `usable_parser_identity` keeps the registered science-equivalent cache (online only, network,
    changed, offline), the preview uses it and reads nothing; otherwise it reads the file only when
    `source_readable_without_download_on_request` allows (local, online, unchanged stat, not an
    online-only placeholder unless Download without asking is on) and refuses with 409 instead.
    A file on a network share is therefore no longer reparsed by this preview (conservative: no
    SMB hash on the request thread); the background bring-forward prepares it.

**Review round 9** (findings in the review document)
71. *Superseded by 131.1 (no Append; a still-preparing file is left for the next pass, as before Spec 131).* An Append's folder check (`cell_folder_watch.run_watch_now`) waits for the cache builds its
    own continuation inspection starts, inspecting again every second, up to 3 minutes shared
    across the check (`APPEND_PREPARE_WAIT_SECONDS`), and ends at once at shutdown; then it
    attaches as before. It waits only while a build it started is running (a missing or failed
    source ends it). The candidate stays `download_approved` (panel: "Appending") while it waits.
    A file still preparing when the wait ends is `attach_failed` with `stability_state`
    `append_preparing` (no schema change), as are the files ordered after it; the panel labels it
    **Preparing** with Retry. Retry (or Append) on such a file makes all of them
    `download_approved` again and runs the Append's check at once, even with monitoring off,
    paused or the tracking turned off. The scheduled pass does not wait (amends decision 63's
    scope only in that an Append's check may now hold the folder-pass lock up to the wait).
    The panel keeps checking a **Preparing** file only while tracking runs (only the watcher can
    append it without a Retry), within the Append stall limit, and refreshes the Cell's sources,
    analyses and activity when it is appended.
72. The request-path source check of a Cycles render (serial and family-worker paths alike) never
    stats a network source whose stored status is `offline` (it keeps its offline notice until a
    source check). Other network sources are stat'ed together on a pool of 4 threads, with one
    2-second budget of waiting per request (`SOURCE_STAT_BUDGET_SECONDS`, shared by every Cell);
    a source not answered in time keeps its stored status and notice, with no flip either way.
    A stat stuck on a share is left to finish on its own. Local paths are stat'ed inline as
    before.
73. Steps and DCIR, which never reparse, read a source at its registered science-equivalent
    cache (`gcpl22`) while the current-identity (`gcpl23`) cache does not exist yet, also for a
    local readable file that Cycles would re-read (`analysis_engine.family_parser_versions`).
    The identity read is the one in the result-cache key, so the result refreshes once the
    `gcpl23` cache exists. A pinned identity is kept. Chargeability and Rate capability are
    unchanged (they may rebuild a missing cache).
74. The CP electrode preview reads the prepared current-identity cache when the source can't be
    read here now (online only, network, changed) instead of refusing with 409. A readable file
    is still reparsed (which also repairs its registered identity, as tested before), and a file
    that is missing still gets the earlier 409 (conservative: those behaviours are tested and the
    finding named the "isn't prepared yet" refusal).
75. A tracked-tails source check (the scheduled one) also rechecks an ongoing Cell's earlier
    sources marked `offline` or `changing`, with the complete Cells' limits (once a day, 50 per
    round shared, least recently checked first; manual checks recheck all). Such a source is
    recheck-only: an automatic update never adopts it.
76. The metadata source check puts an `offline` source back `online` without hashing when its
    size and modified time equal its stored stat of the registered content (decisions 31 and 36:
    not for a `changed` source or one without a stored stat); a moved stat is hashed as before.
