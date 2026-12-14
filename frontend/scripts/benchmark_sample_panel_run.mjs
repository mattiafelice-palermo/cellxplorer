#!/usr/bin/env node
/**
 * Spec 133 E: time the Analysis samples panel of a large analysis in headless Edge or Chrome.
 *
 * Start the dev server against a DISPOSABLE data folder (never the real library) holding an
 * analysis with many samples (scripts/spec133_synthetic_library.py makes a 500-sample one), then:
 *
 *   node frontend/scripts/benchmark_sample_panel_run.mjs --base http://localhost:5281 --analysis 3
 *
 * Prints JSON: how long the panel took to show every sample, page-scroll frame times, and the
 * synchronous time (React renders a click at once) of each panel action, five runs each.
 * Only timings and counts. The actions change the disposable analysis's panel only.
 */

import { spawn } from "node:child_process";
import { existsSync, mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const args = Object.fromEntries(
  process.argv.slice(2).reduce((pairs, value, index, all) => (
    value.startsWith("--") ? [...pairs, [value.slice(2), all[index + 1]]] : pairs
  ), []),
);
const base = args.base ?? "http://localhost:5281";
const analysis = args.analysis ?? "3";
const browser = [
  args.browser,
  "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe",
  "C:\\Program Files\\Microsoft\\Edge\\Application\\msedge.exe",
  "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe",
].filter(Boolean).find((path) => existsSync(path));
if (!browser) throw new Error("No Edge or Chrome found; pass --browser <path>.");
const port = Number(args.port ?? 9341);
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

const PAGE_SCRIPT = String.raw`async () => {
  const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
  const frame = () => new Promise((resolve) => requestAnimationFrame(resolve));
  const median = (values) => [...values].sort((a, b) => a - b)[Math.floor(values.length / 2)];
  const rows = () => document.querySelectorAll("[data-sample-row]").length;
  const q = (selector) => document.querySelector(selector);
  for (let waited = 0; waited < 60000 && !q('[aria-label="New folder"]'); waited += 50) await wait(50);
  const id = location.pathname.split("/").pop();
  const badge = ((await (await fetch("/api/analyses/" + id)).json()).spec?.selection?.entries ?? []).length;
  let shownAt = null;
  for (let waited = 0; waited < 60000; waited += 20) {
    q('[data-sample-preview][aria-expanded="false"]')?.click();
    if (rows() >= badge && badge > 0) { shownAt = Math.round(performance.now()); break; }
    await wait(20);
  }
  await wait(1500);
  const longTasks = [];
  new PerformanceObserver((list) => list.getEntries().forEach((entry) => longTasks.push(Math.round(entry.duration))))
    .observe({ type: "longtask" });
  // Page scroll through the whole panel, one step per frame.
  const frames = [];
  let last = performance.now();
  const height = document.scrollingElement.scrollHeight;
  for (let y = 0; y < height; y += 60) {
    window.scrollTo(0, y);
    await frame();
    const now = performance.now();
    frames.push(now - last);
    last = now;
  }
  window.scrollTo(0, 0);
  await wait(500);
  const timings = {};
  const sync = (name, act) => {
    const start = performance.now();
    act();
    (timings[name] ??= []).push(performance.now() - start);
  };
  const setInput = (input, value) => {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value").set.call(input, value);
    input.dispatchEvent(new Event("input", { bubbles: true }));
  };
  for (let run = 0; run < 5; run += 1) {
    sync("sample eye", () => q('[aria-label^="Hide standalone cell"], [aria-label^="Show standalone cell"]').click());
    await wait(300);
    sync("new folder", () => q('[aria-label="New folder"]').click());
    await wait(300);
    q('input[aria-label="Folder name"]')?.blur();
    await wait(300);
    sync("folder close/open", () => q('[aria-label^="Close folder"], [aria-label^="Open folder"]').click());
    await wait(300);
    sync("selection mode on", () => q('[aria-label="Select samples"]').click());
    await wait(300);
    sync("select all shown", () => q('input[aria-label="Select all shown samples"], input[aria-label="Deselect all shown samples"]').click());
    await wait(300);
    sync("selection mode off", () => q('[aria-label="Exit sample selection mode"]').click());
    await wait(300);
    q('[aria-label="Search samples"]')?.click();
    await wait(300);
    const search = q('input[aria-label="Search analysis samples"]');
    sync("search", () => setInput(search, "cell 01"));
    await wait(300);
    sync("clear search", () => setInput(search, ""));
    await wait(300);
  }
  const summary = Object.fromEntries(Object.entries(timings).map(([name, values]) =>
    [name, { median: Math.round(median(values)), max: Math.round(Math.max(...values)) }]));
  return {
    samples: badge,
    rows: rows(),
    panelShownMs: shownAt,
    scroll: { frames: frames.length, median: Math.round(median(frames) * 10) / 10,
      p95: Math.round([...frames].sort((a, b) => a - b)[Math.floor(frames.length * 0.95)]),
      over100: frames.filter((value) => value > 100).length,
      max: Math.round(Math.max(...frames)), slowest: frames.map((v, i) => [Math.round(v), i]).sort((a, b) => b[0] - a[0]).slice(0, 5) },
    actionsMs: summary,
    longTasks: longTasks.sort((a, b) => b - a).slice(0, 8),
  };
}`;

const profile = mkdtempSync(join(tmpdir(), "cx-panel-bench-"));
const child = spawn(browser, [
  `--remote-debugging-port=${port}`, `--user-data-dir=${profile}`, "--headless=new",
  "--window-size=1440,900", "--enable-gpu", "--ignore-gpu-blocklist", "--disable-extensions",
  "--no-first-run", "--no-default-browser-check", "--disable-background-timer-throttling",
  "--disable-renderer-backgrounding", "about:blank",
], { stdio: "ignore" });
try {
  let target = null;
  for (let attempt = 0; attempt < 50 && !target; attempt += 1) {
    try {
      target = await (await fetch(`http://127.0.0.1:${port}/json/new?about:blank`, { method: "PUT" })).json();
    } catch {
      await sleep(200);
    }
  }
  if (!target) throw new Error("The browser did not start.");
  const socket = new WebSocket(target.webSocketDebuggerUrl);
  await new Promise((resolve, reject) => { socket.onopen = resolve; socket.onerror = reject; });
  let id = 0;
  const waiting = new Map();
  socket.onmessage = (message) => {
    const data = JSON.parse(message.data);
    waiting.get(data.id)?.(data);
    waiting.delete(data.id);
  };
  const call = (method, params = {}) => new Promise((resolve) => {
    id += 1;
    waiting.set(id, resolve);
    socket.send(JSON.stringify({ id, method, params }));
  });
  // Never the real app's backend, whatever the page asks for.
  await call("Network.enable");
  await call("Network.setBlockedURLs", { urls: ["*:8642/*", "*:8642"] });
  await call("Emulation.setDeviceMetricsOverride", { width: 1440, height: 900, deviceScaleFactor: 1, mobile: false });
  await call("Page.navigate", { url: `${base}/analyses/${analysis}` });
  await sleep(1500);
  const reply = await call("Runtime.evaluate", {
    expression: `(${PAGE_SCRIPT})()`,
    awaitPromise: true,
    returnByValue: true,
  });
  socket.close();
  const details = reply.result?.exceptionDetails;
  if (details) throw new Error(details.exception?.description ?? details.text);
  console.log(JSON.stringify(reply.result.result.value, null, 1));
} finally {
  const exited = new Promise((resolve) => child.once("exit", resolve));
  try {
    const version = await (await fetch(`http://127.0.0.1:${port}/json/version`)).json();
    const browserSocket = new WebSocket(version.webSocketDebuggerUrl);
    await new Promise((resolve, reject) => { browserSocket.onopen = resolve; browserSocket.onerror = reject; });
    browserSocket.send(JSON.stringify({ id: 1, method: "Browser.close" }));
  } catch {
    child.kill();
  }
  await Promise.race([exited, sleep(10000)]);
  try {
    rmSync(profile, { recursive: true, force: true, maxRetries: 20, retryDelay: 250 });
  } catch {
    console.error(`Could not remove the temporary browser profile ${profile}; delete it later.`);
  }
}
