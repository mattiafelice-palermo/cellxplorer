#!/usr/bin/env node
/**
 * Spec 133 C: run the live-pan benchmark (benchmark_plot_navigation.js) in headless Edge or
 * Chrome with the GPU, so frame times do not depend on a window being on screen.
 *
 * Start the dev server against a DISPOSABLE data folder (never the real library), with a
 * Cycles analysis and a Time/Capacity analysis of the synthetic library
 * (scripts/spec133_synthetic_library.py), then:
 *
 *   node frontend/scripts/benchmark_plot_navigation_run.mjs --base http://localhost:5281 \
 *     --cycles 1 --time-capacity 2
 *
 * Each analysis is opened in a fresh headless page; a draft is started (Cycles tab, or the
 * Time/Capacity tab switched to Continuous time) and panned as the in-page script describes.
 * Prints JSON: the WebGL renderer, then per plot the frame median, 95th percentile and
 * maximum, blank time and the refinement requests' statuses. Only timings and counts.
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
const browsers = [
  args.browser,
  "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe",
  "C:\\Program Files\\Microsoft\\Edge\\Application\\msedge.exe",
  "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe",
].filter(Boolean);
const browser = browsers.find((path) => existsSync(path));
if (!browser) throw new Error("No Edge or Chrome found; pass --browser <path>.");
const port = Number(args.port ?? 9339);
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

// Runs inside the page: open a draft on a tab, optionally in Continuous time, then pan.
const PAGE_SCRIPT = String.raw`async (tabName, continuous) => {
  const steps = [];
  const step = (name) => steps.push(name + " " + Math.round(performance.now()));
  try { return await measure(); } catch (error) {
    const plot = document.querySelector(".js-plotly-plot");
    return { error: String(error), steps, plots: document.querySelectorAll(".js-plotly-plot").length,
      xTitle: plot?._fullLayout?.xaxis?.title?.text ?? null };
  }
  async function measure() {
  const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
  const until = async (find, ms = 30000) => {
    for (let waited = 0; waited < ms; waited += 250) { const found = find(); if (found) return found; await wait(250); }
    return null;
  };
  await until(() => document.querySelector('[role="tab"]'));
  if (tabName) {
    const tab = await until(() => [...document.querySelectorAll('[role="tab"]')].find((node) => node.textContent.trim() === tabName));
    if (!tab) throw new Error("No " + tabName + " tab.");
    tab.click();
    await wait(1500);
  }
  const start = await until(() => [...document.querySelectorAll("*")].find((node) =>
    node.children.length === 0 && node.textContent?.trim() === "Click anywhere here, or the New button, to start a draft."));
  step(start ? "draft" : "no draft card");
  start?.click();
  await until(() => document.querySelector(".js-plotly-plot .nsewdrag"), 60000);
  step(document.querySelector(".js-plotly-plot") ? "plot" : "no plot");
  await wait(3000);
  if (continuous) {
    const input = await until(() => [...document.querySelectorAll("input")].find((node) => node.value === "Cycle-aligned" && node.offsetParent));
    if (!input) throw new Error("No time reference control.");
    step("continuous");
    input.click();
    await wait(400);
    [...document.querySelectorAll('[role="option"]')].find((option) => option.textContent.trim() === "Continuous")?.click();
    // The Continuous overview may take a while on a cold cache.
    await until(() => /^Test time/.test(document.querySelector(".js-plotly-plot")?._fullLayout?.xaxis?.title?.text ?? ""), 120000);
    await wait(3000);
    step("continuous drawn");
  }
  const bench = await import(location.origin + "/scripts/benchmark_plot_navigation.js");
  performance.setResourceTimingBufferSize(10000);
  performance.clearResourceTimings();
  const result = continuous
    ? {
      overview: await bench.run({ durationMs: 2000 }),
      zoomed: await bench.run({ zoomTo: 1 / 16, durationMs: 2000, settleMs: 8000 }),
      acrossMargin: await bench.run({ durationMs: 4000, pxPerFrame: 18, travel: 2.5 }),
    }
    : {
      pan: await bench.run({ durationMs: 2000 }),
      zoomed: await bench.run({ zoomTo: 0.25, durationMs: 2000, settleMs: 2000 }),
    };
  result.refineStatuses = performance.getEntriesByType("resource")
    .filter((entry) => /time-capacity\/refine/.test(entry.name)).map((entry) => entry.responseStatus);
  const gl = document.createElement("canvas").getContext("webgl");
  const info = gl?.getExtension("WEBGL_debug_renderer_info");
  result.renderer = info ? gl.getParameter(info.UNMASKED_RENDERER_WEBGL) : "unknown";
  return result;
  }
}`;

async function inPage(path, tabName, continuous) {
  const profile = mkdtempSync(join(tmpdir(), "cx-nav-bench-"));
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
    await call("Emulation.setDeviceMetricsOverride", { width: 1440, height: 900, deviceScaleFactor: 1, mobile: false });
    await call("Page.navigate", { url: base + path });
    await sleep(8000);
    const reply = await call("Runtime.evaluate", {
      expression: `(${PAGE_SCRIPT})(${JSON.stringify(tabName)}, ${continuous})`,
      awaitPromise: true,
      returnByValue: true,
    });
    socket.close();
    const details = reply.result?.exceptionDetails;
    if (details) throw new Error(details.exception?.description ?? details.text);
    return reply.result.result.value;
  } finally {
    // Close the whole browser (its helper processes hold the profile), then remove the profile.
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
}

const results = {};
if (args.cycles) results.cycles = await inPage(`/analyses/${args.cycles}`, "Cycles", false);
if (args["time-capacity"]) results.continuousTimeCapacity = await inPage(`/analyses/${args["time-capacity"]}`, null, true);
console.log(JSON.stringify(results, null, 1));
