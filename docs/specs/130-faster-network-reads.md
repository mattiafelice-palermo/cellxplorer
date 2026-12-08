# 130 — Faster network reads: file check, `.ndax` details and Excel workbooks

**Status:** Implemented and merged to `main` 2026-12-08 (owner's go-ahead), as 0.29.0-alpha.70: Parts B and C, Part A measured on the office network and the VPN (no A2 change supported), three review rounds closed.
**Review document:** [130 review](reviews/130-faster-network-reads-review.md).
**Branch:** `feature/faster-network-reads`, started from `main` at `046208d8` on 2026-12-07 while
Spec 129 (`feature/backlog-import-library-fixes`, which already contains the
`fix/header-reader-exit-race` fix) was still open, by the owner's choice. Spec 130 reached `main`
first, so Spec 129 merges `main` when it lands and takes the next version (130 used alpha.70).
Known overlap: Spec 129 adds an early cloud-only return at the top of
`import_search_worker.inspect_fact`, which Part C also edits; Part C changes only the `.xlsx` branch
below it, so that merge keeps both.
**Depends on:** 127 and 127.1 (header indexing), 128.2 (single-transfer network imports), 098
(header I/O). Read `docs/agent-knowledge/state-and-performance.md` (indexing, header readers,
network import) before changing any of the readers below.

## Problem

Specs 127 and 128 left three network costs in place. Each was confirmed on `main` at `b75e207b`.

| # | Cost (confirmed in code) | Effect |
|---|---|---|
| C1 | Before an import, `import_inspection.inspect_files` reads every byte of each network source: up to 16 threads (`NETWORK_INSPECTION_MAX_THREADS`) after one file sampled alone, each source hashed while copied to a local staging file in 1 MiB unbuffered reads (`cache.copy_source_to_staging`, `_STAGING_COPY_CHUNK_BYTES`). Sources over 64 MB (`SINGLE_READ_HEADER_MAX_BYTES`) are hashed from the share and their header is then read from the share again. | Spec 128.2's real-share run (283 files, 179 MB, 157–245 ms round trip over VPN): the check took 296.7 s of 342.3 s end to end, about 87%. On the fast link (7–17 ms) it took 11.5 s. Whether the VPN time is the link's bandwidth or waiting on requests was never measured. |
| C2 | `parsing._read_ndax_metadata_flat` opens the `.ndax` with `zipfile.ZipFile(str(path))` and reads every `.xml` member through Python's default buffered file: the end-of-archive record, the central directory, then each member's local header and data in small reads. Each small read is a network round trip. | A single `.ndax` header read over SMB took 250–330 ms in Spec 127's profile. Spec 127.1 hides this by reading several files at once, but each file still costs the same. `.ndax` files are most of the indexed files. |
| C3 | For an `.xlsx`, `import_search_worker.inspect_fact` calls `parsing.workbook_format()` (`neware_excel.validate_supported_workbook` opens the archive; on failure `maccor_records.workbook_fields` opens it again) and then, with metadata enabled, `parsing.read_header_metadata(..., fast_excel_hint=True)` (`neware_excel.read_metadata_fast` opens it by path through python-calamine and through `zipfile`; for a Maccor workbook `maccor_records.workbook_fields(..., include_statistics=True)` opens it again). | Each extra open costs about 310–690 ms per workbook over SMB (Spec 127 C5). Excel files were about 4% of the folder in Spec 127's report. |

C1 affects importing. C2 affects indexing, import-browser hints and any header read straight from
the share. C3 affects indexing.

## Owner decisions (2026-12-07)

1. **Part C may change the Excel readers.** Spec 127's decision 1 ("no parser changes") is lifted
   for Part C only: the internals and signatures of `neware_excel`, `maccor_records` and the
   `parsing` facade may change. The results must stay identical for indexing *and* for import,
   registration and cache building (see Part C's gate).
2. **Part A may end with no code change.** Part A measures first. If the file check is already
   close to what the link can deliver, the outcome is the measurement, recorded in this spec.
3. One spec, one branch, three parts. Parts are independent and may land in any order. Each gets
   its own commit and pushed review checkpoint.

Decisions made in this spec (the owner may override them in review):

4. **Identity is unchanged.** Every imported source is still identified by a hash of every byte.
   No partial or sampled hashes, no trusting of file names or index facts for identity. Spec 128.2's
   inspection copy pool keeps its contract (keyed, bounded, 5-minute settle window, re-hash
   fallbacks).
5. **Parts B and C are parity changes.** For the same files, the header metadata (the flattened
   `raw` map and every normalized field), recognition, supplier, `metadata_state`, errors and error
   kinds are identical to today. `tests/test_import_search_parity.py` passes against its existing
   snapshot unchanged.
6. No schema or migration changes. No change to `.nda`, MPR, Maccor text or numbered-file readers.

## Design

### Part A — File check over slow links (C1)

**A1 — Measure before changing anything.**
- Add a disposable benchmark (a mode of `scripts/profile_network_import.py`, or a new
  `scripts/benchmark_network_reads.py`) that, for a folder given on the command line:
  - **ceiling:** reads every byte of every supported source with no hashing and no writes, at 1, 4,
    8, 16 and 32 threads, with 1, 4 and 8 MiB reads;
  - **inspection:** runs `inspect_files(..., network_io=True, keep_copies=True)` on the same files
    in a fresh temporary `CELLXPLORER_DATA`, and reports the sample file's time, the threaded
    phase, and per file the copy-and-hash time and the header-read-from-copy time;
  - prints totals, MB/s and per-file medians. It never writes to the source folder and refuses a
    real CellXplorer data root.
- Run it on the owner's share over the VPN and over the fast link, in that order of priority. This
  needs the owner to be on the VPN at the time. Repeat each run once to see the SMB client cache's
  effect, and report the first (cold) run as the result.
- Record the results in this spec as counts and timings only. Never commit share paths, folder or
  file names, or the researcher's name.
- **Decision rule:** if inspection's total is within 15% of the best ceiling on the same link,
  Part A ends here with the measurement recorded. Otherwise implement only the A2 changes the
  measurement points to.

**A2 — Candidate changes (only those A1 supports):**
- **Read size:** raise `_STAGING_COPY_CHUNK_BYTES` (or give inspection its own read size) if larger
  reads beat 1 MiB at the ceiling. Cancellation must still be observed within one read.
- **Thread count:** change `NETWORK_INSPECTION_MAX_THREADS` if another count is clearly better on
  both links. It must not starve the UI on a fast link.
- **Sample file:** if the serial first-file sample costs significant time on the slow link, start
  the threaded phase without waiting for it. The sample still produces the first result and the
  estimate, and results still come back in input order.
- **Files over 64 MB:** if the corpus has them and they are a measurable cost, read the header from
  the local copy instead of reading the share again. Keep the staging-room reservation and the
  1 GiB pool / 2 GiB registration budgets.
- Unchanged: whole-file hashing (decision 4), outcome order, progress percentages and phases,
  `keep_copies` opt-in rules, the copy pool, and every rejection message.

### Part B — `.ndax` details in fewer round trips (C2)

- Read `.ndax` headers through a small read-through file object: on open it reads the file's
  tail in one request (size chosen from measurement; for example 256 KiB, or the whole file when
  smaller), and serves later reads from bytes already fetched. A miss fetches at least a minimum
  read size (for example 64 KiB) and merges with adjacent fetched ranges.
- Give that object to `zipfile.ZipFile` so archive parsing, ZIP64 handling, CRC checks and
  decompression stay Python's own. `_read_ndax_metadata_flat`'s walk and its `_NdaxXmlFallback` to
  `NewareNDA.read_metadata` are unchanged.
- Open the file exactly as today (a plain open by path). Moving to `header_io.open_header` would add
  its reparse-point refusal, which is a behaviour change outside this spec.
- The object is read-only, owns its handle, closes it on every path, and never holds more than the
  file's size in memory. Put it in a small module (for example `backend/app/services/range_reads.py`)
  so Part C can reuse it.
- **Target:** a typical `.ndax` header in at most 3 read requests (tail, central directory if it
  starts before the tail, one coalesced read for members outside it). Report the real counts.

### Part C — Open each Excel workbook once when indexing (C3)

- **C-1, count first:** add an I/O-counting test that records today's opens and read requests per
  workbook kind (Neware Excel, Maccor workbook, unsupported workbook) for the `inspect_fact` path
  with metadata enabled and disabled. Record the counts here.
- **C-2, one open:** with metadata enabled, recognition, supplier and header metadata come from one
  open of the share per workbook. The readers may accept an opened archive or Part B's
  read-through object instead of a path (decision 1). Options, in order of preference:
  - share one `ZipFile` (over Part B's object) between `validate_supported_workbook`,
    `workbook_fields` and the metadata reader;
  - if python-calamine cannot read from that object without loading the whole workbook, read the
    small `test` and `unit` sheets through `zipfile` in the fast metadata path instead, under the
    parity gate below.
  - Not allowed: reading the whole workbook into memory (workbooks reach about 60 MB).
- With metadata disabled, `workbook_format()` may use the same single open; it must not get slower.
- Import, registration and cache building may use the changed readers, but their results must not
  change.
- **Gate:** for every `.xlsx` in the test fixtures (Neware Excel, Maccor workbook and unsupported
  workbooks, including those built by `tests/import_search_parity_support.py`), indexing and import
  give the same recognition, supplier, `metadata_state`, metadata fields, `raw` map, errors and
  error kinds as before. `tests/test_neware_excel.py`, `tests/test_maccor_record_formats.py`,
  `tests/test_import_file_hints.py`, the golden analysis tests and the
  parity snapshot pass unchanged. If one open cannot meet the gate, reduce the opens as far as the
  gate allows and record why here.

### Out of scope

- Batched publication of import results (Spec 128.2 P3): not chosen on 2026-12-07; Cells keep
  appearing one by one as their caches finish.
- `.nda` headers (read by the NewareNDA library), BioLogic MPR (already buffered by Spec 098) and
  Maccor text or numbered files.
- Cache building, registration, the indexing coordinator, progress or ETA UI, the "Reconnecting"
  loop and the daily-check folder walk (separate backlog ideas).

## Verification

- **Part A:**
  - the A1 results, with link round trip, file count, total size, ceiling and inspection times;
  - for each A2 change: a unit test of the new constant or behaviour, and the existing inspection,
    copy-pool and import-flow tests unchanged;
  - an A1 re-run after the changes on the same link, reported beside the first.
- **Part B:**
  - flat-map parity for every committed `.ndax` fixture (golden corpus included) against the
    current reader;
  - synthetic archives: XML members before and after `data.ndc`, an archive comment, ZIP64, stored
    and deflated members, namespaced XML (still falls back to NewareNDA), and a truncated or corrupt
    archive (same exception type as today);
  - an I/O-counting test of read requests per header, and that the handle is closed after success,
    fallback and error;
  - `scripts/benchmark_index_headers.py` on a real network folder in disposable data, before and
    after (headers/s and per-file read time), if the owner's share is reachable; otherwise
    `scripts/benchmark_header_pass.py` with the latency model, and say the real run was not done.
- **Part C:** the C-1 counts before and after, and the gate above.
- `tests/test_import_search_parity.py` against its existing snapshot, unchanged.
- Full `python scripts\preflight.py` with the exact result reported. No test removed or weakened.
- Update `docs/agent-knowledge/state-and-performance.md` with the read-through reader and the
  Part A outcome, and the AGENTS.md tree for any new module or script.

## Implementation notes and measurements

### Part B — done

- `backend/app/services/range_reads.py` holds `ReadThroughFile`, a read-only `io.RawIOBase` over a
  plain unbuffered open by path (the same open `zipfile.ZipFile(path)` makes, so no reparse-point
  refusal). On open it asks for the size with `seek(0, SEEK_END)`, as zipfile does, and fetches the
  last 64 KiB + 22 bytes in one request: that covers the end-of-archive record behind the longest
  possible comment, so zipfile's two tail reads and, for `.ndax` files, the central directory are
  served from it. A miss fetches at least 128 KiB (Python 3.14's buffered file already reads
  128 KiB per request, so a smaller minimum would be a regression), doubling up to 1 MiB while reads
  stay sequential, and stops at the next byte already held. `prefetch(ranges)` merges ranges less
  than 64 KiB apart into one request each and skips the prefetch above 8 MiB. Held chunks are
  disjoint, so the bytes held never exceed the file size (and `max_held_bytes` bounds them further:
  the shared workbook of Part C keeps about 4 MiB: before a read that finds it over budget it drops
  every chunk but the file's tail and the chunk being read, so a shared-string table read whole
  streams through); only overlapping
  fetches merge (briefly
  holding one more copy of the merged range), and touching ones stay apart so a long sequential
  read costs linear, not quadratic, copying. The open handle judges every seek target, so a bad
  position raises what a plain file raised (`OSError` 22 when negative, the buffered reader's
  `ValueError` when it does not fit an offset, as a corrupt ZIP64 header offset does), and a read
  past the end asks the handle as a buffered read would, so an offset the OS cannot read at raises
  the same `OSError` 22. The handle
  is closed on success, fallback and error, including a failed first read.
- `_read_ndax_metadata_flat` opens the archive over it and prefetches every `.xml` member's extent
  (local header to the next member) before the unchanged walk. `_NdaxXmlFallback` and the
  NewareNDA fallback are unchanged.
- Read requests per `.ndax` header (counted on the OS file object, `tests/test_range_reads.py`):

  | Source | Before | After |
  |---|---|---|
  | Each of the four golden `.ndax` fixtures (0.5–1.96 MB, 5–14 members, XML first) | 4 | 2 |
  | Synthetic archives: XML before, after and on both sides of a 600 kB member; 65,000-byte comment; ZIP64 | – | ≤ 3 |

  Before: the 22-byte end record, the ZIP64 locator before it, the central directory, then one
  128 KiB buffered read at offset 0 for the XML members. After: the tail, then one prefetch.
- Parity: identical flat maps and identical `read_header_metadata` results for the golden
  fixtures; identical results, exception types and messages for the synthetic layouts (stored and
  deflated, comment, ZIP64), a namespaced member (still the NewareNDA fallback), garbage, empty,
  2-byte, truncated, CRC-damaged, bad-local-header and missing-`config` archives, and a missing file.

### Part C — done, one open of the file plus calamine's own

- `parsing.index_workbook(path, *, metadata)` runs exactly the pre-130 calls, `workbook_format(path)`
  and then (with metadata) `read_header_metadata(path, fast_excel_hint=True)`, inside
  `neware_excel.shared_workbook(path)`. Every reader that used to open the workbook with
  `zipfile.ZipFile(path)` (`validate_supported_workbook`, the fast metadata reader's record-header
  check, `maccor_records.workbook_fields`) now gets it from `neware_excel.workbook_archive(path)`,
  which inside that block hands out one shared archive over `range_reads.ReadThroughFile`, opened
  lazily by the first reader that needs it, and outside opens by path as before. No signature or
  call changed, so tests that mock these readers keep passing unchanged, and an open failure is
  raised inside the same reader, wrapped the same way, as before (a failed open is not remembered,
  so the next reader tries again as it used to). The registry is a `ContextVar`, so concurrent
  header threads never share an archive. `import_search_worker.inspect_fact` calls `index_workbook`
  for `.xlsx`. Import, registration and cache building never enter the block and read exactly as
  before.
- **Why calamine keeps its own open.** python-calamine 0.8.2 reads a file object wholly into memory
  before parsing (checked: it read all 379,343 bytes of a test workbook through the object), which
  the spec forbids for workbooks of up to about 60 MB. Reading the `test` and `unit` sheets through
  `zipfile` instead would have to reproduce calamine's typed cell values (dates from number formats,
  numbers, booleans, empty cells, the sheet's used range). No real Neware Excel export is committed,
  so identical results could not be shown for real exports; the gate rules it out. Neware workbooks
  therefore take one Python open plus calamine's.
- **Maccor workbooks keep the calamine load, for parity.** With metadata enabled, the pre-130 header
  read tried the Neware fast reader first, which loads the workbook in calamine before finding no
  `record` sheet. If calamine cannot load the workbook, the result is a metadata error instead of
  Maccor metadata. Skipping that load would save calamine's open for every Maccor workbook but would
  change the result for such a workbook, so it stays. **Owner decision (2026-12-08):** keep the
  load as it is, for identical results.
- **C-1 counts** through `inspect_fact` (`tests/test_workbook_index.py`): Python opens of the file,
  python-calamine loads (each opens the file itself; its reads happen in Rust and are not counted),
  and read requests on the OS file object.

  | Workbook | Metadata | Before: opens / calamine / requests | After |
  |---|---|---|---|
  | Neware Excel (parity corpus) | on | 2 / 1 / 10 | 1 / 1 / 1 |
  | Neware Excel (parity corpus) | off | 1 / 0 / 5 | 1 / 0 / 1 |
  | Neware Excel, 2.7 MB record sheet | on | 2 / 1 / 14 | 1 / 1 / 3 |
  | Neware Excel, 2.7 MB record sheet | off | 1 / 0 / 7 | 1 / 0 / 3 |
  | Maccor workbook | on | 4 / 1 / 18 | 1 / 1 / 1 |
  | Maccor workbook | off | 2 / 0 / 9 | 1 / 0 / 1 |
  | Unsupported workbook | on or off | 2 / 0 / 8 | 1 / 0 / 1 |

  The small corpus workbooks fit in the first 64 KiB fetch, hence one request.
- **Gate.** For 16 workbooks (the parity corpus's four, including a non-ZIP file; the
  `test_neware_excel` metadata, cycle-sheet, record, shared-string and duration-dialect builders;
  Maccor workbooks with and without Statistics, with serial dates and with a wrong header; a record
  sheet that is empty or missing columns; a truncated workbook; a damaged central CRC; a ZIP with
  no workbook) and a missing file: `index_workbook` gives the same kind, header, exception type and
  message as the pre-130 calls, `inspect_fact` gives the same fact with metadata on and off, and
  `read_header_metadata(path)` (import) is unchanged and never uses the indexing open. Every
  read-through file is closed.
  `test_neware_excel`, `test_maccor_record_formats`, `test_import_file_hints`, `test_golden_analysis`,
  `test_import_search`, `test_import_search_filters` and the parity snapshot pass unchanged.

### Part A — measured on the owner's share (2026-12-07/08), first link

`scripts/benchmark_network_reads.py` (A1) ran from this branch against the same 283 sources as the
Spec 128.2 runs (282 `.ndax`, 1 `.xlsx`, 179 MB), listed in a local file kept outside the
repository, with a fresh temporary data root per run. The files were split into two halves (every
other file) so a header run and a file-check run could each start on files the computer had not just
read. Top-speed ("ceiling") reads use `FILE_FLAG_NO_BUFFERING`, so they cross the network every
time.

**The first VPN run (196–226 ms round trip) did not complete.** The share became unreachable during
the first file check, and again later. The owner asked for the VPN run to be repeated when they are
on the VPN (2026-12-08); it is not recorded as skipped. The runs below are on the owner's
office network, 30–35 ms round trip (the link of the Spec 128 runs), except the first file check,
which started while the round trip was still unsettled (45–320 ms).

**File check (inspection) against the ceiling.** Second half: 141 files, 90.7 MB.

| Run, in order | Time | MB/s |
|---|---|---|
| Ceiling, 16 threads, 1 MiB, first read from the server's disk | 24.35 s | 3.72 |
| File check (16 threads, 1 MiB) | 16.08 s | 5.64 |
| Ceiling, 16 threads, 1 MiB | 11.05 s | 8.21 |
| Ceiling, 32 threads, 1 MiB | 8.68 s | 10.45 |
| Ceiling, 16 threads, 4 MiB | 9.96 s | 9.10 |
| Ceiling, 32 threads, 4 MiB | 10.55 s | 8.59 |

First half (142 files, 97.5 MB): file check 47.19 s on the unsettled link, repeated 16.21 s;
ceiling at 1 MiB with 1, 4, 8, 16 and 32 threads: 100.25, 22.29, 19.60, 11.80 and 11.65 s (0.97 to
8.37 MB/s); a later repeat at 32 threads: 14.11 s at 1 MiB and 10.95 s at 4 MiB. The server's own
cache matters as much as the link: the same 16-thread ceiling took 24.35 s on files the server had
not just read and 11.05 s right after. The computer's cache barely mattered for the file check
(16.21 s repeated against 16.08 s on files it had not read).

**A2 trials: the file check itself**, on the second half, two alternating rounds:

| Threads, read size | Round 1 | Round 2 |
|---|---|---|
| 16, 1 MiB (current) | 12.65 s | 12.07 s |
| 32, 1 MiB | 14.40 s | 10.82 s |
| 16, 4 MiB | 20.50 s | 11.91 s |
| 32, 4 MiB | 11.13 s | 12.66 s |
| 24, 1 MiB | 10.99 s | 16.63 s |

- **Decision rule.** The file check's median (12.65 s over three runs) is 46% over the best single
  ceiling (8.68 s) and 23% over the median of the four warm ceilings (10.26 s), so the 15% rule is
  not met.
- **No A2 change is supported on this link.** None of the trial settings beats the current one
  beyond the run-to-run spread (about ±30% for the same setting). The serial sample file costs
  0.39–0.49 s (3% of the check). No source is over 64 MB. So no read-size, thread-count, sample or
  large-file change was made.
- **Where the gap is.** Per file, the copy-and-hash took a median 1.47–1.48 s against about 1.25 s
  per file for a ceiling read at the same 16 threads. An ad hoc probe of 25–30 files (not
  committed; the benchmark's `file-costs` mode now times the same steps) shows a file's first
  open costs 217–246 ms and a path `stat` 100–178 ms (independently, in either order), against one
  round trip (32–36 ms) for a 64–128 KiB read; an `os.fstat` of the open handle costs 66 ms. The
  copy brackets its read with a path `stat` before and after (`cache.copy_source_to_staging`).
  Replacing the first `stat` with an `fstat` of the handle it then reads would save about 0.1 s per
  file on this link, more on the VPN, without changing the whole-file hash. It is not one of the
  A2 candidates and touches the identity bracket. **Owner decision (2026-12-08):** not in Spec 130;
  recorded in `docs/future-improvements.md` ("Take the file check's size and date from the open
  file instead of a separate network lookup").
- The VPN run (below) was repeated on 2026-12-08.

**Part B on the real share.** Measured with `scripts/benchmark_network_reads.py --modes
ndax-headers` rather than `benchmark_index_headers.py`: it alternates the two readers file by file
within one run, so both see the same link state, which a before/after pair of index runs cannot.
141 `.ndax` files (second half). In the first round each file's timed read is its first read,
alternating between the pre-130 reader and the read-through reader (the other reader then reads it
again, untimed, to compare results); the second round swaps the readers:

| | Before: median, p90, total | After: median, p90, total |
|---|---|---|
| First read | 265 ms, 282 ms, 18.0 s (71 files) | 263 ms, 276 ms, 17.3 s (70 files) |
| Second read | 263 ms, 295 ms, 18.4 s (70 files) | 260 ms, 280 ms, 17.8 s (71 files) |

The read-through reader made 2 read requests per header (all 20 files checked) and every result
matched, but the time is the same within 1–4%. A header read is bound by the file's first open
(about 217 ms here), not by its reads: Windows' SMB client reads ahead through its own cache, so the
pre-130 reader's four small requests did not become four network round trips. Part B is kept
because it is parity-proven and Part C reuses it, but it brings no measured time saving on this
link. Part C removes reopens of a file the same call has just opened; on the VPN run below a reopen
cost about 64 ms, and the one workbook measured saved about that much.

### Part A — the VPN run (2026-12-08)

The owner connected through the VPN (GlobalProtect; traffic to the server went through its adapter).
From where the owner was, the VPN's round trip was 30–32 ms, not the 157–245 ms of Spec 128.2's run
or the 196–226 ms of the first attempt. So this run measures the VPN at office-like latency; the
slow-VPN condition the 87% figure came from could not be reproduced on the day. Same 283 sources and
halves; the run completed without a drop.

**File check against the ceiling**, first half (142 files, 97.5 MB), in the order run:

| Run | Time | MB/s |
|---|---|---|
| File check (current: 16 threads, 1 MiB), files not read before | 12.44 s | 7.84 |
| Ceiling, 1 / 4 / 8 / 16 / 32 threads, 1 MiB | 31.28 / 13.30 / 11.50 / 20.82 / 9.58 s | 3.12 / 7.33 / 8.48 / 4.68 / 10.17 |
| File check repeated | 13.19 s | 7.39 |
| Ceiling, 32 threads, 1 / 4 / 8 MiB | 15.20 / 10.66 / 12.50 s | 6.41 / 9.15 / 7.80 |

- **Decision rule.** The file check (12.44 and 13.19 s) is 30–38% over the best single ceiling
  (9.58 s) and 4–10% over the median of the six ceilings at 8 threads or more (12.00 s). The same
  ceiling setting (32 threads, 1 MiB) took 9.58 s and 15.20 s twenty minutes apart, so the ceiling
  itself varies by about ±23%, and the file check lies inside that spread. Per file, the copy and
  hash took a median 1.12 s and 1.21 s.
- **No A2 change.** As on the office link, nothing measured here points at the read size, the
  thread count, the sample file (0.33–0.43 s) or large files (none over 64 MB). The A2 trials on the
  office link found no setting better than the current one beyond the noise.

**What a file costs** (`--modes file-costs`, second half, 141 files; this run timed each file's
`stat` before its first open, and the mode has since alternated the order):

| Step | Median | p90 |
|---|---|---|
| Path `stat` | 160 ms | 172 ms |
| First open | 211 ms | 231 ms |
| `fstat` of the open handle | 63 ms | 68 ms |
| Close | 0.1 ms | 0.1 ms |
| Second open of the same file | 64 ms | 70 ms |

These reproduce the office probe's stat, open and `fstat` figures, but not its 0.1 ms reopen: a
second open after closing costs about two round trips here.

**Part B**, second half, 141 `.ndax` files: first round 243 ms before against 239 ms after (median),
second round 241 ms against 240 ms; 2 read requests per header (20 checked) and every result matched.
As on the office link, no measurable time saving.

**Part C**, the one `.xlsx` among the 283 sources, four alternating rounds: 646 ms for the first,
cold read (pre-130 calls), then 165 ms before against 101–103 ms after once warm. The saving matches
one avoided reopen (about 64 ms). One workbook is an indication, not a measurement of Part C across
a folder.
