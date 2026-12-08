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
