import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { runInNewContext } from "node:vm";
import test from "node:test";
import ts from "typescript";

// Spec 138.5 U1: the analysis tab strip's window listeners and its drag measurement.
const JS = ts.transpileModule(
  readFileSync(new URL("../src/features/analyses/workspace/tabPointerDrag.ts", import.meta.url), "utf8"),
  { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 } },
).outputText;

/** A hook host with React's effect rule: an effect runs again only when a dependency changed. */
function host() {
  const listeners = new Map<string, Set<(event: any) => void>>();
  let added = 0;
  const window = {
    addEventListener(type: string, listener: (event: any) => void) {
      added += 1;
      if (!listeners.has(type)) listeners.set(type, new Set());
      listeners.get(type)!.add(listener);
    },
    removeEventListener(type: string, listener: (event: any) => void) {
      listeners.get(type)?.delete(listener);
    },
  };
  const slots: any[] = [];
  let cursor = 0;
  const react = {
    useRef(initial: unknown) {
      const index = cursor++;
      if (!(index in slots)) slots[index] = { current: initial };
      return slots[index];
    },
    useEffect(effect: () => (() => void) | void, deps?: unknown[]) {
      const index = cursor++;
      const previous = slots[index];
      if (previous && deps && previous.deps.length === deps.length && deps.every((value, i) => Object.is(value, previous.deps[i]))) return;
      previous?.cleanup?.();
      slots[index] = { deps: deps ?? [Symbol()], cleanup: effect() };
    },
  };
  const exports: any = {};
  runInNewContext(JS, { exports, require: () => react, window });
  return {
    exports,
    render(handlers: unknown) { cursor = 0; exports.useWindowPointerDrag(handlers); },
    unmount() { slots.forEach((slot) => slot?.cleanup?.()); },
    active: () => [...listeners.values()].reduce((sum, set) => sum + set.size, 0),
    added: () => added,
    dispatch(type: string, event: unknown = {}) { listeners.get(type)?.forEach((listener) => listener(event)); },
  };
}

test("the tab strip adds its four window listeners once across re-renders and calls the latest handlers", () => {
  const strip = host();
  const calls: string[] = [];
  for (let render = 1; render <= 5; render++) {
    strip.render({ move: () => calls.push(`move ${render}`), end: () => calls.push(`end ${render}`) });
  }
  assert.equal(strip.added(), 4);
  assert.equal(strip.active(), 4);
  strip.dispatch("pointermove");
  strip.dispatch("pointerup");
  strip.dispatch("blur");
  assert.deepEqual(calls, ["move 5", "end 5", "end 5"]);
  strip.unmount();
  assert.equal(strip.active(), 0);
});

test("each tab is measured once and the insertion point is the first tab right of the pointer", () => {
  const { exports } = host();
  let reads = 0;
  const tab = (id: number, left: number) => ({
    dataset: { analysisTabId: String(id) },
    getBoundingClientRect: () => { reads += 1; return { left, width: 100 }; },
  });
  // Document order need not be screen order; the dragged tab (2) is left out.
  const slots = exports.measureTabSlots([tab(3, 200), tab(1, 0), tab(2, 90), tab(4, 300)], 2);
  assert.equal(reads, 3);
  assert.deepEqual(Array.from(slots, (slot: any) => slot.id), [1, 3, 4]);
  assert.equal(exports.tabInsertionIndex(slots, 10), 0);
  assert.equal(exports.tabInsertionIndex(slots, 60), 1);
  assert.equal(exports.tabInsertionIndex(slots, 260), 2);
  assert.equal(exports.tabInsertionIndex(slots, 400), 3);
});
