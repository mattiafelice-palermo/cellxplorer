# 129 — Import and library fixes from the backlog top ten

**Status:** Implemented (A–J), merged to `main` on 2026-12-08 as 0.29.0-alpha.71. Part H was replaced by owner decision on 2026-12-06.
**Review document:** [129 review](reviews/129-backlog-import-and-library-fixes-review.md)
**Children:** [129.1 — Load cells follow-ups from the installed test build](129.1-load-cells-test-build-follow-ups.md);
[129.2 — Load cells and Cell Database follow-ups from the second test build](129.2-load-cells-second-test-build-follow-ups.md)
**Branch:** `feature/backlog-import-library-fixes`, from `main` after the `0.29.0-alpha.69` release
commit.
**Source:** the owner picked the ten highest-scoring ideas in the priority ranking of
[`docs/future-improvements.md`](../future-improvements.md) (2026-12-06). One of the original ten,
"Notify when selected Cells have data outside the visible cycle-aligned window", already exists
(`OutOfWindowCellsNotice.tsx`, Spec 123), so the eleventh idea takes its place.

## Scope

| Part | Backlog idea | Kind |
|---|---|---|
| A | Lock the import footer: disable Import and Back while registering | Fix |
| B | Cell database shows only 2 Cells after a large import | Bug |
| C | Create an analysis from the Cell database | Feature |
| D | Keep local folders and drives visible when the remembered startup path is unreachable | Fix |
| E | Remove all duplicate or conflicting files in one click | Feature |
| F | Make "Some files need attention" actionable | Feature |
| G | "Load cells" failing to open the import dialog on the first click | Bug |
| H | Stop another folder flashing when opening a network folder (replaces the NAS responsiveness check) | Bug |
| I | Check how OneDrive and SharePoint on-demand files are handled | Check, then fix |
| J | Name which staged file conflicts with which existing Cell | Fix |

Read each idea's full entry in the backlog first. This spec records the decisions; where it is
silent, follow the backlog entry, the visual style guide and existing patterns.

Out of scope: the import footer's **Cancel import** that interrupts registration, the portable-copy
relink (backlog steps 2–3), and automatic renaming of conflicting Cells.

## Decisions

### A. Import footer while registering

- From the moment **Import** is pressed until registration has committed or failed:
  - **Import** is disabled and shows a busy state;
  - **Back** is disabled.
- Find out what **Cancel** and the dialog's close button do today while registration runs. Make
  their wording truthful, for example a tooltip saying registration continues in the background,
  without changing what they do.
- After a failure that did not commit, the footer returns to its editable state, as today.

### B. Only 2 Cells after a large import

- Reproduce it first. Use a library larger than one page and an import that has conflicting files
  removed by hand before confirming.
- Leading hypothesis (backlog entry): the imported-Cell reveal jumps the table to a nearly empty
  page. The jump comes from `useImportedCellHighlight` calling `setCellPage`, the clamp is
  `safeCellPage` in `LibraryPage.tsx`, and leaving the page resets `cellPage`.
- Fix the confirmed cause. Whatever the cause, the table must never show a page that leaves out
  Cells present in the current filter, and must never jump while the refreshed list is still
  arriving.
- Add a regression test at the level where the bug lives (TypeScript policy test or backend
  test).

### C. Create an analysis from the Cell database

- Add a **New analysis** action to the Cell database's selection actions, enabled when at least
  one Cell is selected.
- It opens a small dialog with the name prefilled: the Cell's name for one Cell, otherwise
  "Analysis of N cells". The user can edit the name.
- Confirming creates the analysis with the selected Cells as its samples, through the existing
  analysis-creation path, and opens it in the editor on its default tab.
- Selected replicate-group rows are not included in this version. If the selection contains any,
  say so in the dialog.

### D. Unreachable remembered path in Load cells

- Some of this exists: the folder error state already offers **Open default folder** and
  **Retry**. Check what is still missing against the backlog entry.
- Quick access, drives and known folders must always be listed and usable, independently of the
  remembered path.
- Probing the remembered path must be bounded, about 3 s. If the probe fails or times out, open
  the default local folder and show an inline notice naming the unreachable path, with **Retry**.
- The dialog must be usable at once; nothing in it may wait on the network path.

### E. Remove duplicates in one click

- Treat an exact duplicate inside the same batch like an already-imported file. Keep the first
  copy in staging order and label the other copies "Duplicate of <file>".
- Replace **Remove all already imported** with **Remove duplicates (N)**. It removes
  already-imported files and extra in-batch copies in one action, and its tooltip gives both
  counts.
- In the red Cell-name conflict banner:
  - add **Remove conflicting files (N)**;
  - make each listed file name clickable, scrolling to and selecting its row.
- After either bulk removal, show a notification with **Undo** that restores the removed drafts.

### F. "Some files need attention"

- The badge opens a list of the affected files grouped by reason, each with a plain-language
  explanation. Reasons include: unsupported format (excluded), unreadable, header metadata
  unavailable, and still pending.
- Offer an action per reason where one exists:
  - **Retry** for unreadable files and for files whose metadata is unavailable;
  - "No action needed" for unsupported formats and pending files.
- Only states the user can act on make the badge orange. Excluded unsupported files and pending
  files are shown as quiet information.
- Large counts must stay usable: virtualize or page the list, and show the totals.
- Add a backend query for the files in each state if none exists. Never put file contents in it.

### G. Load cells first click

- Reproduce both suspected causes:
  - after a network disconnect, with an unreachable remembered path;
  - with a cold lazy-loaded import launcher chunk.
- Fix: the first click always opens the dialog at once, with a loading state while its code or
  data arrives. The click must never be lost.
- Part D's bounded probe likely covers the first cause; verify both causes together.

### H. Stop another folder flashing when opening a folder

The owner's report: "when entering folders, sometimes it flashes for a second some other folder,
but then proceed entering the correct one". This part replaces the original H, "Verify foreground
responsiveness with three indexed NAS locations". The owner dropped that check on 2026-12-06 as
outdated: Specs 100, 127 and 127.1 already changed how indexing and header reading share the
machine.

- Reproduce it first, with a slow isolated folder or a simulated listing delay.
- Only the listing of the latest requested folder is ever drawn. While a folder loads, the list
  shows a loading state, never the rows of the previous folder.
- Selection actions (Select shown, Ctrl+A, range selection) act only on the rows that are drawn,
  so they cannot reach the previous folder's files while the next one loads.
- Keep the existing error recovery: a folder that fails to open still leaves the last usable
  listing for the path editor's Esc.
- Add a regression test and before/after evidence.

### I. OneDrive and SharePoint on-demand files

- Investigate first:
  - Whether OneDrive and a synced folder exist on this machine.
  - What browsing, import hints, search indexing, import, source monitoring and live watching do
    with cloud-only placeholders. Placeholders carry the Windows attributes
    `FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS` (0x400000), `FILE_ATTRIBUTE_RECALL_ON_OPEN` (0x40000)
    and `FILE_ATTRIBUTE_OFFLINE` (0x1000), visible through `os.stat().st_file_attributes`.
- **Ask the owner before writing any file into OneDrive or reading a cloud-only file's contents.**
  Writing uploads to their cloud, and reading downloads the file. Use a test folder the owner
  approves.
- Unless the investigation shows a better design, implement:
  - one shared detection helper;
  - search indexing and import-browser hints skip header reads of cloud-only files, so they never
    trigger downloads, and the file list labels them "Online only";
  - import of cloud-only files warns with the total size to download and proceeds only on
    confirmation;
  - source monitoring does not report a source as changed or missing when only OneDrive's
    placeholder state changes (downloaded or freed up), while size, mtime and content are
    unchanged.
- Cover the logic with unit tests that fake the attributes. Record the investigation's findings
  in this spec.
- Owner addition (2026-12-06):
  - Online-only files carry a light-blue cloud icon in Load cells (the file list, the
    folder-import list and the indexed-search status badge), so they are recognisable at a glance.
    Light blue is the owner's choice and overrides the style guide's rule against new hues; the
    icon is always paired with the "Online only" label or tooltip.
  - Settings → File search gets **Download without asking** (off by default), also reachable
    as "Don't ask again" in the confirmation. When on, the Load cells preview and import download
    online-only files without asking. Search indexing and the header hints shown while browsing
    still never download them: they touch every file in a folder, not only the ones the user
    picked.

### J. Name the conflict

- The backend's 409 for an existing Cell name ("A Cell with this name already exists...") must
  name the staged file and the existing Cell.
- The import review must show the conflict on that file's card, with the existing Cell's name,
  not only in the footer. This works together with part E's clickable banner.

## Verification environment

- Never open, copy, migrate or write the owner's real data under `%USERPROFILE%\.cellxplorer*`.
  Run every check with `CELLXPLORER_DATA` set to a disposable folder, and delete it afterwards.
- For browser checks, run the Vite dev server with `VITE_BACKEND_PORT` pointing at an isolated
  backend. Never serve the built frontend on a port other than 8642: it calls the owner's real
  backend on 8642. Right after opening a preview, check that the network requests go to the
  isolated backend.
- Build test libraries from `tests/fixtures/golden_analysis` and synthetic copies, large enough for
  more than one Cell-database page (part B).

## Reviews

Implement all parts, then run an independent review cycle with **Opus 5.5 at extra-high effort**
(`model: "opus"`, `effort: "xhigh"`):

- The reviewer reads the code in depth over `main...feature/backlog-import-library-fixes` and this
  spec.
- It also exercises every part in the in-app browser against the isolated backend, to check that
  it works in practice, not only in tests.
- Findings are reported with severity, file and failure scenario. Check each one against the code,
  fix the confirmed ones and run the review again. Repeat until a round comes back clean.
- Record every round in `docs/specs/reviews/129-backlog-import-and-library-fixes-review.md`.

## Deliverables

1. **Code:** the code and tests for parts A–J.
2. **Before/after page:** one self-contained HTML file with images embedded as data URIs. For
   every visible part, it shows a "before" screenshot taken from `main` at the branch base and an
   "after" screenshot from the branch, with one or two sentences on what changed.
   - Take both with the same disposable library and the same window size.
   - Where a change cannot be photographed (the non-visible parts of I), give a short text
     summary instead.
   - Write it to `C:\Users\matti\Documents\Cellxplorer\tmp\spec-129-before-after\index.html`
     (untracked; never commit it).
3. **Test installer:** a side-by-side test installer built from the branch so the owner can try
   the changes before merging. Use a separate app identity and data folder, like the earlier
   `local/import-test-build` (local-only identity commit, never pushed or merged).
4. **Findings:** the findings for H and I, in this spec.

## Workflow

- Branch from current `main`. Commit focused checkpoints, run `python scripts\preflight.py`, and
  push the branch to `origin`.
- Do not merge to `main`: the owner reviews the before/after page and the test installer first.
- Bump the version and `CHANGELOG.md` per `AGENTS.md` when committing the completed work, after
  `0.29.0-alpha.69`.
- Update `docs/future-improvements.md`: move the ideas this spec completes into its promotion
  notes, and record anything found along the way as new ideas.

## Measurements and findings

### H. Another folder flashing when opening a folder

**NAS check dropped.** The owner first put the original H on hold, then dropped it on
2026-12-06 as outdated by Specs 100, 127 and 127.1. No network location was read or measured.

**Cause.** The Load cells listing query keeps the previous result while the next one loads
(React Query `placeholderData`), and the picker drew that result as if it were the requested
folder. Opening a folder also scrolls the list back to the top. On a slow folder the user
therefore saw the top of the previous folder, at full opacity and still selectable, until the new
listing arrived.

**Reproduced** in an isolated folder of 60 subfolders, with every listing request held for
1.2 s in the browser. Before (base `main`): after a double-click on `Run_24` while scrolled down,
the top rows of the parent folder (`Run_01`, `Run_02`, `Run_03`) were drawn for 2.1 s, then
`Inner_24` replaced them. After: the list empties at once, "Opening Run_51…" with a small spinner
appears after 150 ms at the top-left of the list, and the folder's own rows replace it when they
arrive. No frame drew the previous folder's rows.

**Fix.** `importListingPolicy.ts` decides when the listing on hand belongs to an earlier folder
(placeholder data, or no data of its own while an earlier listing exists). The picker then uses no
entries, so Select shown, Ctrl+A and range selection see nothing; it shows the loading state in
both file and folder modes, and skips its usual loading dim because there is nothing old to dim.
A failed request still keeps the last usable listing for the path editor. Test:
`frontend/tests/importListingPolicy.test.ts`.

**Found while reproducing (part D).** Under heavy machine load the 3-second probe of the
remembered folder timed out on a local folder, as designed. Typing that same folder into the path
field then did nothing: the request kept its probe flag and the same cache key, so it was not
sent again, and the path editor waited for it. A typed path now clears the probe, like every
other navigation, so it opens at normal patience.

**Seen, not changed.** A `.txt` row in a newly opened folder can disappear about 150 ms after the
listing arrives. This is existing behaviour: a `.txt` file may be a Maccor export, so it stays
listed until its header check says it is not.

### I. OneDrive and SharePoint on-demand files

Checked on 2026-12-06, first with `os.stat` only on the owner's synced OneDrive folder, then
with the owner's approval in a test folder `C:\Users\matti\OneDrive\CellXplorer-spec129-test`
holding two golden `.ndax` files (about 1 MB). OneDrive's **Free up space** (`attrib -P +U`)
made them cloud-only; the folder was deleted afterwards. The isolated branch backend and Vite
dev server ran with a disposable data root.

- **Attributes.** Of the first 5000 files in the owner's OneDrive, 4989 carried
  `RECALL_ON_DATA_ACCESS` (0x400000); none carried `RECALL_ON_OPEN` or `OFFLINE`; 3 were pinned
  and 399 unpinned. A freed-up test file read `0x500020` (archive, unpinned,
  `RECALL_ON_DATA_ACCESS`); once downloaded it read `0x20`. A new folder only becomes a OneDrive
  placeholder folder (reparse point) once OneDrive has picked it up, about a minute here; until
  then **Free up space** does nothing.
- **Size and modified time** stay the same through downloading and freeing up space, so only
  the attributes tell the two states apart.
- **Before this spec**, nothing checked these attributes. Clicking an online-only file in Load
  cells started a voltage preview and an inspection, which read and so downloaded it; header
  hints and search indexing read the header of every listed or indexed file, downloading each
  one; checksum source checks hashed every source.
- **Browsing** (`/api/imports/browse`) only stats: both files stayed cloud-only and were flagged
  `online_only`.
- **Header hints** returned `online_only` with the supplier guessed from the extension, without
  reading. The files stayed cloud-only.
- **Search indexing** catalogued both files as **Online only** (`metadata_state =
  "online_only"`), not pending and not a warning; **Files not fully indexed** lists them under
  that reason. The files stayed cloud-only. Online-only files are re-checked by stat on each scan
  and indexed normally once they are local.
- **Load cells.** The row reads "Online only"; the preview offers **Download and preview**
  instead of reading; **Continue** asks "Download online-only files?" with the total size. No
  preview or inspection request was sent before confirming, and the files stayed cloud-only
  until **Download and continue**. The import then downloaded them (`0x20`) and they stay on the
  device, as OneDrive keeps a downloaded copy. The two golden files are byte-identical, so the
  review correctly offered one Cell and a "Duplicate of …" label.
- **Automatic source monitoring** (metadata mode) stats every source and hashes only when size
  or modified time change, so a placeholder state change never reads the file or reports it
  changed. A unit test fakes this.
- **Explicit Check sources** (checksum mode) hashed every source and so downloaded the freed-up
  source. Fixed here: an online-only source whose size and modified time match the recorded
  values is reported online without being read. On the real test it stayed cloud-only (55 of 56
  sources hashed) and nothing was reported changed. When size or time differ it is still hashed.
- **Live search watching** subscribes to file-name, folder-name and last-write changes only, so
  downloading or freeing up space raises no events and no rescans.
- **Continued-Cell folder tracking** only stats the files already in a tracked folder. A new
  matching file is inspected and hashed before it is appended, which downloads it if it is
  online only. That is what the user asked for, so it is unchanged; asking first is a backlog
  idea.
- **Offline behaviour** (OneDrive signed out or no network) was not tested: it would have meant
  disconnecting the owner's machine. Reading an online-only file offline fails with an I/O
  error, which import and preview already report as an unreadable file.

### F. The attention list while a location is checked

A scan first moves every file it reads again to **Waiting**, so a reason the scan has not finished
looks resolved for the whole scan: its count drops to 0 and its files disappear. Rounds 4 to 8 of
the review held the list on a snapshot from before the scan (counts, rows, tabs) and released it
once the lists were read again. Each round found another way into that state: switching reason or
page during the hold, a scan the list did not start, opening the list during a scan, a failed
re-read, keyboard focus when a held control disappeared. On 2026-12-07 the owner chose to drop the
snapshot and stop the review rounds:

- While a location is checked (a scan, a Retry, or files still waiting after one), the counts in
  the reason tabs are live and may change; the list area says "These files are being checked. The
  list updates when the check ends." An actionable reason stays orange with Retry spinning.
- When the check ends, both lists are read again; a reason that emptied moves on to the next one
  by itself, unless the user picked it.
- The list draws only totals read since it opened, never cached ones a scan may have changed.
