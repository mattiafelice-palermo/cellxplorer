# 132 — Performance improvements (parent)

**Status:** Open. Parent only; it is not implementable on its own. Children 132.1–132.6 were
merged to main as 0.29.0-alpha.79 on 2026-12-10 (amendment below); the parent stays open.
**Children:** [132.1 — Fewer network round trips in the file check](132.1-fewer-round-trips-in-the-file-check.md)
(implemented, reviewed);
[132.2 — Faster Check and update](132.2-faster-check-and-update.md) (implemented, reviewed);
[132.3 — What is left after Check and update](132.3-what-is-left-after-check-and-update.md) (implemented, reviewed);
[132.4 — Incremental cache update for a grown source](132.4-incremental-cache-update.md) (implemented, reviewed);
[132.5 — Fast saved-plot images for every point style](132.5-general-fast-plot-images.md) (implemented, reviewed);
[132.6 — Lighter saved-plot thumbnails](132.6-lighter-saved-plot-thumbnails.md) (implemented). Each further child is added as `132.N-<name>.md` when the owner chooses the next
performance problem to work on.
**Branch:** `feature/performance-improvements`, from `main` at the commit that adds this spec. All
children share it.

## Purpose

An umbrella for making CellXplorer faster and more responsive, one measured problem at a time.
The parent fixes the rules every child follows. Each child names one concrete slowness, proves
its cause, fixes it, and shows the gain.

Areas in scope include, but are not limited to: app start-up, the Cell Database and library
views, analyses and plots (computation, caches, drawing, interaction), imports and source checks,
search indexing, network locations, and background work that competes with the user.

## Locked decisions (owner, 2026-12-09)

1. **One child at a time.** Children are written, implemented and reviewed in sequence, each
   with the owner. A child starts only when the owner has agreed to its scope.
2. **The parent stays generic.** It holds no problem of its own; this spec never fixes anything
   directly.
3. **The owner decides when the parent closes.** After any reviewed child, the owner may close
   the parent: final integration check, merge of the shared branch to `main`, and status set to
   merged. Further performance work then starts a new parent. Until then the branch stays open,
   and per `AGENTS.md` no other feature branch is started.

**Amendment (owner, 2026-12-10).** The owner had children 132.1–132.6 merged to `main` as
0.29.0-alpha.79 so that Spec 133 can start, and kept this parent open for future performance
problems. The merge is not a close. A later child starts on a new branch from the then-current
`main`, not on `feature/performance-improvements`, and only after any feature branch open at
that time is finished. Decision 3 still governs the final close.

## Rules for every child

**Measure first.**
- State the problem as a measurement: what the user does, how long it takes, on what data and
  machine, and how it was measured. A child built on a guess first measures and records the result
  before designing a fix.
- Confirm the cause in the code on the child's base commit, with file and function anchors. Say
  which measurements were reproduced and which were taken from the owner's report.
- Add or extend a disposable benchmark or profiling script under `scripts/`, so the before and
  after numbers can be reproduced from the repository. Report both on the same machine and data.

**Change nothing a scientist would see, unless the child says so.**
- Scientific results, parsed data, cache contents, analysis outputs and exports stay identical,
  proven by a parity test. The golden analysis tests and `tests/test_import_search_parity.py` pass
  unchanged.
- A child that must change cached derived data bumps `CALC_VERSION` and says why. One that changes
  the database schema adds a forward-only migration with data-preservation tests
  (`docs/database-migrations.md`).
- Any behaviour change a user would notice (order of appearance, wording, a removed wait) is
  listed in the child and agreed with the owner.

**Safety and privacy.**
- Never open, write, seed or migrate the owner's real data under `%USERPROFILE%\.cellxplorer*`.
  Tests, benchmarks and previews use a disposable `CELLXPLORER_DATA`.
- Real network or cloud folders are read only, with the owner's agreement. Commit counts and
  timings only: never share paths, folder or file names, or people's names.
- Never remove or weaken a test to make preflight green.

**Each child's shape.** Header (status, parent, dependencies), Problem (measured), Cause (confirmed
in code), Owner decisions, Design, Out of scope, Verification (parity, focused tests, benchmark
before/after, browser check for anything visible), and Implementation notes and measurements filled
in as it lands.

**Each child's finish.**
- Focused commit(s) on the shared branch, `python scripts\preflight.py` with the exact result
  reported, and a push.
- An independent review over the child's diff on Opus 5.5 at extra-high effort, recorded in
  `docs/specs/reviews/132.N-<name>-review.md`. Fix high findings and medium findings within the
  child's scope. Collect out-of-scope mediums and all lows for the owner at the end of the round
  instead of fixing them. Do a browser check with screenshots only after the high findings are
  clean.
- Update `docs/agent-knowledge/state-and-performance.md` with what was learned, the `AGENTS.md`
  tree for new files, and `CHANGELOG.md` and the version when the change is user-facing.

## Candidate problems

Existing backlog ideas that could become children (see `docs/future-improvements.md`). Listed
for convenience; none is chosen.

- Investigate and speed up network-folder navigation compared to Windows File Explorer.
- Prevent unnecessary cross-plot cache invalidation.
- Profile the folder walk during the daily index check on network locations.
- Take the file check's size and date from the open file instead of a separate network lookup.
- Investigate repeated "Reconnecting" after indexing finishes.
- Make the regex-worker 3-second test reliable under load.
