import assert from "node:assert/strict";
import test from "node:test";

import {
  actionsOldestFirst,
  aiHeaderLabel,
  approvalButtons,
  approvalNotificationText,
  grantsLabel,
  unannouncedApprovals,
  aiSavedNewAnalysis,
  copyTitle,
  exportStyleForRequest,
  modelCopySize,
  pngDimensions,
  pollBackoffMs,
  savedAnalysisSignature,
  showAiActivity,
  taskStatePresentation,
} from "../src/features/mcp/mcpPolicy.ts";
import { serveRenderQueue } from "../src/features/mcp/mcpRenderQueue.ts";

const style = { export_width: 2000, export_height: 1250, export_aspect_ratio: "view", other: 1 };

test("a width-only request sets the pixel width and keeps the plot's aspect", () => {
  const next = exportStyleForRequest(style, { width: 1600, height: null });
  assert.equal(next.export_width, 1600);
  assert.equal(next.export_aspect_ratio, "view");
  assert.equal(next.export_height, 1250);
  assert.equal(style.export_width, 2000, "the input is not changed");
});

test("a width and height request pins the output size with the custom aspect", () => {
  const next = exportStyleForRequest(style, { width: 900, height: 700 });
  assert.deepEqual([next.export_width, next.export_height, next.export_aspect_ratio], [900, 700, "custom"]);
  assert.equal(next.other, 1);
});

test("model copy is made only above 1600 px on a side and keeps the aspect", () => {
  assert.equal(modelCopySize(1600, 1200), null);
  assert.deepEqual(modelCopySize(4000, 2000), { width: 1600, height: 800 });
  assert.deepEqual(modelCopySize(1000, 3200), { width: 500, height: 1600 });
});

test("a PNG reports the size in its header, not the requested one", () => {
  const head = new Uint8Array(24);
  head.set([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a], 0);
  const view = new DataView(head.buffer);
  view.setUint32(16, 999);
  view.setUint32(20, 499);
  assert.deepEqual(pngDimensions(head), { width: 999, height: 499 });
  assert.equal(pngDimensions(new TextEncoder().encode("<svg xmlns='http://www.w3.org/2000/svg'>")), null);
  assert.equal(pngDimensions(head.slice(0, 20)), null);
});

test("backoff doubles from one second to a 30 second cap", () => {
  assert.deepEqual([0, 1, 2, 3, 4, 5, 6, 9].map(pollBackoffMs), [0, 1000, 2000, 4000, 8000, 16000, 30000, 30000]);
});

test("header label shows while a task works or an approval waits", () => {
  assert.equal(aiHeaderLabel(0), null);
  assert.equal(aiHeaderLabel(2), "AI · 2 working");
  assert.equal(aiHeaderLabel(0, 1), "AI · approval needed");
  assert.equal(aiHeaderLabel(3, 2), "AI · approval needed");
});

test("approval card buttons map to the four decisions", () => {
  const buttons = approvalButtons("create");
  assert.deepEqual(buttons.map((button) => button.decision), ["once", "category", "all", "deny"]);
  assert.deepEqual(buttons.map((button) => button.label), [
    "Allow once",
    "Allow creating new things for this session",
    "Allow everything for this session",
    "Deny",
  ]);
  assert.equal(buttons[0].primary, true);
  assert.equal(buttons[3].primary, false);
  assert.match(approvalButtons("change")[1].label, /changing existing things/);
});

test("a request asked every time offers only Allow once and Deny (Spec 126.18)", () => {
  assert.deepEqual(approvalButtons("change", true).map((button) => button.decision), ["once", "deny"]);
  assert.deepEqual(approvalButtons("change", false).map((button) => button.decision), ["once", "category", "all", "deny"]);
});

test("approval notifications are bounded, single-line and announced once", () => {
  assert.deepEqual(approvalNotificationText(null, "Save a new analysis 'A'"), {
    client: "An AI client", summary: "save a new analysis 'A'",
  });
  const text = approvalNotificationText("Codex\n", `x\ny${"z".repeat(500)}`);
  assert.equal(text.client, "Codex");
  assert.equal(text.summary.includes("\n"), false);
  assert.equal(text.summary.length <= 240, true);
  const announced = new Set(["a_1"]);
  assert.deepEqual(unannouncedApprovals([{ approval_id: "a_1" }, { approval_id: "a_2" }], announced), [{ approval_id: "a_2" }]);
});

test("session grants are described", () => {
  assert.equal(grantsLabel("all"), "Everything allowed");
  assert.equal(grantsLabel([]), "No session grants");
  assert.equal(grantsLabel(["create", "change"]), "Allowed: creating new things, changing existing things");
});

test("the AI view shows when the connection is on or tasks exist", () => {
  assert.equal(showAiActivity(false, 0), false);
  assert.equal(showAiActivity(true, 0), true);
  assert.equal(showAiActivity(false, 1), true);
});

test("copy titles", () => {
  assert.equal(copyTitle("WP7 retention"), "WP7 retention (copy)");
  assert.equal(copyTitle("WP7 retention", 3), "WP7 retention (copy 3)");
  assert.equal(copyTitle("  "), "AI task (copy)");
});

test("state labels and action order", () => {
  assert.equal(taskStatePresentation("working").label, "Working");
  assert.equal(taskStatePresentation("failed").color, "orange");
  assert.deepEqual(actionsOldestFirst([{ seq: 3 }, { seq: 1 }, { seq: 2 }]).map((a) => a.seq), [1, 2, 3]);
});

test("the render loop serves one request at a time, backs off on errors and stops on abort", async () => {
  const controller = new AbortController();
  const events: string[] = [];
  const script: Array<string | Error | null> = ["a", new Error("net"), null, "b", new Error("off")];
  const sleeps: number[] = [];
  let active = 0;
  await serveRenderQueue<string>(
    {
      next: async () => {
        const item = script.shift();
        if (item === undefined) {
          controller.abort();
          return null;
        }
        if (item instanceof Error) throw item;
        return item;
      },
      draw: async (request) => {
        active += 1;
        assert.equal(active, 1);
        events.push(`draw ${request}`);
        if (request === "b") throw new Error("draw failed");
        active -= 1;
      },
      sleep: async (ms) => {
        sleeps.push(ms);
      },
      statusOf: (error) => ((error as Error).message === "off" ? 403 : null),
    },
    controller.signal,
  );
  assert.deepEqual(events, ["draw a", "draw b"]);
  assert.deepEqual(sleeps, [1000, 5000]);
});

test("an abort during a pending poll ends the loop without sleeping", async () => {
  const controller = new AbortController();
  let slept = false;
  await serveRenderQueue<string>(
    {
      next: async () => {
        controller.abort();
        throw new Error("aborted");
      },
      draw: async () => undefined,
      sleep: async () => {
        slept = true;
      },
    },
    controller.signal,
  );
  assert.equal(slept, false);
});

test("a newly saved AI analysis refreshes the lists once; the first poll only records", () => {
  const tasks = [{ saved_analysis_id: 7 }, { saved_analysis_id: null }, { saved_analysis_id: 3 }];
  assert.equal(savedAnalysisSignature(tasks), "3,7");
  assert.equal(aiSavedNewAnalysis(null, "3,7"), false);
  assert.equal(aiSavedNewAnalysis("3,7", "3,7"), false);
  assert.equal(aiSavedNewAnalysis("3", "3,7"), true);
  assert.equal(aiSavedNewAnalysis("", "9"), true);
  // A task expiring removes an ID; nothing new to show.
  assert.equal(aiSavedNewAnalysis("3,7", "7"), false);
});

import { isStaleRenderRequest } from "../src/features/mcp/mcpRenderQueue.ts";

test("only an already-answered render request is ignored; other refusals are reported", () => {
  assert.equal(isStaleRenderRequest(409, "This figure request is no longer waiting for an image."), true);
  assert.equal(isStaleRenderRequest(404, "No such figure request."), true);
  assert.equal(isStaleRenderRequest(404, "No such analysis"), false);
  assert.equal(isStaleRenderRequest(500, "no longer waiting"), false);
});
