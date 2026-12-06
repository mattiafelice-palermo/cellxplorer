# 127 — Faster header indexing on network locations

**Status:** Implemented (D1–D3, D6) and merged to `main`; D4 dropped, see below.
**Children:** [127.1 — Concurrent header reads per reader process](127.1-concurrent-network-header-reads.md)
continues this spec on the same branch.
**Branch:** `feature/faster-network-indexing`, from `main` at the commit that adds this spec.
**Depends on:** 097 (bounded parallel header readers), 098 (header I/O), 100 (foreground-first
indexing admission). Read `docs/agent-knowledge/state-and-performance.md` (indexing and admission
notes) before changing the coordinator or the header readers.

## Problem

The owner reported on 2026-12-04 that **Checking source headers** on a large network location
(`\\faraday...\Neware\...`, about 7,400 headers) ran for over an hour. A separate profiling pass on
Alpha `0.29.0-alpha.61`, indexing a UNC folder of 1,282 `.ndax` and 58 `.xlsx` files, measured about
1.1 headers/s. Direct single-threaded `.ndax` header reads of the same files took 250–330 ms each,
so four persistent readers should reach roughly 12–14 headers/s. SMB traffic was only ~17 KB/s while
the backend read ~107 MB/s locally in 4 KB pages, and the catalog WAL had grown to ~82 MB beside a
~79 MB `catalog.sqlite`.

Those measurements were not reproduced for this spec. Every cause below was confirmed by reading
the code on `main` at `32b0835e`.

| # | Cause (confirmed in code) | Effect |
|---|---|---|
| C1 | `IndexedSourceSearch.tsx` refetches `POST /api/import-search/query` every 2 s while a root is scanning or queued, and again on every change of `settings.revision`. `index_admission.foreground_request` exempts `/api/import-search/settings` and `/presets` but not `/query`, so each automatic refresh makes `admitted()` false for at least `FOREGROUND_QUIET_SECONDS` (1 s). | Indexing is held off by its own progress display. |
| C2 | In `read_headers` (`import_search_headers.py`), a lane whose result arrives while `admitted()` is false is stopped with `_stop_lane`. New lanes are later spawned with `multiprocessing` `spawn` (a frozen-backend cold start each). Spec 100 chose this ("idle readers close while foreground work is active"), and `test_foreground_closes_idle_lanes_but_not_active_deadlines` locks it. | Combined with C1, readers cold-start, read about one file and are stopped again. |
| C3 | `_enrich_headers` (`import_search_index.py`) opens `BEGIN` on a catalog connection and iterates the candidate cursor for the whole header pass. | The open read snapshot stops WAL checkpoints for the entire pass, so the WAL grows and every reader scans it. |
| C4 | Each header result is published with its own `catalog.apply_batch(..., [fact])`, a new `sqlite3` connection and transaction, firing the `entries_au` FTS5 trigram trigger once per file. `self.revision` is bumped once per file. | Per-file commits and FTS churn; each revision bump also triggers a frontend `/query` refetch (C1). |
| C5 | `inspect_fact` (`import_search_worker.py`) opens each `.xlsx` with `parsing.workbook_format()` and, when metadata is enabled, opens it again with `parsing.read_header_metadata(..., fast_excel_hint=True)`. | About 310–690 ms per workbook over SMB instead of one read. |

## Owner decisions (2026-12-06)

1. Implement these improvements only with **full parity**: for the same sources, the catalog ends
   with the same entries, recognition, supplier, metadata, metadata state/version, search text and
   FTS rows as today. No scientific, parser, cache or library behaviour changes.
2. One spec on one branch.

Decisions made in this spec (the owner may override them in review):

3. Spec 100's foreground-first intent stays: real user navigation still holds new header work off.
   What changes is that a short foreground blip no longer destroys warm readers (D2), and automatic
   refreshes of the search list no longer count as foreground work (D1).
4. Connection pooling and other SQLite tuning are out of scope unless the measurement in D6 shows
   local read volume is still high after D1–D4.

## Design

### D1 — Automatic search refreshes are not foreground work (C1, C4)

- The frontend marks a `/api/import-search/query` request as an automatic refresh when its query
  key (text, filters, page, config) is unchanged from the previous successful fetch of that query:
  interval refetches and progress-driven refetches. A changed query key (the user typed, filtered,
  paged or changed settings) is a normal foreground request.
- The marker is a request header (for example `X-CellXplorer-Refresh: 1`). The admission middleware
  treats `/api/import-search/query` with that header like the existing exempt status polls. The
  header changes admission only, never the response.
- Keep both refetch triggers, but the progress-driven refetch must not fire more often than the
  interval it replaces (D3 already reduces revision bumps to one per batch).

### D2 — Pause readers instead of stopping them on short foreground work (C2)

- When `admitted()` is false, an idle lane keeps its process and spool and is simply not given a
  new source. When admission returns, the same lane takes the next source.
- If admission stays false for longer than an idle grace period (10 s), idle lanes are stopped as
  today, so sustained foreground work still gets the machine back. Name the constant beside
  `FOREGROUND_QUIET_SECONDS`.
- Unchanged: deadlines start at dispatch and are never extended; an active header drains with its
  own deadline; admission waiting never classifies a source as unavailable; the global four-reader
  cap, `_slots` accounting, retire/reap path, cancellation, pause, generation/epoch checks and
  closing the generator still kill every lane. A paused lane must not hold a source assignment.
- Update Spec 100's wording in `docs/agent-knowledge/state-and-performance.md` and replace
  `test_foreground_closes_idle_lanes_but_not_active_deadlines` with tests for the new contract
  (idle lane kept during a short blip, closed after the grace period, active deadline unchanged).

### D3 — Short read snapshot and batched publication (C3, C4)

- Fix the candidate set at the start of the pass in a short read transaction, then close it: read
  the ordered candidate `canonical` keys and the total. Do not hold any catalog transaction while
  headers are being read.
- Load candidate rows in bounded chunks (for example 256) by `canonical` from that list, outside any
  long transaction. Keep the existing "no unbounded fact list" property for full rows; a list of
  canonical strings is acceptable. A candidate whose membership or generation no longer matches is
  skipped exactly as `apply_batch`'s generation check would reject it today.
- Publish results in batches through one `apply_batch` call: flush at 32 results or 0.5 s,
  whichever comes first, and always before returning. Bump `revision`, `headers_completed` and the
  background-job progress once per flush with the cumulative count.
- Cancellation parity: results received before cancellation was observed are flushed (today they
  were already applied one by one); nothing received after it is applied. Generation mismatch still
  makes `apply_batch` return `False` and publish nothing.
- Warnings counting, progress totals and the final pass result stay identical.

### D4 — Open each `.xlsx` once when metadata is enabled (C5)

- When metadata is enabled, determine recognition, supplier (Neware vs. Maccor) and header metadata
  from a single workbook open, reusing the existing validators and readers on the same opened
  archive or bytes. When metadata is disabled, keep today's `workbook_format()` path.
- **Parity gate:** for every `.xlsx` in the test fixtures (Neware Excel, Maccor workbook, and
  unsupported workbooks), the new path yields the same recognition, supplier, `metadata_state`,
  metadata fields and errors as today. If a single-open path cannot meet this without changing the
  shared parsing facade's behaviour for import or registration, drop D4 and record why in this
  spec. D4 is the lowest-value item (about 4% of files in the reported folder).

**Outcome (2026-12-06): D4 dropped.** A single open is not possible without parser changes, which
the owner's decision 1 rules out. With metadata enabled, the fast Neware path
(`parsing.read_header_metadata(..., fast_excel_hint=True)` → `neware_excel.read_metadata_fast`)
opens the workbook by path through python-calamine *and* through `zipfile` for the record header,
and Maccor detection (`maccor_records.workbook_fields`) opens it again by path. None of these
accepts an opened archive or bytes, so sharing one open would mean changing the signatures and
internals of `neware_excel`, `maccor_records` and the `parsing` facade used by import and
registration. Reading the whole file into memory once instead would read workbooks of up to ~60 MB
over SMB in full, slower than today's bounded member reads. `inspect_fact` is unchanged.

### D5 — Out of scope

- Parser fast paths, the four-reader limit, SMB round-trip reduction inside `.ndax` header reads,
  progress/ETA UI and the "Reconnecting" loop (separate backlog ideas in
  `docs/future-improvements.md`).
- Schema changes. The catalog is disposable and needs no migration for this spec.

### D6 — Measurement

- Add or extend a disposable benchmark (`scripts/profile_import_search.py` or
  `scripts/benchmark_index_headers.py`) that runs a full header pass on a local synthetic corpus,
  with a simulated 2 s automatic refresh, before and after. Report headers/s, reader process starts,
  peak WAL size, catalog transactions and wall time. Never use the user's real catalog or library.
- If a read-only run against a real network folder is possible, report it too, using
  `benchmark_index_headers.py` in disposable data; otherwise say it was not run.

## Implementation notes (2026-12-06)

- D1: `IndexedSourceSearch.tsx` sends `X-CellXplorer-Refresh: 1` when a fetch has the same query
  key as the last successful one (policy in `frontend/src/importSearch.ts`,
  `searchRefreshHeaders`); a user Retry is never marked. The progress-driven refetch waits until
  two seconds after the previous fetch (`progressRefetchDelay`). `index_admission.foreground_request`
  exempts only a marked `/api/import-search/query`.
- D2: `read_headers` pauses a lane that finishes while admission is withheld (`fact` is `None`;
  process, spool and reader slot kept). Paused lanes take work before any new lane starts and are
  stopped after `IDLE_READER_GRACE_SECONDS` (10 s, in `index_admission.py`) of continuous withheld
  admission, or as soon as no work remains.
- D3: `_enrich_headers` reads the ordered candidate keys in one short transaction, loads rows in
  chunks of `HEADER_CHUNK_SIZE` (256) joined to the current membership/generation, and publishes
  through `apply_batch` at `HEADER_FLUSH_SIZE` (32) results or `HEADER_FLUSH_SECONDS` (0.5 s). The
  time bound is enforced by a `tick` callback that `read_headers` calls once per scheduling round on
  the consumer's thread. A skipped candidate still advances progress. `revision` is bumped only when
  `apply_batch` publishes.
- Parity: `scripts/capture_import_search_parity.py` captured
  `tests/fixtures/import_search_parity_expected.json` on `main` at `ee074cdd`;
  `tests/test_import_search_parity.py` requires the same snapshot with default batching, a flush
  size of 1, and one reader. D4 was dropped, so there is no D4 on/off variant.
- D6 (`scripts/benchmark_header_pass.py --files 400`, local synthetic corpus of 384 `.ndax` and
  16 `.xlsx`, simulated 2 s automatic refresh, same machine, one run each):

  | | before (`ee074cdd`) | after |
  |---|---|---|
  | Header phase | 48.7 s | 12.6 s |
  | Headers/s | 8.2 | 31.9 |
  | Reader process starts | 52 | 4 |
  | Peak catalog WAL | 28.7 MB | 2.2 MB |
  | Catalog write transactions | 404 | 24 |

  Local read volume no longer needs connection pooling (decision 4). A run against a real network
  folder was not done; `scripts/benchmark_index_headers.py` can do one in disposable data.

## Verification

- **Parity:** a test that indexes the same synthetic corpus (Neware binary, Neware Excel, Maccor
  text/workbook/binary, BioLogic MPR including an unsupported layout, an unreadable file and a file
  changed during the pass) and compares every `entries` column, memberships and FTS query results
  with an expected snapshot captured from `main` before the change (commit the capture script or
  fixture). Also run the new code with a flush size of 1 and with the default, and with D4 on and
  off; all results must be identical.
- **Admission:** refresh-marked `/query` does not block admission; an unmarked `/query` does;
  existing exempt/blocking path tests still pass.
- **Readers:** a short foreground blip keeps lanes (no new process starts); a blip longer than the
  grace period stops idle lanes; a timeout during a blip still yields `unavailable` at its original
  deadline; cancellation and generator close still kill every lane; the four-reader cap holds.
- **Snapshot and batching:** no catalog transaction is open while readers run (assert via a test
  hook or by checking that a concurrent `wal_checkpoint(TRUNCATE)` succeeds mid-pass); flush size
  and time bounds; cancellation parity as in D3.
- **Frontend:** a policy test for the refresh marker (same key → marked, changed key → unmarked).
- Full `python scripts\preflight.py` with the exact result reported; no test removed or weakened
  except the Spec 100 idle-lane test replaced in D2.
- Update `docs/agent-knowledge/state-and-performance.md` with the new admission/reader/batching
  contract, and the AGENTS.md tree only if files are added.
