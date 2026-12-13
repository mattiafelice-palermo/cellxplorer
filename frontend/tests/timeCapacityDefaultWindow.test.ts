import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

import {
  timeCapacityDefaultWindowKey,
  timeCapacityDefaultWindowRequest,
  timeCapacityDefaultWindowStillApplies,
  timeCapacityResolvedWindow,
  timeCapacityOpeningWindow,
  type TimeCapacityDefaultWindowInput,
} from "../src/features/analyses/editor/families/time-capacity/timeCapacityDefaultWindow.ts";

const virgin: TimeCapacityDefaultWindowInput = {
  virgin: true, settled: false, specificCycles: false, continuousTime: false,
  rangeOwnedElsewhere: false, recordedMaximum: 221,
};

test("only an untouched plot with a known maximum asks for its default window", () => {
  assert.deepEqual(timeCapacityDefaultWindowRequest(virgin), { latest: 30, maximum: 221 });
  assert.deepEqual(timeCapacityDefaultWindowRequest({ ...virgin, recordedMaximum: 221.7 }), { latest: 30, maximum: 221 });
  for (const [name, change] of Object.entries({
    "saved plot or edited draft": { virgin: false },
    "already answered this session": { settled: true },
    "specific cycles": { specificCycles: true },
    "continuous time": { continuousTime: true },
    "preview, panning or committed navigation": { rangeOwnedElsewhere: true },
    "unknown maximum": { recordedMaximum: null },
    "no cycles": { recordedMaximum: 0 },
    "not a number": { recordedMaximum: Number.NaN },
  } as Record<string, Partial<TimeCapacityDefaultWindowInput>>)) {
    assert.equal(timeCapacityDefaultWindowRequest({ ...virgin, ...change }), null, name);
  }
});

test("a default-window request never shares a cache entry with the stored range", () => {
  assert.deepEqual(timeCapacityDefaultWindowKey(null), []);
  assert.deepEqual(timeCapacityDefaultWindowKey({ latest: 30, maximum: 221 }), ["default-window:30:221"]);
  assert.notDeepEqual(timeCapacityDefaultWindowKey({ latest: 30, maximum: 221 }),
    timeCapacityDefaultWindowKey({ latest: 30, maximum: 222 }));
});

test("only a usable resolved window is adopted", () => {
  assert.deepEqual(timeCapacityResolvedWindow({ resolved_window: { start: 192, end: 221 } }), { start: 192, end: 221 });
  for (const window of [undefined, { start: 0, end: 3 }, { start: 5, end: 4 }, { start: 1.5, end: 3 }])
    assert.equal(timeCapacityResolvedWindow({ resolved_window: window as never }), null, JSON.stringify(window));
  assert.equal(timeCapacityResolvedWindow(null), null);
});

test("a range the user moved while the request was in flight is kept", () => {
  const asked = { start: 1, end: 3 };
  assert.equal(timeCapacityDefaultWindowStillApplies({ cycle_start: 1, cycle_end: 3, cycles: [] }, asked), true);
  assert.equal(timeCapacityDefaultWindowStillApplies({ cycle_start: 2, cycle_end: 4, cycles: [] }, asked), false);
  assert.equal(timeCapacityDefaultWindowStillApplies({ cycle_start: 1, cycle_end: 3, cycles: [2] }, asked), false);
});

test("a provisional three-cycle reply only supplies the extent when the real window is longer", () => {
  const asked = { start: 1, end: 3 };
  assert.deepEqual(timeCapacityOpeningWindow({}, 12, asked, true), {
    window: { start: 1, end: 12 }, seed: false,
  });
  assert.deepEqual(timeCapacityOpeningWindow({ paired_cycle_max: 45 }, 3, asked, false), {
    window: { start: 16, end: 45 }, seed: false,
  });
  assert.deepEqual(timeCapacityOpeningWindow({ resolved_window: { start: 16, end: 45 } }, 3, asked, true), {
    window: { start: 16, end: 45 }, seed: true,
  });
  assert.deepEqual(timeCapacityOpeningWindow({}, 3, asked, true), { window: asked, seed: true });
  assert.deepEqual(timeCapacityOpeningWindow({ paired_cycle_max: 3 }, 12, asked, false), {
    window: asked, seed: true,
  });
});

test("the card sends the request, seeds the settled query and stops navigation's own default", () => {
  const card = readFileSync(new URL(
    "../src/features/analyses/editor/families/time-capacity/TimeCapacityPlotCard.tsx", import.meta.url), "utf8");
  assert.match(card, /queryKey: \["time-capacity", analysisId, compatibilitySignature, dataSignature, sourceRevision,\s*\.\.\.timeCapacityDefaultWindowKey\(defaultWindow\)\]/);
  assert.match(card, /\.\.\.\(defaultWindow \? \{ default_window: defaultWindow \} : \{\}\),\s*\}, \{ signal \}\);/);
  assert.match(card, /if \(!openingWindow \|\| !result \|\| timeResult.isPlaceholderData \|\| timeResult.isError\) return;/);
  assert.match(card, /if \(seed && defaultWindow\)/);
  assert.doesNotMatch(card, /if \(preparingWindow && !timeResult.isError\) \{\s*return <Paper/);
  assert.doesNotMatch(card, /settleDefaultWindow\(result\)/);
  // The seeded key must be exactly the ordinary key the settled range asks for.
  assert.match(card, /queryClient\.setQueryData\(\[\s*"time-capacity",\s*analysisId,\s*timeCapacityCompatibilitySignature\(settledSpec, settledCfg, viewportWidth\),\s*timeCapacityDataSignature\(settledSpec, settledCfg, viewportWidth, null\),\s*sourceRevision,\s*\], result\);/);
  assert.match(card, /isVirgin=\{isVirginNavigation && !defaultWindowAdopted\}/);
  // Review 1, F4: once this navigation session has its answer, no later request asks again.
  assert.match(card, /const defaultWindowSettled = defaultWindowAnswer !== null && defaultWindowAnswer\.session === navigationResetKey;/);
  assert.match(card, /virgin: isVirginNavigation,\s*settled: defaultWindowSettled,/);
  assert.match(card, /setDefaultWindowAnswer\(\{ session: navigationResetKey, adopted: window !== null \}\);/);
  assert.match(card, /if \(!timeCapacityDefaultWindowStillApplies\(next, asked\)\) return;/);
  // The ordinary key used after adoption has no extra part.
  assert.match(card, /timeCapacityDataSignature\(\s*scientificRequestSpec,\s*requestCfg,\s*viewportWidth,\s*panBufferRequestActive && panRequest \? panRequest\.window\.start : null,\s*\)/);
});

test("range discovery uses the full plot card without exposing provisional controls", () => {
  const family = new URL("../src/features/analyses/editor/families/time-capacity/", import.meta.url);
  const card = readFileSync(new URL("TimeCapacityPlotCard.tsx", family), "utf8");
  const nav = readFileSync(new URL("TimeCapacityCycleNavigation.tsx", family), "utf8");
  assert.match(card, /const waitingForRange = preparingWindow && !timeResult.isError;/);
  assert.match(card, /const loadingWithoutResult =\s*waitingForRange \|\|/);
  assert.match(card, /minHeight: 590/);
  assert.match(card, /preparingRange=\{waitingForRange\}/);
  assert.match(card, /loadingWithoutResult && !heldFigure \? \([\s\S]*?<Center h=\{500\}>/);
  assert.match(nav, /visibility: preparingRange \? "hidden" : undefined/);
  assert.match(nav, /defaultExtentReady && !preparingRange \? maxAvailableCycle : null/);
});
