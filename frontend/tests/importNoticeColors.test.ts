import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

import { ONLINE_ONLY_ICON_COLOR } from "../src/cloudFiles.ts";

// Spec 131 F4: light blue marks online-only files in the import dialogs (an owner
// decision, Spec 129 I). Information notices in the same dialogs (the similar-file
// notice, import notes, source notes and the step-2 summary) are neutral gray, so
// the two never read as the same state.
const IMPORT_SURFACES = [
  "../src/pages/InboxPage.tsx",
  "../src/components/ImportSourcePreview.tsx",
  "../src/components/ContinuedImportEditor.tsx",
  // The Cell source chain lists online-only sources and folder-tracking files too.
  "../src/components/ContinuationManagementPanel.tsx",
];

test("online-only files keep their light blue", () => {
  assert.match(ONLINE_ONLY_ICON_COLOR, /blue/);
});

test("import information notices do not use the online-only blue", () => {
  for (const relative of IMPORT_SURFACES) {
    const source = readFileSync(fileURLToPath(new URL(relative, import.meta.url)), "utf8");
    const blue = source.split("\n")
      .map((line, index) => ({ line, number: index + 1 }))
      .filter(({ line }) => /["']blue["']|--mantine-color-blue-/.test(line));
    assert.deepEqual(blue, [], `${relative} uses blue outside ONLINE_ONLY_ICON_COLOR`);
  }
});
