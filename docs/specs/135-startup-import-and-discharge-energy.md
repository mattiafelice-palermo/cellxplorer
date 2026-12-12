# 135 — Startup recovery, analysis navigation, import and Cycles accuracy

**12 December 2026 · Alpha.83 implementation checkpoint · Crosscurrent at 1.3×**

Follow-up child [135.1 — Presentation PNGs, larger text and legend layout](135.1-presentation-pngs-and-legends.md) is implemented through Alpha.85 on the same branch.
Review document: [135.1 verification and screenshots](reviews/135.1-presentation-pngs-and-legends-review.md).

Follow-up child [135.2 — Desktop frame and adaptive time plots](135.2-desktop-and-adaptive-rendering.md) is implemented through Alpha.86.
Review document: [135.2 verification and screenshots](reviews/135.2-desktop-and-adaptive-rendering-review.md).

Follow-up child [135.3 — Tide What’s new tour](135.3-tide-whats-new.md) uses the approved window and softer wave.
Review document: [135.3 verification and screenshots](reviews/135.3-tide-whats-new-review.md).

The owner authorized `codex/135-startup-and-analysis` from main while 134 remains open. This branch is separate. The [visual guide](../agent-knowledge/visual-style-guide.md) applies. Written requirements take precedence over mockups. Keep private recordings, paths and identifiable screenshots outside the repository.

## A. Recover a background launch

The installed Spec133 Test Alpha.80 log showed a sidecar listening about 8 s after the startup message, followed by another launch about a minute later. A listening socket cannot prove which requests reached the process. In a separate browser run, one refused request while hidden reproduced the exact alert. A pending, paused TanStack Query retry has no data and `isLoading === false`. Before the fix App treated that as a terminal failure. A visible launch with sustained refusals also reached this screen after 61 requests.

- Keep one status query in `frontend/src/App.tsx`, with local policy in `startupStatus.ts`. Preserve the existing safe shell mount, database identity reconciliation, setup coordinator, deep links, saved views and guarded compatibility screens. No global query changes or independent service probe.
- Through the existing authenticated `GET /api/database/status` path, keep absent data pending while loading or paused. Internet connectivity does not govern loopback access. Resume a paused retry on visibility restoration. Retry transient errors on return, with an explicit Retry action on terminal failure and Open log folder in Tauri.
- Bound endpoint discovery and fetch together at 5 s per attempt. Retain the 300 ms initial interval, up to 60 retries for rapid refusals and five retries for successive timeouts. Avoid retrying a rejected credential or invalid status shape in a loop. A valid incompatible response must always reach its own recovery view. Never present an unconfirmed database failure as corruption.
- Verify using a real QueryClient, a hidden-page simulation lasting 60 s and foreground refusal, recovery, timeout and auth failures. In an isolated Windows build also test minimize, tray restore, cold and warm starts, failed sidecar, pending bootstrap and deep links. Capture actual response timing without recording tokens or data. Browser simulation establishes the state bug, not the original WebView2 history.

## B. Classic borderless splash · Crosscurrent at 1.3×

![Classic splash while reading the Alpha setup state](assets/135-classic.png)

**Locked layout.** Center a borderless 528 × 308 logical-pixel surface, with a transparent shadow margin, 16 px corners, a 54 px mark and a 23 px wordmark. Keep one centered line below the wave. Fade the old title out over 225 ms and the new one in over 355 ms. Replace text immediately under reduced motion. Show only actual loading messages, skipping fast phases without extending startup. No timeline or percentage. The older [Crosscurrent study](assets/135-crosscurrent.html) remains a motion reference.

Start with “Starting the local database service…”. Relay the coordinator's existing setup, compatibility and extended validation titles as the check progresses. Show the automatic library-opening title only when applicable. Never move a library choice, confirmation, error action or interactive preparation panel out of the main window.

**Locked owner selection.** Use B, Crosscurrent, at 1.3× from the [four Tidal lines variations](assets/135-flow.html). This supersedes the [initial study](assets/135-startup.html) and the [horizontal sweep](assets/135-tidal-lines.html). The two translucent sets of ten lines move in opposite directions and alternately converge and separate. Preserve the selected movement and opacity in the Alpha edition. Follow each channel's accent palette.

Keep the mark and type still. Draw both layers in a single canvas. Drive the curves and surrounding glow from the same clock, ending animation on handoff. Render the Alpha chip as live semibold Segoe UI text with modest letter spacing over the plain mark. The application header and What's New use the same lettering. Carry the type into Alpha and Beta app, installer, taskbar and tray artwork. Use full channel names on large icons and a heavier A or B at 16, 24 and 32 px. Keep Stable unchanged.

**Locked visual exception for startup only.** Subtle decorative motion is allowed here. Preserve short motion elsewhere. Use no user data, network requests or Plotly dependency. Reuse `frontend/index.html`, `frontend/vite.config.ts`, `appChannel.ts` and `channelPalette.ts`. Stable teal, Beta blue, Alpha purple. Resolve Auto, Light and Dark before React paint. Keep the product name accessible and one polite status.

The manual desktop launch shows one undecorated window while the main WebView mounts hidden and prefetches. Keep retries active during this initial hidden interval only. Fade in over 160 ms and hand off immediately on readiness, interrupting any motion. Avoid a waiting period for lists, caches, animation or background jobs. Yield without delay to setup, recovery, compatibility and update decisions. Never replay on later renders or tray restore. A background launch stays hidden. Verify 70–160% zoom, first frame, keyboard focus, slow and fast service, each theme and channel and no extra launch delay.

## C. Import & open analysis

### Placement and decisions

In `frontend/src/pages/InboxPage.tsx`, use the Step 3 review inside `ImportModalShell`. In `ImportModalPrimaryActions`, order the controls **Back**, **Cancel**, **Import N cells** (light primary), **Import & open analysis** (rightmost, filled primary). This owner decision supersedes the earlier mockup. Retain “Import one continued cell” in continued mode. No new action on Steps 1–2. Match adjacent button height and spacing. Wrap into deliberate rows at high zoom. Keep all controls above the scrollable work area and prevent horizontal clipping.

**Confirmation threshold.** Count new analysis samples after exclusions. Use 30 as a usability default. This is independent of performance limits. Use the same frozen draft that is submitted.

| Reviewed selection | Action before submitting |
|---|---|
| Zero valid Cells or any existing blocking condition | Both import actions follow the same disabled state and reasons. |
| 1–30 included Cells | Submit immediately using the existing default analysis name. No extra dialog. |
| 31 or more included Cells | Ask once, before any write. State the actual Cell count, warn that preparing plots may take longer and offer an editable, selected title. Back, Escape or close preserves the draft and returns focus. |
| One continued Cell, even from 31 sources | One ordered Cell entry. Validate source order, acknowledgments and folder tracking exactly as today. |

![Large-import confirmation in the running app](assets/135-large-import.png)

Default naming comes from `cellAnalysisCreate.ts` (`defaultAnalysisNameForCells`). Use the reviewed Cell name for one, “Analysis of N cells” for many. Preserve the trimmed title on confirmation. Never import from a stale confirmation if membership or validation changed. Use the current folder and replicate choices for the import as before. Keep the new analysis unfiled like the existing Cell Database command. Do not silently include group entries or other library selections. Include explicitly accepted metadata-only Cells with their ordinary limitations. Report counts and limitations before submission.

### Handoff contract

1. Share the existing separate and continued submission paths and locks. Capture the user's intent, title, expected count and import job token together. Guard synchronous double clicks on either action. Preserve review validation, conflict resolution, duplicate skips, order, metadata overrides, server checks, staged-source lifetime and cancellation semantics.
2. `POST /api/imports/cells` accepts a job. Acceptance does not mean success. Wait for the matching `useImportJobProgress` result with `registration_committed === true` and authoritative `created_cell_ids` from `backend/app/routers/files.py`. Use the committed IDs in request order. Test that order including parallel registration. Require the exact expected count and unique valid IDs. Never reconstruct IDs from names, a list reload, checked rows in the replicate pane, maximum ID, browser order or a previous job.
3. Build one entry per committed Cell via `analysisEntriesForCells`. Share the creation logic from `NewAnalysisFromCellsModal.tsx`. Send `POST /api/analyses` with `{title, folder_id: null, entries: [{kind: "cell", ref_id: …}]}`. The example ellipsis denotes the committed integer ID. No saved plot, folder clone or extra Test. Preserve normal server-side activity logging and validation.
4. Trigger creation once per job at commit. Claim the handoff before any asynchronous work. Keep ordinary Done / Continue in background behavior for plain import. For this intent show “Opening analysis…” and prevent the ordinary close path from racing the handoff. Preserve imported highlights and refreshes from `continueInBackground`, invalidate analyses and tree, then close and navigate once to `/analyses/{id}` using the existing leave guard. Do not wait for unrelated refetches or all cache work. The editor must show preparation and eventual update or actionable failure for each affected sample. Verify this with a delayed cache job before depending on early navigation.
5. Precommit rejection or rollback means zero analyses. On missing/mismatched IDs after commit, keep the Cells and offer the Cell Database. On a confirmed title conflict, prompt for a new title and retry creation only. Any postcommit error must state that the Cells have been imported. Never resubmit the import. Keep an explicit “View imported Cells” exit. If creation succeeded but navigation failed, offer the existing analysis by its returned ID.
6. No blind retries of a create whose response was lost. Reconcile through the Analysis Database and require explicit resolution before another create. UI locks alone cannot guarantee exactly-once delivery across process death. No automatic replay after a restart. If durable retries become a requirement, design a server-side idempotency contract before enabling them.

### Verification

Cover 0, 1, 30 and 31 included Cells, 31 files reduced to 30, one continued Cell with many sources, duplicate and name conflicts, metadata-only inclusion, grouping, Back/Cancel, changed draft, double activation, repeated progress events, unmount, slow cache, rollback, postcommit failure, 409, lost response and guarded navigation. Assert request counts, IDs, order, title and the opened analysis's shared sample set. Recheck plain import, keyboard focus, readable light/dark states and fixed-footer layout at 100%, 125% and 160% zoom. Capture the actual before/after flow from each supported review entry point.

## D. Discharge-energy confidence (S2)

For verified BioLogic GCPL without a recorded directional energy column, `backend/app/services/cycle_energy.py` resolves energy at analysis time. `integrate_phase` sums the mean endpoint voltage times the measured directional capacity increment for each valid adjacent interval within its executed step. V × mAh yields mWh. Signed voltage matters. The minimum, final reading and simple mean of sampled voltages do not determine energy. Native energy and unavailable-data rules stay intact.

The private case had 15 discharge-first cycles with 78 discharge samples each. Capacity varied by less than 0.0006 mAh. Cycle 4 had a deeper end dip than cycle 1, yet the earlier plateau more than compensated. Energy peaked on cycle 8 and eased by cycle 15. Independent trapezoids over the cached voltage and capacity reproduced all 15 values within 1e-10 mWh. Integration using the constant cached current and elapsed time differed by less than 0.18% and preserved the trend. This is evidence for the current method on this case. It does not establish a general tolerance, instrument accuracy or decoder equivalence.

- **No formula change.** Keep provenance, gap checks, negative-net handling, capacity reconciliation, pairing, exports, summary caches and `CALC_VERSION` unchanged. The power/time comparison is diagnostic only. Do not substitute control current for measured increments.
- In `tests/test_cycle_energy.py` add a synthetic discharge-first example with capacity points [0, 1, 3, 4] mAh and two voltage profiles. Flat [1.2, 1.2, 1.2, 1.2] gives **4.8 mWh**. [1.3, 1.3, 1.3, 1.0] gives **5.05 mWh** despite its lower minimum. Assert independently specified totals, direction, cycle IDs, provenance, correct unequal-interval weighting and identical Q. Add a case where the loss dominates and energy falls. Retain tests for gaps, counter reversals, incomplete participation, native holes and negative voltage.
- Prove visible Cycles values and CSV agree for the synthetic case. Confirm Time/Capacity cycle alignment under the same pairing. Verify no dependence on plot thinning or viewport. No private data fixture or screenshot values as golden expectations.
- In `frontend/src/features/analyses/editor/families/cycles/` share the explanation between `cycleEnergyBasis.ts` and `CyclePlotCard.tsx`. Keep the short existing annotation. Add a keyboard-accessible sentence to calculated-energy details, “A brief voltage dip can be outweighed by a higher voltage over more of the discharged capacity.” Preserve the signed-voltage and unavailable-value explanation. Do not label E/Q as the existing mean-voltage statistic. Keep this contextual, without another permanent plot overlay.

## E. Cycle duration and time axes

The reported verified GCPL recording has no absolute timestamps, so the timestamp-based primitive duration is missing throughout. Its elapsed clock is continuous. The discharge times cover less than 0.43 ms of variation around 38.23 min. Plotly magnified this spread and the fixed margin clipped the decimal prefix. These are distinct issues.

1. For programmed, complete, single-source verified GCPL cycles with missing duration, use the observed first-to-last `total_time_s` span divided by 3,600, including rests within the cycle. Require finite monotonic time, adjacent record indices, one acquisition segment and a positive span. Preserve native durations, missing calendar dates and raw data. Never invent a boundary at the next cycle, extrapolate the last charge, bridge a gap or combine different clocks. Leave unproven or re-paired spans unavailable.
2. Share the verified source-local pass already used for energy in `cycle_energy.py`. Include a separate duration policy in the Cycles evidence key and memo. Project the span into the metric frame in `analysis_engine.py` before filtering. The stored per-cycle summary remains timestamp-only. No primitive Parquet or CALC_VERSION change. Keep the Neware summary fast path. Give an explicit unavailable message when no plotted duration is known.
3. For automatic linear time axes with automatic ticks and less than one second of variation around a positive value, pad by the larger of 1% of the midpoint and one second. Keep valid values and units intact, including in data exports. Do not override manual bounds, explicit ticks, log axes or zoom. Ignore missing values when examining extents. Allow sufficient tick-label space on both vertical axes.
4. Keep help and generated MCP explainers aligned with the calculation. Voltaic efficiency uses the ratio of arithmetic mean voltages. Capacity loss uses previous minus current capacity in the sequence before range filtering. Charge/discharge times use step clocks. Capacity aggregates step increments. Calculated energy and native counter precedence must remain clear.
5. The final programmed cycle in the reported recording ends during charge. Its observed duration is shorter. The high CE compares a full discharge against the recorded shorter charge, so do not mark it as demonstrated performance improvement. This spec changes neither pairing nor completion policy.

## F. Analysis navigation

Keep the family row (Time / capacity through Settings) pinned immediately under the workspace tabs, with both bars below the fixed app header. Use shared offsets in `app.css` and avoid applying UI zoom twice. Preserve tab focus, deferred activation, retained panels, draft state, selection, plot zoom and the independently scrolling saved-list viewport.

Reserve a compact slot at the right of the family row. Show a subtle primary Tabler up arrow with tooltip and accessible name “Back to top” when the main plot has passed above the visible area. Where no plot is present, use a viewport-relative scroll threshold. Keep the button out of plot surfaces, thumbnails, style controls and exports. Hide it at the top without shifting tabs. Activate with mouse or keyboard. Return focus to the selected tab, scroll the page back, and respect reduced motion. Schedule scroll measurements once per frame and dispose observers when leaving the editor.

## G. Default analysis titles

Suggest `Untitled analysis` in New analysis. If taken in the destination, try `Untitled analysis (1)`, `Untitled analysis (2)` and so on, using the first free number. Compare trimmed, case-insensitive titles across the complete list, including rows hidden by filters or pagination. Treat No folder as its own destination.

Recompute the automatic suggestion on folder changes. Preserve any user edit. If another client takes an automatic title before submission, refresh the list and retry once with the next available title. Keep normal conflict feedback for custom titles.

## Implementation verification

The Classic Windows test installer was launched and restarted with a separate library snapshot. The borderless splash yielded to a single full-size window displaying 149 cells. In a separate Edge test of the packaged frontend, the main document stayed hidden after a refused first request. Normal startup, extended validation, a library choice, an incompatible database and rejected credentials each produced exactly one handoff. The extended validation run showed all three setup messages. The choice remained in the main window.

The Classic follow-up passed 103 Rust tests and all four uncached preflight stages, including 196 backend modules and 181 frontend files. The first run exposed a plot navigation test that left a fake window in the shared Node process. The test now restores the globals it added, and the navigation and toolbar tests pass together. After a restart, the copied library's cell names and IDs, source hashes and paths, and both analysis records matched the original.

The isolated browser test used the built frontend, a disposable source server and a copied GCPL cache with the original instrument deliberately offline. The installed Alpha library was untouched.

- Replayed one refused first request, simulated hidden visibility for a minute, then restored visibility. No premature alert. Request two succeeded. A separate rejected-credential run showed Retry and recovered.
- Built Alpha, Beta and Stable with their own colors and labels. In headless Edge the Alpha splash held through a delayed response, respected explicit light and dark preferences, released the shell on success, auth failure, incompatibility and a portal dialog, and stayed static under reduced motion. Compared canvas pixels at six matched times in each theme. All twelve frames matched the selected Crosscurrent study at 1.3×.
- Four fixtures with one duplicate opened one three-Cell analysis. With 31 included fixtures, Escape preserved the review. A duplicate title prompted for a rename and opened the analysis after the original commit.
- With six saved plots, the bars remained pinned and the arrow restored scroll position zero at 100% and 125%. Verify native WebView2 at 160%, narrow layouts and keyboard-only navigation before final sign-off.
- Compared 448 displayed values from all 30 available individual Cycles quantities to a separate numeric audit. Both capacity-loss series correctly start at cycle two. FEC lacked a nominal capacity. This check covers the cached recording, default pairing and unnormalized views. It does not certify instrument decoding or other families.
- The uncached preflight passed all four stages in 541.31 s with six workers, including 196 backend modules and 181 frontend test files. The final Crosscurrent and energy-help edits followed the build step. Rebuilt all three channels, rechecked TypeScript, and reran all 181 frontend test files plus the cycle energy module on that revision. All 182 passed. Native WebView2 verification remains a release check.
