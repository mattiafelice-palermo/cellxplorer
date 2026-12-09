# Spec 131 review — BioLogic CV current, honest source warnings and import fixes

Spec: [131](../131-cv-current-and-backlog-fixes.md). Branch `feature/cv-current-and-backlog-fixes`.
Each round is an independent read-only review on Opus 5.5 at extra-high effort over
`main...feature/cv-current-and-backlog-fixes`, given the spec path only. Every finding was checked
against the code before it was fixed.

## Round 1 (reviewed up to 7232a1d5; fixes in 613015df)

| ID | Severity | Finding | Resolution |
|---|---|---|---|
| H1 | High | The GCPL parser-identity bump made the startup identity bring-forward re-read every BioLogic `.mpr`, silently downloading online-only OneDrive files; sources on an offline share got no new cache and dropped out of new analyses. | Fixed. The bring-forward and the preparation worker never read an online-only file unless **Download without asking** is on. A source with no `gcpl23` cache uses its existing `gcpl22` cache (the one science-equivalent bump listed in `parsing.science_equivalent_predecessor_identity`), so it stays in analyses, recompute, previews and MCP with a newer-parser notice. Tests in `test_scientific_cache_compatibility.py`. Decisions 29–30. |
| M1 | Medium | Source checks hashed previously-offline sources of complete Cells even when they were online-only placeholders. | Fixed. Source checks never hash an online-only file unless the setting is on; a placeholder whose size and time match becomes online, otherwise it is skipped unchanged. Two Spec 129 tests now expect no read (a stricter rule). Decision 31. |
| M2 | Medium | The parser bump brought back one `newer parser` badge per source. | Fixed. `newer_parser` and `continuation_source_missing` join the grouped header notices. Decision 32. |
| M3 | Medium | MCP hold-end sampling could replace a whole curve with hold ends and drop the min/max envelope. | Fixed. Hold ends use at most half of a series' points; the rest is the unchanged envelope; a note reports kept/total hold ends. Decision 33. |
| M4 | Medium | Display hold rows ignored the point budget (1,000 holds → ~2,000 extra rows). | Fixed. Capped at budget // 8, evenly spread, with a separator after each kept hold so holds never join; zoom shows the rest. Decision 9 amended. |
| L1 | Low | **Append** could poll forever when monitoring was off or paused. | Fixed. Append checks only the approved file even then, and an unreachable approval returns to waiting with a reason. |
| L2 | Low | An old browser "Download without asking" applied until the server answered. | Fixed. Off until the server answers; the browser copy is gone. |
| L3 | Low | The "…" path button was labelled "Show full path" but opened the editor. | Fixed. "Edit path (hidden start: …)". |
| L4 | Low | `skipped_complete` counted rechecked Cells; complete Cells' `changing` sources were never rechecked. | Fixed, with a test. Decision 34. |
| L5 | Low | F1, F3 and F5 had no test; the review document was missing. | Fixed: source-level tests for F1 and F3, a policy test for F5; this document. Browser checks remain pending (decision 28). |

## Round 2 (reviewed up to 2f99ab0c; fixes in dc1e16fa)

| ID | Severity | Finding | Resolution |
|---|---|---|---|
| M1 | Medium | A `changed` source that went missing and came back was flipped to `online` by a calculation, and the stored stat of the changed file then hid the change from later checks. | Fixed. `source_location.set_location_status` forgets the stored stat when a source leaves `changed`; a calculation clears `offline` only when size and time match the registered file; the online-only rule matches. Test of the exact scenario. Part B's own test now reappears with the registered stat. |
| M2 | Medium | An online-only file waiting for **Append** no longer held back later files, so the chain could be appended out of order. | Fixed. Later new files wait (`waiting_for_earlier`); only the earliest waiting file offers Append (others get 409); held-back files follow in the same check. |
| L1 | Low | The startup online-only pre-filter stat'ed network paths serially. | Fixed. Network paths are skipped (placeholders are local). |
| L2 | Low | Image-export windows chose hold ends from the whole Cell before filtering to the window. | Fixed. Window first, then the cap. |
| L3 | Low | Every interactive inspection sent download permission, so the guard never applied there. | Fixed. Permission only after the user agreed or with the setting on; a server refusal opens the Spec 129 dialog with its size and retries only those files. |
| L4 | Low | MCP dropped the right panel's derived current when the left conversion was empty. | Fixed. Panels handled independently. |
| L5 | Low | The online-only skip left an `error` summary as `pending`. | Fixed. The previous state is restored. |
| L6 | Low | Recompute never rebuilt a local readable source still on the older cache; the notice text was untrue. | Fixed. The older cache is used only when the file can't be read without a download; the notice says so. |
| L7 | Low | The derived series ignored the sample's Series appearance (always markers). | Fixed. It follows the resolved current appearance; markers hidden by default. |
| L8 | Low | Decision 4 (no other family reads the derived column) had no direct test. | Fixed. Steps, DCIR, Chargeability and Rate capability give identical results with and without the column. |

## Round 3 (reviewed up to 1fa1c94f; fixes in edd4acf1)

| ID | Severity | Finding | Resolution |
|---|---|---|---|
| M1 | Medium | The older-cache fallback stat'ed sources on request paths (previews, result-cache keys, navigation, MCP), including offline network paths (~42 s on an unreachable share). | Fixed. No file-system access for an `offline` source or a network path on request paths; only local paths pay one stat. Answers stay stable for unchanged state. Test fails if a stat is made. Decision 45. |
| L1 | Low | Held (`waiting_for_earlier`) files were fully read on every tracking pass. | Fixed. The hold is decided from the listing before any file is read. |
| L2 | Low | An Append interrupted by a restart stayed "Appending" forever and blocked other files. | Fixed. Reset to waiting at startup; the panel stops polling after 10 minutes without progress and offers Append again. |
| L3 | Low | A renamed or deleted waiting file kept blocking Append on the real one. | Fixed. Waiting entries missing from a complete listing are removed; an incomplete listing removes nothing. |
| L4 | Low | An update-after-check job could adopt a changed tail that had become online only (silent download). | Fixed. Skipped with reason `online_only` unless Download without asking is on. |
| L5 | Low | The in-app browser checks, before/after page and Part A screenshots were not made. | Pending (decision 28): starting the disposable dev servers needs an interactive approval that an unattended run cannot give. The real-file landmarks and EC-Lab parity are also pending. |

## Round 4 (reviewed up to 7de34c9a; fixes in c4a225c1)

| ID | Severity | Finding | Resolution |
|---|---|---|---|
| H1 | High | With the default start-time ordering, two or more online-only files in a tracked folder could never be appended: each Append moved the hold to the other file. | Fixed. An appended file is always read before any hold; if other online-only files are still unread it waits as `read_waiting_for_order` with its approval kept, and Append moves to the next file. Once all are read they attach in start-time order in one check. 16-case test over 2–3 files, both orders, monitoring on and off. Decisions 50 (amends 46). |
| L1 | Low | An Append held the folder-tracking lock for the whole download, stalling scheduled source checks. | Fixed. The scheduled pass skips its round while an Append holds the lock. Decision 51. |

## Round 5 (reviewed up to 4fb4c16a; fixes in c6a07cb2)

| ID | Severity | Finding | Resolution |
|---|---|---|---|
| H1 | High | A render could re-read a changed local BioLogic source under the newer reader, fail the content check, mark it a parse error and drop the Cell. | Fixed. The newer reading is used on request paths only for an `online` source whose stat matches the recorded one; anything else keeps the earlier reading and renders from saved data. Probe scenarios are tests. Decision 52. |
| L1 | Low | A waiting online-only file whose stat changed stopped holding later files. | Fixed. It keeps holding them while it settles. Decision 53. |
| L2 | Low | "Don't ask again" silently widened to folder tracking and the AI connection. | Fixed. The checkbox says so. Decision 55. |
| L3 | Low | Scheduled checks stat'ed every offline source of every complete Cell every round. | Fixed. Scheduled passes recheck each at most once a day, 50 per round, oldest first; manual checks recheck all. Decision 54. |
| L4 | Low (pre-existing) | A request-path reparse (e.g. after cleaning the cache) downloaded an online-only file silently. | Fixed. Not read unless Download without asking is on; the Cell is left out with an "online only" notice. Decision 56. |

## Round 6 (reviewed up to bf4d6743; fixes in 5c0b412e and the commit recording this round)

| ID | Severity | Finding | Resolution |
|---|---|---|---|
| M1 | Medium | A network source marked `online` still resolved to the newer reader, so a render could hash it over the share, fail on a grown file, mark it a parse error and drop the Cell. | Fixed. A network source keeps its registered earlier reading whenever that cache exists, with no stat on request paths; the startup bring-forward or Update from source builds the newer one. Decision 57 (amends 40, 45, 52). The notice's short label no longer says "Recompute to update" (untrue for network files); it says plots use saved data. |
| L1 | Low | A file written during its header read could be listed as damaged. | Fixed. The after-read stat check also runs on the exception path. Decision 58. |
| L2 | Low | Retry on a settling waiting file dropped its hold on later files. | Fixed. Retry keeps the hold. Decision 59. |
| L3 | Low | After changing a watch's pattern, stale waiting entries blocked Append on real files. | Fixed. Unmatched waiting entries are dropped on save and on each check. Decision 60. |
| L4 | Low | The online-only guard stat'ed network paths. | Fixed. No stat of network paths, mapped drives included. Decision 61. |
| L5 | Low | The canonical-data doc described an older identity rule. | Fixed. |

## Round 7 (reviewed up to a68f6717; fixes in c5088707)

| ID | Severity | Finding | Resolution |
|---|---|---|---|
| H1 | High | Continuation inspection (Files tab, folder tracking, MCP continuation tools, Cell merge) treated every older-reader BioLogic source as missing its cache, read its header on the request thread and built it in the background, downloading online-only files and reading network files each poll. | Fixed. An existing chain source is inspected from its registered earlier cache (timing is identical); an online-only file with no cache is never built unless Download without asking is on; builds use the stored identity, so no header is read on the request thread. Decision 62. |
| M1 | Medium | An Append's download ran inside an open database write transaction, locking out other writes. | Fixed. The write transaction is ended before any read or download. Decision 63. |
| L1 | Low | One download permission covered every file in a request, including files the user was not asked about. | Fixed. The app sends the exact paths the user agreed to; others are refused and asked about again. Decision 64. |
| L2 | Low | Sources with derived CV current lose the Spec 058 fast navigation arrays, more widely than decision 8 said. | Not changed (needs a format bump); decision 8 now states the reach plainly for the owner. Decision 66. |
| L3 | Low | Cache cleanup could evict the only cache of an online-only source. | Fixed. Online-only sources are protected like offline ones; Storage shows an "Online only" badge. Decision 65. |

## Round 8 (reviewed up to f63b5542; fixes in 4c7d6a19)

| ID | Severity | Finding | Resolution |
|---|---|---|---|
| H1 | High | Cycles analyses of 4+ Cells computed in the shared worker marked every source "can't be found" (the worker's sources carry no path, and round 2 replaced an existence check with a stat), and the offline→online reset never ran for them. | Fixed. The worker makes no source check; the owner process applies the source-status rule after the merge. Serial and worker notices match (parity test). Decision 67. |
| L1 | Low | One online-only source with no cache produced three notices, one of them ("Recompute prepares it") untrue. | Fixed. An online-only source gets only its own notice; a missing source no longer gets the gray notice but keeps the red "left out" notice, which is the only one saying the Cell is left out. Decision 68. |
| L2 | Low | The AI `list_sources` tool reported earlier-reader BioLogic sources as "not prepared". | Fixed. Same reader resolution as continuation inspection. Decision 69. |
| L3 | Low | The per-file CP preview route re-read files after the bump without the guard. | Fixed. It uses the registered cache or reads only a local, online, unchanged, not-online-only file; otherwise 409. Decision 70. |

Also noted outside this diff (pre-existing on main): the Cycles worker can fail with `'WorkerCell' object has no attribute 'tests'` for Cells without mass/capacity rows; flagged as a separate task.

## Round 9 (reviewed up to 2af9c320; fixes in 11839510)

| ID | Severity | Finding | Resolution |
|---|---|---|---|
| M1 | Medium | With monitoring off, an Append downloaded the file but left it "still preparing" for good, because nothing re-ran the inspection after its cache build. | Fixed. The Append's check waits (up to 3 minutes, ends at shutdown) for the builds it started; if still not ready the file shows "Preparing" with Retry, which re-runs the check even with monitoring off. The panel refreshes the Cell when the attach finishes. Decision 71. |
| M2 | Medium | Large Cycles cache misses stat'ed every source sequentially on the request thread (an unreachable share could wait an SMB timeout per source). | Fixed. Offline network sources are not stat'ed; other network stats run on 4 threads within a 2-second budget, and unanswered sources keep their stored status. Serial and worker paths match. Decision 72. |
| L1 | Low | Steps and DCIR read nothing for a BioLogic source before its newer cache existed, and cached the empty result. | Fixed. These families read the registered earlier cache until the newer one exists; the result key names the reading used. Decision 73. |
| L2 | Low | The CP preview refused with "isn't prepared yet" although the newer cache existed. | Fixed (narrowly): it previews from the prepared cache. Decision 74. |
| L3 | Low | Scheduled checks never cleared stale offline marks on earlier sources of running Cells. | Fixed, with the same daily and per-round limits as complete Cells. Decision 75. |
| L4 | Low | Rechecked offline sources were always fully hashed. | Fixed. A stat equal to the registered stat clears the mark without hashing. Decision 76. |

Also noted outside this diff (pre-existing): portable-report import hashes every registered source, which downloads online-only files; flagged as a separate task.

## 131.1 implementation (not a review round)

[Spec 131.1](../131.1-simplify-cv-current-and-online-only.md) simplified the branch before one more review.
Part 1 (CV current computed when read) was not feasible: the cached raw Parquet has no `dq`, so nothing of the
`gcpl23` bump machinery or its tests was removed. Part 2 removed folder tracking's **Append** and what served
it. Tests removed or replaced with it:

| Test | Why |
|---|---|
| `test_cell_folder_watch.OnlineOnlyFolderWatchTests.test_a_new_online_only_file_waits_with_its_size_until_append` | Replaced by `test_a_new_online_only_file_waits_unread_and_is_added_once_downloaded` (same unread checks; added once local instead of by Append). |
| `…OnlineOnlyFolderWatchTests.test_only_a_waiting_file_can_be_appended_and_append_checks_the_folder_at_once` | The Append route and `approve_candidate_download` are gone. |
| `…OnlineOnlyFolderWatchTests.test_append_runs_the_folder_check_even_when_tracking_is_not_active` | `run_watch_now` is gone. |
| `…OnlineOnlyFolderWatchTests.test_append_with_monitoring_off_appends_only_the_approved_file` | `run_watch_now` and the narrow `only_paths` check are gone. |
| `…OnlineOnlyFolderWatchTests.test_an_append_the_check_cannot_reach_returns_to_waiting_with_the_reason` | No Append whose outcome must be reported. |
| `…OnlineOnlyFolderWatchOrderTests.test_a_file_held_by_a_settling_waiting_file_is_held_in_a_narrow_check_too` | The narrow check and `read_waiting_for_order` are gone; a settling holder is still covered by `test_a_waiting_file_that_changes_still_holds_later_files` and the Retry test. |
| `…OnlineOnlyFolderWatchOrderTests.test_only_the_earliest_waiting_file_can_be_appended` | Replaced by `test_online_only_files_are_added_in_order_as_they_are_downloaded` (a later file downloaded first still waits). |
| `…OnlineOnlyFolderWatchOrderTests.test_append_with_monitoring_off_lets_the_held_back_files_follow` | `run_watch_now` is gone. |
| `…OnlineOnlyFolderWatchOrderTests.test_a_renamed_waiting_file_no_longer_blocks_append` | Renamed `test_a_renamed_waiting_file_no_longer_holds_later_files`; same pruning and incomplete-listing checks. |
| `…OnlineOnlyFolderWatchOrderTests.test_an_append_left_unfinished_waits_again_after_a_restart` | The startup reset (`reset_interrupted_appends`) is gone. |
| `…OnlineOnlyStartTimeOrderTests.test_every_online_only_file_is_attached_in_start_time_order` | Replaced by `test_online_only_files_are_attached_in_start_time_order_once_all_are_downloaded` (2–3 files, both orders); the Append, hydrate and monitoring dimensions are gone. |
| `…OnlineOnlyStartTimeOrderTests.test_a_read_file_waits_with_a_clear_message_and_is_not_offered_again` | `read_waiting_for_order` is gone. |
| `…FolderWatchPassLockTests.test_the_scheduled_pass_skips_while_an_append_holds_the_lock` | The folder-pass lock is gone. |
| `…FolderWatchWriteTransactionTests.test_an_append_downloads_with_no_write_transaction_open` | No Append's check; the scheduled-pass test is kept. |
| `…AppendWaitsForPreparationTests` (four tests: waits for the cache, still preparing then Retry, Append re-approves, shutdown ends the wait) | The Append's preparation wait and `append_preparing` are gone. `test_the_scheduled_pass_does_not_wait` is kept, as `StillPreparingTests`. |
| `frontend/tests/folderTrackingPolicy.test.ts`: "an online-only folder candidate offers Append instead of Retry" | Replaced by "an online-only folder candidate waits, with no Append and no Retry". |
| `folderTrackingPolicy.test.ts`: "the panel keeps checking while an Append runs…", "an Append that never finishes…", "a file an Append left preparing…" | The panel's Append polling, 10-minute stall and preparing state are gone. |

`test_a_later_local_file_waits_for_an_earlier_online_only_file` and `test_a_held_file_is_not_read_until_it_can_follow`
were kept, with the file downloaded (no longer a placeholder) instead of appended.

## Round 10 (131.1) (reviewed up to e8c52a82; fix in 220dc42e)

| ID | Severity | Finding | Resolution |
|---|---|---|---|
| M1 | Medium | Part F2 lost focus in its most common case: removing the active card made the next card active, its idle preview replaced the draft list before the focus frame ran, the effect cleanup cancelled that frame, and the target had already been cleared, so focus fell to the page (`InboxPage.tsx`). | Fixed in 220dc42e. The request lives in `useFocusAfterRemoval` and is kept until focus is applied; a re-render cancels only the frame and schedules a new one. `frontend/tests/focusAfterRemoval.test.ts` reproduces the three-file scenario and fails without the fix. |

Deferred to the owner (not fixed, per the owner's triage rule):

| ID | Where | Scenario |
|---|---|---|
| L1 | `frontend/src/components/OnlineOnlyDownload.tsx` ~37-47 | A failed save of **Download without asking**, before the server ever answered, leaves `true` cached, so downloads then proceed without asking. |
| L2 | `backend/app/routers/library.py` ~1774-1787 with ~2091-2096 | Never-stamped online-only or error rechecks take all 50 scheduled slots every round, starving the other offline sources. |
| L3 | `backend/app/services/cell_folder_watch.py` ~707, ~877, ~946, ~1020-1035 | Committing before the reads lets a concurrent Ignore succeed, and the check then attaches the ignored file anyway. |
| L4 | `frontend/src/features/analyses/editor/AnalysisEditor.tsx` ~1268 and `frontend/src/components/ContinuationManagementPanel.tsx` ~464/507/509 | The new online-only light blue sits beside unrelated blue info badges and alerts. |
| L5 | `frontend/src/features/analyses/editor/policies/sourceAvailabilityNotice.ts` ~114/118 | The `source_changed` and `continuation_source_missing` popover texts ignore singular/plural. |
| L6 | `backend/app/services/cell_folder_watch.py` ~59-68, used ~700-704/790-794 | The held-file message can wrongly say the holding file is online only when it is a local file settling. |

## Round 11 (131.1, reviewed up to 8772427e)

No critical, high or medium findings. The focus hook and the `reader_identity` module were checked against their
previous behaviour line by line; no caller keeps a copy of the rule, no import cycles, no new start-up imports.

Deferred to the owner (not fixed, per the owner's triage rule):

- **F1** `reader_identity.py` ~353 and ~299: the CP file preview and the request-reparse rule still check a network
  file's existence on the request thread (as main did), contrary to the module docstring; an unreachable share can
  block that request for the SMB timeout.
- **F2** `tests/test_reader_identity.py` ~27-37: the registry guard test derives a format's current revision from
  its first extension, which is wrong for Maccor Excel and Maccor binary, so a valid Maccor entry would fail it.
- **F3** `sourceAvailabilityNotice.ts` ~119-120: the "earlier file reader" explanation describes the fallback as
  universal; for an undeclared older identity it is untrue.
- **F4** (docs): the spec index and the 131.1 status/size table were out of date; refreshed as bookkeeping in the
  commit that records this round.

## Browser check (2026-12-09, after rounds 10–11)

Done in the in-app browser at 1440×900 against disposable "before" (main) and "after" (branch) copies, with synthetic
cell 217/219-like BioLogic files. Screenshots: `tmp/spec-131-before-after/index.html` (untracked).

Confirmed: Part A CV current (hold 2 at 0.733 → 0.490 mA under the plateau; 219-like rebound), Part B one notice with
popover below the title that clears after "Check and update", Part C folding, caret at the end and Forward, Part D
damaged group without Retry and the location "Ready", Part E online-only waiting file holding the next one, and Part F
(gray similar-file badge, Quick access placeholder, no "update while rendering" warning, focus to the next card).

Changed during the check at the owner's request (committed separately, preflight passed afterwards):

- the current folder in the Load cells path shortens from the left, and the path has no scrollbar (7a6015c5);
- Shift+click selects a range of import review cards (16698d00) and of folders in the file list (2399d978);
- a refresh icon on Quick access looks again for shortcuts and drives (2399d978).

Noticed, not changed (for the owner's end-of-cycle list): the search-location card does not update by itself after a
scan until the page is reloaded (also on main); the folder-tracking status line shows the raw code
"candidates_pending"; at a very narrow window the Load cells search box overlaps "Hide folders"; a React style
warning from the Time/Capacity cycle navigation (also on main). The attach-after-download step of Part E could not be
exercised with the available test files (all duplicates); the automated tests cover it.

## Deferred items fixed (owner, 2026-12-09)

All in the commit "Spec 131: fix the owner's deferred review items". Net non-test lines added per item; decisions
16–23 in `docs/specs/131.1-simplify-cv-current-and-online-only.md`.

| # | Item | Net lines | Test |
|---|---|---|---|
| 1 | Download without asking: a failed save with no answer yet resets the query, so the value is off until the server answers | +2 | none (React Query wiring) |
| 2 | Folder check: an Ignore that lands mid-check wins; the stored status is re-read before attaching and before deleting rows | +35 | `IgnoreDuringCheckTests` |
| 3 | "Earlier file reader" explanation: the fallback list is stated only for a change that adds display data | 0 | `sourceAvailabilityNotice.test.ts` |
| 4 | Scheduled rechecks: an online-only or failed recheck is stamped, status unchanged | +5 | `test_an_online_only_or_failed_recheck_is_stamped_and_keeps_its_status` |
| 5 | Gray, not blue, beside online-only light blue: `newer_calc` badge, source-chain alerts, folder-tracking file badges | 0 | `importNoticeColors.test.ts` now covers `ContinuationManagementPanel.tsx` |
| 6 | Singular/plural in the `source_changed` and `continuation_source_missing` explanations | +1 | `sourceAvailabilityNotice.test.ts` |
| 7 | Held-file message names the holder's state (online only, or still changing) | +6 | `test_a_waiting_file_that_changes_still_holds_later_files` |
| 8 | Network paths: request-reparse rule and CP preview decide from the stored status, no stat | +10 | `test_a_network_source_is_decided_by_its_stored_status_without_a_stat` |
| 9 | Registry guard reads each format's own declared identity | 0 (test only) | `test_the_guard_uses_each_format_s_own_revision` |
| 10 | Search-location card keeps polling while the page is hidden | +3 | none; backend states confirmed live with a disposable indexer |
| 11 | Folder-tracking status line in plain sentences | +18 | `folderTrackingPolicy.test.ts` |
| 12 | Load cells toolbar wraps at narrow widths instead of overlapping | +1 | browser check pending |
| 13 | Cycle-position trigger: inert nested selectors dropped (Mantine's focus ring remains) | −8 | none |

Browser re-check after these fixes (2026-12-09): the search-location card updates by itself after adding a location
(item 10); the Load cells toolbar wraps without overlap at a 780 px window (item 12); folder tracking shows plain status
sentences and gray badges (items 11, 5). Item 14 was exercised with three unique synthetic BioLogic parts: part 2 marked
online-only waited with its size and held part 3; after it became local, tracking added part 2 and then part 3 in order.
