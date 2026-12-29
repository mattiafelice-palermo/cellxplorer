import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
// Loaded here, not in the test: the first file of a Node process to need the compiler pays about a second.
import ts from "typescript";

import {
  ANALYSIS_WORKSPACE_STORAGE_KEY,
  parseAnalysisWorkspace,
  saveAnalysisWorkspace,
} from "../src/features/analyses/workspace/analysisWorkspace.ts";

test("analysis workspace parser rejects invalid persisted data", () => {
  assert.deepEqual(parseAnalysisWorkspace(null), { version: 1, tabs: [], closedTabs: [] });
  assert.deepEqual(parseAnalysisWorkspace("not json"), { version: 1, tabs: [], closedTabs: [] });
  assert.deepEqual(parseAnalysisWorkspace(JSON.stringify({ version: 2, tabs: [] })), {
    version: 1,
    tabs: [],
    closedTabs: [],
  });
});

test("analysis workspace parser keeps unique valid analysis tabs", () => {
  const snapshot = parseAnalysisWorkspace(
    JSON.stringify({
      version: 1,
      tabs: [
        { id: 4, title: "First", path: "/analyses/4" },
        { id: 4, title: "Duplicate", path: "/analyses/4?tab=cycles" },
        { id: 7, title: "Second", path: "/analyses/7?plot=abc" },
        { id: -1, title: "Invalid", path: "/analyses/-1" },
        { id: 9, title: "Wrong route", path: "/projects" },
      ],
    }),
  );

  assert.deepEqual(snapshot.tabs, [
    { id: 4, title: "First", path: "/analyses/4" },
    { id: 7, title: "Second", path: "/analyses/7?plot=abc" },
  ]);
  assert.deepEqual(snapshot.closedTabs, []);
});

test("analysis workspace excludes open tabs from chronological closed history", () => {
  const snapshot = parseAnalysisWorkspace(JSON.stringify({
    version: 1,
    tabs: [{ id: 4, title: "Open", path: "/analyses/4" }],
    closedTabs: [
      { id: 7, title: "Newest", path: "/analyses/7" },
      { id: 4, title: "Duplicate open", path: "/analyses/4" },
      { id: 8, title: "Older", path: "/analyses/8" },
    ],
  }));
  assert.deepEqual(snapshot.closedTabs, [
    { id: 7, title: "Newest", path: "/analyses/7" },
    { id: 8, title: "Older", path: "/analyses/8" },
  ]);
});

test("analysis workspace persistence is inert without a browser window", () => {
  assert.doesNotThrow(() =>
    saveAnalysisWorkspace([{ id: 1, title: "Analysis", path: "/analyses/1" }]),
  );
  assert.equal(typeof ANALYSIS_WORKSPACE_STORAGE_KEY, "string");
});

test("review L5 / Spec 131 F1: tabs are saved outside state updaters, so opening an analysis never updates another component while rendering", () => {
  const path = new URL("../src/features/analyses/workspace/AnalysisWorkspaceTabs.tsx", import.meta.url);
  const source = ts.createSourceFile("AnalysisWorkspaceTabs.tsx", readFileSync(path, "utf8"), ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);
  const callee = (node: any) => (ts.isCallExpression(node) ? node.expression.getText(source) : "");
  // A function passed to a React state setter, or to updateWorkspace (which calls it to compute
  // the next snapshot), must stay pure: no save, which notifies the Analysis Database.
  const isUpdater = (fn: any) => {
    const parent = fn.parent;
    return ts.isCallExpression(parent) && parent.arguments.includes(fn)
      && (/^set[A-Z]/.test(callee(parent)) || callee(parent) === "updateWorkspace");
  };
  let saves = 0;
  const visit = (node: any) => {
    if (ts.isCallExpression(node) && callee(node) === "saveAnalysisWorkspace") {
      saves += 1;
      for (let parent = node.parent; parent; parent = parent.parent) {
        if ((ts.isArrowFunction(parent) || ts.isFunctionExpression(parent)) && isUpdater(parent)) {
          assert.fail(`saveAnalysisWorkspace inside a state updater at line ${source.getLineAndCharacterOfPosition(node.getStart(source)).line + 1}`);
        }
      }
    }
    ts.forEachChild(node, visit);
  };
  visit(source);
  assert.ok(saves >= 1, "the tabs are still saved");
  // No functional setWorkspace updater remains either; updateWorkspace reads the latest snapshot from a ref.
  const functional: number[] = [];
  const findFunctional = (node: any) => {
    if (ts.isCallExpression(node) && /^setWorkspace(State)?$/.test(callee(node))
      && node.arguments.some((argument: any) => ts.isArrowFunction(argument) || ts.isFunctionExpression(argument))) {
      functional.push(source.getLineAndCharacterOfPosition(node.getStart(source)).line + 1);
    }
    ts.forEachChild(node, findFunctional);
  };
  findFunctional(source);
  assert.deepEqual(functional, []);
});
