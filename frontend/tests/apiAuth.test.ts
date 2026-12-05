import assert from "node:assert/strict";
import { readdirSync, readFileSync } from "node:fs";
import test from "node:test";

import { API_TOKEN_HEADER, withApiToken, withTokenOptions } from "../src/apiAuth.ts";

test("the token header is added to every request", () => {
  const headers = withApiToken({ "Content-Type": "application/json" }, undefined, "tok");
  assert.deepEqual(headers, { "Content-Type": "application/json", [API_TOKEN_HEADER]: "tok" });
});

test("caller headers are merged and can neither replace nor remove the token", () => {
  for (const caller of [
    { [API_TOKEN_HEADER]: "forged" },
    { "x-cellxplorer-token": "forged" },
    [["X-CELLXPLORER-TOKEN", "forged"]] as Array<[string, string]>,
    new Headers({ "x-cellxplorer-token": "forged", Accept: "text/plain" }),
  ]) {
    const headers = withApiToken({ "Content-Type": "application/json" }, caller, "real");
    const names = Object.keys(headers).filter((name) => name.toLowerCase() === "x-cellxplorer-token");
    assert.deepEqual(names, [API_TOKEN_HEADER]);
    assert.equal(headers[API_TOKEN_HEADER], "real");
    assert.equal(headers["Content-Type"], "application/json");
  }
});

test("caller headers other than the token are kept and override defaults", () => {
  const headers = withApiToken({ "Content-Type": "application/json" }, { "Content-Type": "text/plain", "X-Other": "1" }, "t");
  assert.equal(headers["Content-Type"], "text/plain");
  assert.equal(headers["X-Other"], "1");
});

test("without a token (dev proxy, backend-served page) no token header is sent", () => {
  assert.deepEqual(withApiToken({ A: "1" }, { B: "2" }, null), { A: "1", B: "2" });
});

test("fetch options keep their other fields and never let headers replace the merged ones", () => {
  const signal = new AbortController().signal;
  const options = withTokenOptions({ "Content-Type": "application/json" }, { method: "POST", body: "{}", signal, headers: { "X-A": "1" } }, "tok");
  assert.equal(options.method, "POST");
  assert.equal(options.body, "{}");
  assert.equal(options.signal, signal);
  assert.deepEqual(options.headers, { "Content-Type": "application/json", "X-A": "1", [API_TOKEN_HEADER]: "tok" });
});

test("every fetch of the local API goes through apiFetch", () => {
  const source = readFileSync(new URL("../src/api.ts", import.meta.url), "utf8");
  const direct = source.match(/\bfetch\(/g) ?? [];
  // The only direct fetch is the one inside apiFetch; the four old call sites use it.
  assert.equal(direct.length, 1, "a request bypasses apiFetch and would miss the token header");
  assert.match(source, /async function apiFetch[\s\S]*?return fetch\(url, withTokenOptions/);
});

test("no other source file calls fetch, EventSource or WebSocket on the API", () => {
  const root = new URL("../src/", import.meta.url);
  const offenders: string[] = [];
  const walk = (dir: URL) => {
    for (const entry of readdirSync(dir, { withFileTypes: true })) {
      const child = new URL(entry.name + (entry.isDirectory() ? "/" : ""), dir);
      if (entry.isDirectory()) walk(child);
      else if (/\.(ts|tsx)$/.test(entry.name) && !/(^|[\/])api(Auth)?\.ts$/.test(entry.name)) {
        if (/(fetch\(|new EventSource|new WebSocket|sendBeacon)/.test(readFileSync(child, "utf8"))) offenders.push(entry.name);
      }
    }
  };
  walk(root);
  assert.deepEqual(offenders, []);
});
