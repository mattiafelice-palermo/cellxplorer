import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

import { NEVER_SHARED, SHARE_FIELDS } from "../src/features/mcp/mcpAccessPolicy.ts";
import {
  APP_LABELS, HELP_FACTS, HELP_SECTIONS, HELP_SOURCE, SETTINGS_LABELS, resolveHelpText, tokensIn,
} from "../src/features/mcp/mcpHelpContent.ts";
import { POLICY_ROWS } from "../src/features/mcp/mcpPolicy.ts";

const source = (path: string) => readFileSync(new URL(`../src/${path}`, import.meta.url), "utf8");
const settingsSource = source("components/AiConnectionSettings.tsx");

function everyText(): string[] {
  return HELP_SOURCE.flatMap((section) => [section.title, ...section.blocks.flatMap((block) => [block.text ?? "", ...(block.items ?? [])])]);
}

test("the help has the sections a scientist needs, each with content", () => {
  assert.deepEqual(
    HELP_SECTIONS.map((section) => section.id),
    ["what-it-does", "what-leaves", "approvals", "control", "codex", "claude-desktop", "examples", "bulk-and-raw", "files-imports-index", "limits"],
  );
  for (const section of HELP_SECTIONS) {
    assert.ok(section.title.length > 0, section.id);
    assert.ok(section.blocks.length > 0, section.id);
    for (const block of section.blocks) assert.ok(block.text || block.items?.length || block.code, section.id);
  }
});

test("every [[name]] and {{number}} token resolves; none is left in the shown text", () => {
  const labelKeys = new Set([...Object.keys(SETTINGS_LABELS), ...Object.keys(APP_LABELS)]);
  for (const text of everyText()) {
    const { labels, facts } = tokensIn(text);
    for (const key of labels) assert.ok(labelKeys.has(key), `unknown label token ${key}`);
    for (const key of facts) assert.ok(key in HELP_FACTS, `unknown number token ${key}`);
  }
  const shown = JSON.stringify(HELP_SECTIONS);
  assert.doesNotMatch(shown, /\[\[|\]\]|\{\{|\}\}/);
  assert.equal(resolveHelpText("[[test]] {{maxTasks}}"), `${SETTINGS_LABELS.test} ${HELP_FACTS.maxTasks}`);
});

test("the settings page renders the labels the help names", () => {
  for (const key of Object.keys(SETTINGS_LABELS)) {
    if (key === "addToCodex" || key === "addToClaudeDesktop" || key === "help") continue;
    assert.ok(settingsSource.includes(`SETTINGS_LABELS.${key}`), `AiConnectionSettings does not render ${key}`);
  }
  assert.ok(source("features/mcp/AiHelp.tsx").includes("SETTINGS_LABELS.help"));
  assert.ok(settingsSource.includes("SETTINGS_LABELS.addToCodex") && settingsSource.includes("SETTINGS_LABELS.addToClaudeDesktop"));
  assert.ok(settingsSource.includes("<AiHelp />"));
  // The CellXplorer settings the help names by plain word are the real policy categories and share fields.
  assert.deepEqual(POLICY_ROWS.map((row) => row.label), ["Work", "Create", "Change"]);
  const helpText = everyText().join("\n");
  for (const row of POLICY_ROWS) assert.match(resolveHelpText(helpText), new RegExp(String.raw`\b${row.label}\b`));
  assert.deepEqual(SHARE_FIELDS.map((field) => field.key).sort(), ["channel", "notes", "paths", "user_metadata"]);
});

test("names of buttons and tabs elsewhere in the app are the ones the help uses", () => {
  const center = source("components/ActivityCenter.tsx");
  const watch = source("features/mcp/AiTaskWatch.tsx");
  assert.ok(center.includes(`>${APP_LABELS.activityCenter}<`));
  assert.ok(center.includes(`${APP_LABELS.aiActivity}</Tabs.Tab>`));
  assert.ok(center.includes(APP_LABELS.openCopy));
  for (const label of [APP_LABELS.takeOver, APP_LABELS.handBack, APP_LABELS.release, APP_LABELS.exportRecord, APP_LABELS.sentRecord]) {
    assert.ok(watch.includes(label), `AiTaskWatch does not show "${label}"`);
  }
  // The answers are offered by the bridge in the AI client's question (Spec 126.20), not by the app.
  const bridge = readFileSync(new URL("../../backend/app/mcp_bridge.py", import.meta.url), "utf8");
  for (const label of [APP_LABELS.allowOnce, APP_LABELS.allowChanges, APP_LABELS.deny]) {
    assert.ok(bridge.includes(`"${label}"`), `the bridge does not offer "${label}"`);
  }
});

test("what never leaves the computer matches the access settings", () => {
  const leaves = HELP_SOURCE.find((section) => section.id === "what-leaves");
  assert.ok(leaves);
  const never = (leaves.blocks.find((block) => block.items)?.items ?? []).join(" ").toLowerCase();
  for (const word of ["barcodes", "remarks", "device", "raw source files", "activity log", "cell notes"]) {
    assert.ok(never.includes(word), `the "never" list misses ${word}`);
  }
  assert.ok(never.includes("file paths") && never.includes("unless you tick"), "paths are shared only when ticked");
  for (const word of ["Barcodes", "remarks", "device identifiers"]) {
    assert.ok(NEVER_SHARED.includes(word), `NEVER_SHARED no longer says ${word}`);
  }
});

test("the example questions are five to eight, each a question or a request", () => {
  const examples = HELP_SECTIONS.find((section) => section.id === "examples");
  assert.ok(examples);
  const items = examples.blocks.find((block) => block.items)?.items ?? [];
  assert.ok(items.length >= 5 && items.length <= 8, `${items.length} examples`);
  for (const item of items) assert.ok(item.length > 20 && /[?.]$/.test(item), item);
});

test("the Codex line is the one the settings page tells the scientist to add", () => {
  const codex = HELP_SECTIONS.find((section) => section.id === "codex");
  const code = codex?.blocks.find((block) => block.code)?.code;
  assert.equal(code, 'default_tools_approval_mode = "writes"');
  assert.ok(settingsSource.includes(code!.replaceAll('"', "&quot;")) || settingsSource.includes(code!));
});

test("the help states that no model decides approvals and what may be deleted", () => {
  const text = resolveHelpText(everyText().join("\n")).toLowerCase();
  assert.match(text, /no language model inside cellxplorer decides/);
  // Specs 126.18-126.20: only an analysis, each time allowed once, in the client's question.
  assert.match(text, /delete an analysis only after you allow that one deletion in the ai client's question/);
  assert.match(text, /started by a script or a shell instead of by the client itself, is refused at once/);
  assert.match(text, /never in its own window/);
  assert.match(text, /cells, files and source data are never deleted/);
  assert.match(text, /deleting an analysis always asks/);
});
