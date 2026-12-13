# Local merge checks and test costs

Run this check on the local clone where a feature lands. Keep the existing fresh preflight,
review and release steps in [AGENTS.md](../AGENTS.md#merge-su-main). The check needs no hosted
service, pull request or push. Its purpose is to prevent accidental bypass by any Git client
using this clone.

## Install after review

From a reviewed checkout containing [the hook](../.githooks/reference-transaction) and scripts,
run the following once per clone. All linked worktrees share the installation.

```powershell
python scripts/merge_checked.py --install
```

This copies the hook and a versioned snapshot of the checker into the common Git directory
and configures the repository-local `git merge-checked` alias. The snapshot keeps working when
switching to a branch that predates the guard. The hook checks only updates of
`refs/heads/main`. That includes direct commits, resets, deletes and fast-forwards. Ordinary
feature commits and remote-tracking ref updates remain available.

The installer preserves other hooks and never sets `core.hooksPath`. It refuses an existing
hooks path setting, a different `reference-transaction` hook, an occupied alias, or an
incompatible installation. Inspect `git config --show-origin --get core.hooksPath`,
`git config --show-origin --get alias.merge-checked` and `git rev-parse --git-path hooks` with
the owner before integrating an existing setup. Do not remove a hook to get past a refusal.
Repeating an identical installation verifies its files. To update the private copy after review,
finish or pause any checked merges and run `python scripts/merge_checked.py --upgrade` from
the verified checkout. This requires the existing hook, alias and installed files to match
their recorded values. It refreshes only the checker files, preserving the hook, alias,
owner configuration and ledger. Upgrading during a merge invalidates that verification.

Older feature branches can still contain an older advisory script. To use the installed
version from any checkout of this clone, run

```powershell
$common = git rev-parse --path-format=absolute --git-common-dir
python (Join-Path $common 'cellxplorer-merge/bin/check_test_cost.py') --base main --json
```

Use the project's Python environment, Git with `merge-tree --write-tree` and
`reference-transaction`, and the usual Node toolchain. The comparison creates disposable local
clones with a private test data directory. When the frontend lockfile exists, it uses
`npm ci --offline` in each measured checkout. Missing dependencies or tools stop the check.
Private untracked scientific corpora stay outside the clones. Keep their usual release checks.

## During development

Commit the test on the feature branch first. The advisory command reads committed revisions
and warns about uncommitted changes. It never advances main or creates a merge authorization.
Run from the repository root.

```powershell
python scripts/check_test_cost.py --base main --test tests.test_merge_gate
python scripts/check_test_cost.py --base main --test tests.test_merge_gate.CostTests.test_new_case_needs_its_own_exception --json
python scripts/check_test_cost.py --base main --json .test-cellxplorer/cost.json
```

Use `--candidate <ref>` to compare another committed tip. Repeat `--test` for several modules
or IDs. A Node ID has the form `frontend/tests/example.test.ts::case name`. The enclosing
files run in full, even for focused scoring. An unknown ID is an error. For timing a child
against its immediate predecessor, set `--base` to that commit. The final merge always uses
local main and the entire candidate. An advisory measurement can therefore pass for a child
while the parent still needs review.

With `--json` alone, stdout contains one JSON object. With a path, the checker writes that
file and prints the human summary. The exit code is zero for `passed` or `no_test_changes`.
All other states block the merge.

| Status | Meaning |
| --- | --- |
| `no_test_changes` | Selection succeeded and found no affected test files. |
| `selection_error` | The requested selection could not be established. |
| `failed` | A test or an assertion failed. |
| `blocked` | A cost, policy or new skip needs attention. |
| `inconclusive` | A timing decision remains uncertain. This is a separate outcome from a proven overrun. |
| `timeout` | The runner or lock wait exceeded a configured deadline. |
| `error` | For example, an invalid report, incomplete environment or signature failure. |
| `stale` | Starting main, source tip or the installed guard changed during verification. |

Inspect `base`, `tip`, `candidate`, `tree`, `spec`, `selection`, `scope` and `reasons` first.
The `tests`, `modules`, `shared` and `group` records carry the timing evidence. A failed
run stops immediately and reports its stage and issues. It cannot supply five valid samples.

### Selection and scoring

* Compare Python methods and literal Node test titles on the two trees. Filter at Python
  discovery and by anchored, escaped Node title in a separate process per selected file.
  Repeat new cases on the candidate and edited cases on both sides. If a file only gains
  cases, the base imports it without running its existing cases to measure startup. New
  files have no baseline. The report lists each side's scope, dependencies and removals.
  Changed helpers and fixtures include their consumers. Unresolvable shared inputs,
  ambiguous names and missing or unexpected results block selection. New skips block the merge.
* Follow test imports transitively. A change confined to Python test methods does not require
  retesting consumers that only import unchanged helper functions. Imports of the changed
  class, whole module, wildcard and dynamic references remain conservative. Preserve the
  `.test` suffix when checking Node imports so an application file with the same stem does
  not count as a test dependency.
* Cost checks serialize with one another using a dedicated lock. The ordinary preflight
  and full test suite have priority. If either starts, the checker stops its private worker
  tree, waits for the suite and restarts the interrupted invocation within its original
  deadline. It discards incomplete timings and blocks on reported failures. The full suite
  can start without waiting for the checker.
* Use the same one-worker measurement code for both revisions.
  Keep one cold pass separate, then alternate candidate and baseline for five measured
  passes each. For new files there is no corresponding baseline work. A failure at any point,
  including warm-up, stops the check. The median resists an isolated timing spike. A range
  wider than both 5 ms and half the median marks a case as variable.
* Compute `score = 100 × median_ms / limit_ms`. Identical evidence produces identical scores.
  Machine load and battery mode still affect the underlying times. Aim for 10 ms or less.
  A 60 ms test at the ordinary 100 ms limit scores 60, warns and passes. A 120 ms test scores
  120 and blocks. The bands end at 10 (excellent), 25 (good), 50 (acceptable) and 100
  (expensive). Anything above 100 is over budget.
* Use [the existing timing configuration](../tests/test_time_budget.json) on starting main.
  A new case starts at 100 ms even inside a class with a larger allowance. The hosted 10×
  failure rule applies only to individual tests. Module totals above 2,000 ms or their named
  thresholds produce warnings only, including in CI. They cannot trigger a retry, an owner
  review or a rejection. Shared setup still counts toward cumulative added work.
* The group charge adds each new test's median and each positive increase over the old
  median for affected tests and shared costs. Shared costs include Python imports and
  fixtures and the remaining Node process time. Never add module totals a second time.
  Reductions and removals give no credit. `group.median_ms` is the actual median wall time
  of the selected group. `group.cumulative_ms` is the quantity compared with the limit.
  `elapsed_s` includes preparation and all repetitions.
* [The local policy](../tests/test_cost_policy.json) starts at 500 ms per parent, 120 s
  without runner output and a 1,200 s absolute deadline per runner invocation, also used to
  bound the lock wait. A timeout ends the worker process tree. The 500 ms allowance fits
  25 ordinary 20 ms additions before additional setup, with calibration recorded in
  [Spec 134.5](specs/134.5-local-merge-checks.md). The checker reads policy from the
  starting main and flags proposed relaxations.

### Reference milliseconds

The local checker uses [three existing cases](specs/134.6-calibrated-merge-costs.md).
It measures them on starting main in an isolated worker and a Node process, once to warm
up and five times for the median. Both sides of the comparison use the same calibration.
The numerical and database ratios give the backend geometric mean. Database and file
access calibrate shared Python setup. JavaScript calibrates Node. Each ratio stays within
0.8–1.25 times the middle ratio and within 0.5–3 overall. The complete module measurement
uses the corresponding three observations already present in the parallel full report.
The timeout, group wall time and hosted checks use actual elapsed time.

The JSON retains `raw_samples_ms`, `raw_base_samples_ms`, `raw_median_ms`, calibration
ratios, normalized samples and any repeat samples. On five observations, the middle three
determine whether an individual cost clearly passes or exceeds the limit. The group range
recalculates the same positive increases while omitting one paired round at a time.
If the range crosses a limit, the checker repeats its variable contributors once and pools
the evidence. A shared cost needs the same selection for its module. An unreliable reference
set triggers one new calibration and measurement of the selection. If uncertainty remains,
the merge stops. This is a sensitivity check, not a statistical guarantee.

### One full correctness run

Run `python scripts/preflight.py --full` on the clean committed branch before landing.
The successful run records the starting main and candidate IDs in the common Git directory.
The guarded merge checks that pair, the record checksum, the complete module inventory and
outcomes, and the presence of all timed cases. It reports affected module totals as warnings
when they exceed their thresholds. The report distinguishes selected work from whole modules.

When there is no matching record, including for a new two-parent candidate or a branch
predating this support, the guard runs full preflight once in its disposable candidate after
the cost check passes. This applies even when no tests changed. On an older branch use
the guarded command for this final run. Routine runs, quick checks and advisory timing
cannot certify correctness. No additional cost preview is required before the guarded command.

Numbers in branch names such as `codex/777.2-next` and changed spec filenames identify the
parent. Use `--spec 777` when needed. A conflicting explicit number is rejected. Unnumbered
work uses a branch-specific allowance. The local ledger counts only accepted candidates
reachable from the starting main. It is shared across worktrees of this clone and starts
empty on a new installation.

## Merge and recover

From a clean checkout of local main, run the checked command. The source must be a local branch.

```powershell
git status
git merge-checked codex/777-example
```

In a shell with the repository script available, `./scripts/merge-checked <branch>` forwards to
the same alias. A fast-forward tests the exact source tip. For a divergent branch, the checker
constructs a two-parent commit from the conflict-free merge tree and tests that commit. Conflicts
must be resolved on the feature branch first. The final update is a fast-forward to the verified
commit. The checker rereads main, the branch tip and its installation before issuing a short-lived
single-use authorization. The hook checks the actual old and new object IDs during Git's
`prepared` phase. A previous report cannot authorize another transaction.

**Run `git status` first after any rejection.** Git may already have written the index and
working files even though main stayed put. Inspect `git diff` and `git diff --cached`, preserve
local work, and resolve the state with the owner when needed. Never automatically reset or
stash. A direct update without matching verification reports *verifica mancante*. A matching
failed test run reports *test falliti*. Fix the branch and retry the checked command from clean
main. Read the latest local merge report in PowerShell with

```powershell
$common = git rev-parse --path-format=absolute --git-common-dir
Get-Content -Raw (Join-Path $common 'cellxplorer-merge/last.json')
```

## After two failed checked attempts

The counter belongs to the parent spec in the common Git directory. A new commit, child
or worktree cannot restart it. For unnumbered work it follows the branch. Advisory
benchmarks and internal measurement repeats do not count as merge attempts. An upgrade
can recognize the preceding checker's last failed report for the exact same proposal.

**Agents must stop, run `git status` and ask the user.** Report what failed, uncertainty,
the affected scope and the path to `last.json`. Do not click a confirmation, sign a request,
delete records, or attempt to change the branch or spec identity to clear a stop.

On Windows the owner can choose one of these commands from clean local main.

| Action | Command |
| --- | --- |
| Allow one normal retry | `git merge-checked <branch> --owner-review retry` |
| Accept any timing or confidence finding on this merge | `git merge-checked <branch> --owner-review override` |

The owner reviews the exact base, tip and proposed tree in a Windows confirmation.
The default is No. Confirming starts one checked attempt and updates main immediately
if it succeeds. A failure keeps the stop in force. The override preserves the measured
cost in the parent ledger and records any waived findings. All test assertions, fresh
full evidence, skip, timeout, policy and Git checks remain mandatory. No change to future
limits or agent permissions is implied. This is a local safeguard against accidental
updates, not a security boundary against a hostile process on the owner's desktop.

For a signed decision, use the `request.json` path printed by the guard. Keep its exact
identifiers and single-use challenge. Set `decision` to `retry` or `override`. Sign it as
described below and use `--approval`. Only the owner should sign. After a stop an existing
named exception also needs a fresh signed challenge. The old signature cannot be replayed.

## Owner-approved exceptions

Optimize first. Capture five timings, the technical reason, the attempted improvements and
the scientific or functional coverage that would be lost. An exception adjusts only the named
cost. It never excuses a functional failure, missing report, new skip or timeout. Use the
exact test ID, including any class or Node file prefix. Multiple limits require separate entries.

For an exception, the owner independently maintains a local `cellxplorer-merge/allowed_signers`
file under the common Git directory, with a line of the form `owner ssh-ed25519 <public-key>`.
Keep the private key under the owner's control outside the checkout. Agents must never create
or approve their own signing identity. No key is required for ordinary checks.

Build a JSON request from the report. Replace the illustrative fields and values below with
the real evidence and provide the request to the owner.

```json
{
  "base": "<starting main object ID>",
  "tip": "<local branch tip>",
  "tree": "<tested candidate tree>",
  "spec": "777",
  "exceptions": [
    {
      "kind": "test",
      "id": "tests.test_example.Example.test_real_process",
      "limit": 225,
      "samples_ms": [164, 171, 168, 177, 175],
      "reason": "The assertion observes the exit status of a real child process.",
      "attempts": "Removed profile loading and reduced the input to one record.",
      "coverage": "Mocking the process would lose the operating-system exit-code check."
    }
  ]
}
```

A `module` entry names one module. A `group` entry names the parent ID. For a deliberate
configuration change, a `policy` entry names the specific key, such as `group_ms`, and its
exact replacement value. An increase to a persisted named budget also needs the corresponding
specific grant. The owner signs the request locally with OpenSSH after reviewing it.

```powershell
ssh-keygen -Y sign -f <owner-key> -n cellxplorer-test-cost <request.json>
```

The signature must be next to the file as `<request.json>.sig`. Then run
`git merge-checked <branch> --approval <request.json>`. New content, another source tip,
a different parent or a different main requires fresh approval. The check still reruns.

## Verification

Run `python -m unittest tests.test_merge_gate` for deterministic policy checks. Run
`python scripts/verify_merge_gate.py` separately for real transactions in temporary repositories,
including a temporary signing identity confined to its test. That suite intentionally exercises
an isolated preflight lock, operating-system processes and timeouts. Run it outside
the normal parallel test suite to avoid distorting the measurements.
