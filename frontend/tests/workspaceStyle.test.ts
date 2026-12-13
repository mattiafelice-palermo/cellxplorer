import assert from "node:assert/strict";
import test from "node:test";
import { startCellPreview } from "../src/cellPreviewSession.ts";
import { interfaceScale, readZoomPercent, saveZoomPercent, readFrameSaturation, saveFrameSaturation, readWorkspaceStyle, saveWorkspaceStyle } from "../src/workspaceStyle.ts";

test("the power menu choice survives reload, independently of appearance", () => {
  const storage = new Map([["mantine-color-scheme-value", "dark"]]);
  const original = Object.getOwnPropertyDescriptor(globalThis, "window");
  const fake = { localStorage: {
    getItem: (key: string) => storage.get(key) ?? null,
    setItem: (key: string, value: string) => storage.set(key, value),
  } };
  Object.defineProperty(globalThis, "window", { value: fake, configurable: true });
  try {
    assert.equal(readWorkspaceStyle(), "iris");
    assert.equal(interfaceScale(readZoomPercent()), 0.9);
    for (const [previous, expected] of [["0.9", 100], ["1", 100], ["1.2", 130], ["1.6", 160], ["oops", 100]] as const) {
      storage.set("cellxplorer-ui-zoom", previous);
      assert.equal(readZoomPercent(), expected);
    }
    saveZoomPercent(90);
    assert.equal(readZoomPercent(), 90);
    assert.equal(interfaceScale(readZoomPercent()), 0.81);
    saveZoomPercent(100);
    assert.equal(interfaceScale(readZoomPercent()), 0.9);
    assert.equal(readFrameSaturation(), 10);
    saveFrameSaturation(0);
    saveWorkspaceStyle("inset");
    assert.equal(readFrameSaturation(), 0);
    saveFrameSaturation(100);
    assert.equal(readFrameSaturation(), 100);
    storage.set("cellxplorer-frame-saturation", "oops");
    assert.equal(readFrameSaturation(), 10);
    assert.equal(readWorkspaceStyle(), "inset");
    saveWorkspaceStyle("iris");
    assert.equal(readWorkspaceStyle(), "iris");
    storage.set("cellxplorer-workspace-style", "unknown");
    assert.equal(readWorkspaceStyle(), "iris");
    assert.equal(storage.get("mantine-color-scheme-value"), "dark");
    Object.defineProperty(fake, "localStorage", { get() { throw Error("unavailable"); } });
    assert.doesNotThrow(() => saveWorkspaceStyle("inset"));
    assert.doesNotThrow(() => saveZoomPercent(80));
    assert.equal(readZoomPercent(), 100);
    assert.equal(readWorkspaceStyle(), "iris");
  } finally {
    if (original) Object.defineProperty(globalThis, "window", original);
    else Reflect.deleteProperty(globalThis, "window");
  }
});

test("one cell preview owns the dwell timer and dismisses without consuming scroll", () => {
  let next = 0;
  const pending = new Map<number, () => void>();
  const events = Object.assign(new EventTarget(), {
    setTimeout(callback: () => void) { pending.set(++next, callback); return next; },
    clearTimeout(id: number) { pending.delete(id); },
  });
  const original = Object.getOwnPropertyDescriptor(globalThis, "window");
  Object.defineProperty(globalThis, "window", { value: events, configurable: true });
  const changes: string[] = [];
  try {
    const hover = startCellPreview(open => changes.push("hover " + open), 480);
    hover.restart();
    assert.equal(pending.size, 1);
    const wheel = new Event("wheel", { cancelable: true });
    assert.equal(events.dispatchEvent(wheel), true);
    hover.restart();
    assert.equal(pending.size, 0);
    assert.deepEqual(changes, []);
    const first = startCellPreview(open => changes.push("first " + open), 480);
    pending.get(next)!();
    const second = startCellPreview(open => changes.push("second " + open), 0);
    first.dismiss();
    assert.deepEqual(changes, ["first true", "first false", "second true"]);
    events.dispatchEvent(new Event("scroll"));
    assert.equal(second.signal.aborted, true);
    assert.equal(changes.at(-1), "second false");
    const info = startCellPreview(() => {}, 0);
    events.dispatchEvent(Object.assign(new Event("keydown"), { key: "Escape" }));
    assert.equal(info.signal.aborted, true);
  } finally {
    events.dispatchEvent(new Event("blur"));
    if (original) Object.defineProperty(globalThis, "window", original);
    else Reflect.deleteProperty(globalThis, "window");
  }
});
