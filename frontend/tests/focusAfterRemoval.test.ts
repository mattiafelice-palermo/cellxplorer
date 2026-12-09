import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { runInNewContext } from "node:vm";
import test from "node:test";
import ts from "typescript";

type Item = { staged_name: string; preview: string };

/**
 * Run the production useFocusAfterRemoval hook with a minimal hook runtime:
 * refs persist across renders, an effect re-runs when its dependencies change
 * (after the previous run's cleanup), and animation frames run only when the
 * test flushes them, as a browser would after the commit.
 */
function hookHarness() {
  const slots: any[] = [];
  let cursor = 0;
  const effects: { deps: unknown[] | undefined; cleanup?: (() => void) | void }[] = [];
  let effectCursor = 0;
  const queued: (() => void)[] = [];
  const frames = new Map<number, () => void>();
  let nextFrame = 1;
  const modules: Record<string, any> = {
    react: {
      useRef: (initial: any) => { const i = cursor++; return slots[i] ??= { current: initial }; },
      useCallback: (fn: any) => { const i = cursor++; return slots[i] ??= fn; },
      useEffect: (effect: () => (() => void) | void, deps?: unknown[]) => {
        const i = effectCursor++;
        const previous = effects[i];
        const changed = !previous || !deps || !previous.deps
          || deps.length !== previous.deps.length
          || deps.some((dep, index) => !Object.is(dep, previous.deps![index]));
        if (!changed) return;
        queued.push(() => {
          previous?.cleanup?.();
          effects[i] = { deps, cleanup: effect() };
        });
      },
    },
  };
  const window = {
    requestAnimationFrame: (callback: () => void) => { const id = nextFrame++; frames.set(id, callback); return id; },
    cancelAnimationFrame: (id: number) => { frames.delete(id); },
  };
  const source = readFileSync(new URL("../src/useFocusAfterRemoval.ts", import.meta.url), "utf8");
  const compiled = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 } }).outputText;
  const exports: any = {};
  runInNewContext(compiled, { exports, window, require: (name: string) => { assert.ok(name in modules, name); return modules[name]; } });

  const focused: string[] = [];
  /** One React render and commit: the hook body, then its changed effects. */
  const render = (items: Item[]) => {
    cursor = 0;
    effectCursor = 0;
    const request = exports.useFocusAfterRemoval(
      items,
      (item: Item) => item.staged_name,
      (target: { kind: string; stagedName?: string }) => focused.push(target.kind === "card" ? target.stagedName! : "heading"),
    );
    queued.splice(0).forEach((run) => run());
    return request as (removed: string, target: unknown) => void;
  };
  const flushFrames = () => {
    const pending = [...frames.values()];
    frames.clear();
    pending.forEach((callback) => callback());
  };
  return { render, flushFrames, focused, pendingFrames: () => frames.size };
}

const items = (...names: string[]): Item[] => names.map((staged_name) => ({ staged_name, preview: "idle" }));

test("focus moves to the next card after the X", () => {
  const harness = hookHarness();
  const request = harness.render(items("a.mpr", "b.mpr", "c.mpr"));
  request("a.mpr", { kind: "card", stagedName: "b.mpr" });
  harness.render(items("b.mpr", "c.mpr"));
  harness.flushFrames();
  assert.deepEqual(harness.focused, ["b.mpr"]);
});

test("review round 10 M1: the next card's preview starting before the frame does not lose focus", () => {
  // Three files; card 1 is active and previewed; its X makes card 2 active. Card 2's
  // idle preview starts loading, which replaces the list before the frame runs.
  const harness = hookHarness();
  const request = harness.render(items("a.mpr", "b.mpr", "c.mpr"));
  request("a.mpr", { kind: "card", stagedName: "b.mpr" });
  harness.render(items("b.mpr", "c.mpr"));
  const loading = items("b.mpr", "c.mpr");
  loading[0].preview = "loading";
  harness.render(loading);
  assert.equal(harness.pendingFrames(), 1, "the replaced frame is scheduled again, not dropped");
  harness.flushFrames();
  assert.deepEqual(harness.focused, ["b.mpr"]);
  // Focus is applied once; later list changes do not move it again.
  harness.render(items("b.mpr", "c.mpr"));
  harness.flushFrames();
  assert.deepEqual(harness.focused, ["b.mpr"]);
});

test("nothing moves until the removed card has left the list", () => {
  const harness = hookHarness();
  const request = harness.render(items("a.mpr", "b.mpr"));
  request("b.mpr", { kind: "card", stagedName: "a.mpr" });
  harness.render(items("a.mpr", "b.mpr"));
  harness.flushFrames();
  assert.deepEqual(harness.focused, []);
  harness.render(items("a.mpr"));
  harness.flushFrames();
  assert.deepEqual(harness.focused, ["a.mpr"]);
});

test("removing the last card focuses the heading, and a newer removal replaces an older one", () => {
  const harness = hookHarness();
  let request = harness.render(items("a.mpr", "b.mpr"));
  request("a.mpr", { kind: "card", stagedName: "b.mpr" });
  request = harness.render(items("b.mpr"));
  // A second X before the first frame: only the newer target is focused.
  request("b.mpr", { kind: "heading" });
  harness.render(items());
  harness.flushFrames();
  assert.deepEqual(harness.focused, ["heading"]);
});

test("the import review list uses the hook rather than a copy of the rule", () => {
  const page = readFileSync(new URL("../src/pages/InboxPage.tsx", import.meta.url), "utf8");
  assert.match(page, /useFocusAfterRemoval\(/);
  assert.doesNotMatch(page, /focusAfterRemoval\.current/);
});
