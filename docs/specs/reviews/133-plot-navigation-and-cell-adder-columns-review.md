# 133 — Plot navigation, double-click editing, Cell adder columns and sample folders: review

**Spec:** [133 — Plot navigation, double-click editing, Cell adder columns and sample folders](../133-plot-navigation-and-cell-adder-columns.md).

## Round 1 (independent review, 2026-12-10)

An independent read-only reviewer read `main...feature/plot-navigation-and-cell-columns` and the
spec, ran the new frontend tests (99/99), the type check and the new backend tests (18/18). It
found nothing removed or weakened in the existing tests, `CALC_VERSION` unchanged, no golden
fixture changed, and `sample_folders` outside `selection`, `_scientific_spec` and every frontend
compute signature.

### High

- **H1 — A chunked refinement could blank the Continuous Time/Capacity view (Part C).** A
  completed box zoom, wheel zoom or pan that the margin did not cover streamed its detail in
  cycle-order chunks. Since the request also covers one view width on each side, the first
  chunk was the off-screen left margin. It replaced the overview or the detail already shown,
  leaving the view empty until later chunks arrived. Its coverage also claimed the whole margin,
  so pans during the stream counted as served. **Fixed:** in Continuous time a widened request
  is a single request, shown only when complete. Until then the plot keeps the detail it has,
  or the overview. Coverage is recorded only with that complete response. Measured with the
  extended benchmark (`benchmark_plot_navigation.js` now also times blank regions while still,
  after a wheel zoom settles and after release), 72-Cell synthetic library, dev build:

  | | Before the fix | After |
  |---|---|---|
  | Longest blank after a 1/16 wheel zoom settles | 3,050 ms | 0 ms |
  | Longest blank after releasing a pan across the margin | 950 ms | 0 ms |

  Frame medians are unchanged at 16.7 ms. Test: `plotNavigation.test.ts` (Continuous margin).

### Medium

- **M1 — A wheel over one axis pinned the others in zoom memory (Part C).** The wheel target
  started from every axis's current range, so a wheel over the x tick labels also relaid y with
  autorange off. Zoom memory then held y, and adding samples or changing cycles no longer
  refitted it. **Fixed:** a wheel changes only the axes under the pointer and those the same
  gesture already zoomed. Tests: `plotNavigation.test.ts` (wheel target, wheel ranges).

### Low (for the owner)

- **L1 (Part D)** A double-click within Plotly's hover distance (20 px) of any trace opens the
  series editor. On dense plots (72 Cells) little empty area is left for a double-click reset.
  Fit to data still resets. A smaller series radius would trade that against hitting thin
  traces.
- **L2 (Part C)** Rate capability with equal x spacing uses a category x axis, which the app's
  pan and wheel do not move. Plotly's own box zoom still works there.
- **L3 (Part D)** The hover outline's hit test reads element rectangles once per animation frame
  while the pointer moves over a plot. Its cost was not measured as a problem; caching the
  rectangles per figure update would remove it.
- **L4 (backend)** The refine route accepts `detail_width` up to 30,000 while the engine clamps
  widths to 10,000, so very wide margin requests silently get fewer points. Display only.
- **L5 (backend)** A malformed `spec.sample_folders` (for example `folders` set to a number, only
  reachable through a hand-made `PUT /analyses`) raises in the deletion strip and in MCP
  `get_analysis`. Ignoring anything that is not a list of objects would harden it.
- **L6 (Part E)** Drawn row heights are cached per sample key across analyses: placeholder
  heights only.
- **L7 (unverified)** "Back to my axis ranges" in Time/Capacity may not request refined detail
  for the restored range. The folder rename box may keep a typed name when Escape closes it.

### Pre-existing, out of scope (for the owner)

- **P1** `mcp_discovery._get_analysis`: a replicate group outside the client's shared folders has
  no `"id"`, so `sample["id"]` raises `KeyError` in the `visible_in` loop whenever the analysis has
  saved plots. Present on `main`.
- **P2** Seen while implementing: Series appearance takes about 1 s to open with 144 series.
  A refine request near the end of a test can answer 409 "indexed consecutive display facts are
  unavailable"; the plot keeps the overview there.

### Fixed outside the review

- Preflight's startup-import test showed the library router importing `analysis_usage` at module
  load, which pulled the science stack into app startup. It now loads lazily (spec 031).

## Round 2 (independent re-review of the fixes only, 2026-12-10)

The re-review confirmed H1, M1 and the startup-import fix, and checked that Cycle-aligned and
Consecutive capacity Time/Capacity, held refills, the reveal crossfade and the detail cache are
unchanged.

### Medium

- **M2 — A wheel over only another axis left the zoom latch armed (from the M1 fix).** A wheel
  over the right axis (Cycles CE, the Time/Capacity overlay) or a lower stacked panel now settles
  with only that axis. Zoom memory returned before closing the latch, and a wheel has no pointerup
  to start the latch's grace timer, so the next programmatic relayout counted as a user zoom.
  **Fixed:** a pointer-armed event that moved any axis closes the latch, even when it records
  nothing. Test: `plotNavigation.test.ts` (latch).
- **M3 — A settle covered by the request on its way restarted it (Part C, more costly after
  H1).** A pan released, or a zoom nudged, inside the margin of the request still loading aborted
  it and sent a new full request. Short successive gestures could then see no detail until the
  user stopped for a whole request. **Fixed:** the settle also counts as served when the
  in-flight request's margin holds the view. That request is then shown on arrival.
- **Tests.** The M1 checks were shape-only. Behavioural tests now drive the navigation runtime on
  a stub graph: a wheel over the x tick labels settles x alone, over the right axis that axis
  alone, and over the plot area every axis. The first two fail on the round-1 code.
  `plotNavigationRuntime.ts` now imports `./plotNavigation.ts` so Node can load it.

### Low (for the owner)

- **L8** Continuous Time/Capacity no longer streams detail progressively. Detail now waits for one
  request covering up to three view widths, where `main` showed the first four cycles after a
  small first chunk. The overview is shown meanwhile, never a blank. Streaming the view's own
  cycles first, then the margins, would bring the early detail back; it needs the chunk merge to
  accept chunks out of cycle order.
- **L9** If a new wheel starts within one redraw after an earlier wheel settles and moves only y,
  the earlier gesture's x change is never reported, so that x view gets no refinement. Timing
  dependent and rare.

## Final measurements

- **Cell adder list, 5,000 Cells** (`scripts/benchmark_cell_picker_columns.py`, warm median, runs
  interleaved with `main` on a quiet machine): `main` 773, 779 and 796 ms; branch 736 ms with the
  default columns and 827 ms with every optional column on. Two further pairs that overlapped a
  preflight run (1.8–2.2 s on both sides) are left out.
- **Live pan** (`frontend/scripts/benchmark_plot_navigation_run.mjs`, 72 Cells, after the review
  fixes): Cycles median 16.7 ms, worst frame 17 ms. Continuous Time/Capacity median 16.7 ms and
  worst frame 83 ms across the margin, no blank region during a gesture, after a wheel zoom
  settles or after release.
- **500-sample panel:** see the spec's Part E decisions (production build: select all 67 ms,
  search 44 ms, clear search 0.2 s).
- **Preflight:** every stage passes except `test_import_search_filters.test_validation_and_regex_worker`,
  a 3-second regex-worker deadline in file-search code this branch does not touch. It passes on its
  own and fails the same way in a preflight run on an unchanged `main`, so it predates this branch.
