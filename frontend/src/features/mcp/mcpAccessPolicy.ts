// Spec 126.14: pure policy for the access section of Settings -> AI connection.
// Kept free of React so node tests can load it.

import type { McpAccess, McpClient, McpConfigTarget, McpSettingsUpdate } from "../../api.ts";

export const SHARE_FIELDS: ReadonlyArray<{ key: keyof McpAccess["share"]; label: string; description: string }> = [
  { key: "channel", label: "Instrument channel", description: "The tester channel each source was recorded on." },
  { key: "notes", label: "Cell notes", description: "The free-text note you wrote on a cell." },
  { key: "user_metadata", label: "User metadata entries", description: "Entries you added to a cell yourself, not the file's own header." },
  {
    key: "paths",
    label: "File paths and checksums",
    description:
      "Where each source file is on your disk, and its sha256 checksum, also for many cells at once. Paths show real file and folder names even when Hide real names is on.",
  },
];

export const NEVER_SHARED = "Barcodes, remarks and device identifiers are never shared.";

export interface FolderChoice {
  id: number;
  label: string;
}

interface FolderLike {
  id: number;
  name: string;
  children: FolderLike[];
}

/** Every folder as an indented, searchable choice, parents before children. */
export function folderChoices(folders: readonly FolderLike[]): FolderChoice[] {
  const out: FolderChoice[] = [];
  const walk = (nodes: readonly FolderLike[], trail: string[]) => {
    for (const node of nodes) {
      const path = [...trail, node.name];
      out.push({ id: node.id, label: path.join(" / ") });
      walk(node.children ?? [], path);
    }
  };
  walk(folders, []);
  return out;
}

/** The update that switches scope: "Whole library" or the chosen folders. Choosing no folder is allowed: the assistant then reaches nothing. */
export function scopeUpdate(mode: "library" | "folders", folderIds: readonly number[]): McpSettingsUpdate {
  if (mode === "library") return { scope: { mode: "library" } };
  return { scope: { mode: "folders", folder_ids: [...folderIds] } };
}

/** One sentence that says what the assistant can reach, for the section header. */
export function scopeSummary(access: McpAccess | undefined, folderCount: number): string {
  if (!access || access.scope.mode === "library") return "The assistant can use the whole library.";
  const chosen = access.scope.folder_ids.length;
  if (chosen === 0) return "The assistant cannot reach any cell, group or analysis until you choose folders.";
  return `The assistant can only use cells, replicate groups and analyses placed in ${chosen} of ${folderCount} folder${folderCount === 1 ? "" : "s"} (and the folders inside them).`;
}

export function lastCallText(client: Pick<McpClient, "last_call_at">, now = Date.now()): string {
  if (!client.last_call_at) return "Never used";
  const seconds = Math.max(0, Math.round((now - Date.parse(client.last_call_at)) / 1000));
  if (seconds < 60) return "Used just now";
  if (seconds < 3600) return `Used ${Math.floor(seconds / 60)} min ago`;
  if (seconds < 86400) return `Used ${Math.floor(seconds / 3600)} h ago`;
  return `Used ${Math.floor(seconds / 86400)} d ago`;
}

export const CONFIG_TARGETS: ReadonlyArray<{ target: McpConfigTarget; label: string }> = [
  { target: "claude_desktop", label: "Claude Desktop" },
  { target: "codex", label: "Codex" },
];

/** A fresh key is shown once. This is the sentence that says what to do with it. */
export const KEY_NOTICE =
  "This key is shown only now. CellXplorer keeps only a fingerprint of it, so it cannot be shown again. Copy it into the AI client, or choose New key later.";
