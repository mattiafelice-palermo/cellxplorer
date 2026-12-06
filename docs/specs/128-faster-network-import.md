# 128 — Faster imports from network locations

**Status:** Implemented, awaiting owner review (not merged to `main`).
**Branch:** `feature/faster-network-import`, from `main` at the commit that adds this spec.
**Depends on:** 035.7 (bounded import inspection), 040.3 (per-source parser identity), 050.2 (raw
cache layout), 098 (header I/O), 127 (network header indexing). Read
`docs/agent-knowledge/state-and-performance.md` and `docs/database-migrations.md` before starting.

## Problem

On 2026-12-06 the owner profiled a real import of 283 files (182 MB, mostly `.ndax`) from an SMB
share. It took about 7 min 50 s end to end:

| Phase | Measured | Where the time went |
|---|---|---|
| Inspection (Phase 2 → 3) | 35–41 s | 8 network threads; every non-MPR header read again after hashing |
| Registration, Stage A validation | ~142 s | serial `resolve` + 3 `stat()` per file over SMB, ~500 ms/file |
| Registration, final fingerprint pass | ~148–153 s | serial full re-hash at ~1.2 MB/s, **after** `db.flush()` |
| Cache build | ~138 s | each file read twice over SMB (hash, then seek-heavy ZIP parse); 7 + 1 `stat()` per file |
| `GET /api/cells` | 159–328 ms, ~128 MB read per call | 73 % freelist, 2 MB page cache, `header_meta` overflow pages |

The actual database writes took ~5 s, and local parsing ~73 CPU-s across 4 workers (~18 s of wall
clock). About 85–90 % of the wall clock was serial or seek-heavy SMB waiting. Reading a `.ndax`
directly over SMB took 500–900 ms per file; a sequential copy followed by a local parse took
120–360 ms (2.0–4.2× faster).

The owner's measurements were not reproduced for this spec. Every cause below was confirmed by
reading the code on `main` at `f8a827a0`.

| # | Cause (confirmed in code) |
|---|---|
| C1 | `_create_imported_cells_impl_raw` (`routers/files.py`) runs Stage A one source at a time: `resolve_import_source_path`, then `_prepare_import_source_file`. Stage A is already database-free (`existing_sources_by_hash={}`; existing rows are loaded in one batch afterwards). |
| C2 | `_prepare_import_source_file` calls `source_path.stat()` (missing → 404), `_established_source_fingerprint` calls `stat()` again (→ 409), and `parsing.assert_source_fingerprint(..., verify_hash=False)` calls it a third time. On a header-cache hit no source bytes are read between them. |
| C3 | `_validate_prepared_source_fingerprints` re-hashes every source serially, and it is called after the relational `db.flush()` calls and just before `db.commit()`. SQLite holds the write lock for the whole hash pass. `db.py` sets `busy_timeout=5000`, so any other writer waiting for more than 5 s fails. |
| C4 | `cache._verified_cache_identity` hashes the source (`_resolve_source_fingerprint`), and then `parsing.parse_timeseries` reads it again over SMB with random ZIP seeks. `cache.build` has about 7 stat guards per file, and `apply_import_cache_results` adds another on the request thread. |
| C5 | `import_inspection.py` line 319 reuses `_cached_header` only when `is_mpr`. The guard was meant to require `measurement_times` for MPR (commits `8628751e`, `de7b3ee9`), but it also stops `.ndax`/`.xlsx` from using a header that `remember_header_metadata` already cached under `(hash, size, mtime_ns, read_mode)`. |
| C6 | `inspect_files` caps network threads at `min(8, total)`. |
| C7 | `db.py` sets no `cache_size` (SQLite default 2 MiB) and no `temp_store`. The owner's Alpha database has `page_count=45,151`, `freelist_count=32,929` and `auto_vacuum=0`. |
| C8 | `list_cells` (`routers/library.py`) runs `_cell_file_summaries` and `_cell_source_scientific_values`, two separate joins over `source_files`. `SourceFile.header_meta` (inline JSON, ~21.75 MB in total on the owner's database) sits before `parse_status`, `cycle_count` and the capacity totals in the row. Reading those columns walks the `header_meta` overflow pages of every source. |

## Safety invariants (locked)

The following are intentional, and some are enforced by tests. They must hold after this spec.

1. **Before commit, every source gets a full cryptographic check.** No `SourceFile(hash=H)` row may
   be committed unless the file's bytes were re-hashed to `H` during that same registration.
   Enforced by `test_final_import_fingerprint_pass_rejects_source_mutation` (409
   `source_identity_unstable`). Lab cyclers append to or overwrite files on the NAS while the user
   reviews Phase 3.
   **Relaxed by the owner for Spec 128.2 P4 (2026-12-06):** a network source with a live inspection
   copy, unchanged in size and mtime and modified at least 5 minutes before it was inspected, gets a
   stat instead of the re-hash. When it needs a cache build, the build parses that copy and hashes it
   in full first; the published cache always matches the registered hash. Any change, a missing or
   expired copy, a copy over the registration budget, or a recent mtime takes the full re-hash. A rewrite that keeps both the size and the
   nanosecond mtime between inspection and registration is the accepted residue. The mutation test
   above still passes unchanged (a local source), and
   `test_a_change_after_stage_a_is_rejected_with_source_identity_unstable` covers the relaxed path.
2. **`cache.build` hashes exactly once and uses stat-only guards after that:**
   `test_cache_build_hashes_once_then_uses_stat_only_guards`.
3. **A source that changes during parsing is rejected before anything is published:**
   `test_moving_source_is_rejected_before_new_cache_is_published`.
4. **A source that changes after the atomic write removes the new outputs:**
   `test_source_change_after_atomic_write_removes_new_outputs`.
5. `resolve_import_source_path` keeps resolving links and reparse points, so a second path cannot
   bypass duplicate detection.
6. Stage A keeps its pre/post stat check around a real header read.

These tests stay unchanged. If one has to change, stop and explain why in the review document
rather than editing it.

## Owner decisions (2026-12-06)

1. Implement all four areas: registration, cache build, inspection and the library database.
   Keep every invariant above and full output parity. Use one spec on one branch, with one focused
   commit per part.
2. Before changing any code, take a **baseline profile with synthetic data** (P0).

Decisions made in this spec (the owner may override them in review):

3. **Network-only behaviour.** Staging copies (P2) and the larger thread counts apply only to
   sources classified as network paths. Local imports keep today's code path unless a part says
   otherwise. Consolidate `files._is_likely_network_path` and `mcp_file_inspect.is_network_path`
   into one service helper that recognises UNC paths and mapped network drives. Give it a test seam
   that lets a test classify a local temporary folder as network.
4. **The final hash moves out of the write transaction (P1).** The full re-hash (invariant 1) runs
   after Stage A and the batched existing-row lookup, before the first relational write. A parallel
   **stat guard** on every source then runs immediately before `db.commit()`. The time not covered
   by a full digest is the relational write itself, about 5 s for 283 files. Today that window is
   only the gap between the hash pass and `commit`. Registration and cache build already rely on
   stat-only guards between their hash points (see `_established_source_fingerprint`). The
   alternative was to keep the hash after `flush` and only parallelise it, which holds the write
   lock for about 15 s, longer than `busy_timeout`. That was rejected.
5. **One bounded pool per import job.** Do not nest thread pools. Network work uses at most 16
   threads, raised to 24 only if P0/P5 measurements show a gain without errors. Batches of fewer
   than 4 sources stay serial.

## Design

### P0 — Baseline profile with synthetic data (first commit, no behaviour change)

Add `scripts/profile_network_import.py`. It runs only with a disposable `CELLXPLORER_DATA` and must
never open `%USERPROFILE%\.cellxplorer*`.

- **Corpus.** Generate N sources (default 300; the argument also accepts 50) from the committed
  golden fixtures. Every file must parse and have its own hash; for `.ndax`, for example, change
  the ZIP archive comment. Prove with a parser-parity check that the variation does not change the
  parsed output. Include a few `.xlsx` and `.mpr` files (`tests/biologic_mpr_fixture.py`). Build
  library rows with realistic `header_meta` sizes for the `GET /api/cells` measurement, and create
  freelist bloat by inserting and then deleting rows.
- **I/O accounting** is the primary, deterministic metric. Wrap `os.stat`, `Path.stat`, opens, and
  read/seek calls on the source paths, and record per source and per phase: stat count, open count,
  full-hash count, bytes read, read/seek call count and maximum seek distance.
- **Latency model** (optional flag): add a fixed delay per stat, per open and per seek, plus a
  bandwidth cap, chosen to roughly match the owner's figures (~500 ms per stat triple,
  ~1.2 MB/s serial). Use it to estimate SMB wall time on a local disk.
- **Real share** (optional): `--source-dir \\server\share\...` copies nothing and only reads.
  Running it against the owner's share is for the owner, not for CI.
- **Phases timed:** inspection, Stage A, final fingerprint pass, relational write and commit,
  cache build (per file: hash, parse and write), `apply_import_cache_results`, and
  `GET /api/cells` (cold and warm connection, plus process read bytes through
  `GetProcessIoCounters` or `psutil` if available).
- Write the result as JSON and record a summary table of the baseline in this spec under
  **Measurements**.

### P1 — Registration (C1, C2, C3)

- Split Stage A into a pure filesystem function (resolve, stat, header-cache lookup or fallback
  header read, fingerprint guard) and the session-bound parts. For network batches of 4 or more
  sources, run the filesystem function on the job's bounded pool.
- Errors must match what the serial code reports today. Collect every outcome, then raise the
  error of the **earliest source in request order**, with the same status, code and message.
  `phase_current` progress stays monotonic and counts completed sources.
- Use **one** stat per source on a header-cache hit: FileNotFoundError → 404, other OSError → 409,
  as today. Reuse that result for the established-fingerprint check, and skip the post-read guard
  when no bytes were read. On a cache miss keep the pre/post pair (invariant 6).
- Run `_validate_prepared_source_fingerprints` on the pool, before the first `db.add`/`flush` of
  the registration (decision 4), with the same earliest-in-order error rule. Add a test that
  asserts no SQLite write transaction is open while it runs, for example via
  `db.in_transaction()`, or a second connection that takes `BEGIN IMMEDIATE` within a short
  timeout.
- Add `_stat_guard_prepared_sources` (parallel, size + mtime) immediately before `db.commit()`.
  It raises the same 409 `source_identity_unstable`.
- Apply the same treatment to `_validate_registered_source_fingerprints` (continuation commit) only
  if it is called inside a write transaction on a network path. Otherwise leave it alone.

### P2 — Cache build (C4)

- For network sources in `cache.build`: stat; stream the file **once**, sequentially, into a local
  staging file while computing SHA-256; stat again and compare with the expected hash and
  fingerprint. Then compute `parsing.parser_identity` and `parsing.parse_timeseries` from the
  staging file, and keep the pre-publish and post-write guards against the **original** path.
  Invariants 2–4 then hold in both modes. This is also strictly safer than today: the bytes parsed
  are the bytes hashed.
- The staging file lives under the data root (for example `cache/staging/`, the same volume as the
  caches, never the source folder). It keeps the original filename and suffix, so that suffix
  dispatch and parser identity are unchanged. It is removed in `finally`, and stale entries are
  swept at startup.
- Fall back to the direct path when the file is larger than a cap (default 512 MB) or free space is
  below file size plus 256 MB. Record which path was taken in the profiling output.
- No staging path may leak into the parquet outputs, the raw layout index, `SourceFile` rows, error
  messages shown to users, or activity details. Errors name the original filename as today.
- **Parity test:** for every golden source, staged and direct builds produce identical raw and
  cycle frames, the same parser identity, the same layout-index content (apart from timestamps) and
  the same capacity totals.
- Remove back-to-back `_require_source_fingerprint` calls only where no source I/O happens between
  them (in staged mode, `parser_identity` reads the staging file, not the source). Keep the
  pre-publish and post-write guards.
- `apply_import_cache_results`: drop its extra stat only if the same job's `cache.build` verified
  the same fingerprint after its write. Otherwise move the stat off the request thread or batch it
  on the pool. Explain the choice in the commit message.
- Network tests use the classification seam (decision 3) on local temporary files, and cover:
  a single digest in staged mode; mutation of the original during the copy, during parsing and
  after the write; cleanup on success, error and cancellation; and the fallback rules.

### P3 — Inspection (C5, C6)

- Raise the network thread cap from 8 to 16 (24 only if it measures better; decision 5).
- Line 319: reuse `_cached_header` for every format when hash, size, mtime, read mode **and path**
  match. Keep the `measurement_times is not None` requirement for `.mpr` only. Add a test that a
  second inspection of an unchanged `.ndax` and `.xlsx` performs no header read.
- Optional, as D4 was in Spec 127: for network `.ndax`/`.xlsx` up to a memory cap (for example
  64 MB), read the header from the bytes already streamed for the hash (an in-memory buffer or a
  staging file) instead of opening the file again over SMB. Do this only if `parsing.py` can accept
  it without breaking the parser-module boundary, and only if header metadata stays identical
  across the golden corpus. Otherwise drop it and write down why.

### P4 — Library database (C7, C8)

- `db.py` connect handler: `PRAGMA cache_size=-32768` (32 MiB) and `PRAGMA temp_store=MEMORY`.
  Check the SQLAlchemy pool size and record the worst-case memory. Measure `mmap_size` and adopt
  it only if it helps on Windows.
- Merge `_cell_file_summaries` and `_cell_source_scientific_values` into one query for
  `list_cells`, returning the same values. Keep both helpers' other callers working (line 606).
- Use `EXPLAIN QUERY PLAN` so that `GET /api/cells` never reads `source_files.header_meta`. Try a
  covering index over the columns the list needs, added by a new forward-only migration
  (`v0008_…`) with data-preservation tests. Assert in a test that the plan uses
  `COVERING INDEX`. If SQLite will not choose it for the rowid join, **stop and report** before
  considering a table rebuild or moving `header_meta` to a side table. Either is a larger schema
  change and needs the owner's approval. Check the `cell_metadata` access in the same request and
  index it if the plan shows a scan.
- **Freelist reclamation**, in a new maintenance service, never on a request path:
  - At startup, after migrations and before the API accepts requests, run `VACUUM` when
    `freelist_count / page_count ≥ 25 %` **and** the freelist is at least 32 MB **and** free disk
    space is at least 2 × the database size + 256 MB.
  - In the same pass switch `auto_vacuum` to `INCREMENTAL`. Later, idle maintenance runs bounded
    `PRAGMA incremental_vacuum(N)`.
  - Log the duration and the before/after page counts. Never run while another engine connection is
    open.
  - The migration backup rules from `docs/database-migrations.md` do not apply (this is not a
    schema change). `VACUUM` is atomic, but test that an interrupted run leaves a valid database.
- Tests use isolated databases only. A **read-only copy** of an owner database may be used for one
  measurement in a disposable folder. Delete it afterwards and never write it back.

### P5 — Benchmark and knowledge

- Re-run P0 and add before/after tables under **Measurements**: I/O counts per source and wall time
  per phase, with and without the latency model.
- The owner's real-share targets are guides, not CI gates:

  | Phase | Owner's measurement | Target |
  |---|---|---|
  | Inspection | 35–41 s | 12–18 s |
  | Registration | ~295 s | 15–20 s |
  | Cache build | 138 s | 25–35 s |
  | `GET /api/cells` reads | ~128 MB | ≥ 80 % less |

- CI asserts the I/O budgets: for each network source, registration does ≤ 1 stat in Stage A on a
  cache hit, 1 full hash and 1 commit-guard stat. Cache build in staged mode does 1 sequential read
  and no seeks on the original. A repeated inspection reuses the cached header for every format.
- Update `docs/agent-knowledge/state-and-performance.md` with the durable facts:
  - the hash-before-write ordering and why it exists;
  - staging copies for network sources;
  - the I/O budgets;
  - the SQLite PRAGMAs and freelist maintenance;
  - the covering-index plan rule.

  Update the AGENTS.md tree for new scripts or modules, and the spec index.

## Verification

- Every existing test passes unchanged, notably `tests/test_import_flow.py` and
  `tests/test_calc_and_cache.py`.
- New tests:
  - parallel Stage A errors match the serial order;
  - mutation is caught by the pre-write hash pass and by the commit stat guard;
  - no write transaction is open during the hash pass;
  - staged-build parity, mutation, cleanup and fallback;
  - header-cache reuse for `.ndax`/`.xlsx`;
  - the merged `list_cells` values equal today's on the golden library;
  - the covering-index query plan;
  - the migration preserves data;
  - the freelist maintenance thresholds and the interrupted-vacuum case.
- `python scripts\preflight.py` passes; report the exact result.
- Patch version bump and a `CHANGELOG.md` entry when the spec is complete.

## Measurements

Command: `python scripts\profile_network_import.py --files N [--latency]`. It uses a disposable
`CELLXPLORER_DATA` and refuses a real data root. The corpus has 92 % `.ndax` copies of the golden
fixtures (0.5–1.9 MB), 4 % small Neware `.xlsx` and 4 % synthetic GCPL `.mpr`, every file with its
own hash. The parity check passed: for each base fixture, the varied copy gives an identical parsed
frame (`assert_frame_equal`), header and parser identity. The cache build runs in-process on
threads with the production worker count, so every source read is counted. Production uses
processes, so parse CPU overlaps better there than in these wall times.

The I/O counts are deterministic and the same per source at any N, so `--files 50` is enough. The
SMB model (stat 167 ms, open 30 ms, seek 15 ms, 5 MB/s) reproduces the owner's per-file figures:
Stage A 0.67 s modelled vs 0.50 s measured, final hash 0.58 s vs 0.52 s, cache build 0.56 s vs
0.49 s of wall clock per file. The profiler also reports the serial SMB seconds implied by the
counts (`smb_s`), without sleeping.

### Baseline (P0, `main` at `05d04065`)

I/O per network source, by phase (mean; `.ndax`, 276 of 300 sources):

| Phase | stat | resolve | open | full hash | bytes read | seeks | SMB-model s |
|---|---|---|---|---|---|---|---|
| Inspection | 3 | 0 | 2 | 1 | 1.17 × file | 6 | 0.92 |
| Stage A | 3 | 1 | 0 | 0 | 0 | 0 | 0.67 |
| Final fingerprint pass (inside the write transaction) | 2 | 0 | 1 | 1 | 1.0 × file | 0 | 0.59 |
| Cache build | 10 | 1 | 2 | 1 | 2.05 × file | 6 | 2.46 |
| `apply_import_cache_results` | 1 | 0 | 0 | 0 | 0 | 0 | 0.17 |

`.mpr` sources do 9 stats in inspection and 13 in cache build; `.xlsx` do 11 stats, 4 opens and 15
seeks in cache build. A repeated inspection of an unchanged `.ndax`/`.xlsx` reads the header again.

Wall time per phase:

| Phase | 300 files, local disk | 50 files, SMB latency model | Model scaled to 283 files |
|---|---|---|---|
| Inspection (8 threads) | 8.9 s | 8.2 s | ~46 s |
| Stage A (serial) | 0.07 s | 33.4 s | ~189 s |
| Final fingerprint pass (serial, after `flush`) | 0.32 s | 28.9 s | ~164 s |
| Relational write and commit | 1.1 s | 0.4 s | — |
| Cache build (4 workers) | 57.8 s | 28.2 s | ~160 s |
| `apply_import_cache_results` | 2.6 s | 9.0 s | ~51 s |

`GET /api/cells`, 300 Cells, `header_meta` averaging 172 KB per source (51.6 MB in total), page
cache 2 MiB, `page_count` 48,266, `freelist_count` 35,344 (73 %), `auto_vacuum` 0: 44–79 ms and
**50.9 MB read per call**, cold or warm. The read volume equals the `header_meta` total. Every call
walks every source's overflow chain, and the freelist does not change it.

### After (P5, branch at `ff089837` plus the P5 profiler fixes)

Same corpus, same command. `--startup-maintenance` ran the startup maintenance on the bloated
database before the `GET /api/cells` measurement. Every network source took the staged path in cache
build (`staging: {'staged': 300}`).

I/O per network source, by phase (mean; `.ndax`, 276 of 300 sources):

| Phase | stat | resolve | open | full hash | bytes read | seeks | SMB-model s, before → after |
|---|---|---|---|---|---|---|---|
| Inspection | 2 | 0 | 1 | 1 | 1.0 × file | 0 | 0.92 → 0.59 |
| Stage A (now 16 threads) | 1 | 1 | 0 | 0 | 0 | 0 | 0.67 → 0.33 |
| Final fingerprint pass (now 16 threads, before the write transaction) | 2 | 0 | 1 | 1 | 1.0 × file | 0 | 0.59 → 0.59 |
| Commit stat guard (new, 16 threads) | 1 | 0 | 0 | 0 | 0 | 0 | — → 0.17 |
| Cache build (staged copy-and-hash, local parse) | 4 | 0 | 1 | 1 | 1.0 × file | 0 | 2.46 → 0.93 |
| `apply_import_cache_results` | 0 | 0 | 0 | 0 | 0 | 0 | 0.17 → 0 |
| **Total per source** | **10** (was 19) | **1** (was 2) | **3** (was 5) | **3** | **3.0 ×** (was 4.2 ×) | **0** (was 12) | **4.81 → 2.61** |

`.xlsx` now does 4 stats and 1 open with no seeks in cache build (was 11, 4 and 15); `.mpr` does 4
stats (was 13). MPR inspection now takes the single-read path too (follow-up below): 2 stats and 1
open with no memory map of the original (was 9 stats, 3 opens and 2 maps; SMB model 1.60 → 0.37 s).

Wall time per phase:

| Phase | 300 files, local disk, before → after | 50 files, SMB latency model, before → after | Model scaled to 283 files, before → after |
|---|---|---|---|
| Inspection | 8.9 → 10.2 s | 8.2 → 4.2 s | ~46 → ~24 s |
| Stage A | 0.07 → 0.06 s | 33.4 → 1.2 s | ~189 → ~7 s |
| Final fingerprint pass | 0.32 → 0.15 s | 28.9 → 2.2 s | ~164 → ~12 s |
| Commit stat guard (new) | — → 0.01 s | — → 0.7 s | — → ~4 s |
| Relational write and commit | 1.1 → 1.05 s | 0.4 → 0.36 s | — |
| Cache build (4 workers) | 57.8 → 57.9 s | 28.2 → 17.3 s | ~160 → ~98 s |
| `apply_import_cache_results` | 2.6 → 2.8 s | 9.0 → 0.36 s | ~51 → ~2 s |
| **Total** | 70.8 → 72.2 s | **108.1 → 26.2 s** | ~610 → ~148 s |

Local disk is unchanged within noise, as expected: the work removed is SMB round trips. Local
inspection is about 1 s slower because 16 threads contend for the GIL on a local disk; it is 2×
faster under the latency model. The scaled column multiplies the 50-file latency run by 283/50, as
the baseline did; it is an estimate, not a measurement on the share.

`GET /api/cells`, 300 Cells, same 51.6 MB of `header_meta`:

| | Before | After, no freelist | After bloat, then startup maintenance |
|---|---|---|---|
| Cold connection | 44–79 ms, 50.9 MB read | 21 ms, 1.49 MB read | 50 ms, 1.46 MB read |
| Warm connection | 44–79 ms, 50.9 MB read | 11–14 ms, 0.14 MB read | 14–15 ms, 0.14 MB read |
| Query plan for `source_files` | rowid lookup, every overflow chain | `COVERING INDEX ix_source_files_cell_list` | same |

Startup maintenance on the bloated database: `VACUUM` in 0.44 s, 48,315 → 12,938 pages, freelist
35,384 → 0 pages, `auto_vacuum` 0 → 2 (incremental). With `mmap_size = 256 MB` the warm list took
15–17 ms, no better than without it, so `mmap_size` was not adopted (decision below).

### Real share (2026-12-06, branch at `0408dbfd`)

The owner's own 283 files (282 `.ndax`, 1 `.xlsx`, 179.11 MB) on the SMB share, 34–36 ms round
trip (a wide-area link, not a LAN). Same-day `main` (`05d04065`) and the branch ran from detached
worktrees with fresh disposable data roots, in the order main, branch, main, branch. The table
uses the second, clean pair; the first pair (in parentheses) ran while the owner's apps were busy
and the link was noisy. Registration and cache times come from the job timestamps.

| Phase | Owner baseline (pre-128) | Same-day `main` | Branch | Branch vs `main` |
|---|---|---|---|---|
| Inspection, mean of 3 | 39.3 s | 42.8 s | **24.9 s** | 1.7× |
| Stage A | ~142 s | 152.5 s (228.3) | **21.1 s** (23.1) | 7.2× |
| Final re-hash | ~151 s | 169.2 s (180.1) | **28.3 s** (30.2) | 6.0× |
| Relational write to commit | ~5 s | 0.9 s (2.7) | 3.6 s (3.6) | see below |
| Registration total | 298.3 s | 322.6 s (411.1) | **53.0 s** (56.8) | 6.1× |
| Cache build | 138.1 s | 156.1 s (165.1) | **96.2 s** (138.9) | 1.6× |
| End to end | ~475.7 s | 521.5 s (648.1) | **174.1 s** (227.5) | 3.0× |
| `GET /api/cells`, warm median, on a copy of the owner's database | 159–328 ms | 150 ms | **87 ms** | 1.7× |
| `GET /api/cells`, bytes read per call | 128.6 MB | 42.6 MB | **0.8 MB** | 53× fewer |

- All four counted runs inspected, registered and cached all 283 files with no failure. A first
  attempt was discarded when the share dropped mid-run.
- Registration order on the branch was Stage A → re-hash → relational write → commit, as P1
  intends; on `main` the re-hash ran after the relational write.
- Startup maintenance on the copy of the owner's Alpha database: `VACUUM` in 1.06 s,
  45,151 → 11,864 pages, freelist 32,917 → 0, file 184.9 → 48.6 MB.
- **Relational write to commit** on the branch includes the commit stat guard (decision 4): 283
  stats on 16 threads over the share. The write itself is unchanged locally (1.1 → 1.05 s).
- **Startup:** the branch took 12.5 s once on an empty data root, but `main` also took 10.2 s once,
  and both took about 4.5 s in the other runs: machine variance, not a regression (rechecked in
  128.1).
- `main`'s 42.6 MB per Cell-list call, against the owner's 128.6 MB on the live app, was not
  explained (the live write-ahead log or background work counted in the same process are
  candidates). The branch reads 0.8 MB either way.
- Open after this run, and addressed in [128.1](128.1-network-import-follow-ups.md): the cache build
  (96 s against a 25–35 s target, and sensitive to the link) and the analysis editor's Cell list
  (about 1 s on both versions).

## Implementation notes

- **Commits:** P0 `eb6b64ca`, P1 `3545ed83`, P2 `46cf02e4`, P3 `ff5c8a26`, P4 `ff089837`, then P5
  (this measurement section, knowledge docs, version bump).
- **Network classification** is `network_paths.is_network_path` (UNC, `\\?\UNC\`, mapped drives
  through `GetDriveTypeW`). The test seam `treat_as_network` is process-local, so import cache jobs
  carry `"network_source": True` to reach the process-pool workers.
- **Staging location:** `cache/tmp/<8 hex>/<original filename>` rather than `cache/staging/`, to
  keep the prefix short under Windows `MAX_PATH`. When the staging path would reach 248 UTF-16
  units, the build falls back to the direct path (`direct_path_too_long`). Other fallbacks: file
  over 512 MB, free space below size + 256 MB, and a failed staging write. `cache_maintenance`
  skips `tmp/` in its inventory and sweeps staging folders untouched for an hour, at startup and on
  each pass.
- **Staged errors and rejection memory:** exceptions raised while parsing the copy are rewritten to
  name the original path (`source_paths.rename_paths_in_exception`), and
  `parse_timeseries(staged_from=...)` records or clears the format rejection against the original
  path and fingerprint, never the copy.
- **`apply_import_cache_results`** drops its stat for network jobs (`source_verified_after_write`):
  `cache.build` ends with a check of the original after its last write in every mode, staged or
  direct fallback. Local jobs keep the stat.
- **Single-read header (P3 optional): implemented, not dropped.** For network `.ndax`/`.xlsx`/`.mpr` up to
  64 MB, inspection copies the file once to a staging file while hashing and reads the header from
  the copy; paths in the metadata and errors are rewritten to the original. It needed no change to
  `parsing.py` beyond the existing entry points. A test shows identical header metadata in both
  modes for every golden `.ndax` and the Neware Excel fixture. `.mpr` was added in the follow-up
  below.
- **Inspection thread cap** is 16. `tests/test_import_inspection.py` pinned the old cap of 8; its
  assertion was updated to 16 (not one of the locked test files). 24 threads were not tried: the
  latency model already shows inspection bound by the per-file hash, not by the thread count.
- **Covering index and planner statistics.** SQLite chooses `ix_source_files_cell_list` for the
  list join only when `sqlite_stat1` has a row for it; without one it keeps the rowid lookup and
  reads every `header_meta` overflow chain. The row must not be measured: its first number becomes
  the planner's size estimate for the whole table, and with a real count of a few hundred to about
  a thousand rows SQLite scans `source_files` (every `header_meta`) for registration's
  `hash IN (...)` lookup (found in review 1). Migration `0008` therefore writes a fixed row,
  `1048576 1 1 … 1`: SQLite's own estimate for a table without statistics, and one entry per
  `id`. The covering index is then chosen at every library size and every other plan is as it was
  without statistics. `database_maintenance.ensure_source_list_statistics` restores the row at
  startup and during idle maintenance if a manual `ANALYZE` replaced it. No table rebuild or
  `header_meta` move was needed.
- **The index lives only in the migration**, not on the model: `create_all` would otherwise build
  it in the historical baseline, and migration `0002`'s test, which drops a `source_files` column,
  fails while the index covers it. Tests that use `create_all` add the index with the migration's
  SQL.
- **`cell_metadata`** in the same request already uses its `(cell_id, key)` unique index; a test
  asserts the plan never scans it.
- **PRAGMAs and memory:** `cache_size = -32768` (32 MiB) and `temp_store = MEMORY` per connection.
  The SQLAlchemy pool is 5 plus 10 overflow, so the worst case is 15 × 32 MiB = 480 MiB of page
  cache, reached only with 15 concurrent busy connections. `mmap_size` was not adopted: no
  measurable gain, and memory-mapped reads are invisible to the I/O counters the profiler uses.
- **Freelist maintenance** checks `engine.pool.checkedout()` before `dispose()` (dispose replaces
  the pool and forgets checked-out connections), sets `auto_vacuum = INCREMENTAL` before `VACUUM`,
  and never raises. Idle maintenance runs `incremental_vacuum(2048)` from the cache maintenance
  thread when at least 256 pages are free.
- **Version:** the branch was on `0.29.0-alpha.65`. `bump_version.py --patch` would produce
  `0.29.1`, so the patch bump follows the repository's prerelease convention instead:
  `0.29.0-alpha.66`.

## Review 1 (independent, xhigh) — fixes

- **Network continuation attach without a receipt** could commit a source changed between the
  pre-lock digest and registration's stat (invariant 1). The attach now binds each registered row to
  the fingerprint the digest produced, and refuses with 409 otherwise. Test:
  `test_network_attach_without_a_receipt_binds_the_row_to_the_hashed_bytes`.
- **Measured planner statistic** turned registration's `hash IN (...)` into a full table scan on
  small libraries. Replaced by the fixed statistic described above. Test:
  `test_hash_lookups_keep_their_index_with_the_statistic`.
- **Warm staged build** had its last check of the original before the derived Time/Capacity
  preparation, while the job skipped the publication stat. It now checks after the result
  (one stat more on a warm build). Test: `test_change_during_warm_derived_preparation_is_rejected`.
- **Inspection staging copies** reserve room first: each needs free space for itself, the copies
  in flight and the 256 MB margin, otherwise the header is read directly.
- **Error headers** (an NDAX read error kept as metadata) are no longer reused from the header
  cache.
- Nits: request errors that need no source bytes (non-positive overrides, an existing replicate
  group) are reported before the full hash pass again; a failed close of the staging file falls
  back to the direct read; `clear_staged_success` matches like `clear_success`; the staging-path
  leak checks also look for JSON-escaped spellings; a WAL database test covers the incremental
  switch. The one-hour staging sweep is kept: a parse running an hour after its copy is not
  reachable within the 512 MB cap.

## Review 2 (independent, xhigh)

No real bugs. Nits fixed: the warm-build stat count in the knowledge doc, the
`apply_import_cache_results` note above, and inspection staging copies now take the same path-length
fallback as the cache build. Known limits, kept deliberately:

- Cache-build staging checks free space per build (size + 256 MB), with no reservation shared
  across the 4 worker processes. A staging write that fails on a full disk falls back to the direct
  read; only several near-512 MB files on a nearly full disk could also starve other writes.
- A warm staged build still copies the file to verify its hash (performance only; the direct path
  would read it once too).
- A caller joining another caller's pending staged build could, in a narrow race, see the owner's
  exception before the owner renames its staging path. Builds run one per worker process and
  registration rejects duplicate hashes, so this is not reachable in production.

## Follow-up: MPR inspection I/O

MPR inspection read the source three times: once to hash, once for the header (open, three handle
stats and a memory map), once more for the measurement times (the same again), plus the trailing
stat guard. Permissive mode opened the header a third time.

- **Up to 64 MB, network:** `.mpr` joins the single-read path. The source is hashed while copied
  to `cache/tmp`, and the header, the read-mode validation and the measurement times read the copy.
  Original: 2 stats and 1 open, no memory map. A test checks identical metadata and measurement
  times against a direct inspection in Safe and Permissive mode.
- **Over the cap, or local:** `biologic_mpr.shared_header_documents()` lends the first opened header
  document to every later `read_mpr_header` of the same path on the same thread, and closes it when
  inspection ends; a failed open is not remembered. Original: 7 stats (1 of them the refused copy
  attempt), 2 opens and 1 memory map, was 9, 3 and 2. The trailing stat guard is unchanged.

| MPR inspection, per network source | stat | open | memory maps | SMB-model s |
|---|---|---|---|---|
| Before | 9 | 3 | 2 | 1.60 |
| Up to 64 MB (staging copy) | 2 | 1 | 0 | 0.37 |
| Over 64 MB (one shared header document) | 7 | 2 | 1 | 1.23 |

The profiler counted a copy attempt refused by the size cap as a full hash; it now counts only a
completed copy.

Review of this follow-up (independent, xhigh): no real bugs; a differential run over GCPL, CP, OCV,
MB, unsupported and damaged MPR files in Safe and Permissive mode found no difference from the
previous behaviour. Nits fixed: closing the shared documents never replaces the block's own error
and closes every document; a borrower's `close()` leaves the shared document open; the failed-open
retry test now reopens a file that appears in between.

## Follow-up: data folder path length

The longest cache path is the data folder plus 185 characters, set by the temporary file written
before an atomic rename (`<name>.tmp-<32 hex>` of a thumbnail index; the raw cache's
`.candidate-<32 hex>` is close). It is measured from the cache path functions, so the data folder
can be at most 74 characters for the Windows 259-character limit.
Default data folders are about 33 characters. `data_path_length.check` logs a warning at startup
and Settings → Cache shows an orange alert with the numbers when a folder is too deep; nothing is
moved or refused. The development failures came from per-module test data folders under a deep
worktree; `run_backend_tests.py` now picks a short `%TEMP%\cxt-<hash>` root in that case, and
`test_mcp_sources_e2e.py` makes its folders under `CELLXPLORER_DATA` instead of the checkout.

