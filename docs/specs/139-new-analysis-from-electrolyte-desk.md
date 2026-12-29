# 139 — New analysis from an Electrolyte Desk link

**Status:** Implemented on `feature/139-desk-new-analysis-link`, awaiting review (not merged).
**Branch:** `feature/139-desk-new-analysis-link`, from `main` at 0.29.0-alpha.101.
**Source:** the owner's request document from the Electrolyte Desk repository (2026-12-28). This spec
is the source of truth from here on. The sending side is `shared/cellxplorerLink.ts` there.

Electrolyte Desk is the lab's web app. Its Channel monitor lists the cells on the Neware cyclers. The
user ticks some and clicks **Open in CellXplorer**; the browser opens a `cellxplorer://new-analysis`
link. CellXplorer comes to the front or starts, shows what the link asks for, and after the user
confirms imports the missing files, creates the analysis and opens it.

## The link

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
  "source": "electrolyte-desk",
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

`rel`, `formulation`, `batch` and `started` may be `null`.

## Claims checked against the code

| Claim in the request | Finding |
| --- | --- |
| `accepts_deep_link` accepts only `import-analysis` | True, by prefix, so `import-analysisX` also passed. Links are now split at the end of the host. |
| `take_pending_deep_link` serves a cold start | True, but a running app also left the handled link pending, so a window reload would open it again. The new link is taken when it is handled. |
| `.ndax` TestInfo holds the same device, unit, channel and test | True. The Desk only sends cells whose file it already matched on that key. The parsed header keeps `TestInfo.TestInfo.DevType/DevID/UnitID/ChlID/TestID`. |
| Offer the share's UNC path by default | Not done, see decision 1. |
| 409 on a taken name | True, but only after the import would have run. The name is also checked before importing. |

## Decisions

1. **No built-in folder.** The repository never contains real share paths, folder names or researcher
   names. The folder of the Desk's files is an optional setting, empty by default. File search locations
   and tracked folders are searched without it, so it is needed only when the files are elsewhere, and the
   field says so. It can be set in the dialog or in Settings → File search.
2. **Nothing without confirmation.** Reading a link only decodes it, reads the library database and
   checks that files exist. It imports, creates, downloads and saves nothing.
3. **The link is untrusted input.**
   - At most 32,768 characters (the Desk refuses its own links over 30,000); at most 1 MiB decompressed,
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
4. **Decode in the backend** (`backend/app/services/desk_links.py`), which is easier to test and is
   where the library and the file rules live. The shell only routes the link by kind.
5. **Two calls.** `POST /api/desk-links/read` answers at once from the database. `POST
   /api/desk-links/locate` looks for the remaining files with a deadline, so the dialog is usable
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
2. **On disk.** The known folders are the Desk folder, the enabled File search locations and the folders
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

## The dialog

Title: **New analysis from Electrolyte Desk**.

- **Name**, filled in, focused and required.
- The cells, one line each: sample name, formulation and batch when known, and the status: **In
  library**, **Will be imported**, **Not found**, **Ambiguous**, **Online only**, with the reason below
  when there is one. While files are looked for the line shows **Looking for the file**.
- When a new Cell cannot keep its file name because a Cell already has that name, it gets a number, as in
  `name (2)`, and the line says so before the user confirms.
- When a file is missing, the Desk folder field and **Check again**.
- **Cancel** and **Create analysis (N cells)**. The button is disabled with no cells: an empty analysis is
  never created.

On confirm:

1. Check that the name is free. If not, show it under the field; nothing is imported.
2. Inspect the files (`/api/imports/inspect-paths`, with its progress). A file whose content is already a
   Cell uses that Cell. A file that cannot be read, including one whose header cannot be read, changes its line to not found and the dialog returns
   to the list, with the smaller count, for the user to decide. Nothing has been imported at that point.
3. Register (`/api/imports/cells`) with the same defaults as the import dialog, except that a new Cell is
   always named after its file: the name is shown before the file is read, so a barcode is not known yet. Preparing the data goes on
   in the background as usual.
4. `POST /api/analyses` with the Cells in the order of the link, then open it in the editor.

**Cancel** before registration imports nothing. Registration itself cannot be interrupted, as in the
import dialog: cancelling then closes the dialog, says that the cells are still being imported, and no
analysis is created. If creating the analysis fails after the import, the dialog stays open, keeps the
imported Cells and does not import again.

A second link replaces the first in an idle dialog. During an import it is refused with a notice.

## API

| Route | Purpose |
| --- | --- |
| `POST /api/desk-links/read` `{link}` | Name and cells with their library status. 400 with a clear message for a bad link. |
| `POST /api/desk-links/locate` `{link}` | The same list after looking on disk, and the folders that did not answer. |
| `POST /api/desk-links/name-check` `{title}` | Whether the analysis name is free. |
| `GET`/`PUT /api/desk-links/folder` | The Desk folder. Absolute drive or UNC path, or empty. |

Both read calls decode the link again: the server keeps no state for it.

## Shell

`AppChannel::deep_link_kind` returns `ImportAnalysis` or `NewAnalysis` for the channel's own scheme only.
`queue_deep_link` emits `portable-import-requested` or `new-analysis-requested`. A cold start keeps the
link pending until the window asks for it.

## Out of scope

Changing Electrolyte Desk; storing the formulation and batch as Cell metadata; choosing between ambiguous
files in the dialog; continuing an existing Cell from a link; formats other than `.ndax`.

## Tests

- Decoding: `z`, `d`, accents, other versions, truncated, malformed and oversized payloads, field limits.
- Paths: traversal, absolute, drive, UNC, device names, trailing dots.
- Library: suffix with either separator and any case, test identity, several Cells, archived.
- Disk: overlap, first folder wins, missing, unreachable folder within the deadline, name with header
  check, ambiguity, online only without a read.
- Rust: kinds per channel and the event of each.
- Frontend: submission plan, order, duplicates, cancelled and failed steps, link routing.
- By hand in the running app, light and dark. The real link from a browser and the cold start need an
  installed build.
