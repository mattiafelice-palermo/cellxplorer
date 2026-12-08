import assert from "node:assert/strict";
import test from "node:test";
import {
  EMPTY_IMPORT_FOLDER_HISTORY,
  nextImportFolder,
  previousImportFolder,
  recordImportFolderNavigation,
  recordImportFolderVisit,
  type ImportFolderHistory,
} from "../src/importFolderHistory.ts";

test("Back reverses a breadcrumb jump instead of walking to the parent", () => {
  let history: readonly string[] = [];
  for (const path of ["C:\\data", "C:\\data\\outer", "C:\\data\\outer\\inner", "C:\\"]) {
    history = recordImportFolderVisit(history, path);
  }
  assert.equal(previousImportFolder(history), "C:\\data\\outer\\inner");
  history = recordImportFolderVisit(history, previousImportFolder(history)!, previousImportFolder(history));
  assert.deepEqual(history, ["C:\\data", "C:\\data\\outer", "C:\\data\\outer\\inner"]);
  assert.equal(previousImportFolder(history), "C:\\data\\outer");
});

test("refresh and equivalent path spellings preserve history without loops", () => {
  const history = ["C:\\data", "C:\\data\\inner"];
  assert.equal(recordImportFolderVisit(history, "c:/DATA/inner/"), history);
  assert.equal(previousImportFolder([]), null);
  assert.equal(previousImportFolder(["C:\\data"]), null);
  const failedBack = recordImportFolderVisit(history, "C:\\data\\inner", "C:\\data");
  assert.equal(failedBack, history);
});

test("navigation is bounded, immutable and allows a new branch after Back", () => {
  const history = Array.from({length: 100}, (_, i) => `C:\\data\\${i}`);
  const next = recordImportFolderVisit(history, "D:\\other");
  assert.equal(next.length, 100);
  assert.equal(history[0], "C:\\data\\0");
  const back = recordImportFolderVisit(next, previousImportFolder(next)!, previousImportFolder(next));
  const branch = recordImportFolderVisit(back, "E:\\new");
  assert.equal(branch.at(-1), "E:\\new");
  assert.equal(branch.includes("D:\\other"), false);
});

function visit(...paths: string[]): ImportFolderHistory {
  return paths.reduce((history, path) => recordImportFolderNavigation(history, path), EMPTY_IMPORT_FOLDER_HISTORY);
}
const back = (history: ImportFolderHistory) => {
  const target = previousImportFolder(history.visits)!;
  return recordImportFolderNavigation(history, target, { kind: "back", target });
};
const forward = (history: ImportFolderHistory) => {
  const target = nextImportFolder(history)!;
  return recordImportFolderNavigation(history, target, { kind: "forward", target });
};

test("Back and Forward move through history like a browser", () => {
  let history = visit("C:\\a", "C:\\b", "C:\\c");
  assert.equal(nextImportFolder(history), null, "nothing forward before Back");
  history = back(history);
  history = back(history);
  assert.deepEqual(history.visits, ["C:\\a"]);
  assert.equal(previousImportFolder(history.visits), null);
  assert.equal(nextImportFolder(history), "C:\\b");
  history = forward(history);
  assert.deepEqual(history.visits, ["C:\\a", "C:\\b"]);
  assert.equal(nextImportFolder(history), "C:\\c");
  history = forward(history);
  assert.deepEqual(history, { visits: ["C:\\a", "C:\\b", "C:\\c"], forward: [] });
});

test("any new navigation clears the forward entries", () => {
  // A click, Up, a typed path or a Quick access entry are all plain visits.
  for (const target of ["C:\\a\\child", "C:\\", "D:\\typed", "C:\\Users\\Desktop"]) {
    const afterBack = back(visit("C:\\a", "C:\\b"));
    assert.equal(nextImportFolder(afterBack), "C:\\b");
    const next = recordImportFolderNavigation(afterBack, target);
    assert.deepEqual(next.forward, []);
    assert.deepEqual(next.visits, ["C:\\a", target]);
  }
  // A Forward request that lands elsewhere (the folder moved) is a new visit too.
  const afterBack = back(visit("C:\\a", "C:\\b"));
  const elsewhere = recordImportFolderNavigation(afterBack, "C:\\fallback", { kind: "forward", target: "C:\\b" });
  assert.deepEqual(elsewhere, { visits: ["C:\\a", "C:\\fallback"], forward: [] });
});

test("refresh and failed Back or Forward keep both directions", () => {
  const afterBack = back(visit("C:\\a", "C:\\b", "C:\\c"));
  assert.equal(recordImportFolderNavigation(afterBack, "c:/B/"), afterBack, "refresh");
  // A failed request is never recorded; the listing of the current folder returns.
  assert.equal(recordImportFolderNavigation(afterBack, "C:\\b", { kind: "forward", target: "C:\\c" }), afterBack);
  assert.equal(recordImportFolderNavigation(afterBack, "C:\\b", { kind: "back", target: "C:\\a" }), afterBack);
  assert.equal(previousImportFolder(afterBack.visits), "C:\\a");
  assert.equal(nextImportFolder(afterBack), "C:\\c");
});

test("Back after a breadcrumb jump still reverses the jump and offers Forward to it", () => {
  let history = visit("C:\\data", "C:\\data\\outer", "C:\\data\\outer\\inner", "C:\\");
  history = back(history);
  assert.deepEqual(history.visits, ["C:\\data", "C:\\data\\outer", "C:\\data\\outer\\inner"]);
  assert.equal(nextImportFolder(history), "C:\\");
});

test("forward entries are bounded", () => {
  let history = visit(...Array.from({ length: 120 }, (_, i) => `C:\\data\\${i}`));
  for (let i = 0; i < 99; i += 1) history = back(history);
  assert.equal(history.visits.length, 1);
  assert.equal(history.forward.length, 99);
  assert.ok(history.forward.length <= 100);
});
