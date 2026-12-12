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
| 2026-12-12 (W50) | Investigate missing readiness signals in pattern search | Performance and reliability |
| 2026-12-08 (W50) | Keep process start-up out of the other worker deadlines | Performance and reliability |
| 2026-12-08 (W50) | Fix the Cycles worker crash on Cells without mass or capacity rows | Analysis and scientific capabilities |
| 2026-12-08 (W50) | Stop portable-report import downloading online-only sources | Import, parsing, and data management |
| 2026-12-08 (W50) | Take the file check's size and date from the open file instead of a separate network lookup | Performance and reliability |
| 2026-12-07 (W50) | Replace the flood of "source offline" badges in the analysis header | User interface and experience |
| 2026-12-06 (W49) | Tell damaged files apart from unreadable ones in "Files not fully indexed" | Import, parsing, and data management |
| 2026-12-06 (W49) | Ask before continued-Cell folder tracking downloads online-only files | Import, parsing, and data management |
| 2026-12-06 (W49) | Read the headers of online-only files on request | Import, parsing, and data management |
| 2026-12-06 (W49) | Show BioLogic charge-CV current reconstructed from ΔQ/Δt, checked against EC-Lab | Analysis and scientific capabilities |
| 2026-12-06 (W49) | Fix slow character deletion in the Load cells address bar | Import, parsing, and data management |
| 2026-12-06 (W49) | Profile the folder walk during the daily index check on network locations | Performance and reliability |
| 2026-12-05 (W49) | Lock the import footer while Cells are being registered | Import, parsing, and data management |
| 2026-12-05 (W49) | Investigate repeated "Reconnecting" after indexing finishes | Import, parsing, and data management |
| 2026-12-05 (W49) | Recognize an original source that supersedes a portable-report copy | Import, parsing, and data management |
| 2026-12-05 (W49) | Click a plot element to edit its settings | User interface and experience |
| 2026-12-05 (W49) | Streamline the plot toolbar and navigation | User interface and experience |
| 2026-12-05 (W49) | Rewrite overlong and technical tooltips | User interface and experience |
| 2026-12-04 (W49) | Show time remaining and priority on search-location indexing progress | Import, parsing, and data management |
| 2026-11-22 (W47) | Graceful abort when a network drive disconnects during scanning or reading | Import, parsing, and data management |
| 2026-11-22 (W47) | Investigate and speed up network-folder navigation compared to Windows File Explorer | Import, parsing, and data management |
| by 2026-11-22 (W47) | Staged cell additions in analysis | Product and workflow |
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
| 1 | Replace the flood of "source offline" badges in the analysis header | 3 | 2 | 1 | 2.00 |
| 2 | Fix slow character deletion in the Load cells address bar | 2 | 1 | 1 | 2.00 |
| 3 | Prevent false plot changes after PNG download | 2 | 1 | 1 | 2.00 |
| 4 | Improve Cell-loading path navigation | 2 | 1 | 1 | 2.00 |
| 5 | Tell damaged files apart from unreadable ones in "Files not fully indexed" | 2 | 1 | 1 | 2.00 |
| 6 | Ask before continued-Cell folder tracking downloads online-only files | 2 | 1 | 1 | 2.00 |
| 7 | Repair non-consecutive specific-cycle plots | 5 | 3 | 3 | 1.67 |
| 8 | Bulk data exporter | 3 | 3 | 1 | 1.50 |
| 9 | Evaluate charge-side capacity retention | 3 | 2 | 2 | 1.50 |
| 10 | Show BioLogic charge-CV current reconstructed from ΔQ/Δt, checked against EC-Lab | 5 | 4 | 3 | 1.43 |
| 11 | Show time remaining and priority on search-location indexing progress | 2 | 2 | 1 | 1.33 |
| 12 | Rewrite overlong and technical tooltips | 2 | 2 | 1 | 1.33 |
| 13 | Staged cell additions in analysis | 2 | 2 | 1 | 1.33 |
| 14 | Percentage-based plot reference lines | 2 | 2 | 1 | 1.33 |
| 15 | Read the headers of online-only files on request | 2 | 2 | 1 | 1.33 |
| 16 | Investigate and speed up network-folder navigation compared to Windows File Explorer | 3 | 3 | 2 | 1.20 |
| 17 | Richer columns and ordering in the Cell adder | 3 | 3 | 2 | 1.20 |
| 18 | Correct plot hover coordinates and pointer alignment | 3 | 3 | 2 | 1.20 |
| 19 | Improve the Add Cells to analysis picker | 3 | 3 | 2 | 1.20 |
| 20 | Graceful abort when a network drive disconnects during scanning or reading | 4 | 4 | 3 | 1.14 |
| 21 | Automatically detect and tag DCIR and FC protocol segments | 5 | 5 | 4 | 1.11 |
| 22 | Analysis landing page with categorized plot overview | 3 | 4 | 2 | 1.00 |
| 23 | Select plot data points and inspect raw data | 3 | 4 | 2 | 1.00 |
| 24 | Report bugs and improvements with screenshots | 3 | 4 | 2 | 1.00 |
| 25 | Investigate repeated "Reconnecting" after indexing finishes | 3 | 3 | 3 | 1.00 |
| 26 | Streamline the plot toolbar and navigation | 3 | 3 | 3 | 1.00 |
| 27 | Prevent unnecessary cross-plot cache invalidation | 3 | 3 | 3 | 1.00 |
| 28 | Lock the import footer: Cancel import that interrupts registration | 3 | 3 | 3 | 1.00 |
| 29 | Configurable folder-browser columns and sorting | 2 | 3 | 1 | 1.00 |
| 30 | Highlight curve points on hover | 2 | 2 | 2 | 1.00 |
| 31 | Profile the folder walk during the daily index check on network locations | 2 | 2 | 2 | 1.00 |
| 32 | Investigate missing readiness signals in pattern search | 2 | 2 | 2 | 1.00 |
| 33 | Take the file check's size and date from the open file instead of a separate network lookup | 2 | 1 | 3 | 1.00 |
| 34 | Isolate updater process shutdown by release channel | 3 | 3 | 4 | 0.86 |
| 35 | Click a plot element to edit its settings | 3 | 5 | 3 | 0.75 |
| 36 | Recognize an original source that supersedes a portable-report copy: steps 2–3, detect and relink | 3 | 5 | 4 | 0.67 |
| 37 | Make automatic updates non-interactive | 3 | 4 | 5 | 0.67 |

Notes on the ranking:

- Rescored 2026-12-06 (W49) after Spec 129: its completed ideas left the ranking, and the
  ideas it found were added.
- Items 2 and 4 both touch the **Load cells** dialog; doing them as one branch lowers the
  effort of each.
- Item 25 may have changed after Specs 127 and 128; recheck before planning it.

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

### Fix the Cycles worker crash on Cells without mass or capacity rows — 2026-12-08 (W50)

Found in the Spec 131 review (round 8), already on main. `cell_active_mass_mg` / `cell_nominal_capacity_mah`
(`backend/app/services/analysis_engine.py`, about lines 1857-1887) fall back to `cell.tests` when a Cell has no
mass or capacity CellMetadata rows. In the shared family worker (`analysis_family_workers.py`, Cycles analyses with
at least `PROMOTED_MIN_CELLS` Cells and a ready pool) Cells are `WorkerCell` copies without `tests`, so the worker
raises `AttributeError: 'WorkerCell' object has no attribute 'tests'`. Seen with synthetic Cells.

To do: check whether real imports (Neware, BioLogic, Maccor, Excel) can produce such Cells; make the worker path
match the serial path (carry the fallback data in `WorkerCell`, or resolve mass and capacity in the owner); add a
serial-versus-worker parity test for a Cell without those rows.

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

**Promoted to [Spec 131](specs/131-cv-current-and-backlog-fixes.md), Part A, on 2026-12-08** (implemented on its branch, awaiting review).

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

### Stop portable-report import downloading online-only sources — 2026-12-08 (W50)

Found in the Spec 131 review (round 9), already on main. Portable report import
(`backend/app/services/portable_analysis.py`, about line 2625) hashes every already-registered source in full,
which downloads OneDrive online-only placeholders without asking; about lines 2813-2826 also rebuild the cache of
every BioLogic source without a current-reader cache (every one, after Spec 131's reader bump).

Possible improvement, after Spec 131 is merged: apply Spec 131's rules (Part E and decisions 29-30, 62): never read
an online-only file unless the user agreed or **Download without asking** is on; match existing sources from stored
hash and stat where that is safe; use the registered science-equivalent cache instead of rebuilding; tell the user
which sources were not checked. Test with the cloud-file seam only.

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

1. **Name the conflict.** Done in Spec 129 (part J): the error names the staged file and
   the existing Cell it collides with.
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

Spec 129 (part A) disabled **Import** and **Back** while registration runs and turned
**Cancel** into **Close**, which says that registration keeps running. What remains:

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

**Promoted to [Spec 131](specs/131-cv-current-and-backlog-fixes.md), Part C, on 2026-12-08** (implemented on its branch, awaiting review).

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


### Tell damaged files apart from unreadable ones in "Files not fully indexed" — 2026-12-06 (W49)

**Promoted to [Spec 131](specs/131-cv-current-and-backlog-fixes.md), Part D, on 2026-12-08** (implemented on its branch, awaiting review).

Found while building Spec 129 (part F). The list groups a file under **Could not be read**
when its header read failed. A damaged or truncated file (for example a broken `.xlsx`)
lands there too, next to files that failed only because a network share was briefly
unavailable. **Retry** helps the second kind and never the first, so the list currently
explains both in one sentence.

Possible improvement: record why the header read failed (I/O error or timeout versus a
format error) and show damaged files under their own reason without **Retry**.

Acceptance details to clarify later:

- Where the failure kind is stored in the search catalog, and whether a catalog schema
  change is needed.
- Whether a damaged file should still count toward "Some files need attention".

### Ask before continued-Cell folder tracking downloads online-only files — 2026-12-06 (W49)

**Promoted to [Spec 131](specs/131-cv-current-and-backlog-fixes.md), Part E, on 2026-12-08** (implemented on its branch, awaiting review).

Found while checking OneDrive in Spec 129 (part I). Folder tracking (Spec 047.4) only stats
the files already in a tracked folder, so freeing up space or downloading them causes no
work. A new matching file, however, is inspected and hashed before it is appended, which
downloads it when it is an online-only placeholder. The user asked for new files to be
appended, so this is expected, but a tracked OneDrive folder that receives large files
downloads each of them without a prompt.

Possible improvement: when a new candidate is online only, show it as waiting in the Cell's
tracking panel with its size and an **Append** action, or add a per-watch setting to allow
downloads.

The AI connection has the same gap (found in the Spec 129 review): `check_files` and
`import_cells` (Spec 126.17) inspect the paths they are given, so an AI client that checks
online-only search results downloads each of them. The approval for `import_cells` names the
files but not the download. A shared server-side guard, where inspection refuses an online-only
path unless the request allows the download, would cover both paths.

### Read the headers of online-only files on request — 2026-12-06 (W49)

Since Spec 129 (part I), search indexing never reads an online-only file's header, so such
files have no supplier, technique or protocol metadata and are missing from metadata
filters until they are downloaded. **Files not fully indexed** lists them under **Online
only**.

Possible improvement: an action on that list that downloads the selected online-only files
(after confirming the total size) and indexes their headers, optionally freeing up the space
again afterwards.

Acceptance details to clarify later:

- Whether freeing up space afterwards is safe to automate through the Windows Cloud Files
  API, and how the action behaves offline.

## User interface and experience

### Small interface defects found in the Spec 129 review — 2026-12-07 (W49)

**Promoted to [Spec 131](specs/131-cv-current-and-backlog-fixes.md), Part F, on 2026-12-08** (implemented on its branch, awaiting review).

The Spec 129 review rounds noted these outside that spec's scope. Each predates the branch.

- Opening an analysis logs a React "update while rendering" warning.
- Removing an import review card with its X drops keyboard focus to the page (since
  Spec 035.5).
- The file checkboxes in step 2 of the import have no accessible name.
- The blue of the similar-file notice and the step-2 information alerts is close to the
  light blue that marks online-only files.
- On a cold first open of **Load cells**, the Quick access panel is an empty box for about
  a second.

Possible improvement: fix them together as one small polish change.

### Richer columns and ordering in the Cell adder — by 2026-11-22 (W47)

**Promoted to [Spec 133](specs/133-plot-navigation-and-cell-adder-columns.md), Part A, on 2026-12-10** (implemented in 0.29.0-alpha.80, merged to main 2026-12-11).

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

**Promoted to [Spec 131](specs/131-cv-current-and-backlog-fixes.md), Part C, on 2026-12-08** (implemented on its branch, awaiting review).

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

**Promoted to [Spec 133](specs/133-plot-navigation-and-cell-adder-columns.md), Part D (as double-click), on 2026-12-10** (implemented in 0.29.0-alpha.80, merged to main 2026-12-11).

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

**Promoted to [Spec 133](specs/133-plot-navigation-and-cell-adder-columns.md), Parts B and C, on 2026-12-10** (implemented in 0.29.0-alpha.80, merged to main 2026-12-11).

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

**Promoted to [Spec 131](specs/131-cv-current-and-backlog-fixes.md), Part B, on 2026-12-08** (implemented on its branch, awaiting review).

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

### Investigate missing readiness signals in pattern search — 2026-12-12 (W50)

**Open application issue, separate from Spec 134.4.** A pattern search can report that its
worker failed to start instead of reporting that matching took too long. The real Windows
child test reproduced the startup message on
[`52b9fc3a`](https://github.com/mattiafelice-palermo/cellxplorer/actions/runs/48967854800),
in three runs of `e728687f`
([first](https://github.com/mattiafelice-palermo/cellxplorer/actions/runs/48969360666),
[second](https://github.com/mattiafelice-palermo/cellxplorer/actions/runs/48969383050),
[third](https://github.com/mattiafelice-palermo/cellxplorer/actions/runs/48969833315))
and in two runs of `690ad664`
([first](https://github.com/mattiafelice-palermo/cellxplorer/actions/runs/48971828201),
[second](https://github.com/mattiafelice-palermo/cellxplorer/actions/runs/48972447554)).
Other runs passed unchanged. The parent did not receive the ready signal within 30 seconds.
The logs do not establish where the delay occurred.

In `backend/app/services/import_search_filters.py`, `_regex_job` calls
`output.put(_REGEX_READY)` immediately before `_query`. Python's multiprocessing queue
can return from `put` before its sender thread writes the message. Investigate whether a
long match can delay that write. Record child entry, readiness publication, parent receipt
and query start separately, without logging search text or file paths.

Retain the separate 30-second startup allowance and three-second pattern limit. Verify
that a genuinely stalled startup keeps its own message, a slow pattern is terminated at
its deadline, a healthy search returns its matches and every exit releases the search
slot. Reproduce with `tests.test_import_search_filters.FilterTests.test_runaway_pattern_is_killed_in_a_real_child`
under concurrent load. Keep the real process assertions.

### Keep process start-up out of the other worker deadlines — 2026-12-08 (W50)

Found while landing Spec 131. The regex filter's three-second limit now starts from the child's ready signal
(`import_search_filters.filtered_search`, fixed 2026-12-11). Full preflight runs on a loaded machine also showed
header-reader and Time/Capacity pool start-up timeouts (`import_search_headers`, `test_time_capacity_workers`,
`test_scientific_preparation`). Check whether those deadlines also include Windows process start-up, and if so
start them from a ready signal with a separate start-up allowance, as the regex worker does.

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
100–178 ms at a 30–36 ms round trip, while an `os.fstat` of the handle the copy already opened costs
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
OneDrive on-demand files, and naming the conflict (portable-copy step 1). Implemented there
and removed from this file: create an analysis from the Cell database, Cell database shows
only 2 Cells, unreachable remembered path, remove duplicates in one click, "Some files need
attention", Load cells first click, and OneDrive on-demand files. The import-footer and
portable-copy entries stay for their remaining parts (**Cancel import**; detect and relink).

The NAS responsiveness check ("Verify foreground responsiveness with three indexed NAS
locations") was dropped as outdated by owner decision on 2026-12-06: Specs 100, 127 and 127.1
already changed how indexing and header reading share the machine. In its place, Spec 129
part H fixed "Stop another folder flashing when opening a network folder" (the old folder's
listing was drawn while the next one loaded), so both entries are removed from this file.

Promoted to [Spec 131](specs/131-cv-current-and-backlog-fixes.md) on 2026-12-08 (owner's choice): charge-CV current from ΔQ/Δt (Part A),
the "source offline" badges (Part B), the Load cells address bar together with Cell-loading path
navigation (Part C), damaged versus unreadable files (Part D), folder tracking and online-only
files (Part E), and the small Spec 129 review defects (Part F). They stay here, marked, until the
branch is merged; EC-Lab parity for Part A is pending an owner export.
