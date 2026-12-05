import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

import {
  connectButtonLabel, connectChoices, connectedMessage, defaultConnectionName,
} from "../src/features/mcp/mcpConnectPolicy.ts";
import { CONFIG_TARGETS } from "../src/features/mcp/mcpAccessPolicy.ts";

test("one choice per supported target, then Other", () => {
  const choices = connectChoices(undefined);
  assert.deepEqual(choices.map((choice) => choice.id), ["codex", "claude_desktop", "other"]);
  assert.deepEqual(
    choices.filter((choice) => choice.target).map((choice) => choice.target).sort(),
    CONFIG_TARGETS.map((entry) => entry.target).sort(),
  );
  assert.deepEqual(choices.map((choice) => choice.defaultName), ["Codex", "Claude Desktop", "AI client"]);
  assert.equal(choices[2].label, "Other MCP client");
});

test("found status follows detection, never blocks, and Other has none", () => {
  assert.deepEqual(connectChoices(undefined).map((c) => c.status), [null, null, null]);
  const found = connectChoices({ codex: true, claude_desktop: false });
  assert.deepEqual(found.map((c) => c.status), ["Found on this PC", "Not found on this PC", null]);
});

test("the default name is the app name, numbered when taken, case-insensitively", () => {
  assert.equal(defaultConnectionName("Codex", []), "Codex");
  assert.equal(defaultConnectionName("Codex", ["Claude Desktop"]), "Codex");
  assert.equal(defaultConnectionName("Codex", ["codex"]), "Codex 2");
  assert.equal(defaultConnectionName("Codex", ["Codex", "CODEX 2", " codex 3 "]), "Codex 4");
  assert.equal(defaultConnectionName("AI client", ["AI client"]), "AI client 2");
});

test("button and success texts", () => {
  const [codex, desktop, other] = connectChoices(undefined);
  assert.equal(connectButtonLabel(codex), "Connect Codex");
  assert.equal(connectButtonLabel(desktop), "Connect Claude Desktop");
  assert.equal(connectButtonLabel(other), "Add client");
  assert.equal(connectedMessage("Codex"), "Added CellXplorer to Codex. Restart Codex, then press Test next to it.");
});

test("the settings page renders the chooser, the name hint and no free-text add row", () => {
  const page = readFileSync(new URL("../src/components/AiConnectionSettings.tsx", import.meta.url), "utf8");
  assert.ok(page.includes("SETTINGS_LABELS.connectAssistant"));
  assert.ok(page.includes("NAME_HINT") && page.includes("connectButtonLabel"));
  assert.ok(!page.includes("For example Claude Desktop"));
});
