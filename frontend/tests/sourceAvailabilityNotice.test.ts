import assert from "node:assert/strict";
import test from "node:test";

import {
  groupSourceNotices,
  isSourceNoticeKind,
  sourceNoticeLabel,
} from "../src/features/analyses/editor/policies/sourceAvailabilityNotice.ts";

const offline = (cellId: number, path: string) => ({
  kind: "source_offline",
  detail: "Source file not found at its last known location.",
  cell_id: cellId,
  cell_name: `Cell ${cellId}`,
  file: path.split("/").pop(),
  path,
});

test("counts Cells, not sources: several missing sources of one Cell are one Cell", () => {
  const notices = groupSourceNotices([
    offline(1, "D:/data/a1.ndax"),
    offline(1, "D:/data/a2.ndax"),
    offline(2, "D:/data/b1.ndax"),
  ]);
  assert.equal(notices.length, 1);
  assert.equal(notices[0].kind, "source_offline");
  assert.equal(notices[0].cells.length, 2);
  assert.deepEqual(notices[0].cells[0].items, ["D:/data/a1.ndax", "D:/data/a2.ndax"]);
  assert.equal(notices[0].label, "2 Cells use source files that can't be found. Plots use saved data.");
  assert.match(notices[0].explanation, /plots remain correct/);
});

test("the same Cell reached twice (group and on its own) is listed once with its path once", () => {
  const notices = groupSourceNotices([offline(3, "D:/x.ndax"), offline(3, "D:/x.ndax")]);
  assert.equal(notices[0].cells.length, 1);
  assert.deepEqual(notices[0].cells[0].items, ["D:/x.ndax"]);
  assert.equal(notices[0].label, "1 Cell uses a source file that can't be found. Plots use saved data.");
});

test("mixed kinds give one notice per kind in a fixed order; other badges are left alone", () => {
  const notices = groupSourceNotices([
    { kind: "cell_archived", detail: "", cell_id: 4, cell_name: "Old" },
    { kind: "source_changed", detail: "", cell_id: 5, cell_name: "Edited", file: "e.ndax" },
    offline(6, "D:/gone.ndax"),
    { kind: "cache_missing", detail: "", cell_id: 7, cell_name: "Raw" },
    { kind: "cache_missing", detail: "", cell_id: 8, cell_name: "Raw 2" },
    { kind: "newer_parser", detail: "" },
  ]);
  assert.deepEqual(notices.map((n) => n.kind), ["source_offline", "source_changed", "cache_missing", "cell_archived"]);
  assert.equal(notices[1].label, "1 Cell has a source file that changed since it was read. Plots use saved data.");
  assert.deepEqual(notices[1].cells[0].items, ["e.ndax"]);
  assert.equal(notices[2].label, "2 Cells have data that isn't prepared for this analysis yet.");
  assert.equal(notices[3].label, "1 Cell is archived. Plots use saved data.");
  assert.deepEqual(notices[3].cells[0].items, []);
  assert.equal(isSourceNoticeKind("newer_parser"), false);
});

test("wording is singular and plural by Cell count and by file count", () => {
  assert.equal(sourceNoticeLabel("source_offline", 1, 2), "1 Cell uses source files that can't be found. Plots use saved data.");
  assert.equal(sourceNoticeLabel("source_changed", 3, 3), "3 Cells have source files that changed since they were read. Plots use saved data.");
  assert.equal(sourceNoticeLabel("cache_missing", 1), "1 Cell has data that isn't prepared for this analysis yet.");
  assert.equal(sourceNoticeLabel("cell_archived", 2), "2 Cells are archived. Plots use saved data.");
});

test("no badges, no notices; an old badge without a path falls back to the file name", () => {
  assert.deepEqual(groupSourceNotices(undefined), []);
  const [notice] = groupSourceNotices([{ kind: "source_offline", detail: "", cell_id: 9, cell_name: "C", file: "c.ndax" }]);
  assert.deepEqual(notice.cells[0].items, ["c.ndax"]);
});
