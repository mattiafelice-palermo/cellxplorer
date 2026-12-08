# 130 — Faster network reads: review

Spec: [130](../130-faster-network-reads.md).

Independent reviews of `main...feature/faster-network-reads`, given the diff range and the spec
only. Each finding was checked against the code before it was fixed.

## Round 1 (2026-12-08, at `43ffd8c4`)

The reviewer ran the focused tests (26 pass, C-1 counts as in the spec table) and two throwaway
fuzzers comparing the pre-130 and the new readers on result, exception type and message:
2,300 corrupted or truncated `.ndax` archives (golden, synthetic, ZIP64) and 600 corrupted
workbooks through `index_workbook` and `inspect_fact`, metadata on and off. 0 mismatches outside
finding 3, every handle closed. Verdict: the production reader changes look correct.

| # | Severity | Finding | Outcome |
|---|---|---|---|
| 1 | Medium | The benchmark printed source and staging paths on stderr: `parsing.read_header_metadata` logs `metadata read failed for <path>` and nothing turned logging off. The test checked stdout and the JSON only, with no failing source. | Fixed. `main()` calls `logging.disable(logging.CRITICAL)`. New test `test_failing_sources_are_counted_and_never_named_on_any_stream` (a truncated `.ndax`, a workbook whose metadata read fails) checks stdout, stderr and the JSON; it fails without the fix, naming the leaked paths. |
| 2 | Low | One unreadable `.ndax` among the first 20 stopped the whole benchmark in the request-count loop, losing the modes already run. | Fixed. Errors are counted as `read_request_errors`; covered by the same test. |
| 3 | Low | A corrupt ZIP64 header offset of 2^63 or more raised `BadZipFile: Truncated file header` instead of the buffered reader's `ValueError: cannot fit 'int' into an offset-sized integer`: `ReadThroughFile.seek` accepted any non-negative position. | Fixed. `seek` lets the open handle judge the target (a local file-pointer move, no request) and turns the raw handle's `OverflowError` into the buffered reader's `ValueError`. Three ZIP64 cases added to `test_corrupt_and_truncated_archives_raise_what_they_raised_before`. |
| 4 | Low | Long sequential reads copied quadratically: `_store` merged touching chunks, rebuilding everything held on every fetch (64 MB in 16 KiB reads: 2.28 s against 0.015 s buffered). Not hit by today's bounded indexing reads. | Fixed. Only overlapping fetches merge; touching chunks stay apart and `_assemble` joins across them (the reviewer's script now takes 0.084 s). `test_sequential_misses_grow_the_fetch` asserts one chunk per request and a read spanning chunks. The spec's memory sentence was corrected. |
| 5 | Low | The spec said the file check is "15% over the median of the four warm ceilings (10.8 s)"; the median is 10.26 s, so 23%. | Fixed in the spec. The conclusion (rule not met) is unchanged. |
| 6 | Low/nit | The source guard called `Path.resolve()` on every source, which on Windows opens each file, warming the share before the "cold" runs. | Fixed. Per-source checks compare the absolute path as text (`resolve=False`); the folder and the data root still resolve. |
| 7 | Nit | The open/stat/`fstat` costs in the docs came from an uncommitted probe, while the doc pointed at a script that did not measure them. | Fixed. New `file-costs` mode times stat, first open, `fstat` of the handle, close and reopen per file; the spec and the knowledge doc say the quoted figures came from an ad hoc probe. |
| 8 | Nit | Part B's real-share check used the new script's `ndax-headers` mode, not `benchmark_index_headers.py` as the spec's Verification names; and "read once each" was inexact (round 1 rereads each file, untimed, to compare results). | Fixed in the spec and the script's docstring, with the reason (the two readers alternate within one run, so both see the same link state). |
| 9 | Nit | `--json` could write into the source folder; the C-1 count test prints its table. | `--json` inside a source folder is refused (new test). The printed table is kept: it is the C-1 evidence the spec asks for. |

Nothing above low severity remains after round 1, apart from finding 1, which is fixed.

## Round 2 (2026-12-08, at `f72a5682`)

The reviewer checked the round-1 fixes and the whole diff again: the four focused modules (28 tests)
pass, a new `.ndax` fuzzer compared 4,000 mutated archives against a plain `ZipFile(path)` reference
(only finding 1 differed), and the workbook fuzzer ran with a new seed (400 workbooks, metadata on
and off, 0 mismatches). Verdict: nothing above low severity. The low findings were fixed anyway.

| # | Severity | Finding | Outcome |
|---|---|---|---|
| 1 | Low | Round-1 finding 3 only partly fixed: a read at a position past the end returned `b""` without asking the OS, while the buffered reader's 128 KiB read there fails with `OSError` 22 when the position cannot hold it (a corrupt ZIP64 offset between about 2^63 − 128 KiB and 2^63). In a Maccor-shaped workbook this turned a retried `pending` fact into a sticky `unsupported` one. | Fixed. A read strictly past the end asks the handle as a buffered read would; reads at the end stay free, so valid archives cost no extra request. Two cases (2^63 − 1, 2^63 − 4096) added; they fail without the fix. The reviewer's 12 `.ndax` offsets and 32 workbook cases now all match the pre-130 reader. |
| 2 | Low | `--json` could write into a real data root. | Fixed: the report path goes through the real-data-root guard; test added. |
| 3 | Low | The spec said Part C's saving is "about 0.2 s" per avoided first open, but Part C removes reopens, and no workbook run on the share was recorded. | Measured on the VPN run: a reopen costs about 64 ms, and the one workbook among the sources took 165 ms before against 101–103 ms after once warm. Spec reworded. |
| 4 | Low/nit | The shared workbook kept every fetched byte until the block ended; a `record` header without shared strings reads the whole shared-string table (8.4 MB held for an 8.4 MB workbook). | Fixed. `ReadThroughFile(max_held_bytes=...)` drops all but the file's tail before a read that would exceed the budget; the shared workbook uses 4 MiB (`WORKBOOK_MAX_HELD_BYTES`). The reviewer's workbook now holds 386 KB at close with the same results. Tests for the reader and for the workbook path (results unchanged, peak within the budget). |
| 5 | Nit | Doc inconsistencies: round-1 row 7 claimed the knowledge doc named the probe; "Windows caches the handle" stated as fact; round-trip ranges differed. | Fixed. The knowledge doc now quotes the committed `file-costs` figures from the VPN run; the uncommitted probe's 0.1 ms reopen was not reproduced (64 ms measured) and is reported as such. |
| 6 | Nit | `file-costs` always ran stat before open, after `main()` had stat-ed every source. | The mode alternates stat-first and open-first per file and documents the earlier size stats (run it on enough files that they are older than the SMB client's file-information cache). |
| 7 | Nit | `logging.disable` does not silence the `warnings` module (zipfile's overlapped-entries warning names members and local code paths). | Fixed: the benchmark ignores warnings too. |

Nothing above low severity remains after round 2.

## Round 3 (2026-12-08, at `ff7d52a9`, the round-2 code only)

The reviewer confirmed the two new ZIP64 cases fail without the fix, that valid `.ndax` files and
workbooks never read at or past their end (no extra requests), that eviction never returned wrong
data (51,232 random reads, seeks and prefetches over 300 files, budgets 0 to 4 MiB) and that workbook
results match the pre-130 calls under any budget (16 corpus workbooks and synthetic 4.3 MB and
10.7 MB, 3,000-member workbooks). Verdict: nothing above low severity.

| # | Severity | Finding | Outcome |
|---|---|---|---|
| 1 | Low | The workbook memory test could not fail: its workbook was smaller than the asserted bound. | Fixed. The table is larger than the bound; with eviction disabled the test now fails. |
| 2 | Low, latent | Eviction dropped the chunk being read, so a budget below about one sequential fetch refetched on every read (594 requests for a 4.3 MB table at 64 KiB). Mild at the 4 MiB budget. | Fixed. Eviction keeps the file's tail and the chunk holding the read position; the 64 KiB case now takes 11 requests. Test bounds now count the kept chunk. |
| 3 | Nit | A read past the end matched the buffered reader's first raw read only up to 128 KiB (`read()` uses `readall()`, larger reads a whole number of blocks). Not reachable through zipfile. | Fixed: the same first raw read as the buffered reader. The reviewer's 1,520 position/size combinations now all match. |
| 4 | Nit | The report-path guard compared unresolved text, missing short-name spellings of a data root. | Fixed: the report path is resolved (it is local, so this warms no share). |

Nothing above low severity remains after round 3.
