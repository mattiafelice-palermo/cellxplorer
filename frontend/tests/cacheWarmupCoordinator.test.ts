import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { runInNewContext } from "node:vm";
import test from "node:test";
import ts from "typescript";

import * as warmupSchedule from "../src/features/analyses/editor/artifacts/warmupSchedule.ts";

const require = createRequire(import.meta.url);
const path = new URL("../src/features/analyses/editor/artifacts/CacheWarmupCoordinator.tsx", import.meta.url);
const js = ts.transpileModule(readFileSync(path, "utf8"), {
  compilerOptions: { module: ts.ModuleKind.CommonJS, jsx: ts.JsxEmit.ReactJSX },
}).outputText;

/** The coordinator with hooks that keep state between renders, and requests the test answers. */
function mount() {
  const hooks: any[] = [];
  let cursor = 0;
  let settings = { warmup_enabled: true, idle_seconds: 0, only_when_hidden: false };
  const timers = new Map<number, () => void>();
  const requests: Array<{ path: string; fail: () => void; answer: (value: unknown) => void }> = [];
  const request = (url: string) => new Promise((answer, reject) => requests.push({ path: url, answer, fail: () => reject(new Error("offline")) }));
  const slot = (make: () => any) => hooks[cursor++] ??= make();
  const react = {
    lazy: () => () => null,
    Suspense: () => null,
    useRef: (current: unknown) => slot(() => ({ current })),
    useState: (value: unknown) => { const state = slot(() => ({ value })); return [state.value, (next: unknown) => { state.value = next; }]; },
    useMemo: (make: () => unknown) => make(),
    useCallback: (callback: unknown) => callback,
    useEffect: (effect: () => void | (() => void), deps: unknown[]) => {
      const held = slot(() => ({}));
      held.next = { effect, deps };
    },
  };
  const client = { invalidateQueries: () => undefined, getQueryCache: () => ({ subscribe: () => () => undefined }) };
  const modules: Record<string, unknown> = {
    react,
    "@tanstack/react-query": {
      useQueryClient: () => client,
      useQuery: ({ queryKey }: any) => (queryKey[0] === "cache-settings" ? { data: settings } : { data: undefined }),
    },
    "../../../../api": { get: request, post: request },
    "../../../../downloads": { isTauriApp: () => false },
    "../policies/warmupIdentityPolicy": { warmupAnalysisQueryKey: () => ["warmup"], warmupAnalysisRevisionsMatch: () => false },
    "./warmupSchedule": warmupSchedule,
  };
  let nextTimer = 0;
  const target = { addEventListener: () => undefined, removeEventListener: () => undefined };
  const exports: any = {};
  runInNewContext(js, {
    exports,
    require: (name: string) => modules[name] ?? require(name),
    window: {
      ...target,
      setTimeout: (callback: () => void) => { timers.set(++nextTimer, callback); return nextTimer; },
      clearTimeout: (id: number) => timers.delete(id),
    },
    document: { ...target, visibilityState: "visible" },
    Date,
  });
  const render = () => {
    cursor = 0;
    exports.CacheWarmupCoordinator({ enabled: true });
    for (const held of hooks) {
      if (!held.next) continue;
      const changed = !held.deps || held.next.deps.some((value: unknown, index: number) => value !== held.deps[index]);
      if (changed) { held.cleanup?.(); held.cleanup = held.next.effect(); held.deps = held.next.deps; }
      held.next = undefined;
    }
  };
  const settle = () => new Promise((resolve) => setImmediate(resolve));
  return {
    render, requests, timers, settle,
    fire: async () => { const [[id, callback]] = timers; timers.delete(id); callback(); await settle(); },
    changeSettings: () => { settings = { ...settings, idle_seconds: 1 }; render(); },
  };
}

test("preparation is planned again when a request fails after the settings changed under it", async () => {
  const app = mount();
  app.render();
  await app.fire();
  assert.deepEqual(app.requests.map((item) => item.path), ["/api/cache/warmup/start"]);
  app.changeSettings();
  assert.equal(app.timers.size, 0, "nothing is planned while the request is in flight");
  app.requests[0].fail();
  await app.settle();
  assert.equal(app.timers.size, 1, "the next attempt is planned");
});

test("an empty answer plans nothing", async () => {
  const app = mount();
  app.render();
  await app.fire();
  app.requests[0].answer({});
  await app.settle();
  app.requests[1].answer({ task: null });
  await app.settle();
  assert.equal(app.timers.size, 0);
});
