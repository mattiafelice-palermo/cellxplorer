// Revision 1 of Spec 126.16: "Connect an assistant" in Settings -> AI connection.
// Pure choice list and default-name logic, free of React so node tests can check it.

import type { McpConfigDetect, McpConfigTarget } from "../../api.ts";

export type ConnectChoiceId = McpConfigTarget | "other";

export interface ConnectChoice {
  id: ConnectChoiceId;
  /** The button text on the chooser. */
  label: string;
  /** The app name a new connection is called unless the user edits it. */
  defaultName: string;
  /** The guided setup target, or null for "Other MCP client". */
  target: McpConfigTarget | null;
  /** "Found on this PC" / "Not found on this PC"; null when not applicable or not yet known. */
  status: string | null;
}

const ASSISTANTS: ReadonlyArray<{ id: McpConfigTarget; label: string }> = [
  { id: "codex", label: "Codex" },
  { id: "claude_desktop", label: "Claude Desktop" },
];

export const OTHER_CLIENT_LABEL = "Other MCP client";
export const OTHER_CLIENT_NAME = "AI client";
export const NAME_HINT = "Only a label, so you can tell connections apart";

/** The supported assistants first, then Other. Status follows the detect query; unknown while it loads. */
export function connectChoices(detected: McpConfigDetect | undefined): ConnectChoice[] {
  const choices: ConnectChoice[] = ASSISTANTS.map(({ id, label }) => ({
    id,
    label,
    defaultName: label,
    target: id,
    status: detected ? (detected[id] ? "Found on this PC" : "Not found on this PC") : null,
  }));
  choices.push({ id: "other", label: OTHER_CLIENT_LABEL, defaultName: OTHER_CLIENT_NAME, target: null, status: null });
  return choices;
}

/** "Codex", then "Codex 2", "Codex 3" ... the first name no existing client has (case-insensitive). */
export function defaultConnectionName(base: string, existingNames: readonly string[]): string {
  const taken = new Set(existingNames.map((name) => name.trim().toLowerCase()));
  if (!taken.has(base.toLowerCase())) return base;
  for (let n = 2; ; n += 1) {
    const candidate = `${base} ${n}`;
    if (!taken.has(candidate.toLowerCase())) return candidate;
  }
}

export function connectButtonLabel(choice: ConnectChoice): string {
  return choice.target ? `Connect ${choice.label}` : "Add client";
}

/** The success sentence after a guided setup wrote the file. */
export function connectedMessage(client: string): string {
  return `Added CellXplorer to ${client}. Restart ${client}, then press Test next to it.`;
}
