# Plugins

A plugin lets another program open new analyses in CellXplorer. It is a small text with settings.
It contains no code and cannot run anything. CellXplorer ships without plugins.

There are two ways to install one:

- **From the program's web page**, with an install link (below). Nothing is downloaded.
- **From a file**, in **Settings → Plugins → Install from file**.

Both show the plugin's name and folders, and nothing is installed until the user agrees. A plugin with the
same `id` replaces the earlier one, with a warning when its folders are different. Stable, Beta and Alpha
each keep their own plugins.

## The content

JSON in UTF-8, at most 64 KB. As a file it is named `<id>.cellxplorer-plugin` (`.json` works too).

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

Everyone who gets the plugin can read the address in it, so offer it only to people who may know it.

## The install link

```
cellxplorer://install-plugin?v=1&z=<payload>        (cellxplorer-beta://, cellxplorer-alpha://)
```

`<payload>` is the content above, compressed with raw DEFLATE (RFC 1951) and written in base64url without
padding. `d=<payload>` instead of `z` takes it in base64url without compression. The whole link is at most
32,768 characters.

A web page cannot know whether a plugin is installed, so keep the install button in view. Opening the link
again is harmless: CellXplorer says that the plugin is already installed.

## The new-analysis links

```
cellxplorer://new-analysis?v=1&z=<payload>
```

The payload is packed in the same way. It and its limits are described in
[Spec 139](specs/139-plugins-and-new-analysis-links.md#the-new-analysis-link). These links never
contain the folder: any web page can make a link, and CellXplorer must not open an address the user has not
agreed to. Without the plugin for its `source`, a new-analysis link is refused.
