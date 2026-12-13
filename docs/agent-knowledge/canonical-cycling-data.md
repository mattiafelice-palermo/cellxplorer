# Canonical cycling data contract (Spec 040.1)

CellXplorer's raw cycling representation was, until Spec 040, an implicit
Neware-shaped structure owned by whichever parser happened to produce it. This
document is the durable, plain-language half of that contract; the
enforceable half is `backend/app/services/canonical_cycling.py`
(`REQUIRED_CYCLING_COLUMNS`, `STANDARD_OPTIONAL_COLUMNS`,
`validate_raw_timeseries`). Read both together — this file explains *why*,
the module enforces *what*.

Scope note: this child (040.1) only writes the contract, documentation, and a
structural validator. It does not touch parser dispatch (040.2), per-source
cache/provenance identity (040.3), or actual multi-voltage data flow (040.4).

## 1. Why the model is intentionally Neware-like

CellXplorer's existing Neware-derived representation — cycle, programmed
step, executed step, status, step-relative time, signed current, voltage,
capacity/energy counters, timestamp — is already a sound, well-understood
model of battery cycling. Parent 040's locked design principle is that new
source formats *adapt into* this model; CellXplorer does not become a union
of every vendor's native schema. The goal of this child is narrower than a
redesign: give the existing meanings an explicit name and a testable
boundary, without changing what any of them mean or how any existing source
is parsed.

## 2. Programmed `step_index` versus executed `step`

- `step_index` is the **programmed protocol step identity** — which declared
  operation/sequence a row belongs to. A looped protocol (e.g. "repeat steps
  2-4 ten times") reuses the same `step_index` on every pass.
- `step` is the **executed step occurrence identity** — one concrete
  execution block. Each pass through a looped `step_index` gets its own,
  distinct `step` value.

The relationship is one-directional: many `step` values may legitimately
share one `step_index` (normal looping), but one `step` value must never map
to more than one `step_index` — that would mean two different programmed
operations were merged into a single execution block, which is not
representable under the current model. The validator enforces exactly this
one-directional constraint and nothing more; it does not reconstruct
execution boundaries itself. That reconstruction is each adapter's job (see
`neware_excel.py`'s boundary detection in `_frame_from_fast_columns`/
`_parse_records`, keyed on cycle/step_index/status/time_s discontinuities),
because doing it generically in the validator would require the validator to
understand vendor-specific execution semantics it deliberately does not own.

`step_blocks.py` builds on both identities: it groups by `step_index` (or
falls back to `step`) to isolate "every occurrence of this programmed
segment" for its per-block aggregation.

## 3. `time_s` versus `total_time_s`

- `time_s` is **seconds elapsed since the current executed `step` began**. It
  resets to (approximately) zero at every `step` boundary. `calc.per_cycle`
  and `step_blocks.py` both rely on this: they take `max(time_s)` per
  `(cycle, step)` and sum across steps, which only produces a correct
  duration because `time_s` is step-relative, not whole-source elapsed time.
- `total_time_s` is **seconds elapsed since source acquisition began** — an
  auxiliary, standard-optional column. It is monotonically non-decreasing
  (within tiny floating-point tolerance) in normal acquisition order. No
  current scientific calculation reads it; it exists for provenance/display
  and so that a future consumer has a whole-source elapsed axis without
  reconstructing it from per-step `time_s` and step boundaries.

Neither column is redefined by this child. The Excel parser's "record clock"
dialect (see `docs/neware-excel-variant-findings.md` and point 8 below) only
changes *how* `time_s`/`total_time_s` are computed from the source workbook,
never *what they mean*: `time_s` stays step-relative in both dialects.

The binary Neware parser currently never emits `total_time_s` at all — it is
not in `parsing.RAW_COLUMNS`. This is expected: `total_time_s` is
standard-optional, and the validator only checks it when present.

## 4. Current sign convention (verified from current data/tests)

**Positive `current_ma` means charge; negative means discharge.** This was
measured, not assumed, against real production output:

```text
$ python parsing.parse_timeseries(".../cycles_time_steps.ndax") ; groupby(status)["current_ma"]
status                          mean       min          max
CCCV_Chg                  19.248884     2.486   146.210007
CC_Chg                     3.681311     2.496    75.903000
CC_DChg                  -15.918737   -75.903    -2.498000
Rest                        0.000000     0.000     0.000000
```

Source: `tests/fixtures/golden_analysis/sources/cycles_time_steps.ndax`,
parsed through the real production path
(`backend/app/services/parsing.parse_timeseries` → binary Neware /
`NewareNDA.read`). Every `Chg`-phase status is positive, every `DChg`-phase
status is negative, `Rest` is zero. The same convention was independently
confirmed against a synthetic structured-Excel workbook parsed through
`neware_excel.parse_timeseries` (`CC_Chg` → `+1.0 mA`, `CC_DChg` → `-1.0
mA`), and matches the sign convention already assumed by
`tests/test_calc_and_cache.py`'s existing CV-detection fixtures (e.g.
`test_a_cycle_with_no_cv_at_all_is_zero`, which uses `current_ma: [100.0,
-100.0]` for `["CC_Chg", "CC_DChg"]`).

This convention is now locked for every future adapter: an adapter whose
vendor-native sign convention differs must normalize to CellXplorer's
positive-is-charge convention before its output reaches canonical validation
or scientific code. `validate_raw_timeseries` deliberately does **not**
enforce this sign/phase relationship — checking it would require inferring
charge/discharge from current, which the spec's validation boundary
explicitly forbids the validator from doing. The convention is documented and
tested here, and left to `status`-phase classification (`calc.py`'s
`is_chg`/`is_dchg` masks) rather than being re-derived from `current_ma`.

## 5. Primary voltage and multi-voltage electrode potentials (Spec 040.4)

`voltage_v` is the primary, compatibility voltage used by every existing
CellXplorer analysis (Cycles, Time/Capacity, DCIR, Chargeability, Rate
Capability) unless a future reviewed feature explicitly opts into another
channel. For ordinary two-electrode data, `voltage_v` is simply the measured
cell voltage. This does not change with 040.4: every existing analysis still
reads `voltage_v` and only `voltage_v`, and the default Time/Capacity voltage
quantity is still `voltage_v`.

`working_potential_v` and `counter_potential_v` are the canonical names for a
source's synchronized electrode potentials versus a reference. The BioLogic
GCPL adapter (Spec 041.3, revision `gcpl12`) exposes these roles in bounded header
metadata when the bounded Ewe/Ece layout is present. It computes the
signed primary cell voltage as `working_potential_v - counter_potential_v`,
preserves the source roles, and exposes a measured Ewe-labelled primary when a
registry-resolved Ece-omitted two-electrode layout independently verifies that
source. The current MPR reader resolves ordinary encoded IDs through the Spec 051
100-entry storage registry, derives and validates each source's actual record stride,
and requires the GCPL adapter's required storage bases. The observed 16-ID/53-byte
layout remains the baseline; registry-resolved optional and extended layouts are also
safe when their declared widths match, while unknown widths fail closed unless they
form a trailing opaque suffix. It does not fabricate either auxiliary channel when
the source does not establish it. The end-to-end path
remains canonical raw frame → Parquet cache → selective raw load →
`stitch_raw` → Time/Capacity API/UI/export/saved-plot/portable path.

GCPL settings interpretation is selected through an explicit technique-profile registry. The
primary `0x77` profile stores signed `Is` and accepts only sign selector `0` (`+1`); the compatible
`0x04` profile stores a non-negative `Is` magnitude and accepts selector `0` (`+1`) or `1` (`-1`).
The resolved selector is recorded in raw settings metadata and is applied only to declared settings
current; source data records retain their own signed current field. Unknown technique, selector,
or parameter-layout combinations remain unsupported, so future variants add a bounded profile rather
than weakening the common decoder. The `0x04` profile also owns the validated one-record-late `Ns`
flag policy, latched counter-increment-after-loop-wrap policy, and delayed active-to-Rest capacity
boundary policy observed in that source family; arbitrary flag timing or boundary transfer remains
fail-closed.

`validate_raw_timeseries` applies the same numeric-column contract to them as
`voltage_v` (finite, non-malformed) if a source happens to populate them —
this was already true before 040.4 and is unchanged.

### Voltage-role capability vocabulary

`canonical_cycling.voltage_capabilities(...)` (Spec 040.4) is the one bounded,
pure representation of what a source says about its voltage channels:

```python
{
  "capabilities": {"primary_voltage": True, "working_potential": bool, "counter_potential": bool},
  "voltage_roles": {"voltage_v": "cell", ...only-present channels...},
  "reference_electrode": str | None,   # never fabricated
  "voltage_v_derived": bool,           # True only if an adapter computed voltage_v = working - counter
}
```

`parsing.read_header_metadata` calls it with no arguments for legacy formats;
the BioLogic adapter supplies its verified source roles explicitly. This is a
static, format-level fact about each adapter contract, not a per-file probe.
`canonical_cycling.VOLTAGE_QUANTITIES` (`"voltage"`,
`"working_potential"`, `"counter_potential"` → `voltage_v`,
`working_potential_v`, `counter_potential_v`) is the stable internal quantity
ID vocabulary the Time/Capacity API and saved-plot settings use;
`DEFAULT_VOLTAGE_QUANTITY` is `"voltage"`.

### Time/Capacity availability rule (locked by 040.4)

`analysis_engine.compute_time_capacity` reports **per-selection, data-driven**
availability (`result["voltage_channels"][quantity]["available"]`) — computed
from whether the requested column actually has any finite value anywhere in
the current selection's stitched raw frame, never from a static per-format
declaration. The mixed-sample rule this child chose and locked with tests
(`tests/test_analysis_engine.py::MultiVoltageTimeCapacityTests
::test_mixed_selection_omits_per_cell_rather_than_disabling_whole_quantity`):
when some selected cells have the requested channel and others do not, the
cells without it get an **omitted (all-`None`) trace** — exactly how this
architecture already treats any other cell whose raw frame is missing a
requested column — rather than the whole quantity being marked unavailable
for the entire selection. A cell requesting a channel it does not have never
receives a fabricated value or a silent substitution of `voltage_v`.

### Derivatives stay primary-voltage only

`_derivative_curve` (dQ/dV, dV/dQ) reads `frame["voltage_v"]` directly and
unconditionally — it was never routed through the selected Y channel, so
040.4 made no change to it. The Time/Capacity `voltage_channel` setting only
affects the voltage/current plot; derivative views always compute from
primary voltage regardless of the selected channel
(`tests/test_analysis_engine.py::MultiVoltageTimeCapacityTests
::test_derivative_view_stays_restricted_to_primary_voltage` proves this by
showing the derivative trace is identical between the default channel and an
electrode-potential selection). The frontend only exposes the voltage-channel
selector inside the voltage/current plot mode for the same reason.

## 6. Capacity/energy reset semantics

`charge_capacity_mah`, `discharge_capacity_mah`, `charge_energy_mwh`, and
`discharge_energy_mwh` are accumulated counters that **may legitimately reset
to zero at every executed `step` boundary** (this is how Neware's own
counters behave, and `neware_excel.py`'s reconstructed energy counters follow
the same convention deliberately). `calc.per_cycle` and `step_blocks.py`
already handle this correctly by summing each step's own `(max - min)` delta
rather than taking a per-cycle maximum — see the `phase_total`/
`_sum_step_capacity` docstrings in `calc.py`/`step_blocks.py` for the
regression this fixed (Spec 003).

Because of this, `validate_raw_timeseries` intentionally does **not** require
these columns to be monotonic across a whole cycle — that would reject
perfectly valid data. It only checks that present values are numeric, finite,
and non-negative (a capacity/energy counter can never sensibly go below
zero). It never sums, integrates, or reconstructs these values itself.

## 7. Adapter versus downstream scientific ownership

The boundary is deliberately narrow:

- **Adapters** (`neware_excel.py`, binary dispatch in `parsing.py`, and any
  future format adapter) own: recognizing the source format, reconstructing
  `step`/`cycle`/`status` from vendor-native fields, normalizing vendor
  status strings into CellXplorer's status vocabulary (point 3 below still
  applies — no arbitrary vendor string reaches downstream code), and
  normalizing sign conventions to point 4 above.
- **`canonical_cycling.validate_raw_timeseries`** owns: asserting that
  whatever the adapter produced is structurally safe — required columns
  present, identifiers unique/numeric/finite, no scientifically impossible
  values (negative elapsed time, negative capacity counter, a `step` that
  spans two `step_index` values). It never mutates the frame, never
  reorders it, never fills in missing values, and performs no file I/O.
- **`calc.py`/`step_blocks.py`/`stitch.py`** own: the actual scientific
  aggregation (per-cycle/per-block totals, dense cycle-label stitching
  across sources). They consume validated canonical data; they do not
  re-validate it.

If a check would require inferring, reconstructing, or computing a value
(charge/discharge from current sign, executed-step boundaries, integrated
capacity, a fabricated timestamp), it belongs to the adapter or to scientific
code — never to the validator.

### BioLogic GCPL cycle convention (Spec 041 / 051.1)

The verified BioLogic GCPL MPR layout may provide no separate full-cycle column. Raw rows retain a
source-local storage cycle label so curves remain selectable and plottable, but per-cycle summaries
count only labels containing both active charge and discharge directions. Zero-current Rest/OCV
blocks are neutral: they do not satisfy either direction and never advance cycle identity. Cycle
identity is resolved in descending strength: an explicit decoded cycle field, a validated declared top-level
loop whose observed `Ns` progression returns only from its control step to its loop start, a
bounded execution-evidenced loop for sources with no usable loop fields, or one bounded
non-repeating active episode assigned source-local storage cycle 1. The execution-evidenced path requires
decoded settings, one contiguous observed body, exactly one unique backward edge establishing
`control_step -> loop_start_step`, a first body row at the inferred start, forward-only progression
inside that body, and resolved charge/discharge semantics. Each completed loop iteration needs
evidence of charge and discharge. An ambiguous return, branch
or invalid loop declaration leaves the measured trajectory available. Adapter `gcpl21` records
`unresolved_biologic_cycles`, uses a positive storage label, and sets `cycle_complete=False`. Its
Time/Capacity trace uses the recorded elapsed clock. The combined preview must respect this
verdict even if the current changes sign several times.

GCPL validates current, step-local capacity and cycle assignment separately after shared layout,
settings, clock and instrument checks. A missing CV current stays null in `current_ma`; its
display-only reconstruction lives in a separate column (see the next subsection). Agreeing signed capacity
increments and counter changes can establish polarity without estimating current. Unverified
step attribution withholds step capacity and splits the trace at ambiguous execution boundaries.
A failed capacity check sets both capacity columns to null and `capacity_verified=False`. The
cycle summary can still report a verified cycle, with null capacities and efficiency. Per-quantity
reasons travel with the raw frame and the cache's parser diagnostics. Test both directions of
independence through registration, cached summaries and the actual Time/Capacity trace in
`tests/test_biologic_closure.py`.

### Derived CV current (Spec 131 Part A)

In a GCPL constant-voltage hold the MPR has no current column: ID-5 holds the voltage set point, so
`current_ma` stays NaN. Adapter `gcpl23` adds `derived_cv_current_ma`
(`canonical_cycling.DERIVED_CV_CURRENT_COLUMN`) only when at least one value exists:
`3600 * raw_dq_mAh[i] / (total_time_s[i] - total_time_s[i-1])`, assigned to the interval's ending
record, at the f8 clock's own precision (real holds end with ~0.0002 s intervals; they are kept).
`biologic_gcpl.derived_cv_current_ma` emits a value only when both endpoints are potentiostatic rows
of one executed block whose status is a verified `CV_Chg`/`CCCV_Chg`/`CCCV_DChg`, the ending row has
no recorded current, `dq` is finite and agrees with the block's direction, and elapsed time is
positive. The CC-to-CV transition record, rests, step changes, a source's first record, ambiguous
acquisition breaks and records next to a replay omission get no value. A block whose CV increments
fail `_phase_direction`'s counter check is `Unverified`, so it derives nothing (conservative).

The value is display and export only. Nothing but the Time/Capacity voltage/current view reads the
column: `calc`, step blocks, DCIR, Chargeability, Rate capability, charge balance, cycle detection and
`mcp_raw_data` (explicit column list) ignore it, and the golden results are unchanged. It travels as:
raw Parquet (keyed by parser identity) → `time_capacity_path` projection (`TIME_CAPACITY_OPTIONAL_COLUMNS`
and the compact voltage/current request list) → `stitch_raw` (per-source NaN outside) → both trace
builders (`analysis_engine.compute_time_capacity` serial/figure path and
`time_capacity_workers` compact/refinement path) as the optional row-aligned trace key
`derived_cv_current_ma` → `TimeCapacityPlotCard.tsx` (its own series on the current panel, named
"… · CV current, interval average from ΔQ/Δt", drawn with the sample's resolved current
appearance: dash, width and markers like the recorded current) → `timeCapacityDataExport.ts`
and `time_capacity_workers._time_capacity_export_columns` (a separate column beside recorded current)
→ `mcp_time_capacity` (`derived_cv_current` per series plus `y.derived_cv_current` with label and
origin, and a note) → `mcp_exports`. Zero-cycle Cells work because GCPL rows with unresolved cycles
are display-only cycle-0 rows that every Time/Capacity read keeps. A zoomed window inside one hold
carries only derived values (all recorded current is NaN), so the frontend's current-series check
accepts derived values too. Display decimation adds `analysis_engine.time_capacity_cv_hold_rows`:
each hold's final row and the gap row after it, plus run starts while they fit, all within an
eighth of the point budget (review M4); with more holds than fit, an even spread of hold ends is
kept and a zoomed window refines to all of them. A figure or export window
(`display_x_range`) applies the share to its own holds (`time_capacity_window_cv_hold_rows`).
`time_capacity_cv_hold_separators` then adds the
gap row after any kept hold whose next kept row is in another hold, so two holds are never joined.
The derived array is also an envelope series, which keeps a rebound after the taper. The MCP
values (`mcp_time_capacity.downsample_with_hold_ends`) give hold ends at most half of a series'
points, the rest to the unchanged envelope, and report `cv_hold_ends` with a note when not every
hold end fits (review M3); each current panel keeps its derived values on its own (a C-rate
panel with no nominal capacity has none while an mA panel does). The reusable navigation arrays (`time_capacity_reusable`) do not carry the column,
so sources with it stay on the indexed reader: in practice every GCPL source with a verified CV
hold (nearly every BioLogic GCPL Cell with a CCCV charge). Adding it would need a format bump and
the hold-row decimation in the reusable path. Refinement merges pad the optional array with nulls.

Cache invalidation is a parser-identity bump (`gcpl22` → `gcpl23`), not `CALC_VERSION`: the raw
Parquet is keyed by parser identity only, and a `CALC_VERSION` bump reuses the cached raw file
(`cache._build_verified`), so it could never add an adapter column. Saved analyses pinned to the
older identity keep their old view until recomputed. An unpinned render with no `gcpl23` cache
yet reads the registered `gcpl22` cache (`reader_identity.usable_parser_identity`) when the source
is `offline`, `changed`/`changing`, on a network path (whatever its stored status), stored online
only (unless Download without asking is on), or a local file whose size or modified time moved
since its last check; only a local `online` file whose stat equals its recorded one is read again
at `gcpl23` by the render. The startup identity bring-forward (which checks the fingerprint first)
or Update from source moves the others forward. Details in `state-and-performance.md`. `scripts/compare_eclab_cv_current.py` compares
the derived values with an EC-Lab text export per hold and interval; parity with a real EC-Lab export
is pending the owner's export (its docstring names the variables and precision needed).

CP and MB share the same quantity diagnostics and unavailable-capacity representation.
CP resolves cycles from current polarity. MB excludes whole EIS executions before validating
ordinary-operation counters and half-cycle pairing. A regressing MB half-cycle or conflicting
polarities in a half-cycle suppresses cycle assignment while preserving measured curves and
independently verified step capacities. Unknown impedance layouts still fail admission.

MB capacity counters restart at every ordinary operation change, so the charge moved across the
boundary interval is not in either counter. The boundary row's own `raw_dq_mAh` is the
instrument's measured charge since the previous retained record (verified on a real file: the sum
of boundary `dq` equals the sum of the half-cycle counter changes over the same boundaries). The
adapter (`gcpl22`) carries it as `biologic_mb_boundary_dq_mah` on same-segment boundary rows only;
after an EIS exclusion or an omitted record it is NaN, and capacity limitations make the whole
column NaN. `charge_balance.trajectory` continues the balance across an MB operation change only
with that finite value whose sign matches the polarity of the operation before or after it (or a
magnitude below 1e-7 mAh). Half-cycle capacity counts it only when its sign matches the new
row's own phase. An EIS gap moves the counter by up to 2.5 mAh in real data, so it remains a real
stop. The Time/Capacity response reports the stop's drawn x as `charge_balance_incomplete.stop_x`
when it lies in the shown window (Spec 123).

A Rest block can interrupt the loop's final active sequence. Resuming the
same programmed `Ns` changes the executed block and restores its current.
The next cycle starts at the validated return to the loop start. The raw
step boundaries still govern capacity attribution on both sides of the rest.

BioLogic CP and OCV can provide useful voltage curves without a complete cycling cycle. Preserve
their source-local raw cycle labels only as Parquet row-address keys. In the stitched Time/Capacity
view, complete cycles receive positive dense global numbers; rows without a completed charge /
discharge pair use cycle `0` plus `display_only_cycle=true`. Keep those rows in Time/Capacity reads,
including when no complete cycles are selected, and identify them as uncounted curves in hover
details. Never let them advance complete-cycle numbering or enter cycle summaries. Raw labels remain
available in `source_cycle` and `display_only_source_cycles` provenance. The indexed layout records
`complete_source_cycles` alongside every observed raw source label so selective readers and full
stitch fallbacks apply the same rule.

One narrow Cell-level exception completes a BioLogic CP cycle across two adjacent sources: each
source must contain exactly one incomplete local cycle, all rows must be `biologic_cp`, each source
must have one unambiguous non-zero current polarity, and the polarities must be opposite. The
ordered pair then shares one dense global cycle and enters cycle summaries. This does not merge
same-direction CP fragments, does not cross OCV/other-source boundaries, and does not change the
preview-only contiguous-phase interpretation. It is evaluated only when at least one source has an
empty per-source cycle summary; inferred pair summaries are appended to any existing cached cycle
summaries, preserving their values and dense global ordering. The preview applies the same narrow
opposite-polarity rule before computing charge/discharge capacity summaries. The raw-cache layout
index stores a compact CP-half eligibility and polarity summary at cache build time. Cell list,
detail, and analysis-picker counts use that summary instead of loading whole raw frames; legacy
indexes fall back to a four-column projected read memoized by immutable source identity. Cycle
summaries are loaded only when an adjacent opposite-polarity pair is proven.

The decoded half-cycle field is diagnostic-only for this reconstruction. It must be a finite,
integer, non-negative value, but its starting value, parity, progression, and resets are never
converted with `floor`, parity, or another arithmetic formula and are not a sole executed-step or
cycle boundary. The inferred cycle labels are source-local, not absolute experiment numbers. A
failed row proof persists a non-canonical metadata-only capability and blocks cache-backed
scientific consumers.

The verified EGG GCPL6 family has a source-local capacity-counter quirk at an executed `Ns`
boundary: ID-211 starts the new active block at a near-zero cumulative value, and the first `dQ`
is the same short counter-origin interval. The adapter accepts only this narrow combination of a
new active `Ns`, near-zero ID-211 origin, and matching `dQ`; arbitrary non-zero capacity transfer at
a boundary remains rejected. Capacity is then normalized relative to each executed block, which
preserves the canonical per-step reset semantics without weakening the generic safety check.

The GCPL record adapter also has a separate ID-13 counter profile for one bounded source shape:
ID-211 is inert, ID-13 starts at zero and its active increments match ID-7, and one active block is
followed by a flat Rest block. A counter-only first-Rest residual up to `1e-6 mA.h` is preserved in
adapter diagnostics but assigned to neither canonical step. Other ID-13 shapes remain unsupported;
the ordinary ID-211 profile and its strict boundary policy are unchanged.

The withdrawn `bm:gcpl3:r1` identity is not treated as a reproducible historical scientific
result. On startup, the scanner performs a bounded database-only reconciliation for persisted MPR
rows at that identity, changes them to the current `bm:gcpl12:r1` metadata-only registration, and
clears their live canonical counters. The same startup pass handles pre-R8 `bm:gcpl4:r1` rows
without opening source files: stored data-header evidence proving a registry-resolved layout is
brought to the current `bm:gcpl12:r1` metadata-only identity, while missing, ambiguous, or
non-resolvable evidence clears the parser identity and marks the source as metadata-only with
`requires_reinspection=true`. Old identity-keyed caches may remain
for later forensic cleanup, but the persisted capability gate blocks saved-artifact reads and
writes, previews, recompute, warmup, and portable scientific export from consuming them. The
warmup completion boundary repeats the check so a task admitted before retirement cannot inspect
old thumbnails or record a prepared marker afterward. Live capability checks use only persisted
scalar identity/status/error fields and keep `SourceFile.header_meta` deferred; binary-layout
evidence is read only by bounded reconciliation or an actual protocol reconstruction. The same
gate applies before startup
reconciliation, so an offline or interrupted upgrade cannot briefly expose an old cache through a
pinned provenance. List/request capability checks do not reread every source, and this identity
transition does not change `CALC_VERSION`. Sources registered under the immediately prior
`bm:gcpl5:r1`, `bm:gcpl6:r1`, `bm:gcpl7:r1`, `bm:gcpl8:r1`, `bm:gcpl9:r1`, `bm:gcpl10:r1`, or
`bm:gcpl11:r1` identity are re-inspected through the current header/full-parse path
before they can use the new cycle-reconstruction capability; offline sources remain blocked until
relinked. The `gcpl12` capacity-counter profile and candidate/verified boundary is the live
contract, so a failed row proof is metadata-only rather than a generic parse error with canonical
capability left visible.

### Adding a science-equivalent reader change (Spec 131.1 Part 3)

An adapter-revision bump makes every source of that format look out of date. When the new revision
only adds display data and every earlier value, cycle, capacity and step is unchanged, declare it
so sources that cannot be read again yet keep their registered cache instead of dropping out:

1. Bump the adapter revision as usual (the identity grammar is in `parsing._identity_for_format`).
2. Add one `ScienceEquivalentChange(format_id, newer, older, adds)` to
   `reader_identity.SCIENCE_EQUIVALENT_CHANGES` (any `parsing.FORMAT_*`: Neware binary/Excel,
   Maccor text/binary/Excel, BioLogic). `newer`/`older` are the revisions, or the leading
   component of a composite revision (BioLogic `gcpl23` in `gcpl23cpocv3`); the rest and the
   `:cpN`/`:p1` suffixes are kept. Only the immediate predecessor falls back; chains are not
   followed.
3. Change no caller. Renders, previews, the Cell Database preview, continuation inspection, Steps
   and DCIR, the per-file preview, the startup bring-forward and the MCP source times all ask
   `reader_identity`, which owns the local/network/offline/changed/online-only rules.
4. Never declare a change that alters a value. `tests/test_reader_identity.py` fails when an entry's
   `newer` is no longer its format's current revision; add a fallback test for the new pair there.

## 8. How a future source format should map into the contract

A new adapter (including the current independently authored BioLogic GCPL `.mpr` adapter) must:

1. produce a `pandas.DataFrame` with every column in
   `canonical_cycling.REQUIRED_CYCLING_COLUMNS` (`record_index`, `cycle`,
   `step_index`, `step`, `status`, `time_s`, `voltage_v`, `current_ma`,
   `charge_capacity_mah`, `discharge_capacity_mah`) if it claims normal
   cycling capability;
2. translate vendor-native operation modes into CellXplorer's existing
   status vocabulary (point 3) rather than passing vendor strings through —
   an unrecognized operation should become a clearly non-recognized status or
   fail a format-specific capability check, not silently teach downstream
   code a new vendor string;
3. normalize its native current sign convention to point 4 above
   (positive = charge);
4. populate `STANDARD_OPTIONAL_COLUMNS` (`total_time_s`,
   `charge_energy_mwh`, `discharge_energy_mwh`, `timestamp`,
   `working_potential_v`, `counter_potential_v`) only where the source
   actually supports them — absence is a capability fact, never a reason to
   fabricate a value (in particular: never derive a timestamp from file
   modified time, never invent a missing cycle label);
5. get validated by `canonical_cycling.validate_raw_timeseries(df)` before the
   frame reaches scientific code. Today that happens in `cache.build` /
   `cache.build_write_behind` (see "Where validation runs" below) — being
   dispatched from `parsing.parse_timeseries` does **not** get an adapter
   validation for free, because `parse_timeseries` itself deliberately does
   not call the validator. A new adapter added under `parsing.parse_timeseries`
   inherits validation automatically only because every production caller of
   `parse_timeseries` is `cache.build`/`cache.build_write_behind`; an adapter
   that is invoked some other way must call `validate_raw_timeseries` itself
   at its own full-parse boundary;
6. raise the right error type. Since the Spec 040.2 follow-up,
   `backend/app/services/source_format_errors.py` defines the one
   format-neutral base every adapter's source-rejection errors should
   ultimately derive from:

   ```text
   SourceFormatError(ValueError)              # neutral base
   ├── UnsupportedSourceFormatError           # not a recognized source of this format
   └── InvalidSourceFormatError               # recognized, but structurally broken
   ```

   `neware_excel.py` is the reference example: it keeps its own
   `NewareExcelError(ValueError)` base (so `except NewareExcelError` still
   gets Excel-specific detail) and multiply-inherits each subclass from the
   matching neutral type — `UnsupportedNewareExcelError(NewareExcelError,
   UnsupportedSourceFormatError)`, `InvalidNewareExcelError(NewareExcelError,
   InvalidSourceFormatError)`. A future `.mpr` adapter should follow the same
   pattern: keep (or add) an adapter-specific error base for its own
   diagnostic detail, and additionally inherit its "this isn't a `.mpr` file
   at all" error from `UnsupportedSourceFormatError` and its "this is a
   `.mpr` file but structurally broken" error from `InvalidSourceFormatError`
   — both from `source_format_errors`, imported directly, never via `parsing`
   or `neware_excel` (that module must not import either, to avoid a
   circular import with `parsing`, which imports every adapter). Doing this
   means both `except <YourAdapterError>` and `except SourceFormatError`
   correctly catch your adapter's rejections, and `except ValueError` still
   catches everything, without inventing a fourth unrelated exception tree
   that would force every multi-format caller down to `except Exception`.

   Do **not** derive from `canonical_cycling.CanonicalCyclingError` and do
   not make your adapter's errors a base of it either — that error means an
   adapter was recognized and ran, and still produced a structurally invalid
   canonical frame. That is an adapter bug, not a bad source file, and must
   not be catchable by a caller's `except SourceFormatError`.

A worked example of an adapter doing this today, imperfectly parallel to a
future format, is `neware_excel.py`: it reconstructs `step` from
`(cycle, step_index, status, time_s)` discontinuities (`_frame_from_records`
et al.), normalizes vendor step-type strings through `_STATUS_ALIASES`, and
handles two workbook dialects (`docs/neware-excel-variant-findings.md`) while
keeping `time_s` step-relative in both — i.e. the workbook dialect is an
*adapter-internal* detail that never leaks into the canonical meaning of a
column.

Since Spec 040.2, a new adapter also needs a stable format identifier: add a
`SourceFormatDescriptor` (`format_id`, `extensions`, `adapter_revision`) and
an extension entry in `parsing._EXTENSION_FORMAT_ID` alongside
`FORMAT_NEWARE_BINARY`/`FORMAT_NEWARE_EXCEL`, and extend
`parsing.recognize_source`/`parsing.parse_timeseries`/
`parsing.read_header_metadata` dispatch — this is a small static registry
addition, not a plugin system. Add its identity prefix to
`parsing._FORMAT_IDENTITY_PREFIX` (Spec 040.3) so `parsing.parser_identity()`
covers it too; the identity is `<prefix>:<adapter_revision>:r<canonical_raw_version>`
and must stay within `SourceFile.parser_version`'s 30-character bound
(`parsing._MAX_PARSER_IDENTITY_LENGTH` asserts this at construction time
rather than trusting it by eye). A new format's `adapter_revision` changes
only that format's own cache/provenance identity — `cache.build`,
`scanner._has_current_scientific_cache`, and `analysis_engine`'s per-source
resolver all key on `parsing.current_parser_identity_for_extension()` /
`parsing.parser_identity()` per source, never on one shared bundle, so a new
adapter cannot silently invalidate or relabel an existing Neware source's
cache. `parsing.PARSER_VERSION` remains only as a legacy fallback for a
source that predates 040.3 and has no stored `parser_version`.

## Status vocabulary actually verified in current code

Do not trust an illustrative list from a spec without reverifying it — the
Spec 040 parent's own illustrative table includes `CV_DChg`, which does
**not** currently exist anywhere in production code. The verified vocabulary,
checked against `neware_excel._STATUS_ALIASES` and the normalized `status`
values actually observed across all four golden-corpus binary sources
(`chargeability_source.ndax`, `cycles_time_steps.ndax`, `dcir_source.ndax`,
`rate_capability_source.ndax`), is exactly:

```text
Rest
CC_Chg
CC_DChg
CV_Chg
CCCV_Chg
CCCV_DChg
```

`CV_DChg` is absent from both `neware_excel._STATUS_ALIASES` and every
observed binary status set. If a future source genuinely needs it, add it to
`neware_excel._STATUS_ALIASES` (or the binary equivalent) and this list
together, with a fixture proving it is real — do not add it speculatively.

This list (`canonical_cycling.KNOWN_STATUS_VALUES`) is documentation only.
`validate_raw_timeseries` never rejects an unrecognized status string; that
would conflict with the parent's rule that unknown vendor operations may be
preserved as a "clearly non-recognized canonical status" rather than
validated away.

## Reserved capability vocabulary

`canonical_cycling.CANONICAL_CAPABILITIES` names the following meanings,
extending Parent 039's existing `Excel.Capabilities.*` fields in
`neware_excel.py` / `parsing.read_header_metadata` rather than creating a
competing schema:

```text
cycling_rows          — the source can produce normal per-record cycling data
absolute_timestamps   — real calendar timestamps are reconstructable
declared_protocol     — a programmed test plan/protocol is available
primary_voltage       — voltage_v is populated
working_potential     — working_potential_v is populated
counter_potential      — counter_potential_v is populated
```

`primary_voltage`/`working_potential`/`counter_potential` are computed and
exposed two ways (see "Voltage-role capability vocabulary" and "Time/Capacity
availability rule" above): a static, source-format-level declaration in
`parsing.read_header_metadata`'s `voltage_capabilities` block and a data-driven
per-selection availability in
`compute_time_capacity`'s `voltage_channels` response field, which is what
actually drives the frontend selector. `cycling_rows`,
`absolute_timestamps` and `declared_protocol` remain documentation-only
reserved names; no consumer computes them yet.

## Per-source MPR reading modes (Spec 084)

Safe is the default. A source's requested `mpr_read_mode` is independent of its
actual `mpr_interpretation` (`pending`, `verified`, or `exploratory`). Permissive
first tries the verified adapter. Only a semantic rejection enables the bounded
measurement-only fallback; settings/LOG truncation and unsafe binary layouts
still reject. Successful verified interpretation retains its ordinary scientific
capabilities even when Permissive was selected.

Exploratory rows retain all independently decoded evidence with original physical
record positions. They provide voltage with `cycle_complete=False`, unknown
current/capacity and status `Unverified`; they never claim complete cycles or CE.
GCPL voltage roles use the established electrode difference; CP/OCV preserve
their technique's independently verified primary voltage field. Do not interpret
a control target as measured exploratory current.

The native clock is `mpr_elapsed_time_s`, and `mpr_acquisition_segment` changes
at every backward clock transition. These evidence columns deliberately bypass
canonical `total_time_s`'s monotonic contract. Preview and Time/Capacity preserve
native coordinates and acquisition order, with `display_break_before` at segment
boundaries even after sampling. Unknown phase uses prepared primitive code `3`
(`unverified`), never Rest. Scientific-cycle sidecars are not applied across an
exploratory/mixed acquisition ordering; use the exact transform instead. Reusable
arrays already decline sources with incomplete display-only labels.

The Safe `gcpl18` extensions separately prove signed technique-04 settings,
first-charge ID13 fallback when ID211 is inert, and physically bounded delayed
discharge-to-Rest transfer. A neutral-only header is a pending voltage candidate,
requiring zero-transfer full-record validation before promotion. Replay omission
can prove an exact neutral carry from the two preceding discharge endpoints;
this does not relax active-field equality or raise the earlier residual tolerance.

## Repeated BioLogic executions

The `gcpl16` adapter can label independently evidenced returns to one declared
active GCPL operation. These positive source-local labels identify executions,
not complete cycles: each source remains display-only until pairing is proven.
The bounded profile checks rest-to-active flags, clock gaps, direction and
counter continuity. It preserves programmed `step_index` while assigning distinct
executed `step` identities and resetting step-local time/capacity.

A phase interrupted before recording rest can return directly to the same
active operation. That boundary additionally requires both restart/control-change
flags, a gap beyond declared cadence and unchanged control. Split executed steps
using verified execution identity before validating zero boundary dQ/cumulative
transfer; mode transitions alone miss an active-to-active return. Preserve the
partial phase and missing time interval without synthesizing rest or integrating
across the gap (Spec 072).

`biologic_gcpl_executions.py` owns cross-source pairing. Only an adjacent, complete,
two-source acquisition cohort with matching instrument/channel/clock provenance,
non-overlapping ranges and alternating polarity can pair charge followed by the
next discharge. Leading discharge and trailing charge stay incomplete. Extra
same-acquisition fragments invalidate the whole cohort. Filenames, source order,
equal execution counts and half-cycle parity never establish pairing.

The raw-layout index stores bounded execution evidence checked against Parquet
provenance. Stitching, Cycles, continued-import previews and analysis share the
same pairing. Indexed Time/Capacity deliberately falls back to exact full stitch
for eligible cohorts; ordinary sources retain their selective paths. Preview
execution boundaries survive sampling as `display_break_before` indices and
become null separators in both plot coordinates. The historical `CALC_VERSION 1.6.5` bump invalidated derived Cell results for
this acquisition-based interpretation. Spec 090 reuses Neware 1.6.4/1.6.5 source
artifacts through explicit proven equivalence; BioLogic receives no such alias.
Future BioLogic-only scientific changes belong in its per-source adapter identity,
so unchanged Neware caches and result fingerprints remain stable.

## Where validation runs

`canonical_cycling.validate_raw_timeseries` is called in `cache.py`, in both
`build()` and `build_write_behind()`, immediately after each calls
`parsing.parse_timeseries(source_path)` and before the result reaches
`calc.per_cycle`. `build()` only validates when it actually parsed from
source (`parsed_from_source`); a raw frame reloaded from an existing Parquet
cache was already validated when it was first written, so it is not
re-coerced/re-checked on every read. `cache.build`/`cache.build_write_behind`
are the only production callers of `parsing.parse_timeseries`, so this is
still a single, non-duplicated boundary — it is just one level below the
dispatch point rather than inside it.

Validation is deliberately **not** inside `parsing.parse_timeseries` itself
(`backend/app/services/parsing.py`), even though that is the single dispatch
point both binary Neware and structured Excel parsing funnel through.
`tests/test_neware_excel.py`'s
`test_parser_dispatch_preserves_binary_and_excel_boundaries` calls
`parsing.parse_timeseries` directly with deliberately minimal/mocked frames
to test dispatch mechanics in isolation, not the canonical contract;
validating inside `parse_timeseries` would reject those frames and break that
test. `parse_timeseries`'s own docstring records this explicitly.

**Practical consequence for a future adapter**: being dispatched from
`parsing.parse_timeseries` does not, by itself, get an adapter validated.
Today's binary/Excel adapters only end up validated because their one
production path to a cache is `cache.build`/`cache.build_write_behind`. A
future adapter invoked through any other path (a new cache entry point, a
standalone import tool, etc.) must call `validate_raw_timeseries` itself.

It deliberately does **not** run on:

- `parsing.read_header_metadata` — a bounded metadata-only read that never
  calls `parse_timeseries`;
- `import_inspection.py` — calls `parsing.read_header_metadata` only;
- `scanner.py`'s non-cache-build paths that also read metadata only.

Any direct call to `parsing.parse_timeseries` or `neware_excel.parse_timeseries`
that bypasses `cache.build`/`cache.build_write_behind` — including the
dispatch-mechanics test above and direct Excel-parser unit tests — does not
trigger canonical validation. Excel-parser unit tests exercise the adapter's
own (narrower, stricter) contract in isolation instead.

## Cycles energy derived from GCPL measurements

The same source-local pass supplies a **Cycles response** duration for verified, complete
programmed GCPL cycles lacking calendar timestamps. The primitive summary remains timestamp-only.
Check the result after `cycle_energy.resolve` and the projection into the metric frame in
`analysis_engine.py`. A contiguous elapsed span includes internal rests and ends at the last
recorded point. It gives no absolute date and cannot prove that the final phase ran to its
programmed end. Never bridge recording segments or different source clocks. The duration
policy participates in the Cycles evidence key independently of native summary versions.

`cycle_energy.py` derives signed net directional energy at Cycles response time
when a verified canonical GCPL source has no raw directional energy column.
It never rewrites raw/per-cycle Parquet or changes parser/CALC_VERSION identities.
Native energy columns, including holes, take precedence: missing native samples
are unavailable, never an invitation to synthesize replacement values.

The fallback sums trapezoids of primary signed cell voltage against measured
capacity increments inside each executed step, source and global cycle. Restore
source-local `record_index` order for paired GCPL executions; use each segment's
`cycle_mapping` or its ordinary `(segment, source_cycle)` mapping. Do not integrate
across sources or steps. `mpr_acquisition_segment` is the canonical acquisition
boundary field. Even a zero-transfer phase needs contiguous, direction-supported
recorded participation; only voltage evidence is optional for zero increments.
Reconcile against full-cycle native capacity deltas. Negative voltage intervals
subtract, while a negative whole-direction net is unavailable under the existing
nonnegative energy-quantity contract.

Per-cycle energy is independent of later/earlier gaps. Strict cumulative inputs
and fixed-cohort provenance stop permanently at their first unknown before any
display masks. Group figure provenance must use contributors to the actual
quantity (including mass/efficiency eligibility), rather than all group members.

Only eligible GCPL raw caches are opened; Neware keeps its summary fast path.
The outcome memo stores immutable compact JSON, bounded by bytes and count, using
atomic-cache inode/device/size identity. No-inode storage bypasses that memo and
versions persistent Cycles results by actual outcome, including native holes.
Tests in `test_cycle_energy.py` and the Cycles engine integration regression
exercise signs, boundaries, cache replacement, paired/ordinary chains and groups.

## CP electrode caches and historical replay

Verified CP sources with recorded mean Ewe (base 174) and Ece (base 185)
store both auxiliary potentials and signed primary voltage Ewe minus Ece.
Only these sources add a CP revision before the optional `:p1` read-mode suffix;
the MPR family identity and global calculation identity stay unchanged.
Structural CP technique/field-offset evidence, rather than filename or
capability claims, determines the suffix. `SourceFile.cp_electrodes_recorded`
is a query-time SQLite JSON scalar projection, not a schema column, so
deferred full headers remain unloaded during list/current-status checks.
An already-loaded header takes precedence over the projection for unflushed edits.

Historical CP raw artifacts have Ewe in `voltage_v`. Time/Capacity resolves
their role from the actual pinned parser identity, including worker execution,
even after the live source header has been upgraded. Never relabel those
arrays as corrected cell voltage or delete them during current-cache repair.
Startup must publish current identity and capabilities on a validated cache
hit as well as a fresh parse. Portable import must retain the embedded legacy
identity until a corrected build succeeds and reject contradictory read modes.
See `test_cp_electrode_mapping.py` for byte, cache-hit, replay and import checks.

CP2 introduced corrected electrode roles. CP3 additionally carries explicit
recorded-loop display segments from the verified `VMP loop` table. CP2 pinned
artifacts therefore still use cell-voltage labels; compare the meaning of the
historical revision rather than requiring it to equal the current CP revision.
The bounded loop decoder accepts the observed v10/old-v0, 280-byte envelope,
ordered zero-based boundaries and final row-count sentinel. Unsupported tables
leave otherwise verified voltage rows readable without inferred breaks. Long
sampling intervals and raw half-cycle transitions alone never create a segment.

Use `mpr_acquisition_segment` for these source-defined loop boundaries. Adding
`mpr_elapsed_time_s` would incorrectly mark verified CP phases unverified.
In Permissive fallback, clock-derived storage cycles remain separate from the
combined loop/clock display segments. Pin both sides of explicit boundaries
before decimation and derive response break indexes after sampling. Derivative
smoothing/calculation also stays inside each explicit segment. Numeric exports
retain every recorded row; interactive and graphical exports share line breaks.

## Maccor text exports

`maccor_text.py` recognizes a bounded Maccor preamble and the tab-separated
`Rec / Cycle P / Cycle C / Step / TestTime / StepTime` record layout with explicit
Ah, Wh, A and V units. Generic text is common in discovery roots. Check the
header before registration and before treating a search hit as recognized,
including when optional index metadata is disabled.

- Use the recorded `Cycle C` labels and the programmed `Step` number. Preserve
  the separate `Cycle P` counter as `maccor_program_cycle`. Signs come
  from `Md`. The current field is a magnitude, and voltage retains its recorded sign.
  `C` and `D` establish direction only. CV metrics are unknown and the procedure
  name supplies no declared protocol conditions.
- Verify the minute scale of both numeric clocks against day-first, local
  `DPT Time` timestamps within executed steps. Preserve the instrument clock
  independently of the wall clock, which can advance during a suspension.
  Time/Capacity and its per-cycle index use recorded `TestTime`. Sort by source
  position and record number so that the stitched display-only cycle label zero
  cannot move an unfinished final discharge ahead of the first recorded row.
- An observed zero-current `SBw` / `ES=195` between matching active records
  with a continuing step clock retains the same executed step and counters.
  Its own status is Standby. The capacity axis follows the measured step counter
  through this record, including the increment since the preceding sample.
  An unwitnessed standby context is unsupported.
- Store native Ah and Wh counters alongside direction-specific measured
  changes since the first record of each execution. Adjacent charge steps can
  carry the same counter. Shared cycle calculations sum within-step spans.
  Energy follows the reported Wh counter. The reader does not derive it from voltage.
- Complete summaries require measured current, bounded active executions and a
  sampled interval in each direction. Duplicate endpoints at one tick with
  identical Ah counters provide no observed transfer interval. The verified
  start status is 0 and the verified terminal statuses are 129, 132 and 133.
  Status 136 on an active step and 199 on rest require a witnessed transition
  to a different step. Partial cycles remain available in raw plots. A single
  final Off control (`O`, status 193) can carry the preceding counters. It is
  excluded from measurement rows. `VARn` channels retain their recorded values
  without assigning a physical unit to them.

The same text reader recognizes period and comma decimals. The reduced
`Rec / Time / Voltage / Current` table requires a second header row declaring
hours, volts and amps. Preserve the reported current sign. This dialect provides
neither mode nor capacity, so keep the phase unverified, set
`capacity_verified=False` and withhold cycle summaries.

`maccor_records.py` handles the `Rec# / Cyc#` record format in tab-delimited
text, CSV and the Data worksheet of a Maccor workbook. Parse days and
`hh:mm:ss` directly. The native `Amps` heading may contain A or mA. Compare
near-constant active intervals with the reported Amp-hr increments to determine
the scale. An unresolved scale prevents scientific import. A constant zero
cycle counter requires grouping by the return of the first observed polarity.
Ignore chart worksheets when reading records. Numeric-suffix text exports and
Maccor workbooks carry their content-selected parser identity through caching.

## Maccor 4608 binary channel files

`maccor_binary.py` admits numbered channel suffixes `.001` through `.999` by
inspecting the section directory, the 4608 descriptor, the range table, the
version-11 embedded procedure and the initial setup record. Header reads are
bounded to 4 MiB plus one slot per section. The directory contains one-based
absolute positions, including the next-section pointer at byte 46. A fresh
recording begins with a setup slot followed by record one. A linked section
can begin with a continuation seed or a stop snapshot. Validate each section
and retain the original record numbers. The
physical suffix is retained on the source. Indexed search groups channels
under `.NNN` and checks their headers even with metadata indexing disabled.

The 5 A profile has a bipolar −5 to +5 V voltage ADC and a 5 A current
descriptor. Its four current ranges are 0.15, 5, 150 and 5,000 mA. In ascending
order, the charge flags are FFFF, EEEE, DDDD and CCCC. The corresponding
discharge flags are BBBB, AAAA, 9999 and 8888. Cross-check the range ratio
against within-step accumulator increments and the redundant integer at byte
236 on steady-current records. Ah and Wh accumulators use the first
current range across a range change. Test and step clocks count centiseconds.
The floating-point acquisition date is in local days since 1899-12-30. Standby
can carry a current ADC count while the exported current is zero. The verified
5 A profile includes charge standby with range 6666 and status 195 or 253,
and discharge standby with range 2222 and status 254. The surrounding active
records must witness the same continuing step. A final standby with status
253 or 254 may retain the preceding phase and its counters. It leaves that
execution open.

The binary source header records its cycle basis. Without `AdvCycle`, the
reader infers a new label when the observed current direction returns to the
first programmed direction after its opposite. Intervening rests stay in the
preceding group. Linear programs can precede flat loops. A loop can contain one active direction, or consecutive
charge and discharge groups in the verified order. Rest-only and one-direction files retain a single raw group
with zero complete cycles.

With `AdvCycle`, the word at bytes 11–14 must match the number of advances
crossed between recorded steps. Check the first record, loop backs, forward
exits and counter stability inside a step. Keep the zero counter on a neutral
preamble and include those rows in plotted group one. The recorded counter
supplies subsequent group labels. Without `AdvCycle`, the observed field
patterns `00 00 00 00` and `00 00 00 03` are preserved as opaque provenance.
A Loop Cnt target can return to the first step of its matching loop. A
`SubRout` handoff requires mode 26/status 17, a stop trailer, and the named
procedure in the next linked header. Acquisition segments break plots and
prevent cross-restart capacity spans. A file consisting entirely of stop
snapshots is unsupported at both header inspection and full decoding.

The verified 50 A profile uses a unipolar 0–5 V ADC and a four-entry gain table
of 100, 10, 50,000 and 1. The paired export verifies the FFFF/BBBB active
range (0.5 A full scale) and the first-range accumulator conversion. The
reader restricts this profile to those observed active range codes.

The native decoder validates mode bytes and complete 16-bit range words in
acquisition order, one 16,384-record block at a time. The range identifies
both direction and gain. Reject an unknown word or a range for the opposite
active direction before applying the calibrated scale. Build mode labels
after validation so the canonical mapper receives the same values and dtypes.

Native mode 31/status 193 on the final End step and mode 30/status 192 on
the interrupted step are control snapshots. A 5 A recording can also resume
after an interior Stop. The witnessed pattern has an active charge or discharge
at status 1 or 5 before the Stop and the same active mode at status 0 after it.
Check cycle, programmed step and program field across all three records,
with nondecreasing instrument clocks, acquisition dates and Ah/Wh counters.
Omit the Stop from measurements, retain original record numbers, and break
plotted curves at the first resumed sample. A witnessed resume retains the
executed step and the measured counter span. Linked procedures still start
their own acquisition segments.
Both readers use `maccor_cycling.py` for executed steps, measured spans and
complete-cycle eligibility. Auxiliary VAR channels, full procedure settings
and CV classification have no verified binary mapping.

For parser profiling, time the structured NumPy read, `_decode`,
`_assign_cycles`, and `canonical_records` separately. The native reader
validates mode, step and range fields within each 16,384-record block, then
resolves transitions and cycle completeness across the whole section.
Block boundaries affect error precedence. For example, a bad channel in one
block is reported before an unknown mode in the next. Combining the blocks
can change both the error message and the rejection class.

Measure the first staged capacity preview separately from a fresh cache
build. `build_capacity_preview` waits for parsing and cycle calculation
and starts the Parquet writes and Time/Capacity preparation in the
background. Use `cache.wait_for_pending` to time the remaining work. A
previously built application cache and a warm OS file cache are independent.

Run `python scripts/verify_maccor_binary_pair.py channel.060 export.txt` on a
matched pair. The verifier checks every core record after Parquet reload,
full-resolution plots, and independent cycle summaries from the text. In the
verified dialect, voltage, current, Ah and Wh reproduce every printed decimal
after a binary32 conversion. Native calculations retain the ADC and accumulator
resolution. The text truncates acquisition dates to the second. Keep real pairs
and their generated comparison reports local.

## Maccor mass for normalization

The 4608 section prefix stores two little-endian binary32 startup values at
offsets 50 and 54. Matched instrument text exports identify them as `SCap`
and `C Rate`. The Data worksheet of a Maccor workbook can carry the same
fields in its first row. Preserve both as source metadata. Linked sections
can disagree, even within the same recording.

`maccor_metadata.py` accepts an explicitly labelled active mass with a
positive finite value and mass unit in the label or value. Import uses mg
for the source default. When no active mass is labelled, CellXplorer treats a
common positive `SCap` as grams and converts it to mg. The header retains the
recorded value and the normalization metadata identifies the origin of the
default. A conflicting or invalid labelled mass blocks the fallback. Missing
or inconsistent `SCap` values across linked sections cannot supply a mass.
The import and Cell-edit controls can override the default or restore it.
An inferred SCap mass belongs on `SourceFile`. Copying it into the legacy
Cell mass would mask a later header change after the override is cleared.
`C Rate` and values embedded in filenames are independent of this calculation.

Revision 0007 fills missing source masses from existing library headers, even
when the original file is offline. It preserves Cell overrides. Older sources
with incomplete startup metadata still refresh their headers during scientific
cache preparation. The per-source raw and cycle caches contain absolute units.

## BioLogic mass selection

Import review and Cell editing offer active-material and characteristic masses from unit-verified
GCPL settings. Picking a recorded value stores a numeric Cell override in mg, just like manual
entry. Source headers retain their values and units. All sources in a continued Cell share the
selected normalization mass. Clearing the override restores normal Cell mass resolution.

### Discharge-first analysis

Time / capacity and Cycles can pair a discharge with the charge that follows it across the ordered Cell sources. This is a saved plot computation setting. The default uses programmed cycle identities. Pair the full acquisition before selecting a cycle range or applying protocol filters. The programmed per-source cycle index cannot select these rows because a single programmed cycle can contribute to two discharge-first pairs. Raw source cycle labels remain available for provenance. Leading rest, unmatched half-cycles, and measurements across unresolved intervals remain visible in the full time trace. Only completed pairs contribute a cycle summary.
