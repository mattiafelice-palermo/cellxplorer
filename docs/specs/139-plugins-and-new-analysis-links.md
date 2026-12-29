# 139 — Plugins, and new analyses from another program's link

**Status:** Implemented on `feature/139-desk-new-analysis-link` and checked in an installed test build with the
first sender, awaiting the owner's approval (not merged).
**Branch:** `feature/139-desk-new-analysis-link`, from `main` at 0.29.0-alpha.101.
**Source:** the owner's request document from the Electrolyte Desk repository (2026-12-28), changed by the
owner's review on 2026-12-29 (see Amendment 1). This spec is the source of truth from here on.
**Plugin format:** [docs/plugins.md](../plugins.md).

A lab's own program lists the cells on its cyclers. The user ticks some and clicks a button; the browser
opens a `cellxplorer://new-analysis` link. CellXplorer comes to the front or starts, shows what the link
asks for, and after the user confirms imports the missing files, creates the analysis and opens it. This
works only for programs whose plugin the user installed.

## Amendment 1: plugins (owner, 2026-12-29)

The first version named Electrolyte Desk in the app and had a setting for its folder. Only one lab uses
that program, so it does not belong in CellXplorer.

- CellXplorer ships the general feature and no plugin. Nothing in the app names a particular program.
- A plugin is a small file with settings and no code. The owner chose this over plugins with their own
  code, which could read or change the library and would need their own safety checks and updates.
- The plugin gives the network address of the program's files, so nobody chooses a folder. The address is
  not in the link: any web page can make a link, and opening an address from one could send the user's
  Windows sign-in to a stranger's server.
- The Desk's plugin is made and offered in its own project.

## Amendment 2: install links (owner, 2026-12-29)

A web page can install its plugin with one click, without a file to download and find again. The link
`cellxplorer://install-plugin?v=1&z=…` carries the whole plugin, so CellXplorer downloads nothing. It opens
the same confirmation as a file, with the name and folders. If a plugin with that `id` is installed and uses
other folders, the dialog says so and names them, because any page can make such a link. If it is the same, the
dialog says it is already installed. Installing from a file stays, for computers without the web page.

## The new-analysis link

```
cellxplorer://new-analysis?v=1&z=<payload>
cellxplorer-beta://new-analysis?v=1&z=<payload>
cellxplorer-alpha://new-analysis?v=1&z=<payload>
```

- `z`: the request as UTF-8 JSON, raw DEFLATE (RFC 1951), then base64url without padding.
- `d`: the same JSON in base64url, uncompressed, instead of `z`.
- `v`: `1`. Anything else is refused with "This link needs a newer CellXplorer."

```json
{
  "v": 1,
  "source": "lab-monitor",
  "name": "ABC-LE-101 · 2026-01-02",
  "cells": [
    {
      "path": "/mnt/share/ABC-LE/2026/10101/XY_ABC-LE_10101_01.ndax",
      "rel": "ABC-LE/2026/10101/XY_ABC-LE_10101_01.ndax",
      "file": "XY_ABC-LE_10101_01.ndax",
      "sample": "XY_ABC-LE_10101_01",
      "formulation": "ABC-LE-101",
      "batch": "01",
      "started": "2026-01-02 16:45:00",
      "cycler": { "server": "PC-A", "devType": 24, "devID": 59, "unit": 7, "channel": 7, "test": 1748 }
    }
  ]
}
```

`source` is the `id` of the sender's plugin. `rel` is the path below the plugin's folder. `rel`, `formulation`,
`batch` and `started` may be `null`.

## Claims checked against the code

| Claim in the request | Finding |
| --- | --- |
| `accepts_deep_link` accepts only `import-analysis` | True, by prefix, so `import-analysisX` also passed. Links are now split at the end of the host. |
| `take_pending_deep_link` serves a cold start | True, but a running app also left the handled link pending, so a window reload would open it again. The new link is taken when it is handled. |
| `.ndax` TestInfo holds the same device, unit, channel and test | True. The parsed header keeps `TestInfo.TestInfo.DevType/DevID/UnitID/ChlID/TestID`. |
| Offer the share's UNC path by default | Not in the app. It is in the plugin, see decision 1. |
| 409 on a taken name | True, but only after the import would have run. The name is also checked before importing. |

## Decisions

1. **No built-in program or folder.** The repository never contains real share paths, folder names or
   researcher names. They come from the plugin the user installs.
   - The plugin is stored as text in the library's `app_settings` (key `plugins`), at most 20. There is no
     schema change. It is checked when installed and again when read.
   - The window sends the text of a file or the whole install link; no path reaches the server. The user
     confirms the name and the folders before it is installed.
   - Folders are full drive or network paths. Device paths (`\\?\`, `\\.\`) and web servers written as
     shares (`\\server@80\…`) are refused.
   - A link whose plugin is missing is refused with 409 before the library or the disk is looked at. The
     dialog names the missing plugin and opens Settings → Plugins.
2. **Nothing without confirmation.** Reading a link only decodes it, reads the library database and
   checks that files exist. It imports, creates, downloads and saves nothing.
3. **The link is untrusted input.**
   - At most 32,768 characters (Windows passes a link on the command line); at most 1 MiB decompressed,
     enforced while decompressing; the stream must end exactly where the data ends.
   - 1 to 200 cells. Every field has a type and a length or range. Unknown fields are ignored.
   - Control and text-direction characters are removed from every text that is shown.
   - `path` is never opened. Only its last folder names are used, under the rules for `rel`.
   - `rel`, `file` and those folder names are split at `/` and `\`. A component that is empty, `.`, `..`,
     ends with a dot or space, is a Windows device name or contains `:` or another character Windows
     forbids makes the path unsafe. An absolute, drive or UNC path is unsafe for the same reasons. An
     unsafe cell is listed as not found with that reason and never reaches the disk. The joined path is
     also checked to be inside its folder.
   - Only `.ndax` files.
4. **Decode in the backend** (`deep_links.py`, `analysis_links.py` and `plugins.py` in
   `backend/app/services/`), which is easier to test and is where the library and the file rules live. The
   shell only routes the link by kind.
5. **Two calls.** `POST /api/analysis-links/read` answers at once from the database. `POST
   /api/analysis-links/locate` looks for the remaining files with a deadline, so the dialog is usable
   while an unreachable share is waited for.
6. **Ambiguous is shown, never guessed.**
7. **Online-only files are not downloaded silently.** They are listed as online only with their size
   and left out until the user ticks one box that names the total download, unless **Download without
   asking** is on. Their header is never read to compare the test.

## Finding each file

The test identity is device type, device, unit, channel and test number, all five equal.

1. **In the library.** Sources of a Cell with the link's file name.
   - A source whose path ends with `rel`, whole folder names, any case, `\` and `/` alike, matches. If its
     recorded test is known and is another one, it does not count: the cell is left out with "The Cell
     with this file records another test."
   - Otherwise a source whose recorded test equals the link's test matches.
   - Matches in one Cell give that Cell. Matches in several Cells are narrowed by the test; if more than
     one Cell is left, the line is ambiguous and names them.
   - An archived Cell is not used and its file is not imported again. The line says to restore it.
2. **On disk.** The known folders are the plugin's folders, the enabled File search locations and the folders
   of continued-Cell folder tracking, in that order, without repeats, at most 64.
   - `rel` is joined to each folder. When the end of the folder repeats the beginning of `rel`, the
     overlap is used once, so a location that starts below the share's top works.
   - The first existing file wins.
   - If there is none, or `rel` is null, the last folder names of `path` are tried under each folder, and
     the file search catalog is asked for the file name. These matches count only if the file's header
     records the same test. Two different files that both do are ambiguous.
3. **Not found**, with the reason: no folder set, a folder that did not answer (named), the file is not
   in the known folders, a file of that name records another test, or an unsafe path.

Every folder is first asked whether it answers, all at once on daemon threads, for at most 4 seconds.
Files are looked for only in folders that answered. The whole call ends within 12 seconds. A folder that
is still being asked is not asked again by a second call. File name order, not network order, decides.

A cell given twice (same Cell or same file) goes into the analysis once.

## The install dialog

Title: **Install plugin**. It shows the plugin's name, description and folders, and **Cancel** and **Install**.
The same dialog serves a link and a file.

- Another version of an installed plugin: the button is **Replace**. If the folders differ, a warning names the
  installed plugin and its folders.
- The same plugin again: "This plugin is already installed." and **Close**.
- A damaged link or a file that is not a plugin: the reason and **Close**. Nothing changes.

`Settings → Plugins` lists the installed plugins with **Install from file** and **Remove**.

## The new-analysis dialog

Title: **New analysis from** and the plugin's name. Without the plugin a **Plugin needed** notice
names it and offers **Open plugin settings**.

- **Name**, filled in, focused and required.
- The cells, one line each: sample name, formulation and batch when known, and the status: **In
  library**, **Will be imported**, **Not found**, **Ambiguous**, **Online only**, with the reason below
  when there is one. While files are looked for the line shows **Looking for the file**.
- When a new Cell cannot keep its file name because a Cell already has that name, it gets a number, as in
  `name (2)`, and the line says so before the user confirms.
- When a file is missing, **Check again**.
- **Cancel** and **Create analysis (N cells)**. The button is disabled with no cells: an empty analysis is
  never created.

On confirm:

1. Check that the name is free. If not, show it under the field; nothing is imported.
2. Inspect the files (`/api/imports/inspect-paths`, with its progress). A file whose content is already a
   Cell uses that Cell. A file that cannot be read, or whose header cannot be read, changes its line to not
   found and the dialog returns to the list, with the smaller count, for the user to decide. Nothing has
   been imported at that point.
3. Register (`/api/imports/cells`) with the same defaults as the import dialog, except that a new Cell is
   always named after its file: the name is shown before the file is read, so a barcode is not known yet.
   Preparing the data goes on in the background as usual.
4. `POST /api/analyses` with the Cells in the order of the link, then open it in the editor.

**Cancel** before registration imports nothing. Registration itself cannot be interrupted, as in the
import dialog: cancelling then closes the dialog, says that the cells are still being imported, and no
analysis is created. If creating the analysis fails after the import, the dialog stays open, keeps the
imported Cells and does not import again.

A second link replaces the first in an idle dialog. During an import it is refused with a notice.

## API

| Route | Purpose |
| --- | --- |
| `POST /api/analysis-links/read` `{link}` | Name and cells with their library status. 400 with a clear message for a bad link. |
| `POST /api/analysis-links/locate` `{link}` | The same list after looking on disk, and the folders that did not answer. |
| `POST /api/analysis-links/name-check` `{title}` | Whether the analysis name is free. |
| `GET /api/plugins` | The installed plugins. |
| `POST /api/plugins/check` `{text}` or `{link}` | What it would install, and the installed plugin it would replace. Changes nothing. |
| `POST /api/plugins` `{text}` or `{link}`, `DELETE /api/plugins/{id}` | Install or replace; remove. Both are in the activity log, without the folders. |

`read` and `locate` each decode the link: the server keeps no state for it.

## Shell

`AppChannel::deep_link_kind` returns `ImportAnalysis`, `NewAnalysis` or `InstallPlugin` for the channel's own
scheme only. `queue_deep_link` emits `portable-import-requested` for the first and `app-link-requested` for the
other two, which the window tells apart by the link. A cold start keeps the link pending until the window asks
for it. The window then waits until the backend answers and first-launch setup is over before it opens the dialog. The
**What's new** tour stays closed while a link is open and comes back later.

## Out of scope

Plugins with code, a plugin catalog or automatic plugin updates; the sending program; storing the formulation
and batch as Cell metadata; choosing between ambiguous files in the dialog; continuing an existing Cell from
a link; formats other than `.ndax`.

## Tests

- Plugins: format, limits, folders, install links, replace, remove, a link without its plugin.
- Decoding: `z`, `d`, accents, other versions, truncated, malformed and oversized payloads, field limits.
- Paths: traversal, absolute, drive, UNC, device names, trailing dots.
- Library: suffix with either separator and any case, test identity, several Cells, archived.
- Disk: overlap, first folder wins, missing, unreachable folder within the deadline, name with header
  check, ambiguity, online only without a read.
- Rust: kinds per channel and the event of each.
- Frontend: submission plan, order, duplicates, cancelled and failed steps, link routing.
- By hand in the running app, light and dark.

### Installed app (2026-12-29)

A test build with its own name, install folder and empty library answered `cellxplorer-alpha://` on the owner's
PC. It ran with a separate Edge profile on a Windows desktop that is not shown. The links came from real clicks
on the sender's page in local development, and the files were read from the real network folder.

| Check | Result |
| --- | --- |
| New-analysis link without the plugin | **Plugin needed**, naming it. |
| Install link, confirmed | Installed. The same link again: already installed. |
| Install link with `z` and `d` for the three schemes, and the file, from the sender's code | All accepted, same content. |
| Three cells | Found through the plugin's folder, imported, analysis opened with the cells in the link's order. |
| 139 cells | 3 in the library, 136 found in about 8 seconds, none missing or ambiguous. Cancelled without importing. |
| Both links with CellXplorer closed | It starts and opens the dialog. |
| A link while CellXplorer runs | The running window takes it; no second copy starts. |

It found two defects, both fixed and checked again: a link that started CellXplorer asked before the backend
was ready ("Failed to fetch"), and the **What's new** tour opened together with the dialog.

Not covered: the question a browser asks before it opens another program, which was allowed beforehand in the
test profile.
