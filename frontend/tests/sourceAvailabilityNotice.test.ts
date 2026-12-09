import assert from "node:assert/strict";
import test from "node:test";

import {
  SOURCE_NOTICE_COLORS,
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
    { kind: "newer_calc", detail: "" },
  ]);
  assert.deepEqual(notices.map((n) => n.kind), ["source_offline", "source_changed", "cache_missing", "cell_archived"]);
  assert.equal(notices[1].label, "1 Cell has a source file that changed since it was read. Plots use saved data.");
  assert.deepEqual(notices[1].cells[0].items, ["e.ndax"]);
  assert.equal(notices[2].label, "2 Cells have data that isn't prepared for this analysis yet.");
  assert.equal(notices[3].label, "1 Cell is archived. Plots use saved data.");
  assert.deepEqual(notices[3].cells[0].items, []);
  assert.equal(isSourceNoticeKind("newer_calc"), false, "a single analysis-wide badge stays a badge");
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

test("review M2: a parser bump's per-source newer-parser badges become one notice counting Cells", () => {
  const badges = [];
  for (let cell = 1; cell <= 3; cell += 1) {
    for (let source = 1; source <= 5; source += 1) {
      badges.push({
        kind: "newer_parser",
        detail: `run-${cell}-${source}.mpr computed with parser bm:gcpl22; bm:gcpl23 available — recompute?`,
        cell_id: cell,
        cell_name: `Cell ${cell}`,
        file: `run-${cell}-${source}.mpr`,
      });
    }
  }
  const notices = groupSourceNotices(badges);
  assert.equal(notices.length, 1);
  const [notice] = notices;
  assert.equal(notice.kind, "newer_parser");
  assert.equal(notice.cells.length, 3);
  assert.equal(notice.cells[0].items.length, 5);
  assert.equal(notice.label, "3 Cells were read with an earlier file reader. Plots use saved data.");
  assert.match(notice.explanation, /plots remain correct/);
  // Review round 2 (L6): Recompute re-reads a file on this computer; the others keep the earlier reading.
  assert.match(notice.explanation, /again with the newer version where the file is on this computer/);
  assert.match(notice.explanation, /online only keeps the earlier reading until it is downloaded or Download without asking is on/);
  // Review round 6 (M1): a network file is never read again on a render; the startup check or an update does it.
  assert.match(notice.explanation, /network share keeps the earlier reading until the app checks it and reads it again in the background/);
  assert.match(notice.explanation, /can't be found until it is back/);
  // Owner item 3: the fallback is only for a change that adds display data; other older readings need the file.
  assert.match(notice.explanation, /when the newer version only adds display data, the earlier reading stays/);
  assert.match(notice.explanation, /For any other change, Recompute needs to read the file itself\.$/);
  assert.equal(SOURCE_NOTICE_COLORS.newer_parser, "gray", "neutral: cached data, nothing wrong");
  assert.equal(sourceNoticeLabel("newer_parser", 1), "1 Cell was read with an earlier file reader. Plots use saved data.");
});

test("review M2: Cells left out for a missing continuation source are one red notice", () => {
  const notices = groupSourceNotices([
    { kind: "newer_parser", detail: "", cell_id: 2, cell_name: "B", file: "b.mpr" },
    { kind: "continuation_source_missing", detail: "", cell_id: 1, cell_name: "A" },
    { kind: "continuation_source_missing", detail: "", cell_id: 1, cell_name: "A" },
    { kind: "continuation_source_missing", detail: "", cell_id: 3, cell_name: "C" },
    { kind: "source_offline", detail: "", cell_id: 4, cell_name: "D", path: "D:/d.ndax" },
  ]);
  assert.deepEqual(notices.map((n) => n.kind), ["source_offline", "continuation_source_missing", "newer_parser"]);
  assert.equal(notices[1].label, "2 Cells are left out: a source in their chain has no prepared data.");
  assert.deepEqual(notices[1].cells.map((cell) => cell.items), [[], []]);
  assert.equal(SOURCE_NOTICE_COLORS.continuation_source_missing, "red");
  assert.equal(sourceNoticeLabel("continuation_source_missing", 1), "1 Cell is left out: a source in its chain has no prepared data.");
});

test("review round 5 (H1): the newer-reader notice says changed files keep the earlier reading", () => {
  const [notice] = groupSourceNotices([{ kind: "newer_parser", detail: "", cell_id: 1, cell_name: "A", file: "a.mpr" }]);
  assert.match(notice.explanation, /unchanged since it was last checked/);
  assert.match(notice.explanation, /changed \(or may have changed\) until it is updated from source/);
});

test("review round 5 (L4): Cells left out because a source is stored online only are one light-blue notice", () => {
  const notices = groupSourceNotices([
    { kind: "cache_missing", detail: "", cell_id: 1, cell_name: "A" },
    { kind: "source_online_only", detail: "", cell_id: 1, cell_name: "A", file: "a.mpr" },
    { kind: "source_online_only", detail: "", cell_id: 1, cell_name: "A", file: "a.mpr" },
    { kind: "source_offline", detail: "", cell_id: 2, cell_name: "B", path: "D:/b.ndax" },
  ]);
  assert.deepEqual(notices.map((n) => n.kind), ["source_offline", "source_online_only", "cache_missing"]);
  const online = notices[1];
  assert.equal(online.label, "1 Cell is left out: a source file is stored online only.");
  assert.deepEqual(online.cells[0].items, ["a.mpr"]);
  assert.match(online.explanation, /would download it, so it was not read/);
  assert.match(online.explanation, /Download without asking in Settings → File search, then Recompute/);
  assert.equal(SOURCE_NOTICE_COLORS.source_online_only, "blue");
  assert.equal(sourceNoticeLabel("source_online_only", 2, 3), "2 Cells are left out: source files are stored online only.");
});

test("review round 8 L1: the preparation notice promises Recompute only for a file it can read", () => {
  const [notice] = groupSourceNotices([{ kind: "cache_missing", detail: "", cell_id: 1, cell_name: "Raw" }]);
  assert.match(notice.explanation, /Recompute prepares it when its source file can be read/);
  assert.match(notice.explanation, /can't be found or is stored online only has its own notice/);
  assert.doesNotMatch(notice.explanation, /Recompute prepares it\.$/);
  // An online-only source with no prepared data is one notice, as the backend sends it.
  const notices = groupSourceNotices([
    { kind: "source_online_only", detail: "", cell_id: 2, cell_name: "Cloud", file: "c.mpr" },
  ]);
  assert.deepEqual(notices.map((n) => n.kind), ["source_online_only"]);
});

test("owner item 6: the changed-file and missing-continuation explanations follow singular and plural", () => {
  const changed = (files: string[]) => groupSourceNotices(
    files.map((file) => ({ kind: "source_changed", detail: "", cell_id: 1, cell_name: "A", file })),
  )[0].explanation;
  assert.match(changed(["a.ndax"]), /^The source file changed on disk after it was read\./);
  assert.match(changed(["a.ndax", "b.ndax"]), /^The source files changed on disk after they were read\./);
  const missing = (cellIds: number[]) => groupSourceNotices(
    cellIds.map((id) => ({ kind: "continuation_source_missing", detail: "", cell_id: id, cell_name: `C${id}` })),
  )[0].explanation;
  assert.match(missing([1]), /so this Cell is left out of the plots until its sources are prepared\.$/);
  assert.match(missing([1, 2]), /so these Cells are left out of the plots until their sources are prepared\.$/);
});
