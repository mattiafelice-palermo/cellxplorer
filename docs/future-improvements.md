---
cellxplorer-backlog: 1
---

# CellXplorer future improvements

This is an exploratory backlog for ideas that are not yet committed to a numbered
specification. Ideas can be captured here in rough form and promoted to a formal spec
when their scope and acceptance criteria are clear.

Each idea title ends with its proposal date and ISO week number, for example
`### Idea title — 2026-12-05 (W49)`. Add new ideas to the index table below as well, and
score them in the priority ranking.

## Index

Newest first. "by" means the idea already existed on that date; its exact proposal date was not recorded.

| Proposed (ISO week) | Idea | Section |
|---|---|---|
| 2026-12-08 (W50) | Take the file check's size and date from the open file instead of a separate network lookup | Performance and reliability |
| 2026-12-07 (W50) | Replace the flood of "source offline" badges in the analysis header | User interface and experience |
| 2026-12-06 (W49) | Check how OneDrive and SharePoint on-demand files are handled | Import, parsing, and data management |
| 2026-12-06 (W49) | Show BioLogic charge-CV current reconstructed from ΔQ/Δt, checked against EC-Lab | Analysis and scientific capabilities |
| 2026-12-06 (W49) | Remove all duplicate or conflicting files in one click | Import, parsing, and data management |
| 2026-12-06 (W49) | Cell database shows only 2 Cells after a large import | Import, parsing, and data management |
| 2026-12-06 (W49) | Stop another folder flashing when opening a network folder | Import, parsing, and data management |
| 2026-12-06 (W49) | Fix slow character deletion in the Load cells address bar | Import, parsing, and data management |
| 2026-12-06 (W49) | Profile the folder walk during the daily index check on network locations | Performance and reliability |
| 2026-12-05 (W49) | Lock the import footer while Cells are being registered | Import, parsing, and data management |
| 2026-12-05 (W49) | Investigate repeated "Reconnecting" after indexing finishes | Import, parsing, and data management |
| 2026-12-05 (W49) | Make "Some files need attention" actionable | Import, parsing, and data management |
| 2026-12-05 (W49) | Recognize an original source that supersedes a portable-report copy | Import, parsing, and data management |
| 2026-12-05 (W49) | Click a plot element to edit its settings | User interface and experience |
| 2026-12-05 (W49) | Streamline the plot toolbar and navigation | User interface and experience |
| 2026-12-05 (W49) | Rewrite overlong and technical tooltips | User interface and experience |
| 2026-12-04 (W49) | Show time remaining and priority on search-location indexing progress | Import, parsing, and data management |
| 2026-11-22 (W47) | Graceful abort when a network drive disconnects during scanning or reading | Import, parsing, and data management |
| 2026-11-22 (W47) | Investigate "Load cells" failing to open the import dialog on first click | Import, parsing, and data management |
| 2026-11-22 (W47) | Keep local folders and drives visible when the remembered startup path is unreachable | Import, parsing, and data management |
| 2026-11-22 (W47) | Investigate and speed up network-folder navigation compared to Windows File Explorer | Import, parsing, and data management |
| by 2026-11-22 (W47) | Staged cell additions in analysis | Product and workflow |
| by 2026-11-22 (W47) | Create an analysis from the Cell database | Product and workflow |
| by 2026-11-22 (W47) | Improve the Add Cells to analysis picker | Product and workflow |
| by 2026-11-22 (W47) | Bulk data exporter | Product and workflow |
| by 2026-11-22 (W47) | Report bugs and improvements with screenshots | Product and workflow |
| by 2026-11-22 (W47) | Analysis landing page with categorized plot overview | Analysis and scientific capabilities |
| by 2026-11-22 (W47) | Evaluate charge-side capacity retention | Analysis and scientific capabilities |
| by 2026-11-22 (W47) | Automatically detect and tag DCIR and FC protocol segments | Analysis and scientific capabilities |
| by 2026-11-22 (W47) | Richer columns and ordering in the Cell adder | User interface and experience |
| by 2026-11-22 (W47) | Improve Cell-loading path navigation | User interface and experience |
| by 2026-11-22 (W47) | Configurable folder-browser columns and sorting | User interface and experience |
| by 2026-11-22 (W47) | Percentage-based plot reference lines | User interface and experience |
| by 2026-11-22 (W47) | Correct plot hover coordinates and pointer alignment | User interface and experience |
| by 2026-11-22 (W47) | Highlight curve points on hover | User interface and experience |
| by 2026-11-22 (W47) | Select plot data points and inspect raw data | User interface and experience |
| by 2026-11-22 (W47) | Prevent false plot changes after PNG download | User interface and experience |
| by 2026-11-22 (W47) | Repair non-consecutive specific-cycle plots | User interface and experience |
| by 2026-11-22 (W47) | Verify foreground responsiveness with three indexed NAS locations | Performance and reliability |
| by 2026-11-22 (W47) | Prevent unnecessary cross-plot cache invalidation | Performance and reliability |
| by 2026-11-22 (W47) | Isolate updater process shutdown by release channel | Packaging, deployment, and maintenance |
| by 2026-11-22 (W47) | Make automatic updates non-interactive | Packaging, deployment, and maintenance |

## Priority ranking

Scored 2026-12-06 (W49). Each idea gets three scores from 1 to 5:

- **Impact (I):** benefit to users. Ideas that fix or add scientific results are scored
  higher (owner decision, 2026-12-06).
- **Effort (E):** 1 = hours, 5 = weeks.
- **Risk (R):** chance of breaking something; 1 = isolated UI, 5 = scientific data, the
  database or the updater.

**Score = 2 × I ÷ (E + R).** Above 1 the benefit outweighs the cost. Ties go to the higher
impact, then to the lower risk. Start from the top. Where one part of an idea is much
cheaper than the rest, the parts are scored separately. The scores are estimates from the
entries and a quick look at the code; rescore an idea when you learn more.

| # | Idea | I | E | R | Score |
|---|---|---|---|---|---|
| 1 | Lock the import footer: disable Import and Back while registering | 3 | 1 | 1 | 3.00 |
| 2 | Cell database shows only 2 Cells after a large import | 4 | 2 | 1 | 2.67 |
| 3 | Create an analysis from the Cell database | 4 | 2 | 1 | 2.67 |
| 4 | Keep local folders and drives visible when the remembered startup path is unreachable | 4 | 2 | 2 | 2.00 |
| 5 | Remove all duplicate or conflicting files in one click | 3 | 2 | 1 | 2.00 |
| 6 | Make "Some files need attention" actionable | 3 | 2 | 1 | 2.00 |
| 7 | Investigate "Load cells" failing to open the import dialog on first click | 3 | 2 | 1 | 2.00 |
| 8 | Verify foreground responsiveness with three indexed NAS locations | 3 | 2 | 1 | 2.00 |
| 9 | Check how OneDrive and SharePoint on-demand files are handled | 3 | 2 | 1 | 2.00 |
| 10 | Replace the flood of "source offline" badges in the analysis header | 3 | 2 | 1 | 2.00 |
| 11 | Recognize an original source that supersedes a portable-report copy: step 1, name the conflict | 2 | 1 | 1 | 2.00 |
| 12 | Fix slow character deletion in the Load cells address bar | 2 | 1 | 1 | 2.00 |
| 13 | Prevent false plot changes after PNG download | 2 | 1 | 1 | 2.00 |
| 14 | Improve Cell-loading path navigation | 2 | 1 | 1 | 2.00 |
| 15 | Repair non-consecutive specific-cycle plots | 5 | 3 | 3 | 1.67 |
| 16 | Bulk data exporter | 3 | 3 | 1 | 1.50 |
| 17 | Evaluate charge-side capacity retention | 3 | 2 | 2 | 1.50 |
| 18 | Show BioLogic charge-CV current reconstructed from ΔQ/Δt, checked against EC-Lab | 5 | 4 | 3 | 1.43 |
| 19 | Stop another folder flashing when opening a network folder | 2 | 2 | 1 | 1.33 |
| 20 | Show time remaining and priority on search-location indexing progress | 2 | 2 | 1 | 1.33 |
| 21 | Rewrite overlong and technical tooltips | 2 | 2 | 1 | 1.33 |
| 22 | Staged cell additions in analysis | 2 | 2 | 1 | 1.33 |
| 23 | Percentage-based plot reference lines | 2 | 2 | 1 | 1.33 |
| 24 | Investigate and speed up network-folder navigation compared to Windows File Explorer | 3 | 3 | 2 | 1.20 |
| 25 | Richer columns and ordering in the Cell adder | 3 | 3 | 2 | 1.20 |
| 26 | Correct plot hover coordinates and pointer alignment | 3 | 3 | 2 | 1.20 |
| 27 | Improve the Add Cells to analysis picker | 3 | 3 | 2 | 1.20 |
| 28 | Graceful abort when a network drive disconnects during scanning or reading | 4 | 4 | 3 | 1.14 |
| 29 | Automatically detect and tag DCIR and FC protocol segments | 5 | 5 | 4 | 1.11 |
| 30 | Analysis landing page with categorized plot overview | 3 | 4 | 2 | 1.00 |
| 31 | Select plot data points and inspect raw data | 3 | 4 | 2 | 1.00 |
| 32 | Report bugs and improvements with screenshots | 3 | 4 | 2 | 1.00 |
| 33 | Investigate repeated "Reconnecting" after indexing finishes | 3 | 3 | 3 | 1.00 |
| 34 | Streamline the plot toolbar and navigation | 3 | 3 | 3 | 1.00 |
| 35 | Prevent unnecessary cross-plot cache invalidation | 3 | 3 | 3 | 1.00 |
| 36 | Lock the import footer: Cancel import that interrupts registration | 3 | 3 | 3 | 1.00 |
| 37 | Configurable folder-browser columns and sorting | 2 | 3 | 1 | 1.00 |
| 38 | Highlight curve points on hover | 2 | 2 | 2 | 1.00 |
| 39 | Profile the folder walk during the daily index check on network locations | 2 | 2 | 2 | 1.00 |
| 40 | Take the file check's size and date from the open file instead of a separate network lookup | 2 | 1 | 3 | 1.00 |
| 41 | Isolate updater process shutdown by release channel | 3 | 3 | 4 | 0.86 |
| 42 | Click a plot element to edit its settings | 3 | 5 | 3 | 0.75 |
| 43 | Make automatic updates non-interactive | 3 | 4 | 5 | 0.67 |
| 44 | Recognize an original source that supersedes a portable-report copy: steps 2–3, detect and relink | 3 | 5 | 4 | 0.67 |

Notes on the ranking:

- Items 4, 5, 7, 10, 11, 13 and 18 all touch the **Load cells** dialog; doing them as one
  branch lowers the effort of each.
- Items 8 and 32 may have changed after Specs 127 and 128; recheck before planning them.

## Product and workflow

### Staged cell additions in analysis — by 2026-11-22 (W47)

When adding Cells to an analysis, place newly selected Cells into a staged list so
the user can review and remove them before confirming.

Partly done: the picker already has an **Add and close** action. What remains is the
staged review list.

Acceptance details to clarify later:

- Whether staged additions should be visibly distinguished from existing analysis Cells.
- Whether the regular confirmation action keeps the dialog open for further additions.
- What should happen when the user removes a Cell that was already in the analysis.

### Create an analysis from the Cell database — by 2026-11-22 (W47)

Add a new button/action in the Cell database that creates an analysis directly from
the selected Cell or Cells, reducing the need to open the analysis workflow first
and add the Cells manually.

Acceptance details to clarify later:

- Whether the action is available for one Cell, multiple selected Cells, or both.
- Whether it opens a new analysis immediately or first asks for an analysis name.
- Whether the new analysis opens directly in the plot view.

### Improve the Add Cells to analysis picker — by 2026-11-22 (W47)

When adding samples to an analysis, default the picker to Cells rather than
replicates. Consider separating the picker into two panels: one showing Cells and
replicates located in project folders, and another showing Cells and replicates that
are not currently placed in a project.

Acceptance details to clarify later:

- Whether the two panels share search, filtering, and selection state.
- How a Cell or replicate that belongs to multiple folders is displayed.
- Whether the default-to-Cells choice persists per user or is always the application
  default.

### Bulk data exporter — by 2026-11-22 (W47)

Export the data behind all plots of an analysis, or of one analysis tab, in one
operation, for example as CSV or Excel, so the user can package a complete analysis
without downloading each dataset by hand.

Partly done: batch image export of saved plots exists (Spec 125,
`BatchImageExportModal.tsx`). What remains is the bulk data export.

Acceptance details to clarify later:

- How data files are named and how they match the exported images.
- Whether the export is a folder, ZIP archive, workbook, or a combination of these.
- Whether exports include only visible/configured plots or all available plot types.
- How shared data, duplicate plots, and plot-specific visibility settings are handled.

### Report bugs and improvements with screenshots — by 2026-11-22 (W47)

Add a Beta-only in-app way to communicate a bug report or improvement suggestion
together with a screenshot. The feedback button should remain available while other
modals are open, so users can report issues in the exact state where they encountered
them. The report flow should capture the user's description and, where appropriate,
useful context such as the current page, plot, release channel, and application
version so the issue can be reproduced and triaged more efficiently.

Acceptance details to clarify later:

- Whether screenshots can be pasted, captured in-app, annotated, or uploaded as files.
- Whether reports are saved locally, opened as an email/template, or sent to a remote
  issue tracker.
- Which diagnostic context is included automatically and what privacy controls are
  needed before submission.
- How the feedback control is layered and positioned so it remains reachable without
  breaking modal focus, keyboard navigation, or accessibility.

## Analysis and scientific capabilities

### Analysis landing page with categorized plot overview — by 2026-11-22 (W47)

Add a landing page for each analysis that provides an overview of all available plot
types, organized into meaningful categories. The page should act as the analysis
home and make it easy to discover and open plots without navigating an unstructured
list.

Acceptance details to clarify later:

- Which plot categories to use, such as overview, capacity, voltage, rate, and diagnostics.
- Whether each plot entry shows availability, configuration status, or a preview.
- Whether saved plots and not-yet-configured plot types appear together or separately.

### Evaluate charge-side capacity retention — by 2026-11-22 (W47)

Check whether capacity retention should also be available for charge capacity, in
addition to the currently implemented discharge-capacity retention. Confirm the
scientific meaning, naming, defaults, and whether both directions should be shown
together or as separate metrics.

### Automatically detect and tag DCIR and FC protocol segments — by 2026-11-22 (W47)

Automatically detect DCIR and FC portions of a protocol and use the recognition to
augment the information shown in the cycle, Steps, and Time / capacity views. The
detected protocol features should also be surfaced as automatic tags or annotations
in the protocol editor/viewer, so users can identify relevant segments without
manually inspecting every step.

Acceptance details to clarify later:

- Which electrical and timing signals define DCIR and FC, and how ambiguous segments
  are reported.
- Whether detection is advisory metadata or can change plot grouping and analysis
  behavior.
- How confidence, overrides, and detection provenance are shown to the user.
- Whether tags are persisted per source/protocol and included in exports.

### Show BioLogic charge-CV current reconstructed from ΔQ/Δt, checked against EC-Lab — 2026-12-06 (W49)

The owner has a short spec for this, kept here in condensed form. Goal: make the
BioLogic charge-CV current visible in the voltage/current stacked plot, verify it against
EC-Lab for cells 217 and 219, and test it through the plot a researcher actually opens.

**Observation.** EC-Lab shows current during the CV phase of both original GCPL files.
CellXplorer shows the voltage plateau but leaves the current blank. Both files record
timestamps and incremental charge (`dq`, mAh) throughout CV, but neither has a dedicated
current column. The ordinary control field changes units from mA during CC to V during CV.

**Source files.** Match by filename and checksum, because Cell IDs differ between
libraries. Both are in the same researcher folder, with cell 219 in its restart
subfolder.

- Cell 217: `BB_eNargiZinc_NiGasketel_ZnSigma_TMHA_soaked_03_GCPL_C16.mpr`
- Cell 219: `BB_eNargiZinc_NiGasketel_ZnSigma_TMHA_soaked_restart_03_GCPL_C16.mpr`

**Implementation.**

1. Trace the data path from the BioLogic GCPL reader through the cache and the
   Time/Capacity calculation to the voltage/current stacked plot. Both cells have zero
   summarized cycles. The plot must work for the full recorded run and when zoomed into
   a single hold.
2. Keep valid recorded current wherever it exists. For a verified CV interval with no
   recorded current, use the signed interval average `3600 × dq_mAh / elapsed_seconds`,
   with the instrument's measured charge increment and the original timestamp
   precision. Never read the control field's voltage setpoint as current.
3. Align intervals with EC-Lab. At first, assign each charge increment to its ending
   record and use only intervals whose two endpoints lie in the same uninterrupted CV
   hold. Leave gaps across CC-to-CV transitions, rests, source changes, invalid charge
   increments, and zero or negative elapsed time. Keep true short intervals: cell 217's
   final intervals are about 0.0002 s.
4. Draw the reconstructed current on the current panel at the right time, in mA, and
   label its origin in the legend or hover, for example "CV current, interval average
   from ΔQ/Δt". Short holds must stay findable when zooming, and downsampling must keep
   their final value. Keep the recorded-versus-derived distinction available to
   downstream consumers. Review cache invalidation (`CALC_VERSION`) so Cells already
   imported gain the trace after updating.

**Independent check against EC-Lab.**

5. Open both original MPRs in EC-Lab and identify the exact current variable the
   researcher sees, with its label and units. Export it with time, charge increment and
   step or mode where available, at enough precision to resolve cell 217's 0.2 ms
   intervals. Record the EC-Lab version and export settings. If EC-Lab or its exports are
   unavailable, finish the implementation and internal checks, then report EC-Lab parity
   as pending and name the export needed.
6. Align CellXplorer and EC-Lab values by source, hold and timestamp. Compare every
   matched interval, checking the transition into CV and each hold's last interval
   separately. Report matched and unmatched counts, the maximum absolute current
   difference, and a tolerance justified by the export precision. Look for a systematic
   one-record shift. The independent reference must be an actual EC-Lab export.

**Regression landmarks.** These were reconstructed independently from the MPR charge
increments. They catch unit, rounding and alignment errors, but don't replace the EC-Lab
comparison.

- Cell 217 has ten short holds, each with two intervals wholly inside CV.
  - All ten final interval averages are below 0.512 mA.
  - Hold 2 goes from about 0.733 to 0.490 mA.
  - Hold 10 ends at about 0.187 mA.
- Cell 219 has four holds.
  - They last about 9.43, 10.00, 10.00 and 4.71 hours.
  - Their final averages are about 5.77, 3.72, 4.26 and 5.09 mA.
  - Holds 1 and 3 rebound after the initial taper, and smoothing must not hide this.

**Acceptance evidence.**

- A screenshot of cell 217 zoomed into hold 2, with the voltage and current panels
  aligned.
- A screenshot of cell 219 showing a sustained CV hold and its rebound.
- The per-hold EC-Lab comparison.
- Focused regression tests for:
  - recorded-current precedence;
  - CC/CV boundaries;
  - invalid intervals;
  - the 0.2 ms final interval.
- The repository's branch, cache-version and preflight rules apply.

## Import, parsing, and data management

### Graceful abort when a network drive disconnects during scanning or reading — 2026-11-22 (W47)

When scanning, indexing, or importing files from a network drive (SMB/UNC/NAS) and
the network connection drops mid-read, prevent the application from freezing or
hanging indefinitely. Detect the stalled or disconnected network read within a
bounded timeout, abort the operation gracefully, and return the interface to a
responsive, recoverable state with a clear message.

Acceptance details to clarify later:

- Which operations are covered (folder browsing, header inspection, full file import,
  and background index scanning).
- What timeout and cancellation mechanism are used for blocking OS/SMB file reads.
- Whether partially completed batch operations retain already-read items or roll back
  cleanly.

### Investigate "Load cells" failing to open the import dialog on first click — 2026-11-22 (W47)

Investigate why clicking **Load cells** can occasionally fail to open the cell-loading
dialog on the first click. This was observed after restarting the application
following a network-drive disconnect, though it is not yet confirmed whether it is
caused by the prior network disconnect (for example, probing an unreachable
last-visited network path) or by an independent frontend state / lazy-loading issue.

Acceptance details to clarify later:

- Whether a remembered unreachable network folder path blocks or delays modal open.
- Whether the click is dropped while lazy-loading the import launcher chunk or waiting
  on an initial query.
- How to guarantee that clicking **Load cells** always opens the modal immediately.

### Keep local folders and drives visible when the remembered startup path is unreachable — 2026-11-22 (W47)

When the **Load cells** modal opens on a remembered last-visited network path that is
no longer reachable (for example, after a network disconnect), the dialog currently
stalls while waiting on that path and then shows a "path is not accessible" error
while leaving the rest of the sidebar / local folders and drives empty. Ensure that
local drives, known folders (Desktop, Documents, Downloads), and recent accessible
locations always remain visible and navigable even when the initial or requested
network path fails or times out, and avoid blocking initial modal interaction on a
slow/offline UNC or mapped-drive path.

Acceptance details to clarify later:

- Whether known local roots/drives should be fetched independently or always included
  in the error response when the target path is inaccessible.
- Whether an unreachable remembered startup path should time out quickly and offer a
  one-click fallback to a local default folder.

### Investigate and speed up network-folder navigation compared to Windows File Explorer — 2026-11-22 (W47)

Even with the 180 ms delayed loading indicator in the **Load cells** browser, navigating
between folders on a network drive in CellXplorer is noticeably slower than browsing the
same network folders in Windows File Explorer. Profile `/api/files/browse` and related
import-picker requests on SMB/UNC shares to identify and eliminate redundant network
round-trips (such as per-entry `Path.resolve()`, extra `stat()` calls beyond
`os.scandir()` `DirEntry` attributes, synchronous drive/root probing on every folder
change, or eager header hint requests competing with directory listing).

Acceptance details to clarify later:

- How much of the latency comes from `/api/files/browse` directory enumeration versus
  secondary requests (such as `import_file_hints` or root/drive refresh).
- Whether `os.scandir()` cached `DirEntry.stat(follow_symlinks=False)` attributes can
  replace per-file path resolution and stat calls on network shares.

### Show time remaining and priority on search-location indexing progress — 2026-12-04 (W49)

The **Indexing search location** activity card shows the phase and a count (for example
"Checking source headers · 1892 / 7426") but no sense of how long is left. On a large
network location (about 7,400 headers on a UNC share) header checking ran for roughly an
hour with only "Still running" as guidance. Add an estimated time remaining, and say
whether the work is currently running as low-priority background work or at normal
foreground priority.

Acceptance details to clarify later:

- How the estimate is computed (recent throughput window versus whole-run average) and
  how it behaves when throughput is uneven, paused, or throttled on network shares.
- When the estimate is too unreliable to show (early in a phase, after a resume) and what
  replaces it.
- Which priority states exist (background/low priority, normal, paused by automation or
  by foreground activity) and whether the user can switch priority from the card.
- Whether the same estimate and priority labels apply to other long-running jobs in the
  Activity Center (imports, cache preparation).

### Investigate repeated "Reconnecting" after indexing finishes — 2026-12-05 (W49)

After header indexing completes on a network location, and before the location shows
monitoring as connected, the location card repeatedly drops into **Reconnecting** with
"Reconciliation was incomplete. Last known results are retained; retrying." and "Some
folders could not be scanned. Results may be incomplete; check access and refresh." The
location then loops continuously: **Reconnecting** → **Monitoring connected** with a
**Scanning** badge and "Checking source headers · 4 / 7" → **Reconnecting** again. The
small header pass looks like a retry of the same handful of problem files (the pending
and metadata-unavailable ones; "metadata unavailable" moved from 7 to 4 between
cycles), so failing or slow reads of those files may be what marks reconciliation
incomplete and restarts the cycle. The card also says "Not scanned yet" next to counts
from a finished scan (1338 searchable candidates, 1331 with metadata), which
contradicts itself.

Acceptance details to clarify later:

- Whether the repeated reconciliation comes from the change subscription failing to
  attach on the share, from reconciliation timing out on a large tree, or from
  something else. Recheck after Specs 127 and 127.1, which changed how header readers
  run; the loop may look different now.
- Which folders could not be scanned, and whether this is a real access failure or a
  transient one that retrying fixes.
- Whether repeatedly failing files are retried on every reconciliation, and whether they
  should back off or be parked as "metadata unavailable" instead of forcing a new cycle.
- That the loop stops: after a completed pass, the location should settle in
  **Monitoring connected** without another reconnect unless something actually changed
  or the connection actually dropped.
- That the card's state wording stays consistent after a completed scan (no "Not scanned
  yet" beside real results).
- Whether transient retries should be shown at all, or only once they persist.

### Make "Some files need attention" actionable — 2026-12-05 (W49)

A search location can show a **Some files need attention** badge (with counts such as
"6 pending / 2 excluded / 7 metadata unavailable"), but the user cannot see which files
are affected, why, or whether they need to do anything. The badge raises an alarm
without a way to act on it. Let the user open the list of affected files with a short
reason for each (unsupported format, unreadable, header metadata unavailable, still
pending) and a clear next step where one exists, or say plainly that no action is needed.

Acceptance details to clarify later:

- Which states deserve a warning badge versus quiet information (excluded unsupported
  files and pending files probably should not be warnings).
- Where the file list lives (expandable card section, modal, or a filter in indexed
  search) and how it copes with large counts.
- Which actions to offer per file or reason (retry, open containing folder, exclude,
  nothing needed).
- Badge wording and severity that matches the visual style guide's feedback states.

### Recognize an original source that supersedes a portable-report copy — 2026-12-05 (W49)

Observed workflow: a colleague shares a portable analysis with the source files embedded
(copies frozen at the time of export), and the user imports it. Later the user gains
access to the colleague's original source files, which have kept cycling. Importing the
originals fails with "A Cell with this name already exists. Rename the conflicting Cell
before importing." The message does not say which of the three staged files conflicts,
or with which existing Cell. After renaming all three, the import succeeds, but the
library now holds two Cells per sample: an obsolete embedded copy and the live original.
Analyses still point at the obsolete copy.

The staging step already labels these files **Similar file** / "Similar library file"
and links them to the existing Cell, so part of the matching exists; the conflict error
and the final import do not use it.

Possible improvements, from easiest to hardest:

1. **Name the conflict.** Say which staged file collides with which existing Cell, and
   show the error on that file's card rather than only in the footer.
2. **Detect a superseding source.** When a staged file matches an existing Cell's name
   or similarity, compare the data: if the existing source's records are an exact prefix
   of the staged file (same header identity, identical rows up to the copy's end, the
   staged file continuing past it), describe it as "a newer version of this Cell's
   source".
3. **Offer to relink.** Let the user replace the existing Cell's source with the
   original path, keeping the Cell's name, notes, replicate groups, folders and analysis
   membership, instead of creating a duplicate. The original then becomes the tracked
   tail and gets normal update monitoring.

Acceptance details to clarify later:

- How strict the prefix comparison must be (checksums of a prefix, record-by-record
  comparison of the cached raw data, or header identity plus row counts and timestamps)
  and how it behaves when the copy came from a different export format.
- Whether relinking is a separate explicit action or a choice inside the import review.
- What happens to the embedded copy's app-managed file and caches after a relink, and
  whether the relink is recorded in source provenance and the activity log.
- How multi-source Cells are handled (the original may correspond to the tail of a
  chain, or to several embedded sources).
- Whether the same check should run for any name conflict, not only portable-report
  copies.

### Lock the import footer while Cells are being registered — 2026-12-05 (W49)

During a long import (190 Cells), the **Registering Cells** panel showed "Validating
drafts" and "Committing Cell registration" for a long time, but the footer stayed as if
nothing were running: **Import 190 cells** remained clickable, **Back** stayed enabled,
and **Cancel** gave no sign of what it would do to the running registration.

Proposed footer behavior while registration runs:

- **Import** is disabled (greyed out, ideally showing that it is busy).
- **Back** is disabled.
- **Cancel** becomes a red **Cancel import** that interrupts the registration. Because
  registration commits as one transaction, cancelling before the commit leaves no
  partial Cells.
- Once registration has committed and the panel reaches **Preparing cycling data**, a
  **Continue in background** button appears so the user can close the dialog while
  caches are prepared.

Acceptance details to clarify later:

- Whether cancellation is possible at every point of the commit, or only before it
  starts, and what the button says when it can no longer cancel.
- Confirmation before cancelling a long import, and what the user sees afterwards
  (drafts kept for a retry, or the dialog reset).
- What cancelling means during **Preparing cycling data** (stop preparation only; the
  Cells stay registered).
- That the dialog's close button and Escape follow the same rules as **Cancel**.
- Red destructive styling as defined in the visual style guide.

### Fix slow character deletion in the Load cells address bar — 2026-12-06 (W49)

Bug. In the **Load cells** window, editing the folder path in the address bar and deleting
characters with the **Delete** key is extremely slow: each key press lags visibly, so
clearing part of a path takes much longer than it should.

Suspected cause, not confirmed: the address-bar text (`pathInput`) is state of the whole
`ImportFilesystemPickerModal` (about 1,800 lines). So every key press may re-render the
entire dialog, including the folder listing, and holding Delete repeats that many times
per second. A fix would keep the draft path in a small component of its own, or keep the
listing from re-rendering while the path is being typed.

To check when this is picked up:

- Whether Backspace and ordinary typing are just as slow, or only Delete.
- Whether it depends on folder size: a large listing or a network folder open behind the
  address bar.
- A React profile of one key press, to find what re-renders.

### Stop another folder flashing when opening a network folder — 2026-12-06 (W49)

Bug. In the **Load cells** browser on a network drive, double-clicking a folder sometimes
briefly shows the contents of a different folder before the right one appears. The cause
is not known.

A likely candidate, not confirmed: two folder listings are in flight at once (for example
the first click of the double-click, or an earlier slow listing), and an older response
arrives and is drawn after the newer request was made. A fix would draw a listing only if
it still belongs to the latest requested path, and show a loading state, not the old
folder, until it arrives.

To check when this is picked up:

- Which folder flashes: the parent, a sibling, or a previously visited one.
- Whether it happens only on slow network folders or on local ones too.
- Whether a single click (select) followed by Enter shows the same flash.

### Cell database shows only 2 Cells after a large import — 2026-12-06 (W49)

Bug. The user imported 82 BioLogic `.mpr` files and removed some conflicting files by
hand in the import dialog. The import finished, but back in the Cell database only 2
Cells were listed and all the others, existing ones included, seemed to be gone. After
moving to another page and back, every Cell was listed again. No data was lost.

What the code shows so far (not yet reproduced):

- **Backend probably not at fault:** `GET /api/cells` (`list_cells` in
  `backend/app/routers/library.py`) filters only on the Cell table (not archived,
  optional search, tag or folder) and orders by name. Source summaries are added per Cell
  with an empty default, so this query cannot drop a Cell for missing summaries or cache
  state.
- **Likely frontend view state.** When the import dialog hands off, `InboxPage` queues the
  new Cell IDs for highlighting. `useImportedCellHighlight` then calls `setCellPage(...)`
  to jump to the page that holds the first new Cell, and `LibraryPage` clamps the page
  (`safeCellPage`). Leaving the page and coming back resets `cellPage` to 1. That fits the
  symptom if the jump, or a clamp made while the list was still being refetched, left the
  table on a nearly empty last page. A page jump would also explain why everything
  "reappeared" without any backend change.
- **Other candidate:** the table drew a stale or partial `["cells", searchQuery]`
  result and nothing refetched it. The list refetches every 2 s only while some Cell is
  still parsing.

To check when this is picked up:

- Whether the 2 Cells shown were new ones (highlighted) and whether the pager showed a
  page other than 1.
- Which build it happened on (Alpha or the Spec 128.2 Import Test build), and the page
  size and sort in use.
- Reproduce with a library larger than one page: import a batch, remove some conflicting
  files from it, finish, and watch `cellPage` and the `/api/cells` responses during the
  hand-off.
- If it is the reveal jump: never land on a page that does not contain the revealed Cell,
  and recompute the target only after the refreshed list has arrived.

### Remove all duplicate or conflicting files in one click — 2026-12-06 (W49)

When an import contains duplicate files, the user has to scroll through the file list,
find each one and remove it by hand. Proposed: one button that removes all of them at
once, next to the warning that reports them.

What exists today (`frontend/src/pages/InboxPage.tsx`): a **Remove all already
imported** button removes files that are exact duplicates of sources already in the
library (red "duplicate" badge, orange "N already imported" banner). Nothing removes the
other kinds in one step:

- **Duplicates inside the same batch:** the same file selected twice, for example
  through two paths or a copied folder.
- **Cell name conflicts:** the red "Rename the conflicting Cell names before importing"
  banner lists the files, but the user must find and fix each row.

Acceptance details to clarify later:

- Which case the user hit in the 82-file `.mpr` import: in-batch duplicates, name
  conflicts or both.
- For in-batch duplicates, which copy to keep (first selected, or a preferred path) and
  showing that choice before removing.
- For name conflicts, whether "remove all" is right or a bulk "rename automatically"
  (for example by appending the folder name) is better.
- Clicking a file name in a warning should scroll to and select its row, so single
  fixes don't need scrolling either.
- One undo for the whole bulk removal.

### Check how OneDrive and SharePoint on-demand files are handled — 2026-12-06 (W49)

Researchers often keep cycling data in OneDrive or in SharePoint libraries synced through
OneDrive. With Files On-Demand, a file can be a cloud-only placeholder: it lists with its
full size, but its contents download only when something reads it. Nothing in the
backend checks for this today (no handling of the `RECALL_ON_DATA_ACCESS`,
`RECALL_ON_OPEN` or `OFFLINE` file attributes was found).

Check what each part of the app does with placeholders:

- **Folder browsing and import hints:** whether listing a folder or reading header
  hints triggers downloads.
- **Search-location indexing:** whether the header pass downloads every file in an
  indexed OneDrive folder, which could pull gigabytes and fill the disk.
- **Import:** full hashing and parsing read the whole file. Check how slow this is, how
  failures look when offline, and whether downloaded files stay on the device afterwards.
- **Source monitoring and change detection:** whether OneDrive's sync activity
  (placeholder to downloaded, "Free up space") changes size, modification time or the
  checksum, and whether the app then reports a changed or missing source wrongly.
- **Live folder watching:** whether OneDrive events trigger spurious rescans.

Acceptance details to clarify later:

- Test on a real OneDrive folder with a mix of cloud-only, locally available and "Always
  keep on this device" files, online and offline.
- Whether indexing should skip cloud-only files' headers, or read them only with the
  user's consent, and how the file list labels them.
- Whether import should warn before downloading large cloud-only files, and show
  download progress.
- That a freed-up (dehydrated) source is not reported as changed or deleted.

## User interface and experience

### Richer columns and ordering in the Cell adder — by 2026-11-22 (W47)

When adding Cells to an analysis, show additional columns that help the user choose
the right Cells, including the number of cycles and whether a Cell already belongs to
another analysis. Ordering should support meaningful workflows, especially a “last
used” order, rather than relying only on a fixed or arbitrary ordering.

Acceptance details to clarify later:

- Which “last used” event determines the timestamp: added to an analysis, opened,
  plotted, or otherwise accessed.
- Whether Cells already used in another analysis should be filterable or only visually
  marked.
- Which additional Cell metadata columns are most useful without making the adder too
  dense.

### Improve Cell-loading path navigation — by 2026-11-22 (W47)

Improve the Cell-loading browser so the visible path preserves the end of the path,
truncating the beginning with `...` when space is limited. When the path is edited
manually, move the cursor to the end automatically so the user can continue editing
the most relevant portion. Add a Forward button to complement Back.

Partly done: the browser already has Back (Spec 088) and a "Go to parent folder" (Up)
button. What remains is end-of-path truncation, the cursor at the end, and Forward.

Acceptance details to clarify later:

- Whether the path field should use middle truncation when both the start and end are
  important.
- How Back and Forward history behaves after manually editing the path or using Up.

### Configurable folder-browser columns and sorting — by 2026-11-22 (W47)

Allow folder listings to be ordered by useful properties such as name and number of
files, with additional relevant sort options. Consider a column editor so users can
choose which folder metadata is visible and sort directly from column headers.

Acceptance details to clarify later:

- Which columns and sort fields are available, such as name, file count, modified date,
  size, and type.
- Whether sorting is ascending/descending with a third state for the default order.
- Whether column visibility and sort preferences persist across sessions.

### Percentage-based plot reference lines — by 2026-11-22 (W47)

Let plot reference lines take percentage-based values, so users can mark targets such as
a percentage of nominal capacity or a relative limit.

Partly done: vertical and horizontal reference lines with labels already exist
(`plotReferenceLines.ts`, `PlotReferenceLine` in `api.ts`). No percentage-based value was
found; check before starting.

Acceptance details to clarify later:

- Whether percentages are relative to the plotted axis range, nominal capacity, a
  selected reference cycle, or another explicit baseline.
- How a percentage line updates when its baseline changes.

### Correct plot hover coordinates and pointer alignment — by 2026-11-22 (W47)

Fix the plot hover infobox so its displayed values match the actual data coordinates.
Also correct pointer drift between the cursor position and the corresponding plotted
coordinate, including across resizing, scrolling, zooming, and high-DPI display
scenarios where applicable.

### Highlight curve points on hover — by 2026-11-22 (W47)

When the mouse cursor passes over a curve, visibly highlight the nearest underlying
data point so the relationship between the cursor, the curve, and the hover infobox
is clear. The highlight should work consistently when multiple curves are close
together and should remain compatible with the corrected coordinate tracking above.

### Select plot data points and inspect raw data — by 2026-11-22 (W47)

Allow users to select data points interactively, for example with Ctrl-click or a
modifier-assisted drag. Support selecting a rectangular region and potentially other
selection shapes, then show a popup containing the selected points' raw data with a
button to copy it to the clipboard.

Acceptance details to clarify later:

- Whether selection should support rectangle, lasso, polygon, or other shapes.
- Whether selected points are highlighted across all curves or only the active curve.
- Which raw-data fields and formatting are included in the popup and clipboard output.
- Whether selection remains available after zooming, filtering, or switching plots.

### Prevent false plot changes after PNG download — by 2026-11-22 (W47)

Fix the plot-page state tracking so downloading a PNG does not appear to modify the
plot. After an export-only action, the page should remain clean and the Update button
should stay disabled unless the user actually changed the plot configuration.

### Repair non-consecutive specific-cycle plots — by 2026-11-22 (W47)

Investigate and fix the plot view when non-consecutive specific cycles are selected.
The current view can show incomplete data, including missing current curves and a
missing or incomplete FC (full-charge) portion of the cycle. Specific-cycle selection
should preserve all applicable phases and plotted signals for each requested cycle.

Acceptance details to clarify later:

- Whether the issue affects only Time / capacity plots or other plot families as well.
- Whether missing phases are filtered during data preparation, cycle selection, or
  frontend rendering.
- How mixed or incomplete cycles should be represented when a requested phase is not
  present in the source data.

### Click a plot element to edit its settings — 2026-12-05 (W49)

Let the user click a graphical element of a plot (title, axis or axis title, tick
labels, legend, a series, annotations or reference lines) to select it. The selected
element gets a rectangle drawn around it, and the settings panel on the right opens at
the controls for that element, so styling becomes "click what you want to change"
instead of searching through the settings.

Acceptance details to clarify later:

- Which elements are selectable in the first version, and how a click on a series is
  told apart from existing hover, zoom, pan and legend show/hide interactions.
- How the selection rectangle is drawn (overlay on the Plotly figure, bounding boxes
  from the rendered SVG/WebGL layers) and that it is never exported in PNG/SVG or
  portable reports.
- How selection is cleared (Escape, clicking empty space, closing the panel) and how it
  behaves with keyboard navigation and accessibility.
- Which settings section each element maps to, and what happens when the panel is
  collapsed or another section has unsaved edits.
- Whether hovering shows a lighter outline to hint that an element is clickable.

### Streamline the plot toolbar and navigation — 2026-12-05 (W49)

Rework the Plotly mode bar and mouse navigation on CellXplorer plots:

1. **Shift + drag pans** the plot, without switching the toolbar mode.
2. **Mouse wheel zooms** in and out, centered on the mouse pointer.
3. **Remove lasso and box select.** They do nothing useful in CellXplorer today.
4. **Remove the built-in PNG download.** The app's own image export offers far more
   control.
5. **Replace Home and Autoscale with two clear actions:** one that returns to the
   user's manually set axis ranges (when any exist), and one that autoscales to the
   data without changing or discarding those manual ranges.
6. **Alt + drag pans along one direction only** (left/right or up/down), locked to the
   axis of the initial drag.

Acceptance details to clarify later:

- Whether item 6 means axis-locked panning (as written here) or something else, such
  as arrow-key panning.
- How wheel zoom interacts with page scrolling over plots in scrolling panels (for
  example only when the plot is focused, or with a modifier), and with dual y-axes.
- How the new reset actions relate to saved plot ranges, user-zoom memory (Spec 123
  zoom scope) and the zoom-arm latch.
- Icons, tooltips and placement for the two reset actions, following the visual style
  guide.
- Whether the same toolbar applies to every plot surface (analysis plots, Cell
  previews, import previews, portable reports) or only some of them.
- That removing select tools does not break the planned point selection and raw-data
  inspection idea above.

### Rewrite overlong and technical tooltips — 2026-12-05 (W49)

Some help tooltips read like implementation notes rather than user guidance. The
search-location indexing tooltip, for example, is a long paragraph about discovery
candidates, recursive subscriptions, reconciliation and connected monitoring, and it
covers much of the card it explains. Review tooltips across the app and rewrite them to
a sentence or two of plain user-facing language, moving any detail that is still needed
into an expandable section or documentation.

Acceptance details to clarify later:

- A tooltip length and wording rule to add to the visual style guide.
- Which tooltips to audit first (indexing/search settings, import, analysis controls).
- Where removed technical detail should live, if anywhere.
- Tooltip width and placement so tooltips do not cover the content they describe.

### Replace the flood of "source offline" badges in the analysis header — 2026-12-07 (W50)

When the sources of an analysis cannot be found, the analysis header shows one orange
"SOURCE OFFLINE: <Cell name>" badge per offline source file. An analysis of six Cells
from an unavailable location showed six badges wrapping across the full width above the
family tabs, and a Cell with several sources gets one badge per source. Each badge's
tooltip ("Source file not found at its last known location. Rendering from cache;
re-import or update from source to relink.") is wide enough to cover the analysis title.

The user can't do anything about it. The badges are not clickable, the tooltip names no
place to act, and no relink action exists anywhere in the app: the only hint is
"re-import or update from source", which is not a path the user can follow from here.
The plots still draw correctly from the cache, so the warning is pure noise, repeated in
every analysis that uses those Cells.

Found in the analysis editor's `BadgeBar` (`AnalysisEditor.tsx`), fed by the
`source_offline` badges from `analysis_engine.py`.

**The warning is often false.** In the reported case the network drive holding the files
was connected. Cause, found in the code on 2026-12-07 (not yet checked against the
affected library):

1. A full analysis calculation checks `Path(f.path).exists()` for each source
   (`analysis_engine.py`, the source-status loop after stitching). When the drive is
   briefly unreachable, for example just after Windows starts or wakes and before a mapped
   drive reconnects, it saves `location_status = "offline"` on the `SourceFile`.
2. When the same check later finds the file, it adds no badge for that calculation but
   never sets the stored status back to `"online"`.
3. Cached analysis responses rebuild their badges from the stored status
   (`availability_badges`), so every later view shows the stale "offline" badge again.
4. Nothing rechecks the file: the background source monitor (`source_monitor.py`) uses
   `include_complete=False` and only tracked tails, and the frontend never sends
   `include_complete` to the Cell Database source checks. Cells marked complete, which is
   typical once a test has ended, are therefore never rechecked.

Proposed fix, backend only, to do before or with the header redesign:

- When the calculation's existence check finds the file, clear a stored `"offline"` back
  to `"online"`, without touching `"changed"`.
- Let source checks include complete Cells whose sources are marked offline, so a
  manual or background check can clear the mark.
- Add focused tests: a source marked offline while unreachable returns to online and
  loses its badge on the next cached view once the path exists again.

Acceptance details to clarify later:

- One summary badge or notice per analysis ("6 Cells use sources that can't be found;
  plots use cached data"), with the affected Cells listed on demand, instead of one badge
  per source.
- Whether the sample list should mark each affected Cell instead of, or as well as, the
  header.
- A real action, or none: a way to point CellXplorer to the new location of the files
  (relink), or at least a link to the Cell's sources; if nothing can be done, say plainly
  that the plots are still correct and the warning can be ignored.
- Whether the notice can be dismissed per analysis, and when it comes back.
- Badge text in plain words instead of the raw `source offline` kind, and tooltips that
  do not cover the title, following the visual style guide.
- The same review for the other header badges (`source changed`, `cache missing`,
  `cell archived`), which share the same per-Cell repetition.

## Performance and reliability

### Verify foreground responsiveness with three indexed NAS locations — by 2026-11-22 (W47)

Repeat the reported workflow on the affected host with Alpha.27 or later and
the original three tracked locations, including the NAS. Check that library setup,
analysis interaction, and import-folder browsing remain responsive while indexing
is queued or running. Spec 100's automated checks do not replace this acceptance.

Record foreground response times and indexing progress through startup, setup
acknowledgement, active use, and idle resumption. Verify pause/cancellation and
network disconnect/recovery without resetting header deadlines or modifying the
user's scientific data. If stalls persist, capture diagnostics before selecting
another fix.

### Prevent unnecessary cross-plot cache invalidation — by 2026-11-22 (W47)

Investigate whether changing a Time / capacity plot configuration—such as hiding
protocol-segment portions and selecting one or two specific cycles—incorrectly
invalidates caches for other plots. In the observed workflow, returning to the Cycles
view caused the figure to reload and previously generated plots to regenerate.

The root cause is not yet confirmed; determine whether the issue comes from cache-key
construction, shared query state, plot persistence, or an overly broad invalidation
policy. Configuration changes should invalidate only the affected results, while
unrelated plot families retain reusable cached data.

### Profile the folder walk during the daily index check on network locations — 2026-12-06 (W49)

The scheduled refresh of a search location, a manual **Rescan** and the recovery scan after
**Reconnecting** all run a full scan: first a discovery walk that lists every folder and stats every
file, then a header pass for new, changed or still-failing files. Unchanged files keep their
catalog entries and are not reopened. Spec 127 speeds up the header pass, but on a mostly unchanged
location the check's time is dominated by the discovery walk over SMB (about 7,400 entries on the
reported share), which nobody has measured. Profile it and speed it up if it is the bottleneck.

Acceptance details to clarify later:

- How long the discovery walk takes on a representative network location, split into directory
  listing, per-file `stat`, catalog comparison and publication.
- Whether `os.scandir()` `DirEntry` attributes can replace separate `stat` calls on SMB, and whether
  unchanged folders can be skipped (for example by folder modification time, where the share
  reports it reliably).
- Whether files that keep failing their header read should back off instead of being re-read on
  every check (see the "Reconnecting" idea in the import section).
- How a faster walk interacts with live monitoring and reconciliation, so no change is missed.

### Take the file check's size and date from the open file instead of a separate network lookup — 2026-12-08 (W50)

Found while measuring Spec 130 on the owner's share. The import file check copies and hashes each
network file (`cache.copy_source_to_staging`) and brackets the read with a path `stat` before and
after, so it can tell a file that changed during the check. On the share a path `stat` costs
100–178 ms at a 31–35 ms round trip, while an `os.fstat` of the handle the copy already opened costs
about 66 ms. Taking the first size and modification time from the open handle would save about
0.1 s per file on that link, and more over the VPN, without changing the whole-file hash. The
owner chose to keep it out of Spec 130 (2026-12-08) because it touches the identity bracket.

Acceptance details to clarify later:

- Whether an `fstat` of the open handle reports the same size and modification time as the path
  `stat` on SMB, local disks and OneDrive placeholders, so the before/after comparison keeps
  catching a file that changes during the check.
- Whether the closing `stat` can also move to the handle, or must stay a path `stat` to see a
  replaced file.
- The saving measured with `scripts/benchmark_network_reads.py --modes file-costs,inspection` on the
  fast link and the VPN.

## Packaging, deployment, and maintenance

### Isolate updater process shutdown by release channel — by 2026-11-22 (W47)

Fix the updater so it terminates only the frontend and backend processes belonging to
the release it is updating. Launching the Alpha updater, for example, must not kill
the Beta or Stable frontend/backend processes running alongside it. Process identity
and shutdown signaling should remain isolated across all installed channels.

Acceptance details to clarify later:

- How channel ownership is identified reliably for frontend and backend processes.
- Whether separate ports, process arguments, PID records, or named IPC are used for
  ownership and shutdown.
- How stale processes and interrupted updates are handled without touching another
  release channel.

### Make automatic updates non-interactive — by 2026-11-22 (W47)

When an automatic update is triggered, avoid launching the full interactive installer.
The updater should download and apply the software update directly, show a clear
progress indicator, and complete without requiring user interaction. User data should
be retained by default throughout the update; an explicit data migration or reset
should only occur when genuinely necessary and clearly communicated.

Acceptance details to clarify later:

- Whether the update runs in the background or temporarily blocks app interaction.
- How restart timing and unsaved work are handled.
- What progress, failure, retry, and rollback states are shown.
- How data-preservation guarantees are verified across Stable, Beta, and Alpha.

## Open questions and cross-cutting ideas

_No ideas recorded yet._

## Promotion notes

When an idea is ready for implementation, record or link its numbered spec here and
move the idea out of the exploratory section. Keep this file focused on future ideas,
not completed work or a chronological activity log.

Removed 2026-12-06 because they are implemented:

- Speed up header indexing on network locations: Specs 127 and 127.1.
- Profile slow Cell registration on large imports: Specs 128, 128.1 and 128.2.
- Show only a selected plot series: "show only" in every plot family; Plotly's legend
  double-click is turned off.
- Rename saved plots: renaming in the analysis editor's saved plots.
- Configurable reference cycle for capacity retention (SoH): the **Reference cycle**
  setting, with the reference cycle marked on the plot.
- Notify when selected Cells have data outside the visible cycle-aligned window:
  `OutOfWindowCellsNotice.tsx` (Spec 123), with a jump to the earlier cycles.

Promoted to [Spec 129](specs/129-backlog-import-and-library-fixes.md) on 2026-12-06 (ranks
1–10): lock the import footer (disable Import and Back), Cell database shows only 2 Cells,
create an analysis from the Cell database, unreachable remembered path, remove duplicates in
one click, "Some files need attention", Load cells first click, NAS responsiveness check,
OneDrive on-demand files, and naming the conflict (portable-copy step 1). Their entries stay
here until Spec 129 is merged.
