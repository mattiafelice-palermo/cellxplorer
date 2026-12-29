# Plugins

A plugin lets another program open new analyses in CellXplorer. It is a small text file with settings.
It contains no code and cannot run anything. CellXplorer ships without plugins.

Install one in **Settings → Plugins → Install plugin**. CellXplorer shows its name and folders and asks
before installing it. Installing a file with the same `id` replaces the earlier one. The original file is
not needed afterwards. Stable, Beta and Alpha each keep their own plugins.

## The file

JSON in UTF-8, at most 64 KB, named `<id>.cellxplorer-plugin` (`.json` works too).

```json
{
  "cellxplorer_plugin": 1,
  "id": "lab-monitor",
  "name": "Lab monitor",
  "description": "Opens the cells you pick in Lab monitor as a new analysis.",
  "new_analysis_links": {
    "folders": ["\\\\server.example\\share\\cycler files"]
  }
}
```

| Field | Meaning |
| --- | --- |
| `cellxplorer_plugin` | Format version, the number `1`. |
| `id` | Small letters, digits and hyphens, at most 64. The `source` of the program's links must be exactly this. |
| `name` | The program's name as people know it, at most 60 characters. |
| `description` | Optional, one or two sentences, at most 300 characters. |
| `new_analysis_links.folders` | 0 to 8 folders where the files named by the links are. |

All other fields are refused, so a misspelled one is noticed.

**Folders.** Give a full network address such as `\\server.example\share\folder`, with the server's full
name. It works on every computer that can reach the share, whichever drive letter it has there. A drive path
such as `X:\folder` works only where that drive exists. In JSON every `\` is written twice. The folder must
be the one that `rel` in the links starts from. The folders are looked in first, then the user's File search
locations and tracked folders.

Everyone who gets the file can read the address in it, so share it only with people who may know it.

## The links

```
cellxplorer://new-analysis?v=1&z=<payload>        (cellxplorer-beta://, cellxplorer-alpha://)
```

The payload and its limits are described in
[Spec 139](specs/139-plugins-and-new-analysis-links.md#the-link). A link never contains the folder:
any web page can make a link, and CellXplorer must not open an address that a web page chose. Without the
plugin for its `source`, a link is refused.
