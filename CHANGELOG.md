# Changelog

This changelog is based on the git history after the initial CellXplorer baseline
(`81b79a1`). Technical-only changes and test updates are summarized in terms of their
user-facing impact.

For 0.29.0, Alpha.100 and Alpha.101 are unpublished development checkpoints.
Alpha.102 summarizes their accumulated changes since published Alpha.99.

For 0.29.0, Alpha.97 and Alpha.98 are unpublished development checkpoints.
Alpha.99 summarizes their accumulated changes since published Alpha.96.

For 0.29.0, Alpha.82–94 are unpublished development checkpoints.
Alpha.95 summarizes their accumulated changes since published Alpha.81.

For 0.29.0, Alpha.70–79 are unpublished development checkpoints. Alpha.80
summarizes their accumulated changes since published Alpha.69.

For 0.29.0, Alpha.62–68 are unpublished development checkpoints. Alpha.69
summarizes their accumulated changes since published Alpha.61.

For 0.29.0, Alpha.56–60 are unpublished development checkpoints. Alpha.61
summarizes their accumulated changes since published Alpha.55.

For 0.29.0, Alpha.53 is an unpublished development checkpoint. Alpha.54
summarizes its changes and follow-ups since published Alpha.52.

For 0.29.0, Alpha.30–51 are unpublished development checkpoints. Alpha.52
summarizes their accumulated changes since published Alpha.29.

For 0.29.0, Alpha.25–28 are unpublished development checkpoints. Alpha.29
summarizes their accumulated changes since published Alpha.24.

For 0.29.0, Alpha.17–23 are unpublished development checkpoints. Alpha.24
summarizes their accumulated changes since published Alpha.16.

For 0.29.0, Alpha.4–13 are unpublished development checkpoints. Alpha.14
summarizes their accumulated changes since published Alpha.3.

## 0.29.0-alpha.102 - 2026-12-29

### New features

- Plugins let another program open new analyses in CellXplorer. Install one from the program's web page or from a file in Settings → Plugins, after CellXplorer shows its name and folders. Its links then open a window with a name and the cells, showing which are in the library and which files were found. Nothing is imported, created or downloaded until you confirm. The file format is in docs/plugins.md.
- The app starts faster and with much less memory. Plots, the analysis editor and dialogs load in the background just after startup.
- Cycles, Cycle energy, Cycle throughput and Diagnostic cycles compute faster for many Cells, with identical results. Maccor files and step capacities are read faster too.
- File search discovers files in network folders faster and opens result pages faster.
- The AI connection finds and inspects samples with far fewer database reads. Hidden names stay hidden after every rename.
- While idle, the app makes fewer requests and stops writing to the database. Dragging analysis tabs and resizing the window do less work.

### Bug fixes

- File search reads dates correctly from Excel files that redefine a built-in number format, keeps the "in analysis" label for every analysis and counts results correctly while it is still indexing.
- A window that cannot be loaded closes with a message instead of leaving the app blank.
- Saved plots keep being prepared in the background when settings change during a failed request.
- The AI connection reconnects when the app restarts, instead of failing the next request, and always notices a changed connection file.

## 0.29.0-alpha.101 - 2026-12-29

### Bug fixes

- File search reads dates correctly from Excel files that redefine a built-in number format, keeps the "in analysis" label for every analysis and counts results correctly while it is still indexing.
- Ctrl+K opens the command palette sooner after startup. A window that cannot be loaded now closes with a message instead of leaving the app blank.
- Saved plots keep being prepared in the background when settings change during a failed request.
- The AI connection reconnects when the app restarts, instead of failing the next request, and always notices a changed connection file.

## 0.29.0-alpha.100 - 2026-12-16

- The app starts with much less memory: the backend and each Time/Capacity helper no longer reserve a large math thread pool, while Parquet reads keep using every core.
- Alpha and Beta open faster once setup is complete: the launch check no longer re-examines the previous library, and full checks reuse their result until that library changes.
- The first screen loads about 0.8 MB of script instead of 6.2 MB. Plots, the analysis editor and dialogs load in the background a few seconds after startup.
- Cycles, Cycle energy, Cycle throughput and Diagnostic cycles analyses compute faster for many Cells, with identical results.
- Cache size checks return immediately while the cache is within its limit and check only the sources they may remove.
- Maccor text and record files, step capacities and search headers are read faster, with identical results.
- File search discovers files in network folders faster, updates its index with fewer writes and opens result pages faster. Tracked Cell folders are listed once per check.
- The app starts faster on an up-to-date library: database upgrade tools load only when an upgrade is needed. The desktop program is smaller.
- The AI connection finds and inspects samples with far fewer database reads, waits without polling and writes its task file once per tool call. Hidden names stay hidden after every rename.
- While idle, the app makes fewer requests and the backend stops opening and writing the database. Dragging analysis tabs and resizing the window do less work, and the Updates list stays fast with a long history.

## 0.29.0-alpha.99 - 2026-12-14

### New features

- Fold Samples to its header, preview the first ten entries or expand the full list. Compact mode respects folders, and search reaches every sample. Folding keeps all plotted curves in view.
- Use Apply manual ranges to keep the current zoom as your axis limits. When a Cell gains more data, choose Extend range to include it.
- See line and marker styles beside each sample and edit its colour there. New plots have larger labels and a visible frame.
- Keep the analysis title, actions and plot tabs in reach while scrolling. Adjust interface zoom beside Settings and glass saturation in Appearance.
- Choose when each search location scans at startup. A complete scan can be reused for one, three or seven days.

### Bug fixes

- Keep working with complete cached Cells when a file goes offline. The editor identifies missing samples, plots the available ones and blocks exports of incomplete results.
- Save plot settings during source updates. Unavailable saved plots wait for a retry or a change to their inputs before trying again.
- Cancel a zoom box with Escape and zoom both dimensions of a narrow selection. Stacked plots preserve the other panel's vertical range, and Cycles keeps the right-axis zoom after an update.
- Keep current ranges separate by unit and preserve negative axis bounds and reference positions while typing. Switching tabs protects the opening cycle range.
- Recover missed folder changes after reconnecting. Opening Processing clears the failure count and keeps the error details available.

## 0.29.0-alpha.98 - 2026-12-13

### Analysis workspace

- Fold Samples to its header, preview the first ten entries or expand the list. Search reaches every folder. Folding leaves the plot unchanged.
- Apply zoomed ranges to axis settings and see line and marker styles beside each sample. New plots use larger labels and a visible frame.
- Keep the analysis title and actions in view while scrolling. Adjust interface zoom beside Settings and glass saturation in Appearance.

### Bug fixes

- Keep complete cached Cells visible when files go offline. Identify missing samples and keep incomplete plots out of exports.
- Stop retrying unavailable saved plots until inputs change. Recover missed folder changes after reconnecting.
- Preserve the right-axis zoom, protect opening cycle ranges and make legends, export controls and activity messages clearer.

## 0.29.0-alpha.97 - 2026-12-13

### New features

- Choose whether each search location scans at launch or reuses a complete scan for one, three or seven days.

### Bug fixes

- Cancel a zoom box with Escape and zoom both dimensions of thin rectangles. Stacked plots keep the other panel's vertical range.
- Keep lower current ranges separate by unit and preserve negative axis bounds and reference positions while typing.
- Viewing Processing clears the failure count and keeps error details available.

## 0.29.0-alpha.96 - 2026-12-13

### Bug fixes

- Keep the last complete plot visible and read-only during source updates. Prevent mixed or incomplete results from being saved or exported.
- Open updated analyses at the correct cycle range, show progress and let you retry stalled requests.
- Keep cycle navigation responsive while other Cells update and let the latest selection win.
- Space out retries for inaccessible search folders, retain searchable results and reuse matching cycle summaries during cache repair.
- Show What's New after startup dialogs close, even when setup takes several seconds.

## 0.29.0-alpha.95 - 2026-12-13

### New features

- Go straight from the final import review to an analysis of the selected Cells. New untitled analyses are numbered within their folder.
- Export a transparent PNG or a ZIP of aligned slide layers. Place the base on a slide, then reveal one series at a time. New plots use larger labels.
- Choose Auto, Performance, Quality or Custom rendering for consecutive time plots. Dense voltage and charge-balance overviews retain more peaks and dips, and zooming into voltage starts loading finer detail during the transition.
- Switch between Iris and Inset in the power menu. Analysis tabs stay in reach while you scroll, and Back to top returns you to the plot.
- Open the Tide tour in What's new to try cycle shading, AI connections, import and slide figures. The new startup animation respects your reduced-motion setting.

### Bug fixes

- Returning to a launch that paused in the background resumes the database check. If the local service is still unavailable, you can retry from the startup screen.
- Cycles can show elapsed duration for eligible BioLogic GCPL cycles recorded without calendar timestamps. Nearly constant charge and discharge times have readable axes. Calculated discharge-energy details explain how a brief voltage dip contributes to the total.
- Plots and exported PNGs keep full legend names and honor the chosen alignment, spacing and wrapping. Voltage traces keep a steady brightness as zoom detail arrives.
- On Windows, setup stays visible during interactive upgrades. Scrolling past either end of the Cells table keeps the window frame in place.

## 0.29.0-alpha.94 - 2026-12-13

- Refine the frosted window frame in both themes and keep the active analysis tab accent at the bottom during tab switches.

## 0.29.0-alpha.93 - 2026-12-13

- Frost analysis tabs blend into the active page, with a colored underline in light mode. The outer frame is darker in dark mode and has a more visible frosted finish in light mode.
- Keep the frame still when scrolling past the first or last cell and the workspace border visible alongside sticky controls.

## 0.29.0-alpha.92 - 2026-12-13

- Add soft, borderless window button highlights, separate the open analysis tabs from the frame and make the matte finish more visible in both themes.

## 0.29.0-alpha.91 - 2026-12-13

- Give Iris and Inset a softer matte frame. Restore scrollbar colors, the lower table edge and the fade beside Actions in packaged builds. Keep setup visible during upgrades.

## 0.29.0-alpha.90 - 2026-12-13

- Choose Iris or Inset from the power menu. Cell previews clear when scrolling, and interactive setup restores its window after removing an older installation.

## 0.29.0-alpha.89 - 2026-12-13

- Keep the Cell Database visible behind a lighter What’s new panel. Soften scrollbars, remove stray sidebar arrows and request rounded, borderless windows on Windows 11.

## 0.29.0-alpha.88 - 2026-12-12

- Open What’s new to try examples of AI connections, plot navigation, cycle shading, importing and presentation figures. See measured performance gains and finish with grouped bug fixes.

## 0.29.0-alpha.87 - 2026-12-12

- The page scrollbar now starts below the fixed app controls. The desktop divider fades toward the logo. Library controls and analysis tabs stay pinned below the header.
- When a cycle selection fills a short window, you can scroll through the point inspector without its controls getting stuck above the window.

## 0.29.0-alpha.86 - 2026-12-12

### New features

- A taller desktop title bar separates window controls from app actions. Scrollbars follow the channel color.
- Time plots can adapt to your computer. Choose Auto, Performance, Quality or Custom in plot settings.

### Bug fixes

- Dense voltage and charge balance overviews retain more cycle peaks and dips. Zooming into a voltage trace starts fetching detail during the transition.

## 0.29.0-alpha.85 - 2026-12-12

### Bug fixes

- See full series names in the plot and exported image. Legends use the available width, follow the chosen layout and match the wrapping in Current view at each app zoom level.

## 0.29.0-alpha.84 - 2026-12-12

- Export transparent PNGs or a set of aligned slide layers. New plots use larger labels and provide legend alignment, wrapping, spacing and overflow options.

## 0.29.0-alpha.83 - 2026-12-12

### New features

- A gently moving wave fades into your library at startup. The screen respects your theme and reduced motion preference.
- Import and open an analysis from the final review step. Keep analysis tabs in reach and return to the plot when scrolled down.

### Bug fixes

- Recover paused startup checks, show observed cycle durations for verified GCPL data without dates and keep nearly constant time axes readable.

## 0.29.0-alpha.82 - 2026-12-11

### Bug fixes

- **Faster checks before each release.** The automated checks every change must pass now run in well under half the time and no longer fail at random when the computer is busy, so fixes reach releases sooner. Nothing in the app itself changes.

## 0.29.0-alpha.81 - 2026-12-11

### Bug fixes

- **Pattern searches on a busy PC.** A file-search pattern no longer fails with "exceeded three seconds" just because the computer was slow to start the search. The three-second limit now counts only the pattern matching itself, so runaway patterns are still stopped; if the search cannot start at all, the message says so.
- **Time/capacity plot no longer disappears.** Since 0.29.0-alpha.80 the Time/capacity plot could vanish, leaving only the background, when the page was zoomed (Ctrl + +) or when a double-click opened the Style panel. It now keeps its size through any resize.

## 0.29.0-alpha.80 - 2026-12-10

### New features

- **Live panning and wheel zoom.** Plots move with the pointer while you pan (Shift + drag, or the Pan tool), the mouse wheel zooms where the pointer is (over an axis it zooms only that axis), and Alt + drag pans along one axis. Small previews zoom with Ctrl + wheel, so the page still scrolls.
- **One simpler plot toolbar.** Every analysis plot has the same toolbar: Zoom, Pan, Zoom in, Zoom out, Fit to data and Back to my axis ranges, then the plot's own buttons.
- **Double-click to edit.** Double-click a plot's title, an axis, the legend, a series or a reference line to open its setting. A double-click on empty plot area still resets the zoom.
- **Folders in Analysis samples.** Group samples into folders, drag samples and folders into any order, and show or hide a whole folder at once. Search, selection and bulk actions work on every tab, and the samples header fits on one row with a search button and an order menu. Long sample lists open and search much faster.
- **Cell adder columns.** Choose which details the Cell adder lists (such as active mass, nominal capacity, instrument, channel, barcode, test start, folder or notes), including a new Added column showing when each Cell entered the library.
- **New analysis from the Cell Database.** Create an analysis from the selected Cells and open it in one step.
- **BioLogic CV current.** The Time/Capacity voltage/current plot of BioLogic GCPL files shows the current during constant-voltage holds, computed from the instrument's charge increments and labelled as such. It is for display and export only and changes no cycle, step, DCIR, chargeability or rate result.
- **Online-only cloud files.** OneDrive and SharePoint files stored online only are marked with a cloud and are never downloaded silently by browsing, file search, previews, source checks, folder tracking or the AI connection; importing or previewing one asks first and shows the download size, unless Download without asking is turned on in Settings → File search.
- **Load cells.** A Forward button beside Back, a path that keeps its end visible, Shift+click range selection of folders and review cards, Remove duplicates and Remove conflicting files with Undo, and a refresh button on Quick access.
- **Files that need attention.** Settings → File search lists the files that are not fully indexed, grouped by reason, with Retry where it can help; damaged or unsupported files are listed apart and no longer count as needing attention.

### Improvements

- **Check and update is much faster**, especially on network shares: each changed file is read once, unchanged files are skipped by size and date, files are updated while the next ones are still copying (on mains power, when the computer is otherwise idle), and a grown Neware file reprocesses only its new records with exactly the same result as a full rebuild. On a simulated library of 72 growing network files it took 38 s instead of 214 s. A Check and update started while the automatic check runs takes over from it instead of running alongside it.
- **Network imports and indexing are faster**: checking network files after Continue costs fewer round trips and runs 64 files at a time, and file search reads Excel workbooks and Neware `.ndax` details with fewer requests.
- **Saved-plot thumbnails and portable images** are made several times faster, whatever the plot style, and look the same. The previous thumbnail stays in place while a new one is drawn, and the Analysis Database hover preview is made the first time you hover a plot.
- Opening an analysis on a network share checks each source file once instead of once per plot.
- The analysis header shows one plain notice per kind (for example source files that can't be found) instead of one badge per source.

### Bug fixes

- Load cells opens at once, even when the last folder used is on an unreachable drive or share; it shows the default folder, names the unreachable path and offers Retry, and it never opens on a red error.
- Load cells stays responsive with folders of thousands of files, no longer flashes the previous folder's files or shows Excel and text files that then vanish, keeps separate selections for This folder and Search indexed locations, and no longer checks files again after Continue. The address bar no longer lags while typing.
- While Cells are being registered, Import and Back are disabled and Cancel becomes Close; afterwards the Cell Database offers Show imported Cells instead of jumping to another page.
- The Load cells preview of older Neware `.ndax` files appears at once.
- Check and update no longer says a skipped file "matches the registered checksum", and a check copy held for over an hour no longer makes an update fail.
- A source marked offline while its drive was briefly unreachable returns to online once found.
- File search indexing no longer occasionally stops when a header reader exits right after finishing a file.
- Fixed layout differences in the installed app, including scrollbars covering Load cells content and Cell Database rows running under the Actions column. What's new appears only at startup.

## 0.29.0-alpha.79 - 2026-12-10

- Saved-plot thumbnails are drawn faster: they are stored as PNG and the Analysis Database hover preview is made the first time you hover a plot. While a thumbnail is redrawn, the previous one stays in place, greyed and gently fading, until the new one replaces it.

## 0.29.0-alpha.78 - 2026-12-10

### Fixes

- Check and update no longer says a file "matches the registered checksum" when it skipped the file because its size and date had not changed; it now says the file was not read. A recorded size and date that do not belong to the registered file no longer let a file be skipped.
- An update from a check copy held for over an hour no longer fails because the copy was cleaned up meanwhile.

## 0.29.0-alpha.77 - 2026-12-10

### Improvements

- Saved-plot thumbnails and portable images of plots drawn as lines and points, or with points of different sizes or colours, are now made as fast as those of points alone, and look the same. For 12 Cycles plots drawn as lines and points this took 7 s instead of 18 s. This works the same for every file format and plot type.

## 0.29.0-alpha.76 - 2026-12-10

### Improvements

- Updating a Neware test file that has grown since the last check is faster: only the newest cycle and the new records are processed again, and the earlier part is taken from the previous update. The result is exactly the same as a full rebuild, and anything that does not match (an earlier record changed, a new app version, another format) still rebuilds the whole file. For a test file that grew by a tenth, rebuilding its cached data took 42 % less time on a 71,000-record file and 56 % less on a 570,000-record file, from the second update after an upgrade on. This is one part of Check and update; copying and checking the file take as long as before, so the whole Check and update gains less.

## 0.29.0-alpha.75 - 2026-12-10

### Improvements

- Check and update is faster again: a changed file is updated as soon as it has been copied, while the next files are still being copied (only on mains power, outside energy saving, with the computer otherwise idle), and each changed network file is asked about 4 times instead of 6. On the simulated library of 72 growing test files it took 38 s instead of 54 s, with the same processor time.
- A Check and update of the whole library started while the automatic check is running now takes over from it instead of running alongside it, so the two no longer update the same files. The automatic check then runs again once yours has finished, so its retries of still-growing files are not lost. While it waits for the automatic check to stop, the message says so, and Activity shows the automatic check stopping.
- Saved-plot thumbnails and portable images are made about four times faster and look the same. On mains power with the computer idle, the next plot starts at once instead of after a 2 s pause.
- Opening an analysis on a network share is faster: its plots share one check of each source file instead of checking every file once per plot.

## 0.29.0-alpha.74 - 2026-12-10

### Improvements

- Check and update is much faster for files on a network share. Each changed file is now read from the share once instead of four times, and the saved plots of the affected analyses are queued for refreshing once per update instead of once per file. On a simulated library of 72 growing test files in 3 analyses, Check and update took 54 s instead of 214 s, using a third less processor time (81 s when the files were written in the 5 minutes before the check, which are read twice).
- Check and update and Check sources no longer read files whose size and date have not changed since the last check, as automatic checks already did.

## 0.29.0-alpha.73 - 2026-12-09

### Improvements

- Load cells: checking network files after Continue is faster. Each file now costs one network round trip fewer, and 64 files are checked at a time instead of 16. On small files on a company share, the check took 45–64% less time. Previews and file details in the first two steps, and registering the Cells, use the same faster open; the quick preview opens each file once instead of twice.

## 0.29.0-alpha.72 - 2026-12-08

### New features

- BioLogic GCPL: the current panel of the Time/Capacity voltage/current plot now shows the current during constant-voltage holds, computed as the interval average from the instrument's charge increments (ΔQ/Δt) and labelled as such. It is for display and export only; no cycle, step, DCIR, chargeability or rate result uses it. Cells already imported gain it after their cache is rebuilt. EC-Lab comparison is pending.
- Load cells: a Forward button beside Back, the path keeps its end visible when space is short, and editing starts with the caret at the end.
- Load cells: Shift+click selects a range of folders as well as files, and of the import review cards; a refresh button on Quick access looks again for drives and shortcuts.

### Improvements

- The analysis header shows one plain notice per kind ("2 Cells use source files that can't be found. Plots use saved data.") instead of one badge per source, with the affected Cells and paths on click.
- Files not fully indexed: damaged or unsupported files have their own group without Retry and no longer count as "Some files need attention".
- Online-only OneDrive files are no longer downloaded silently by folder tracking or the AI connection: folder tracking shows them as waiting with their size and adds them once they are downloaded in OneDrive, and the AI tools refuse them with their size unless Download without asking is on.

### Fixes

- A source marked offline while its drive was briefly unreachable returns to online once found, and complete Cells' offline sources are rechecked.
- Typing and deleting in the Load cells address bar no longer lag.
- Opening an analysis no longer logs a React "update while rendering" warning.
- Removing an import review card keeps keyboard focus in the list; file checkboxes are named after their files; information notices no longer share the online-only blue; Quick access shows a placeholder on a cold open.

## 0.29.0-alpha.71 - 2026-12-08

### New features

- Cell Database: **New analysis** creates an analysis from the selected Cells and opens it. The name is prefilled, and the dialog says when selected replicate groups are left out.
- Import review: **Remove duplicates** and **Remove conflicting files** remove every such file in one click, with Undo. A copy of another staged file is labelled "Duplicate of …".
- Settings → File search: "Some files need attention" opens a list of the files that are not fully indexed, grouped by reason, with **Retry** where it can help.
- OneDrive and SharePoint files stored online only are marked with a cloud and labelled "Online only". Browsing, file search indexing, previews and source checks no longer download them; importing or previewing one asks first and shows the size to download, unless **Download without asking** is turned on in Settings → File search.

### Bug fixes

- While Cells are being registered, **Import** and **Back** are disabled, and **Cancel** becomes **Close**, which says that registration keeps running.
- After an import, the Cell Database no longer jumps to a page showing only the last few Cells; it says which page the imported Cells are on, with **Show imported Cells**.
- Load cells opens at once when the last folder used is on an unreachable drive or share: after at most 3 seconds it shows the default folder, names the unreachable path, and offers **Retry**.
- The first click on **Load cells** opens the dialog at once with a loading indicator instead of appearing to do nothing.
- Opening a folder in Load cells no longer briefly shows the previous folder's files; a slow folder shows "Opening …" until its own files arrive.
- A name conflict during import says which staged file collides with which existing Cell.
- In Load cells, **This folder** and **Search indexed locations** keep separate selections, and **Continue** imports the selection of the tab you are on.
- The Load cells preview of an older-format Neware `.ndax` (NDC version 2) appears at once instead of waiting until the file has been prepared, and a file still being prepared no longer shows "Voltage preview unavailable" first.
- Load cells never opens on a red "This folder couldn't be opened": if the folder it opens by itself cannot be listed, it shows the default folder with a notice and **Retry**, and if the app's backend does not answer at first, it tries again.
- **Review selection** only finds the files in the selected folders, with a running count, and says how many Excel and other files are checked when you continue; the check then runs once. On a network folder of about 2,000 files the panel took over 2 minutes and Continue checked everything again.
- A file whose size and modification time have not changed is not checked again while the app runs.
- In Load cells, Excel, CSV and text files no longer appear and then vanish when they turn out not to be cycling data: they appear once checked, and the list says how many it is checking and how many were left out.
- While Load cells is busy, its button reads **Stop**; stopping keeps the dialog open. What's new now appears only at startup, never after you close another dialog.
- Fixed layout differences in the installed app caused by the order of its stylesheets, including the What's new header's missing padding.
- Load cells stays responsive after selecting a folder of thousands of files; before, it became sluggish until it was closed and reopened.
- When some files are excluded as unreadable, **Continue** with the remaining files no longer checks them all again.
- Scrollbars in Load cells no longer cover table rows, fields or buttons; the cell details panel wraps its fields instead of scrolling sideways.
- In the Cell Database, row content fades out before the pinned Actions column instead of being cut off under it.
- File search indexing no longer occasionally stops when a header reader exits right after finishing a file.

## 0.29.0-alpha.70 - 2026-12-08

### Bug fixes

- File search indexing opens each Excel workbook at most twice instead of up to five times; on the measured network share each avoided open saved about 60 ms. The results are unchanged.
- Reading the details of a Neware .ndax file takes two read requests instead of four; the details are unchanged.

## 0.29.0-alpha.69 - 2026-12-06

### New features

- Connect an AI client (such as Codex) through the Model Context Protocol in Settings → AI connection (off by default). It can find and inspect Cells, read saved analyses, calculate every analysis family's values exactly as the app shows them, and draw figures with the app's own plot builders. With your permission it can save and change analyses, file them in folders, create replicate groups, rename Cells, export to Downloads and import sources; every permission is asked in the AI client, and deleting an analysis is always asked.
- Activity Center → AI activity lists the assistant's tasks and connected sessions: watch a task live, comment, take it over and hand it back, open a copy as your own analysis, or revoke a session.
- Saved plots: the list scrolls and can be filtered; select several plots to delete them, export them as PNG, SVG or PDF in one ZIP, or copy a style to them with Undo. Style presets can apply only part of a style.

### Bug fixes

- Importing from a network share is much faster: files are checked in parallel and read over the network once, the copy made while checking is reused when confirming and when preparing caches, and cache preparation uses more cores. On a real share, a 283-file import took about 3 minutes instead of almost 9.
- Checking source headers in the file search index is much faster, especially on network locations, and the search list's refresh no longer holds indexing back. Indexed results are unchanged.
- The Cell Database and the analysis sample picker open faster on large libraries, and unused space in the library file is reclaimed at startup when it is large.
- Settings → Cache warns when the data folder path is too long for cache files under the Windows path limit.
- Very large PNG exports say when the size is too large instead of saving an empty file; large Time/Capacity PNGs stay sharp; a 1000-pixel export is exactly 1000 pixels wide.
- The analysis editor no longer silently overwrites an analysis changed elsewhere; it reloads it and says so.
- The local CellXplorer API accepts browser requests only from the app itself, not from other websites.

## 0.29.0-alpha.68 - 2026-12-06

### Bug fixes

- Importing from a network share no longer downloads each file a second time when the import is confirmed: the copy made while the files were checked is used, as long as the file has not changed since and was not still being written. Confirming an import also looks up each folder on the share once instead of each file, and preparing the imported files' caches uses more of the computer's cores when the files are already local.

## 0.29.0-alpha.67 - 2026-12-06

### Bug fixes

- Building the caches of files imported from a network share no longer reads each file over the network again: the copy made while the files are checked during import is parsed instead. In a model of a typical share, the cache build for 50 files takes about 10 seconds instead of 17.
- The sample picker in the analysis editor opens faster: it no longer reads each source's full header to show its technique, and it no longer waits for a network share to report when each Cell's last file changed; the last known time is shown and refreshed in the background.

## 0.29.0-alpha.66 - 2026-12-06

### Bug fixes

- Importing from a network share is much faster: files are checked in parallel, each file is read over the network once for its cache instead of twice, BioLogic `.mpr` files are read once while they are checked instead of three times, and nothing is re-read while the library is being written. In a model of a typical share, 50 files now import in about 26 seconds instead of 108. The checks that stop a file changed during import are unchanged.
- The Cell Database opens faster on large libraries: the list no longer reads each source's full header, and unused space in the library file is reclaimed at startup when it is large.
- Settings → Cache warns when the data folder path is so long that cache files would pass the Windows path limit, and says how short it must be.

## 0.29.0-alpha.65 - 2026-12-06

### Bug fixes

- Checking source headers on network locations is faster again: each background reader now reads several files at once, so a folder of about 1,350 Neware files is checked in about half a minute instead of over a minute and a half. A file that stops responding or crashes a reader is still the only one marked unreadable. Indexed results are unchanged.

## 0.29.0-alpha.64 - 2026-12-06

### Bug fixes

- Checking source headers in the file search index is much faster, especially on network locations: the search list's automatic refresh no longer holds indexing back, header readers stay ready through short pauses instead of restarting, and results are saved in small batches without letting the index's temporary log grow. Indexed results are unchanged.

## 0.29.0-alpha.63 - 2026-12-06

### New features

- Connect an AI client (such as Codex) to CellXplorer through the Model Context Protocol: turn it on in Settings → AI connection (off by default). The installed app gives a ready-to-paste client setup for each channel, and each connection reaches only the library of its own channel.
- The AI client can find cells and replicate groups (by name or metadata), browse folders, read saved analyses and their plots, and calculate the values of every analysis family (Cycles, Time/Capacity with dQ/dV, Steps, DCIR, Chargeability and Rate capability) exactly as the app shows them, including replicate means, cycle-life metrics, group comparisons and explanations of each quantity.
- The open app draws the AI client's figures (PNG, SVG or PDF) in the background with its own plot builders and styles, without changing what you see. Log axes and a plot title are now also available in the app's own Axes style section.
- Activity Center → AI activity lists the assistant's tasks: watch one live, comment on it, take it over and hand it back, or open a copy as your own analysis. Connected sessions are listed there with what you allowed them and a Revoke button.
- When you allow it in Settings → AI connection (Allow, Ask or Off for creating, changing and task work), the AI client can save a new analysis, add plots to or update an existing one, file analyses in folders, create replicate groups, rename cells, export values, figures and portable reports to Downloads, import source files and continuations, and use the file search index. Deleting an analysis (never cells or source data) is always asked.
- Every permission question is asked in the AI client itself (Allow once, Allow for this session, or Deny; deletions: Allow once or Deny), never in CellXplorer. A connection that cannot show the question is refused and nothing runs.

### Fixes

- A 1000-pixel PNG export is now exactly 1000 pixels wide (it could be one pixel short).
- The analysis editor no longer silently overwrites an analysis that was changed elsewhere; it reloads it and says so.

### Security

- The local CellXplorer API now accepts browser requests only from the app itself, not from other websites.

## 0.29.0-alpha.62 - 2026-12-03

### New features

- The Saved plots list now shows about four plots and scrolls, with a name filter once a tab has more than eight plots. "Save new plot" is now "Save as new plot".
- Select several saved plots with the checkboxes (Shift-click selects a range) to delete them together, export them as images or apply a style to them. The actions appear in the Saved plots header, and its checkbox selects all plots or clears the selection.
- Export the selected plots as PNG, SVG or PDF in one go, with one set of settings or each plot's own; several images are saved as one ZIP file.
- Choose what a style preset applies, such as only text sizes or only axes and frame. By default it applies the same as before.
- Copy a style from a preset or from the open plot to the selected plots, with Undo.

### Bug fixes

- Very large PNG exports no longer save an empty file: the export now says the size is too large and gives the largest width that works.
- Large PNG exports of Time/Capacity plots have sharp lines instead of soft ones.
- When the batch image export cannot preview or export a plot, it now says why (for example a server error, or an Estimated SOC plot without an SOC calibration) instead of "nothing to draw", and it falls back to vector drawing if WebGL cannot draw the image.

## 0.29.0-alpha.61 - 2026-12-03

### New features

- Keep each sample's default colour when you hide, show or reorder other samples. In Cycles and Time/Capacity, removing a sample also leaves the others alone, and both use the same colour for the same sample.
- Name Time/Capacity replicate groups in Series appearance and show when a rule colours only some of their Cells.
- Fade plots in when they first open. Reduce motion in your system settings to turn it off.
- Show DCIR in Ω as well as mΩ.
- Image exports of Time/Capacity plots use the full recorded data for the shown range, not the on-screen sample.
- Data exports can keep only every Nth row for a lighter file. All rows are kept by default.
- The "how is this plot calculated" button sits next to the plot subtitle, and its equations are typeset.

### Bug fixes

- The charge balance of BioLogic MB files no longer stops at the first change of operation. It ends only at a real gap, such as an impedance measurement, and the plot marks where it ends. BioLogic files are read again once after updating, so their Cells take longer to open the first time.
- Removing a cell from a plot resets automatic axes to the remaining cells. Hiding a cell refits automatic axes without losing your zoom.
- Zooming in after using Plotly's autoscale loads finer data again.
- The notices about cycles outside the shown window close when you click elsewhere or press Escape.
- Open new Time/Capacity plots directly on the latest 30 cycles, without first drawing cycles 1–3, and open plots with less delay.
- Show the colours and opacity the plot actually draws in Series appearance, and keep the preview, thumbnails and portable figures in step with the plot when something is hidden.
- Draw coulombic efficiency of replicate members in their group's colour. Some plots with hidden samples, mixed Cells and groups, a separate CE palette, undrawn lines or deleted Cells get different default colours. Colours you chose never change.
- List only the lines a C-rate plot draws, and draw the rate-capability asymmetry lines, which were missing.
- Files that no longer belong to a cell can be selected and imported again, including BioLogic files retained after a cell was removed.
- Stop background worker processes when the app is closed unexpectedly, so they no longer keep running and using memory.

## 0.29.0-alpha.60 - 2026-12-02

### New features

- Show DCIR in Ω as well as mΩ.
- Image exports of Time/Capacity plots now use the full recorded data for the shown range, not the on-screen sample.
- Data exports can keep only every Nth row for a lighter file. All rows are kept by default.
- The "how is this plot calculated" button now sits next to the plot subtitle, and its equations are typeset.

### Bug fixes

- The charge balance of BioLogic MB files no longer stops at the first change of operation. It now ends only at a real gap, such as an impedance measurement, and the plot marks where it ends.
- Removing a cell from a plot now resets automatic axes to the remaining cells. Hiding a cell refits automatic axes without losing your zoom.
- Zooming in after using Plotly's autoscale loads finer data again.
- The notices about cycles outside the shown window now close when you click elsewhere or press Escape.

## 0.29.0-alpha.59 - 2026-12-02

### Bug fixes

- Stop background worker processes when the app is closed unexpectedly, so they no longer keep running and using memory.

## 0.29.0-alpha.58 - 2026-12-02

- Files that no longer belong to a cell can be selected and imported again, including BioLogic files retained after a cell was removed.

## 0.29.0-alpha.57 - 2026-12-02

### New features

- Fade plots in when they first open. Reduce motion in your system settings to turn it off.

### Bug fixes

- Open new Time/Capacity plots directly on the latest 30 cycles, without first drawing cycles 1–3.
- Open plots with less delay: thumbnails of new drafts are built once the plot is on screen, and graphics are prepared shortly after the app starts.

## 0.29.0-alpha.56 - 2026-12-02

### New features

- Keep each sample's default colour when you hide, show or reorder other samples. In Cycles and Time/Capacity, removing a sample also leaves the others alone, and both use the same colour for the same sample.
- Name Time/Capacity replicate groups in Series appearance and show when a rule colours only some of their Cells.

### Bug fixes

- Show the colours and opacity the plot actually draws in Series appearance, and keep the preview, thumbnails and portable figures in step with the plot when something is hidden.
- Draw coulombic efficiency of replicate members in their group's colour. Some plots with hidden samples, mixed Cells and groups, a separate CE palette, undrawn lines or deleted Cells get different default colours. Colours you chose never change.
- List only the lines a C-rate plot draws, and draw the rate-capability asymmetry lines, which were missing.

## 0.29.0-alpha.55 - 2026-12-01

### Bug fixes

- Fix blank Time/Capacity plots, including voltage vs time, when cycle Shades are off. This affected Alpha.54 only; saved data and analyses were not changed.

## 0.29.0-alpha.54 - 2026-11-30

### New features

- Give every counted cycle its own exact Time/Capacity shade across the full selected Cell range. Use a pale-to-intense fade in the series colour or custom two-colour endpoints, with linear, early or late emphasis.
- Adjust the gradient's low and high bounds and midpoint with draggable handles, keyboard controls or exact inputs. Inspect colour hex values and opacity at each point, and sample the result with Preview at without changing the plot.

### Bug fixes

- Preserve individual cycle shades after zooming, closing the appearance editor and exporting PNGs, including the plot camera export.
- Keep Series appearance open when Escape cancels an exact shade-value edit.

## 0.29.0-alpha.53 - 2026-11-30

### New features

- Give each counted cycle its own Time/Capacity shade. Start with a pale-to-intense fade in the series colour and use linear, early or late emphasis across the full cycle range.

## 0.29.0-alpha.52 - 2026-11-29

### New features

- Track charge balance across a Cell's recorded history, or estimate SOC from a starting percentage and measured capacity or active-mass calibration. Show aligned voltage and recorded current with independent appearance and visibility.
- Shade Time/Capacity lines and markers by aligned measurements, cycle number, estimated SOC, half-cycle capacity or total throughput. Use continuous gradients or fixed intervals with shared scales and per-series overrides.
- Review selected import files by folder, expand nested selections and remove individual files before continuing. Show the owning Cells for already registered files and keep reading-mode help close to the relevant controls.
- Open new voltage plots and Add sample previews on the latest 30 available cycles.

### Bug fixes

- Preserve BioLogic programmed cycles, detect measured pairs in separate unlabelled runs, and keep cycle numbering consistent between Cycles and Time/Capacity. Prefer recorded characteristic mass for new BioLogic Cells.
- Keep continued recordings with independent clocks in source order. Preserve uncounted measurements, short restarts, partial final cycles and numbered source boundaries in previews and analyses.
- Align mirrored discharge curves with their paired charge on time and capacity axes, including negative endpoints. Require measured half-cycle polarity for overlap; unverified recordings retain their voltage timeline in Continuous time.
- Support deeply nested Windows and network paths. Speed up continued-cell previews, reuse verified source inspections and update cycle ranges locally when complete preview data is available.
- Keep plots visible during saved-plot and preview switches, preserve edits saved during a switch, and wait for SOC calibration before drawing that Cell's series.
- Keep successive imports closing correctly, align picker warnings, place source diagnostics outside graphs, and prevent replicate names or action buttons from being clipped. Use channel-specific startup branding.
- Reduce full-record Time/Capacity memory allocations. Add cross-format reference checks for plotted coordinates, cycle colours and export values.

## 0.29.0-alpha.51 - 2026-11-29

### Bug fixes

- Time/Capacity overlap now requires a measured half-cycle. Recordings with unverified polarity keep their voltage timeline in Continuous time.

## 0.29.0-alpha.50 - 2026-11-29

- Align mirrored discharges to their paired charge on time and capacity axes, including negative endpoints. Add cross-format reference verification and an offline evidence report.

## 0.29.0-alpha.49 - 2026-11-29

- Fix half-cycle overlap and cycle-number Shades in Time/Capacity. Lock base colour and opacity while Shades is enabled.

## 0.29.0-alpha.48 - 2026-11-29

- Time/Capacity series can shade lines and markers by an aligned measurement, estimated SOC, half-cycle capacity or total charge throughput. Choose continuous or fixed intervals with shared colour and opacity scales and per-series overrides.

## 0.29.0-alpha.47 - 2026-11-29

### New features

- Add sample and new Time/Capacity voltage plots open on the last 30 available cycles. The window selector also offers 30 cycles.

## 0.29.0-alpha.46 - 2026-11-28

### Bug fixes

- Add sample includes cycles detected from measured current when previewing a continued Cell and accepts the full cycle range.
- Switching saved plots and preview tabs keeps the graph in place while data loads. Saving edits while switching preserves the updated plot.
- Estimated SOC waits for calibration before drawing voltage or current. SOC, voltage and current can each have their own line style, visibility and legend entry.

## 0.29.0-alpha.45 - 2026-11-28

### New features

- Show recorded current below charge balance or estimated SOC on the same time or throughput axis.

### Bug fixes

- Keep uncounted measurements inside charge-balance cycle windows and preserve their position on the full Cell trajectory.

## 0.29.0-alpha.44 - 2026-11-28

### Bug fixes

- Preserve uncounted recordings in voltage windows, keep rapid range edits responsive, and open new Time/Capacity plots on the latest completed cycles.
- Reuse verified BioLogic inspection results when selecting the same network files again.

## 0.29.0-alpha.43 - 2026-11-28

### Bug fixes

- Speed up continued-cell previews on network drives and update cycle ranges locally when all measured cycle points are available.

## 0.29.0-alpha.42 - 2026-11-28

### Bug fixes

- Restore numbered file boundaries in combined import previews and open multi-file voltage plots on the full source chain.

## 0.29.0-alpha.41 - 2026-11-28

### New features

- Follow recorded charge balance in mAh across cycles in Time/Capacity, or estimate SOC from a starting percentage and a measured capacity or initial active mass for each Cell.

## 0.29.0-alpha.40 - 2026-11-28

### New features

- Expand selected folders in Review selection and remove individual files before continuing with the reviewed selection.

## 0.29.0-alpha.39 - 2026-11-28

### Bug fixes

- Align warning icons and filenames in the import picker, including rows without a warning.

## 0.29.0-alpha.38 - 2026-11-28

### New features

- Review selection has a primary Close button. MPR reading help is beside the mode switch, and registered files identify their containing cells on hover or click.

## 0.29.0-alpha.37 - 2026-11-28

- Review selected files by folder from the bottom of the file list. File picker instructions are available from the help button.

## 0.29.0-alpha.36 - 2026-11-28

- The file picker now screens and opens cycling files in deeply nested Windows folders and network shares, including continued-cell imports.

## 0.29.0-alpha.35 - 2026-11-28

- Time / capacity uses the same cycle numbers as Cycles after a BioLogic restart. Both views explain the pairing options in a compact help popup.
- Analysis graphs show source notes above the tabs. Open the note to see what the measurement file supports.

## 0.29.0-alpha.34 - 2026-11-28

- Standard BioLogic cycle plots keep programmed cycles and detect complete charge and discharge pairs in separate runs that lack cycle labels.

## 0.29.0-alpha.33 - 2026-11-28

- New BioLogic cells prefer the recorded characteristic mass. Continued-cell previews and cycle plots can detect charge/discharge pairs from measured current and explain an omitted initial discharge.

## 0.29.0-alpha.32 - 2026-11-28

### Bug fixes

- Time/Capacity keeps uncounted measurements in acquisition order, including a final partial cycle and short restarts between cycling runs.

## 0.29.0-alpha.31 - 2026-11-28

### Bug fixes

- Continued cells place BioLogic recordings with independent clocks in source order, including analyses saved with an older reader.

## 0.29.0-alpha.30 - 2026-11-28

### Bug fixes

- Close the import dialog automatically after successive imports from the same Cell Database screen.

## 0.29.0-alpha.29 - 2026-11-25

### Bug fixes

- Read verified Maccor 4608 standby interruptions and same-step stop/resume recordings. Preserve measured capacity counters and show acquisition gaps at resumed samples.
- Speed up native Maccor 4608 imports with block-based decoding of current ranges and operating modes.
- Avoid duplicate parsing by sharing the cycling-data cache build between the file picker and import preview. Both views continue to verify their source checksum.
- Read classic BioLogic MB recordings with control and energy columns, retaining measured charge across restarts with a delayed half-cycle counter.

## 0.29.0-alpha.28 - 2026-11-25

### Bug fixes

- BioLogic MB cycling recordings with control and energy columns now import and retain measured charge across restarts with a delayed half-cycle counter.

## 0.29.0-alpha.27 - 2026-11-23

### Bug fixes

- Speed up imports by sharing the cycling-data cache build between the file picker and the import preview. Both views continue to verify the source checksum.

## 0.29.0-alpha.26 - 2026-11-23

### Bug fixes

- Speed up native Maccor 4608 imports by decoding current ranges and operating modes in numeric blocks.

## 0.29.0-alpha.25 - 2026-11-23

### Bug fixes

- Read verified Maccor 4608 standby interruptions and same-step stop/resume recordings. Retain measured counters and show acquisition breaks at resumed samples.

## 0.29.0-alpha.24 - 2026-11-23

### New features

- Import supported Maccor record exports from text, CSV and structured Excel, plus verified native Maccor 4608 numbered channel files. Retain voltage, signed current, capacity, complete cycles and partial measurements within each reader's supported layouts.
- Support verified Maccor linear and discharge-first programs, explicit cycle advances, linked recordings, subroutines and the observed 50 A instrument profile. Preserve restart boundaries and omit terminal control snapshots from measurements.
- Use explicitly labelled Maccor active masses for normalization. Otherwise use a common positive SCap value in grams as the source default, with import and Cell-edit overrides and a restore-default action. Existing stored source metadata gains the same default while Cell overrides are preserved.
- Inspect network-folder imports concurrently, show discovery, verification and registration progress, and cancel pending work or long file reads.
- Enable source monitoring and automatic source updates by default when no explicit preference is stored. Update the What's New cards with Maccor imports, analysis controls and import-workflow examples.

### Bug fixes

- Exclude Maccor files containing only stop snapshots from discovery and import while retaining sampled linked recordings and their acquisition gaps.
- Preserve instrument time order for partial Maccor cycles, and leave CV-specific quantities unavailable when the source does not establish CV mode.
- Resolve supported source formats consistently across import, search, cache identity, source monitoring and folder tracking.

## 0.29.0-alpha.23 - 2026-11-23

### New features

- Maccor imports use SCap in grams as the default active-material mass when the source has no labelled mass. You can change the mass during import or in Cell editing, then restore the source default. Existing library records with stored SCap values gain the same default.

## 0.29.0-alpha.22 - 2026-11-23

### New features

- Maccor imports use explicitly labelled active-material masses for normalization. Unitless SCap values are available in import review and Cell editing with a choice of grams or milligrams.

### Bug fixes

- Exclude Maccor channel files containing only stop snapshots from discovery and import. Linked recordings with sampled cycling data retain their restart breaks.

## 0.29.0-alpha.21 - 2026-11-23

### New features

- Folder imports on network shares use concurrent inspection and report progress through discovery, verification and registration. Cancel stops pending work and interrupts long file reads.
- Enable source monitoring and automatic updates by default for libraries without an explicit preference. The new release cards demonstrate Maccor imports, analysis controls and the import workflow.

## 0.29.0-alpha.20 - 2026-11-22

### New features

- Import Maccor record exports from text, CSV and Excel, including voltage and current against time. Read linked channel sections, subroutines and the verified 50 A instrument profile.

## 0.29.0-alpha.19 - 2026-11-22

### New features

- Read Maccor 4608 rest and one-direction tests, linear cycling sequences, discharge-first loops, and programs with explicit cycle advances. Preserve partial measurements in plots.

## 0.29.0-alpha.18 - 2026-11-22

### New features

- Import native Maccor 4608 numbered channel files for charge-first cycling tests, with voltage, current, capacity and complete-cycle summaries.

## 0.29.0-alpha.17 - 2026-11-22

### New features

- Import Maccor tab-separated cycling records and plot signed current, voltage and capacity, including measurements from interrupted or incomplete cycles.

## 0.29.0-alpha.16 - 2026-11-22

### New features

- Show an inline notice on cycle-aligned Time / capacity plots when selected cells only have data in earlier cycles outside the current view, with a one-click action to jump to their cycle range.
- Screen folder imports upfront across multiple CPU cores with a determinate progress bar, automatically opening readable BioLogic .mpr recordings in Permissive mode by default and summarizing skipped unsupported or already-imported files.

### Bug fixes

- Reduce the Windows installer size by ~37% (from ~87 MB to ~55 MB) at full scientific parity by switching NSIS packaging to solid LZMA compression, converting setup illustrations to WebP, and excluding unused Tcl/Tk, watchfiles and redundant fastexcel binaries from the packaged backend.
- Fix an occasional race where clicking Load cells for the first time did not open the import dialog until clicked a second time.
- Keep local drives and quick-access folders visible and navigable in the Load cells browser when a remembered network path is offline or unreachable, and speed up network-folder browsing by eliminating redundant per-file filesystem probes.

## 0.29.0-alpha.15 - 2026-11-22

### New features

- Add 25, 50 and 100 rows-per-page pagination to the Analysis Database table, with page selection and a one-click option to select all matching analyses across pages.
- Show an anchored update notification bubble beneath the header power button when a new CellXplorer version is available, with direct links to view the release notes and install or open Settings -> App updates.
- Show an immediate startup progress bar while the application interface loads on cold launches, and display non-flashing progress feedback when opening slow or network folders in the Load Cells browser.

### Bug fixes

- Speed up cold startup, Cell Database selection and Analysis Database browsing on slower laptops by splitting Plotly and secondary views out of the initial startup bundle, prefetching the analysis editor in the background, memoizing dense table rows and headers, and deferring hover popovers until hovered.
- Isolate background-job and source-check polling into the header activity controller so active indexing or cache jobs no longer re-render the entire page on every polling tick.
- Smooth Analysis Database column resizing by committing width updates once at the end of the drag instead of writing to local storage on every pointer move.
- Keep CellXplorer in the foreground after installing an update instead of restarting minimized to the system tray when Windows launch-at-startup (--hidden) is enabled.
- Eliminate idle background timer wakeups after Time / capacity progressive warmup completes, deduplicate startup cache snapshot writes, and prevent hidden analysis workspace panes from flashing an outer vertical scrollbar on route transitions.

## 0.29.0-alpha.14 - 2026-11-21

### New features

- Choose discharge followed by charge in Time / capacity and Cycles analyses, including supported pairs across ordered source files. The default programmed-cycle convention remains available.
- Choose a recorded, unit-aware BioLogic specimen mass during import or Cell editing for mass-normalized calculations.
- Use Days on Time / capacity and Chargeability plots, with an explanation of negative cycle-aligned times.

### Bug fixes

- Correct GCPL capacity at delayed counter resets, interpret EC-Lab mass and electrode-area units, and keep final-step rests and resumptions in the correct loop iteration.
- Preserve independently verified BioLogic voltage, current and cycle information when another quantity cannot be determined. Unverified capacity stays empty; excluded MB impedance measurements retain visible acquisition gaps.
- Restore combined BioLogic continuation previews and suggest one continued Cell only when recordings share strong run evidence. Show technique, cycle count and optional measured time bounds on source cards.
- Identify unsupported BioLogic files from their headers, including PEIS, while retaining the Safe and Permissive choices for supported layouts.
- Fix analysis crashes when toggling stacked current and related plot controls.
- Briefly highlight newly imported Cells when their database rows become visible.
- Start Continuous time at the first measurement, including rest or discharge before the first complete cycle, and preserve day coordinates and zoom ranges when connected to an older backend.

## 0.29.0-alpha.13 - 2026-11-21

### New features

- Choose discharge followed by charge in Time / capacity and Cycles plots, including pairs spanning two source files.

### Bug fixes

- Keep day coordinates and zoom ranges correct when the development interface connects to an older backend.

## 0.29.0-alpha.12 - 2026-11-21

- Cycle-aligned plots explain negative times beside the title. Time/capacity and Chargeability plots now offer Days.
- Continuous time starts at the first measurement when rest or discharge recordings precede the first complete cycle.

## 0.29.0-alpha.11 - 2026-11-21

- Newly imported cells receive a brief teal highlight when they appear in the Cell Database.

## 0.29.0-alpha.10 - 2026-11-21

- Fixed an analysis page crash when switching stacked current on or off. The same fix covers related plot controls.

## 0.29.0-alpha.9 - 2026-11-21

- BioLogic GCPL, CP and MB recordings keep verified voltage and current when cycles or capacities cannot be determined. Unavailable capacities appear empty, and MB plots preserve the gaps from excluded impedance measurements.

## 0.29.0-alpha.8 - 2026-11-21

- Keep the current trace and cycle counts when a BioLogic GCPL loop pauses and resumes its final step.

## 0.29.0-alpha.7 - 2026-11-21

- Show the combined preview for BioLogic continuations and select one continued cell when the recordings share strong run evidence. Source cards show the technique and available cycle count, with a button to show or hide measurement times.

## 0.29.0-alpha.6 - 2026-11-21

- The import browser greys out unsupported BioLogic recordings, identifies PEIS from its header, and keeps the Safe and Permissive controls in the file preview.

## 0.29.0-alpha.5 - 2026-11-20

- Choose a recorded BioLogic specimen mass during import or Cell editing for mass-normalized calculations.

## 0.29.0-alpha.4 - 2026-11-20

- Correct GCPL capacity at delayed counter resets and respect EC-Lab mass and electrode area units.

## 0.29.0-alpha.3 - 2026-11-11

### Bug fixes

- Select suggested analysis and plot titles so typing replaces the full name.
- Group near-identical rates on equally spaced C-rate plots without changing measured values.
- Let users edit the appearance of stacked current traces independently of the voltage channels.

## 0.29.0-alpha.2 - 2026-11-10

### Bug fixes

- Expose recorded working and counter electrode potentials for supported BioLogic CP recordings, with signed cell voltage calculated as Ewe minus Ece and scoped repair of affected caches.
- Break plotted CP curves at validated, source-recorded loop boundaries while preserving all measurements and elapsed time; do not infer gaps from time spacing alone.
- Show What’s New after the Alpha library picker and blocking preparation finish, or after explicitly continuing preparation in background. Show the tour once again for this Alpha release and retain dismissal afterward.

## 0.29.0-alpha.1 - 2026-11-10

### New features

- Show current Cell names and direct Cell links for already imported sources in the import browser.
- Add full-history cumulative capacity and energy quantities, throughput and net imbalance, with combined-throughput or discharge-based equivalent full cycles (FEC) and optional FEC X axes.
- Preserve cycle identity, reference capacities and FEC conventions in saved plots, point inspection and exports.
- Calculate net directional energy for verified BioLogic GCPL recordings without native energy counters using signed cell voltage and measured capacity increments; show measured/calculated provenance and preserve unknown or negative-net directions as unavailable.
- Add a four-card scientific What’s New introduction with application plots, source examples and Previous/Next navigation.

### Bug fixes

- Consolidate actual source limitations, retain verified BioLogic EIS exclusions, and open the specific source referenced by a warning.
- Disable FEC choices when no positive nominal capacity is available and explain missing energy independently.
- Preserve missing-counter uncertainty and fixed replicate membership in cumulative results, including protocol-hidden cycles and filesystems without stable inode identifiers.
- Offer an available development port when Windows cannot safely identify an occupied port owner.
- Reduce installer file count by retaining timezone resources in archives and omitting unused optional Arrow components; scientific runtime checks are preserved.

## 0.28.0-alpha.27 - 2026-11-09

### Bug fixes

- Defer background source indexing for ten seconds after startup and until Alpha/Beta library setup is acknowledged, leaving existing indexed results available.
- Give foreground requests priority over new scans, watcher startup and full-scan header refills; resume admission after one quiet second without resetting active header deadlines.
- Run indexing workers at below-normal Windows priority and move watcher startup off configuration requests while preserving immediate pause and root-removal behavior.

## 0.28.0-alpha.26 - 2026-11-09

### New features

- Import supported classic and extended BioLogic MB (.mpr) recordings and plot voltage against time or measured capacity.
- Exclude entire frequency-identified EIS operations from MB curves and capacity, preserving acquisition gaps and native elapsed time. Capacity uses measured increments within ordinary operations; unassignable boundary intervals are omitted, and complete-cycle summaries require adjacent opposite-current half-cycle identities.

### Bug fixes

- Recheck previously unsupported indexed MPR files once so newly supported MB recordings become discoverable, without invalidating recognized metadata or existing scientific caches.
- Preserve MB acquisition gaps through source previews, selected-cycle navigation, derivative calculations, and interactive/exported plots.

## 0.28.0-alpha.25 - 2026-11-08

### New features

- Speed up full search indexing with four bounded independent header readers and faster Windows MPR header access. Preserve source-change validation; scientific record reading is unchanged.
- Show separate file-discovery and header-check progress in Settings and Activity, explicit pending/excluded/available/unavailable metadata counts, and a persistent scan-complete summary.

### Bug fixes

- Keep scanner communication files outside redirected or synced data folders and retry temporary Windows sharing locks without resetting the existing 45-second silence watchdog. Isolate blocked or crashed header readers and replace them for later work.
- Reuse unchanged supported and unsupported metadata classifications so rescans retry unavailable headers without rereading every unchanged source.
- Make Known source cycles use imported, parsed, online MPR sources only when size and modification time still match. Unimported or changed MPR counts remain unknown; protocol loop counts are not treated as executed cycles.
- Identify processes occupying either development server port and prompt before stopping them; clean up owned process trees on exit. Default development data to an isolated checkout library while preserving explicit overrides.
- Repair Python 3.12 Windows Known Folder handling and bounded cleanup of disposable temporary workspaces, while retaining permanent-error and reparse-point protections.

## 0.28.0-alpha.24 - 2026-11-08

- Speed up full search indexing with bounded independent header readers while preserving metadata, progress, cancellation and rescan caching.

## 0.28.0-alpha.23 - 2026-11-08

- Fix local indexer spool sharing failures and show separate discovery and header-check progress with a progress bar.
- Offer cleanup of both development server ports, stop launched process trees on exit, and discover checkout-local runtimes.
- Fix redirected Windows folder discovery on Python 3.12 and strictly retry transient cleanup failures in disposable workspaces.

## 0.28.0-alpha.22 - 2026-11-06

### New features

- Expand verified BioLogic MPR support for additional GCPL recording patterns.
- Add per-source Safe and Permissive MPR reading, defaulting new MPR selections to Permissive while retaining explicit Safe choices. When scientific interpretation is unresolved, show recorded-voltage curves with persistent exploratory warnings rather than claiming complete cycles, capacity or coulombic efficiency. Safe rejections offer a direct Try Permissive action.
- Create active-material specific-capacity and electrode-area presets directly during import or Cell metadata editing, without changing the global default.
- Resize Cell Database, replicate and Projects columns with remembered widths and live drag feedback. Keep Cell row actions pinned at the right and the horizontal scrollbar reachable while scrolling vertically.
- Customize electrode display labels and shared series names, including per-Cell label inversion, without changing measured channels or exported scientific identities.
- Return to previously visited import folders with Back navigation.
- Show each Cell's last import or scientific-data refresh time in the Cell Database and details; older records without a known timestamp display a dash.
- Add About CellXplorer to the power menu with the edition, running version and repository/release links.

### Bug fixes

- Continue indexed scans after a worker exits during an identified source header, leaving that source retryable and inspecting later files. Clarify discovered and pending file counts.
- Reuse scientifically proven-compatible Neware caches across BioLogic-only changes, avoiding unnecessary regeneration of unchanged cycling and prepared Time/Capacity data.
- Add folders to import Recents only after successful source registration, not while browsing. Preserve the current folder and allow retry when Back encounters an unavailable folder.
- Refresh analysis sample names after replacing a Cell and protect scientific preset lists from concurrent editor changes.
- Keep table scrollbars clear of rows, remove duplicate Projects header dividers, and close completed imports without the previous countdown.
- Remove the legacy Protocol tab from Cell details while retaining Overview, Metadata and Files.

## 0.28.0-alpha.21 - 2026-11-05

### New features

- Return to the previously viewed import folder with Back navigation.

### Bug fixes

- Add folders to import Recents only when source files are registered, rather than while browsing.

## 0.28.0-alpha.20 - 2026-11-05

### New features

- Resize Cell Database, replicate and Projects columns with remembered widths.
- Choose custom electrode labels and automatic series-name suffixes, with per-sample display-label inversion.

### Bug fixes

- Show current Cell names immediately when replacing analysis samples.

## 0.28.0-alpha.19 - 2026-11-05

### New features

- Create active-material and electrode-area presets directly while importing or editing Cells.

### Bug fixes

- Keep the analysis table scrollbar below its rows and close completed imports without a countdown.

## 0.28.0-alpha.18 - 2026-11-05

### Bug fixes

- Continue indexed searches after a header worker exits and clarify scan progress.

## 0.28.0-alpha.17 - 2026-11-02

### Bug fixes

- Fix a crash when replacing plot titles or editing descriptions in analysis save and rename dialogs.
- Ignore conclusively stale installation records so removed editions do not interfere with installed-edition detection.

## 0.28.0-alpha.16 - 2026-10-31

### New features

- Illustrated Alpha and Beta setup choices with edition-branded artwork and installation-aware library selection.
- A labelled Refresh action checks for newer releases whenever the update dialog opens.

### Bug fixes

- Single-edition setup preserves the current library without an unnecessary chooser, while pending stages and recovery errors still require an explicit decision.
- Update refreshes retain the last found release on failure, correctly order Alpha and Beta prerelease versions, and preserve staged local installers and active handoffs.

## 0.28.0-alpha.15 - 2026-10-31

### New features

- Add Settings → App updates selection of a local official installer and matching updater signature. Verify before installing through the normal protected updater; allow same-version reinstall, reject downgrades and other channels, and keep release feeds unchanged.
- Offer Copy Stable library, Copy Beta library, Keep current Alpha library, and Start empty as distinct Alpha setup choices.
- Require a separate confirmation and an initially unchecked data-loss acknowledgement before starting empty. Retain a recovery backup of the previous Alpha database and managed imports, without changing original source files or Stable/Beta libraries.

### Bug fixes

- Correct the installer scope/directory validation failure when updating an existing installation after Windows administrator approval.
- Allow confirmed failed update preparations to be closed without forcing a restart, while retaining the verified download for retry and protecting active installer handoffs.
- Start installer preparation without waiting for diagnostic session logging, and show Preparing update feedback. Signature verification, installation identity checks, payload protection, consent boundaries and all safety deadlines remain in place.
- Use the current overwrite confirmation when copying a Stable/Beta library into Alpha, and reject an empty reset if the target library changed after confirmation.
- Affected Alpha .8/.9 clients that report "The registered installation location is invalid" still require one manual update: save your work, close Alpha, then download and run the official Alpha .15 installer. No uninstall or data deletion is needed.
- Manual installer: https://github.com/mattiafelice-palermo/cellxplorer/releases/download/v0.28.0-alpha.15/CellXplorer.Alpha_0.28.0-alpha.15_x64-setup.exe

## 0.28.0-alpha.14 - 2026-10-31

- ### Important: affected Alpha .8/.9 clients need one manual update
- If Alpha .8 or .9 reports "The registered installation location is invalid", save your work, close CellXplorer Alpha, then download and run the official Alpha .14 installer once. No uninstall or data deletion is needed. The recovery handoff applies to future updates after this version is installed.
- Download the installer: https://github.com/mattiafelice-palermo/cellxplorer/releases/download/v0.28.0-alpha.14/CellXplorer.Alpha_0.28.0-alpha.14_x64-setup.exe
- Older update windows show this address as text: copy it into your browser.
- Fix a Windows installer crash during in-app updates of all-users installations. Quoted installation and application paths are now passed intact to the checked elevation relay.
- Preserve update signature verification, existing installation scope, recovery consent, payload protection and all timeout checks. The correction is in the incoming installer payload used by clients with the recovery protocol, including Alpha .11.

## 0.28.0-alpha.13 - 2026-10-31

- ### Important: affected Alpha .8/.9 clients need one manual update
- If Alpha .8 or .9 reports "The registered installation location is invalid", save your work, close CellXplorer Alpha, then download and run the official Alpha .13 installer once. No uninstall or data deletion is needed. The recovery handoff applies to future updates after this version is installed.
- Download the installer: https://github.com/mattiafelice-palermo/cellxplorer/releases/download/v0.28.0-alpha.13/CellXplorer.Alpha_0.28.0-alpha.13_x64-setup.exe
- Older update windows show this address as text: copy it into your browser.
- Improved indexed file-search reliability when Windows briefly locks an outgoing index message or a scan worker exits immediately after publishing its final result.
- Streamlined verified Windows release builds while retaining the full scientific, signature, recovery and native installation checks. This is a build-pipeline improvement, not a claim of faster scientific calculations.

## 0.28.0-alpha.12 - 2026-10-30

- ### Important: affected Alpha .8/.9 clients need one manual update
- If the updater reports "The registered installation location is invalid", save your work, close CellXplorer Alpha, then download and run the official Alpha .12 installer once. No uninstall or data deletion is needed. The recovery handoff applies to future updates after this version is installed.
- Download the installer: https://github.com/mattiafelice-palermo/cellxplorer/releases/download/v0.28.0-alpha.12/CellXplorer.Alpha_0.28.0-alpha.12_x64-setup.exe
- Older update windows show this address as text: copy it into your browser.
- ### New features
- Add frozen scientific-runtime verification to the release checks, alongside the existing signature, upgrade/reinstall, data-preservation and channel-isolation gates.
- ### Bug fixes
- Recover BioLogic GCPL sources containing independently verified replayed acquisition blocks, with an informational notice about omitted repeated measurements and no changes to the original files.
- Replace PowerShell update cleanup and restart launches with a windowless native helper, preserving verified installer recovery and the original user account for restart.
- Reduce process-cleanup overhead while retaining installation-specific ownership checks, protected installer ancestry, bounded retries and all five quiet checks for lingering processes.
- Remove bundled Arrow development headers, static libraries, sources and test data while retaining runtime libraries, file-picker and timezone resources.
- Overlap independent release preparation and warm both Rust build and test dependencies without removing verification steps.

## 0.28.0-alpha.11 - 2026-10-30

### Important: affected Alpha .8/.9 clients need one manual update

If the updater reports "The registered installation location is invalid", save your work, close CellXplorer Alpha, then download and run the official Alpha .11 installer once. No uninstall or data deletion is needed. The new recovery handoff applies to future updates after this version is installed.

Download the installer: https://github.com/mattiafelice-palermo/cellxplorer/releases/download/v0.28.0-alpha.11/CellXplorer.Alpha_0.28.0-alpha.11_x64-setup.exe

Older update windows show this address as text: copy it into your browser.

### New features

- Add a signature-verified recovery handoff so newly downloaded installers can validate supported installation-state issues before CellXplorer closes. This takes effect after this version is installed; it cannot change an older installed updater.
- Require native Windows upgrade/reinstall, data-preservation and channel-isolation checks before an update is published.

### Bug fixes

- Handle Windows process-exit ordering during the final installer handoff, with a bounded 100-ms settlement window and permanent cancellation if it expires.
- Keep indexed import searches working through temporary batch-file access conflicts without dropping batches or hiding persistent permission errors.

## 0.28.0-alpha.10 - 2026-10-29

### Important: manual update required for affected Alpha .8/.9

If the updater reports "The registered installation location is invalid", Retry install cannot repair that installed updater. Save your work, close CellXplorer Alpha, then download and run the official Alpha .10 installer once. No uninstall or data deletion is needed.

Download the installer: https://github.com/mattiafelice-palermo/cellxplorer/releases/download/v0.28.0-alpha.10/CellXplorer.Alpha_0.28.0-alpha.10_x64-setup.exe

Older update windows show this address as text: copy it into your browser.

### Bug fixes

- Allow Alpha updates when the HKCU product key contains installer-language metadata but no default install location; incomplete, malformed, and conflicting registrations remain rejected.
- Alpha 0.28.0-alpha.8 and .9 installations affected by this error need a one-time manual download and installer run to bootstrap future updates.

## 0.28.0-alpha.9 - 2026-10-29

### New features

- In supported single-operation GCPL recordings, recognize a direct return to the same operation, direction, and control after an interruption only when restart/control-change markers, an above-cadence gap, zero boundary charge transfer, and continuous capacity counters confirm it. Preserve the gap as unmeasured; do not invent rest or capacity.

### Bug fixes

- Give BioLogic MPR import failures specific explanations for incomplete blocks, unsupported layouts, and ambiguous restart/capacity boundaries while retaining raw diagnostics. Temporary open/access failures remain retryable, not permanent source rejections.

## 0.28.0-alpha.8 - 2026-10-29

### New features

- Add customizable, axis-aware plot reference lines with spans and labels that persist in saved analyses and portable reports.
- Add optional cycle shading to Voltage/Capacity plots, preserving sample hues and stable cycle colors across navigation.
- Explain Rate Capability recognition with per-Cell evidence, input requirements, and clearer no-match guidance without changing scientific detection or calculations.
- Reconstruct charge/discharge cycles across supported repeated BioLogic GCPL executions only when acquisition evidence is unambiguous; preserve unmatched phases without inventing summaries.
- Default fresh installs to the current Windows user, offer an explicit all-users choice, and preserve installation scope and directory on updates.

### Bug fixes

- Show Coulombic Efficiency curves for individually displayed replicate members while respecting series visibility and styling.
- Keep confirmed unreadable or unsupported sources ineligible across resolved-path aliases while preserving their source-specific error previews.
- Keep signed update handoff cancellation or launch failures retryable without closing the app once the updated client is installed; older clients retain their previous first-update behavior.
- Keep the selected segmented-tab highlight aligned with the active tab at non-default application zoom.

### Known verification limits

- Native signed install/update/UAC behavior remains unverified in an installed Windows acceptance matrix.

## 0.28.0-alpha.7 - 2026-10-02

### New features

- Search selected local, mapped, and UNC folders for supported Neware .ndax, BioLogic .mpr, and recognized Neware .xlsx files by filename, folder or path, and available source-header fields. Results use the existing preview and staging workflow; searching alone never imports or moves a file. .nda files and arbitrary Excel workbooks are not indexed.
- Filter and sort by indexed file dates, size, source facts, and links to Cells, analyses, and replicates. Save search presets, combine text conditions or apply optional bounded regular expressions, and discover filters by field name, synonym, or available option, with typo suggestions. Missing cycling facts stay unknown; search does not calculate them.
- Monitor chosen folders for changes when Windows notifications are available, with scheduled background refresh as a fallback. Disconnected roots or periods when the app is closed can leave results stale until a successful refresh.
- Explain matches with highlighted filename, folder, or named source-header reasons, and add a one-time file-search introduction with an on-demand video, guide, and Choose search folders action; reopen it from the power/settings menu.

### Bug fixes

- Preserve staged sources and selections across folder/indexed scopes, filters, pages, and panel changes, and keep registered sources previewable without re-importing them; final import validation remains unchanged.
- Retain the last known index across interrupted or unavailable-root scans, expose stale/error status and recovery actions, and avoid reporting partial scans as an empty successful index.
- Keep keyboard focus and navigation stable while results refresh or virtualized rows move, and make search help and loader dialogs honor application zoom and nested-dialog behavior.

## 0.28.0-alpha.6 - 2026-10-01

- Redesign the file-search introduction with a clear folder-to-search example, an on-demand walkthrough and an expandable full guide.
- Make filter discovery precise with synonyms, typo suggestions and match explanations, open Filters by default, and move saved searches to the search toolbar.

## 0.28.0-alpha.5 - 2026-10-01

- Improve indexed-search filter sizing, automatic section discovery and direct chip sorting.

## 0.28.0-alpha.4 - 2026-09-30

- Add searchable indexed-file filters with Preview/Filters tabs, date and cycling ranges, current Cell/analysis/replicate relationships, text conditions, bounded patterns and saved searches.

## 0.28.0-alpha.3 - 2026-09-30

### New features

- Indexed file search can monitor chosen Windows folders and mapped drives for changes, with safe scheduled refresh when live monitoring is unavailable.
- Per-location fallback intervals include an explicit network-load acknowledgement for frequent scans.

## 0.28.0-alpha.2 - 2026-09-30

### Bug fixes

- Simplify file-search settings with inline help and make loader dialogs follow application zoom.

## 0.28.0-alpha.1 - 2026-09-30

### New features

- Search chosen source locations instantly by filename, path, and source metadata from the cell loader. Manage indexing, refresh, and pause in Settings > File search.

### Bug fixes

- Preserve staged sources across folder and indexed search scopes and keep registered sources previewable without importing them again.

## 0.27.1-alpha.36 - 2026-09-30

### New features

- Add an Activity Center Updates view that groups adopted source-data changes by batch, shows affected analyses and Cells, known source-cycle count deltas, and current readiness, with guarded analysis navigation; Processing retains job progress, errors, and details.
- Add a database-scoped unread analysis-update badge and temporary header bubble, plus independent preferences for in-app updates, Windows data notifications, and Windows app-update notifications; dismissing the bubble does not acknowledge updates.

### Bug fixes

- Keep update readiness accurate across large work queues, foreground-prepared plots, superseded work, and changes to attached source membership.
- Keep older same-database Windows data notifications actionable when newer batches arrive, and prevent opening Updates from acknowledging failed Processing jobs.

## 0.27.1-alpha.35 - 2026-09-29

### Bug fixes

- Prevent Time/Capacity plots from repeatedly redrawing and freezing when opening a plot with hidden samples or changing sample visibility.
- Show gaps between separately selected cycles without drawing a misleading connecting voltage/current line, while preserving their actual elapsed times.

## 0.27.1-alpha.34 - 2026-09-29

### New features

- Make Time/Capacity plots respond faster to pan and zoom by reusing bounded per-cell navigation data and refining only the visible viewport.

### Bug fixes

- Keep exact time/capacity origins, curve extrema, and continuity stable while viewport detail refinement updates the plotted window.

## 0.27.1-alpha.33 - 2026-09-29

### New features

- Add quick Neware Excel voltage and cycle previews, including time-or-capacity axes and cycle-window selection.
- Stream large-workbook voltage previews and cache both axis views so repeated previews avoid rescanning the source.
- Improve preview responsiveness with structural XLSX eligibility checks, hover prefetch, loading states, and clearer parser diagnostics.

### Bug fixes

- Recover isolated future-dated worksheet rows only when exact measurements reappear later, and preserve the skipped and matching DataPoints as warnings.
- Treat unitless numeric cycle durations as ambiguous instead of guessing, while preserving validated capacities, efficiency, energy, and raw data.

## 0.27.1-beta.4 - 2026-09-28

### New features

- Add quick Neware Excel voltage and cycle previews, including time-or-capacity axes and cycle-window selection.
- Stream large-workbook voltage previews and cache both axis views so repeated previews avoid rescanning the source.
- Improve preview responsiveness with structural XLSX eligibility checks, hover prefetch, loading states, and clearer parser diagnostics.

### Bug fixes

- Recover isolated future-dated worksheet rows only when exact measurements reappear later, and preserve the skipped and matching DataPoints as warnings.
- Treat unitless numeric cycle durations as ambiguous instead of guessing, while preserving validated capacities, efficiency, energy, and raw data.

## 0.27.1-alpha.32 - 2026-09-27

### New features

- Add interactive import previews with analysis-style voltage/current charts, per-cycle capacity and coulombic efficiency, time-or-capacity axes, and cycle-window navigation.
- Speed up Neware NDAX and structured Excel previews while deferring analysis-only Time/Capacity cache generation during import staging.
- Improve source selection and preview continuity when building separate or continued-cell imports.

### Bug fixes

- Keep previews tied to the active source and preserve source, elapsed-time, and global-cycle coordinates when selections or preview modes change.
- Improve import-picker sizing so preview plots and controls remain accessible alongside large source lists, and make preview warnings clearer without blocking import.

## 0.27.1-beta.3 - 2026-09-26

### Bug fixes

- Make the Add to plot modal typography respect the app-wide UI zoom setting.

## 0.27.1-alpha.31 - 2026-09-26

### Bug fixes

- Make the Add to plot modal typography respect the app-wide UI zoom setting.

## 0.27.1-beta.2 - 2026-09-26

### New features

- Add BioLogic CP and OCV voltage curves and broaden verified GCPL technique-profile support.
- Improve Cell and analysis picking with richer, resizable previews, plot-axis controls, and quick navigation actions.
- Expand the filesystem import browser with last-folder restoration, compatibility hints, richer filters, and unavailable-file controls.
- Speed Time/Capacity cycle navigation with progressive warmup and bounded reusable per-Cell data.
- Improve continued-Cell workflows with combined previews and clearer source-order and compatibility handling.

### Bug fixes

- Preserve cycle identity, capacity ownership, and provenance across BioLogic parsing and multi-source stitching.
- Keep analysis previews, plot axes, voltage channels, and series state stable during sample, range, and family changes.
- Reduce redundant Time/Capacity requests and refinement work while preserving full-timeline coordinates and visible traces.
- Correct import-browser availability hints for supported and unsupported BioLogic MPR techniques.

## 0.27.1-beta.1 - 2026-09-09

### New features

- Promote the Alpha.30 Continuous test-time and Cycle-aligned Time/Capacity modes to the Beta channel.
- Preserve full-test timeline coordinates across cycle windows, sparse selections, refinements, and full-resolution exports.
- Prepare saved analysis views during idle time within an estimated memory budget.

### Bug fixes

- Keep manual Time/Capacity x-axis limits stable when navigating Cycle-aligned windows.
- Preserve elapsed-time coordinates across cache-backed worker results and skipped cycles.
- Avoid transient redraws and stale voltage-channel availability while Time/Capacity data loads.
- Keep retained analysis views and sample visibility stable when switching analysis families.
- Invalidate older Time/Capacity cached results after the coordinate semantics update.

## 0.27.1-alpha.30 - 2026-09-09

### New features

- Add Continuous test-time and Cycle-aligned Time/Capacity display modes.
- Preserve full-test timeline coordinates across cycle windows, sparse selections, refinements, and full-resolution exports.
- Prepare saved analysis views during idle time within an estimated memory budget.

### Bug fixes

- Keep manual Time/Capacity x-axis limits stable when navigating Cycle-aligned windows.
- Preserve elapsed-time coordinates across cache-backed worker results and skipped cycles.
- Avoid transient redraws and stale voltage-channel availability while Time/Capacity data loads.
- Keep retained analysis views and sample visibility stable when switching analysis families.
- Invalidate older Time/Capacity cached results after the coordinate semantics update.

## 0.27.1-alpha.29 - 2026-09-08

- Improve plot downloads, SoH reference-cycle handling, and per-plot style-panel state.

## 0.27.1-alpha.28 - 2026-09-07

- Cycle point selection and detail previews; bounded analysis-view retention and idle cache preparation.

## 0.27.1-alpha.27 - 2026-09-05

- Keep opened analysis tabs mounted and prepare up to two small cached saved plot views during idle time.

## 0.27.1-alpha.26 - 2026-09-05

- Open cycle point details with an ordinary click while preserving drag zoom and double-click reset.

## 0.27.1-alpha.25 - 2026-09-05

### Bug fixes

- Keep cycle detail visible while scrolling selected points, with a shared series filter and sortable cycle and value columns.

## 0.27.1-alpha.24 - 2026-09-05

### Bug fixes

- Highlight cycle points as they enter or leave an ongoing rectangle or polygon selection.

## 0.27.1-alpha.23 - 2026-09-05

### Bug fixes

- Keep the previous cycle detail figure and axes visible while a new quantity loads, preventing popup size jumps.
- Dismiss cycle inspectors on outside Ctrl clicks while preserving replacement gestures and same-point inspection.

## 0.27.1-alpha.22 - 2026-09-05

### Bug fixes

- Shorten redundant experiment-family prefixes in cycle inspector sample names while preserving meaningful identifiers and full names on hover.

## 0.27.1-alpha.21 - 2026-09-05

### New features

- Inspect selected Cycles points with always-visible cycle curves, per-sample filtering, and matching sample colours.

### Bug fixes

- Keep cycle inspectors within the visible window and clear of selected points, with compact hover labels and readable selection markers.
- Preserve detail quantity choices while loading and correct polygon selection and UI zoom alignment.

## 0.27.1-alpha.20 - 2026-09-04

### New features

- Add native backend streaming for full-resolution Time/Capacity CSV and Parquet exports.
- Show progress feedback while preparing, creating, and saving large data exports.

### Bug fixes

- Reduce full-resolution export payloads and avoid unnecessary Plotly trace, marker, and browser-side JSON work for large datasets.
- Preserve selected voltage channels, visible series, stacked current channels, source provenance, precision, delimiters, and plot-range behavior in optimized exports.
- Keep voltage-channel identity stable across cycle and range changes to prevent unnecessary invalidation and refetching.

## 0.27.1-alpha.19 - 2026-09-03

### New features

- Add saved-plot renaming with validation, persistence, and custom names in analysis exports.
- Add full-resolution Time/Capacity data exports with full-series or current-plot-range selection, source precision, and Parquet output.
- Improve Time/Capacity cycle navigation with explicit cycle ranges, adaptive display refinement, viewport-aware navigation, and line-oriented defaults for new plots.
- Support alternate BioLogic GCPL settings profiles with corresponding parsing, cache, and metadata coverage.

### Bug fixes

- Keep plot image export, data export, and export previews from falsely marking plots as edited or enabling Update.
- Reduce unnecessary Time/Capacity refetches, redraws, and visibility flashes while preserving application-owned plot state.
- Keep Plotly legend interactions passive and fix Cycles CE-only rendering so visible charge-efficiency curves are not lost when primary curves are hidden.
- Polish plot hover, pointer, zoom, and cycle-navigation behavior for more stable interactive coordinates and view state.

## 0.27.1-alpha.18 - 2026-08-31

- Use the eventual release tag for draft updater URLs.

## 0.27.1-alpha.17 - 2026-08-31

- Surface updater manifest verification details for release diagnostics.

## 0.27.1-alpha.16 - 2026-08-31

- Verify the exact public updater manifest payload before publishing.

## 0.27.1-alpha.15 - 2026-08-30

- Keep updater-launched Alpha installations out of the interactive installer flow.

## 0.27.1-alpha.14 - 2026-08-30

- Use public updater download URLs and repair channel manifest verification.

## 0.27.1-alpha.13 - 2026-08-30

### New features

- Publish a newer Alpha build that updates existing Alpha installations created from the earlier beta-versioned package.

## 0.27.0-alpha.1 - 2026-08-30

### New features

- Publish the isolated CellXplorer Alpha channel for updater and first-launch testing.
- Use passive Windows update installation with visible in-app progress.

## 0.27.0-beta.12 - 2026-08-20

- Inline continued-import findings and remove the continuity review ceremony.

## 0.27.0-beta.11 - 2026-08-20

- Keep folder tracking to newly arriving files and simplify its import controls.

## 0.27.0-beta.10 - 2026-08-20

- Fix the folder-tracking database upgrade for installs already on schema 0004.

## 0.27.0-beta.9 - 2026-08-20

- Refine continued-cell folder tracking controls and selection state.

## 0.27.0-beta.8 - 2026-08-20

- Add continued-cell folder tracking and clearer import selection previews.

## 0.27.0-beta.7 - 2026-08-20

- Fix continued-import stitched preview reporting a false zero-capacity point for cycles spanning a file join.

## 0.27.0-beta.6 - 2026-08-20

- Improve continued-import raw previews, chart controls, and source highlighting.

## 0.27.0-beta.5 - 2026-08-20

### New features

- Show automatic merged continuation previews with metric tabs, stitched/source-chain interpretation, and per-file Plotly provenance guides.

### Bug fixes

- Clarify continued-source cycle counts and start/end timestamps while preserving dnd-kit ordering.

## 0.27.0-beta.4 - 2026-08-20

### Bug fixes

- Use accessible dnd-kit sorting for continued-cell source chains.

## 0.27.0-beta.3 - 2026-08-20

### Bug fixes

- Refine continued-cell source-chain gutter proportions and start labels.

## 0.27.0-beta.2 - 2026-08-20

### Bug fixes

- Improve continued-cell source-chain readability, drag affordance, and date/cycle labels.

## 0.27.0-beta.1 - 2026-08-19

### New features

- Add the compact continued-cell import workspace with ordered source review and combined previews.

## 0.26.0-beta.6 - 2026-08-18

- Normalize cross-source protocol comparisons and preserve grouped segment provenance.

## 0.26.0-beta.5 - 2026-08-17

- Fix reviewed protocol grouping and comparability edge cases.

## 0.26.0-beta.4 - 2026-08-17

- Clarify protocol group creation and add inline renaming for existing groups.

## 0.26.0-beta.3 - 2026-08-17

- Make protocol group management removable and duplicate-safe.

## 0.26.0-beta.2 - 2026-08-17

- Fix empty-step comparison alignment and grouped DCIR segment display.

## 0.26.0-beta.1 - 2026-08-17

- Add reviewable protocol-family grouping with named source-local protocol options.

## 0.25.0-beta.3 - 2026-08-17

- Add termination-condition protocol comparability dimension.

## 0.25.0-beta.2 - 2026-08-17

### Bug fixes

- Preserve saved protocol targets across semantic signature upgrades and fix the Vite 8 Plotly startup interop.

## 0.25.0-beta.1 - 2026-08-17

### New features

- Add a read-only protocol-family comparability modal with strict, workflow, and custom comparison modes.

## 0.24.0-beta.2 - 2026-08-17

- Treat capacity-scaled current setpoints as semantic C-rate protocol identity while preserving measured DCIR current.

## 0.24.0-beta.1 - 2026-08-16

### New features

- Add the Series appearance manager for multi-series selection and bulk style edits, persistent group-local ordering, and a detached legend preview that keeps scientific plots fixed.

## 0.23.0-beta.1 - 2026-08-16

### New features

- Add BioLogic GCPL-family `.mpr` import, metadata inspection, source lifecycle,
  canonical cycling caches, and provenance through the normal CellXplorer
  analysis pipeline.
- Make supported charge-only and discharge-only MPR sources plottable as a
  source-local cycle, including files with a proven zero-current setup/control
  preamble before the active sequence.
- Expose verified BioLogic three-electrode working and counter potentials in
  the generic Time/Capacity channel workflow while preserving the derived
  full-cell voltage.

### Bug fixes

- Reinspect sources registered under older BioLogic parser identities so the
  neutral-preamble correction upgrades online sources safely and keeps offline
  sources fail-closed and relinkable.
- Clear stale parser-derived row, cycle, and capacity summaries when an
  offline legacy MPR source can no longer be revalidated, without deleting its
  historical cache bytes.
- Automatically bring source registrations and scientific previews forward
  after parser-identity upgrades instead of requiring manual cache preparation.

## 0.22.0-beta.8 - 2026-08-13

### Bug fixes

- Bring a source's own registration forward automatically when a parser-identity upgrade leaves it stale, so Cell Database previews recover without a manual Settings > Cache > Prepare missing step.

## 0.22.0-beta.7 - 2026-08-13

### New features

- Add the canonical cycling data architecture: source-format adapters, per-source parser identity, and an optional multi-voltage data path for sources that provide multi-voltage channel data. No existing Neware .nda, .ndax, or .xlsx result changes.

### Bug fixes

- Analyses and cached cycling data are rebuilt once after this update. This is a one-time recomputation caused by internal parser and analysis-cache version changes; no scientific results change.

## 0.22.0-beta.6 - 2026-08-13

### Bug fixes

- Make All series line and marker styling apply to CE overlay traces.

## 0.22.0-beta.5 - 2026-08-13

### New features

- Recognize additional structured Neware Excel header and unit dialects while preserving canonical internal units.

### Bug fixes

- Inspect every selected import source independently, exclude unreadable files in the second modal, and let the remaining files continue through import.
- Speed up structured Neware Excel parsing and close completed import handoffs immediately.

## 0.22.0-beta.4 - 2026-08-13

- Speed up structured Neware Excel parsing and close completed import handoffs immediately.

## 0.22.0-beta.3 - 2026-08-12

### New features

- Recognize additional structured Neware Excel header and unit dialects while preserving canonical internal units.

### Bug fixes

- Inspect every selected import source independently, exclude unreadable files in the second modal, and let the remaining files continue through import.

## 0.22.0-beta.2 - 2026-08-12

### New features

- Apply a selected plot palette across every series while preserving non-colour series settings.
- Start DCIR setup from an empty plot, show protocol provenance, and choose the protocol before its DCIR pair.

### Bug fixes

- Close the import modal when registration and cache preparation finish, and clear stale Activity failure indicators.
- Fix the DCIR cell selector crash when non-applicable cells are grouped.
- Remove obsolete series drop-shadow styling and keep palette application from leaving stale per-series colour pins.

## 0.22.0-beta.1 - 2026-08-11

### New features

- Import structured Neware .xlsx exports through the normal Cell, source, cache and analysis workflows.
- Analyze Excel-derived canonical records with Cycles, Time/Capacity, Steps, DCIR and Rate Capability when the declared protocol supports those families.
- Preserve .xlsx source provenance in portable reports and report missing condition expressions truthfully for Chargeability.

## 0.21.0-beta.1 - 2026-08-10

- Reorganize analysis editor into modular features. Cycles and Time/Capacity plots are now separate components alongside Steps, DCIR, Chargeability, and Rate Capability. No behavioral changes.

## 0.20.2 - 2026-08-08

- Saved colour palettes can be updated in place while plots keep copied colours.
- The development launcher identifies the process occupying the backend port and offers to stop it.

## 0.20.1 - 2026-08-08

- Add a palette editor: compose a palette before applying it, preview every colour, and choose whether extra series repeat the palette or get generated colours.

## 0.20.0 - 2026-08-06

- Move all series styling into the Series appearance editor: every plot tab can now style individual series, apply rules, link secondary-axis colours, and manage palettes in one place.

## 0.19.2 - 2026-08-06

- Reorganize the plot styling code so the settings panel and style model live in their own modules.

## 0.19.1 - 2026-08-06

### Bug fixes

- Keep legend-name edits responsive while holding Delete or Backspace.
- Wrap drop-shadow controls to the available panel width and keep their units aligned.

## 0.19.0-beta005 - 2026-08-05

- Make the series appearance editor open and respond quickly by keeping the preview plot stable across renders and drawing it from thinned data.

## 0.19.0-beta004 - 2026-08-05

- Collapse the series list with a chevron instead of dragging, keep the preview plot a fixed size across tabs, make legend renaming responsive, and shorten and restyle plot hover labels.

## 0.19.0-beta003 - 2026-08-05

- Make the series appearance editor responsive while editing, lead with a line style choice that enables the relevant controls, and give the drop shadow visible colour, opacity, spread and offset settings.

## 0.19.0-beta002 - 2026-08-05

- Show the real plot as a live preview in the series appearance editor, list the series for the tab you are on, and apply per-series styling on time and capacity plots.

## 0.19.0-beta001 - 2026-08-05

- Add a per-series appearance editor: style each line individually with colour, dashes, markers, shadow and legend name, or apply rules to many series at once, with a live preview.

## 0.18.0-beta005 - 2026-08-04

- Keep the import review toolbar in place and scroll the file list and cell details independently, with more compact file cards.

## 0.18.0-beta004 - 2026-08-04

- Give the three import steps one consistent layout: step navigation always in a sticky footer, and progress and warnings no longer push the content you are reading.

## 0.18.0-beta003 - 2026-08-03

- Stop background cache preparation when the imported cells are deleted, and always report a final state instead of leaving progress frozen.

## 0.18.0-beta002 - 2026-08-03

- Stop sending each file's full header to the browser and back during import, removing about 58 MB of traffic in each direction for a large batch.

## 0.18.0-beta001 - 2026-08-03

- Delete large cell selections in a fraction of the time and reclaim their cached cycling data in the background. Move the select-all-matching prompt above the table so it is visible.

## 0.17.0-beta028 - 2026-08-03

- Show imported Cells in the database as soon as registration commits, and store each file header once on its source instead of copying it onto the Cell.

## 0.17.0-beta027 - 2026-08-03

- Fix background import handoff visibility and remove caches for deleted online sources.

## 0.17.0-beta026 - 2026-08-02

- Use inspected import data for fast Cell registration and expose the committed state before cache preparation finishes.

## 0.17.0-beta025 - 2026-08-02

- Keep background import attached until Cells are committed.

## 0.17.0-beta024 - 2026-08-02

- Show background import progress and early Cell visibility.

## 0.17.0-beta023 - 2026-08-02

- Fix duplicate import names and retryable failed imports.

## 0.17.0-beta022 - 2026-08-02

- Make Spec 035.8 import registration restart-safe and incrementally observable.

## 0.17.0-beta021 - 2026-08-02

- Fix Spec 035.8 import modal regressions.

## 0.17.0-beta020 - 2026-08-02

- Fix import progress polling during job startup.

## 0.17.0-beta019 - 2026-08-02

- Adaptive import inspection progress and dark-theme contrast.

## 0.17.0-beta018 - 2026-08-02

- Lazy import previews and background cache handoff.

## 0.17.0-beta017 - 2026-08-02

- Speed up large Neware imports with direct header parsing and process-based inspection.

## 0.17.0-beta016 - 2026-08-01

### Bug fixes

- Speed up large import inspection with bounded concurrency and batch identity matching.

## 0.17.0-beta015 - 2026-08-01

### Bug fixes

- Improve responsiveness when selecting large imports across nested folders.

## 0.17.0-beta014 - 2026-08-01

### New features

- Import interrupted or restarted Neware files as one Cell with an ordered source chain, instead of treating each file as a separate Cell.
- Add, reorder, and detach continuations from Cell details, with compatibility warnings and explicit confirmation for risky changes.
- Cycles and Time/capacity analyses, exports, and thumbnails work across multi-source Cells with source-boundary provenance.
- Scheduled source monitoring checks only each Cell's tracked final source; manual integrity operations still inspect the full chain.
- Portable analysis export/import preserves the Cell source order and separate original files.

### Bug fixes

- Steps, DCIR, chargeability, and rate capability fail closed for multi-source selections until cross-source protocol mapping exists, preventing misleading partial results.

## 0.17.0 - 2026-07-31

### New features

- CellXplorer opens much faster after install or an update. The backend runs from the installed app folder instead of unpacking a large bundle on every launch, and everyday screens such as your library and project folders appear sooner while heavy scientific libraries load in the background.
- Redesigned Projects view with cycle count, specific capacity, and plot previews in aligned columns; collapsible Analyses and Samples sections; and richer multi-select (including Shift+Up/Down range selection).
- Create a new analysis from selected samples in Projects, place multiple cells as a replicate group from the Cell Database, and start from an empty analysis when you only need a shell.
- Import and compute cycling data faster (~2.6× on real libraries) with improved per-cycle processing.
- Improved protocol segment editor with sticky controls, protocol-aware filters, and show-neighbours expansion.
- Smarter source-file monitoring with weekly schedules, configurable retry delays, and a schedule preview in Settings.
- Clearer in-app update experience: native notifications, readable release notes in the update dialog, and specific guidance when a check fails.
- Optional CellXplorer Beta installs separately with its own library, for users who opt in under App updates.
- After updating from 0.16.x, existing libraries may rebuild scientific caches once. This is expected and improves speed and correctness going forward.

### Bug fixes

- Stop C-rate (rate capability) recognition from starting when the plot is hidden or has no samples selected — this removes unexpected background jobs and Activity noise.
- Fix analysis tab switching after saving a draft plot when you had unsaved work on another tab.
- Fix destructive confirmations so the impact preview no longer flashes a second loading dialog.
- Fix Cell Database row selection, name preview clicks, and dark-mode selected-row contrast.
- Fix same-folder drag-and-drop accidentally removing cells and replicate groups.
- Improve installer updates: wait for running app processes to close, repair uninstaller refresh, and clearer shutdown before NSIS applies an update.

## 0.17.0-beta013 - 2026-07-30

- Prevent hidden or empty C-rate workspaces from starting rate-sweep recognition.

## 0.17.0-beta012 - 2026-07-30

- Explain update-check failures with specific recovery guidance and preserve compact Beta successor compatibility.

## 0.17.0-beta011 - 2026-07-30

### New features

- CellXplorer Beta opens noticeably faster, especially right after install or an update. The backend no longer unpacks a large temporary bundle on every launch — it runs directly from the installed app folder.
- Everyday screens such as your library and project folders appear sooner. Heavy scientific libraries now load in the background and only when a feature actually needs them.

## 0.17.0-beta.10 - 2026-07-29

### New features

- Speed up per-cycle import compute (~2.6× on real libraries) with faster CV-cycle aggregation and status matching.
- Speed up Beta scientific preparation after copying a Stable library with parallel foreground workers until you continue in background.
- Create a new analysis from selected samples in Projects, with an empty-analysis option in the split menu.
- Extend Projects and Cell Database selection with Shift+Up/Down and folder-scoped range rules.
- Place multiple selected cells as a replicate group from the Cell Database, with folder review before commit.
- Render updater release-note headings and bold text in the update modal.
- Ship Beta builds on Python 3.14 so the packaged backend uses the faster zlib-ng runtime.

### Bug fixes

- Fix Cell Database row selection, name preview clicks, and dark-mode selected-row contrast.
- Fix destructive confirmation so impact preflight no longer flashes a second loading modal.

## 0.17.0-beta.9 - 2026-07-29

### Bug fixes

- Fix analysis tab switch after saving a draft plot when changing tabs with unsaved work.
- Fix deferred destructive confirmations when the impact preview modal closes first.

## 0.17.0-beta.8 - 2026-07-29

- Gate Beta startup on scientific cache preparation until it finishes or you continue in background.
- Show clearer setup progress while validating a copied Stable library.
- Block normal library interaction until the one-time preparation gate is resolved.

## 0.17.0-beta.7 - 2026-07-29

- Fix Beta update-channel publication so in-app updates discover new Beta releases automatically.
- Prepare scientific caches after copying a Stable library into Beta, with progress in Settings.
- Preserve offline-source scientific caches during category cleanup.
- Add manual scientific preparation and cache rebuild controls in Settings.

## 0.17.0-beta.6 - 2026-07-29

- - Fix same-folder drag-and-drop removing cells and replicate groups instead of doing nothing.
- - Add collapsible Analyses and Samples sections in the project folder tree.
- - Show cycle count, specific capacity, and plot previews in aligned project explorer columns.
- - Align metric column headers and dividers through section splits; separate the Folders toolbar from the tree.
- - Restore Expand all and Collapse all, with root-folder options in each chevron menu.
- - Add weekly source-monitor schedules, retry delay units, and a schedule preview in Settings.

## 0.17.0-beta.5 - 2026-07-28

- Protocol segment editor: sticky controls, protocol-aware filters, and show-neighbours expansion.
- Repair NSIS upgrades with a fresh uninstaller and clearer pre-install process shutdown.
- Track install instances and gate Beta startup until library bootstrap is resolved.

## 0.17.0-beta.4 - 2026-07-28

- Run NSIS pre-install shutdown through the bundled PowerShell script instead of inline -Command.

## 0.17.0-beta.3 - 2026-07-28

- Wait for install-directory processes and backend locks to clear before NSIS updates.
- Let Beta reuse or replace an existing library with explicit version acknowledgment.

## 0.17.0-beta.2 - 2026-07-28

- Use parent-process-aware relaunch for manual restart and Beta library copy apply.
- Make Beta NSIS and app chrome channel-specific, and regenerate size-specific Beta icons.

## 0.17.0-beta.1 - 2026-07-28

- Add separate Stable and Beta application identities, isolated Beta data, channel-specific signed updates, and explicit Stable-owned Beta installation.

## 0.16.2-beta.1 - 2026-07-27

- Beta release to exercise in-app beta update filtering and the signed updater path.

## 0.16.1 - 2026-07-27

- Show last and next automatic update-check times under App updates settings.

## 0.16.0 - 2026-07-27

- Use native Windows notifications for automatically discovered application updates and open manual update results directly.
- Add a Receive beta versions setting; when off, updates whose version contains "beta" are ignored for automatic and manual checks.

## 0.15.5 - 2026-07-27

- Added an App updates settings tab with configurable automatic-check intervals in seconds, minutes, hours, or days.
- Added an enabled-by-default update discovery toaster toggle; disabling it keeps automatic checks and the power-menu badge active.

## 0.15.4 - 2026-07-27

- Added scripts/bump_version.py to synchronize version declarations and prepend CHANGELOG sections.
- Packaged-backend startup tests now drive the ASGI lifespan directly instead of requiring httpx.

## 0.15.3 - 2026-07-27

- Fixed a critical packaged-install regression where the Python backend could not start:
  recent dependency releases removed `add_event_handler`, so the sidecar crashed during import
  before the UI could connect.
- Moved backend startup/shutdown to FastAPI lifespan and pinned exact Python dependencies so
  CI builds match tested versions.

## 0.15.2 - 2026-07-27

- Restored the chevron on the power-menu button so it reads as a menu control again.
- Manual update checks now open a clear modal with the installed version when the check fails
  or the app is already up to date, instead of a hard-to-see corner notification.
- Fixed GitHub release verification so draft asset metadata is saved as raw API JSON (avoids a
  PowerShell `ConvertTo-Json` failure that blocked publishing).

## 0.15.1 - 2026-07-27

- Published the first GitHub Release with signed updater artifacts and `latest.json`, so
  installed builds can discover and apply updates from the power menu.

## 0.15.0 - 2026-07-27

- Added signed in-app updates from the power menu: automatic checks, update badge,
  release-notes modal, download progress, and branded NSIS installer launch.
- Added automated GitHub release publishing for Windows tags, including signed updater
  artifacts and `latest.json` generation.
- Renamed the power-menu **Automatic updates** section to **Background automation** so
  source monitoring is not confused with application releases.

## 0.14.3 - 2026-07-26

- Draft plots now save through **Save as** in the plot toolbar instead of a separate button on
  the draft card; **Update** remains for edited saved plots.
- Fixed the Cell Library **Check and update** chevron so the **Check only** menu opens reliably.

## 0.14.2 - 2026-07-26

- Fixed the Cycles plot **Reindex remaining cycles** toggle so it immediately closes gaps,
  renumbers the visible cycles, and resets zoom when diagnostic cycles are hidden.

## 0.14.1 - 2026-07-26

- Polished the Cell Database table: fixed column widths across pages, debounced search,
  a two-row sticky toolbar, icon-only row actions, and the same cell hover summary used in
  analyses.
- Reworked the header quick-settings control into a larger power button and moved Debug into
  that menu.
- On Windows, background source checks, cache rebuilds, imports, and other automation now run
  at below-normal process priority so they compete less with the UI.
- Default plot style presets no longer pin empty axes when their saved manual ranges do not
  overlap the plotted data; those axes fall back to Plotly auto-scaling instead.
- Added a canonical visual style guide for future frontend work.

## 0.14.0 - 2026-07-26

- Added a Chargeability analysis tab that finds voltage-controlled charge events from protocol
  meaning (SoC window, current ceiling, and voltage mode) rather than fixed step numbers, then
  plots matched raw curves with SoC, time, current, and capacity axes.
- Added a C-rate (rate-capability) analysis tab that recognizes charge- and discharge-rate sweeps,
  validates executed voltage cutoffs, normalizes retention to a shared reference rate across
  selected cells, and reports charge/discharge asymmetry when both families are present.
- Automatic recognition for C-rate and Chargeability now shows realistic progress, and a read-only
  protocol-structure viewer can highlight the steps that were detected.
- Redesigned Place in folders into a two-pane additive picker with a collapsible folder tree and a
  clear impact summary of what will be filed where.
- Cell Database and Projects folder/replicate workflows gained clearer place-in-folders and
  group/ungroup/explode paths, including converting selections between cells and replicate groups
  without duplicating scientific data.
- Before removing cells or exploding/ungrouping replicates, CellXplorer previews the impact on
  analyses and saved plots. Exploding or deleting a replicate group also strips that group from
  analysis samples so selections do not keep dangling references.
- Unsaved analysis plots are session drafts: cold open restores a saved plot or an empty workspace,
  “Unsaved plot” appears only after New, and leaving a dirty draft prompts Save or Discard.
- Fixed per-cycle capacity and energy aggregation for Neware’s per-step counter reset. CC+CV
  charges now include the CV portion, which corrects understated charge capacity and coulombic
  efficiencies that could previously exceed 100%.
- Added a header quick-settings menu for reload interface, desktop restart, Appearance
  (Auto/Light/Dark for app chrome; plots stay light), and pausing background automation such as
  source monitoring and idle cache warmup.
- Production builds no longer show the browser context menu except on text inputs and explicitly
  marked native menus.
- Fixed a background warmup deadlock where one failed thumbnail lookup could stall saved-plot
  preview generation for the rest of the session.
- Paginated the Cell Database table (25 / 50 / 100 rows per page) with sticky search/actions and a
  second sticky row for the Cells header plus page controls, so paging stays available while
  scrolling; the replicate section keeps its own sticky action row.

## 0.13.0 - 2026-07-23

- Added a dedicated Steps analysis tab built around explicit cell-and-protocol-segment series.
  Multiple segments from the same cell or comparable segments from different protocols can be
  plotted together against occurrence, cycle, or elapsed time, with independent quantity and
  direction controls.
- Added a dedicated DCIR workflow with private protocol segments, automatic long-rest/short-pulse
  suggestions, charge and discharge resistance calculations, absolute or relative-change views,
  and explicit series for each cell, pulse direction, and current condition.
- Added persistent analysis workspace tabs with reordering, recently closed-tab restoration,
  keyboard navigation, background opening, and a performance setting that trades memory use for
  instant switching between mounted analyses.
- Expanded the Analysis Database with clickable sample and plot summaries. Samples open cell or
  replicate previews, saved plots open directly on the correct analysis tab, and plot hover panels
  use dedicated cached 4:3 previews generated by the idle cache coordinator.
- Fixed Time / capacity axis changes so the plotted values now switch together with the label, and
  added areal capacity in mAh/cm2 using cell metadata or a per-analysis electrode-area override.
- Reworked Analysis samples, Steps series, and DCIR series into compact collapsible panels with
  consistent add/edit flows and clearer per-series labels.
- Hardened analysis cache versioning, thumbnail readiness checks, and background invalidation so
  new result schemas and preview formats are rebuilt without discarding unrelated cached results.

## 0.12.1 - 2026-07-21

- Reworked the Analysis Database into a compact research table with sortable and filterable
  columns, adjustable column widths, configurable visible fields, and multi-selection for bulk
  removal.
- Updated analyses are now identified by a restrained teal dot, subtle row tint, and stronger
  title weight instead of the previous yellow warning treatment.
- Analysis summaries now report the unique cells and replicate groups in each selection, count
  saved plots, and reveal their quantities on hover alongside folder and creation/update dates.
- Loading the analysis list now gathers replicate membership and folder context in bulk, avoiding
  repeated database queries as the library grows.

## 0.12.0 - 2026-07-20

- Added "Hide diagnostic cycles" to the cycles plot. Cycling protocols interleave DCIR pulses and
  rate checks among normal cycles, and those land far above and below the real capacity band, which
  compresses the plot to the point of being unreadable. The toggle identifies them from how long
  each cycle took to charge and discharge — never from capacity itself, so a genuinely degrading
  cell is never hidden — and reports both how many cycles were removed and how many remain. The
  sensitivity is adjustable, and the setting starts switched off.
- Hidden cycles never leave the plot: exports still contain every cycle, so re-importing a report
  restores them even when the original source files are gone. A report exported from a filtered plot
  states so above the chart and lists the affected cycles below it, rather than relying on the
  reader to go looking.
- Opening an analysis whose cache is already built is faster again: a cached result is now handed
  back without being unpacked and repacked on the way out, on top of the lookup work in 0.11.1.
- Repackaging the application takes about a minute instead of about four, and produces an installer
  1.2 MB larger.

## 0.11.1 - 2026-07-20

- Opening an analysis whose cache is already built is now about four times faster for cycle plots
  and closer to seven times faster for time/capacity plots. Several costs were paid on every
  request even when nothing needed recomputing: reading a cell's mass, nominal capacity, or
  electrode area loaded every metadata row for that cell, checking whether the cache was still
  valid walked each cell's files one query at a time, the raw instrument headers were decoded and
  discarded, and large results were serialized twice on the way out.
- A cached plot no longer opens a "Preparing..." entry in Activity or costs an extra request; the
  entry now appears only when real work starts.
- Saved-plot thumbnails that are already cached now appear immediately instead of waiting behind
  the generation of an uncached plot on the same page.
- Loading indicators no longer flash for work that finishes quickly. Opening an analysis, switching
  tabs, and drawing saved-plot previews now hold their space silently and only report progress once
  a load has actually been slow, so a fast result appears without a spinner blinking in front of it.
- Global search now matches across entities: searching a cell name together with another term
  surfaces the analyses and saved plots that contain that cell. Results are grouped by kind, and an
  entry that matched through its contents lists the cell names responsible, so it is clear why it
  appeared. The header search box is gone; Ctrl+K is the way in.
- The downloads list no longer scrolls sideways, long filenames are truncated with the full name on
  hover, and a row can be double-clicked to open the file.
- The downloads copy button now places the file itself on the clipboard, so an exported plot can be
  pasted into a presentation or a folder rather than pasting its location as text.
- The downloads badge counts only exports that have not been acted on yet, and clears an entry once
  it is opened, revealed, or copied.

## 0.11.0 - 2026-07-20

- Added a downloads manager beside the activity indicator: every exported plot, data file, and
  portable report is recorded with its location, a popup announces each new download, and the
  history survives restarts. Files can be opened, shown in their folder, copied as a path, or
  deleted, and entries whose file has moved are marked instead of silently disappearing.
- Added global search on Ctrl+K over cells, analyses, saved plots, replicate groups, and folders,
  with fuzzy matching that still finds the intended item when nothing matches exactly. Opening a
  result jumps to the right place: a cell shows its details, a saved plot opens its analysis on the
  matching tab, and a folder opens the project tree expanded to it.
- Added Ctrl+B to collapse and restore the sidebar, plus a toggle beside the application title.
- Plot and data export buttons now download immediately using the current settings; the adjacent
  arrow still opens the export options.
- Added a "Check and prepare now" action to cache settings that rescans saved plots and refreshes
  the ones whose cache is missing or out of date without waiting for the idle delay.
- The import dialog keeps Cancel and Import visible while reviewing long source lists.

## 0.10.0 - 2026-07-19

- Idle preparation no longer re-runs work for plots that are already cached, and builds its queue
  from per-plot prepared markers so saving one plot no longer walks every saved plot.
- Cached analysis results are no longer invalidated by transient source availability changes;
  source-offline and source-changed badges are refreshed from current status at display time.
- Editing a cell's name, archived state, or mass/capacity/area overrides now invalidates and
  requeues only the affected analyses' cached plots.
- Analysis compute activity now distinguishes cells read from cache from the ones re-parsed from
  source, names the analysis in the entry, and summarizes the real work performed.
- Cache settings explain each category with inline help, and the largest-item list supports
  multi-selection (Shift/Ctrl-click) for bulk cleanup.
- Reduced repeated cache-size scanning and per-idle re-fingerprinting through an incremental size
  total and a cheap change probe.

## 0.9.0 - 2026-07-18

- Added configurable scientific and analysis cache budgets, storage inventory, largest-item
  inspection, and safe cleanup controls that protect source-backed data when originals are offline.
- Added low-priority idle preparation of saved analysis results, plot artifacts, and thumbnails,
  with visible activity progress and automatic pause/resume when the user returns.
- Source updates now invalidate and queue only affected analyses, deduplicate repeated refreshes,
  reject obsolete background generations, and yield to plots prepared directly by the user.
- Successfully replaced source files now remove their obsolete Parquet cache after the new cache is
  durable; failed replacements preserve the previous cache for recovery.

## 0.8.0 - 2026-07-18

- Added a fully branded CellXplorer installer and uninstaller with a compact guided flow,
  installation progress, desktop and startup choices, and explicit protection of the user's
  scientific database during uninstall.
- Cell and Analysis Databases now reopen immediately from compact, database-validated startup
  summaries while the backend verifies current records in the background.
- Improved repeated desktop launches by refreshing cells, analyses, replicate groups, and folders
  together, retaining all four summaries consistently, and safely flushing them during quick
  close/reopen cycles.
- Greatly reduced Cell Database list-query overhead by replacing per-cell relationship traversal
  with bounded aggregate loading and keeping scientific cache work outside the page-load path.
- Hardened SQLite startup concurrency with one-time WAL configuration, foreign-key enforcement,
  lock waiting, and retries for transient sidecar or database failures.
- Added a thematic agent knowledge base covering architecture, data ownership, state persistence,
  performance constraints, verification, releases, and Windows packaging.

## 0.7.0 - 2026-07-17

- Saved analysis plots now load more quickly through reusable plot-artifact and thumbnail
  caching, with better cache indexing and cleanup.
- Interactive analysis plots are more responsive on large datasets, using WebGL when supported,
  preserving zoom state, improving hover details, and keeping important extrema visible while
  reducing the number of points drawn.
- Portable analysis reports now have a smoother open-in-CellXplorer workflow, including desktop
  deep links and local report-path inspection.
- Portable imports better preserve original source-file paths and provide safer, clearer source
  reconciliation when matching files by checksum or comparing possible file versions.
- Analysis selections now expose more complete cell and replicate-group information, while
  scientific metadata summaries are loaded more efficiently.
- Added a filename-template editor with clearer token-based editing and preview behavior for
  exported plots and tables.
- Improved desktop integration for portable reports and related Tauri deep-link handling.

## 0.6.0 - 2026-07-17

- Added forward-only database schema revisions with compatibility checks, automatic pre-migration
  backups, migration diagnostics, and clear refusal of databases created by newer app versions.
- Added portable single-HTML analysis reports with selectable saved plots, CSV export, metadata,
  optional gzip-compressed Neware source files, and round-trip import into CellXplorer.
- Portable reports now retain full interactive Plotly figures in normal browsers and faithful
  pre-rendered Plotly SVGs in restricted previews such as Microsoft Teams.
- Added source reconciliation during portable import, including exact-checksum reuse, explicit
  handling of possible older/newer files, analysis renaming, and cell links in the destination
  folder.
- Added a full-width folder-tree destination picker with inline folder creation for portable
  imports, plus rename, move, copy, delete, and drag-and-drop actions for analyses in Projects.
- Embedded report sources can now be downloaded individually from a header dialog or together as
  a ZIP organized into one folder per cell.

## 0.5.0 - 2026-07-16

- Added a unified file and folder import browser with quick-access locations, pinned folders,
  recursive Neware-file discovery, multi-selection tools, per-file previews, and the ability to
  append files from additional locations without losing import work.
- Added editable scientific cell metadata, including electrode-area and active-material presets,
  custom values, and automatic nominal-capacity calculation from material mass.
- Added complete replicate editing and improved cell, folder, and analysis lifecycle handling,
  including non-recycled analysis identities, safer duplication names, and stale-cache cleanup.
- Expanded protocol-aware analysis with selectable protocol segments, charge-CV duration and
  capacity metrics, derivative plots, and configurable styling for low-replicate-count points.
- Added a clean New plot workflow, reusable plot-style presets, custom categorical and sequential
  color palettes, and independent coulombic-efficiency palette and series styling.
- Added token-assisted export filenames for plot and tabular downloads while preserving free-form
  editing, together with improved axis spacing, tick controls, aspect-ratio handling, and export
  fidelity.
- Added Settings pages for scientific metadata presets, plot presets, color palettes, and default
  export filename templates.

## 0.4.0 - 2026-07-15

- Added dedicated coulombic-efficiency overlay controls for per-series colors, line styles,
  markers, marker sizes, and opacity.
- Packaged desktop builds now choose an available local backend port instead of assuming that
  development port `8642` is free.
- The packaged frontend now discovers the actual desktop backend endpoint automatically.
- Downloads fall back to the native Save As dialog or the browser download when settings are
  temporarily unavailable.
- Added packaging-focused backend tests and updated the desktop packaging guidance.

## 2026-07-06

### Improved cell database and imports (`6a1eb73`)

- Refined the cell database toolbar and its everyday controls.
- Imports now run in the background, keeping the application responsive while files are processed.
- Added clearer import results and error handling.

### Faster Neware parsing and previews (`ef9c9d3`)

- Neware files are parsed faster, especially when importing or opening previews.
- Improved cache handling so previously processed data can be reused more efficiently.
- Reduced waiting time for calculated cell data.

## 2026-07-07

### Reworked analysis workspace (`10aea7d`)

- Added a dedicated analysis index for finding, creating, and managing analyses.
- Reworked the analysis editor with clearer analysis settings and more comparison options.
- Improved saved analysis recipes and calculation handling for more consistent results.
- Added support for viewing more battery metrics and analysis results in one workspace.

## 2026-07-09

### Windows desktop app (`bd8297c`)

- Added an installable Windows desktop version of CellXplorer.
- Bundled the frontend and local backend into one desktop application.
- Added desktop icons and installer support.

## 2026-07-13

### Expanded analysis and desktop workflows (`a238f78`)

- Added richer cell detail views and improved library workflows.
- Added protocol information and more useful cell metadata in the interface.
- Expanded project and analysis navigation.
- Added clearer explanations and controls for analysis plots.
- Added activity tracking for important background operations.

## 0.1.1 - 2026-07-13

- Added richer analysis plot legend controls, including outside or inside placement, side selection,
  custom dragged positions, orientation, and horizontal entry sizing.
- Added plotted-data export to CSV and Excel.
- Added decimal-separator and CSV-delimiter preferences for exported data.
- Increased default plot export quality to 300 PPI with larger default image dimensions.

## 0.2.0 - 2026-07-14

- Added a Settings workspace with persistent download-location preferences for browser and
  Windows desktop use.
- Added visible background-job progress, detailed source-check status, and activity history with
  start and finish times.
- Made source checks run in parallel and kept cells synchronized when their files change.
- Improved large cell-library loading by calculating cache-derived totals in the background.
- Refined application scaling, segmented controls, header alignment, and analysis export behavior.

## 0.3.0 - 2026-07-14

- Added background diagnostics, runtime session tracking, and a persistent activity view.
- Added automatic source monitoring with configurable schedules, lightweight metadata scans, and
  retries for files that are still being written.
- Added clear Active, Complete, and Source changing states in the cell database.
