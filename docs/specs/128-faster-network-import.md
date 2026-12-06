# 128 — Faster imports from network locations

**Status:** Planned.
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
