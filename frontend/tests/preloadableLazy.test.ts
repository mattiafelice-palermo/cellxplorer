import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { runInNewContext } from "node:vm";
import test from "node:test";
import ts from "typescript";

const require = createRequire(import.meta.url);
const React = require("react");
const { renderToStaticMarkup } = require("react-dom/server");

const source = readFileSync(new URL("../src/preloadableLazy.tsx", import.meta.url), "utf8");
const js = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.CommonJS, jsx: ts.JsxEmit.ReactJSX } }).outputText;
function load() {
  const exports: any = {};
  runInNewContext(js, { exports, require });
  return exports;
}

test("preloading shares one request, retries after a failure and then renders the dialog directly", async () => {
  const { preloadable } = load();
  let loads = 0;
  let fail = true;
  const Dialog = ({ title }: { title: string }) => React.createElement("p", null, title);
  const dialog = preloadable(async () => {
    loads++;
    if (fail) throw new Error("chunk failed");
    return Dialog;
  });
  await assert.rejects(dialog.preload(), /chunk failed/);
  fail = false;
  await Promise.all([dialog.preload(), dialog.preload()]);
  assert.equal(loads, 2);
  assert.equal(renderToStaticMarkup(React.createElement(dialog.Component, { title: "Diagnostics" })), "<p>Diagnostics</p>");
});

test("a dialog that has not loaded yet renders nothing in its place", () => {
  const { preloadable } = load();
  const dialog = preloadable(() => new Promise(() => undefined));
  assert.equal(renderToStaticMarkup(React.createElement(React.Suspense, { fallback: "waiting" }, React.createElement(dialog.Component, {}))), "");
});

test("a dialog mounts when it first opens and stays mounted after it closes", () => {
  const updates: boolean[] = [];
  const hook = (opened: boolean, mounted: boolean) => {
    const exports: any = {};
    const react = { ...React, useState: () => [mounted, (next: boolean) => updates.push(next)] };
    runInNewContext(js, { exports, require: (name: string) => (name === "react" ? react : require(name)) });
    return exports.useMountedOnceOpened(opened);
  };
  assert.equal(hook(false, false), false);
  assert.equal(hook(true, false), true);
  assert.deepEqual(updates, [true]);
  assert.equal(hook(false, true), true);
  assert.deepEqual(updates, [true]);
});

test("a dialog first mounted open is committed closed once, then opened", () => {
  let mountedClosed = false;
  const effects: Array<() => void> = [];
  const react = {
    ...React,
    useState: () => [mountedClosed, (next: boolean) => { mountedClosed = next; }],
    useEffect: (effect: () => void) => effects.push(effect),
  };
  const exports: any = {};
  runInNewContext(js, { exports, require: (name: string) => (name === "react" ? react : require(name)) });
  const Dialog = (props: { opened: boolean }) => props;
  const Wrapped = exports.openAfterMount(Dialog);
  // Mantine sees opened false -> true, so its transition and focus capture run.
  assert.equal(Wrapped({ opened: true, title: "Update" }).props.opened, false);
  assert.equal(Wrapped({ opened: true, title: "Update" }).props.title, "Update");
  effects[0]();
  assert.equal(Wrapped({ opened: true }).props.opened, true);
  assert.equal(Wrapped({ opened: false }).props.opened, false);
});

test("a chunk that fails while its dialog opens closes the dialog, reports it and loads again on the next open", async () => {
  // Hooks of one LoadFailed instance: state survives renders, the mount effect runs once.
  const states: unknown[] = [];
  const effects: Array<() => void> = [];
  let cursor = 0;
  const react = {
    ...React,
    lazy: (load: () => Promise<unknown>) => Object.assign(React.lazy(load), { load }),
    useState: (initial: unknown) => {
      const index = cursor++;
      if (!(index in states)) states[index] = typeof initial === "function" ? (initial as () => unknown)() : initial;
      return [states[index], (next: unknown) => { states[index] = next; }];
    },
    useEffect: (effect: () => void) => effects.push(effect),
  };
  const exports: any = {};
  runInNewContext(js, { exports, require: (name: string) => (name === "react" ? react : require(name)) });
  const failures: string[] = [];
  const dialog = exports.preloadable(async () => { throw new Error("offline"); }, (error: Error) => failures.push(error.message));
  const element = dialog.Component({ opened: true, onClose: () => undefined });
  const { default: LoadFailed } = await element.props.children.type.load();
  assert.deepEqual(failures, ["offline"]);

  let closes = 0;
  const render = (opened: boolean) => { cursor = 0; return LoadFailed({ opened, onClose: () => { closes += 1; } }); };
  states.length = 0;
  assert.equal(render(true), null);
  effects[0]();
  assert.equal(closes, 1);
  render(false);
  assert.equal(render(false), null);
  render(true);
  assert.equal(render(true).type, dialog.Component);
});
