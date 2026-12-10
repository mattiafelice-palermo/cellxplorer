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
