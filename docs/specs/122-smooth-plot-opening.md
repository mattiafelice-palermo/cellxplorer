# 122 — Smooth plot opening

**Status:** Complete. Review-clean (two rounds); tested by the owner and merged to `main` on 2026-12-02.
**Branch:** `feature/smooth-plot-opening`, from `main` at `a66cf103`, after 120 was merged.
**Depends on:** 120 (series colours, merged to `main` on 2026-12-02). Read 052.2 (virgin last-30 window),
058 (reusable Time/Capacity data) and the refinement crossfade in `state-and-performance.md`.
**Review document:** [122 review](reviews/122-smooth-plot-opening-review.md).

Read [`../agent-knowledge/visual-style-guide.md`](../agent-knowledge/visual-style-guide.md) and
[`../agent-knowledge/state-and-performance.md`](../agent-knowledge/state-and-performance.md) first.

## Problem

Opening a plot feels abrupt. Measured on 2026-12-02 on the 120 branch's production bundle, the
owner's laptop (Intel Arc 140T, real GPU), an isolated library of public fixtures, headless Chromium:

| # | Observed | Cause |
|---|---|---|
| P1 | A new Time/Capacity plot draws cycles 1–3, then about 160 ms later redraws cycles 192–221. Seen in 7 of 8 openings. | The virgin plot requests the stored default `1–3`. Only its response carries `paired_cycle_max`, which confirms the extent (`extentConfirmed`) and lets `TimeCapacityCycleNavigation` commit the last-30 window. Two requests and two draws. |
| P2 | In dark mode the plot area goes from the page colour to white in one frame (mean brightness 38 → 170 between consecutive frames). | Plotly mounts a white paper at once. No transition exists for a first appearance. |
| P3 | All series appear at the same instant. | No entrance behaviour exists. |

The third request about 0.7 s after opening is the off-screen draft thumbnail, not a visible redraw.
It is not part of this spec.

## Owner decisions (2026-12-02)

1. **A new Time/Capacity plot opens directly on its final default window.** No intermediate
   window is ever drawn. The default stays the last 30 cycles (052.2).
2. **A plot's first appearance fades in briefly**, in light and dark themes.
3. **Series appear one after another, fast.** This is an explicit owner exception to the style
   guide's "no decorative animation" rule, limited to the entrance defined here.
4. **No cost to speed.** Opening must not get slower, and the entrance must not drop frames,
   delay interaction or run on any path other than a first appearance.

## Design

### Default window in one request (P1)

Ask the server for the window instead of for `1–3`.

- Add an optional request field to `POST /api/analyses/{id}/time-capacity`:
  `default_window: { latest: number }`. It is sent only for a virgin plot
  (`isVirginNavigation`), never for a saved plot, an edited draft, specific cycles, continuous
  time, a preview or a refinement request.
- The server resolves the selection's navigation maximum (the same `navigation_maximum` it returns
  as `paired_cycle_max`, including paired and reconstructed cycles), computes
  `{ start: max(1, maximum - latest + 1), end: maximum }`, and computes the result for that window.
  The response returns `resolved_window: { start, end }`.
- The maximum must come from a cheap pre-pass over cached cycle facts and source plans. Do not
  compute the plot twice. If a Cell's maximum cannot be known without parsing, fall back to today's
  behaviour for that request and record it; never guess a window.
- `resolved_window` becomes part of the response, not of the scientific cache identity. The cache
  key is the resolved window, so a later explicit request for the same window hits the same entry.
- The client writes `resolved_window` into the spec as the committed range the same way the virgin
  default does today: no history entry, no dirty state beyond today's, `extentConfirmed` set from
  the same response. The `1–3` request is never sent.
- `selectedTimeCapacityCycleMax` (library totals) is not enough on its own: for measured pairing and
  some BioLogic sources the library total differs from the plotted extent. The server path covers
  every case with one rule.

The throwaway prototype (client-side only, programmed pairing only) confirmed the effect: one
request, one draw, the final window in 8 of 8 openings.

### First-appearance entrance (P2, P3)

**When.** Only the first draw of a newly mounted plot surface in the six family cards: New plot,
opening a saved plot, the first visit to a family tab and an analysis opened in a new workspace tab.
Never on data refresh, range navigation, zoom, refinement, visibility, style edits, Series
appearance live updates, thumbnails, off-screen warmup plots, image export, portable figures or
import/sample previews. Those keep today's behaviour, including the 160 ms refresh dim and the
220 ms refinement crossfade.

**How.**

1. The plot surface mounts at opacity 0. On Plotly's first completed draw (`onInitialized` with a
   real `_fullLayout`), start the entrance. Do not start it on mount: a CSS animation started at
   mount runs while Plotly blocks the main thread, and measurement showed only one or two visible
   frames.
2. **Surface:** fade the whole plot box from 0 to 1 over 160 ms, `ease-out`, using the Web
   Animations API on the element (compositor only).
3. **Series:** in parallel, reveal series in legend order (`series_order`), each fading 0 → 1 over
   150 ms, with a stagger of `min(18 ms, 240 ms / series count)`. The whole entrance ends within
   400 ms whatever the series count.
   - WebGL traces (`scattergl`, the normal Time/Capacity and Cycles case): update the opacity of
     each line in the Plotly scene and redraw the scene once per animation frame. Never call
     `Plotly.restyle`, `Plotly.react` or relayout for this.
   - SVG traces: animate each `.scatterlayer .trace` with the Web Animations API.
   - The scene access uses Plotly internals (`_fullLayout._plots[*]._scene`, its `line2d.update`
     and `draw`). Put it behind one module with a capability check. If anything is missing or
     throws, cancel the series part and keep the surface fade. Pin the behaviour with a test
     against the installed Plotly version.
4. Interaction is never blocked: hover, zoom and legend clicks work immediately. Any pointer input,
   a new figure, tab deactivation, purge or error cancels the entrance and restores full opacity at
   once.
5. **Safety net:** if Plotly reports an error or no first draw arrives within 1.5 s of the figure
   being handed to Plotly, show the surface at full opacity. A failed draw must never leave an
   invisible plot (compare the Alpha.54 blank-plot bug).
6. `prefers-reduced-motion: reduce` disables the entrance entirely, as do the existing
   reduced-motion paths.

**Cost budget.** Measured with a test-page prototype of this exact design (9 shuffled runs per mode
and tab, same build, same server):

| | None | Surface fade | Series one by one |
|---|---|---|---|
| Time/Capacity, first drawn (median) | 328 ms | 310 ms | 298 ms |
| Cycles, first drawn (median) | 206 ms | 208 ms | 238 ms |
| Frames in the 500 ms after first draw (of 30) | 30 | 30 | 30 |
| Scene redraw per frame | — | — | 0.5 ms mean, 1.5 ms max |

Differences in first-drawn time were within run-to-run variation. The implementation must keep to
the same budget: no dropped frames during the entrance and no measurable delay to the first draw.

### Not chosen

- **Left-to-right line reveal** (`clip-path` on the WebGL container): measured as cheap, but it
  reads as data being drawn over time, which is misleading for a time axis.
- **Interpolating coordinates or animating Plotly layout:** expensive and scientifically misleading.
- **A dark plot paper in dark mode:** a separate presentation decision. The fade softens the change
  without altering exported or thumbnail appearance.

## Amendments after measurement (2026-12-02)

The owner tested the branch and saw the fade, but not the series appearing in turn. Measured causes
and the changes they led to:

- **The editor is busy for about 0.75 s after a plot opens** (1.3 s for the first plot after the
  browser profile is empty), so a fade that waited for quiet frames or for react-plotly's
  initialized event held a drawn plot back by up to a second. The entrance now starts in the first
  frame Plotly has drawn, and the surface is hidden at opacity 0.01, not 0, so the browser paints it
  while hidden (at 0 the 140-160 ms first paint landed on the fade's first frame).
- **Series fade removed (owner decision):** 18 ms apart was not perceptible; at 60 ms apart with a
  180 ms fade each, pausing on late frames, it ran (measured line by line) but the owner still found
  it barely visible and asked to drop it. Only the surface fade remains. Decision 3 above is
  withdrawn, and the per-series parts of the design, tasks and tests below no longer apply.
- **Draft thumbnail after the plot (owner decision):** its 300-410 ms of main-thread work now waits
  until every opening plot's entrance has finished (capped at 2 s).
- **Shader warm-up (owner suggestion):** compiled shaders already persist on disk across restarts;
  a low-priority off-screen warm-up 5 s after startup covers the remaining first-plot cost.
- **Fewer React commits: not done.** Profiling showed the avoidable part at about 50-80 ms per
  opening, mostly the Time/Capacity card itself; changing `AnalysisEditor` for that was not worth the
  risk. Recorded here for a later spec.

## Tasks

### T1 — Server default window

Request field, cheap maximum pre-pass, resolved window, cache identity, fallback, backend tests.

### T2 — Client default window

Send `default_window` for virgin plots, adopt `resolved_window`, remove the `1–3` request path for
virgin plots, keep 052.2's one-time and edit-before-maximum rules.

### T3 — Entrance module

`plotting/plotEntrance.ts`: pure timing policy (eligibility, stagger, total cap, reduced motion) and a
small runtime that starts, cancels and falls back. Unit tests for the policy.

### T4 — Wiring

Mount at opacity 0 and start the entrance from each family card's first draw. Exclude every surface
listed under "When".

### T5 — Documentation

Record the owner exception in `visual-style-guide.md` (motion section) and the entrance and
default-window contracts in `state-and-performance.md`.

## Tests

- Backend: `default_window` resolves the last 30 for programmed, measured-pairing, stitched and
  BioLogic reconstructed fixtures; a selection shorter than 30 returns `1..max`; specific cycles,
  continuous time and saved plots ignore it; the result equals an explicit request for the resolved
  window; the cache key is the resolved window; an unresolvable maximum falls back.
- Frontend policy: eligibility for every surface in "When"; stagger and the 400 ms cap for 1, 3, 14
  and 60 series; reduced motion; cancellation on pointer input, new figure, purge, error and
  deactivation; the 1.5 s safety net.
- Wiring: a new virgin plot issues exactly one Time/Capacity request; saved plots and drafts are
  unchanged.

## Verification

- Frame capture in dark and light themes (CDP screencast, as in the investigation): no intermediate
  window is drawn; the plot area brightness rises over at least 8 frames; series appear in legend
  order.
- Shuffled A/B timing against the 120 baseline, at least 9 runs per tab, with the numbers recorded
  here: first-draw median not slower beyond run-to-run variation, no added slow frames.
- Saved plots, tab switches, zoom, range navigation and refinement behave exactly as before.
- Force a Plotly draw error: the plot surface becomes visible at full opacity.
- Reduced motion: no entrance.

## Out of scope

- The draft thumbnail request after opening.
- Plot paper colour in dark mode.
- Entrance effects for thumbnails, exports, portable reports and import previews.
- The default number of cycles (stays 30).
