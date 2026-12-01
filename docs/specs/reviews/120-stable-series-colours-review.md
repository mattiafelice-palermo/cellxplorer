# Spec 120 independent review

Reviewer: Fable 5.2. Implementer: Opus 5.5. Date: 2026-12-01.
Branch: `feature/stable-series-colours`.

The reviewer worked on an isolated copy of the branch with its own library, received the spec and the
diff but not the implementer's conclusions, and reproduced each finding. The implementer reproduced
every finding again before changing anything.

## Round 1 — `fb4ba240`. Verdict: changes required

| Id | Severity | Finding | Disposition |
|---|---|---|---|
| F1 | minor | `color_slots: null` stopped the analysis page from rendering. | Fixed. Anything but a plain map counts as unassigned. |
| F2 | major | A Time/Capacity group row showed the first member's opacity, width, dash and markers, so one step of Opacity rewrote a member a rule had styled differently. | Fixed. Every field summarises all members and shows Mixed. |
| F3 | major | Ten mutations of the wiring (edits, saves, dead-group cleanup, card signatures, retained render spec, panel, simple tabs, blur repair, export plan) passed every test. | Fixed. The wiring is pure functions with tests. Nine mutations now fail; the tenth was equivalent, because the export plan carries no colour, and its slots were removed. |
| F4 | nit | The changelog promised stable colours after removal in every tab. | Fixed. |
| Q1 | open question | When the server had already dropped a group, the mounted editor could show colours that a reload would change. | Fixed. The server's slots are adopted with its selection. |
| Q2 | open question | Deleted group IDs are reused; a stale key stays until the next save. | No change. Reconciling drops dead keys and never duplicates a slot. |

Amendments judged by the reviewer: the `custom_colors` rule is justified (54 further old-versus-new
cases, no difference outside the approved list). Drawing C-rate asymmetry lines is justified but changes
behaviour outside the approved colour list and needs the owner's sign-off.

## Round 2 — `5ecd0963`. Verdict: changes required

Every round 1 finding closed. New:

| Id | Severity | Finding | Disposition |
|---|---|---|---|
| R2-F1 | minor | One step on a Mixed number field wrote the minimum to every member, because Mantine steps an empty field from 0. A consequence of the F2 fix; the multi-select form already did it. | Fixed in both forms: stepping starts from the first line's value. |
| R2-F2 | minor | Seven mutations of the new glue passed every test, including one that brought F2 back. | Fixed. The decisions moved into pure functions; call sites and memo dependencies are pinned. |
| R2-N1 | nit | `823f4b4c` carries no changelog line of its own. | Accepted. The line goes with it if it reaches `main` separately. |

`823f4b4c` (blank Time/Capacity plots) was judged on its own: complete, minimal and safe on top of `main`.
Covered live: PNG, portable export and import, Cycle shading, dark theme, 1366x768, two mounted editors,
and old-versus-new timing of the modal, stepping and a colour drag with 14 Cells.

## Round 3 — `4a0bec42`. Verdict: **clean**

No findings. Every round 2 mutation now fails a test, as do six new ones. A seventh, accepted as a limit,
is covered by an assertion added afterwards.

## Not verified

Several voltage channels live (the fixture Cells have none), the server-already-clean group cleanup in a
mounted editor, pan smoothness, style presets and importing samples from another analysis through the UI,
the installed desktop app, real zoom, and an older app version reading a new spec.

## Pre-existing, reported for their own changes

- With a saved plot open and a sample removed but unsaved, the saved-plot card repeats thumbnail lookup,
  compute and a refused artifact store about three times a second.
- Leaving an editor with unsaved edits after its replicate group was deleted elsewhere saves the dead
  group entry again, and a deleted group's ID is reused by the next new group. Together, an analysis can
  gain an unrelated group.
- The stacked Time/Capacity view does not redraw a Cell that is hidden and shown again.
