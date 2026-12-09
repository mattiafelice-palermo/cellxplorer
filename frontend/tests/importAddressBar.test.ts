import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { runInNewContext } from "node:vm";
import test from "node:test";
import ts from "typescript";
import * as breadcrumbPolicy from "../src/importPathBreadcrumbs.ts";
import * as displayPolicy from "../src/importPathDisplay.ts";

const { parseImportPathBreadcrumbs } = breadcrumbPolicy;
const { importPathCharBudget, importPathEditCaret, placeImportPathCaretAtEnd, truncateImportPathBreadcrumbs } = displayPolicy;

const labels = (crumbs: { label: string }[]) => crumbs.map((crumb) => crumb.label);

test("a path that fits is shown whole", () => {
  const crumbs = parseImportPathBreadcrumbs("C:\\data\\cells");
  const display = truncateImportPathBreadcrumbs(crumbs, 80);
  assert.deepEqual(display.hidden, []);
  assert.deepEqual(labels(display.shown), ["C:", "data", "cells"]);
  assert.deepEqual(truncateImportPathBreadcrumbs(crumbs, importPathCharBudget(0)).hidden, []);
});

test("a long path folds its start and keeps the end visible", () => {
  const crumbs = parseImportPathBreadcrumbs("C:\\Users\\someone\\Documents\\projects\\2026\\batch-07\\cell-012");
  const display = truncateImportPathBreadcrumbs(crumbs, 35);
  assert.ok(display.hidden.length > 0);
  assert.equal(display.shown.at(-1)?.label, "cell-012");
  assert.deepEqual([...display.hidden, ...display.shown], crumbs, "folding keeps order and loses nothing");
  // Shown crumbs are a contiguous tail: the end is never dropped for an earlier folder.
  assert.deepEqual(labels(display.shown), ["2026", "batch-07", "cell-012"]);
  // A wider bar shows more of the path, never less.
  const wider = truncateImportPathBreadcrumbs(crumbs, 60);
  assert.ok(wider.shown.length > display.shown.length);
});

test("the current folder is shown even when it alone is over budget", () => {
  const crumbs = parseImportPathBreadcrumbs("\\\\server\\share\\a-very-long-folder-name-that-will-not-fit-anywhere");
  const display = truncateImportPathBreadcrumbs(crumbs, 5);
  assert.deepEqual(labels(display.shown), ["a-very-long-folder-name-that-will-not-fit-anywhere"]);
  assert.deepEqual(labels(display.hidden), ["\\\\server\\share"]);
  // A single crumb is never folded away.
  assert.deepEqual(truncateImportPathBreadcrumbs(parseImportPathBreadcrumbs("C:\\"), 1).shown.length, 1);
});

test("the char budget follows the measured bar width", () => {
  assert.equal(importPathCharBudget(400), 50);
  assert.equal(importPathCharBudget(Number.NaN), Number.POSITIVE_INFINITY);
});

test("editing starts with the caret at the end and the end scrolled into view", () => {
  assert.deepEqual(importPathEditCaret("C:\\data\\cells"), { start: 13, end: 13 });
  assert.deepEqual(importPathEditCaret(""), { start: 0, end: 0 });
  const calls: string[] = [];
  const input = {
    value: "D:\\long\\path",
    scrollLeft: 0,
    scrollWidth: 900,
    focus: () => calls.push("focus"),
    setSelectionRange: (start: number, end: number) => calls.push(`range ${start}-${end}`),
  };
  placeImportPathCaretAtEnd(input as unknown as HTMLInputElement);
  assert.deepEqual(calls, ["focus", "range 12-12"]);
  assert.equal(input.scrollLeft, 900);
});

/**
 * Run the production ImportPathEditor with a minimal hook runtime. The picker
 * (which renders the folder listing) can only re-render through the callbacks
 * it passes in, since they are its state setters; each callback call is
 * therefore counted as one picker render.
 */
function editorHarness(error: string | null = null) {
  const slots: any[] = [];
  let cursor = 0;
  const pickerRenders: string[] = [];
  const jsx = (type: any, props: any) => ({ type, props });
  const modules: Record<string, any> = {
    "react/jsx-runtime": { jsx, jsxs: jsx },
    "react": {
      useState: (initial: any) => {
        const i = cursor++;
        if (!(i in slots)) slots[i] = initial;
        return [slots[i], (next: any) => { slots[i] = typeof next === "function" ? next(slots[i]) : next; }];
      },
      useEffect: () => {},
      useLayoutEffect: () => {},
    },
    "@mantine/core": new Proxy({}, { get: (_, key) => key }),
    "@mantine/hooks": { useElementSize: () => ({ ref: { current: null }, width: 0 }) },
    "@tabler/icons-react": new Proxy({}, { get: (_, key) => key }),
    "../importPathBreadcrumbs": breadcrumbPolicy,
    "../importPathDisplay": displayPolicy,
  };
  const source = readFileSync(new URL("../src/components/ImportAddressBar.tsx", import.meta.url), "utf8");
  const compiled = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.CommonJS, jsx: ts.JsxEmit.ReactJSX, target: ts.ScriptTarget.ES2022 } }).outputText;
  const exports: any = {};
  runInNewContext(compiled, { exports, require: (name: string) => { assert.ok(name in modules, name); return modules[name]; } });
  const props = {
    initialPath: "C:\\data\\cells",
    inputRef: { current: null },
    error,
    onClearError: () => pickerRenders.push("clear error"),
    onSubmit: (path: string) => pickerRenders.push(`submit ${path}`),
    onCancel: () => pickerRenders.push("cancel"),
    onBlur: () => pickerRenders.push("blur"),
  };
  const find = (node: any): any => {
    if (!node || typeof node !== "object") return;
    if (Array.isArray(node)) { for (const child of node) { const hit = find(child); if (hit) return hit; } return; }
    if (node.props?.["aria-label"] === "Current folder path") return node;
    return find(node.props?.children);
  };
  const render = () => { cursor = 0; return find(exports.ImportPathEditor(props)); };
  const type = (value: string) => render().props.onChange({ currentTarget: { value } });
  const key = (name: string) => {
    let prevented = false;
    let stopped = false;
    render().props.onKeyDown({ key: name, preventDefault: () => { prevented = true; }, stopPropagation: () => { stopped = true; } });
    return { prevented, stopped };
  };
  return { render, type, key, pickerRenders };
}

test("typing, Backspace and Delete re-render only the address bar, never the listing", () => {
  const harness = editorHarness();
  assert.equal(harness.render().props.value, "C:\\data\\cells");
  harness.type("C:\\data\\cells\\");        // ordinary typing
  harness.type("C:\\data\\cells\\x");
  harness.type("C:\\data\\cells\\");        // Backspace
  harness.type("C:\\data\\cell\\");         // Delete inside the path
  assert.equal(harness.render().props.value, "C:\\data\\cell\\");
  assert.deepEqual(harness.pickerRenders, [], "no key press reaches the picker that renders the folder listing");
  // Keys the editor does not act on are left alone, also for the picker.
  assert.deepEqual(harness.key("Backspace"), { prevented: false, stopped: false });
  assert.deepEqual(harness.key("Delete"), { prevented: false, stopped: false });
  assert.deepEqual(harness.pickerRenders, []);
});

test("Enter commits the trimmed draft and Escape cancels without closing the dialog", () => {
  const harness = editorHarness();
  harness.type("  D:\\other  ");
  assert.deepEqual(harness.key("Enter"), { prevented: true, stopped: false });
  assert.deepEqual(harness.pickerRenders, ["submit D:\\other"]);
  assert.deepEqual(harness.key("Escape"), { prevented: true, stopped: true });
  assert.deepEqual(harness.pickerRenders, ["submit D:\\other", "cancel"]);
  harness.type("   ");
  assert.deepEqual(harness.key("Enter"), { prevented: false, stopped: false }, "an empty path is not submitted");
  harness.render().props.onBlur();
  assert.deepEqual(harness.pickerRenders.at(-1), "blur");
});

test("a shown path error is cleared by the first edit", () => {
  const harness = editorHarness("That path doesn't exist.");
  assert.equal(harness.render().props["aria-invalid"], true);
  harness.type("C:\\data");
  assert.deepEqual(harness.pickerRenders, ["clear error"]);
});

test("the picker keeps no per-key-press state for the address bar", () => {
  const source = readFileSync(new URL("../src/components/ImportFilesystemPickerModal.tsx", import.meta.url), "utf8");
  assert.match(source, /<ImportPathEditor\b/);
  assert.match(source, /<ImportPathBreadcrumbBar\b/);
  assert.doesNotMatch(source, /setPathInput\(event/, "the draft must not be picker state");
  assert.doesNotMatch(source, /value=\{pathInput\}/);
});

test("review L3: the folded start is an Edit path button that says so and shows the hidden part", () => {
  const jsx = (type: any, props: any) => ({ type, props });
  const modules: Record<string, any> = {
    "react/jsx-runtime": { jsx, jsxs: jsx },
    "react": { useState: (initial: any) => [initial, () => {}], useEffect: () => {}, useLayoutEffect: () => {} },
    "@mantine/core": new Proxy({}, { get: (_, key) => key }),
    "@mantine/hooks": { useElementSize: () => ({ ref: { current: null }, width: 120 }) },
    "@tabler/icons-react": new Proxy({}, { get: (_, key) => key }),
    "../importPathBreadcrumbs": breadcrumbPolicy,
    "../importPathDisplay": displayPolicy,
  };
  const source = readFileSync(new URL("../src/components/ImportAddressBar.tsx", import.meta.url), "utf8");
  const compiled = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.CommonJS, jsx: ts.JsxEmit.ReactJSX, target: ts.ScriptTarget.ES2022 } }).outputText;
  const exports: any = {};
  runInNewContext(compiled, { exports, require: (name: string) => modules[name] });
  const edits: string[] = [];
  const tree = exports.ImportPathBreadcrumbBar({
    path: "D:/someone/Documents/projects/2026/batch-07/cell-012".replaceAll("/", String.fromCharCode(92)),
    navRef: { current: null },
    onNavigate: () => {},
    onEdit: () => edits.push("edit"),
  });
  const find = (node: any): any => {
    if (!node || typeof node !== "object") return;
    if (Array.isArray(node)) { for (const child of node) { const hit = find(child); if (hit) return hit; } return; }
    if (node.type === "Tooltip" && String(node.props?.children?.props?.["aria-label"] ?? "").startsWith("Edit path")) return node;
    return find(node.props?.children);
  };
  const tooltip = find(tree);
  assert.ok(tooltip, "the folded start renders an Edit path button");
  const button = tooltip.props.children;
  assert.match(button.props["aria-label"], /^Edit path \(hidden start: D:.someone/);
  assert.doesNotMatch(button.props["aria-label"], /Show full path/);
  assert.match(tooltip.props.label, /^Edit path\. Hidden start: D:.someone/);
  button.props.onClick();
  assert.deepEqual(edits, ["edit"]);
});
