import assert from "node:assert/strict";
import test from "node:test";

import {
  filterSavedPlots,
  pruneSavedPlotSelection,
  savedPlotListMaxHeight,
  savedPlotSelectAllState,
  savedPlotsAfterDelete,
  toggleAllSavedPlots,
  toggleSavedPlotSelection,
} from "../src/features/analyses/editor/policies/savedPlotSelection.ts";

const ids = ["a", "b", "c", "d", "e"];

test("the filter matches name, subtitle and description, ignoring case", () => {
  const plots = [
    { id: "a", name: "Capacity fade", subtitle: "Cycles", description: null },
    { id: "b", name: "Voltage", subtitle: "Cell 12", description: "First CYCLE only" },
    { id: "c", name: "DCIR", subtitle: null, description: null },
  ];
  assert.deepEqual(filterSavedPlots(plots, "  ").map((p) => p.id), ["a", "b", "c"]);
  assert.deepEqual(filterSavedPlots(plots, "cycle").map((p) => p.id), ["a", "b"]);
  assert.deepEqual(filterSavedPlots(plots, "cell 12").map((p) => p.id), ["b"]);
  assert.deepEqual(filterSavedPlots(plots, "zzz"), []);
});

test("the header checkbox selects the shown plots, and clears any selection", () => {
  assert.equal(savedPlotSelectAllState(ids, new Set()), "none");
  assert.equal(savedPlotSelectAllState(ids, new Set(["a"])), "some");
  assert.equal(savedPlotSelectAllState(ids, new Set(ids)), "all");
  // A selected plot the filter hides makes the state partial, so a click clears it too.
  assert.equal(savedPlotSelectAllState(["a", "b"], new Set(["a", "b", "z"])), "some");
  assert.equal(savedPlotSelectAllState(["a", "b"], new Set(["z"])), "some");
  assert.equal(savedPlotSelectAllState([], new Set()), "none");
  assert.deepEqual([...toggleAllSavedPlots(["a", "b"], new Set())].sort(), ["a", "b"]);
  // One click clears a partial selection, without selecting everything first.
  assert.deepEqual([...toggleAllSavedPlots(ids, new Set(["c"]))], []);
  assert.deepEqual([...toggleAllSavedPlots(["a", "b"], new Set(["a", "b", "z"]))], []);
});

test("shift-click selects or clears the range from the last clicked plot", () => {
  let state = toggleSavedPlotSelection("b", ids, new Set(), null);
  assert.deepEqual([...state.selected], ["b"]);
  state = toggleSavedPlotSelection("d", ids, state.selected, state.anchor, true);
  assert.deepEqual([...state.selected].sort(), ["b", "c", "d"]);
  // Shift-clicking a selected plot clears the range back to the anchor.
  state = toggleSavedPlotSelection("c", ids, state.selected, state.anchor, true);
  assert.deepEqual([...state.selected], ["b"]);
  // Without an anchor in the shown list, shift acts as a plain toggle.
  state = toggleSavedPlotSelection("e", ids, new Set(), "gone", true);
  assert.deepEqual([...state.selected], ["e"]);
  state = toggleSavedPlotSelection("e", ids, state.selected, state.anchor);
  assert.deepEqual([...state.selected], []);
});

test("selection forgets plots that no longer exist", () => {
  const selected = new Set(["a", "b"]);
  assert.equal(pruneSavedPlotSelection(selected, ids), selected);
  assert.deepEqual([...pruneSavedPlotSelection(selected, ["b", "c"])], ["b"]);
});

test("the list shows four and a half cards", () => {
  assert.equal(savedPlotListMaxHeight(150, 10), 715);
  assert.equal(savedPlotListMaxHeight(0, 10), null);
  assert.equal(savedPlotListMaxHeight(Number.NaN, 10), null);
});

test("a batch delete opens the first remaining plot of the open plot's tab", () => {
  const plots = [
    { id: "a", tab: "cycles" },
    { id: "b", tab: "cycles" },
    { id: "c", tab: "dcir" },
    { id: "d", tab: "cycles" },
  ];
  const result = savedPlotsAfterDelete(plots, new Set(["a", "b"]), "b");
  assert.deepEqual(result.remaining.map((p) => p.id), ["c", "d"]);
  assert.deepEqual(result.deleted.map((p) => p.id), ["a", "b"]);
  assert.equal(result.activeDeleted, true);
  assert.equal(result.replacement?.id, "d");
  const untouched = savedPlotsAfterDelete(plots, new Set(["a"]), "c");
  assert.equal(untouched.activeDeleted, false);
  assert.equal(untouched.replacement, null);
  assert.equal(savedPlotsAfterDelete(plots, new Set(["a", "b", "d"]), "a").replacement, null);
});
