# Spec 122 independent review

Reviewer: Fable 5.2. Implementer: Opus 5.5. Date: 2026-12-02.
Branch: `feature/smooth-plot-opening`.

The reviewer worked in a detached copy with its own library and ports, received the spec and the
diff but not the implementer's conclusions, and reproduced each finding.

## Round 1 — `88a39f4b`. Verdict: changes required

During the round the owner asked to remove the per-series fade (`bd0c1907`), and the reviewer was
told to stop examining it.

| Id | Severity | Finding | Disposition |
|---|---|---|---|
| F1 | major | The WebGL series fade redrew the scene without clearing it, so semi-transparent lines (replicate members at 0.35, CE at 0.7) were left nearly opaque until the next real redraw. | Obsolete: the per-series fade was removed in `bd0c1907`. A test now asserts the entrance never touches the Plotly scene or traces. |
| F2 | minor | The server adopted any client `maximum`, so a stale-high library total (5000 on a 221-cycle selection) produced an empty window. Not a regression: `main` computes the same window client-side. | Fixed. The server declines a `maximum` beyond the last cycle in its own source plans, and the client keeps the two-step default. |
| F3 | minor | The warm-up was a 351 ms main-thread task at about 5.6 s on the Library page; its idle callback had a 5 s timeout, so it also ran on a busy page. Its two WebGL contexts waited for garbage collection. | Fixed. It runs only in reported idle time, never on a timeout, and loses its contexts explicitly. The task itself remains; see the spec amendment. |
| F4 | minor | No test failed if the card kept sending `default_window` after the session was settled. | Fixed. The settled wiring is pinned; the reviewer's mutation now fails a test. |
| F5 | nit | The server honoured `default_window` on preview (`persist: false`) and anchored requests; only the client withheld it. | Fixed. The server ignores it there. Saved-plot requests are still withheld by the client only: the server cannot tell them apart. |
| F6 | nit | Scene access was tested only against a hand-built fake scene. | Obsolete with F1. |

Confirmed by the reviewer: one live request and no 1-3 request on six analyses; the same cache key
for a default-window request and an explicit 192-221 request; fallback conditions equal to the
compute path; exactly one surface fade on New plot and on opening a saved plot, none on navigation,
axis changes or hiding a Cell, and none with reduced motion. A `tests.test_import_search_live`
timing failure under load was reproduced by both sides; the module passes alone and on a quiet
machine, and the branch does not touch it.

Not verified: the declined path in a browser, multi-source and BioLogic reconstructed Cells, an A/B
first-draw comparison with `main`, retained hidden panels, a forced draw error in a real browser,
portable export or Save as while a plot opens, whether the warm-up shortens the first opening, and
Tauri/WebView2.

## Round 2 — `83006f99`. Verdict: **clean**

Every round 1 fix was rechecked: after the entrance the WebGL canvas equals a cleared redraw (F1);
a `maximum` of 5000 or 222 on a 221-cycle selection is declined while 221 gives 192-221 (F2); all
warm-up contexts are lost right after it (F3); removing the server's data check, its persist or
origin condition, the surface animation's end hook, its fallback timer, its pointer listener or the
1.5 s safety reveal each fails a test (F2, F5, entrance). The declined path was exercised in a
browser by inflating the library total: two live requests, then the seeded ordinary query, as on
`main`.

| Id | Severity | Finding | Disposition |
|---|---|---|---|
| R1 | minor | The warm-up is still one main-thread task, about 190 ms, in the first idle period after 5 s; an idle period can fall between keystrokes. | Accepted for now: it is the owner's chosen trade of moving that cost out of the first plot opening. Reported to the owner. |
| R2 | nit | The context release is pinned by a source assertion only; emptying the list of canvases passes every test. | Accepted. A behavioural test would need Plotly and WebGL in the test runner. |

Not verified: multi-source and BioLogic reconstructed Cells (the new check compares the client total
with the plan segments' last cycle; if a library total legitimately exceeds it, the plot opens in two
steps as on `main`), an A/B first-draw comparison with `main`, retained hidden panels, a forced draw
error in a real browser, export or Save as while a plot opens, whether the warm-up shortens the first
opening, and Tauri/WebView2.

