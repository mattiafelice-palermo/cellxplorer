import assert from "node:assert/strict";
import test from "node:test";
import { initialSpeed, updateSpeed, displayPlan } from "../src/features/analyses/editor/families/time-capacity/displayQuality.ts";
import { zoomTransform } from "../src/features/analyses/editor/families/time-capacity/timeZoomMotion.ts";

test("device hints and demand bound the overview", () => {
  assert.equal(initialSpeed(16, 4), 0);
  assert.equal(initialSpeed(4), 0);
  assert.equal(initialSpeed(0), 1);
  assert.equal(initialSpeed(16), 2);
  assert.deepEqual(displayPlan("auto", 0, 1000, 652, 4000), {limit:4000, width:2400});
  assert.deepEqual(displayPlan("auto", 2, 1000, 652, 4000), {limit:16000, width:9600});
  assert.equal(displayPlan("auto", 2, 500, 35, 4000).limit, 4000);
  assert.equal(displayPlan("performance", 2, 1000, 652, 10000).limit, 4000);
  assert.equal(displayPlan("custom", 0, 1000, 652, 9800).limit, 9800);
  assert.equal(displayPlan("quality", 0, 1000, 652, 4000).limit, 32000);
});

test("one strained gesture steps down, three healthy ones step up", () => {
  assert.deepEqual(updateSpeed(2, Array(9).fill(48), 2), {speed:1, goodRuns:0});
  assert.deepEqual(updateSpeed(0, Array(9).fill(16), 1), {speed:0, goodRuns:2});
  assert.deepEqual(updateSpeed(0, Array(9).fill(16), 2), {speed:1, goodRuns:0});
  assert.equal(updateSpeed(2, [17, 200, 560, 800], 0).speed, 2);
});

test("box zoom maps the selected rectangle and rejects pans and invalid ranges", () => {
  assert.deepEqual(zoomTransform([0, 100], [20, 40]), {scale:5, offset:-1});
  assert.deepEqual(zoomTransform([0, 100], [20, 40], true), {scale:5, offset:-3});
  assert.equal(zoomTransform([0, 100], [20, 120]), null);
  assert.equal(zoomTransform([0, 100], [10, 10]), null);
});
