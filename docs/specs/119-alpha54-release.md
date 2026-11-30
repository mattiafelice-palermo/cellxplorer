# 119 — Alpha 0.29.0-alpha.54 release

Status: Release verification in progress.

Publish the merged changes since Alpha .52. The unpublished .53 checkpoint and
its follow-ups are consolidated into .54, retaining the 0.29.0 core.
Application baseline: `8f3c1f6a2597ff75c4482357a04627766483ad56`.
Its [Windows preflight 46506477117](https://github.com/mattiafelice-palermo/cellxplorer/actions/runs/46506477117)
passed before release preparation.

## Scope

- Exact per-cycle Time/Capacity colours, full-history domains, series-colour fades,
  custom endpoint colours, linear/early/late/custom progression and shared scales.
- Low/high/midpoint gradient handles, exact-value and keyboard editing, colour/opacity
  readouts and the editor-only Preview at probe.
- Live SVG cycle batches, zoom/redraw retention, preview parity and self-contained
  PNG exports, including the camera button.
- Escape cancels a dirty exact-value edit without closing Series appearance.
  The separate cycle-pinning concept is not an implemented product feature.

## Verification requirements

- Use a clean archive of committed main plus release-only changes. Do not create
  a Git worktree. Preserve and exclude the existing worker-priority, test and
  knowledge-document changes. Never modify real user profiles or source data.
- Fresh four-worker no-cache preflight, version/tag/notes checks, available private
  deployment corpus and full Neware/BioLogic/Maccor reference checks. Do not rewrite
  frozen expectations or weaken scientific tolerances to pass a gate.
- Browser smoke checks for the gradient and cancellation behavior, stable live
  cycle colours through redraw, and a separately downloaded PNG where available.
- Exact-release-SHA Windows preflight; signed workflow with packaged science/API,
  installer-policy and mandatory candidate native upgrade/reinstall gates.
- Independently verify public installer bytes/signature, manifest, notes and Alpha
  feed. Stable, Beta and README feed blobs must keep their pre-release identities.
  Published tags and assets remain immutable. Native CI does not establish old-client
  launcher behavior, interactive UAC or the entire installed-client recovery handshake.

## Verification record

- Clean archive passed fresh four-worker no-cache preflight: 131 backend modules
  and 124 frontend test files (255 total), all four stages including type checking
  and the production frontend build. The successful preflight cache was read back;
  version declarations, tag grammar and extracted release notes also passed.
- Full-source Time/Capacity reference report for this version verified all 68
  cases: 65 plotted datasets, two expected exclusions and one stop-only recording.
  Private source data and frozen expectations were unchanged.
- Deployment parser corpus: nine sources and six chains passed, including the
  whole MB source with 111 cycles. Independent CP byte/export oracle: four sources,
  115,216 rows, three electrode channels and 12 source-evidenced loop boundaries.
- Browser smoke check used the clean snapshot and an isolated paused library with
  a committed public Neware fixture. Confirmed the 1–193 full-record domain,
  low/midpoint/high colour readouts, midpoint keyboard adjustment (97 to 96), and
  Escape cancelling a dirty midpoint value while Series appearance remains open.
  The 193 SVG cycle paths retained their computed colour ramp after dialog closure,
  zoom and Show all cycles. Independently downloaded and visually inspected the
  app's PNG export. This is development-frontend acceptance, not packaged UAC or
  old-client launcher/recovery acceptance.

Publication and signed-workflow evidence pending. Record the final outcome in a
separate documentation commit without moving the published release tag.
