# 123 — Plot feedback fixes

**Status:** Implemented; review complete (three Fable rounds), awaiting merge approval.
**Branch:** `feature/plot-feedback-fixes`, from `main` at `02dc6ed2`.
**Depends on:** 122 (smooth plot opening, merged). Read 099 (BioLogic MB), the charge-balance notes in
`canonical-cycling-data.md`, the Time/Capacity refinement and zoom-memory notes in
`state-and-performance.md`, and 051/052 (Time/Capacity navigation).
**Review document:** [123 review](reviews/123-plot-feedback-fixes-review.md).

Read [`../agent-knowledge/visual-style-guide.md`](../agent-knowledge/visual-style-guide.md) first.

## Problem

The owner reported six issues on 2026-12-02. Each was investigated before this spec was written.

| # | Observed | Cause |
|---|---|---|
| P1 | "Charge transfer is uncertain after a gap or an unverified reading in RDO_19901_Cell1_16_MB_C05. The balance ends at the last supported sample." appears on top of the plot, in a varying position. | `charge_balance.trajectory` invalidates every BioLogic MB operation change (`same_source & ~same_step & clock advancing`). The invalid row becomes NaN and the cumulative sum stays NaN, so the balance of almost every MB file ends at its first operation change (RDO: row 16 of 1538). The badge text sits after the header, navigation and error blocks, whose heights vary. Nothing on the plot shows where the balance stopped. |
| P2 | Removing (or hiding) a long Cell does not shrink an automatic axis range to the remaining Cells. | Time/Capacity zoom memory survives a sample change (`zoomSignature` excludes the selection), Plotly `uirevision` keeps a mouse range across the new result, and the `armed` pointer latch survives a click that produced no relayout, so the next programmatic range is saved as a user zoom. Hidden samples stay in the Plotly data and autorange counts them again after any later `Plotly.react`. |
| P3 | DCIR is shown only in mΩ. | `dcir_mohm` is the only presented unit. |
| P4 | The "cycles not shown" notice stays open over everything, even when other menus open. | `OutOfWindowCellsNotice` and `NegativeTimeNotice` set `closeOnClickOutside={false}`. |
| P5 | The "how is this plot calculated" button sits far from the subtitle it explains, and its equations are plain text. | `PlotHeader` places the button in the right action group. `plotExplainers.ts` stores formulas as prose strings. |
| P6a | After Plotly autoscale, zooming in again no longer loads finer data. | Not reproduced after the D3 changes (see D7). Most likely the `armed` latch from P2 and the wrapper's own refit relayouts being treated as user zooms, so a later zoom was compared with a wrong saved range. |
| P6b | Image exports (PNG/SVG/PDF) look coarse, also when zoomed. | `exportTraces` always rebuilds from the decimated overview result (`currentResult`), never from refined or full data, while the layout keeps the zoomed range. |
| P6c | The owner wants CSV to contain all data regardless of plot resolution, with an optional stride. | CSV/Parquet already export every row (`precision: "full"`). There is no stride option. |

### P1 measurement (2026-12-02, the owner's three MB files, read only)

The MB adapter maps capacity from the recorded increments `raw_dq_mAh` inside each operation. The
boundary row's own `raw_dq_mAh` is the instrument's measured charge for the interval since the
previous retained record, including the part of that interval in the old operation.

| File | Rows | Operation changes | Recorded charge at changes | Throughput |
|---|---|---|---|---|
| RDO_19901_Cell1_16_MB_C05 | 1 538 | 44 | 0.0000 mAh | 16.9 mAh |
| EGU_4078_40-100SOC_EOL_04_MB_CB1 | 117 834 | 453 | 1.31 mAh total, max 0.011 mAh | 113 446 mAh |
| ISL_BVL_LE_32916_…_08_MB_CE4 | 31 469 | 285 (+24 EIS gaps) | 0.0017 mAh total | 242 mAh |

In EGU the sum of boundary `dq` equals the sum of the half-cycle counter `raw_q_charge_discharge_mAh`
changes over the same boundaries (1.3143 mAh both), which independently confirms `dq` as the
boundary transfer. Across the 24 excluded EIS executions in ISL the counter moves by up to 2.5 mAh,
so an EIS gap is real missing data and must keep stopping the balance.

## Owner decisions (2026-12-02)

1. **The MB balance carries across ordinary operation changes** using the measured charge, after the
   measurement above. Genuine gaps (omitted records, excluded EIS executions, unverified readings)
   still end it.
2. All six items are in scope, in one spec and one branch, with a Fable review cycle.

## Design

### D1 — MB charge balance across operation changes (P1)

- `biologic_mb.map_mb_to_canonical` adds the optional canonical column
  `biologic_mb_boundary_dq_mah`: the recorded signed `raw_dq_mAh` on each operation-boundary row
  that follows a retained record of the same acquisition segment, when capacity is available;
  NaN everywhere else. Capacity limitations leave the whole column NaN.
- `charge_balance.trajectory`: on a same-segment MB operation change, a finite boundary transfer whose
  sign agrees with the polarity of the old or the new operation (or whose magnitude is below
  1e-7 mAh) makes the row valid. Its signed value enters the balance, its magnitude the throughput.
  Without such a value the row stays invalid, as today. The gap, unverified-reading and
  rejected-capacity rules are unchanged.
- Half-cycle capacity counts a boundary transfer only when its sign matches the new operation's
  phase; a tail of the previous operation is not moved into the new half.
- Bump `BIOLOGIC_GCPL_ADAPTER_REVISION` to `gcpl22`, so `.mpr` raw caches and every analysis result
  keyed on the per-source parser identity are rebuilt. `CALC_VERSION` stays: the balance is computed
  at request time from raw rows, and no other format's results change, so a bump would only force
  needless Neware rebuilds.
- Update the MB section of `canonical-cycling-data.md` and the AGENTS summary.

### D2 — Where the balance stops is visible (P1)

- The Time/Capacity response already carries `charge_balance_incomplete`. It now adds `stop_x`, the
  drawn x of the Cell's last supported sample, when that sample is inside the shown window. The plot
  draws a dotted full-height vertical line there in the Cell's colour, labelled "Balance ends"
  (a Plotly shape label; shapes have no hover).
- The text badge moves into a compact notice in the plot's title row (a yellow warning icon that
  opens a popover listing the affected Cells), the same place and style as the out-of-window notice,
  so its position no longer depends on other blocks. When the stop is outside the shown cycles the
  popover says so and no line is drawn.

### D3 — Automatic axes fit the shown samples (P2)

- **Adding or removing a sample** resets zoom memory: sample membership (`selection.entries` only,
  `timeCapacityZoomScope.ts`) is part of `zoomSignature` and of `uirevision`, in every Time/Capacity
  mode. A hidden Cell is stored in `selection.exclusions`, so exclusions are not membership.
- **Hiding a sample** is not a membership change. It keeps a mouse zoom and refits only Auto axes that
  hold no zoom, to the visible traces, through the wrapper's visibility relayout. An axis is held when
  zoom memory, the stacked viewport, an accepted stacked refinement viewport, a live pan or a frozen
  pan y holds a range for it; the held state is read from that state, never from the layout object,
  because Plotly writes its computed ranges back into the layout it receives. The refit is
  reapplied after every new declarative figure, because Plotly autorange counts opacity-0 traces
  again, but never after the user's own zoom or pan.
- Implementation note: an explicit visible-fit range in the declarative layout (the first design) was
  dropped. Together with a visibility-dependent `uirevision` it sent a `Plotly.react` on every
  hide/show, which reused trace objects `Plotly.restyle` had already set to opacity 0, so a re-shown
  sample stayed invisible. The wrapper now also compares with the resident opacity.
- The `armed` latch (`zoomArmLatch.ts`) disarms 1.5 s after pointer-up or pointer-cancel; only a
  relayout that a pointer press (drag, double-click or modebar click) produced is saved as a user
  zoom. Only the echo of the wrapper's own refit is withheld from `onRelayout`.
- Manual axis ranges (style `mode: "manual"`) are never touched.

### D4 — DCIR in Ω (P3)

- `presentation.dcir_view.unit?: "mohm" | "ohm"` (default `"mohm"`). Display only; the backend,
  caches and exports of the computed table keep mΩ.
- Values divide by 1000 for Ω; axis title, subtitle, hover and reference lines follow the unit.
  Switching the unit converts a manual y range so the view stays the same.

### D5 — Notices close on outside click (P4)

`OutOfWindowCellsNotice` and `NegativeTimeNotice` close on an outside click and Escape, like other
popovers. Their content and triggers are unchanged.

### D6 — Explainer next to the subtitle, with rendered equations (P5)

- The info button moves into the subtitle line, right after the subtitle text, as a subtle icon
  button with the same tooltip and accessible name.
- Explainers gain an optional structured `equation`, rendered as native MathML (supported by the
  WebView2/Chromium engine) through a small in-house builder (`plotEquations.ts`) that creates
  elements with `React.createElement`, never from HTML strings. No new dependency. Prose formulas
  that are definitions rather than equations stay text.
- Worded quantities are emitted as upright `mi`, not `mtext`: MathML Core treats `mtext` as
  space-like, so `mtext, mo, mtext` forms one embellished operator and Chromium drew the minus sign
  with no spacing. Operators carry explicit MathML Core spacing. The popover is up to 460 px wide and
  a long fraction scrolls inside it instead of running past its edge.

### D7 — Refinement after autoscale (P6a)

Checked in the browser on the stacked view after the D3 changes, with a probe counting points in the
shown x range: zoom refines; autoscale then zoom refines again; double-click then zoom refines
(1 140 points in view); Reset axes then zoom refines. The original failure did not reproduce, so the
fix is the D3 latch and the suppressed internal relayouts. Regression tests cover the latch
(disarm after the grace period, re-arm on a new pointer) and the wrapper's early return for its own
relayouts. Reproducing on `main` was not done; it would need a separate built frontend.

### D8 — Image exports at full detail (P6b)

- PNG/SVG/PDF exports of Time/Capacity post the render spec to
  `POST /analyses/{id}/time-capacity/figure` with the drawn x range (the zoomed viewport, or the shown
  window) and `max_points_per_cell = min(250 000, max(20 000, 10 × export pixel width))`, lowered so that all
  Cells together stay within 1 000 000 points (never below 1 000 per Cell). The route
  skips the screen's worker path, keeps every row inside the range plus one neighbour on each side up
  to that budget, and keeps each trace's min/max envelope above it. A curve that leaves the range and
  re-enters it is broken there, as in viewport refinement. Values use standard precision, which is
  far below a pixel.
- When that request fails, the export falls back to the data on screen and shows a yellow
  notification.

### D9 — CSV stride (P6c)

- The data export keeps every row by default. A "Keep every Nth row" number input (1 to 1000,
  default 1) adds `row_stride` to the native export route and applies the same rule in the browser
  fallback. The first and last exported row of each Cell are always kept.

## Verification

- Backend unit tests: MB boundary transfer mapping (including EIS exclusion and capacity
  limitations), balance continuity, sign rejection, gap stop, half-cycle attribution, export stride.
- The owner's three MB files re-measured: balance reaches the end for RDO and EGU, and stops at the
  first EIS gap for ISL. In the app, RDO's balance runs to its last sample (no notice); ISL's line is
  drawn at 602 min, which is 10.0 h after its first record (94.6 h on the instrument's MB clock).
- Frontend: direct tests for zoom-memory reset, latch clearing, DCIR unit conversion, equation
  rendering and export decimation; in-app browser check at desktop width in light and dark themes.
- `python scripts\preflight.py --no-cache`.
