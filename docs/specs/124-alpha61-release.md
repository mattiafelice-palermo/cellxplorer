# 124 — Alpha 0.29.0-alpha.61 release

Status: In progress.

Publish the merged changes since published Alpha .55. The unpublished .56–.60
checkpoints are consolidated into .61, retaining the 0.29.0 core.
Application baseline: `e7fa1f7c` (merge of Spec 123).

## Scope

- Spec 120: sample colours that stay with each sample; replicate-group naming and
  partial-rule indication in Series appearance; CE, C-rate and preview colour fixes.
- Spec 122: new Time/Capacity plots open on their final window in one request, a
  first-draw fade, deferred draft thumbnails and idle WebGL warm-up.
- Re-import of files that no longer belong to a Cell (.58); background worker
  processes stop when the backend is killed (.59).
- Spec 123: MB charge balance across operation changes, axes that follow removed
  or hidden samples while keeping a zoom, DCIR in Ω, closable notices, typeset
  explainer equations, refinement after autoscale, full-detail image exports and an
  optional CSV row stride.
- Cache impact: the BioLogic adapter revision changed (`gcpl21` → `gcpl22`), so
  `.mpr` sources are parsed again once. `CALC_VERSION`, analysis-result cache
  versions and the database schema are unchanged; Neware and Maccor caches are kept.

## Verification requirements

- Release commit prepared in a clean worktree of committed main (no untracked
  sources); never modify real user profiles or source data.
- Fresh no-cache preflight, version/tag/notes checks.
- Exact-release-SHA Windows preflight passed before the tag is pushed; signed
  workflow with all mandatory gates.
- Verify the public release assets, notes and Alpha feed. Stable, Beta and README
  feed blobs must keep their pre-release identities.

## Verification record

- Clean worktree of `e7fa1f7c` plus release-only changes passed fresh no-cache
  preflight: 131 backend modules and 135 frontend test files (266 total), all four
  stages including type checking and the production frontend build. Version
  declarations, the `v0.29.0-alpha.61` tag grammar and extracted release notes passed.
- The `release-channels` branch holds only `README.md` and the stable, beta and
  alpha `latest.json` manifests.
- Spec 123 browser checks are recorded in its review document; the merge commit's
  [Windows preflight 46992852300](https://github.com/mattiafelice-palermo/cellxplorer/actions/runs/46992852300)
  passed.

## Release outcome
