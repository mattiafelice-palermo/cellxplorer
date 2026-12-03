# 124 — Alpha 0.29.0-alpha.61 release

Status: Complete; published and independently verified.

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

- Release source and annotated tag target:
  `b9ffb5c161b0d486cdf4b8b653a0edf2c9d1de9c` (`v0.29.0-alpha.61`).
  Exact-main [Windows preflight 47000144885](https://github.com/mattiafelice-palermo/cellxplorer/actions/runs/47000144885)
  passed before the tag was pushed.
- [Signed release workflow 47000955446](https://github.com/mattiafelice-palermo/cellxplorer/actions/runs/47000955446)
  attempt 1 failed in the installer-helper native test
  `cleanup_reaps_only_exact_root_preserves_other_channels_and_outside_descendant`
  ("Installation-owned processes remain after cleanup"). The helper is unchanged since
  Alpha .55, whose release passed the same gate; the cleanup is bounded by a 10 s
  timeout and ran beside the parallel sidecar and frontend builds. Nothing was
  published. Attempt 2 of the failed job passed every gate, including packaged
  science, updater manifest, installer policy and native upgrade/reinstall. If this
  test fails again, investigate it rather than rerunning.
- [Alpha 0.29.0-alpha.61](https://github.com/mattiafelice-palermo/cellxplorer/releases/tag/v0.29.0-alpha.61)
  was published as a non-draft prerelease at `2026-12-03T00:29:58Z`
  (01:29:58 Europe/Paris). Release ID: `467079220`.
- Independently downloaded all three public assets into a fresh folder; sizes and
  SHA-256 digests match the release metadata. `verify_updater_manifest.py` passed for the
  Alpha channel with the uploaded signature and the extracted changelog notes. The
  release body equals the changelog section. The public Alpha feed and the
  `release-channels` blob are byte-identical to the released `latest.json`; Stable,
  Beta and README blob identities are unchanged.
- Public installer SHA-256:
  `1d2b0870806fb16a97dff023ed1b58f140444f47a1e53d89e8275937f66fcf6f`.
  Public manifest SHA-256:
  `35714998edd7d3ebade116eea02a0e48ba66b67138edbcffb53c0ce7fc632cc3`.
- Not verified: the installed desktop app, interactive UAC, and a real Alpha .55
  installation updating itself.
