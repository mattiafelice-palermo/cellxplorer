# 118 — Alpha 0.29.0-alpha.52 release

Status: Release verification in progress.

Publish the merged changes since published Alpha .29. Revisions .30–.51 are
development checkpoints; bump .51 to .52, retaining the 0.29.0 core. Consolidate
the final net behavior rather than repeating superseded intermediate changes.

Reviewed application baseline: `c2d8135dd5286b81ab017f28958e3839b448236a`.
The current main Windows preflight
[46314484957](https://github.com/mattiafelice-palermo/cellxplorer/actions/runs/46314484957)
passes. Preserve unrelated uncommitted worker-priority, test and documentation
edits. Verify an archive of the committed source plus release-only changes;
do not create a Git worktree or change any real user profile.

## Scope

- Time/Capacity charge balance, calibrated estimated SOC, voltage/current panels,
  independent series appearance, persistence and portable/scientific exports.
- Series Shades, common scales, per-series overrides, counted cycle identity,
  measured half-cycle overlap/mirroring and bounded full-record allocations.
- Latest-30-cycle defaults, retained figures and save/switch behavior.
- BioLogic characteristic-mass defaults, programmed/measured cycle pairing,
  ordered native clocks, uncounted rows, final partial measurements and source notes.
- Import selection review, source ownership, long/network paths, repeated inspection
  reuse, fast local range updates, source boundaries and successive imports.
- Replicate-table containment, channel startup branding and scientific reference
  checks. Virtual Cells are specification-only and are not a released feature.

## Required verification

- Fresh version/tag/notes checks and canonical four-worker no-cache preflight on
  the clean candidate; exact-tagged-SHA Windows preflight before publication.
- Private parser deployment corpus including the whole final-charge MB source;
  continued-import and cross-format Time/Capacity reference checks when available.
  Do not refresh frozen expectations to pass a gate. Investigate differences and
  compare the published baseline where necessary; report any coverage boundary.
- Signed workflow, frozen science/API, installer-policy and mandatory native
  candidate upgrade/reinstall gates. Independently verify public installer bytes,
  signature, manifest, exact notes and Alpha feed; preserve other feed blobs.
- Native CI does not prove old-client launcher behavior, interactive UAC or the
  entire installed-client recovery handshake. Do not install into a real profile.

## Release verification

- Clean source archive of the baseline plus release-only files passed fresh
  four-worker no-cache preflight: 131 backend modules and 124 frontend test files
  (255 total), version consistency, type checking and production build; 4/4 stages,
  526.94 seconds. The unrelated worker-priority edits were not included.
- The whole-file Time/Capacity reference matrix passed all 68 cases: 65 verified
  plotted datasets, two expected exclusions and one stop-snapshot-only recording.
  It covers Neware, retained BioLogic and Maccor files, the large Maccor reference
  and the six-source continued Cell, with 12 pairing/axis/overlap combinations for
  each plotted dataset plus coordinate, cycle-colour and scientific-export checks.
- The deployment parser corpus passed unchanged: nine sources and six chains,
  including the whole MB recording with 111 complete cycles and its final charge
  in full and sampled Time/Capacity output. The independent CP byte/export oracle
  passed four sources, 115,216 rows, three electrode channels and 12 loop boundaries.
- 123 focused continuation, import, cycle-pairing and charge-balance tests passed.
  No private sources or expectations were altered or uploaded.
- Browser smoke checks used the clean candidate's components through a development
  frontend proxy to a separate, paused test library containing a public fixture.
  Verified calibrated SOC with voltage/current panels, omission and prompt when
  calibration is cleared, restoration and saving, latest-30-cycle initialization,
  and cycle Shades with a full-history scale and disabled base appearance controls.
  Development warnings in workspace tabs and a nested focus-style property already
  exist in .29; they did not prevent those flows. This is not packaged-UAC acceptance.
- Signed build, exact-release-SHA Windows gates and public verification pending.
  Final evidence will be recorded without moving the published tag.
