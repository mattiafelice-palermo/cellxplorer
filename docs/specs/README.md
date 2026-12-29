# Feature specs

- [139 — Plugins, and new analyses from another program's link](139-plugins-and-new-analysis-links.md).
  **Implemented on `feature/139-desk-new-analysis-link`, awaiting review (not merged).** A plugin is a small
  settings file, installed by the user, that lets another program's `cellxplorer://new-analysis` links open a
  dialog with a name and the status of each cell. After the user confirms, missing files are imported and the
  analysis is created and opened. Format: [plugins.md](../plugins.md).

- [138.1 — Parsing and cache-build compute speedups](138.1-parsing-and-cache-build-compute.md).
  **Implemented child of 138, on `feature/perf-batch-138`.** Protection-window sort crash fix, Maccor text decoded once per chunk, Maccor
  durations without regex, vectorised `phase_capacity` and consecutive-time metadata, and search header reads
  without the protocol rebuild. Exact parity.

- [138.2 — Search discovery, indexing and query speedups](138.2-search-discovery-indexing-and-query.md).
  **Implemented child of 138, on `feature/perf-batch-138`.** Parallel network discovery, batched catalog lookups, one open per Excel
  workbook in search indexing, catalog write fixes, a faster query route and a library generation counter.
  Supersedes the unimplemented 127.2 draft.

- [138.3 — Startup imports and installer size](138.3-startup-and-installer-size.md).
  **Implemented child of 138, on `feature/perf-batch-138`.** Alembic imported only when migrating, a measured `openpyxl` warm-up
  decision, a distribution Rust profile, unused sidecar modules excluded, a faster recovery hash and a measured
  compression choice.

- [138.4 — AI connection (MCP) latency](138.4-mcp-latency.md).
  **Implemented child of 138, on `feature/perf-batch-138`.** Indexed Cell facts, bulk loading, one serialisation per result, waiting
  without held sessions, fewer `tasks.json` writes and a safely keyed hidden-name list.

- [138.5 — UI responsiveness and idle work](138.5-ui-responsiveness-and-idle-work.md).
  **Implemented child of 138, on `feature/perf-batch-138`.** Listener and interval fixes, resize throttling, idle polling that keeps
  notifications, backend idle work, an activity-events index and idle-time query persistence.

- [138 — Startup memory, maintenance short-circuit, bootstrap status, frontend boot split and cycle-energy speedups](138-startup-memory-cache-frontend-and-analysis-speedups.md).
  **Implemented on `feature/perf-batch-138`, awaiting review (not merged).** Five parity-preserving performance items (D1–D5):
  single-threaded BLAS (backend private memory 586 → 104 MB), budget-first scientific cache enforcement, fast acknowledged
  Alpha/Beta status, a 0.8 MB boot bundle instead of 6.2 MB and Cycles-family compute halved, with all-family results
  unchanged. Approved with amendments A1–A4 (owner review, 2026-12-15).
  Review document: [Review 1](reviews/138-startup-memory-cache-frontend-and-analysis-speedups-review.md).

- [137 — Plot navigation, axis ranges, search refresh and Processing failures](137-plot-navigation-and-search-refresh.md).
  **Follow-up on `codex/137-cumulative-review`.** Cancel and size zoom boxes precisely, isolate current ranges, allow signed bounds,
  control startup folder walks and acknowledge failures without losing job details.
  Samples now offers a compact first ten, the full list and a folded header across plot tabs.
  Review document: [Cumulative review and follow-up](reviews/137-plot-navigation-and-search-refresh-review.md).

- [136 — Alpha startup, analysis readiness and cycle navigation](136-alpha-startup-and-analysis-readiness.md).
  **Implemented for Alpha.96.** [Review and measurements for all six reports](reviews/136-alpha-startup-and-analysis-readiness-review.md) · [Review cycle](136-agent-coordination.md).
  The original startup timings and the source of the additional cache writes remain unconfirmed.

- [135 — Startup recovery, analysis navigation, import and Cycles accuracy](135-startup-import-and-discharge-energy.md).
  **Implemented through Alpha.94.** Includes the three follow-up children below.
  [Classic borderless splash](assets/135-classic.png) with Crosscurrent at 1.3× and one fading status line.
  - [135.1 — Presentation PNGs, larger text and legend layout](135.1-presentation-pngs-and-legends.md).
    **Implemented and reviewed through Alpha.85.** Transparent PNGs, aligned layers and full series names in live and exported legends.
    Review document: [135.1 verification and screenshots](reviews/135.1-presentation-pngs-and-legends-review.md).
  - [135.2 — Desktop frame and adaptive time plots](135.2-desktop-and-adaptive-rendering.md).
    **Implemented and reviewed through Alpha.94.** Two-row desktop header, Iris and Inset, Frost analysis tabs, scrolling, adaptive time plots and setup window ownership.
    Review document: [135.2 verification and screenshots](reviews/135.2-desktop-and-adaptive-rendering-review.md).
  - [135.3 — Tide What’s new tour](135.3-tide-whats-new.md).
    **Alpha.88.** Five interactive features, performance measurements and grouped bug fixes.
    Review document: [135.3 verification and screenshots](reviews/135.3-tide-whats-new-review.md).

- [134 — Fast tests and one preflight](134-fast-tests-and-one-preflight.md).
  **Alpha.82 on main, parent open.** Children share `codex/134-preflight`.
  [134.3 routine local preflight](reviews/134-fast-tests-and-one-preflight-review.md#verified-routine-preflight) met the revised 30 s target at 18.23 s median. The 134.3 fresh full baseline took 114.24 s.
  - [134.1 — Reliable preflight timings and scheduling](134.1-preflight-timings-and-scheduling.md) — implemented, awaiting review.
  - [134.2 — Thirty-cycle scientific references and reusable test assets](134.2-thirty-cycle-references.md) — implemented, review at parent completion.
  - [134.3 — Reduce repeated work and qualify the full preflight](134.3-qualify-full-preflight.md) — implemented, [qualification and findings](reviews/134-fast-tests-and-one-preflight-review.md#cumulative-implementation-review-of-13411343) recorded. Independent review and owner approval pending.
  - [134.4 — Run the complete preflight in 30 seconds](134.4-fresh-preflight.md) — implemented. [Five fresh runs](reviews/134-fast-tests-and-one-preflight-review.md#1344-implementation-evidence) passed at 128.71 s median. One routine run took 41.03 s. The 75 s milestone and reliable Windows CI remain open.
  - [134.5 — Local merge checks and test costs](134.5-local-merge-checks.md) — implemented. [Local guard](../local-merge-checks.md) verified in disposable repositories. Activation deferred until review.
- [133 — Plot navigation, double-click editing, Cell adder columns and sample folders](133-plot-navigation-and-cell-adder-columns.md).
  **Implemented (0.29.0-alpha.80), merged to main 2026-12-11.** Columns menu and an Added column in the Cell adder, a
  simpler plot toolbar, live Shift + drag panning with data drawn as the plot moves (except
  Cycle-aligned), mouse-wheel zoom, Alt + drag axis-locked panning, double-click a plot
  element to open its settings, and folders that organise an analysis's sample list.
  Branch `feature/plot-navigation-and-cell-columns`.
- [132 — Performance improvements](132-performance-improvements.md).
  **Open (parent); children 132.1–132.6 merged to main as 0.29.0-alpha.79 (2026-12-10).** An
  umbrella for measured performance work, one child at a time: each child proves one slowness,
  fixes it with scientific parity, and shows the gain. Children are added as the owner chooses
  them; the owner decides when the parent closes. A later child starts on a new branch from
  `main`. Branch so far: `feature/performance-improvements`.
  - [132.1 — Fewer network round trips in the file check](132.1-fewer-round-trips-in-the-file-check.md).
    **Implemented and reviewed** ([review](reviews/132.1-fewer-round-trips-in-the-file-check-review.md)). Continue with 1355 network files took 148 s, almost all
    waiting on per-file round trips. Sources now open without CPython's extra handle query, the
    check before the read comes from the open handle, and the file check runs 64 files at a time.
    The same open serves phase 1/2 header hints, the phase 2 quick preview (one open instead of
    two) and phase 3 registration and cache builds. On small share files: file check 45–64% less,
    header hint 30% less, preview 34% less.
  - [132.2 — Faster Check and update](132.2-faster-check-and-update.md). **Implemented and reviewed** ([review](reviews/132.2-faster-check-and-update-review.md)). Check and update of
    72 grown network sources: 214 s → 54 s in a simulation (3–4 min reported), a third less CPU. Each
    changed file is read from the share once (the check's copy is reused), unchanged size and date are
    not read, and saved plots are queued once per update.
  - [132.3 — What is left after Check and update](132.3-what-is-left-after-check-and-update.md). **Implemented, reviewed.**
    Updates overlap the copying on mains power when idle, fewer share checks, a check covering the
    automatic one takes over, badge stats shared per opening, saved-plot images from a Plotly frame
    with points placed by Plotly's mapping: 54 s → 38 s; 36 plot images 21 s → 5.6 s.
    Review document: [reviews/132.3-what-is-left-after-check-and-update-review.md](reviews/132.3-what-is-left-after-check-and-update-review.md).
  - [132.4 — Incremental cache update for a grown source](132.4-incremental-cache-update.md). **Implemented, reviewed.**
    A grown Neware source's cache is rebuilt from its previous cache: only rows from the first row of
    the old last cycle are recomputed, byte-identical to a full rebuild, with a full-build fall-back
    whenever anything does not line up. Cache build of a grown file with 10 % new records: 0.42 → 0.25 s
    at 71 k records, 2.64 → 1.17 s at 570 k (from the second growth on; A alone 0.34 s / 1.55 s).
    Review document: [reviews/132.4-incremental-cache-update-review.md](reviews/132.4-incremental-cache-update-review.md).
  - [132.5 — Fast saved-plot images for every point style](132.5-general-fast-plot-images.md). **Implemented, reviewed.**
    The 132.3 fast path generalised: Plotly draws every line and one point of each look, the other
    points are copies of Plotly's own point at Plotly's own position. Covers lines and points and
    per-point colours or sizes, for any plot family and file format.
    12 Cycles plots drawn as lines and points: 18.0 s → 6.7–7.2 s for all their images (same session);
    portable SVG still pixel-identical.
    Review document: [reviews/132.5-general-fast-plot-images-review.md](reviews/132.5-general-fast-plot-images-review.md).
  - [132.6 — Lighter saved-plot thumbnails](132.6-lighter-saved-plot-thumbnails.md). **Implemented, reviewed.**
    PNG thumbnails, the Analysis Database hover thumbnail made on first hover, and the previous
    thumbnail kept in a desaturated waiting look while a plot is redrawn.
    Review document: [reviews/132.6-lighter-saved-plot-thumbnails-review.md](reviews/132.6-lighter-saved-plot-thumbnails-review.md).
- [131 — BioLogic CV current, honest source warnings and import fixes](131-cv-current-and-backlog-fixes.md).
  **Merged to main as 0.29.0-alpha.72 (2026-12-09).** Show the BioLogic charge-CV current reconstructed from ΔQ/Δt (display and export
  only, EC-Lab parity pending an owner export), one plain notice instead of a "source offline"
  badge per source (and no false offline marks), a responsive Load cells address bar with
  Forward, damaged files apart from unreadable ones, no silent downloads of online-only files,
  and five small interface fixes. Branch `feature/cv-current-and-backlog-fixes`.
  Review: [131 review](reviews/131-cv-current-and-backlog-fixes-review.md).
- [131.1 — Simplify Spec 131: CV current without a reader bump, folder tracking without Append](131.1-simplify-cv-current-and-online-only.md).
  **Merged to main (2026-12-09).** Child of 131.
- [130 — Faster network reads: file check, `.ndax` details and Excel workbooks](130-faster-network-reads.md).
  **Implemented** (merged 2026-12-08, 0.29.0-alpha.70). `.ndax` details in 2 read requests instead
  of 4 and each Excel workbook opened once (plus calamine's own load) when indexing, both with
  identical results; the file check measured against the link on the office network and the VPN,
  no change supported. Review: [130 review](reviews/130-faster-network-reads-review.md).
- [129 — Import and library fixes from the backlog top ten](129-backlog-import-and-library-fixes.md).
  Review: [129 review](reviews/129-backlog-import-and-library-fixes-review.md).
  **Implemented** (merged 2026-12-08, 0.29.0-alpha.71). Lock the import footer while registering, fix the Cell database
  showing 2 Cells after an import, create an analysis from the Cell database, keep Load cells
  usable when the remembered path is unreachable, remove duplicates in one click, make "Some
  files need attention" actionable, fix the lost first click on Load cells, stop another folder
  flashing when opening a folder (replacing the dropped NAS check), handle OneDrive on-demand
  files, and name import name conflicts. Branch
  `feature/backlog-import-library-fixes`.
  - [129.1 — Load cells follow-ups from the installed test build](129.1-load-cells-test-build-follow-ups.md).
    **Implemented** (merged 2026-12-08, 0.29.0-alpha.71). No red error for the folder Load cells opens by itself, a Review panel that
    only finds files with the check run once at Continue, remembered check results, Stop and a
    startup-only What's new, Mantine in its cascade layer, and no flashing Excel files.
  - [129.2 — Load cells and Cell Database follow-ups from the second test build](129.2-load-cells-second-test-build-follow-ups.md).
    **Implemented** (merged 2026-12-08, 0.29.0-alpha.71). A large selection stays fast, Continue after exclusions reuses the
    inspection, scrollbars never cover content, and Cell Database rows fade before the pinned
    Actions column.
- [128 — Faster imports from network locations](128-faster-network-import.md).
  **Implemented, merged** (single-read header kept). Baseline profile on synthetic data, then parallel registration checks with the
  final hash moved out of the write transaction, one sequential copy-and-hash per network source
  in cache build, header-cache reuse for every format during inspection, and a leaner
  `GET /api/cells` (PRAGMAs, one covering query, freelist maintenance). Branch
  `feature/faster-network-import`.
  - [128.1 — Network import follow-ups from the real-share run](128.1-network-import-follow-ups.md).
    **Implemented, merged.** The cache build parses the copy that registration's final hash pass makes of
    each network source, and the analysis editor's Cell list reads the technique facet from a
    covering expression index and never waits for network stats.
  - [128.2 — Single-transfer network imports](128.2-single-transfer-network-import.md).
    **Implemented, merged** (branch `feature/faster-network-import-v2`). Stage A
    resolves each folder once; the cache build may use 8 workers on local copies; registration
    trusts a settled, unchanged inspection copy instead of downloading the source again (the
    owner's relaxation of Spec 128 invariant 1).
- [127 — Faster header indexing on network locations](127-faster-network-header-indexing.md).
  **Implemented** (D4 dropped). Stop automatic search refreshes from holding indexing off, keep
  warm header readers through short foreground work, and release the catalog read snapshot and
  publish header results in batches, all with full catalog parity. Opening each `.xlsx` once was
  dropped because it needs parser changes. Branch `feature/faster-network-indexing`.
  - [127.1 — Concurrent header reads per reader process](127.1-concurrent-network-header-reads.md).
    **Implemented.** Several headers in flight per reader process (threads in at most four
    disposable processes), per-file blame kept by retrying a failed process's unfinished files one
    at a time.

- [126 — Driving CellXplorer analyses through MCP](126-mcp-analysis-sessions.md).
  **Implemented; review 1 resolved; minimised-window run passed; Codex qualified; second-client and update-while-connected checks open.** A local MCP connection (off by default) lets an AI
  client find samples, read saved analyses, calculate Cycles values, get figures drawn by the app
  and, if allowed, save a new analysis. Activity Center lists AI tasks; Open a copy.
  Implementation order is [126.1 — Connector access and bridge](126.1-mcp-connector-access.md),
  [126.2 — Read and calculate tools](126.2-mcp-read-tools.md),
  [126.3 — Tasks, figures and saving](126.3-mcp-tasks-figures.md), then
  [126.4 — Desktop delivery and acceptance](126.4-mcp-desktop-delivery.md).
  [Review 1 and review 2](reviews/126-mcp-analysis-sessions-review.md).
  **Amendment 2 (planned 2026-12-04):** approvals and session grants, then the remaining features in
  four rounds. Round 1: [126.5 — Permissions and approvals](126.5-mcp-permissions-approvals.md),
  [126.6 — Library discovery](126.6-mcp-library-discovery.md),
  [126.7 — Cycles completion](126.7-mcp-cycles-completion.md). Round 2:
  [126.8 — Family tasks](126.8-mcp-family-tasks.md),
  [126.9 — Time/Capacity](126.9-mcp-time-capacity.md),
  [126.10 — Figure style](126.10-mcp-figure-style.md). Round 3:
  [126.11 — Library changes and exports](126.11-mcp-library-changes.md),
  [126.12 — Scientist visibility](126.12-mcp-scientist-visibility.md). Round 4:
  [126.13 — MCP protocol features](126.13-mcp-protocol-features.md),
  [126.14 — Access hardening and clients](126.14-mcp-access-clients.md),
  [126.15 — Qualification and help](126.15-mcp-qualification-help.md) (items 4 and 5 implemented; the real-client items are pending the scientist's approval),
  [126.16 — Bulk calls, step table and raw data files](126.16-mcp-bulk-and-raw-data.md) (implemented),
  [126.17 — Source files, imports, continuations and the file index](126.17-mcp-sources-imports-index.md) (implemented),
  [126.18 — Finishing a saved analysis](126.18-mcp-saved-analysis-editing.md) (implemented 2026-12-05),
  [126.19 — Working guide and approvals in the AI client](126.19-mcp-guide-and-client-approvals.md) (implemented 2026-12-05),
  [126.20 — Questions only in the AI client](126.20-mcp-questions-only-in-the-client.md) (implemented 2026-12-05).

- [125 — Managing many saved plots](125-saved-plots-management.md).
  **Merged with Revision 1 (header and selection layout); review 1 resolved; awaiting owner testing.** Scrollable Saved plots list with
  selection, batch delete, style groups for presets and applying a style to selected plots, batch image
  export to one ZIP, and large-export limits. [Review 1](reviews/125-saved-plots-management-review.md).

- [124 — Alpha 0.29.0-alpha.61 release](124-alpha61-release.md).
  **Complete; published and independently verified.** Publishes the merged changes since Alpha .55 (unpublished .56–.60).

- [123 — Plot feedback fixes](123-plot-feedback-fixes.md).
  **Complete; three review rounds, merged.** MB charge balance across operation changes with a visible stop marker; automatic axes fit
  the shown samples; DCIR in Ω; closable notices; explainer beside the subtitle with MathML equations;
  zoom refinement after autoscale; full-detail image exports and an optional CSV stride.

- [122 — Smooth plot opening](122-smooth-plot-opening.md).
  **Complete; review-clean, owner-tested and merged.** New Time/Capacity plots open on their final window in one request; a brief
  first-draw fade; draft thumbnails wait for the plot; idle WebGL warm-up.

- [121 — Alpha 0.29.0-alpha.55 release](121-alpha55-release.md).
  **Complete; published and independently verified.** Hotfix for blank Time/Capacity plots
  in .54; 255 local test files/modules, Windows and signed native gates passed; public
  signature/feed verified.

- [120 — Stable series colours and one default-style resolver](120-stable-series-colours.md).
  **Complete; review-clean and signed off by the owner (2026-12-02).** Colours stay with their sample when others are hidden or removed;
  the editor, plots, previews and exports share one default style. C-rate asymmetry draws its lines.

- [119 — Alpha 0.29.0-alpha.54 release](119-alpha54-release.md).
  **Complete; published and independently verified.** Exact cycle shades, gradient
  controls and cancellation fixes since .52; 255 local test files/modules,
  68 reference cases, Windows and signed native gates passed; public signature/feed verified.

- [118 — Alpha 0.29.0-alpha.52 release](118-alpha52-release.md).
  **Complete; published and independently verified.** Consolidated .30–.51 analysis,
  import and BioLogic changes; 255 local test files/modules, 68 reference cases,
  exact-main Windows and signed native gates passed; public signature/feed verified.

- [117 — Time/Capacity series Shades](117-time-capacity-series-shades.md).
  Colour and opacity by an aligned scientific quantity, with shared scales and per-series overrides.

- [116 — Time/Capacity charge balance and estimated SOC](116-time-capacity-charge-balance.md).
  Recorded charge inventory across cycles with per-Cell measured or mass-based calibration.

- [115 — Alpha 0.29.0-alpha.29 release](115-alpha29-release.md).
  **Complete; published and independently verified.** Maccor, cache-sharing and
  BioLogic MB fixes since Alpha .24; local/Windows and signed native gates passed.

- [114 — Alpha 0.29.0-alpha.24 release](114-alpha24-release.md).
  **Complete; published and independently verified.** Maccor support, normalization,
  concurrent imports and release cards since Alpha .16; local/Windows and signed native gates passed.

- [113 — UI lightness, startup responsiveness, and slow-laptop profiling](113-ui-lightness-performance.md).
  **Complete; prepared for Alpha `0.29.0-alpha.15` with build, 1,037 frontend tests, Rust/installer tests, and 6× CPU Edge A/B profiling passed.**
  Post-mortem spec and benchmark record covering startup code-splitting + idle Plotly prefetch, frame-1 boot splash, isolated background-job polling, Cell/Analysis table lightness & pagination, anti-flash network-drive navigation feedback, power-menu update bubble, and foreground post-update restarts.

- [112 — Alpha 0.29.0-alpha.14 release](112-alpha14-release.md).
  **Release verification in progress.** Consolidate the completed .4–.13 checkpoints; virtual cells remain planned separately.

- [111 — Virtual cells for BioLogic experiments](111-virtual-cells.md).
  **Planned, non-implementable parent.** Combine existing physical cells as an ordered virtual analysis sample, with reversible grouping and run-scoped protocol analysis.
  Children in implementation order: [111.1 Identity, storage and resolution](111.1-virtual-cell-identity.md), [111.2 Combine, ungroup and tracking](111.2-virtual-cell-lifecycle.md), [111.3 Join-aware timeline and preview](111.3-virtual-cell-timeline.md), [111.4 Cycles and scientific references](111.4-virtual-cell-cycle-metrics.md), [111.5 Existing analyses, Steps and overlap](111.5-virtual-cell-analysis-selection.md), [111.6 Library actions and reversible preview](111.6-virtual-cell-library.md), [111.7 Portable reports and pilot verification](111.7-virtual-cell-portable-closure.md).

- [110 — Analysis naming, C-rate categories and current appearance](110-analysis-naming-rate-current.md).
  **Complete; focused tests, in-app browser checks and clean-Windows preflight passed.**

- [109 — Alpha startup tour ordering and Alpha .2 release](109-alpha-startup-tour.md).
  **Complete; Alpha .2 published and independently verified.** Show the tour after the
  actual library-setup gate; include the CP fixes with signed/native gates passed.

- [108 — Source-evidenced CP loop display boundaries](108-cp-loop-display-boundaries.md).
  **Complete; Astra/browser/private-corpus and clean-Windows preflight passed.**
  Split drawn CP curves at validated source loop boundaries; never infer breaks from elapsed time alone.

- [107 — CP electrode potentials and scoped cache repair](107-cp-electrode-potentials.md).
  **Complete; Astra, browser, private-corpus and clean-Windows preflight passed.**
  Preserve and expose Ewe, Ece and Ewe−Ece in sequential CP plots with scoped cache repair.

- [106 — Alpha 0.29.0-alpha.1 release](106-alpha29-release.md).
  **Complete; published and independently verified.** Signed build/native gates, public
  installer signature and Alpha feed passed; Stable and Beta unchanged.

- [105 — Scientific What’s New cards and chooser restoration](105-whats-new-release-cards.md).
  **Complete; browser and clean-Windows preflight passed.** Four scientific cards using production UI in the initial tour composition; restore the pre-104 Alpha chooser.

- [104 — Balanced Alpha library cards](104-balanced-alpha-library-cards.md).
  **Superseded by the user's reversal in 105.** Restore the prior Direct actions chooser.

- [103 — Cell identification, useful warnings and throughput](103-cell-identification-warnings-and-throughput.md).
  **Complete; identity, source warnings, cumulative/FEC and signed GCPL energy passed browser/export,
  private-corpus, frozen, clean-Windows and exact-revision Astra gates.** Children: [103.1](103.1-imported-cell-identification.md),
  [103.2](103.2-useful-source-limitations.md), [103.3](103.3-cumulative-quantities-and-fec.md),
  [103.4](103.4-calculated-gcpl-energy.md).

- [102 — Tcl timezone archive and bounded PyArrow packaging](102-tcl-timezones-arrow-packaging.md).
  **Complete; frozen science, clean-Windows preflight and signed native installer gates passed.**
  Preserve both Tcl resource layouts, omit audited Arrow optionals and reduce controlled local
  extraction by 20.3%; whole-update and newer-runtime timing boundaries are documented.

- [101 — Archive backed timezone data](101-archive-backed-timezone-data.md).
  **Complete; frozen science, clean-Windows preflight and signed native installer tests passed.**
  Direct ZIP loading removes 597 installed files net; Tcl and metadata audit retained.

- [100 — Foreground-first startup indexing](100-indexing-foreground-priority.md).
  **Implemented; 54 focused tests passed, clean-Windows preflight pending.** Defer indexing through setup and foreground requests.

- [099 — BioLogic MB cycling measurements](099-biologic-mb-cycling.md).
  **Complete; Astra review and clean-Windows preflight passed (227 files/modules).**
  Both original MB layouts are importable and plottable with EIS operations excluded;
  existing readers/cache identities are preserved. Local native listener verification
  remains bounded by the previously documented host limitation.

- [098 — Faster Windows MPR header I/O and Alpha release](098-faster-header-io.md).
  **Complete; published in Alpha 0.28.0-alpha.25.** Fresh completion/Activity/filter
  browser acceptance, both private corpora, clean-Windows branch/exact-main
  preflight (226 files/modules), signed native release gates and independent
  public installer/signature/notes/feed verification pass. Local listener-reporting
  limitation is documented; no test was skipped. Includes unreleased 096–098;
  Stable and Beta remain unchanged.

- [097 — Bounded parallel index header readers](097-bounded-parallel-index-headers.md).
  Implemented and verified; 3.33× median full-scan gain, exact real-folder metadata/progress/rescan parity,
  clean [Astra medium review](reviews/097-bounded-parallel-index-headers-review.md), 225-module/four-stage preflight passed.

- [096 — Indexer spool access and clear progress](096-indexer-spool-progress.md). Complete; merged into main. Real-folder checks and full local/GitHub Windows preflight passed.

- [095 — Cumulative Alpha.22 release review](095-alpha22-release-review.md).
  **Complete; published in Alpha 0.28.0-alpha.22.** Cumulative 084–094 changes
  since published Alpha.17, with both private corpora, native short-path test,
  local/exact-main preflight, signed native gates and independent public
  installer/signature/notes/feed verification. Stable and Beta are unchanged.

- [094 — Pinned Cell actions](094-pinned-cell-actions.md).
  **Complete; browser and preflight passed.** Keep row actions visible while scrolling.

- [093 — Cell table bottom scrollbar](093-cell-table-bottom-scrollbar.md).
  **Complete; browser and preflight passed.** Reachable scrollbar with a faded overlap.

- [092 — Cell library usability](092-cell-library-polish.md).
  **Complete; preflight passed.** Cell details, Permissive defaults,
  faster resizing, data refresh timestamps and About dialog.

- [091 — Single continuous project-table header dividers](091-single-table-header-dividers.md).
  **Complete; browser, Astra Medium review and preflight passed.** Keep one
  grid divider while retaining column resizing.

- [090 — Scoped scientific cache compatibility](090-scoped-scientific-cache-compatibility.md).
  **Complete; Astra Medium review and preflight passed.** Reuse proven-compatible
  Neware scientific artifacts in place.

- [089 — Accessible MPR plotting recovery](089-mpr-plot-recovery.md).
  **Complete; browser, Astra Medium review and preflight passed.** Direct
  per-source Permissive retries in folder and indexed results.

- [088 — Import Recents and Back navigation](088-import-folder-history.md).
  **Complete; preflight, browser verification and Astra Medium review passed.** Record actual source folders at
  registration and return to prior visited folders with Back.

- [087 — Table sizing and electrode display names](087-table-electrode-controls.md).
  **Complete; preflight and cumulative Astra Medium review passed.** Persistent
  column sizing, saved channel display labels and live sample-name refresh.

- [086 — Create scientific presets during Cell editing](086-inline-scientific-presets.md).
  **Complete; preflight passed.** Add material and area presets directly
  from imports or Cell metadata, using the shared Settings lists.

- [085 — Indexed scan recovery and progress](085-indexed-scan-recovery.md).
  **Complete.** Continue after an identified header worker exit and clarify
  counts. The reported Alpha.17 network-drive failure remains unverified.

- [084 — BioLogic recording variants and permissive reading](084-biologic-reader-modes-and-recording-variants.md).
  **Complete.** Verified MPR reader extensions and per-source Safe/Permissive
  import, cache and plotting modes; independent Astra review, both private
  corpora, thirteen-file browser import and four-stage/219-module preflight pass.

- [083 — Live-search release recovery](083-live-search-release-recovery.md).
  **Complete; Alpha.17 published.** Path-free failure diagnostics, 30 local native
  lifecycle runs, local/exact-main preflight, signed native release gates and
  independent public signature/feed verification pass. No deadlines or indexing
  behavior changed; original intermittent cause remains unproven.

- [082 — Analysis plot save input crash](082-analysis-save-input-crash.md).
  **Implemented.** Capture text values before deferred save/rename modal state
  updates; six production-handler regressions, full browser save/reload acceptance
  and canonical no-cache preflight passed.
  Published in Alpha 0.28.0-alpha.17 with signed native gates and public-feed verification.

- [081 — Illustrated setup and explicit updater refresh](081-illustrated-setup-and-update-refresh.md).
  **Complete; merged and published in Alpha 0.28.0-alpha.16.** Compact 88 px Direct actions
  chooser, installation-aware safe setup and protected remote update refresh.
  Final no-cache preflight (4/4, 213 local modules), native 93/93, production
  confirmation/refresh regressions and light/dark/zoom browser acceptance pass.
  Exact-main CI, signed eight-case installer matrix and independent public
  installer/signature/feed verification pass; other channel blobs are unchanged.
  [R1 stale-entry follow-up](reviews/081-illustrated-setup-and-update-refresh-review.md)
  is implemented and verified (97 native tests, no-cache preflight 4/4).
  Published in Alpha.17; the published Alpha.16 tag remains unchanged.

- [080 — Local signed installer updates](080-local-signed-installer-updates.md).
  **Complete; merged and published in Alpha 0.28.0-alpha.15.**
  Signed local payload staging shares the protected automatic updater handoff.
  Native 91/91, six signed fixtures, browser layout checks and canonical no-cache
  preflight (4/4 stages, 211 test modules) pass. Signed hosted release gates and
  independent public installer/signature/feed verification pass; all non-Alpha
  channel blobs are unchanged. No signature/channel bypass or live-UAC claim.

- [079 — Reliable update recovery and explicit Alpha library choices](079-update-recovery-and-alpha-library-choices.md).
  **Implementation complete.** Astra High confirmed the NSIS declaration-order
  defect; 29 native fixtures, 83 native unit tests, reset-safety review and final
  no-cache four-worker preflight (210 test files/modules) pass. Failed updates can
  close safely; Alpha has separate Keep current and acknowledged Start empty actions.
  Published in Alpha 0.28.0-alpha.15 with 080; signed hosted release/native gates and
  public installer/signature/feed verification passed. Live installed-client/UAC
  acceptance remains unverified.

- [078 — Installer recovery crash](078-installer-recovery-crash.md).
  **Complete; merged and published in Alpha 0.28.0-alpha.14.** Embedded command quotes
  corrupted the native elevation structure. Opaque register input fixes the
  shared relay; 19 recovery cases, canonical/exact-main checks, signed native
  release gates and public signature/feed verification passed. All prior safety
  checks/deadlines remain. Live interactive/UAC acceptance is not claimed;
  published Alpha.13 stays immutable.

- [077 — Verified build optimizations](077-verified-build-optimizations.md).
  **Complete; merged and published in Alpha 0.28.0-alpha.13.** Relay observation
  synchronization, atomic publication handling and final-frame draining preserve
  all deadlines. Accepted signed rehearsal passed in 11m48s (single-run 2.3% gain;
  user waived repeats). Exact-main checks, release gates and independent public
  installer/signature/feed/channel-isolation audit passed. Prior failures remain
  recorded; no checks or deadlines were weakened.
  No rejected preflight shortcuts are included.

- [076 — Release CI critical path](076-release-ci-critical-path.md).
  **Complete.** Effective Rust cache repair, mandatory policy/native overlap and
  fresh-install bootstrap verified. Full signed rehearsal improved from 15m05s
  to 12m29s (single-run comparison); pip/uv inventory equivalence and all unchanged
  scientific/native gates passed. No release publication requested.

- [075 — Faster, quieter updates](075-faster-quieter-updates.md).
  **Complete; published in Alpha 0.28.0-alpha.12.** Native helper, audited runtime
  package and CI overlap/closure passed final review, signed native matrix and
  independent public installer/signature/feed verification. Differential updates
  are deferred; measured CI improvement was modest.

- [074 — Verified BioLogic replay recovery and private corpus](074-biologic-replay-recovery-and-private-corpus.md).
  **Implemented.** Bounded replay omission, a calm informational notice and a
  private six-source regression corpus; Astra review, independent capacity/CE
  verification, browser import and canonical preflight passed.

- [073 — Signed recovery bootstrap and mandatory upgrade gate](073-signed-recovery-and-upgrade-gate.md). Complete: approved settlement/spool correction, Astra Medium review, local preflight and full hosted native matrix passed. Accepted for integration; no release authorized.

- [072 — Interrupted BioLogic executions and readable source errors](072-interrupted-biologic-executions-and-readable-errors.md).
  **Implemented.** Evidence-backed restart without a rest row and specific
  readable source errors; Astra Medium review clean, real-file parity,
  browser acceptance and canonical preflight passed.

- [071 — BioLogic repeated executions and import eligibility](071-biologic-repeated-executions-and-import-eligibility.md).
  **Implemented.** Verified repeated GCPL executions, acquisition-proven Cell
  pairing/capacity/CE, and rejection-aware source selection; Astra Medium review
  clean, real-file production parity, browser acceptance and preflight passed.

## Alpha feedback improvements (shared sequential branch)

The user explicitly requested one branch, `codex/alpha-analysis-improvements`,
with independent GPT-6 Astra Medium review after each of these five specs:

- [066 — Replicate CE rendering](066-replicate-ce-rendering.md). Implemented; Astra Medium review, focused regressions, browser check and preflight passed.
- [067 — Understandable C-rate guidance](067-understandable-rate-capability-guidance.md). Implemented; Astra Medium review, focused regressions, browser check and preflight passed.
- [068 — Customizable reference lines](068-customizable-reference-lines.md). Implemented; Astra Medium review, focused regressions, browser check and preflight passed.
- [069 — Voltage/Capacity cycle shading](069-voltage-capacity-cycle-shading.md). Implemented; Astra Medium review, focused regressions, browser check and preflight passed.
- [070 — User-scope updates](070-user-scope-updates.md). Implemented; Astra Medium review, focused policy/compile checks and preflight passed. Signed native UAC/update matrix remains deferred.

Li||Li voltage scaling awaits source evidence; no speculative parser correction.
BioLogic MB cycling measurements are implemented separately in Spec 099 using
the subsequently supplied reference files; impedance analysis remains out of
scope. Axis breaks were declined in this batch.

- [065-search-introduction-redesign.md](065-search-introduction-redesign.md) redesigns the search announcement around a minimal folder-to-search example and full guide. **Implemented; Astra high review clean, full preflight and browser acceptance passed.**

- [064-indexed-search-filters.md](064-indexed-search-filters.md) adds searchable grouped filters,
  Preview / Filters tabs, library relationships, text conditions and saved searches.
  **Implemented; Astra high review clean, full preflight and local browser acceptance passed.**
  [Segmented highlight follow-up](reviews/064-segmented-highlight-followup.md)
  fixes shared selected-tab geometry at application zoom; review and preflight passed.

- [063-live-search-index.md](063-live-search-index.md) adds recursive directory notifications,
  safe recovery and scheduled refresh-only fallback with network-load acknowledgement.
  **Implemented; Astra review clean. Actual NAS and installed WebView acceptance remain deferred.**

- [062-search-match-explanations-and-whats-new.md](062-search-match-explanations-and-whats-new.md)
  clarifies source-header match reasons and adds a bundled, one-time search introduction in the next
  packaged release. **Implemented; Astra review clean. Packaged startup awaits rebuilt-app acceptance.**

- [061-activity-center-analysis-updates.md](061-activity-center-analysis-updates.md)
  adds a default Updates tab with grouped, durable affected-analysis notices, alongside existing
  Processing details, independent notification settings and Windows data-update toasts.
  **Implemented; Astra review clean, preflight and browser checks passed. Native OS toast delivery
  awaits verification in a rebuilt desktop app.**

- [060-indexed-source-search.md](060-indexed-source-search.md)
  adds subsecond search across user-selected source roots in the import picker, backed by a
  local, rebuildable filename and header-metadata index. **Implemented; Astra review, preflight,
  browser checks and frozen-backend smoke passed. Real UNC and installed WebView checks remain unverified.**
  Review: [060 review](reviews/060-indexed-source-search-review.md).
  Interaction refinements: [060 workflow follow-ups](reviews/060-indexed-search-workflow-followups.md).
  UI concepts: [060 mockups](060-indexed-source-search-mockups.html).

- [059-time-capacity-slider-latency.md](059-time-capacity-slider-latency.md)
  investigates the post-preparation slider regression and optimizes request planning,
  envelope downsampling and browser trace construction with exact parity. **Implemented;
  exact-parity tests, bounded browser acceptance and preflight passed.**

- [058-reusable-time-capacity-data.md](058-reusable-time-capacity-data.md)
  replaces exhaustive overlapping-window warmup with bounded reusable per-Cell arrays and
  vectorized numeric conversion. **Implemented; preflight and bounded browser acceptance passed.**

- [057-time-capacity-progressive-warmup.md](057-time-capacity-progressive-warmup.md)
  prepares active Time/Capacity navigation progressively during idle time, ignores mouse movement,
  yields to explicit interaction, and reuses bounded persistent results. **Implemented; overlapping-window sweep superseded by 058.**

- [`056-cycle-point-selection-and-detail-inspector.md`](056-cycle-point-selection-and-detail-inspector.md)
  adds transient rectangle, polygon, and single-point selection to the Cycles plot, with a
  non-modal exact-value table and an always-expanded within-cycle Time/Capacity detail explorer.
  Selection remains transient and excluded from plot dirty state and exports. **R6/R7/R8/R9/R10 browser
  refinements implemented; independent re-review pending. Focused browser checks are recorded in
  the spec; the full original manual matrix and final completion remain reviewer-owned.**
  R13/R14 recovery on `codex/recover-time-capacity-followups` restores the time modes, remaining
  cycle-navigation fixes, and memory-budget preparation on Alpha 29; independent review remains pending.
- [053-alpha-application-release-channel.md](053-alpha-application-release-channel.md)
  adds CellXplorer Alpha as a fully isolated third Windows product from the shared source tree:
  separate installation identity, profile root, deep link, updater feed, release tag family, purple
  branding, and manifest pointer while preserving Stable/Beta behavior. Implement sequentially on
  codex/alpha-release-channel:
  - [053.1-alpha-application-identity-isolation-and-packaging.md](053.1-alpha-application-identity-isolation-and-packaging.md)
    — exhaustive runtime channel identity, .cellxplorer-alpha isolation, purple theme/icons, Tauri
    overlay, shared NSIS integration, three-channel build stamps, and side-by-side package evidence.
    **Implemented; review pending.**
  - [053.2-alpha-updater-release-publication-and-closure.md](053.2-alpha-updater-release-publication-and-closure.md)
    — exact Alpha updater/tag/manifest rules, first-pointer bootstrap, three-channel GitHub release
    automation, all-non-target pointer protection, and cumulative installed/update closure.
    **Implemented — review-clean.** Review: [053.2 review](reviews/053.2-alpha-updater-release-publication-and-closure-review.md).
  - [053.3-alpha-first-launch-database-bootstrap.md](053.3-alpha-first-launch-database-bootstrap.md)
    — Alpha's own blocking first-launch setup offering start-empty, copy-Stable, or copy-Beta, by
    generalizing the verified Beta bootstrap machinery over a source channel while leaving both
    source products untouched and establishing no ongoing synchronization. Added by the user's
    2026-08-27 amendment to Parent 053 §6.1, which superseded the original no-copy rule. **Implemented —
    review pending.**
  **Non-implementable parent. Children 053.1 and 053.2 are implemented and review-clean; the
  cumulative Parent 053 review is [recorded](reviews/053-alpha-application-release-channel-review.md)
  and was clean but `BLOCKED` on the outstanding disposable installed/update matrix. The workflow was
  resumed on `codex/alpha-release-channel` (`053-agent-state.json`) to schedule Child 053.3, which is
  now the active child; the parent review must be repeated once it lands.**
- [`049-protocol-family-comparability.md`](049-protocol-family-comparability.md)
  adds a protocol-family comparison modal beside the protocol selector, distinguishing strict
  semantic identity from workflow and custom comparability without silently merging source-local
  targets. The user-authorized 049.1 extension adds explicit named analysis-local grouping and
  exact source-local target expansion. **Final review in progress** on
  `feature/semantic-protocol-signature`; the generated HTML mockup is included as the spec asset.
  - [`049.1-protocol-family-grouping.md`](049.1-protocol-family-grouping.md)
    extends the comparison surface into an all-family, split-pane grouping workflow with editable
    names, persisted analysis-local group metadata, and source-local step mapping. **Final review
    in progress.**
- [`048-test-fixture-runtime-optimization.md`](048-test-fixture-runtime-optimization.md)
  reduces redundant backend fixture/setup work and release/CI orchestration cost without changing
  application or scientific behavior. Parent 048 and children 048.1/048.2 are implemented and
  review-clean; the cumulative Parent 048 review is complete on the shared
  `feature/test-fixture-runtime-optimization` branch.
  - [`048.1-release-ci-runtime-optimization.md`](048.1-release-ci-runtime-optimization.md)
    reuses trusted exact-SHA Windows preflight results, warms shared main-branch Rust dependencies,
    and parallelizes independent release work while preserving every publication gate.
    **Implemented — review-clean.**
  - [`048.2-full-test-suite-profiling-and-runner-architecture.md`](048.2-full-test-suite-profiling-and-runner-architecture.md)
    profiles the complete backend/frontend test population, compares isolated runner architectures,
    and records the evidence-backed canonical runner decision.
    **Implemented — review-clean.**
- [`047-continued-cell-import-workspace.md`](047-continued-cell-import-workspace.md)
  redesigns Step 3's **One continued cell** mode as a compact three-column source-chain / preview /
  Cell-draft workspace while preserving continuation validation, lazy import performance, and the
  existing `Cell -> ordered SourceFiles` model. Implement sequentially on
  `feature/continued-cell-import-workspace`:
  - [`047.1-continued-cell-workspace-and-source-chain.md`](047.1-continued-cell-workspace-and-source-chain.md)
    — compact draggable source rows, stable per-source colors, three-pane geometry, and one
    footer-owned import action. Review: [047.1 review](reviews/047.1-continued-cell-workspace-and-source-chain-review.md).
  - [`047.2-source-colored-combined-continuation-preview.md`](047.2-source-colored-combined-continuation-preview.md)
    — one bounded source-colored combined preview using authoritative backend global-cycle stitching,
    with no Plotly legend and Raw data kept on demand. Review: [047.2 review](reviews/047.2-source-colored-combined-continuation-preview-review.md).
  - [`047.3-continuity-review-and-context-closure.md`](047.3-continuity-review-and-context-closure.md)
    — secondary continuity review, final regression/integration closure, performance-documentation
    update, and correction of the stale Project architecture mirror. Review: [047.3 review](reviews/047.3-continuity-review-and-context-closure-review.md).
  - [`047.4-continued-cell-folder-tracking.md`](047.4-continued-cell-folder-tracking.md)
    — optional per-Cell folder tracking that appends new stable matching files to the source chain
    under the global source monitor's gates, with deterministic ordering and no silent attachment.
    **Plan.**
  **047.1-047.3 implemented and review-clean; the first cumulative parent review was clean but
  BLOCKED on the outstanding browser/manual matrix. 047.4 was added afterwards by user decision and
  is now the active child; the parent review must be repeated once it lands.**
- [`045-faster-local-verification.md`](045-faster-local-verification.md)
  unifies backend modules and frontend policy files in one bounded preflight test pool, adds
  monotonic stage/task timing and slow-task reporting, and safely caches unchanged frontend
  policy tests. **Implementation ready for review.**
- [`046-series-appearance-manager.md`](046-series-appearance-manager.md)
  turns the Series appearance modal into a multi-selection and bulk-edit manager, adds persisted
  group-local ordering and real Plotly legend order, and provides a detached legend preview while
  keeping the scientific preview fixed. **Parent 046 complete/review-clean; cumulative manual/browser
  acceptance and final review complete.**
  - [`046.1-series-selection-and-bulk-editing.md`](046.1-series-selection-and-bulk-editing.md)
    — multi-selection, mixed-value bulk styling, legend membership, and Reset selected.
    **Implemented — review-clean.**
  - [`046.2-series-ordering-and-legend-order.md`](046.2-series-ordering-and-legend-order.md)
    — persisted group-local ordering, accessible reorder controls, and deterministic Plotly
    legend order. **Implemented — review-clean.**
  - [`046.3-detached-legend-preview-and-integration.md`](046.3-detached-legend-preview-and-integration.md)
    — detached passive Plotly legend preview and cumulative supported-family integration.
    **Implemented — review-clean.**
  Coordination: [`046-agent-coordination.md`](046-agent-coordination.md); workflow complete.
- [`043-context-sync-and-cache-reclamation.md`](043-context-sync-and-cache-reclamation.md)
  two independent maintenance parts, to be done in separate sessions. Part A folds Parent 040 into the
  project-context architecture file and closes the process gap that let those files drift 405 commits.
  Part B reclaims cache directories whose hash the database no longer knows (779 dirs / 1.64 GB
  measured on a real library) plus superseded parser-identity generations, without ever deleting a
  cache pinned by a saved analysis or belonging to an offline source. **Plan.**
- [`051-biologic-mpr-extensible-column-registry.md`](051-biologic-mpr-extensible-column-registry.md)
  extends the BioLogic MPR reader with registry-resolved required/optional columns while preserving
  canonical scientific safety. Both sequential children are implemented and review-clean; Parent 051
  is at final cumulative review on `feature/biologic-mpr-extensible-columns-051`. State is authoritative in
  [`051-agent-state.json`](051-agent-state.json).
  - [`051.1-biologic-mpr-cycle-reconstruction.md`](051.1-biologic-mpr-cycle-reconstruction.md)
    — source-local loop and bounded non-repeating cycle reconstruction, half-cycle diagnostic policy,
    parser reinspection, and closure regressions.
  - [`051.2-time-capacity-consecutive-capacity-axis.md`](051.2-time-capacity-consecutive-capacity-axis.md)
    — continuous consecutive capacity-axis coordinates, bounded refinement, and multi-Cell sparse-range
    handling.
- [`041-biologic-mpr-gcpl-support.md`](041-biologic-mpr-gcpl-support.md)
  adds independently authored BioLogic EC-Lab `.mpr` support for the verified GCPL/GCPL6 family,
  mapping into the canonical cycling, protocol, per-source cache/provenance, import, packaged-runtime,
  and generic three-electrode Time/Capacity paths. Implement only through six sequential children on
  `feature/biologic-mpr-gcpl-support`:
  - [`041.1-independent-mpr-container-and-data-reader.md`](041.1-independent-mpr-container-and-data-reader.md)
    — independent modular-container, VMP data-block, NumPy bulk decode, and fail-closed reader.
  - [`041.2-gcpl-canonical-timeseries-mapping.md`](041.2-gcpl-canonical-timeseries-mapping.md)
    — deterministic GCPL cycle/step/status/time/current/capacity/energy mapping into canonical raw data.
  - [`041.3-gcpl-settings-protocol-and-three-electrode-semantics.md`](041.3-gcpl-settings-protocol-and-three-electrode-semantics.md)
    — settings/log metadata, declared protocol, capabilities, and Ewe/Ece/Ecell semantics.
  - [`041.4-mpr-import-source-lifecycle-and-packaging.md`](041.4-mpr-import-source-lifecycle-and-packaging.md)
    — bounded inspection, import/source lifecycle, picker policy, scanner, and packaged runtime.
  - [`041.5-biologic-three-electrode-time-capacity-ux.md`](041.5-biologic-three-electrode-time-capacity-ux.md)
    — generic Cell/Working/Counter potential selection and truthful source presentation.
  - [`041.6-scientific-regression-real-file-parity-and-closure.md`](041.6-scientific-regression-real-file-parity-and-closure.md)
    — MPR regression, analysis-family checks, performance/licensing audit, documentation, and final review.
  **Implementation in progress; final cumulative review pending.** Follow [`workflow/README.md`](workflow/README.md); state is authoritative in [`041-agent-state.json`](041-agent-state.json) and handoffs are recorded in [`041-agent-coordination.md`](041-agent-coordination.md).
- [`040-canonical-cycler-data-architecture.md`](040-canonical-cycler-data-architecture.md)
  formalizes the existing Neware-like raw representation as a CellXplorer-owned canonical cycling
  contract, introduces source-format adapters and per-source parser/cache provenance, and adds an
  optional multi-voltage path without changing existing Neware science. Implement only through five
  sequential children on `feature/spec-040-canonical-cycler-data-architecture`:
  - [`040.1-canonical-cycling-data-contract-and-validation.md`](040.1-canonical-cycling-data-contract-and-validation.md)
    — canonical raw field/capability contract and validation.
  - [`040.2-source-format-adapter-dispatch.md`](040.2-source-format-adapter-dispatch.md)
    — format-neutral dispatch and explicit Neware binary/Excel adapter identities.
  - [`040.3-per-source-parser-cache-stitching-and-provenance.md`](040.3-per-source-parser-cache-stitching-and-provenance.md)
    — per-source parser identities across caches, stitching, analysis keys and provenance.
  - [`040.4-canonical-multi-voltage-path.md`](040.4-canonical-multi-voltage-path.md)
    — optional working/counter potentials through canonical raw/cache/stitch and Time/Capacity.
  - [`040.5-existing-format-regression-and-architecture-closure.md`](040.5-existing-format-regression-and-architecture-closure.md)
    — binary/Excel regression, legacy provenance, performance/docs and final cumulative review.
  **Parent 040 complete/review-clean; 040.1–040.5 implemented and review-clean, with the fresh cumulative parent review complete. The user's manual browser pass is the one outstanding item.**
  Coordination: [`040-agent-coordination.md`](040-agent-coordination.md).
- [`042-parser-identity-upgrade-preparation.md`](042-parser-identity-upgrade-preparation.md)
  — extends the existing startup capacity-summary backfill so a parsed source whose stored
  `parser_version` is behind its extension's current identity (an upgrade, never a deliberate cache
  clean — cache cleanup never writes that field) is prepared automatically, without recreating a
  cache the user deliberately cleared and without touching the 040.3 pinned-cache reparse gate.
  **Implemented.** Branch `feature/spec-042-parser-identity-upgrade-preparation`.
- [`039-neware-excel-export-support.md`](039-neware-excel-export-support.md)
  adds support for structured Neware `.xlsx` exports by mapping them into the existing canonical
  raw/protocol/cache model rather than creating an Excel-specific scientific path. Implement only
  through four sequential children on the shared `feature/neware-excel-support` branch:
  - [`039.1-neware-excel-timeseries-parser.md`](039.1-neware-excel-timeseries-parser.md)
    — point-level record mapping, executed-step reconstruction, status normalization, energy
    reconstruction, and step-summary validation.
  - [`039.2-neware-excel-metadata-protocol-and-cache.md`](039.2-neware-excel-metadata-protocol-and-cache.md)
    — metadata/test-plan reconstruction, parser dispatch/versioning, cache integration, and
    cycle-summary validation.
  - [`039.3-neware-excel-import-and-source-lifecycle.md`](039.3-neware-excel-import-and-source-lifecycle.md)
    — bounded import inspection, selection/scanning, Cell/source registration, source updates,
    frontend format exposure, and packaged runtime.
  - [`039.4-neware-excel-analysis-regression-and-closure.md`](039.4-neware-excel-analysis-regression-and-closure.md)
    — end-to-end analysis regression, format-neutral scientific verification, portable/source
    audit, real-workbook acceptance, release documentation, and final cumulative review.
  **Parent 039 complete/review-clean; 039.1–039.4 implemented and review-clean, with final cumulative review complete.** Coordination: [`039-agent-coordination.md`](039-agent-coordination.md).
- [`038-analyses-feature-modularization.md`](038-analyses-feature-modularization.md)
  moves all frontend Analysis Database, workspace, editor-family, plotting, saved-artifact, warmup,
  and portable-report ownership into `features/analyses/` while leaving the two route pages as
  thin adapters. This is a behavior-preserving eight-child plan on the shared
  `feature/analyses-feature-modularization` branch:
  - [`038.1-shared-plotting-and-visibility-foundation.md`](038.1-shared-plotting-and-visibility-foundation.md)
    creates the shared plotting home, extracts page-owned presentation/runtime/export helpers, and
    establishes one context-aware visibility policy. **Implemented; review-clean.**
  - [`038.2-analysis-database-and-workspace-organization.md`](038.2-analysis-database-and-workspace-organization.md)
    organizes the Analysis Database and workspace and makes the index route thin. **Implemented;
    review-clean.**
  - [`038.3-existing-editor-module-organization.md`](038.3-existing-editor-module-organization.md)
    moves the four already-separated scientific families plus protocol, recognition, diagnostic,
    and editor policy modules. **Implemented; review-clean.**
  - [`038.4-cycles-family-extraction.md`](038.4-cycles-family-extraction.md)
    extracts the complete Cycles frontend vertical slice and canonical figure builders.
    **Implemented; review-clean.**
  - [`038.5-time-capacity-family-extraction.md`](038.5-time-capacity-family-extraction.md)
    extracts the complete Time/Capacity frontend vertical slice and canonical figure builders.
    **Implemented; review-clean.**
  - [`038.6-saved-plot-artifacts-extraction.md`](038.6-saved-plot-artifacts-extraction.md)
    extracts saved previews/artifacts and moves draft and background-warmup modules.
    **Implemented; review-clean.**
  - [`038.7-portable-report-flow-extraction.md`](038.7-portable-report-flow-extraction.md)
    extracts portable estimate, source preflight/update, snapshots, export, and share orchestration.
    **Implemented; review-clean.**
  - [`038.8-analysis-editor-integration.md`](038.8-analysis-editor-integration.md)
    extracts `AnalysisEditor`, removes compatibility paths, makes `AnalysisPage` thin, reconciles
    durable architecture documentation, and runs final integration verification.
    **Implemented; review-clean.**
  **Parent 038 complete/review-clean; 038.1–038.8 are implemented and review-clean, with the final cumulative review complete.**
- [`035-user-experience-and-workflow-optimization.md`](035-user-experience-and-workflow-optimization.md)
  locks the shared UX decisions for the import browser, import pipeline, Analysis workflows, and
  plot presets. Children 035.1–035.12 use the shared
  `feature/spec-035-user-experience-optimization` branch.
- [`035.1-import-browser-folder-interaction.md`](035.1-import-browser-folder-interaction.md)
  separates folder navigation from recursive selection in the import browser. **Implemented**;
  review pending.
- [`035.2-import-browser-clickable-breadcrumbs.md`](035.2-import-browser-clickable-breadcrumbs.md)
  adds Windows-style clickable path segments while retaining manual path entry. **In progress**.
- [`035.3-windows-known-folder-resolution.md`](035.3-windows-known-folder-resolution.md)
  resolves redirected Desktop/Documents/Downloads folders through the Windows Known Folder API.
  **Implemented**; review pending.
- [`035.4-large-import-selection-warning-and-estimate.md`](035.4-large-import-selection-warning-and-estimate.md)
  adds explicit selected-file counts, size/root summaries, a large-batch warning, and local-history
  timing estimates before inspection. **Implemented**; review pending.
- [`035.5-staged-file-removal-and-duplicate-handling.md`](035.5-staged-file-removal-and-duplicate-handling.md)
  makes staged files removable and excludes registered exact duplicates from separate-cell import.
  **Implemented**; review pending.
- [`035.6-import-progress-ui.md`](035.6-import-progress-ui.md)
  adds truthful scan, inspect, and registration progress states backed by tokenized jobs.
  **Implemented**; review pending.
- [`035.7-import-inspection-concurrency-and-deduplication.md`](035.7-import-inspection-concurrency-and-deduplication.md)
  adds bounded concurrent file inspection, one batch identity snapshot, and fingerprint-safe
  metadata reuse during registration. **Implemented**; review pending.
- [`035.8-lazy-import-preview-and-cache-handoff.md`](035.8-lazy-import-preview-and-cache-handoff.md)
  loads previews only for the active staged source and reports post-registration cache preparation.
  **Implemented**; review checkpoint complete.
- [`037-per-series-style-editor.md`](037-per-series-style-editor.md)
  replaces global-only line styling with a per-series editor in its own modal: live preview,
  individual series control, and ordered rules for bulk styling. **Implemented** for the Cycles tab;
  review pending. Branch `feature/series-style-editor`.
- [`036-import-modal-shell-consistency.md`](036-import-modal-shell-consistency.md)
  gives the three import steps one shell: fixed geometry, a sticky footer holding all step
  navigation, and reserved notice/progress slots so the work area never moves. **Implemented**;
  review pending.
- [`035.12-import-browser-select-shown-and-resizable-panes.md`](035.12-import-browser-select-shown-and-resizable-panes.md)
  corrects the import-browser aggregate selection so shown folders are included, and adds a
  bounded accessible resize divider between the quick-access and file-browser panes. **Implemented**;
  review pending.
- [`033-updater-version-compatibility-and-errors.md`](033-updater-version-compatibility-and-errors.md)
  locks compact Beta successor ordering and gives update-check failures understandable,
  case-specific recovery messages.

Implementation plans for requested features. Use one Markdown file per request (or per coherent
batch of related requests). Exceptionally large cross-cutting features may use one parent spec plus
numbered child specs, as described below. Each implementable spec is written to be followed closely
by an AI agent that did **not** see the originating conversation, so it must be self-contained:

- State what already exists (files, functions, endpoints) so nothing is rebuilt.
- For each task: the exact file(s), current behaviour, target behaviour, and acceptance
  criteria. Reference code with grep-able anchors, not just line numbers (they drift).
- Call out data shapes, API endpoints, and any cache/recompute implications.
- End with a suggested implementation order and how to verify (`tsc`, `vite build`, `pytest`).

## Visual contract

Every spec that creates or changes UI inherits
[`../agent-knowledge/visual-style-guide.md`](../agent-knowledge/visual-style-guide.md), whether or
not the spec repeats that link. Spec authors and implementers must read it before making visual
decisions.

A spec may override the guide only through an explicit **locked design decision**. State the
exception, its scope, and why it is necessary; all unspecified details still follow the guide.
UI specs must include acceptance criteria for the relevant control geometry, light/dark behavior,
loading and failure states, truncation/overflow, and accessibility. A reference image defines the
requested composition, but it does not silently replace the application's established colors,
button hierarchy, typography, or feedback semantics.

## Branch workflow

Implement features **one at a time** on dedicated branches:

1. **Check for an open branch first.** If a feature branch is already in progress, complete and
   merge it before starting another feature. Do not leave multiple open feature branches.
2. **Branch before implementing.** When a spec moves from Plan to Implement, create a feature
   branch from current `main`. Record the branch name in the spec's implementation record when
   work begins.
3. **Push for review.** After each reviewable checkpoint (spec implementation complete, or a
   logical milestone the user should see), commit on the feature branch and push it to `origin`:
   `git push -u origin HEAD` the first time, then `git push`. Other agents and reviewers depend
   on the remote branch; do not leave finished work local-only unless the user explicitly opts out.
4. **Stay sequential.** Finish branch A → merge to `main` → start branch B. Parallel feature
   branches are discouraged because they often touch the same files (for example
   `LibraryPage.tsx` or `AnalysisPage.tsx`) and create merge conflicts.
5. **Verify on the branch.** Run `python scripts\preflight.py --full` before merge. Do not rely on
   feature-branch pushes for CI; preflight on GitHub runs for `main`, release tags, and manual
   workflow dispatch only.
6. **Merge locally.** Follow [Merge su main](../../AGENTS.md#merge-su-main) and use
   `git merge-checked <branch>` from the local main checkout once the guard is active.

For a parent/subspec feature, create one feature branch for the parent and keep all child
implementation on it. Implement children sequentially, with one focused implementation commit and
pushed review checkpoint per child. Review follow-up fixes may use additional focused commits. Do
not merge the branch to `main` between children; merge only after the parent-level acceptance and
integration verification are complete. Preserve the child commit boundaries rather than
squashing the entire parent feature into one commit unless the user explicitly asks.

Example:

```powershell
git checkout main
git pull
git checkout -b feature/cell-table-pagination
```

## Lifecycle

A spec is a living document, not a one-shot brief:

1. **Plan** — the sections above, written before implementation.
2. **Branch** — create one feature branch from `main`. Do not start a new branch while another
   feature branch is still open.
3. **Implement** — the agent follows the spec on that branch.
4. **Push** — commit reviewable work and push the branch to `origin` so another agent or reviewer
   can read the diff without your local tree.
5. **Review** — a reviewer writes findings to a **separate** review file under
   [`reviews/`](reviews/) (`reviews/NNN-short-kebab-title-review.md`), containing:
   - the verification actually run (commands + results), so nobody repeats it;
   - what was confirmed correct by reading the code, so nobody re-litigates it;
   - any pre-existing/known failures, explicitly flagged as *not* to be "fixed";
   - each finding as a numbered follow-up task (`R1`, `R2`, …) in the same
     file / current / target / acceptance format, with a priority;
   - what remains unverified (e.g. anything needing a real browser or the shared dev DB).

The implementing agent then works the `R*` tasks from that review file while keeping the linked
specification as the source of truth for intended behaviour. Do **not** append review findings or
`R*` task lists into the specification file itself.

### Parent and child specifications

Use a parent plus child specs only when a feature has several independently reviewable ownership
boundaries and one implementation would be too large or risky. This is not permission to split an
ordinary feature into artificial paperwork.

- The parent is `NNN-name.md`. It locks shared domain/scientific decisions, scope boundaries,
  dependency order, and final acceptance. It is a planning document, not an implementable batch.
- Children are `NNN.S-name.md`, where `S` starts at `1` and is local to the parent. Each child must
  be bounded enough for one implementation branch and review.
- Every child links to the parent, lists dependencies, repeats the exact current-code anchors needed
  for that child, and has its own acceptance and verification sections. “Read the parent” does not
  excuse an underspecified child.
- Implementers read the parent first, then exactly one child. A child can refine but cannot override
  a parent decision. Amend the parent explicitly when a locked decision genuinely changes.
- All children share the parent feature branch. Do not create or switch to a branch per child.
- Each child gets a focused implementation commit and pushed review checkpoint before the next
  child begins. Review-fix commits remain associated with that child.
- Reviews use `reviews/NNN.S-name-review.md`. The parent is complete only when every required child
  has a clean review and the final child has run the parent-level regression matrix.
- Stable child numbers are never reused, even if a child is cancelled. Mark it superseded and link
  its replacement.

### Implementation handoff prompt

For a standalone spec, replace `NNN-<name>`. For a child, replace both parent and child paths. Give
the implementing agent only one child at a time.

```text
Implement docs/specs/NNN.S-<child-name>.md.

First read docs/specs/NNN-<parent-name>.md in full, then read the child spec in full. The parent
locks the shared decisions; the child is the complete scope for this branch. Also read AGENTS.md,
docs/specs/README.md, the agent-knowledge files named by the child, and the visual style guide for
any UI work.

Rules:
1. Continue on the parent feature's shared branch. Do not create a child-specific branch. Work only
   on this child; do not pre-implement later children or broaden the feature.
2. Verify every current-code anchor before editing because the code may have changed since the
   spec was written. If an anchor moved, follow its current owner without changing the locked
   behavior.
3. Do not contradict a locked parent decision. Stop and request a parent amendment if one is
   impossible or scientifically unsafe.
4. Preserve unrelated and uncommitted user work.
5. Add the focused tests required by the child and run exactly the child verification. Do not
   claim unrun checks passed.
6. Do not use private example source files as committed fixtures. Use the synthetic contracts
   required by the spec.
7. Do not perform browser testing unless the user explicitly authorizes it. Record the manual
   checklist as not run when applicable.
8. Add an implementation record to the child: files/behavior changed, decisions made, exact
   commands/results, anything not run, branch, commit, and review link.
9. Run the child's verification, create its focused implementation commit, and push the shared
   parent feature branch for review. Do not merge the branch, version-tag, release, or begin the
   next child until this child reaches its required review checkpoint.

Ask only when the spec and current code leave a materially different product/scientific choice.
```

For a standalone spec, omit the parent line and read only the named spec.

### Review-follow-up handoff prompt

Paste this to the implementing agent, filling in the spec number. Add a short "watch out for"
line only when a task carries a hazard the spec cannot fully express (e.g. "R1 can only be
verified in a packaged build").

```
Implement the review follow-ups in docs/specs/reviews/NNN-<name>-review.md.

Read that review file first, then read the linked specification it reviews. The spec body is the
source of truth for intended behaviour; the review lists the tasks (R1, R2, ...).
For any UI work, also read docs/agent-knowledge/visual-style-guide.md before editing.

Rules:
0. Work on the spec's feature branch. If another feature branch is already open, finish it
   before starting this spec.
1. Do the R tasks in the order given under "Follow-up order", and only those. No
   unrelated refactors, no scope expansion.
2. The review's confirmed/verified list is settled. Do not re-check, re-derive
   or "improve" those — changing them is a regression, not a cleanup.
3. Decisions marked locked in the spec body stay locked. If a task seems to require
   breaking one, stop and ask instead of deciding for yourself.
4. Anything the review flags as a known/pre-existing failure is out of scope. Do not
   try to fix it.
5. Prefer patterns already used in this repo over inventing new ones — the review
   usually names the file that already does it right.
6. Run the checks in the spec's Verification section for the parts you touched. If a
   task cannot be verified in your environment, say so plainly rather than assuming
   it works.
7. When done, append a "## R* implementation record" to the review file (or update the
   linked spec's implementation record section if the spec already defines one): what
   changed per task, what you ran and the result, and anything you deliberately did
   not do.
8. Do not modify unrelated uncommitted work in the tree.
9. UI changes inherit the visual style guide unless this spec explicitly marks an override
   as a locked design decision.
10. After reviewable implementation, commit and push the feature branch to `origin` unless the
   user explicitly opts out. Other agents review from the remote branch.

Ask if a task is ambiguous rather than guessing.
```

The result comes back for review, which updates `R*` outcomes in the review file — the loop
continues until the section is clean.

### When to run `vite build`

`npx vite build` costs ~43 s and is the slowest check in the repo, so do not run it reflexively —
but do not skip it on a hunch either. It catches what `tsc` cannot: Rollup-level module
resolution, missing or renamed static assets, `index.html` references, CSS/asset pipeline
failures, dynamic `import()` of a non-existent path, and plugin/config errors.

**Required** when any of these changed:
`frontend/src/**` · `frontend/index.html` · `frontend/public/**` · `frontend/vite.config.ts` ·
`frontend/tsconfig.json` · `frontend/package.json` / `package-lock.json`.

**Not required** for: `frontend/tests/**` (not in the tsc program — `include` is `["src"]` — and
not in the Vite entry graph, so these need only `node --test`) · `backend/**` · Python `tests/**`
· `scripts/**` · `src-tauri/**` (validated by `cargo` / a Tauri build) · `docs/**` and Markdown.

`tsc --noEmit` is separate and much cheaper: run it for any `frontend/src/**` or `tsconfig.json`
change even when a full build is not warranted.

**When in doubt, build** — an unnecessary build is cheap; shipping an unbuildable tree is not.
Never skip the build for a release or packaging artefact. The authoritative table lives in
[`013-faster-preflight.md`](013-faster-preflight.md) §2.4, which also binds it to the automated
skip cache; keep the two in sync.

### Review effort

Reviews are **code reading first**. The implementer has normally already run `tsc`, the build,
and the test suite, so do not re-run them by default — say in the review that they were taken
as given. Spend the time on the things reading catches and tooling does not: correctness of the
core logic, spec deviations, and hazards the spec did not anticipate.

Run something only when it is cheap **and** decisive for a specific doubt — e.g. a single new
unit-test file that pins the change's core rule, or a read-only probe against real cached data
to confirm a numeric claim. Always state what was run and what was taken on trust.

**Beware of greps that cannot see the thing you are auditing.** A negative grep result only
proves the pattern you searched for is absent. Spec 004's review wrongly declared the dark-mode
sweep complete after grepping hex literals in `.tsx`; the remaining light surfaces were in
`bg="gray.0"` props and `.module.css` files, which that pattern could never match. When
auditing theming in this Mantine codebase, cover **all** of: hex literals, `bg="<colour>.0"` /
`.1` props, `var(--mantine-color-*-0)`, `--mantine-color-white`, and every `*.module.css`.
Numbered Mantine shades are fixed in both schemes — only semantic tokens and `light-dark(…)`
respond to the colour scheme.

## Naming

Standalone and parent specifications use `NNN-short-kebab-title.md`, where `NNN` is a zero-padded
counter that increments per feature. Child specifications use `NNN.S-short-kebab-title.md`, where
`S` is an unpadded positive integer local to the parent (`034.1-`, `034.2-`, ...). The number is
assigned when the spec is created and never reused, so it is a stable handle in conversation
regardless of title edits. Keep the index below in order and nest children under their parent.

Review documents use the same number and title with a `-review` suffix, stored separately under
[`reviews/`](reviews/): `reviews/NNN-short-kebab-title-review.md`. Multi-spec reviews may use a
combined name (for example `reviews/013-014-build-performance-review.md`). Child reviews preserve
the child identifier: `reviews/NNN.S-short-kebab-title-review.md`.

## Ingesting specs and reviews from Downloads

When a spec or review is provided in the user's **Downloads** folder (or attached in chat), the
implementing agent must **copy it into this repository immediately** — do not implement from the
Downloads path alone.

| Kind | Copy to |
|---|---|
| New or updated standalone/parent spec | `docs/specs/NNN-<name>.md` |
| New or updated child spec | `docs/specs/NNN.S-<name>.md` |
| Review / follow-up tasks | `docs/specs/reviews/NNN[.S]-<name>-review.md` |

Rules:

1. Copy on receipt, before or at the start of implementation — not after merge.
2. Normalize Windows duplicate suffixes such as `(1)` to the canonical filename.
3. Update the spec index below and any `Review document:` cross-links in the related spec.
4. Do not edit the Downloads original; the repository copy is the source of truth from then on.
5. If a review arrives while work is in progress, copy it to `reviews/` and continue follow-ups
   from that file.

## Reviews index

- [010-cell-library-columns-and-status-review.md](reviews/010-cell-library-columns-and-status-review.md)
- [011-cell-library-toolbar-source-maintenance-review.md](reviews/011-cell-library-toolbar-source-maintenance-review.md)
- [012-cell-library-sort-and-filter-review.md](reviews/012-cell-library-sort-and-filter-review.md)
- [013-014-build-performance-review.md](reviews/013-014-build-performance-review.md)
- [015-golden-analysis-regression-corpus-review.md](reviews/015-golden-analysis-regression-corpus-review.md)
- [017-secure-tauri-updater-foundation-review.md](reviews/017-secure-tauri-updater-foundation-review.md)
- [018-in-app-update-experience-review.md](reviews/018-in-app-update-experience-review.md)
- [019-automated-github-release-publishing-review.md](reviews/019-automated-github-release-publishing-review.md)
- [017-019-updater-cumulative-review.md](reviews/017-019-updater-cumulative-review.md)
- [020-windows-update-notification-and-manual-modal-review.md](reviews/020-windows-update-notification-and-manual-modal-review.md)
- [034.1-scientific-stitching-and-boundaries-review.md](reviews/034.1-scientific-stitching-and-boundaries-review.md)
- [034.2-continuation-inspection-and-acknowledgements-review.md](reviews/034.2-continuation-inspection-and-acknowledgements-review.md)
- [034.3-atomic-multi-source-lifecycle-review.md](reviews/034.3-atomic-multi-source-lifecycle-review.md)
- [035.8-adaptive-inspection-progress-and-dark-theme-review.md](reviews/035.8-adaptive-inspection-progress-and-dark-theme-review.md)
- [035.8-duplicate-cell-names-and-failed-import-review.md](reviews/035.8-duplicate-cell-names-and-failed-import-review.md)
- [035.8-background-import-progress-and-visibility-review.md](reviews/035.8-background-import-progress-and-visibility-review.md)
- [035.8-metadata-storage-and-early-visibility-review.md](reviews/035.8-metadata-storage-and-early-visibility-review.md)
- [040.1-canonical-cycling-data-contract-and-validation-review.md](reviews/040.1-canonical-cycling-data-contract-and-validation-review.md)
- [040.2-source-format-adapter-dispatch-review.md](reviews/040.2-source-format-adapter-dispatch-review.md)
- [040.3-per-source-parser-cache-stitching-and-provenance-review.md](reviews/040.3-per-source-parser-cache-stitching-and-provenance-review.md)
- [040.4-canonical-multi-voltage-path-review.md](reviews/040.4-canonical-multi-voltage-path-review.md)
- [040.5-existing-format-regression-and-architecture-closure-review.md](reviews/040.5-existing-format-regression-and-architecture-closure-review.md)
- [042-parser-identity-upgrade-preparation-review.md](reviews/042-parser-identity-upgrade-preparation-review.md)
- [135.3-tide-whats-new-review.md](reviews/135.3-tide-whats-new-review.md)
- [135.2-desktop-and-adaptive-rendering-review.md](reviews/135.2-desktop-and-adaptive-rendering-review.md)
- [135.1-presentation-pngs-and-legends-review.md](reviews/135.1-presentation-pngs-and-legends-review.md)

## Index

- [001-folders-replicates-and-recognition-ux.md](001-folders-replicates-and-recognition-ux.md)
  — folder/replicate placement refinements (project view + cell database), a read-only
  protocol-structure viewer for C-rate/Chargeability auto-identification (item 2), and a
  realistic recognition progress bar replacing the spinner (item 9).
  **Implemented; reviewed — follow-ups R1–R3 done.**
- [002-place-in-folders-picker-redesign.md](002-place-in-folders-picker-redesign.md) —
  redesign of the "Place in folders" dialog: collapsible folder tree with search, read-only
  impact pane, and a strictly **additive** model (removal stays in the Projects view).
  Frontend-only. **Implemented; reviewed — follow-ups R1–R4 done.**
- [003-per-cycle-capacity-step-reset-fix.md](003-per-cycle-capacity-step-reset-fix.md)
  — scientific-correctness fix: `per_cycle` took a per-cycle **maximum** of Neware capacity and
  energy counters that **reset at every step**, so a CC+CV charge lost its CV portion and
  coulombic efficiency read above 100 %. Now summed per step. Backend + `CALC_VERSION` bump.
  **Implemented and verified against real data.**
- [004-app-shell-quick-settings.md](004-app-shell-quick-settings.md) — desktop-feel app shell:
  suppress the browser context menu except in text fields, and add a quick-settings menu to the
  top-right strip (reload interface, restart CellXplorer, theme, pause automatic updates).
  Includes dark mode, scoped to the chrome — **plots stay light**.
  **Implemented; reviewed — follow-ups R1–R4 done (R1 still needs a packaged Restart click).**
- [005-warmup-queue-deadlock-fix.md](005-warmup-queue-deadlock-fix.md) — a failed thumbnail or
  artifact lookup left a warmup task with no terminal state, latching `busy` and stalling the
  background queue for the whole session (missing thumbnails, uncached analyses). Completion
  logic extracted to one tested pure resolver, plus a per-task watchdog. Frontend-only.
  **Implemented.**
- [006-destructive-impact-warnings-and-draft-plots.md](006-destructive-impact-warnings-and-draft-plots.md)
  — (A) warn which analyses and saved plots an explode/cell-removal will affect, including ones
  left with no samples, via a new read-only `/api/analyses/usage` endpoint; (B) make an unsaved
  plot visible as an amber draft card that can survive leaving the analysis. **Implemented.**
- [007-application-version-consistency-check.md](007-application-version-consistency-check.md)
  — read-only `python scripts/check_versions.py` command that verifies every maintained version
  declaration matches (backend, npm manifests and lockfiles, Tauri config, Rust crate and lock).
  Developer tooling only. **Implemented.**
- [008-canonical-local-preflight-command.md](008-canonical-local-preflight-command.md)
  — `python scripts/preflight.py` runs version consistency, backend tests, frontend policy tests,
  and the frontend production build in order with isolated `CELLXPLORER_DATA`. Developer tooling
  only. **Implemented.**
- [009-automatic-clean-environment-preflight.md`](009-automatic-clean-environment-preflight.md)
  — automatically runs the canonical CellXplorer preflight on a clean Windows environment
  whenever `main` changes, when a version tag is pushed, or when manually requested.
  **Implemented.**
- [010-cell-library-columns-and-status.md](010-cell-library-columns-and-status.md)
  — replace low-value Tests/Files columns with replicate membership and cached maximum specific
  discharge capacity, plus an explanation of the existing status badges.
  **Implemented.**
- [011-cell-library-toolbar-source-maintenance.md](011-cell-library-toolbar-source-maintenance.md)
  — right-align Cell Database actions and combine source checking/updating into a split action while
  preserving selected-cell scope and one-cell add-to-replicate behavior.
  **Implemented.**
- [012-cell-library-sort-and-filter.md](012-cell-library-sort-and-filter.md)
  — add Excel-style header menus with typed filters and one-column sorting to the Cell Database,
  applied before pagination with tested selection safety.
  **Implemented.**
- [013-faster-preflight.md](013-faster-preflight.md)
  — second round of preflight speedups from measured timings: split the serial `tsc && vite`
  stage into two parallel stages, parallelise the one backend test that is 47 % of the suite,
  and skip the frontend build when no frontend input changed. Also carries the normative
  **when-to-run-`vite build`** rule (§2.4). Tooling only.
  **Implemented.**
- [014-plotly-runtime-consistency-and-tsc-incremental.md](014-plotly-runtime-consistency-and-tsc-incremental.md)
  — (A) fail preflight when the bundled Plotly and the Plotly embedded in portable HTML reports
  drift apart, a silent correctness hazard today; (B) enable incremental type-checking, measured
  at ~15 s → ~6 s warm. Tooling/config only.
  **Implemented.**
- [015-golden-analysis-regression-corpus.md](015-golden-analysis-regression-corpus.md)
  — committed full Neware source binaries and golden backend analysis projections for cycles,
  time/capacity, steps, DCIR, chargeability, and rate capability.
  **Implemented** — Round 4 engineering fixes complete; scientific checkpoints approved and
  explicit privacy approval remains pending.
- [016-reindex-remaining-cycles-has-no-effect.md](016-reindex-remaining-cycles-has-no-effect.md)
  — the Cycles-tab "Reindex remaining cycles" toggle does nothing: `viewSignature` omits the
  flag so the trace memo never recomputes, and `zoomSignature`/`uirevision` would re-apply the
  stale x range. Frontend-only. **Implemented** (0.14.3).
- [017-secure-tauri-updater-foundation.md](017-secure-tauri-updater-foundation.md)
  — secure Tauri updater substrate: signed manifest, NSIS updater artifacts, Rust pending-update
  state, and narrow check/download/install commands. Desktop-only; no in-app UI yet.
  Review: [017-secure-tauri-updater-foundation-review.md](reviews/017-secure-tauri-updater-foundation-review.md)
  (**Implemented**; review follow-ups addressed). Branch `feature/updater-017-019`.
- [018-in-app-update-experience.md](018-in-app-update-experience.md)
  — power-menu update indicator, modal, download progress, and installer launch via Spec 017
  commands. Review: [018-in-app-update-experience-review.md](reviews/018-in-app-update-experience-review.md)
  (**Implemented**; review follow-ups addressed). Branch `feature/updater-017-019`.
- [019-automated-github-release-publishing.md`](019-automated-github-release-publishing.md)
  — tag-triggered GitHub release workflow, signed `latest.json`, and combined minor version bump to
  0.15.0. Review: [019-automated-github-release-publishing-review.md](reviews/019-automated-github-release-publishing-review.md)
  (**Implemented**; review follow-ups addressed — do not push `v0.15.0` until repo is public and
  017/018 re-review is clean). Branch `feature/updater-017-019`.
- [020-windows-update-notification-and-manual-modal.md](020-windows-update-notification-and-manual-modal.md)
  — native Windows notification for automatic update discovery; manual Check for updates opens the
  existing update modal directly with no Mantine discovery toaster. **Implemented** (0.16.0); review
  follow-ups in progress — not merge-ready until installed Windows body-click matrix is recorded.
  Review: [020-windows-update-notification-and-manual-modal-review.md](reviews/020-windows-update-notification-and-manual-modal-review.md).
  Branch `feature/windows-update-notification`.
- [021-stable-beta-app-identities.md](021-stable-beta-app-identities.md)
  — side-by-side Stable and Beta Windows application identities from one source tree: separate
  product/identifier/installer, Beta blue theme and badge, channel-aware build commands, and
  fail-closed Beta updater until Spec 023 (removed in Spec 023). Data isolation and Beta feed are Specs 022–023.
  Review: [021-stable-beta-app-identities-review.md](reviews/021-stable-beta-app-identities-review.md).
  Branch `feature/stable-beta-app-identities`.
- [022-beta-data-isolation.md](022-beta-data-isolation.md)
  — separate Beta data root (`.cellxplorer-beta`), one-time Stable library copy via SQLite
  backup, blocking first-run modal, and token-scoped apply/restart. Part of the Spec 021–023
  release train on branch `feature/stable-beta-app-identities`. Depends on Spec 021 identities.
  Review: [022-beta-data-isolation-review.md](reviews/022-beta-data-isolation-review.md).
- [023-stable-beta-release-channels.md](023-stable-beta-release-channels.md)
  — separate Stable/Beta updater feeds on `release-channels`, true Beta GitHub prereleases,
  Stable-owned Beta installation UX, and channel-aware release automation. Part of the Spec
  021–023 release train on branch `feature/stable-beta-app-identities`. Depends on Specs 021–022.
  Review: [023-stable-beta-release-channels-review.md](reviews/023-stable-beta-release-channels-review.md).
- [024-same-folder-drop-deletes-items.md](024-same-folder-drop-deletes-items.md)
  — data-loss fix: dropping a cell or replicate group into the folder it already lived in
  deleted it. `move_folder_cells` added to the target then deleted from the source, and
  `add_cell_refs` skips ids already present, so a same-folder move removed the only membership
  row. Backend early return + a per-item client guard that also covers Move to / Copy to.
  **Implemented.** Branch `feature/same-folder-drop-fix`.
- [025-project-folder-sections.md](025-project-folder-sections.md)
  — optional collapsible Analyses / Samples sections inside each project folder, with a global
  samples-first / analyses-first order, counts in the headers, and empty sections omitted. The
  render and `visibleTreeItems` share one ordering function so shift-click ranges cannot drift
  from what is on screen. Frontend-only. **Implemented.** Branch `feature/projects-folder-sections`.
- [026-project-explorer-metric-columns.md](026-project-explorer-metric-columns.md)
  — cycle-count and peak-specific-discharge-capacity columns for cells and replicate groups
  (mean of members), plus a saved-plot count using the exact shared Analysis Database hover
  preview and its cached 4:3 assets. Folder rows deliberately have no scientific rollup.
  Aggregates, effective active masses, and compact saved-plot indexes are bulk-loaded so
  `/api/tree` does not become N+1. **Implemented.**
  Branch `feature/projects-explorer-metrics`.
- [027-source-monitor-schedule-units-and-preview.md](027-source-monitor-schedule-units-and-preview.md)
  — weekly fixed-time schedules (months deliberately excluded), seconds/minutes/hours retry
  delays with a 10 s floor, save-time validation that the retry span cannot outlast the check
  frequency, and a "Next checks" preview computed server-side. Legacy config keys are upgraded
  on read. **Implemented.** Branch `feature/source-monitor-schedule-units`.
- [028-per-cycle-cv-and-status-performance.md](028-per-cycle-cv-and-status-performance.md)
  — `per_cycle` was half of import compute and 77 % of it was one function building a pandas
  sub-frame per (cycle, step) group; status predicates also ran `str.contains` over every row
  when a file carries four distinct status values. Now a numpy walk plus a `status_matches`
  helper shared with `analysis_engine`. Measured 2.61× on `per_cycle` across a real library,
  output bit-identical (the golden corpus diff is 8 paths, all `calc_version`).
  `CALC_VERSION` 1.6.0. Also records why the parse side is **not** worth optimising.
  **Implemented.** Branch `feature/calc-status-and-cv-vectorization`.
- [029-ci-python-314-and-packaged-backend-smoke-test.md](029-ci-python-314-and-packaged-backend-smoke-test.md)
  — CI built the sidecar on Python 3.12 while `requirements.txt` was pinned from 3.14, and
  `release.yml` checked only that the sidecar *file* existed. Now both workflows use 3.14
  (which also brings zlib-ng: 1.54x on `.ndax` inflate, ~4% of import compute, no new
  dependency), and `scripts/smoke_packaged_backend.py` starts the real frozen binary and
  asserts the API before anything is published. **Implemented** — the 3.14 bump still needs a
  real `windows-latest` CI run to prove wheel availability and PyInstaller support.
  Branch `feature/ci-python-314-and-sidecar-smoke`.
- [030-adaptive-beta-scientific-preparation.md](030-adaptive-beta-scientific-preparation.md)
  — copied-library preparation uses a conservative normal-priority process pool while its
  blocking first-run modal is open, then stops new parallel submissions and returns to serial
  below-normal work after **Continue in background**. Ordinary startup repair and manual
  preparation remain low-impact. **Implemented.**
  Branch `feature/adaptive-beta-scientific-preparation`.
- [031-library-project-selection-and-update-notes.md](031-library-project-selection-and-update-notes.md)
  — create Projects analyses from selected samples, constrain range selection to meaningful
  folder-local scopes, add Shift+Arrow extension, fix Cell Database row selection and dark-mode
  contrast, offer reviewed replicate placement, remove the destructive-confirmation modal flash,
  and render updater headings/bold text. **Implemented.**
  Branch `feature/adaptive-beta-scientific-preparation` (shared because requested before Spec 030
  was committed).
- [034-multi-source-cell-continuations.md](034-multi-source-cell-continuations.md)
  — parent plan for treating interrupted/restarted Neware files as one virtual Cell while
  preserving ordered originals, global/local cycle provenance, a tracked live tail, analysis
  safety, and portable round-trip. Implement only through these sequential children:
  - [034.1-scientific-stitching-and-boundaries.md](034.1-scientific-stitching-and-boundaries.md)
    — one dense observed-cycle mapping for per-cycle and raw data, with explicit source boundaries.
  - [034.2-continuation-compatibility-and-ordering.md`](034.2-continuation-compatibility-and-ordering.md)
    — read-only compatibility findings, chronological suggestion, and acknowledgement policy.
  - [034.3-atomic-multi-source-lifecycle-apis.md](034.3-atomic-multi-source-lifecycle-apis.md)
    — validated atomic import, attach, reorder, detach, invalidation, and activity contracts.
  - [034.4-initial-multi-source-import.md`](034.4-initial-multi-source-import.md)
    — Inbox workflow for importing separate Cells or one ordered continued Cell.
  - [034.5-existing-cell-continuation-management.md`](034.5-existing-cell-continuation-management.md)
    — existing-Cell add/reorder/detach management and tracked-tail presentation.
  - [034.6-tracked-tail-source-monitoring.md`](034.6-tracked-tail-source-monitoring.md)
    — scheduled checks for only the final source, with explicit all-source integrity operations.
  - [034.7-cycles-time-capacity-and-exports.md`](034.7-cycles-time-capacity-and-exports.md)
    — complete Cycles and Time / capacity plotting, boundaries, thumbnails, and data exports.
  - [034.8-protocol-derived-analysis-safety.md`](034.8-protocol-derived-analysis-safety.md)
    — fail-closed Steps/DCIR/Chargeability/C-rate behavior until semantic mappings exist.
  - [034.9-portable-roundtrip-and-regression.md`](034.9-portable-roundtrip-and-regression.md)
    — exact portable hierarchy, synthetic regression corpus, documentation, and final matrix.
  **Parent 038 complete/review-clean; 038.1–038.8 implemented and review-clean.**
- [038-analyses-feature-modularization.md](038-analyses-feature-modularization.md)
  — parent plan for moving the complete frontend analyses domain behind one feature boundary while
  preserving routes, UI, scientific results, API/query/cache contracts, saved artifacts, and
  portable reports. Implement only through these sequential children on
  `feature/analyses-feature-modularization`:
  - [038.1-shared-plotting-and-visibility-foundation.md](038.1-shared-plotting-and-visibility-foundation.md)
    — shared plotting presentation/export/runtime modules and one context-aware visibility policy.
  - [038.2-analysis-database-and-workspace-organization.md](038.2-analysis-database-and-workspace-organization.md)
    — Analysis Database and workspace ownership, with a thin index route.
  - [038.3-existing-editor-module-organization.md](038.3-existing-editor-module-organization.md)
    — relocation of existing families, protocol, recognition, diagnostic, and editor policies.
  - [038.4-cycles-family-extraction.md](038.4-cycles-family-extraction.md)
    — complete Cycles settings/query/result-to-figure/card extraction.
  - [038.5-time-capacity-family-extraction.md](038.5-time-capacity-family-extraction.md)
    — complete Time/Capacity settings/query/result-to-figure/card extraction.
  - [038.6-saved-plot-artifacts-extraction.md](038.6-saved-plot-artifacts-extraction.md)
    — saved previews, artifacts, draft card, and background warmup ownership.
  - [038.7-portable-report-flow-extraction.md](038.7-portable-report-flow-extraction.md)
    — portable estimate, source preflight/update, snapshots, export, and share orchestration.
  - [038.8-analysis-editor-integration.md](038.8-analysis-editor-integration.md)
    — final editor extraction, thin route, compatibility removal, documentation, and integration
    verification.
  **Parent 038 complete/review-clean; 038.1–038.8 implemented and review-clean.**
- [039-neware-excel-export-support.md](039-neware-excel-export-support.md)
  — parent plan for importing structured Neware Excel `.xlsx` exports into the existing canonical
  raw/protocol/cache/source model. Implement only through these sequential children on
  `feature/neware-excel-support`:
  - [039.1-neware-excel-timeseries-parser.md](039.1-neware-excel-timeseries-parser.md)
    — point-level record mapping, executed-step reconstruction, status normalization, energy
    reconstruction, and step-summary validation.
  - [039.2-neware-excel-metadata-protocol-and-cache.md](039.2-neware-excel-metadata-protocol-and-cache.md)
    — metadata/test-plan reconstruction, parser dispatch/versioning, cache integration, and
    cycle-summary validation.
  - [039.3-neware-excel-import-and-source-lifecycle.md`](039.3-neware-excel-import-and-source-lifecycle.md)
    — bounded import inspection, selection/scanning, Cell/source registration, source updates,
    frontend format exposure, and packaged runtime.
  - [039.4-neware-excel-analysis-regression-and-closure.md](039.4-neware-excel-analysis-regression-and-closure.md)
    — end-to-end analysis regression, format-neutral scientific verification, portable/source
    audit, real-workbook acceptance, release documentation, and final cumulative review.
  **Parent 039 complete/review-clean; 039.1–039.4 implemented and review-clean, with final cumulative review complete.**
- [040-canonical-cycler-data-architecture.md](040-canonical-cycler-data-architecture.md)
  — parent plan for making the current Neware-like raw representation an explicit CellXplorer
  canonical cycling contract, adding format-neutral adapters, source-specific parser/cache
  provenance and an optional multi-voltage path. Implement only through five sequential children
  on `feature/spec-040-canonical-cycler-data-architecture`:
  - [040.1-canonical-cycling-data-contract-and-validation.md](040.1-canonical-cycling-data-contract-and-validation.md)
    — canonical raw field/capability contract and validation.
  - [040.2-source-format-adapter-dispatch.md](040.2-source-format-adapter-dispatch.md)
    — source-format dispatch and explicit adapter identities.
  - [040.3-per-source-parser-cache-stitching-and-provenance.md](040.3-per-source-parser-cache-stitching-and-provenance.md)
    — per-source parser identities through caches, stitching and analysis provenance.
  - [040.4-canonical-multi-voltage-path.md](040.4-canonical-multi-voltage-path.md)
    — optional working/counter potentials through raw/cache/stitch and Time/Capacity.
  - [040.5-existing-format-regression-and-architecture-closure.md](040.5-existing-format-regression-and-architecture-closure.md)
    — existing-format regression, legacy provenance, performance/docs and final cumulative review.
  **Parent 040 complete/review-clean; 040.1–040.5 implemented and review-clean, with the fresh cumulative parent review complete. The user's manual browser pass is the one outstanding item.**
- [042-parser-identity-upgrade-preparation.md](042-parser-identity-upgrade-preparation.md)
  — a per-source parser-identity change (as Spec 040.3 introduced, and any future one will
  reintroduce) left every previously registered source's own `SourceFile.parser_version` behind its
  format's current identity, silently blanking Cell Database previews with no automatic recovery.
  The startup backfill now brings an identity-mismatched, reachable source's own registration
  forward, distinguishing that from a deliberately cleaned cache purely relationally (`parser_version`
  equality, never cache-file presence) and never touching the `analysis_engine` pinned-cache reparse
  gate. **Implemented.** Branch `feature/spec-042-parser-identity-upgrade-preparation`.
- [047-continued-cell-import-workspace.md](047-continued-cell-import-workspace.md)
  — parent plan for replacing the current One continued cell Step-3 editor with a compact
  source-chain / combined-preview / Cell-draft workspace while preserving scientific continuation
  semantics and import performance. Implement sequentially on `feature/continued-cell-import-workspace`:
  - [047.1-continued-cell-workspace-and-source-chain.md](047.1-continued-cell-workspace-and-source-chain.md)
    — compact draggable source rows, stable source identity colors, three-pane layout, and footer-owned
    submission.
  - [047.2-source-colored-combined-continuation-preview.md](047.2-source-colored-combined-continuation-preview.md)
    — bounded backend-stitched global-cycle preview with one colored segment per physical source and
    no plot legend.
  - [047.3-continuity-review-and-context-closure.md](047.3-continuity-review-and-context-closure.md)
    — secondary continuity review, regression/integration closure, durable performance docs, and
    project-context reconciliation.
  **Plan.**

## Assets

Mockups and reference images live in `assets/`, named after the spec that owns them
(`assets/002-place-in-folders.png`). Reference them from the spec with a relative Markdown
image link, and state explicitly whether the image or the written rules win where they
disagree.
