import assert from "node:assert/strict";
import test from "node:test";

import { taskStatePresentation } from "../src/features/mcp/mcpPolicy.ts";
import {
  MAX_NOTES,
  WATCH_POLL_MS,
  canComment,
  canHandBack,
  canTakeOver,
  changeInvalidationKeys,
  collapseAnnouncements,
  changeNotificationText,
  changeTarget,
  changesPending,
  changesToAnnounce,
  figureNeedsRefresh,
  formatBytes,
  holdErrorMessage,
  noteSlotsLeft,
  sentEntryLine,
  sentTotals,
  sessionSentLabel,
  watchFigureKey,
  watchRefetchInterval,
  watchSelectedPlot,
} from "../src/features/mcp/mcpVisibilityPolicy.ts";

const plots = [
  { plot_key: "p1", family: "cycles", name: "Retention" },
  { plot_key: "p2", family: "dcir", name: "DCIR" },
];

test("the watch panel polls every two seconds while open and stops when the task is gone", () => {
  assert.equal(WATCH_POLL_MS, 2000);
  assert.equal(watchRefetchInterval(true, false), 2000);
  assert.equal(watchRefetchInterval(true, true), false);
  assert.equal(watchRefetchInterval(false, false), false);
});

test("the figure is rebuilt only when the revision or the shown plot changes", () => {
  assert.equal(figureNeedsRefresh(null, { plotKey: "p1", revision: 1 }), true);
  assert.equal(figureNeedsRefresh({ plotKey: "p1", revision: 3 }, { plotKey: "p1", revision: 3 }), false);
  assert.equal(figureNeedsRefresh({ plotKey: "p1", revision: 3 }, { plotKey: "p1", revision: 4 }), true);
  assert.equal(figureNeedsRefresh({ plotKey: "p1", revision: 3 }, { plotKey: "p2", revision: 3 }), true);
  // The query key carries exactly those inputs, so a poll with no change is a cache hit.
  assert.deepEqual(watchFigureKey("t_a", "p1", 3), watchFigureKey("t_a", "p1", 3));
  assert.notDeepEqual(watchFigureKey("t_a", "p1", 3), watchFigureKey("t_a", "p1", 4));
  assert.notDeepEqual(watchFigureKey("t_a", "p1", 3), watchFigureKey("t_a", "p2", 3));
});

test("the plot tab follows the choice while it exists and falls back to the first plot", () => {
  assert.equal(watchSelectedPlot(plots, null), "p1");
  assert.equal(watchSelectedPlot(plots, "p2"), "p2");
  assert.equal(watchSelectedPlot(plots, "p9"), "p1", "a removed plot falls back");
  assert.equal(watchSelectedPlot([], "p1"), null);
});

test("take over and hand back follow the task's state", () => {
  assert.equal(canTakeOver("ready"), true);
  assert.equal(canTakeOver("working"), true);
  assert.equal(canTakeOver("failed"), true);
  assert.equal(canTakeOver("held"), false);
  assert.equal(canTakeOver("finished"), false);
  assert.equal(canHandBack("held"), true);
  assert.equal(canHandBack("ready"), false);
  assert.deepEqual(taskStatePresentation("held"), { label: "You took over", color: "yellow" });
});

test("comments need text, fit the limit and share the 50-note limit with the assistant's notes", () => {
  assert.equal(noteSlotsLeft(10, 5), MAX_NOTES - 15);
  assert.equal(noteSlotsLeft(40, 20), 0);
  assert.equal(canComment("  ", 0, 0), false);
  assert.equal(canComment("Check the rate.", 0, 0), true);
  assert.equal(canComment("x".repeat(2001), 0, 0), false);
  assert.equal(canComment("x".repeat(2000), 0, 0), true);
  assert.equal(canComment("hello", 30, 20), false);
  assert.equal(canComment("hello", 30, 19), true);
});

test("hold errors keep the backend's sentence and say plainly when the task is gone", () => {
  assert.equal(holdErrorMessage(404, "whatever"), "This task is no longer available.");
  assert.equal(holdErrorMessage(409, "You have already taken over this task."), "You have already taken over this task.");
  assert.equal(holdErrorMessage(null, ""), "CellXplorer could not do that.");
});

test("sent-record lines show sizes, names, counts and figures but never values", () => {
  assert.equal(formatBytes(900), "900 B");
  assert.equal(formatBytes(2048), "2.0 kB");
  assert.equal(formatBytes(31 * 1024), "31 kB");
  assert.equal(formatBytes(3 * 1024 * 1024), "3.0 MB");
  const entry = { tool: "get_task_values", bytes: 31 * 1024, names: ["WP7", "WP8"], value_count: 2400, figures: 0, figure_format: null, error: false };
  assert.equal(sentEntryLine(entry), "get task values · 31 kB · 2 names · 2,400 numbers");
  assert.equal(
    sentEntryLine({ tool: "render_figure", bytes: 5000, names: [], value_count: 0, figures: 1, figure_format: "png", error: false }),
    "render figure · 4.9 kB · 1 PNG figure",
  );
  assert.ok(sentEntryLine({ ...entry, error: true }).endsWith("error"));
  assert.equal(sentEntryLine({ ...entry, names: [], value_count: 1 }), "get task values · 31 kB · 1 number");
  assert.equal(sentTotals([], 0), "Nothing has been sent yet.");
  assert.equal(sentTotals([entry, entry], 3), "5 results sent · 62 kB · 3 older not listed");
  assert.equal(sessionSentLabel(undefined), "Nothing sent yet");
  assert.equal(sessionSentLabel({ count: 1, bytes: 2048 }), "1 result sent · 2.0 kB");
});

test("change notifications: the first look records, later ones announce only new events", () => {
  const events = [{ seq: 4, text: "a" }, { seq: 5, text: "b" }, { seq: 6, text: "c" }];
  assert.deepEqual(changesToAnnounce(null, 6, events), { announce: [], seen: 6 });
  assert.deepEqual(changesToAnnounce(4, 6, events), { announce: [events[1], events[2]], seen: 6 });
  assert.deepEqual(changesToAnnounce(6, 6, []), { announce: [], seen: 6 });
  assert.equal(changesPending(null, 3), true);
  assert.equal(changesPending(3, 3), false);
  assert.equal(changesPending(3, 4), true);
  assert.equal(changesPending(3, undefined), false);
});

test("change notification text is single-line, bounded and names a client", () => {
  assert.deepEqual(changeNotificationText({ client_name: null, text: "saved analysis 'X'" }), {
    client: "An AI client",
    text: "saved analysis 'X'",
  });
  const cleaned = changeNotificationText({ client_name: "Co\ndex", text: `renamed\n\tcell ${"z".repeat(500)}` });
  assert.equal(cleaned.client, "Co dex");
  assert.ok(!/[\n\t]/.test(cleaned.text));
  assert.ok(cleaned.text.length <= 240);
});

test("a notification click goes to a task or an analysis and nothing else", () => {
  assert.deepEqual(changeTarget({ targetKind: "task", targetId: "t_AbC-12" }), { kind: "task", id: "t_AbC-12" });
  assert.deepEqual(changeTarget({ targetKind: "analysis", targetId: "42" }), { kind: "analysis", id: 42 });
  for (const bad of [
    { targetKind: "analysis", targetId: "../4" },
    { targetKind: "analysis", targetId: "" },
    { targetKind: "task", targetId: "a b" },
    { targetKind: "file", targetId: "1" },
    { targetKind: "", targetId: "" },
  ]) {
    assert.equal(changeTarget(bad), null);
  }
});

test("each change names the views it makes stale", () => {
  const keys = (text: string, kind: "analysis" | "task" | "" = "", id = "") =>
    changeInvalidationKeys({ text, target_kind: kind, target_id: id }).map((key) => key.join(":"));
  assert.ok(keys("added 2 plots to analysis 'X'", "analysis", "7").includes("analysis:7"));
  assert.ok(keys("saved analysis 'X'", "analysis", "7").includes("analyses"));
  assert.ok(keys("renamed cell 'a' to 'b'").includes("cells"));
  assert.ok(keys("created replicate group 'G'").includes("replicate-groups"));
  assert.ok(keys("exported values to f.csv", "task", "t1").includes("downloads-history"));
  assert.ok(keys("filed analysis 'X'", "analysis", "7").includes("tree"));
  assert.ok(keys("did something new").includes("cells"));
  assert.ok(keys("saved analysis 'X'", "analysis", "7").includes("activity"));
});

test("more than three announcements collapse into one summary", () => {
  const event = (n: number) => ({ client_name: "Claude", text: `renamed ${n}`, target_kind: "" as const, target_id: "" });
  assert.equal(collapseAnnouncements([event(1), event(2), event(3)]).length, 3);
  const summary = collapseAnnouncements([event(1), event(2), event(3), event(4)]);
  assert.equal(summary.length, 1);
  assert.match(summary[0].text, /4 changes/);
});
