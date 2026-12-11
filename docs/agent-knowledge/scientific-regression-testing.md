# Scientific regression testing

CellXplorer uses two complementary backend test layers:

1. **Synthetic unit tests** — fast, focused checks for formulas, protocol recognition, edge cases,
   and aggregation rules (`tests/test_dcir.py`, `tests/test_chargeability.py`,
   `tests/test_rate_capability.py`, `tests/test_analysis_engine.py`, …).
2. **Golden analysis corpus** — four committed full Neware binaries exercised through production
   parsing, cache construction, and analysis services (`tests/test_golden_analysis.py`).

Golden tests detect unintended changes across the full scientific pipeline. They do **not** replace
synthetic tests and must not be loosened to hide missing `CALC_VERSION` bumps.

## Locked four-source corpus

| Role | Fixture key | Typical analysis origin |
|---|---|---|
| Cycles / Time-Capacity / Steps | `cycles_time_steps` | Test analysis (~193-cycle `.ndax`) |
| DCIR | `dcir` | DCIR test |
| Chargeability | `chargeability` | Chargeability test |
| Rate capability | `rate_capability` | Chargeability test (Rate capability saved plot) |

Sources are complete binaries under `tests/fixtures/golden_analysis/sources/`. Expected JSON stores
stable scientific projections only — never PNG/SVG/Plotly layout.

For Rate Capability, the projection omits only `cells[*].recognition_evidence`,
which supplies contextual-help observations and has focused evidence/copy tests.
Family match status, detected blocks, rates, capacities, comparisons and all
other scientific keys remain in the projection. Adding help evidence requires
neither an expected-output refresh nor a numerical-tolerance change.

## File contract

- `manifest.json` — schema version, source checksums, fixture entities, case list, tolerances.
- `specs/<case>.json` — standalone analysis specs using fixture cell IDs.
- `expected/<case>.json` — scientific projections whose approval state is recorded in
  `approval.md`.
- `approval.md` — manual checkpoint status; it must remain pending until the user explicitly
  approves the scientific and privacy evidence.

Normal test runs verify checksums, parse each unique source once, and compare projections with
`relative_tolerance=1e-7`, `absolute_tolerance=1e-9`.

`scripts/verify_golden_approval_checkpoints.py` is a separate fail-closed approval aid. Every
mandatory checkpoint exposes one top-level `match` boolean, and the command fails when any
checkpoint is absent or false. `tests/test_golden_approval_checkpoints.py` mutates each
checkpoint's expected input (CE and EE separately) to keep that failure path covered.

## Updating goldens after an intentional scientific change

1. Make the code change (and bump `CALC_VERSION` or the relevant result schema when required).
2. Confirm `tests.test_golden_analysis` fails first.
3. Export a candidate with `scripts/build_golden_analysis_corpus.py export`.
4. Review numerical diffs and complete `approval.md` checkpoints.
5. Copy the reviewed candidate into `tests/fixtures/golden_analysis/` and commit.

Preflight and normal tests never regenerate expected output automatically.

## Privacy and integrity

- Verify SHA-256 before parsing every source.
- Do not trim or rewrite committed binaries.
- Use generic fixture cell names; keep only scalar metadata required for calculations in the manifest.
- Do not commit the user's SQLite database or live cache directory.
- Generate privacy evidence with `inspect-privacy --output <tmp-path>`. The report contains every
  flattened leaf returned by `parsing.read_header_metadata`, including fields with unexpected
  names. Keep the report outside the repository because it can contain embedded internal paths,
  experiment labels, creator fields, and other sensitive metadata.
- Keyword/value hits are only a convenience index. Human privacy approval applies to the complete
  flattened field list, not only those hits.

## Runtime rule

The harness creates an isolated `CELLXPLORER_DATA` root, builds caches through production
`scanner.parse_file` / `calc.per_cycle`, and parses each unique source hash at most once per test
module run.

## Private difficult-source corpus

The ignored `.local-regression/parser-corpus/` archive preserves checksum-verified
shared MPR originals and explicit frozen scientific expectations. After changing
parsing, caching, stitching, import previews or scientific transforms, run
`python scripts/parser_regression_corpus.py verify` when the archive is available,
in addition to canonical preflight. Verification must not refresh expectations.
Missing private inputs are an explicit verification boundary, not a passing test.
See [private corpus workflow](../private-parser-regression-corpus.md) for immutable
registration, independent baseline review and snapshot controls. Synthetic public
tests remain independent of private files.


GCPL capacity regressions should compare canonical phase endpoints against sums
of the signed instrument increments for each executed phase. A valid voltage
curve and monotone cumulative counter can coexist with a stale first-row baseline.
When correcting mass units, check absolute and mass-normalized curves independently
before accepting changes to frozen Time/Capacity hashes.

## Windows verification paths

Canonical preflight nests per-module data directories below its temporary root.
Raw cache publication also adds the full content hash, parser identity and a
unique candidate suffix. A Windows `FileNotFoundError` at `os.replace` can
therefore be a pathname at or above the legacy 260-character limit, even when
the parent exists and focused tests pass. Inspect the full destination length,
then rerun unchanged checks with `TEMP` and `TMP` pointing to a short existing
writable disposable directory. Do not change scientific tolerances or deadlines
to work around test-environment paths.

Hosted Windows TEMP can use an 8.3 user-directory alias such as `RUNNER~1`.
Source registration resolves existing source paths to their canonical spelling.
Tests asserting persisted import locations must capture `Path.resolve()` while
the temporary source still exists, before cleanup removes the path needed to
expand the alias. Raw temporary-path text can differ from the stored path while
referring to exactly the same directory; do not change application path handling
to satisfy that textual mismatch.

## Continued-cell plots with native BioLogic clocks

A saved analysis can pin an exploratory source even after a newer parser verifies the file.
MB and exploratory native timestamps remain available in each raw source. For a continued
Cell, prepare the display clock in acquisition order across complete sources before selecting
cycles or sampling. Each subsequent source starts at the preceding endpoint. The chart
preserves forward intervals inside a source and breaks at native acquisition resets.
File boundaries with unknown downtime share an elapsed endpoint. The per-cycle step-clock
index alone cannot give the duration of these acquisitions or their unmatched tails.

A verified recording can also have an uncounted tail or a short uncounted source
between two counted runs. Stitched cycle zero is shared by all such rows. Use
source position and record index to check the identity of the last plotted
sample. A plausible endpoint time or a correct total row count can conceal
an earlier sample occupying the last position.

For BioLogic imports, exercise an OCV followed by a GCPL carrying both recorded
masses. The new Cell's normalization default is the first unit-labelled
characteristic mass. Existing Cell metadata and explicit overrides keep their
precedence. Verify detected cycle summaries against measured phase pairs on
both sides of a restart. Linked EC-Lab techniques can share a clock origin
(timestamp minus acquisition elapsed time), while a relaunched program can
establish a new one. A half-cycle cannot complete across two known origins.

For the standard Cycles analysis of a mixed continued Cell, compare each run
with its standalone result. Runs with programmed cycles retain their summaries
and energy evidence. A separate run without any programmed cycle can contribute
charge-followed-by-discharge pairs. Confirm dense numbering, source positions
and cumulative quantities across the join. A new technique file on the same
acquisition clock is insufficient evidence of a restart.

Time / capacity must resolve the same cycle labels before it selects raw
records. Its ordinary row-group index contains programmed labels only. Check
both compact display and full export against the first complete pair after
the restart, and verify that the navigation limit covers the whole Cell.

Source limitations belong in the analysis disclosure outside the graph.
The live Plotly layout carries relevant source notes as metadata so an image
export can add a caption below the axes. Verify both paths with an older MPR
cache as well as structured warnings from newly parsed data.

## Time/Capacity reference plots

`tests/test_time_capacity_reference.py` exercises the retained Neware recordings on every
preflight. It includes the local MPR and Maccor collections when installed. The MPR matrix
checks retained copies against manifest hashes and exercises each unique recording using
its registered read mode. The Maccor matrix includes stop-only and unsupported exports and
the separate large-file reference. The HTML contains private filenames and measured data.
Keep the generated report local.

Run `python scripts/verify_time_capacity_reference.py --output .local-regression/time-capacity-report/reference.html`
for a standalone report. The local `.local-regression/time-capacity/cell-41/manifest.json`
registers the six ordered originals (filename and SHA-256) and the frozen endpoints for
cycles 22 and 51. A normal preflight includes the individual files and the continued Cell
when that fixture is installed. A one-off chain can be supplied with `--chain` or the
`CELLXPLORER_REFERENCE_CHAIN` JSON array of ordered paths. Set `CELLXPLORER_REFERENCE_REPORT`
to request the full-original HTML path during preflight. Without it the tests use
`--routine` and disposable JSON. Both outputs contain private source information.
Only `--timings` produces an anonymous summary, indexed by one-based manifest order.

### Routine reference selection (134.2)

- Check the original file against the manifest and register its actual header. On an
  input cache miss validate the full canonical frame, then keep the prefix through
  the last row of the 30th completed cycle. Keep intervening incomplete and neutral
  readings. Shorter or uncounted recordings retain all rows. Never infer completion
  from the maximum label. Keep unsupported and stop-only sources on the original path.
- In the JSON, `hashes[i]` identifies `sources[i]` in Cell order. `end` is the exclusive
  original row offset. Original source cycle labels and record indices survive.
  For dense native Maccor inputs (at least 200,000 rows and 30 completed cycles),
  retain both sides of step, status, polarity, gap, counter reset and validity changes
  and voltage/current extrema in 2,048 acquisition buckets. Check signed balance,
  throughput and half-cycle inventory against the original at every retained row.
  This guards overlap and shading. Use full originals to verify all individual readings.
- A view's `window` contains actual paired Cell labels and `selected` the inspected
  first, middle and last labels. Extra inferred pairs are sampled in order including
  those three anchors. The six-file continuation needs the complete prefix to compute
  history and pairing across sources. Its routine window is 22–51 after stitching.
  Preserve the independent frozen endpoints at both boundaries.
- Compare routine golden projections to approved full arrays at the same labels,
  including normalization, phase, derivative, pulse and rate results. Keep full
  comparisons for end-of-life metrics, late DCIR pulses, rate blocks beyond 30,
  source dimensions and parser counts. Profilers, corpus generation, incremental
  builds and approval scripts still default to original files.

For each pairing, independently walk the raw time and capacity columns in a full export
to find charge endpoints. Check the plotted coordinates, including sparse windows, actual
negative endpoints and unavailable anchors. When a programmed cycle has several reversals
or an uncounted half requires its own origin, compare individual acquisition rows. Compare
the production renderer's colours, opacity and export values on the same retained readings.
An unphased MPR retains its acquisition clock in the recorded-time views. Assert that both
overlap modes produce missing coordinates for neutral or unverified rows, even when there are
no measured halves anywhere in the selection. Check this before testing endpoints to avoid
passing a continuous timeline vacuously. In the report, sample voltage extrema separately on
each side of a missing coordinate, missing voltage or acquisition break.

To include examples from the running application's PNG button, pass `--plot-exports manifest.json`
or set `CELLXPLORER_REFERENCE_PNG_MANIFEST`. The manifest records the app `version`, then
`groups` with a `title`, `note` and `figures`. Each figure has a relative `file`, its `sha256`,
the ordered source hashes in `sources`, a `title` and a `caption`. Capture empty states as JPEG
interface screenshots. The report checks file identity and embeds the original image bytes.
