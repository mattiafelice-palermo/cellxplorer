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
