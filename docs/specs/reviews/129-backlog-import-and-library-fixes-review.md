# 129 — Import and library fixes from the backlog top ten: review

Spec: [129](../129-backlog-import-and-library-fixes.md).

Each round has three separate steps, each run by an independent Opus 5.5 reviewer at extra-high
effort:

1. **Code review** of `main...feature/backlog-import-library-fixes` against the spec.
2. **Browser exercise** of every part in the in-app browser, on an isolated backend and the Vite dev
   server. The owner's port 8642, real libraries and OneDrive are never touched.
3. **UI/UX quality**, style and fit with the rest of the app, in light and dark mode, judged against
   `docs/agent-knowledge/visual-style-guide.md`.

Every finding was checked against the code before it was fixed or declined.

## Round 1

Reviewed at `956e8a43` (A–J, with H as the folder-flash fix). Fixes landed in `45c183fa`.

### Step 1: code review

| # | Severity | Finding | Outcome |
|---|---|---|---|
| 1 | High | `IndexedSourceSearch.tsx` imported the icon colour from a component module the test harness does not stub, so 4 frontend tests failed and preflight was red. | Fixed: the colour lives in the pure `cloudFiles.ts`. |
| 2 | Medium | `_source_check_worker`'s placeholder shortcut reported a changed source as "online" with the old hash after OneDrive freed it up, so a detected change was lost. | Fixed: the shortcut applies only when the earlier state was "online"; "changed" stays changed without a read. The automatic monitor's metadata pass keeps it too. Tests in `test_cloud_files.py`. |
| 3 | Medium | On the picker's first open the listing request ran before the reset effect, so it went out without `remembered: true` and skipped the 3 s bound of Part D. | Fixed: the listing waits for the reset (`browseReady`). |
| 4 | Medium | Folder selections dropped `online_only`, so a preview from the folder review could download a placeholder without asking. | Fixed: both folder builders carry the flag. |
| 5 | Low–medium | The download prompt used index/header flags that can be stale, missed folder-based continuations, and could show twice for mixed selections. | Fixed: one prompt per Import, decided from the stat-fresh `list-sources` result, in both import dialogs and in Add continuation. |
| 6 | Low–medium | In-batch copies leaked into continued imports: the channel suggestion was lost and the backend raised a blocking duplicate finding while the review said the copy would be skipped. | Fixed: continued mode uses only the included drafts. |
| 7 | Low | The name-conflict banner and **Remove conflicting files** showed in continued mode, where matching the existing Cell is expected. | Fixed: no name conflicts in continued mode. |
| 8 | Low | `_remembered_folder_state` used `isdir`/`exists`, which swallow errors, so the "unreachable" reason could never appear. | Fixed: one `os.stat`; not-found means missing, any other error means unreachable. Test in `test_import_flow.py`. |
| 9 | Low | Undo after a bulk removal kept a stale active card, could leave a preview stuck loading, and stayed clickable during registration. | Fixed: restore re-validates the active card and resets in-flight previews; Undo disappears when registration starts. |
| 10 | Nit | Attention list: no page clamp after the totals shrink, and an unexpected reason switch. | Fixed: the page is clamped; the reason stays unless it empties and the user did not pick it. |
| 10 | Nit | "Header unavailable" in the list and "metadata unavailable" in Settings. | Fixed wording ("Metadata unavailable"). The two counts still come from different predicates (one counts files with a reason, the other a catalog state); recorded as a follow-up below. |
| 10 | Nit | The disabled X did not say why. | Fixed: `aria-label` "Close", the reason in `aria-describedby` and a tooltip. |
| 10 | Nit | `list_import_sources` stats each file twice. | Declined: the second stat is the stat-fresh cloud check on a path that may have changed; the cost is negligible next to the hash. |
| 10 | Nit | Online-only text and xlsx files of unknown format are selectable in indexed search and fail only after download. | Accepted: telling them apart needs a read, which is the download the spec forbids. Inspection names the format problem after the download. |
| 10 | Nit | The OFFLINE attribute is treated as online-only. | Accepted: on Windows it marks a file whose data is not local; reading it triggers the same recall. |
| 10 | Nit | Refresh on a missing remembered folder probes again. | Accepted: Refresh is an explicit request to look again. |

### Step 2: browser exercise

Run on the isolated review servers against the code before `45c183fa`. The Vite server stopped
twice near the end, so part I was exercised through the API only (browse, header hints, list-sources
and indexing all marked the scratch placeholders online-only, and their attributes never changed,
so nothing was downloaded). A–H and J were exercised in the browser.

| # | Severity | Finding | Outcome |
|---|---|---|---|
| 1 | Medium | F: after Retry the attention list could freeze on old counts. It polled only while the location's status was `scanning`, which a short scan can pass through between two settings polls (via `queued`), and nothing refreshed when a scan ended. | Fixed: it polls while the location is queued or scanning, keeps polling for 20 s after Retry even if no scan is seen, and refreshes once when a scan ends. The status line ends on "Checked again." |
| 2 | Medium | J: a 409 name conflict was not marked on the card. | Same cause as round 2 code finding 2; fixed in `4ac34f25`. |
| 3 | Low | D: an unreachable share was reported as missing. | Same as round 2 code finding 3; fixed in `4ac34f25`. |
| 4 | Low | D: every first open sent a listing without `remembered: true`, holding a backend thread about 40 s on an unreachable host. | Same as round 1 code finding 3; fixed in `45c183fa`. |
| 5 | Nit | E: the same-name duplicate alert did not say which copy; two Undos applied out of order reordered drafts. | The alert names the kept copy's folder (`4ac34f25`). Only the latest removal has an Undo now, so out-of-order Undo no longer exists. |
| 6 | Nit | A: the disabled X and the footer button are both named "Close". | Kept: the X is disabled and its description gives the reason, as the UI/UX step asked. |

Seen but not from Spec 129: typing in the Library search clears the Cell selection, and opening an
analysis logs React's "Cannot update a component while rendering" warning.

### Step 3: UI/UX quality

Verdicts: B fits well; C, D, F, G, I and J have minor issues; A and E need work.

**Fixed**

- A/J (must-fix): right after a successful import the review showed a false name conflict against
  the Cells it had just created. Conflicts are computed against the library as it was when Import
  was clicked, and the removal buttons are disabled once the batch is accepted.
- A: the disabled X keeps the name "Close" and explains itself through `aria-describedby` and a
  tooltip.
- C: **New analysis** is an icon button with a tooltip, so the Library toolbar stays on one row at
  1366 and 1440 px. The dialog uses the label "Title" like the other New analysis dialogs, and the
  sentence is singular for one Cell.
- D: "Checking the last folder you used" appears only after 400 ms, so fast folders no longer flash
  it. A failed Retry says "Still not reachable."
- E (must-fix): Undo is now inline in the review, inside the dialog's focus trap, with Dismiss.
- E (must-fix): links in the red banner inherit the text colour, bold and underlined, so they are
  readable in dark mode.
- E: card labels lead with the name ("Name in use: “X”", "Duplicate of …"). When the kept copy has
  the same file name, the label adds its folder.
- E: each removal button sits in its own banner, both `compact-sm` and `default` variant (not red,
  because the removal is reversible); "selected file" replaces "staged file".
- F: the table is no longer striped, actionable reasons use the warning triangle, a single page
  reads "N files", and after a successful Retry the view moves to the next non-empty reason.
- I: the icon uses `light-dark(blue-5, blue-3)` for contrast in both schemes and takes the selected
  row's text colour. The download confirmation focuses Cancel, so Enter never starts a download.

**Declined or deferred**

- A: X and Escape stay disabled while registering, as the spec decided; the footer Close says that
  registration continues.
- A: "Close" next to "Continue in background", and the three spinners while the request is
  pending, are kept as the spec designed the footer; the progress panel is shared with other flows.
- B: "Dismiss" button versus D's X close; both are existing Alert patterns on their pages.
- C: no Folder select in the dialog; the analysis lands at the top level as the spec says.
- E: a banner link replacing the checkbox selection, and the red versus orange duplicate colours,
  are existing review behaviour outside this spec.
- F: an unsupported workbook listed under "Could not be read" needs the indexer to tell an
  unsupported file from an unreadable one; recorded in the backlog as "Tell damaged files apart from
  unreadable ones". The segmented control's width, the height jump and the three wordings for the
  same list are low and left as they are.
- G: the loading frame's empty footer and the loader position at the handover are low; the frame is
  on screen for well under a second.
- I: "Online only" stays in the Protocol column; the icon beside the name carries the same text as
  its tooltip and accessible name.

### Follow-ups

- Count "metadata unavailable" in Settings and in the attention list from one predicate.

## Round 2

### Step 1: code review

Reviewed at `cd5487a0`. Not clean: 2 medium, 4 low, 2 nits. Fixes landed in `4ac34f25`.

| # | Severity | Finding | Outcome |
|---|---|---|---|
| 1 | Medium | Previewing an indexed search result trusted the catalog's online-only state, which goes stale when OneDrive frees up a file after indexing and is never set with metadata indexing off. Arrowing through results could download a placeholder. | Fixed: a result without a fresh stat gets one header-hint check (which never reads a placeholder) before the preview may read it; the preview shows a small loader meanwhile. |
| 2 | Medium | `ApiError.detail` holds the whole response body, so the 409 name-conflict fallback never found its `code` and missed conflicts (an archived Cell, a Cell created after the list was cached) were not marked. The test used the unwrapped shape. | Fixed: both shapes are read; the test uses the real body. |
| 3 | Low | Windows raises "network path/name not found" as `FileNotFoundError`, so an offline share was reported as a folder that no longer exists. The test faked `errno`, not `winerror`. | Fixed: those Windows network errors map to unreachable; the test fakes `winerror` 53 and 67. |
| 4 | Low | While a folder was opening, **Use this folder** / **Index this folder** confirmed the previous folder. | Fixed: disabled while the folder opens; the footer shows the folder being opened. |
| 5 | Low | Undo replaced replicate groups edited after the removal. | Fixed: groups are restored only if unchanged since the removal. |
| 6 | Low | AI `check_files` and `import_cells` read online-only files without asking. | Outside Spec 129's scope; recorded in `docs/future-improvements.md` under the folder-tracking online-only idea, with a server-side guard as the shared fix. |
| 7 | Nit | The duplicate detail alert used the bare file name. | Fixed: same display name as the card label. |
| 8 | Nit | Esc in the path editor dropped the unreachable-folder notice. | Fixed: the request is reset only when it differs from the folder on screen. |

### Step 2: browser exercise

Run at `8164cd5a`. The review Vite server stopped again partway, so part I was exercised in the
browser end to end (listing, preview prompt, Download and preview, the Import question with Escape,
Enter on Cancel, Cancel, Download and continue, Don't ask again and the Settings switch), and the
other re-checks were done through the API. The placeholders kept their attributes throughout;
reads happened only after a confirmation.

| # | Severity | Finding | Outcome |
|---|---|---|---|
| 1 | Low | D: the probe pool had two threads, so after two probes of an unreachable share every later probe, even of a local folder, waited behind them and timed out. | Fixed: each folder is probed on its own daemon thread; a folder still being probed shares that probe; at most 8 probes run at once. Test in `test_import_flow.py`. |

Checked over the API: `list-sources` and `header-hints` report online-only from a fresh stat while
the catalog still says ready, so the indexed-preview check has the right input; a Retry of the large
attention location went queued (about 30 s), scanning, then needs attention, and ended on the final
counts.

### Step 3: UI/UX quality

Run at `8164cd5a`, with the owner's direction that the UI must be clean: clutter is a first-class
finding. Not clean: 4 medium, 8 low, 5 nits.

**Fixed**

- E/J: the conflict banner listed one sentence per conflict and squeezed the review at 1366x768. It
  is now one count sentence and one line of file links (at most two lines, "and N more").
- E: card labels are short ("Duplicate", "Name in use", "Same name"); the tooltip, detail pane and
  banner name the files. The duplicate tooltip wraps long paths. The pink background on conflicting
  cards is gone (the red edge stays). "Already imported" is orange like the other skipped files, so
  red means only a blocking name conflict. The skipped-files banner reads "N files will be skipped:
  …". Focus moves to Undo after a removal.
- F: the list no longer switches reason while a scan runs; it decides after the scan ends. The status
  line shows after any Retry. Tabs show only reasons with files (plus the one on screen), with
  shorter labels ("Unreadable"), so nothing is clipped. Explanations are one sentence. Folders are
  shown inside the location. In Settings the location card has one entry point (**View files**): the
  badge is no longer a second button, and the generic "refresh to retry" sentence is hidden while
  the list exists.
- D: a network folder that is not found is reported as unreachable (Windows answers "path not
  found" at once for a host it has cached as failed). A failed Retry repeats the shown reason ("Still
  not found." / "Still not reachable."). The notice no longer repeats the default folder shown in the
  address bar.
- C: the selection actions (Replicate, New analysis, Place in folders, status, delete) appear in their
  own row under the Cells heading when Cells are selected, so the toolbar is one short row at 1366
  and 1440, and **New analysis** has a label again.
- I: the "Checking the file" state appears only after 200 ms, with text and `role="status"`. If the
  check fails, the preview waits for **Preview** instead of reading the file (fail closed).
- H: while another folder opens, the in-list "Opening X…" is the only loader; the path-field text,
  Refresh spinner and bar show only for a refresh of the folder on screen.
- A: the disabled X's description says "Use Close below. Registration keeps running in the
  background."
- I: the download question drops its second paragraph.

**Declined**

- Light-mode contrast of the existing orange and red 12 px state labels: these are the app's
  existing state-label colours, used across the import review; changing them belongs to a style-guide
  change.

## Round 3

The UI/UX step now also treats alignment and consistent colour meaning as first-class, at the
owner's request.

### Step 1: code review

Reviewed at `81ec911e`. Not clean: 1 medium, 4 low, 2 nits.

| # | Severity | Finding | Outcome |
|---|---|---|---|
| 1 | Medium | Including an indexed result built a header hint from the catalog, which then counted as fresh, so previewing a result freed up after indexing could download it without asking. | Fixed: catalog-built hints are marked `from_index` and never satisfy the fresh check (`previewNeedsFreshCloudCheck` in `cloudFiles.ts`, with a policy test). |
| 2 | Low | The refresh loader's 280 ms minimum made it flash over a newly opened folder. | Fixed: it has its own delayed flag that a navigation never starts. |
| 3 | Low | Settings hid every location message once the attention list had files, including "Indexing stopped". | Fixed: only the generic "Some source headers could not be read" hint is hidden. |
| 4 | Low | With indexing paused, the attention list said "Checked again." although nothing ran. | Fixed: it says "Indexing is paused. Retry runs when it resumes." |
| 5 | Low | The selection-actions row appeared with the first selection and moved the table under the pointer. | Fixed: the row is always there, its actions disabled without a selection. |
| 6 | Nit | The clamped conflict banner hid focusable links and its "and N more". | Fixed: at most four names, no clamp. |
| 7 | Nit | A failed probe-thread start would have held a probe slot. | Fixed: the probe is registered only after its thread starts. |

### Step 2: browser exercise

Exercised on disposable data at `6fc37812`, then `9736c1fd`. Not clean: 1 medium, 4 low, 1 nit.

| # | Severity | Finding | Outcome |
|---|---|---|---|
| 1 | Medium | After Retry in the attention list, the view could move to another reason: the last poll during the scan showed the reason empty, and the switch ran on that before the post-scan refresh landed. | Fixed: the list moves only on totals fetched after the scan ended. |
| 2 | Low | A "Waiting" tab could stay after polling stopped, because the location reported complete while a file was still pending. | Fixed: after a Retry the list keeps polling while files are waiting (not while paused). |
| 3 | Low | A server name-conflict 409 showed the banner, a failure panel and a red toast, which covered the footer buttons. | Fixed: a name conflict shows only on the cards and the banner. |
| 4 | Low | Escape in the Load cells path editor closed the whole dialog (Mantine listens in the capture phase). Predates 129. | Fixed: the path input keeps Escape to itself. |
| 5 | Low | Show imported Cells left the imported rows at the bottom edge. | Fixed: the first imported row is centred. |
| 6 | Nit | Two files with the same file name gave identical banner links and "Same name as" their own name; the banner counted files as names. | Fixed: their folder is added when names repeat, and the banner says how many files need another Cell name. |

Outside Spec 129: a React "update while rendering" warning on any Analysis tab load predates this branch.

### Step 3: UI/UX quality and fit

Reviewed at `81ec911e` in light and dark at 1440×900 and 1366×768. Not clean: 5 medium, several low.

| # | Severity | Finding | Outcome |
|---|---|---|---|
| 1 | Medium | The Cell Database selection row appeared with the first selection and moved the table. | Fixed in step 1 (always present, disabled without a selection). |
| 2 | Medium | An already-imported file was orange on its card but red in the detail pane, and "duplicate" meant two things. | Fixed: orange "already imported" everywhere; red only for name conflicts. |
| 3 | Medium | The duplicate and name-conflict banners stacked, with links on a second row and different weights. | Fixed: one line each, links inline, same weight, buttons centred. |
| 4 | Medium | Retrying an unreachable remembered folder showed four loaders. | Fixed: only the Retry button spins. |
| 5 | Medium | View files made the search-location actions wrap and mixed variants. | Fixed: View files is a link in the counts; the actions keep their row on the right (also when the counts wrap, which predated 129). |
| 6 | Low | During a Retry the attention list changed height, tabs and alert icon. | Fixed: fixed-height list area and footer, tabs held during the scan, icon follows the colour, fixed columns, left-aligned "—". |
| 7 | Low | Red or orange labels on a checked (tinted) card fell to 2.2:1 contrast. | Fixed: a checked card draws them in its text colour; the inset bar still marks a conflict. |
| 8 | Low | A skipped copy also showed a blue similar-file note. | Fixed: hidden for skipped files. |
| 9 | Low | Three dismiss styles (text button, orange X, gray X). | Fixed: the same gray close button everywhere, centred with its neighbours. |
| 10 | Low | Three loader styles in the Load cells list; "Opening" text off the Name column; empty path while checking. | Fixed: one inline loader row aligned to the Name column; the path shows the folder being opened. |
| 11 | Low | Breadcrumb and footer disagreed while a folder opened; double-click selected text. | Fixed: both name the folder asked for; no text selection in the folder list. |
| 12 | Low | The imported notice used the same icon as the select-all prompt. | Fixed: a check icon and a close button. Stacking of the two at 1366 is left: each is one line. |
| 13 | Low | The Settings online-only section used a standing paragraph. | Fixed: an info button, like File search. |
| 14 | Low | The failed cloud-check alert had a different layout from the online-only alert. | Fixed: same layout. |
| 15 | Low | The footer still said "Review N files" while saving; Undo dropped focus. | Fixed: "Saving N files…"; focus returns to the restored card. |
| 16 | Low | The disabled dialog X shows only a native tooltip. | Declined: a disabled button takes no focus; the reason is in its description and on the footer Close. |
| 17 | Low | Settings counts "metadata unavailable" in one figure while the list splits it by cause. | Declined: the counts line is the indexing summary; the list explains each cause. |
| 18 | Nit | The replicate-group name kept a removed file's name. | Fixed: it follows the first file until the user edits it. |
| 19 | Nit | The Cell Database New analysis dialog differs from the Analysis Database one; "Previewing" chip on a not-yet-downloaded cloud file; teal Remove in Settings. | Declined: different flow (creates and opens with the selection); the chip marks the file in the pane; Remove predates 129. |

## Round 4

### Step 1: code review

Reviewed `81ec911e..a5b5d964`. Not clean: 1 medium, 3 low, 1 nit.

| # | Severity | Finding | Outcome |
|---|---|---|---|
| 1 | Medium | A continued import whose Cell name was taken failed silently: the round-3 409 handling hid the toast and panel, and a continued import has no per-file banner. | Fixed: only the per-file review hides them. |
| 2 | Low | The suggested replicate-group name stopped following the first file in the dev app (a side effect inside a state updater, run twice under StrictMode). | Fixed: a "user edited" flag; the effect sets the name directly. |
| 3 | Low | After a Retry, polling never stopped while files stayed waiting (an offline location). | Fixed: it stops once the waiting count is unchanged for five polls. |
| 4 | Low | Up still pointed at the old folder's parent while the breadcrumb named the folder being opened. | Fixed: Up is disabled while a folder opens. |
| 5 | Nit | Banner links for two `x.ndax` files in different `run` folders looked alike. | Fixed: folders are added until links differ (policy test). |

### Step 2: browser exercise

Exercised on disposable data at `a5b5d964` to `362596b9`. Not clean: 3 low, 3 nits.

| # | Severity | Finding | Outcome |
|---|---|---|---|
| 1 | Low | Remove conflicting files promoted a skipped copy of a removed file into the import, with the same conflict. | Fixed: skipped copies of removed files go too (`withSkippedCopies`, policy test). |
| 2 | Low | An indexed result kept "Available" after the fresh check found it online only (the download gate itself held). | Fixed: the fresh result marks the search row online only. |
| 3 | Low | For about 110 ms an emptied reason showed "No files here." before the list moved on. | Fixed: the fall-back reason is worked out during render. |
| 4 | Nit | Dismissing the Undo notice dropped focus to the page. | Fixed: focus moves to the file list. |
| 5 | Nit | Escape in the path editor dropped focus to the page. | Fixed: focus returns to the current folder in the path bar. |
| 6 | Nit | The attention dialog is shorter when one reason is left (no tabs) or a picked reason emptied. | Declined: by design; the list area keeps its height. |

Outside Spec 129: the React "update while rendering" warning when an analysis opens predates this branch.

### Step 3: UI/UX quality and fit

Reviewed at `a5b5d964` in light and dark at 1440×900 and 1366×768. Not clean: 1 medium, 10 low, 5 nits.

| # | Severity | Finding | Outcome |
|---|---|---|---|
| 1 | Medium | During a Retry scan the attention list showed the reason gray with a check ("resolved"), "No files here.", a passing Waiting tab and a height change. | Fixed: until the scan ends the list shows what it showed when Retry was pressed, the Retry button spins, and the status shares the footer line. |
| 2 | Low | Retry jumped after a failed retry and sat apart from the close button. | Fixed: they sit together at the right; the text takes the rest. |
| 3 | Low | The first Load cells open showed four loading states and a lone "This PC" heading that jumped. | Fixed: one inline loader frame, "Checking the last folder you used…" from the start, and This PC drawn with the shortcuts. |
| 4 | Low | Replicate-group name did not follow in the dev app. | Fixed in step 1. |
| 5 | Low | A one-option segmented control. | Fixed: hidden when one reason is shown. |
| 6 | Low | Online-only reason had no cloud cue. | Fixed: the light-blue cloud icon. |
| 7 | Low | The Settings counts line sat 7 px above the buttons. | Fixed: centred. |
| 8 | Low | Checked step-2 rows kept the light-blue cloud (2.5:1 in dark). | Fixed: the row's text colour, as in step 1. |
| 9 | Low | "Could not check this file" used the online-only blue. | Fixed: a neutral cloud. |
| 10 | Low | A name-conflict file also showed a blue similar-file note. | Fixed: hidden on a name conflict. |
| 11 | Low | "Saving N files…" repeated the progress panel and was hidden by a toast. | Fixed: the footer is empty while saving. |
| 12 | Nit | "Another selected file" mixed two meanings of selected. | Fixed: "another file in this import"; "Review N files". |
| 13 | Nit | "Already imported" truncates at 1366. | Declined: the tooltip has it; a shorter label would be less clear. |
| 14 | Nit | The imported notice is teal with a light button; the removal notice gray with a default one. | Partly: the button is default now; teal stays for a completed import, gray for a neutral confirmation. |
| 15 | Nit | The trash button moved when "Set status" became "Mark complete". | Fixed: the label is "Mark complete" without a selection. |
| 16 | Nit | The opening spinner was centred in the checkbox column. | Fixed: left-aligned like the checkbox. |

## Round 5

### Step 1: code review

Reviewed `a5b5d964..4171d830`. Not clean: 1 medium, 2 low, 3 nits.

| # | Severity | Finding | Outcome |
|---|---|---|---|
| 1 | Medium | During a Retry, switching reason or page drew the snapshot's rows under another reason's explanation and count. | Fixed: the snapshot's rows are used only on the reason and page it was taken on (`attentionSnapshotUse`, tested). |
| 2 | Low | A later scan the user did not start brought back the pre-Retry list. | Fixed: the snapshot belongs to the user's Retry and ends with it. |
| 3 | Low | Remove conflicting files also removed skipped copies that would not conflict, without saying so. | Fixed: only skipped copies with the same Cell name go, and the message counts them (`skippedCopiesWithSameName`, tested). |
| 4 | Nit | The render-time fall-back reason could read mid-scan totals in the render where a scan ended. | Fixed: skipped in that render. |
| 5 | Nit | The fresh online-only marker applied only to drawn rows and never reset. | Fixed: applied to every row, reset when Load cells opens. |
| 6 | Nit | Retry spun for 20 s while indexing was paused. | Fixed. |

### Step 2: browser exercise

Exercised at `4171d830`, then re-run at `09428c02`. Two mediums found on `4171d830` (an empty-reason flash at scan end; the snapshot coming back on a later scan) were already fixed at `09428c02`. Not clean at `09428c02`: 3 low, nits.

| # | Severity | Finding | Outcome |
|---|---|---|---|
| 1 | Low | A scan the dialog did not start (a scheduled refresh) still showed the gray "resolved" state for about 2 s. | Fixed: any scan that starts while the dialog is open holds the list like a Retry. |
| 2 | Low | Repairing every file ended on the Unreadable explanation with a gray check. | Fixed: "Every file in this location is indexed.", with no tabs or list text. |
| 3 | Low | The first-open loader said "Opening exports…" before "Checking the last folder you used…". | Fixed: the remembered folder is known from the first render, so the first request is already the bounded probe. |
| 4 | Nit | After a per-file 409, focus fell to the page. | Fixed: focus goes to the first card to rename. |
| 5 | Nit | One frame of an empty dimmed table when the reason moves after a Retry; "Checked again." while the location card says unavailable; watcher changes do not refresh an open list. | Declined: one frame; the location card states availability; refreshing on watcher changes predates 129. |

Outside Spec 129: removing a review card with its X drops focus (since Spec 035.5); the step-2 file checkboxes have no accessible name.

### Step 3: UI/UX quality and fit

Reviewed at `4171d830`, rechecked at `3f8b23a1`. Not clean: 1 medium, 2 low, 3 nits.

| # | Severity | Finding | Outcome |
|---|---|---|---|
| 1 | Medium | Retry could still flash a gray "resolved" frame and change the dialog height when the two list requests raced. | Fixed: the pre-Retry view holds until polling stopped and both lists were read again (`attentionRetrySettled`, tested). |
| 2 | Low | An empty dialog showed between the launcher's loader and the list's loader. | Fixed: the list's loader takes over at once. |
| 3 | Low | Already-imported and in-batch copies used different patterns in the detail pane. | Fixed: the same orange alert at the top for both, no badge. |
| 4 | Nit | Gray alert titles were dimmer than their text in light mode. | Fixed: text colour. |
| 5 | Nit | The preview alert rounded the file size differently from its row. | Fixed: the row's format. |
| 6 | Nit | The replicate-group suggestion came from a skipped file. | Fixed: from the first file that will be imported. |

Outside Spec 129: the blue similar-file and step-2 info colours are close to the online-only light blue.

## Round 6

### Step 1: code review

Reviewed `4171d830..3a584349`. Not clean: 1 medium, 3 low, 3 nits.

| # | Severity | Finding | Outcome |
|---|---|---|---|
| 1 | Medium | Picking another reason or page during a Retry showed the gray "resolved" look, "No files here." and no Retry, and a page past the scan's half-done count was clamped back to page 1. | Fixed with step 2 #1 and step 3 #1. |
| 2 | Low | The suggested replicate-group name was not filled again when the review reopened (the "edited" flag outlived the review). | Fixed: the flag resets when the review closes. |
| 3 | Low | Opening the list during a scan held it or not depending on the query cache. | Fixed: opening shows that scan live; only a scan that starts while the list is open holds it. |
| 4 | Low | Retry dropped keyboard focus to the page (its loading state disables it), and a successful Retry removed the focused button. | Fixed: the button stays focusable with a spinner and `aria-busy`; when a Retry removes it, focus moves to the status line. |
| 5 | Nit | The hold could keep another view's placeholder rows. | Fixed: only the view's own rows are kept (`attentionSnapshotUse`, tested). |
| 6 | Nit | The hold could end in the same commit that resumed polling for waiting files. | Fixed: a resuming poll counts as polling. |
| 7 | Nit | Stale comments, two unreachable "already imported" branches, and a ref read during render. | Comments and branches fixed. The ref read stays: it marks the render where a scan ended, before its effect runs, which state cannot do. |

### Step 2: browser exercise

Exercised at `3a584349`. Not clean: 4 low, 1 nit.

| # | Severity | Finding | Outcome |
|---|---|---|---|
| 1 | Low | Another reason or page during a hold showed the scan's half-done view. | Fixed: while held, every reason keeps its held count; a view with no held rows shows "Checking again…" in the list; the page is never clamped. |
| 2 | Low | One wrong frame (up to 1.2 s on a slow list request) before "Every file in this location is indexed.". | Fixed: a held list never moves to another reason by itself; it moves when the hold ends, on the same totals as the all-clear test. |
| 3 | Low | After a scan the dialog did not start, a "Waiting (1)" tab stayed because polling for waiting files only followed a Retry. | Fixed: any scan the dialog saw keeps polling for waiting files, with the same five-poll cap. |
| 4 | Low | A failed re-read after the scan left the list held. | Fixed: a failed read also ends the hold. |
| 5 | Nit | The import question's total ("489 KB in total") differs in format from the picker row ("0.48 MB"). | Declined: totals use the import summary's format, as the selection summary does; the picker's size column keeps its MB format. |

### Step 3: UI/UX quality and fit

Reviewed at `3a584349` in light and dark at 1440×900 and 1366×768. Not clean: 1 medium, 1 low, 2 nits.

| # | Severity | Finding | Outcome |
|---|---|---|---|
| 1 | Medium | The hold broke when the view left the reason and page it began on: a gray check, "No files here.", "0 files · Checking again…" and height jumps. | Fixed with step 2 #1 and #2. |
| 2 | Low | "Every file in this location is indexed." was a gray alert over an empty list, with "0 files" in the footer. | Fixed: a teal check and the text inside the list area; no alert; the footer keeps only the status. |
| 3 | Nit | The step-2 online-only alert kept the dimmed title, and its size used another format than the size above it. | Fixed: text colour; the same format as the header. |
| 4 | Nit | The already-imported alert bolds its Cell name; the duplicate alert did not bold its kept file. | Fixed: both bold. |

Outside Spec 129: the Quick access panel of Load cells is an empty box for about a second on a cold first open.

## Round 7

### Step 1: code review

Reviewed `3a584349..e8a8527b`. Not clean: 3 low, 3 nits.

| # | Severity | Finding | Outcome |
|---|---|---|---|
| 1 | Low | A list opened during a scan never polled for files still waiting after it. | Fixed: any scan end the list sees, and any Retry, turns on the waiting-files poll; it no longer depends on the user's Retry. |
| 2 | Low | A stray "Unreadable (0)" tab when the list opened during a scan (the fall-back reason was kept before counts loaded). | Fixed: tabs are kept only once counts exist, and reset for each location. |
| 3 | Low | Focus fell to the page when the reason tabs disappeared while focused. | Fixed with step 2 #1. |
| 4 | Nit | "Checking again…" showed when the list was not held (first load, a failed rows request). | Fixed: held views show a quiet placeholder; otherwise "Loading files…" or the error. |
| 5 | Nit | Another location's rows could show dimmed under the next location (predates this round). | Fixed: placeholder rows only within one location. |
| 6 | Nit | The new release rules were computed inline and untested. | Fixed: `attentionRetrySettled` and `attentionKeepsWaiting` take them, with tests. |

### Step 2: browser exercise

Exercised at `e8a8527b`. Not clean: 4 low, 4 nits. The round-6 repros pass.

| # | Severity | Finding | Outcome |
|---|---|---|---|
| 1 | Low | After a Retry removed the button, focus went to the status line, from where Tab left the dialog (the focus trap only wraps from its last tabbable element). | Fixed: when an update removes the focused element (Retry or the tabs), focus goes to the dialog's close button. |
| 2 | Low | Reopening the list after closing it during a Retry put focus on the status line. | Fixed with #1: the status line no longer takes focus, and focus is only moved when it fell to the page. |
| 3 | Low | A list opened during a scan kept a stale "Waiting (1)" tab after it. | Fixed with step 1 #1. |
| 4 | Low | A list reopened during a scan chose its reason from cached totals from before the scan and kept it. | Fixed: the first reason comes from totals read since the list opened. |
| 5 | Nit | The status line lagged the spinning Retry while its request was in flight. | Fixed. |
| 6 | Nit | A failed re-read ended the hold with "Checked again.". | Fixed: "The list could not be read again." |
| 7 | Nit | Closing from the all-clear state dropped focus (its View files link is gone). | Fixed: focus goes to the location's Rescan. |
| 8 | Nit | The all-clear state kept the title "Files not fully indexed". | Fixed: "All files indexed", with "Nothing in this location needs attention." |

### Step 3: UI/UX quality and fit

Reviewed at `e8a8527b` in light and dark at 1440×900 and 1366×768. Not clean: 2 low, 3 nits.

| # | Severity | Finding | Outcome |
|---|---|---|---|
| 1 | Low | Three busy signals for one Retry on a view without held rows (two spinners and "Checking again…" twice). | Fixed: that view shows "Files show when the check ends." without a spinner. |
| 2 | Low | An empty "Unreadable (0)" tab when the list opened during a scan. | Fixed with step 1 #2. Opening on Excluded while files wait follows the fixed reason order; kept. |
| 3 | Nit | F's Retry spinner was teal while other loading buttons use the text colour. | Fixed: text colour. D keeps Mantine's own loading button, as the app's other buttons do. |
| 4 | Nit | In dark mode the gray alert titles were dimmer than their text. | Fixed: the bright text colour. |
| 5 | Nit | The dialog shrinks at all-clear. | Declined: the end state, like the shorter dialog with one reason left (round 4, step 2 #6); the height holds while the Retry runs. |

## Round 8

### Step 1: code review

Reviewed `e8a8527b..d80180e9`. Not clean: 1 low, 3 nits.

| # | Severity | Finding | Outcome |
|---|---|---|---|
| 1 | Low | Reopening the list during a scan brought back stray "(0)" tabs: the tabs, reason and all-clear test still used totals cached from before the list opened. | Fixed: the list draws only totals read since it opened (`attentionTotalsUsable`, tested); the opening is known from the first render. |
| 2 | Nit | The Rescan focus after closing from the all-clear state ran on a 300 ms timer. | Fixed: it runs when the dialog's exit transition ends. |
| 3 | Nit | A Retry's error and pending state carried over to the next location, and a late answer acted on it. | Fixed: the Retry resets per location and carries its location; a late answer is ignored. |
| 4 | Nit | Test cases combined two conditions; freshness rules were untested. | Fixed with the simplification below. |

### Step 2: browser exercise

Stopped when the owner chose to simplify F (below); its findings were about the hold that was
removed.

### Step 3: UI/UX quality and fit

Reviewed at `d80180e9`. Not clean: 1 medium, 4 nits.

| # | Severity | Finding | Outcome |
|---|---|---|---|
| 1 | Medium | Opening the list just after a scan started showed the gray "resolved" view, empty "(0)" tabs and tab jumps for the whole scan. | Fixed by the simplification: during a check an actionable reason stays orange with Retry spinning and the list area says the files are being checked. |
| 2 | Nit | Two "Loading files…" rows at different heights on open. | Fixed: one loader in the list area. |
| 3 | Nit | "The list could not be read again." looked like success. | Fixed: red. |
| 4 | Nit | The all-clear state said the result three times. | Fixed: no footer in that state. |
| 5 | Nit | The step-2 preview pane showed the file size twice. | Fixed: the sentence no longer repeats it. |

### Owner decision: simplify F and stop the rounds

After eight rounds the remaining findings were almost all in one place: the snapshot that held the
attention list while a location was checked, and the paths into and out of it. On 2026-12-07 the
owner chose to drop the snapshot and end the review cycle here. While a location is checked the
counts are live and the list area says the files are being checked; the rows return when the
check ends. The spec records the behaviour under Measurements and findings. The simplified list
was checked in the browser: a Retry kept focus and the dialog height, the alert stayed orange,
and the rows came back with "Checked again." when the scan ended.

## After the rounds: the installed test build

The owner installed the Spec129 Test build and found **Load cell files** open with an empty body:
only the title and the Cancel and Continue buttons. Spec 129 G made the Library page import the
dialog frame eagerly, so the production build links `ImportModalShell`'s stylesheet before
Mantine's; its single-class `.content` rule then lost to Paper's `display: block` and the modal's
`height: auto`, and the dialog collapsed. The Vite dev server injects Mantine's styles first, so
no browser check in the review rounds could see it.

Fixed: the content rule uses a doubled class and outranks Mantine whatever the order, pinned by
`frontend/tests/importModalShellCascade.test.ts`. Checked on the production bundle in Playwright
against an isolated, empty library (every call to port 8642 rewritten to it): the dialog was 137 px
tall with `display: block` before and 810 px with `display: flex` and the full browser after.

### Owner requests from the installed test build

- **Opening a folder felt slower.** Part H empties the list at once and showed "Opening X…" with
  a spinner after 150 ms, so a local folder flashed a spinner on every click. The spinner now
  waits 500 ms (`OPENING_FOLDER_NOTICE_DELAY_MS`); the new rows are still drawn the moment they
  arrive. Measured on the production bundle: a folder answered at once shows no spinner; with each
  listing held 1.2 s the spinner appears about 0.5 s after the list empties (0.18 s before).
- **The two tabs shared one selection.** Files chosen under **This folder** stayed selected in
  **Search indexed locations**, where Continue imported them too. Each tab now keeps its own
  selection, Continue imports only the selection of the tab shown, and Back from step 2 or 3
  returns to that tab. Checked in the browser: six files under This folder and one search result
  stayed apart across tab switches, Continue from Search took only the search result, and Back
  reopened Search with it selected.
- **Indexing status beside the results.** The location chips ("BV - electrolyte: Scanning") moved
  from their own row to the right of "N results · Click to preview, Space to include", and a
  scanning location shows a small spinner in its chip.
- **Preview showed an error before the plot.** On an indexed network NDAX the preview went
  skeleton, then "Voltage preview unavailable: The voltage preview is not ready; inspect
  continuity again before previewing.", then the plot a few seconds later. When the quick NDAX
  reader cannot draw a file, the voltage request goes out before the inspection has prepared the
  cache, and the backend's 409 `continuation_cache_incomplete` was drawn as an error; the request
  ran again once the inspection completed. That answer now counts as loading while the inspection
  runs (`importPreviewReadiness.ts`, tested), and so does the render between the quick reader giving
  up and the picker starting the inspection (it showed "No voltage points" for a frame), for at most
  a second. The skeleton carries the app's thin striped progress bar. Reproduced in the browser by
  answering the quick reader with no preview, holding the inspection 2.5 s and answering the first
  voltage request with that 409: six runs went straight from skeleton to plot.
- **Why 5 s for a 0.22 MB file.** Locally the quick reader draws a 1.87 MB NDAX in about 30 ms and
  the inspection takes about 55 ms. The slow case is the fallback: the quick reader returned no
  preview for that file, so the preview waited for hashing, copying, the full parse and the cache
  over the network. Profiled with the owner's permission on the file from the report, read only,
  against an isolated backend:
  - Its `data.ndc` is NDC version 2 (`01 00 02 00`, not page-aligned). The quick reader
    (`fast_neware.read_recent_ndax_raw_for_preview`) handles only version 5 and split
    version 11, so it inflates the whole member and then returns nothing. In a sample of 300 NDAX
    files from the same search location, 230 were version 2, 67 version 5 and 3 split version 14.
  - Warm backend, three uncached version-2 files: quick reader 0.52 to 0.55 s for no preview,
    `inspect-paths` about 0.1 s, the inspection 0.6 to 0.7 s (two polls), the preview 0.03 to
    0.05 s: about 1.3 s in all. Cold backend (first preview after start): quick reader 3.5 s
    (dependency warm-up), inspection 7.4 s, 11.7 s in all. Reading the 0.24 MB file over the
    share takes 0.3 s; NewareNDA alone parses it in 1.2 s.
  - The owner's 5 s therefore came from the fallback, likely partly cold, while the same location
    was being scanned.
- **Version-2 reader (owner: "Yes, add v2 reader").** The quick reader now takes single-member NDC
  version-2 files for both the voltage window and the full-range capacity/CE preview. It finds the
  records the way NewareNDA does (every occurrence of the 8-byte marker at bytes 517:525, searching
  again from the end of each 94-byte record) and reads their fields at the version-5 offsets. It
  also peeks the NDC type and version from the first compressed block, so an unknown version is
  refused before the whole member is read and inflated. Committed synthetic fixtures match the full
  parser exactly, including a marker inside a record's own bytes. Read-only, uncommitted check on
  80 real version-2 files from the same search location (16 to 148,643 rows): every raw column,
  the cycle count, the time origin and every per-cycle charge, discharge and CE value matched the
  full parser; the reader took 0.33 s median over the share, read included. Against the isolated
  backend, `quick-voltage-preview` now returns a plot for the profiled file in 0.56 to 0.78 s,
  where it returned none after about 0.5 s before and the plot waited about 3 s more.

### Spec 129.1: Load cells follow-ups

The owner's further reports from the test build, and the decisions taken on them, are
[Spec 129.1](../129.1-load-cells-test-build-follow-ups.md). Results:

- **A. No red error for the folder Load cells opens by itself.** A remembered folder that cannot be
  listed falls back to the default folder with the orange notice and **Retry**; a default folder
  whose backend does not answer is tried twice more, a second apart. The browser check found a bug
  in the first version: the retry count went up when a retry was scheduled, so the render during
  the wait already saw the last retry spent and cancelled the pending one, and two refused
  connections left the dialog on "Opening folder…" for good. The count now goes up when the retry
  runs, and each failure's time keys the next attempt. Checked in the browser with the browse
  request answered 500 for the remembered folder (no red panel, notice and Retry shown), with two
  refused connections (three attempts, folder listed) and with three (red panel).
- **B. The Review panel only finds files.** It walks the folders without opening a file and says
  how many files are checked at Continue ("6 Excel files are checked when you continue. …").
  Continue sends the Review's records (path, size, online-only flag) and the backend uses them
  instead of looking each file up again. Read-only, on the same network folder as the
  measurements (1,678 candidates, 385 workbooks), from an isolated backend: the Review took
  **4.2 s** instead of 147 s, and Continue's single check **128 s** instead of 14.5 s of lookups
  plus 122 s of checks; 11 workbooks were left out, as before. Browser check: the Review request
  carries `check_contents: false`, Continue carries the 8 records of the test folder, and step 2
  lists "Skipped 6 unsupported files" with the reason for each.
- **C. Results are remembered.** A second Continue over the same unchanged files took **0.45 s**.
- **D. Stop and What's new.** The footer button read **Stop** while discovery ran (held in the
  browser check); Stop kept the dialog open and the button read **Cancel** again. What's new's
  startup-only timing is covered by `frontend/tests/whatsNewStartup.test.ts`; it shows only in the
  packaged app, so it has no browser check.
- **E. Mantine in its cascade layer.** Computed styles of every element on 12 screens (Cell
  Database, a Cell, Settings with File search, Updates, Plots, AI connection and Cache, Projects,
  Analyses, Import and Load cells), light and dark, were compared in dev before and after the
  switch. The only difference was a Projects toolbar rule that had been dead under Mantine's higher
  specificity and would now have thinned a divider; it was removed, and the comparison then showed
  no difference. In the production bundle, What's new's header had **0 px** padding and
  `display: block` before and **14 px 22 px** with `display: flex` after; Load cells keeps its full
  height.
- **F. Workbooks never flash.** In a test folder of two `.ndax` files and six plain workbooks, with
  the check slowed to 4 s, a page observer recorded no workbook row at any time; the footer read
  "Checking 6 Excel files for cycling data…" with a loader, then "6 Excel files aren't cycling
  data".

### Spec 129.2: second test build follow-ups

The owner's reports from the second test build are
[Spec 129.2](../129.2-load-cells-second-test-build-follow-ups.md). Results:

- **A. A large selection stays fast.** Profiled in Vite dev (React's development build) on a
  disposable folder of 12,000 placeholder `.ndax` files in 100 subfolders, after a Review of the
  whole folder. Before: typing four characters in the search cost about **3.1 s** of long tasks,
  1.7 s of it in path normalization, because every row scanned the whole selection. After: **1.75 s**,
  against **1.19 s** for the same typing with nothing selected; clicking a folder row costs 0.34 s.
  The remaining cost is spread over ordinary rendering. The full frontend suite then caught a
  regression in the first version: a selection Map changed directly kept its old index, so a
  folder still read as fully selected. The index now counts its keys and is rebuilt when the Map's
  size no longer matches; a test covers a direct delete followed by a helper's add.
- **B. Continue reuses the inspection.** Browser check with a folder of five files, two of which
  were moved away after step 2 listed them: the first Continue inspected 5 paths and showed "2 files
  were not readable … the remaining 3 files"; the second Continue sent **no** inspection request
  and step 3 listed the three readable files.
- **C. Scrollbars.** Screenshots at 1,100 px and 1,600 px: step 3's cell panel scrolls vertically
  only, its field pairs stack when narrow and nothing sits under the scrollbar; step 1's table rows
  and header stop at an opaque track. Not fixed here: step 3's preview column is clipped at the
  dialog's right edge at about 1,100 px (it predates this branch).
- **D. Fade before the pinned column.** At 900 px with the Status column under Actions, light and
  dark: the second status chip fades out over 28 px on a plain, a hovered and a selected row, and in
  the header. The fade is not drawn once the table is scrolled to its right end. A 1 px gap was
  tried to keep the column's divider visible while fading; content showed through it, so the fade
  covers the divider instead.
