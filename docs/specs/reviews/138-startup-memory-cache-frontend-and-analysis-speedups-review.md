# Spec 138 review — startup memory, maintenance short-circuit, bootstrap status, boot split and compute

Spec: [138](../138-startup-memory-cache-frontend-and-analysis-speedups.md)

## Review 1 (2026-12-15)

An independent read-only review (Opus 5.5, extra-high effort) covered `main...feature/perf-batch-138`
at `b9df9df9`. It found no high-severity issue, one medium and six lows. Following the review
triage rule, the medium (in scope: amendment A4) is fixed. The lows are listed for the owner and
left unfixed, except where they showed that this branch's documentation overstated something;
that wording was corrected, and except for one low that turned out to block preflight (item 3).

The reviewer checked these areas and found them correct:

- **D1.** The BLAS variables are set before NumPy imports, `OMP_NUM_THREADS` is never set, and children inherit the environment.
- **D2.** Under budget, enforcement makes no queries or stats. Over budget, the eviction order and every protection match `main`: pending folders, retained hashes, offline or empty-path sources and online-only placeholders. Batching and duplicate hashes behave as before.
- **D3.**
  - The deferral is fail-closed.
  - Inspection errors map to the same outcomes as before.
  - The cache key is complete, and the cached result is immutable.
  - No frontend path reads source fields from a deferred response.
- **D4.**
  - The AI render watcher serves from every route and fails a request when its chunk does not load.
  - Hook order is preserved.
  - The build check parses the page correctly and fails on missing chunks.
  - Plotly is unchanged.
- **D5.** The column-wise energy pass matches the row loop for every dtype and write case the reviewer tried. The one-source stitch is an identity. The selection prefetch only warms the session, and `resolved=` shares no mutable state.
- **A1.** The repository contains no private paths or names.

### F1 (medium, fixed): the update and Beta-install dialogs lost their opening transition

**Cause.** `main` kept `AppUpdateModal` and `BetaInstallModal` mounted while closed. With D4 they
mount only on first open, in the same render that opens them. Mantine 7.17's transition starts in
its `entered` state when it mounts already open, so no fade plays. Its focus return records the
trigger only when `opened` changes, so that capture was skipped too. The first update or Beta
prompt of a session therefore appeared without the fade.

**Fix.** `openAfterMount` (`frontend/src/preloadableLazy.tsx`) wraps these two dialogs in
`closedDialogs.ts`. On mount it commits the dialog closed once, then opens it in a passive effect,
so Mantine sees `opened` change as it did on `main`. The other closed dialogs (palette,
diagnostics, Activity) were already mounted only when open on `main` and are unchanged.

**Verification.**
- A new test in `frontend/tests/preloadableLazy.test.ts` checks that the first render is closed and the next is open.
- In the in-app browser (Vite dev server against a disposable backend, 1440 × 900), the first open sampled opacity 0 at insertion, 0.41 at 60 ms and 1 at 400 ms, with translateY −30 → 0 px.
- Focus after closing was the same on the first open and on a later one, when the dialog was already mounted.
- The dialog was checked in light and dark mode.

### Lows for the owner (items 1, 2, 4 and 5 fixed later, see the follow-up)

1. **A dialog chunk that fails to load during an open can blank the window.** `React.lazy` keeps a
   rejected load, and the palette and Diagnostics render outside any error boundary. A failure
   during the idle preload is retried; a failure while opening is not. Packaged assets are local, so
   this is unlikely outside the dev server.
   Possible fix: an error boundary in `PreloadableComponent` that renders nothing, plus a fresh
   `lazy()` after a rejection.
2. **A Ctrl+K in the first few seconds waits for its chunk.** Closed dialogs are preloaded about
   2 s after the database is ready, then at idle. `main` imported the palette statically.
   Possible fix: preload the small dialog chunks on the first idle callback, keeping the delay for
   the editor and Plotly. The knowledge base and CHANGELOG wording now state this window instead
   of claiming an instant first open.
3. **`test_network_sources_are_checked_through_the_shared_stat_pool` left state behind (fixed).**
   It left five entries in `source_location._recent_stats`. Every later module in the same worker
   then reported that as a leak, and preflight refused to certify the run ("Preflight evidence
   could not be verified") although every test passed. Because it blocked a clean preflight, it was
   fixed instead of deferred: the test now ends with `forget_recent_stats`.
4. **An older test's patch no longer does anything for the budget path.**
   `tests/test_cache_maintenance.py` (around line 354) patches `_source_labels`, which
   `enforce_scientific_limit` no longer calls. The `MagicMock` session only makes the new queries
   return empty by accident. Possible fix: also patch `_source_rows` and `retained_hashes`, or use
   the real session that `_budget_library` provides.
5. **Documentation.** The knowledge base named `tests/test_startup_import_is_light.py` as proof that
   `pyarrow.cpu_count()` is unchanged in a worker child. That proof comes from
   `scripts/benchmark_spec138.py d1`, and the wording is corrected. Still open: a JSDoc in
   `betaBootstrapPolicy.ts` now sits above `bootstrapStatusPath` instead of
   `canAutoUseOnlyInstalledEdition`.
6. **The inspection cache could in theory serve a stale result (unconfirmed).** The cache is keyed
   by size, modification time and inode of the database and its `-wal`, `-shm` and `-journal`
   files. A same-size WAL rewrite, combined with a lazily updated modification time, could
   theoretically reuse a stale inspection. The staged copy is still integrity-checked, so the worst
   case is stale manifest metadata.

Also noted by the reviewer: `tests.test_cache_maintenance` ran at 2.8 s against its 2 s module
budget. The new tests add about 150 ms of that.

## Follow-up (2026-12-29)

Fixed at the owner's request on `feature/138-review-lows`, together with the
[children review's lows](138.1-138.5-children-review.md#follow-up-2026-12-29):

- **Item 1.** `preloadable` never lets `React.lazy` reject. A chunk that fails while its dialog opens closes the
  dialog and shows a short message; the next open loads it again.
- **Item 2.** The closed dialogs are preloaded at the first idle moment after the database is ready. Only the analysis
  editor keeps the 2 s delay.
- **Item 4.** The cleanup test patches `_source_rows` and `retained_hashes`, which the budget path reads, and asserts
  the call.
- **Item 5.** The JSDoc sits above `canAutoUseOnlyInstalledEdition` again.
- **Item 6** stays open: it is unconfirmed, and the staged copy is still integrity-checked.
