import assert from "node:assert/strict";
import { fileURLToPath } from "node:url";
import { runInNewContext } from "node:vm";
import test from "node:test";
import { build } from "rolldown";

// Compile the actual coordinator once with Vite's compiler. Each case still
// evaluates the module in its own VM with fresh timers, hooks and storage.
const { output } = await build({
  input: fileURLToPath(new URL("../src/components/WhatsNewCoordinator.tsx", import.meta.url)),
  external: (_, importer) => Boolean(importer),
  transform: { define: { "import.meta.env.DEV": "false" } },
  write: false,
  output: { format: "cjs" },
});

/** Run the production coordinator with native IO isolated, not a second policy. */
function harness() {
  let blocking = true, updating = false, seen = false, dialog = false, opens = 0, clock = 0;
  let status: any = { setupState: "complete", needsChoice: false, blockingReason: null };
  let callback: (() => void) | undefined;
  let cleanup: (() => void) | undefined;
  const shown = { current: false };
  const jsx = (type: any, props: any) => ({ type, props });
  const modules: Record<string, any> = {
    "react/jsx-runtime": { jsx, jsxs: jsx },
    react: {
      useRef: () => shown,
      useEffect: (effect: () => any) => { cleanup = effect(); },
      lazy: () => "ReleaseIntroduction",
      Suspense: "Suspense",
    },
    "@mantine/core": new Proxy({}, { get: (_, key) => key }),
    "@mantine/hooks": { useReducedMotion: () => true },
    "@tanstack/react-query": { useQuery: () => ({ data: status }) },
    "../api": { get() { throw Error("Unexpected IO"); } },
    "../appChannel": { APP_CHANNEL: "alpha", APP_BRANDING: { badgeLabel: "Alpha" } },
    "../downloads": { isTauriApp: () => true },
    "../betaBootstrapPolicy": { bootstrapStatusPath: () => { throw Error("Unexpected IO"); } },
    "../whatsNew": { isAfterReleaseIntroBaseline: () => true, releaseIntroWasSeen: () => seen, markReleaseIntroSeen: () => { seen = true; } },
    "./ReleaseIntroduction": { ReleaseIntroduction: "ReleaseIntroduction" },
    "./ReleaseIntroduction.module.css": { default: {} },
    "./AppUpdateCoordinator": { useOptionalAppUpdate: () => ({ modalOpen: updating }) },
  };
  const exports: any = {};
  runInNewContext(output[0].code, {
    exports, require: (name: string) => { assert.ok(name in modules, name); return modules[name]; },
    document: { body: {}, querySelector: () => dialog ? {} : null },
    window: { localStorage: {}, setTimeout: (fn: () => void) => { callback = fn; return 1; }, clearTimeout: () => { callback = undefined; } },
    MutationObserver: class { constructor(fn: () => void) { callback = fn; } observe() {} disconnect() {} },
    Date: { now: () => clock },
  });
  const render = () => {
    cleanup?.(); cleanup = undefined;
    return exports.WhatsNewCoordinator({ opened: false, onOpen: () => opens++, onClose() {}, onTrySearch() {}, ready: true, version: "0.29.0-alpha.95", bootstrapBlocking: blocking });
  };
  return { render, tick: () => callback?.(), opens: () => opens, seen: () => seen,
    updating: (value: boolean) => { updating = value; },
    advance: (ms: number) => { clock += ms; },
    blocking: (value: boolean) => { blocking = value; }, dialog: (value: boolean) => { dialog = value; },
    status: (value: any) => { status = value; } };
}

test("completed backend cannot bypass the actual picker/preparation gate", () => {
  const app = harness();
  app.render(); app.tick(); assert.equal(app.opens(), 0);
  app.blocking(false); app.dialog(true); app.render(); app.tick();
  assert.equal(app.opens(), 0, "wait for closing dialog transition");
  app.dialog(false); app.tick(); assert.equal(app.opens(), 1);
  app.render(); app.tick(); assert.equal(app.opens(), 1, "only once in this session");
});

test("choice, loading and recovery remain blocked even if UI gate releases", () => {
  const app = harness(); app.blocking(false);
  for (const status of [undefined, { setupState: "choice-required", needsChoice: true }, { setupState: "blocked-error", blockingReason: "recovery" }]) {
    app.status(status); app.render(); app.tick(); assert.equal(app.opens(), 0);
  }
});

test("closing persists dismissal across coordinator remounts", () => {
  const app = harness(); app.blocking(false);
  app.render().props.onClose(); app.render(); app.tick(); assert.equal(app.opens(), 0);
});

test("a long dialog and interrupted update defer the introduction until startup settles", () => {
  const app = harness();
  app.blocking(false); app.dialog(true);
  app.render(); app.tick(); app.advance(60_000); app.tick();
  assert.equal(app.opens(), 0);
  app.updating(true); app.render(); app.dialog(false); app.tick();
  assert.equal(app.seen(), false);
  assert.equal(app.opens(), 0);
  app.updating(false); app.render(); app.tick(); app.tick();
  assert.equal(app.opens(), 1);
  assert.equal(app.seen(), false);
  app.render().props.onClose();
  assert.equal(app.seen(), true);
});
