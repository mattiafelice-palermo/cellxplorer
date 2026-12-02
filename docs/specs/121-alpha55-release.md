# 121 — Alpha 0.29.0-alpha.55 release

Status: Complete; published and independently verified.

Hotfix for published Alpha .54, whose live Time/Capacity plots were blank unless
cycle Shades were on. Spec number 120 belongs to the unmerged
`feature/stable-series-colours` branch, which is not part of this release.

## Scope

- `c7bdb365`: pass Plotly a list, never an explicit `undefined`, for
  `modeBarButtonsToRemove`; drop undefined config values in the shared Plot
  wrapper; log figures Plotly could not draw. The defect entered in `399ba1eb`.
- Version declarations, changelog and release records. No backend, scientific,
  cache or schema change since Alpha .54.

## Verification requirements

- Clean archive of committed main plus release-only changes. Preserve and exclude
  the existing worker-priority, test and knowledge-document changes. Never modify
  real user profiles or source data.
- Fresh no-cache preflight, version/tag/notes checks, and drawn-pixel browser checks
  of the affected views on the production bundle. `graphDiv.data` is not evidence
  that Plotly drew anything: Alpha .54 had complete trace data and a blank plot.
- Exact-release-SHA Windows preflight passed before the tag is pushed; signed
  workflow with all mandatory gates.
- Independently verify public installer bytes/signature, manifest, notes and Alpha
  feed. Stable, Beta and README feed blobs must keep their pre-release identities.
- The private Neware/BioLogic/Maccor reference runs recorded for Alpha .54 are not
  repeated, because only frontend plotting code changed. Committed golden tests and
  the packaged-science gate still run.

## Verification record

- Clean archive passed fresh no-cache preflight: 255 test files/modules and all four
  stages including type checking and the production frontend build. Version, tag and
  extracted release-note checks passed.
- Drawn-pixel browser checks used the production Alpha bundle and an isolated library
  of public fixtures. Voltage vs time, voltage vs capacity, dQ/dV, stacked current and
  charge balance drew all three samples. The same checks on an unmodified Alpha .54
  bundle drew nothing in any of the five views, with complete trace data in each.
- The release base `83758757` (documentation only) had a failed Windows preflight
  [46523617150](https://github.com/mattiafelice-palermo/cellxplorer/actions/runs/46523617150):
  `test_cancel_during_large_transfer_is_bounded` measured 2.510 s against 2.5 s. No test
  or limit was changed; the release commit needs its own passing run before tagging.

## Release outcome

- Release source and annotated tag target:
  `19cddbf32ce3762077b793d02253228e68a940b5` (`v0.29.0-alpha.55`).
  Exact-main [Windows preflight 46715319640](https://github.com/mattiafelice-palermo/cellxplorer/actions/runs/46715319640)
  passed on its first attempt before the tag was pushed.
- [Signed release workflow 46716530344](https://github.com/mattiafelice-palermo/cellxplorer/actions/runs/46716530344)
  passed packaged-backend smoke, runtime/frozen-science audit, updater manifest,
  installation-registry/NSIS policy, mandatory native upgrade/reinstall, and final
  draft-asset recheck gates before publication and channel-pointer update.
- [Alpha 0.29.0-alpha.55](https://github.com/mattiafelice-palermo/cellxplorer/releases/tag/v0.29.0-alpha.55)
  was published as a non-draft prerelease at `2026-12-01T18:48:32Z`
  (19:48:32 Europe/Paris). Release ID: `465239580`.
- Independently downloaded all three public assets, matched sizes and SHA-256
  digests against release metadata, and verified the installer bytes with the
  embedded updater public key; a one-bit change was rejected. Notes and manifest match
  the exact changelog section; the public Alpha feed is byte-identical to the released
  manifest. Stable, Beta and README channel-branch blob identities remained unchanged.
- Public installer SHA-256:
  `cada4e05e9b75eddb64410069ee1d52a5ae1b042981a085e1256f85bb7ab7746`.
  Public manifest SHA-256:
  `e2638e4f599cc38e83b22a17ac609911b589302dae5d09c61dbf6b8c66e635d6`.
- Not verified: the plots inside the installed desktop app, interactive UAC, and a
  real Alpha .54 installation updating itself.
