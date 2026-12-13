import assert from "node:assert/strict";
import test from "node:test";
import { updateBootSplash } from "../src/bootSplash.ts";

for (const mode of ["ready", "dialog", "reduced", "native", "native-dialog"]) {
  test(`first paint releases the shell once on ${mode}`, () => {
    const root = { inert: true };
    let removed = false;
    let dialog = false;
    let animations = 0;
    let notify: (() => void) | undefined;
    const fade = { onfinish: null as null | (() => void) };
    const splash = {
      inert: false,
      animate: () => { animations++; return fade; },
      remove: () => { removed = true; },
    };
    Object.assign(globalThis, {
      document: {
        getElementById: (id: string) => id === "root" ? root : removed ? null : splash,
        querySelector: () => dialog ? {} : null,
      },
      matchMedia: () => ({ matches: mode === "reduced" }),
      MutationObserver: class {
        constructor(callback: () => void) { notify = callback; }
        observe() {}
        disconnect() { notify = undefined; }
      },
    });
    try {
      let handoffs = 0;
      const desktop = mode.startsWith("native");
      const finish = desktop ? () => { handoffs++; } : undefined;
      const cleanup = updateBootSplash(true, finish);
      assert.equal(root.inert, true);
      assert.equal(removed, false);
      if (mode.endsWith("dialog")) {
        dialog = true;
        notify!();
      } else {
        cleanup!();
        updateBootSplash(false, finish);
      }
      assert.equal(notify, undefined);
      assert.equal(root.inert, false);
      updateBootSplash(false, finish);
      assert.equal(handoffs, desktop ? 1 : 0);
      assert.equal(animations, mode === "ready" ? 1 : 0);
      fade.onfinish?.();
      assert.equal(removed, true);
      updateBootSplash(true);
      assert.equal(root.inert, false);
    } finally {
      for (const key of ["document", "MutationObserver", "matchMedia"]) Reflect.deleteProperty(globalThis, key);
    }
  });
}
