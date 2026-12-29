import assert from "node:assert/strict";
import { fileURLToPath } from "node:url";
import { runInNewContext } from "node:vm";
import test from "node:test";
import { build } from "rolldown";

// Compile each entry once with Vite's bundler. Each VM still has independent mocks and state.
const compiled = new Map<string, string>();
for (const path of ["../src/whatsNew.ts", "../src/components/WhatsNewCoordinator.tsx"]) {
  const { output: [chunk] } = await build({
    input: fileURLToPath(new URL(path, import.meta.url)),
    external: (_, importer) => Boolean(importer),
    transform: { define: { "import.meta.env.DEV": "false" } },
    write: false, output: { format: "cjs", exports: "named" },
  });
  compiled.set(path, chunk.code);
}

function load(path: string, modules: Record<string, any>, globals: Record<string, any> = {}) {
  const code = compiled.get(path)!;
  const exports: any = {};
  runInNewContext(code, { exports, require: (name: string) => { assert.ok(name in modules, name); return modules[name]; }, ...globals });
  return exports;
}
const policy = load("../src/whatsNew.ts", { "./appChannel": { APP_CHANNEL: "alpha" } });
test("new tour has its own channel-scoped dismissal and release threshold", () => {
  assert.equal(policy.isAfterReleaseIntroBaseline("0.28.0-alpha.25"), false);
  assert.equal(policy.isAfterReleaseIntroBaseline("0.29.0-alpha.0"), false);
  assert.equal(policy.isAfterReleaseIntroBaseline("0.29.0-alpha.10"), false);
  assert.equal(policy.isAfterReleaseIntroBaseline("0.29.0-alpha.87"), false);
  assert.equal(policy.isAfterReleaseIntroBaseline("0.29.0-alpha.88"), true);
  assert.equal(policy.isAfterReleaseIntroBaseline("0.29.0-alpha.100"), true);
  assert.equal(policy.isAfterReleaseIntroBaseline("0.29.0"), true);
  assert.equal(policy.isAfterReleaseIntroBaseline("invalid"), false);
  const values = new Map([
    ["cellxplorer:alpha:whats-new:maccor-imports-v1", "seen"],
    ["cellxplorer:alpha:whats-new:indexed-source-search-v1", "seen"],
    ["cellxplorer:alpha:whats-new:cycling-analysis-v1", "seen"],
    ["cellxplorer:alpha:whats-new:cycling-analysis-v2", "seen"],
  ]);
  const storage = { getItem: (key: string) => values.get(key) ?? null, setItem: (key: string, value: string) => values.set(key, value) };
  assert.equal(policy.releaseIntroWasSeen(storage), false);
  policy.markReleaseIntroSeen(storage);
  assert.equal(policy.releaseIntroWasSeen(storage), true);
  assert.match(policy.WHATS_NEW_STORAGE_KEY, /^cellxplorer:alpha:whats-new:tide-v1$/);
  assert.doesNotThrow(() => policy.markReleaseIntroSeen({ setItem() { throw Error("disabled storage"); } }));
  assert.equal(policy.releaseIntroWasSeen({ getItem() { throw Error("disabled storage"); } }), false);
});

test("announcement storage key stays isolated per release channel", () => {
  for (const channel of ["stable", "beta"]) {
    const other = load("../src/whatsNew.ts", { "./appChannel": { APP_CHANNEL: channel } });
    assert.equal(other.WHATS_NEW_STORAGE_KEY, `cellxplorer:${channel}:whats-new:tide-v1`);
  }
});

function coordinator(options: { setup?: boolean; blocked?: boolean; update?: boolean; ready?: boolean; seen?: boolean; dialog?: boolean; desktop?: boolean; version?: string; opened?: boolean } = {}) {
  let opens = 0, closes = 0, searches = 0, marked = 0, existingDialog = options.dialog ?? false;
  let timer: (() => void) | undefined, observer: (() => void) | undefined;
  const component = load("../src/components/WhatsNewCoordinator.tsx", {
    "react/jsx-runtime": { jsx: (type: any, props: any) => ({ type, props }), jsxs: (type: any, props: any) => ({ type, props }) },
    react: {
      useRef: (current: any) => ({ current }),
      useEffect: (effect: () => void) => effect(),
      lazy: () => "ReleaseIntroduction",
      Suspense: "Suspense",
    },
    "@mantine/core": new Proxy({}, { get: (_, name) => name }), "@mantine/hooks": { useReducedMotion: () => true },
    "@tanstack/react-query": { useQuery: () => ({ data: { setupState: options.setup === false ? "choice" : "complete", needsChoice: options.setup === false, blockingReason: null } }) },
    "../api": { get: () => { throw Error("No backend calls"); } },
    "../appChannel": { APP_CHANNEL: "alpha", APP_BRANDING: { badgeLabel: "ALPHA" } }, "../downloads": { isTauriApp: () => options.desktop !== false },
    "../betaBootstrapPolicy": { bootstrapStatusPath: () => { throw Error("No backend calls"); } },
    "../whatsNew": { ...policy, releaseIntroWasSeen: () => options.seen, markReleaseIntroSeen: () => marked++ },
    "./ReleaseIntroduction": { ReleaseIntroduction: "ReleaseIntroduction" },
    "./ReleaseIntroduction.module.css": {},
    "./AppUpdateCoordinator": { useOptionalAppUpdate: () => ({ modalOpen: options.update }) },
  }, {
    window: { localStorage: {}, setTimeout: (fn: () => void) => { timer = fn; }, clearTimeout() {} },
    document: { querySelector: () => existingDialog ? {} : null, body: {} },
    MutationObserver: class { constructor(fn: () => void) { observer = fn; } observe() {} disconnect() {} },
  });
  const tree = component.WhatsNewCoordinator({ bootstrapBlocking: options.blocked ?? false, opened: options.opened ?? false, onOpen: () => opens++, onClose: () => closes++, onTrySearch: () => searches++, ready: options.ready ?? true, version: options.version ?? "0.29.0-alpha.88" });
  return { tree, runTimer: () => timer?.(), releaseDialog: () => { existingDialog = false; observer?.(); }, counts: () => ({ opens, closes, searches, marked }) };
}

test("automatic announcement waits for setup and other dialogs and stays one-time", () => {
  for (const options of [{ setup: false }, { blocked: true }, { update: true }, { ready: false }, { seen: true }, { desktop: false }, { version: "0.28.0-alpha.25" }, { opened: true }]) {
    const app = coordinator(options); app.runTimer(); assert.equal(app.counts().opens, 0);
  }
  const app = coordinator({ dialog: true }); app.runTimer(); assert.equal(app.counts().opens, 0);
  app.releaseDialog(); assert.equal(app.counts().opens, 1);
});

test("coordinator mounts the release tour only when open; every close path records dismissal", () => {
  assert.equal(coordinator().tree.props.children, false);
  const app = coordinator({ opened: true });
  assert.ok(app.tree.props.overlayProps.backgroundOpacity < 0.4);
  const tour = app.tree.props.children.type === "Suspense"
    ? app.tree.props.children.props.children
    : app.tree.props.children;
  assert.equal(tour.type, "ReleaseIntroduction");
  app.tree.props.onClose();
  tour.props.onChooseFolders();
  assert.deepEqual(app.counts(), { opens: 0, closes: 2, searches: 1, marked: 2 });
});
