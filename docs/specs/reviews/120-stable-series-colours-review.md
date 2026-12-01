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

Reported as pre-existing and left alone: with a saved plot open and a sample removed but unsaved, the
saved-plot card repeats thumbnail lookup, compute and a refused artifact store about three times a second.
