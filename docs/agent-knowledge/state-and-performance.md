# State, caching, and performance

## Electrode display names

Time/Capacity channel naming is presentation state under the Cell/group source
key's `series_overrides.channel_naming`. It stores the base name, three chosen
label strings and optional working/counter label inversion with the plot.
Settings stores only the reusable choices; changing those choices never renames
an existing plot. `resolveSeriesStyle` resolves names for live figures, previews
and native export plans. Channel identities, arrays and export quantity columns
retain their original measurement meaning. A Cell's ordered source chain shares
one plotted series identity; label inversion applies to that whole plotted sample.

The analysis sample sidebar must merge the current library's Cell names with
the last saved selection details. A newly added sample is already in the live
selection before the saved AnalysisFull response includes it.

## Scientific preset creation

Inline material and area preset creation appends through dedicated Settings
endpoints under a SQLite immediate transaction. The client must use the returned
whole list to refresh the shared React Query key; sending a stale picker list
back as a replacement would lose presets added in another editor. The selected
Cell's metadata is saved separately from the reusable preset.

Settings list replacement requires the editor's `expected_presets` baseline;
compare and write under the same immediate transaction. A stale save must
conflict rather than delete an inline addition. Background query refreshes must
preserve dirty preset forms and their original baseline until explicit reload
or successful save.

## Import completion

Import directory listing is read-only. Recents are staged from the parent
folders of explicitly located source files in the registration/attachment
transaction, so browsing, previews and cancelled imports cannot populate them.
Do not use the recent list as browsing history. The picker keeps its bounded
successful-visit stack per open dialog; its last-visited startup path is a
separate local preference. Failed requests and refreshes do not add visits.

Relational registration commits before scientific preparation starts. The
registration job's `cache_handoff_complete` and linked `cache_job_id` are
published only after final durable registration bookkeeping. A separate global
job-list snapshot cannot establish readiness. Automatic dialog closing requires
an explicit no-cache handoff or the exact linked import-cache job with every
item ready and complete ready counts. Completed jobs can contain failures,
stale results or missing sources; they are not automatically successful.
Unknown or failed preparation retains manual return after the commit boundary.

The registration job publishes `created_cell_ids` with its commit marker. The
import dialog hands those IDs to the Cell Database when it closes. Use that
batch identity for row feedback because a library refresh can also finish
sorting, filtering, or updating an existing cell.

The Cell Database keeps the import dialog mounted between imports. Reset both
the synchronous handoff guard and the button's pending state when the dialog
opens. Verify two successive imports from the same screen without reloading.

## Input events and deferred React updates

Capture an input's `event.currentTarget.value` in the change handler before
queueing a functional state update. React clears `currentTarget` after event
dispatch; retaining the event inside an updater can crash on a later render even
without event pooling. Keep functional updates to merge with current modal state,
including preserving `null` when a dialog has closed. The save/rename modal
regressions in `frontend/tests/analysisSaveInputEvents.test.ts` execute production
handlers after dispatch cleanup, with intervening state changes and cancellation.

Keep a text field's draft out of a large component's state. Before Spec 131 C the Load cells
path draft was state of `ImportFilesystemPickerModal.tsx`, so every key press (typing,
Backspace, Delete) re-ran that whole ~2,170-line component: every hook and memo dependency
check, the unmemoised derived values, the visible window of folder rows, the mounted (even
when hidden) `IndexedSourceSearch`, Quick access, the review panel and the preview. That was
the visible per-key lag. `ImportPathEditor` (`components/ImportAddressBar.tsx`) now owns the
draft and calls the picker only on Enter, Escape, blur, or to clear a shown error;
`frontend/tests/importAddressBar.test.ts` runs the production editor under a minimal hook
runtime and asserts no key press reaches a picker setter. Apply the same split to any other
search or filter field inside a big modal whose value is only needed on commit.

## Import readability and source identity

Import discovery checks Cell ownership before disabling a source. Removing a Cell can
retain a source row and cache if its original file was offline or changed. Once
accessible, the picker can select that file and registration reuses the row by hash.
Folder screening, header hints and indexed search share the same ownership query.

Header hints remain cheap and provisional. A terminal adapter `SourceFormatError`
from canonical parsing is retained in the bounded, process-local
`source_readability.py` registry, tied to resolved path, size, mtime, ctime and
inode. At rejection/identity boundaries the registry binds both the supplied
lexical path and resolved identity path to that one rejection. Lookups begin with
the normalized lexical key and a miss performs no filesystem I/O, including for
clean indexed-search rows; only an actual rejection hit resolves/stats the file
to validate identity. Modification, replacement, successful parsing, eviction,
and registry clearing remove every alias for the affected rejection. Keep the
registry bounded by unique rejections and never resolve every queried row.
Transport failures, cancellation, cache-write failures and readable sources with
no complete cycles do not establish unreadability. Header hints, inspection and
indexed results must respect a known semantic rejection of that exact identity.

New MPR selections default to Permissive. Both readers require a supported binary
layout. A shared header rejection disables the file in either mode. When only
Safe interpretation fails, the picker checks the Permissive header before disabling
exploratory voltage access. A blank protocol alone says nothing about eligibility.
Standalone technique code `0x1d` is PEIS, as confirmed by the paired EC-Lab
sequence program. Label it in the picker without registering a cycling adapter.

`source_error_messages.py` presents known BioLogic failures in scientific language
while metadata `error` and the registry's `diagnostic` retain the raw reason.
Incomplete blocks, unsupported layouts and ambiguous execution/capacity ownership
are distinct explanations. Never use generic corruption claims for unsupported
semantics. Only concrete `InvalidSourceFormatError`/`UnsupportedSourceFormatError`
classes establish semantic rejection: base adapter errors can wrap temporary open
or access failures. Those metadata failures retain `error_kind=None` and remain
retryable through header hints, inspection, registry and route responses.

The picker shares rejection state across filesystem and indexed results and
prunes inclusion before Continue. Error rows remain focusable/clickable. Refresh
rechecks server identity and advances a request generation so late previews or
header callbacks cannot reapply obsolete state, including a same-size/same-mtime
replacement. Every terminal continuation inspection must retain its established
content hash even when metadata eligibility fails: the preview callback uses it
to bind the error to the focused source before removing selection. Verify this
through an actual preview/import-picker interaction, not policy tests alone.

## Scoped scientific cache compatibility (Spec 090)

BioLogic-only interpretation changes use the BioLogic adapter identity, preserving
Neware parser identities and the shared calculation version. Reserve global
CALC_VERSION changes for shared scientific meaning changes.

`scientific_cache_compatibility.py` declares one reviewed equivalence: calculation
versions 1.6.4 and 1.6.5 for valid `nb:...:r...` and numeric `nx:...:r...` Neware
identities. The 1.6.5 change only affected BioLogic cohort stitching; it changed
neither shared per-source cycle calculations nor prepared phase/capacity transforms.
Cycle reads/readiness and prepared reads/preparation try exact artifacts first,
then the equivalent calculation version at the same content hash and parser
identity. Keep files in place; only ordinary LRU access stamps change on reads.
Prepared payloads validate their actual calculation version and exact raw layout,
shape and schema before reuse. Never broaden this to BioLogic, unknown identities,
other calculation versions or different parser/raw generations without proof.

Fresh writes still use current identities. Startup and portable-import currentness
must use `cache.has_cycles`, not a direct current-version filename existence test.
`cycles_path` remains an exact write destination; `existing_cycles_path` is the
read resolver. Analysis response keys and saved provenance are unchanged. Tests
exercise actual startup selection, builds, selective prepared reads, portable
round trips, immutable cache bytes and format-isolated result fingerprints.

## MPR mode and cache ownership (Spec 084)

Source metadata persists requested MPR mode and actual interpretation separately.
Permissive parser identities append `:p1`; all rebuild/refresh, preview, inspection
receipt, continuation and portable-source paths must resolve that source mode.
Do not resolve an existing source through extension-only Safe identity. Header
inspection caches include mode, and a Permissive success must not erase remembered
Safe rejection. Mode lookup prefers the scalar parser identity to avoid loading
deferred full headers on a list request.

The import picker offers per-source Permissive recovery beside rejected MPR rows
and in the error panel. Reuse the same registration/offline eligibility at every
recovery affordance. Switching modes must retain both mode/version rejection
facts: only Refresh or source identity change can invalidate a known failure.
Update the mode ref synchronously before projecting staged selections. A row
with an enabled recovery button must not inherit `aria-disabled=true`, because
that makes the nested action inaccessible; keep the selection checkbox disabled
until the current mode is eligible.

Concurrent Safe and Permissive cache writers can share one content hash while
writing different identity-specific paths. Pending ownership must track every
writer until all finish; one completing writer cannot remove another's cleanup
protection. Raw-layout provenance recognizes `exploratory_unverified`, preventing
ready exploratory caches from being reparsed on every use. Persist bounded
interpretation diagnostics with original record examples without reading full
raw data on the UI path.

Standalone portable HTML owns visible interpretation notices independently of
client-supplied figures. Source summaries preserve mode/outcome/diagnostics;
matching local library sources remain authoritative on reimport. Legacy embedded
cache descriptors cannot cross Safe/Permissive namespaces in either direction.

## Indexed source discovery

Spec 060 owns a disposable local `search-index/catalog.sqlite` separate from the scientific
database. Preferences use `AppSetting.import_search`; catalog corruption/schema mismatch can
quarantine and rebuild this catalog without modifying Cells, SourceFiles, or scientific caches.
`import_search_index.py` owns one cancellable spawned discovery worker. Discovery publishes
all filename batches before headers, and atomic spool files allow bounded cancellation even when
an SMB read or IPC batch stalls. Partial/offline traversal must retain unseen entries and previous
mapped-drive/UNC identity. Header enrichment validates size/mtime again; failed identity checks
clear unvalidated metadata and leave a retry state.

Spec 097 splits full-scan header enrichment into at most four persistent spawned
readers (`import_search_headers.py`). The parent streams a fixed local SQLite read
snapshot and is the only catalog writer. Each lane has one outstanding fact, an
explicit reader-start acknowledgement, and its own 45-second deadline starting at
dispatch, including startup and spool access. Sibling results never renew it.
Results may publish out of order; completion counts advance once per applied fact,
against the fixed snapshot total. A stalled/crashed active reader clears only its
identified fact's metadata, while other lanes continue. Exit before acknowledging
a source gets one replacement within the original deadline; repeated startup
failure interrupts visibly rather than blaming an unread source. A process that
already delivered a result and exits with the next request still unread in its
input spool does not spend that source's replacement: the source is re-queued with
a fresh deadline (check the spool before `retire` removes it). Spending it there
let two exiting readers in a row abort a whole header pass. Final results
are drained after exit, including temporary access-lock retries under that deadline.
Cancellation closes all lanes before their disposable spools are removed; no nested
process pool or shared parser state is used. Incremental watcher deltas retain the
existing serial worker and recovery rules. `header_readers=0` is the unchanged legacy
full-scan path for benchmark comparisons, not a persisted user setting.

Spec 100 holds new header work off while the user navigates (`index_admission.py`). Spec 127
refines it. A fetch of `/api/import-search/query` with `X-CellXplorer-Refresh: 1` is not foreground
work; the search list marks only refetches of its last successful query key, so typing, filtering,
paging and Retry still count. A lane that finishes while admission is withheld is paused, not
stopped: it keeps its process, spool and reader slot but holds no source, takes work first when
admission returns, and is stopped after `IDLE_READER_GRACE_SECONDS` (10 s) of continuous withheld
admission or as soon as no work remains. Before this, a 1-second blip from the picker's own 2-second
refresh killed warm readers, so every header paid a spawned-process cold start. Deadlines and
active sources are unchanged by pausing.

`_enrich_headers` must not hold a catalog transaction while readers run: an open read snapshot
blocks WAL checkpoints for the whole pass, the WAL grows (82 MB was observed) and every catalog
reader scans it. It fixes the ordered candidate keys in one short transaction, loads full rows in
256-row chunks joined to the current membership/generation (a vanished candidate is skipped but
still counted in progress), and publishes through one `apply_batch` per 32 results or 0.5 s. The
time bound relies on the `tick` callback `read_headers` calls each scheduling round. On
cancellation, results received before it was observed are flushed; later ones are not. Catalog
parity is locked by `tests/test_import_search_parity.py` against a snapshot captured from the
pre-Spec-127 code; regenerate it only on purpose with `scripts/capture_import_search_parity.py`.
`scripts/benchmark_header_pass.py` measures headers/s, reader starts, peak WAL and transactions
on a disposable local corpus with a simulated refresh.

Spec 127.1 lets each reader process hold up to `header_threads` sources at once (default
`DEFAULT_HEADER_THREADS`, at most `MAX_HEADER_THREADS` = 6 because the input spool backpressures at
eight frames). Threads only overlap SMB round trips; process count stays at four so a blocked
native or network call can still be killed. Blame stays per file: a single-flight process follows
the Spec 097 rules above, while a multi-flight process that times out, answers late or exits is
killed after draining its final frames, and every unfinished source it held is retried alone in a
single-flight process with a fresh deadline (an isolation queue that takes the first free slot).
Only a source that fails alone becomes unavailable, so a hung source costs at most two deadlines.
Lanes carry an `inflight` dict, not one `fact`; a paused lane is one with nothing in flight.

`.ndax` headers (Spec 130 B) are read through `range_reads.ReadThroughFile`: one request for the
file's last 64 KiB + 22 bytes (end record and central directory), then one `prefetch` of every
`.xml` member's extent, so a typical header costs 2 read requests instead of 4. On an SMB share each
request is a round trip; counting requests on the OS file object (`tests/test_range_reads.py`) is
the reliable local check. Keep its minimum miss at 128 KiB or more: Python 3.14's buffered file
already reads 128 KiB per request (`io.DEFAULT_BUFFER_SIZE`), so a smaller minimum turns one
buffered read into several. It opens by path like `zipfile` does, not through `header_io`.
**What a file costs on the owner's SMB share (Spec 130 A1, 30–36 ms round trip, office network
and VPN).** Measured with `scripts/benchmark_network_reads.py --modes file-costs` (141 files, VPN):
a path `stat` 160 ms, a file's first open 211 ms, an `os.fstat` of the open handle 63 ms, closing
0.1 ms, and a second open of the same file after closing 64 ms; a 64–128 KiB read is one round
trip. So per-file work on the share is bound by opens and stats, not reads: halving a header's read
requests (Spec 130 B) changed nothing measurable, while removing a first open saves about 0.2 s and
removing a reopen about 0.06 s (an earlier uncommitted probe's 0.1 ms reopen was not reproduced). Count opens and path stats first when optimizing a per-file
network path. The server's own cache also matters: a top-speed read of files the server had not
just read took twice as long. Measure with `scripts/benchmark_network_reads.py` (its `file-costs`
mode times the stat, first open, `fstat` and reopen per file), splitting the files with
`--select even|odd` so each run starts on files the computer has not just read. The benchmark
turns logging off: library warnings name the file they failed on, and its output must never.

Indexing an `.xlsx` (Spec 130 C) goes through `parsing.index_workbook`, which runs the same reader
calls inside `neware_excel.shared_workbook(path)`. Readers get their ZIP archive from
`neware_excel.workbook_archive(path)`: inside the block, one lazily opened archive over the
read-through file (a per-context registry, so header threads never share one); outside, an open by
path, so import is unchanged. Keep new workbook readers on `workbook_archive`, not
`zipfile.ZipFile(path)`, or indexing opens the file again. Signatures stayed unchanged on purpose:
tests mock these readers and assert their calls. python-calamine still opens the file itself: it
copies a file object wholly into memory, so never give it the read-through object. To count opens
and requests, patch `io.open` and `builtins.open` with a counting `FileIO` and count
`python_calamine.load_workbook` calls (`tests/test_workbook_index.py`). The shared archive's
read-through file is capped at about `range_reads.WORKBOOK_MAX_HELD_BYTES` (4 MiB; the tail and the chunk being read are kept): a reader that reads a
whole shared-string table would otherwise keep it in memory until the block ends.

Header-only MPR reads use `header_io.py` on Windows: a buffered raw descriptor
avoids FileIO's implicit full-stat query, and FileBasicInfo/FileStandardInfo supply
the size/mtime fingerprint. All three MPR checkpoints remain; full scientific record
reads retain their original I/O. The indexer still checks the path after metadata
extraction using narrow path attributes, rejecting reparse points and directories.
Unsupported native queries and non-Windows platforms use standard-library fallbacks.
Never reuse a discovery snapshot as a later change check. Native-query performance
depends on filesystem/client caching: validate concurrent writer freshness as well
as static parity. Independent-process SMB validation is not a different-machine test.

Windows termination may outlive a short join. Keep a delayed process, its spool and
its global reader-capacity slot owned by a reaper until exit is confirmed, without
abandoning sibling cleanup. Healthy lanes take pending work before new facts so
delayed cleanup cannot starve a queued source. New source deadlines start only on
dispatch; a retry of an already-dispatched source retains its original deadline.
Spool enumeration must propagate access errors (`Path.iterdir`, not Python 3.14's
error-suppressing glob). Producer enumeration and atomic rename share one bounded
publish retry budget; coordinator request publication yields immediately on locks.

The atomic spool publish boundary does not guarantee immediate read/delete access
on Windows. `BatchSpool.get()` retries only PermissionError within one monotonic
caller timeout shared by empty polling, reading and acknowledgement. Parse a batch
once, retry only unlink afterward, and deliver it only after successful deletion.
Expiry preserves the access error and unconsumed file, not `queue.Empty`; malformed
JSON and other I/O failures remain immediate. Never skip a locked first batch,
renew the deadline, or infer exactly-once delivery across process crashes.

Worker liveness and the filesystem spool are independent observations. An empty
poll can precede a final published completion frame and worker exit. After
observing exit, perform one nonwaiting spool read before declaring the worker
incomplete; drain complete frames normally, never infer success from exit alone.
This applies to both full scans and deltas and does not extend the silence budget.
Exercise the ordering deterministically: publish completion between the empty
poll and the process-death observation, retaining real atomic spool frames.
When a full-scan worker dies after announcing a header, mark only that file's
metadata unavailable, clear any stale header values, and resume after its canonical
identity. The same rule applies to a stalled header. Both paths advance the
catalog revision; later files remain discoverable and an explicit rescan retries
the unavailable file. A worker exit before a header is identified still leaves
the scan incomplete rather than guessing which source failed.

The producer's atomic rename retries the same complete frame for at most five
seconds, without rewriting or advancing sequence. This is independent of the
coordinator's fixed 45-second silence watchdog. A consumer PermissionError at a
100-ms poll boundary is retried across subsequent coordinator iterations,
without skipping the first frame, treating the denial as a heartbeat, or renewing
the silence budget. Cancellation and pause remain checked between polls. Final
frames after producer exit obey the same access budget; no success is inferred
from process exit alone. Persistent locks still fail visibly at the watchdog.

Full/delta IPC directories use the process temporary directory, outside the
possibly redirected/synced catalog root. Best-effort cleanup of this owned,
disposable IPC directory cannot invalidate a published scan. Cleanup failures
remain in opt-in local diagnostics, never a reason to re-enumerate network sources.

Progress has separate meanings: discovery's candidate count has no known total;
header completion advances against a fixed per-pass enrichment total, including
unavailable/excluded outcomes. Cached, unchanged recognized and unsupported header
classifications do not repeat header reads (the metadata version invalidates both).
Root snapshots separately expose searchable count, pending subset, excluded count,
metadata-ready count and unavailable count. Catalog totals can retain previous
results during incomplete discovery; they are not an in-flight percentage.

Spec 063 adds `import_search_watch.py` native recursive `ReadDirectoryChangesW` subscriptions,
owned by `import_search_live.py`, capped at eight stoppable child processes. Buffers stay below
SMB's 64 KiB limit; queue overflow has a separate signal and causes reconciliation. A watcher
must be armed before enumeration. The independent monitor retains/coalesces events while the
single discovery/delta worker runs; a two-second burst ceiling prevents starvation. Startup,
pause/resume and notification-loss gaps reconcile only after monitoring reconnects. Healthy
connected roots have no recurring fallback timer. Spec 137 permits a one-time startup
catch-up at the original full success plus the chosen reuse interval. The disposable root's
`scan_policy` records the schema and metadata versions, enabled formats and metadata switch.
Only a complete traversal with finished enrichment writes it, even when individual headers
have warnings. A missing signature requires a confirming walk. Deltas change generation,
so neither generation nor a last-attempt timestamp establishes freshness. Unsupported/over-limit roots use per-root
background refresh (daily by default), with stable jitter and backend acknowledgement checks for
subdaily intervals. Manual refresh remains available. API polling reports connection separately
from the last full reconciliation and refetches results via a local catalog revision.

Incremental deletion is never inferred from an exception: the worker confirms parent accessibility
and current target absence, avoids reparse traversal, then removes only that root's memberships.
Complete subtree enumeration can prune its scope; incomplete traversal retains unseen results.
Generation guards reject superseded workers. Cancellation can kill a blocked SMB worker without
joining it on the API thread. Native local Windows tests exercise changes and pause recovery;
local acceptance does not prove a private NAS delivers notifications reliably. No USN journal,
Everything service, installation or server access is assumed.
Windows excludes the watched directory itself from rename events. The isolated watcher therefore
checks that root's identity every 30 seconds, without walking descendants; identity change or access
failure reconnects and reconciles. Roots without stable file identity fall back to scheduled scans.
Delta roots are selected fairly in rotation. Application/IPC/catalog exceptions request recovery,
and manual-only fallback preferences never suppress reconciliation after a monitoring/pause gap.
The coordinator retains one bounded `last_failure` diagnostic: exception type,
numeric OS codes and the final eight function/line frames. Include it in native
acceptance failures to distinguish a catalog-wait timeout from its original
coordinator exception. Do not retain exception text, traceback paths or locals;
they may contain private source locations. A passing rerun establishes
intermittency, not the original cause, and is not evidence of a behavioral fix.
Subtree changes stabilize at most 128 first samples together, then publish those filenames before
header enrichment. Both filename and metadata writes use bounded batches; a per-file 250ms sleep
and individual catalog transactions imposed avoidable bulk latency. Source disappearance during
header reading is confirmed against its accessible parent and removed without disconnecting a
healthy subscription. Unchanged but unreadable metadata stays visibly unavailable, not an endless
full-root retry loop. Bulk traversal/header latency still depends on the share and source headers.

Search requests use local data only: no recursive walk, source stat, header parse, or checksum.
Metadata is an explicit scalar whitelist, never raw rows or scientific summaries. Cover root-count
queries with `entry_search_state` and omit counts from result requests; random metadata-row lookups
made a 100,000-entry count approximately 900 ms before the covering index reduced it to 45–55 ms.
Benchmark the whole HTTP route and browser, not just the core catalog SQL. Use a proxy-free local
HTTP client when measuring; Windows proxy discovery can add unrelated seconds to a benchmark.

`IndexedSourceSearch` renders a bounded visible row window plus the focused option. Selection
operates over the entire page, independent of mounted rows. Progress polls refetch a stable React
Query identity so keyed rows/focus survive; progress counts must not become query-key components.
Nearby offscreen focused rows must stay mounted, and Arrow navigation must reveal its target even
when zoom leaves less than one row of viewport height. Search staging uses the shared normalized
Windows path policy, preserving hidden selections across scope/filter changes.

## SQLite concurrency

CellXplorer uses SQLite in WAL mode so readers can coexist with background writes. WAL is a
persistent, database-wide setting and must be enabled once during database initialization. Do not
run `PRAGMA journal_mode=WAL` in SQLAlchemy's per-connection hook: simultaneous startup requests
can then contend for the journal-mode lock and fail randomly.

Each connection enables foreign keys and a finite SQLite busy timeout. The timeout allows brief
background writes to finish instead of immediately surfacing `database is locked`. Keep long
parsing, checksum, and cache-rebuild work outside request transactions.

Each connection also sets `cache_size=-32768` (32 MiB) and `temp_store=MEMORY` (Spec 128). The
pool holds 5 + 10 overflow connections, so the worst case is 480 MiB of page cache, reached only
for pages a connection actually read. `mmap_size` is not set: measure on Windows before adding it.

Freelist reclamation lives in `services/database_maintenance.py`, never on a request path. At
startup, after migrations and before the API serves, it runs `VACUUM` when the freelist is at least
25 % of the file and at least 32 MB and the disk has 2 x the database + 256 MB free, and switches
`auto_vacuum` to `INCREMENTAL` in the same pass. **Set the pragma before `VACUUM`**: SQLite applies
an `auto_vacuum` change only through a following `VACUUM`. It refuses to run while a connection is
checked out (check before `engine.dispose()`, which swaps in a fresh pool that forgets checked-out
connections). The cache maintenance thread then runs bounded `PRAGMA incremental_vacuum(2048)`.
An interrupted `VACUUM` rolls back and leaves the previous file valid.

Regression coverage for these rules is in `tests/test_db_configuration.py`.

## Database list endpoints

The Activity Center's Updates tab reads durable `ActivityEvent` records emitted by
`invalidate_cell_dependents` for adopted source changes and attached continuations. Producer batch
UUIDs group updates without combining unrelated runs. `/api/analysis-updates` reads bulk relational
source states and the existing warmup coordinator's in-memory snapshot; never add cache probes,
scientific signatures or preparation to notification polling. Readiness is current source/plot
preparation state, not a historical claim that every saved plot was rendered. Source-cycle deltas
are not stitched Cell cycle totals. Processing job acknowledgement occurs only on visiting
Processing, not on opening the default Updates tab.

Current readiness uses compact outcomes retained on every warmup task, independent of the
Processing detail-row cap of 200. Reduce to the latest generation per plot: older failures must
not override a new successful render. Foreground-prepared tasks stay ready even when the queue
later drains their cancelled entries. Skipped completion denotes unavailable capability, not
on-demand preparation. Notification source identities must still belong to their original Cell;
checking only that the Cell retains some parsed source misreports a detached continuation.

**Startup contention (Spec 136).** An incomplete search traversal and a failed watch
subscription are independent. Keep the working subscription and accessible deltas. Persist
the traversal failure count and wall-clock deadline in the disposable catalog. Use a
monotonic timer during a session. Only a complete listing can prune old memberships.
Warnings from individual headers can coexist with a successful listing. A genuine
monitoring gap still needs reconciliation.

Raw, index and prepared-row publication share a reentrant lock per source hash. A global
I/O lock forces unrelated foreground `try_load_raw_layout_index` probes to fail, sending
the entire Cell to the full-frame compatibility reader. Keep only the LRU operations
under its short shared lock. Never wait for pending publication while holding a lock that
the writer needs. Count `scientific_cache` raw and cycle write flags separately within
each process. File creation dates, usage touches and analysis-result schema changes
cannot identify a source rebuild.

The editor and saved-plot readers send `job_token` with the compute request. Opening
an activity first can leave a running job if the next request never arrives. A
superseded cycle range can still finish while a newer one is queued. Retain the last
settled plot, withhold publishing and give the newest selection a bounded wait. Verify
the plotted cycle IDs and rows as well as the control positions.

**Source update publication (Spec 136 §3).** The monitor commits one file at a time.
The first activity event may name just one Cell while another selected Cell still has its
previous, fully parsed source. A valid per-file cache and an idle plot queue therefore cannot
prove that an analysis is ready. Register `analysis_refresh.RefreshBatch` before the first
adoption, including outstanding checks when checksum transfer overlaps adoption. Finish it
before queueing plot preparation. Durable `analysis-refresh/` records hold the affected Cell,
source and preceding digest. A failed or interrupted input stays blocked until verified,
replaced or detached. A retry must leave other live batches intact. At the end of a
check, release provisional checks that never demonstrated a change for this batch only.
An unrelated offline check cannot clear a previously confirmed failure.

Opening an analysis returns the registered `source_snapshot` with the recipe. Only a
different draft selection needs `/api/analysis-readiness`. Tab visibility never starts
a source check or invalidates this snapshot. Source jobs, import completion, explicit
library changes and update notices drive refreshes. The snapshot reads group
membership, ordered source revisions, parse state and programmed extent in a short SQLite
savepoint. Release it before computing and compare again before publishing, including cached
outputs and exports. A second batch may have finished during the request. The plot query
must discard a superseded response before it seeds any other query or changes the live range.
When an image uses an overview layout and a second request for detail, bind the two with
the source revision or the overview's `source_data_signature`. The rendering keys can
differ between screen and export resolutions. An HTTP 409 must stop image generation.

During adoption retain the entire interactive editor. Never replace it with a saved image,
a separately loaded overview or a blocking status screen. Keep the existing plot and
selection while a compact chip describes an actual pending or failed update. For a cold
open or a new range, the engine must be able to compute from the same complete inputs.
`analysis-before/` holds the original batch membership and displaced source metadata.
Commit the old header with the replacement and pin its checksum directory until the
last outstanding member settles. The outstanding list alone loses successful peers
after a partial failure. Historical sources have no readable path because the instrument
file can already contain newer bytes.

An editor PUT with `configuration_only: true` saves the recipe under the ordinary
edit conflict check. It leaves provenance and results untouched. A request specifying
an expected source revision still has to match. Keep scientific writes, derived
previews and exports under the publication checks even if the recipe save succeeded.
Historical navigation uses the retained Cell inputs. It needs no fallback image cache.

Cycles and Time/Capacity keep the plot card keyed by selection across completed
updates. Their scientific queries remain keyed by source revision. Keep zoom memory
independent of computation timestamps. To detect newly clipped X data, compare
per-series finite endpoints of complete overviews in the same display units and
cycle selection. A refined viewport can omit the tail entirely, and a global maximum
can hide growth in a shorter Cell. The baseline is local to the mounted plot. Neither
a cold open without a prior overview nor changing the view establishes growth.

Only explicit revision-bound editor reads can use this prior dataset. Resolve the header,
mass, nominal capacity, parser, cycle extent and raw cache together. Keep the override
request-local. A missing or ambiguous historical input cannot be replaced with a current
one. Never allow a previous result to authorize a save, recompute, artifact or export.
Verify actual plotted cycle IDs during a blocked multi-Cell update and after releasing it.
On tab switches assert editor and plot identity throughout the transition as well as the
absence of requests for source maintenance, readiness or a previous image.

Check for withheld inputs after computation too. An offline source with usable cached
rows is valid. A missing chain member, skipped online-only source, missing reference or
unavailable cache prevents publication. A pre-existing result carrying that warning is
a cache miss even on the fast path that reads only the badge sidecar. A split body
without its valid badge list has lost that evidence. Only a genuine inline list can
be upgraded. Missing protocol mappings and absent raw reads must be distinguished
from valid empty selections before caching. The public result key carries a publication
generation so images, prepared markers and portable snapshots from before this check
cannot match. Strip the generation only for reusable scientific result file paths.
A hidden editor stays mounted, so scope its readiness query to each new activation.

Zoom detail requires the same checks. A raw cache may disappear after a successful
overview read without changing the registered source revision. Check the refinement's
badges before assigning the overview signature. For a capacity zoom, collect all
requested cycle windows before updating the display or its coverage. Check each
reply's bounds, generation and signatures before merging, since the merged object
can only retain one set of identifiers.

Opening the Cell Database or Analysis Database should only read compact relational summaries. It
must not inspect source files, read Parquet caches, import the scientific stack, or recompute
capacity totals. `/api/cells` uses one bulk source query and bulk metadata loading; avoid restoring
per-cell ORM traversal or serializer queries that create N+1 behavior.

`source_files.header_meta` holds a whole instrument header (often 100+ KB) and sits **before** most
columns the list needs in older databases, so any row read of those columns walks its overflow
pages: 51 MB per `/api/cells` call for 300 cells in the Spec 128 baseline. Migration 0008 adds the
covering index `ix_source_files_cell_list` (`id` plus every column the list reads) and
`_cell_list_source_summaries` reads only those columns. **SQLite uses a covering index for this
rowid join only when `sqlite_stat1` has a statistic for it**; without one it keeps the
`INTEGER PRIMARY KEY` lookup and reads the table row. **Never write a measured row count there**:
the first number of any `source_files` statistic becomes SQLite's table-size estimate, and a real
count of a few hundred makes `hash IN (...)` lookups (import registration) scan the table and read
every `header_meta`. Migration 0008 therefore writes a fixed statistic with SQLite's own
no-statistics estimate (1,048,576 rows) and one entry per `id`; startup and idle maintenance
restore it if a manual `ANALYZE` replaced it. A plan test in `tests/test_library_database.py`
guards both the covering read and the hash-index searches. When adding a column to the list, add it to a new
index revision too, and keep the `EXPLAIN QUERY PLAN` test in `tests/test_library_database.py`
asserting `COVERING INDEX`. The index lives only in the migration: `create_all` is the frozen
baseline, and old-schema tests drop columns from a `create_all` schema.

The analysis editor's variant (`include_picker_metadata=true`) also needs each source's technique,
which lives inside `header_meta`. Migration 0009 indexes it as an **expression**
(`ix_source_files_picker`: the list's key columns, then
`CASE WHEN json_valid(header_meta, 2) THEN coalesce(json_extract(...) × 5) END`), and the query spells
`database_maintenance.picker_technique_sql()`. **SQLite matches an indexed expression only when the
query's text is identical, with literal JSON paths**: `func.json_extract(col, "$.x")` binds the path
as a parameter and silently falls back to reading every header (49 MB and ~170 ms for 300 sources). A
test compares the function with the migration's frozen copy and asserts `COVERING INDEX`. SQLite
recomputes the expression on every write of `header_meta`, so the value cannot go stale; the
`json_valid` guard keeps a malformed header from failing that write. Its flag 2 (JSON5) matters: plain
`json_valid` rejects the `NaN`/`Infinity` tokens Python's JSON writer emits, which `json_extract`
reads. The same fixed statistic rule
applies, and `ensure_source_list_statistics` restores both rows. It also recreates a picker index whose
stored expression differs from the query's (`repair_picker_index`): Spec 128.1's development builds
created it with plain `json_valid(header_meta)`, and their databases already record 0009. The
repair and the statistics are **one `BEGIN IMMEDIATE` transaction** (a failed CREATE must not leave the
index dropped: 0009 never runs again) that ends with `ANALYZE sqlite_schema` **before COMMIT**: a
connection that creates an index (or measures one to create `sqlite_stat1`) keeps those statistics
until it reloads them, idle maintenance returns that connection to the pool, and the reload needs the
write lock, so
after COMMIT a waiting import could take the lock and leave it undone. The rollback runs only while
`connection.in_transaction`: SQLite itself rolls back the whole transaction on an interrupt, and a
second ROLLBACK would replace the real error. The reload is per connection: other open connections pick up
new statistics only when the schema version changes (a repair, or creating `sqlite_stat1`). Restoring
rows after an outside manual ANALYZE does not change it, so a pooled connection opened in between keeps
the measured rows until it is recycled. **The index
needs SQLite 3.45 or newer** (two-argument `json_valid`). The app's Python ships a newer SQLite, but an
older SQLite cannot even read the schema of a migrated `cellxplorer.db` ("wrong number of arguments"),
so external tools must be current.

The picker also shows each Cell's tail-file modification time. Local tails are statted while the
response waits up to 0.75 s, as before. **A network tail is never statted on the request**: on a
34 ms link, 457 stats on 8 threads always used up the wait (about 1 s per request). The response
uses the last value a background stat found (`library._network_tail_mtimes`, bounded, refreshed
after 30 s on its own pool so it never delays local stats), else the stored `observed_mtime_ns`;
the newer of the two wins.

Missing legacy capacity summaries may be backfilled after startup. Until ready, the UI should mark
those values as pending rather than block the whole list. Benchmark cold and warm list requests
when changing summary fields, and test semantic parity between list and detail responses.

Import source discovery is a separate synchronous request boundary: `POST /api/imports/list-sources`
must enumerate selected folders and return the candidate paths before the file-selection modal can
open. `backend/app/routers/files.py` uses one recursive `os.scandir` traversal and `DirEntry.stat`
metadata for this path; it must not parse Neware files, hash them, or rebuild scientific caches.
The first import modal and the folder-selection modal both use fixed-row viewport windows, so large
imports do not mount every file row during selection. When measuring this workflow, separate the
backend scan time from the second-modal render time and test both flat and nested local folders.

The second-to-third import-modal transition is a separate identity-inspection boundary. Its
`inspect-paths` endpoint uses at most four filesystem worker threads for independent hash/header
reads, restores the caller's path order before building the response, and never shares a
SQLAlchemy session with workers. Existing `SourceFile` identity rows are loaded once into an
eager, immutable match snapshot; matching then runs in memory rather than performing a full-table
query for every candidate. Each worker captures size and `mtime_ns` before and after inspection
and rejects a moving source. The inspection response carries the verified fingerprint and header
metadata so final registration can reuse the header only when the same fingerprint still matches;
final checksum and transactional duplicate checks remain mandatory. Folder layout should not
materially affect this boundary because it receives file paths after discovery.

Step 1 file previews have format- and view-specific gates. NDAX has a quick voltage preview, but
its Cycles capacity/CE preview requires the inspected source identity before the continuation
preview request can run. If Cycles is already selected for a newly focused NDAX, start identity
inspection directly; waiting for the voltage-preview completion callback deadlocks the preview
because the voltage query is disabled in Cycles. Keep the quick-voltage-first gate in Voltage mode
so identity inspection does not delay the immediate plot.

Inspection is a per-file terminal boundary: source-level parser, metadata, or filesystem errors are
returned as failure outcomes for that path while other selected sources continue to the review
modal. The endpoint returns readable previews in `files` and `{path, filename, error}` entries in
`failures`, marks failed background-job items as excluded, and completes the inspection job after
every outcome has been accounted for. The UI keeps failed rows searchable, marks them with the
reported error, and removes them from selection and folder counts. Exceptions from the worker
executor itself still fail the request because they indicate infrastructure failure rather than a
bad source file.

The final import editor keeps preview work lazy: each staged draft owns an explicit idle/loading/
ready/error state, and only the active source may request an ordinary per-source capacity preview.
Preview requests carry the inspection hash plus size/`mtime_ns`; matching fingerprints reuse that
verified hash, while a changed fingerprint is rehashed and rejected with a structured source-changed
response when the content differs. The frontend cache key is the content hash, so switching back to
a ready source or reopening identical content does not parse it again. The continued-chain combined
preview is prepared automatically once the continued editor has at least two sources: the existing
inspection worker polls in the background, then one abortable combined-preview request reads the
already prepared ordered per-source caches through backend stitch semantics. The workspace defaults
to a display-only stitched interpretation that reads raw caches and infers contiguous
charge/discharge cycles; the explicit Source chain interpretation keeps the authoritative per-source
cycle mapping. Both interpretations return bounded display data without creating a second scientific
cache, and the selected voltage/capacity quantity is a request/display choice rather than a change
to scientific cache meaning. The combined Cycles tab requests charge, discharge and CE together.
An unrestricted bundle marked `cycle_points_complete` contains every point and supports local
range edits. A sampled overview requires an exact request for a narrower window. Stitched
navigation shares one eligible merged frame (up to 64 MiB) and its lazy summary (up to 8 MiB)
across ranges and axes. The ordered raw Parquet identities and pairing direction determine reuse.
Reads touch Parquet modification times, so publication checks the physical file identity again
and retains its post-read stamps. Receipt-backed network previews reuse resolved parent names.
An alternate spelling is checked against the selected file's filesystem identity. On Windows
the regular-file size and modification-time check uses the shared header fingerprint reader
to avoid opening a network handle just to validate an existing receipt.
Repeated MPR selection still hashes the file and checks it for change. With the same path,
fingerprint and reader mode, the inspection worker can reuse the verified header and first/last
measurement timestamps. The serial review stage consumes those worker results.

In a ranged voltage preview, uncounted measurements follow acquisition order. Include the
lead-in for a window starting at cycle one, intervening measurements between selected cycles,
and the run-out when the last cycle is selected. Their scientific cycle assignments stay untouched.
The editor keeps one plot mounted and admits only the newest pending window when a request finishes.
For a new Time/Capacity analysis plot, the first completed result confirms the cycle extent:
mixed BioLogic runs can supplement the library's programmed count with measured pairs.

Voltage preview uses raw elapsed-time rows and remains available when
cycle summaries are unavailable; raw-data inspection is gated by raw-row availability, not by the
canonical cycle-analysis capability flag. Registration
commits Cells first and returns a separate background cache-job handoff; missing scientific caches
remain `parsing` until the existing cache worker marks them ready or reports a post-registration
source error. The third-modal loaded-file panel is a fixed-row viewport window with bounded
overscan; do not restore a full `drafts.map(...)` render for large imports. Preview requests are
session-scoped and abortable, so closing the modal must clear disposable drafts and invalidate late
responses. The actual
`/api/imports/cells` submission returns `202` after atomically claiming its durable
`ImportSubmission` token; registration then uses its own `SessionLocal` worker transaction, while
cache preparation is a separate post-commit job and activity lifecycle. Separate-cell registration
does not run continuation timing or cache-dependent validation, and even a warm scientific cache
is handed to the post-commit worker rather than read inside the registration transaction. Cache
results are applied with `as_completed()` and committed per source; batches of 25 or fewer use the
serial path, while larger batches use at most four workers and at most half the logical CPUs.

The picker, capacity preview and in-process import worker share a cache build keyed by source
checksum, effective parser identity (including BioLogic read mode) and calculation version.
Each caller verifies its own path before joining and checks its fingerprint again before returning.
The owner claims the key before looking up or parsing raw data. A preview can use validated cycle
summaries while the owner writes the raw Parquet, index and cycle cache. Registration and
process-pool handoff wait for durable publication. A picker on its own defers the optional
Time/Capacity artifact. A preview joining in time requests that artifact from the same in-memory
raw data. A later request prepares it from the published cache. Forced rebuilds wait for the
active owner. A failed build releases its key so a later request can retry.

To verify this boundary, overlap the picker and preview in both arrival orders. Hold the raw
writer open, check that the preview can return, and check that a durable reader still waits.
In full-import traces, count native parses, cycle derivations and raw/index/cycle publications
separately from source checksum reads and time spent waiting for another caller.

For repeated Windows import benchmarks, isolate each app library and verify that the entire
test backend process tree exits between trials. Terminating the server alone can leave spawned
workers holding committed memory across trials. A Windows Job Object with kill-on-close can
contain the server and its workers. Function-entry and return timings preserve the distinction
between overlapping work and elapsed time without a profiling callback on every recorded row.

Folder tracking for a continued Cell is also scheduler-owned. `source_monitor._run_scheduler()`
runs the bounded folder-watch pass only after the global source check and only when automation is
not paused and no source-check or background job is still running; do not add a per-Cell watcher
thread or a second scheduler. Each watch keeps its scan and candidate state in the database, so
stability, malformed-source, ordering, and continuation-review failures survive restart. At watch
creation, matching files already present but not selected are persisted as visible `ignored`
baseline candidates; only a file first observed after creation enters automatic attachment, while a
user can explicitly retry a baseline candidate. A stable candidate is still inspected through the
normal import-inspection path and attached through the existing continuation lifecycle; the watcher
must not create a parallel registration or cache identity. Settings previews may enumerate matching
paths, but they must not hash, parse, or attach files.

The inspection response carries an identity proof only — `hash`, `size`, `mtime_ns` — never the
parsed header. The header is ~56 KB per file, so returning it cost ~58 MB to the browser and another
~58 MB back on submit for a 1,000-file import, for data the server already held. Inspection stores
every header it reads in `import_inspection`'s cache under the same `(hash, size, mtime_ns)` key and
registration reads it from there; registration still accepts a header in the payload so a modal
opened before the upgrade keeps working. That cache is bounded at `_HEADER_CACHE_LIMIT` (1024), so a
larger batch reopens the evicted files' headers at ~6 ms each. Do not try to pool that fallback:
header parsing is GIL-bound, and measurement puts a four-thread pool at 0.94x and a four-process
pool at 0.57x of serial.

BioLogic MPR inspection follows the same bounded boundary: `read_mpr_header()` and
`read_gcpl_header_metadata()` walk module declarations and column metadata without constructing
the record-sized NumPy array. Full structured decoding belongs only to cache preparation/full parse.
The MPR reader has no inner process pool; large import batches use the existing outer bounded worker
policy. Keep header/full-parse timings descriptive and test the separation with synthetic files, not
by turning header inspection into a second full parse.

The filesystem import picker automatically requests compact header hints in bounded batches. It
prioritizes the currently visible rows in the active sort/filter order, then the rest of the
directory; scrolling or changing sort/filter reprioritizes the next batch without blocking file
selection. The hint endpoint remains header-only: supplier, format, and extension are available
without reading cycling rows, while protocol and cycle-count fields appear only when the format
declares them in readable metadata. Do not turn this into a full parse on the modal's critical path.
Exact cycle counts that are not declared in the header require an explicitly asynchronous scan.
The user chose imported-only MPR cycle counts for indexed filtering: do not add a
record-counting scan. MPR range/sort values come from parsed, online SourceFile
facts only when size/observed mtime match the indexed version. Unimported counts
remain unknown, never zero or a protocol loop count; known-only bounds exclude
them. The UI calls this Known source cycles and explains the import requirement.

Structured Neware Excel parsing uses a reader ladder in `backend/app/services/neware_excel.py`:
`fastexcel` performs the primary full-width columnar read, pandas' `calamine` engine is the
validated middle fallback, and the existing read-only openpyxl path is the compatibility fallback.
All three paths resolve the same explicit header aliases, reject ambiguous or malformed rows, and
produce the same canonical frame and step-summary validation; the parser revision must change when
those semantics change. `backend/requirements.txt` pins both native readers so the packaged sidecar
does not silently drift. Keep a synthetic exact-frame parity test for each available fallback and
benchmark at least one representative large workbook when changing this ladder. On the supplied
301k-row export, the measured calamine path was ~24 s versus ~85 s for openpyxl, while fastexcel is
the faster primary path; this is still parsing work and belongs outside the registration transaction.

The Step 1 XLSX picker hint is a separate structural check: it reads workbook relationships, the
record sheet's first row, and only the shared-string prefix referenced by that header. It must not
call `read_header_metadata()` or open Calamine just to decide eligibility. The picker still computes
a checksum when the candidate size matches a registered source size, because checksum identity is
what catches renamed or copied duplicates; this can add file I/O beyond the structural check. On a
59.16 MB Neware workbook, the warmed structural hint measured 5.2 ms after service imports. The
standalone first call measured 0.72 s because it also imported the parser stack; production startup
warms that stack in the background.

The display-only XLSX preview reads charge/discharge capacity and CE from the compact cycle sheet
over its full range, while voltage reads only the selected cycle window's point columns. The latter
still has to inflate and scan the record sheet's DEFLATE member to find its tail; there is no ZIP
random-access index for late rows. On the same 59.16 MB workbook (539 cycles, last 20 cycles), the
uncached voltage builder measured 2.09 s once, then 2.52–3.18 s across three repeated scans with a
warmed OS file cache. The full-range capacity/CE route measured 44 ms after import warmup. A bounded
per-file-version cache stores both Time and Capacity voltage display arrays after one scan, and the
picker starts a single debounced XLSX prefetch after 180 ms of row hover. Once prepared, the alternate
axis and repeated plot requests measured below 1 ms. This is a warm-display result; the first scan
still takes seconds, so do not describe a cold network-file click as a 100 ms operation. Keep the
cache keyed by resolved path, size, modification time, and display revision, and preserve the
full-parser path for import validation and registration.

The cold voltage-preview path now has an opportunistic raw-DEFLATE reader before the reference
reader. It reads the compact cycle sheet first, inflates the shared-string table concurrently,
streams the record member in bounded compressed chunks, and retains only the selected cycle window.
The 486 MB uncompressed record worksheet is never assembled into one buffer; the 46.7 MB
shared-string XML is still inflated as one bounded auxiliary buffer. On the same 59.16 MB workbook,
nine matched application-cache-cold endpoint rounds (clearing both the cycle-summary memo and the
route preview cache before each request; the Windows filesystem cache was not forcibly flushed)
measured 2,536 ms median / 2,330 ms best for the reference path and 1,215 ms median / 1,152 ms best
for streaming, an observed 2.09x median speedup. The streaming path's incremental
peak working set was 72 MB median and 73 MB maximum; reference was 62 MB median and 66 MB maximum.
API preview payloads matched exactly in every round. One instrumented streaming run attributed about
539 ms to record decompression/CRC, 167 ms to retained-window decoding, 95 ms to sparse shared-string
lookup, and 74 ms to preview-row materialization. The streaming implementation
does not yet meet the aspirational 800 ms target. Neware's non-decreasing cycle order is assumed
before the requested window: the scan checks chunk-boundary probes and every retained cycle row,
but cannot disprove an isolated earlier occurrence of a requested cycle without scanning the whole
prefix. Unsupported layouts, invalid shared-string tables, non-DEFLATE members, row disorder, or
CRC/size mismatches at EOF return to the reference reader. Capacity/CE continues to use the compact
cycle sheet, and the route-level preview cache contract is unchanged.

Neware workbook summaries are converter-generated rollups, not the authoritative recorded points.
Energy integration differences are retained as import warnings; cycle CE differences are warnings
only when both the workbook value and raw-record value fit the uncertainty from the capacity cells'
display precision. Capacity differences outside that display precision, cycle/step identity,
chronology, malformed values, and unexplained CE differences remain errors. Persist bounded warning
examples with the parser-versioned cache so warm previews after restart show the same diagnostic.
For chronology recovery, the parser may drop at most 32 isolated records whose total time and
timestamp jump at least 24 hours ahead of ordered neighbors, only when the later workbook rows
contain an exact match for the absolute time and every available measured value. It records the
skipped and matching `DataPoint` values as a persisted parser warning. Blank optional measurements
match only when they are blank in both rows. Do not require cycle, step, status, or step-relative
time to match: a verified 391,855-row Neware export repeated 11 measurements with those metadata
fields stale in the early copies. Ordinary clock resets,
unmatched rows, and broader disorder remain errors; never synthesize replacement measurements.
Cycle-summary duration values stored as numbers beneath headers with no units are likewise not
guessed; the importer omits those summary durations with a warning while preserving capacity, CE,
energy, and raw measurement validation.

The staged-file preview cache build needs canonical raw rows and per-cycle summaries, but not the
optional Time/Capacity-derived artifact. The import browser therefore calls `cache.build()` with
`prepare_time_capacity=False`; registered cells still prepare this artifact through their scanner
and warmup path. In a three-run isolated-cache profile of an available 11.37 MB NDAX (523,067 rows,
767 cycles), ordinary cache readiness took 5.19–5.35 s, including 2.25–2.38 s for the optional
derived artifact. Deferring that artifact reduced staged cache readiness to 3.12–3.20 s. A separate
display-only reader now
handles the known simple v5/type-1, single-`data.ndc` layout: voltage selects the requested recent
cycles, while capacity and CE derive the **full cycle range** from the stored cumulative record
counters. The file does not contain a ready per-cycle CE summary. On the same 11.37 MB source,
the direct full-range summary matched all 767 canonical charge, discharge, and CE cycle values;
parse plus canonical cycle derivation. After vectorizing cycle-boundary detection and reducing
capacity from per-run extrema, 21 matched runs measured 94.2 ms median (89.1 ms best) for the
last-20-cycle voltage reader and 108.6 ms median (101.6 ms best) for the full-range capacity/CE
reader. Voltage raw rows and formatted time/capacity plot points matched exactly over five tested
windows; capacity and CE remained exact across all 767 cycles. The OS file cache was not cleared,
so these are cold-application timings over a possibly warm filesystem cache, not disk-cold or full
click-to-painted-plot timings. The reader still inflates the complete single DEFLATE member, with
output capped at the ZIP-declared size plus one byte and CRC checked. The display-only voltage
reader also recognizes the split NDC-11 layout (`data.ndc`, `data_runInfo.ndc`, `data_step.ndc`),
including sparse run-info interpolation. On a real 2.48 MB/120,215-row split source, its selected
last 20 cycles and all 600 formatted plot points matched canonical parsing exactly; the warmed
direct route measured about 120–150 ms. Both voltage and capacity/CE readers also take the
single-member NDC version-2 layout, which is common in older lab data: 94-byte records, five to a
512-byte block after a 517-byte header, each opening with the 8-byte marker NewareNDA reads from
bytes 517:525 and searches for. Fields after the marker sit at the version-5 offsets; only the 0x55
flag moves from byte 7 to byte 0. The reader finds every marker at once and keeps NewareNDA's rule
of searching again from the end of each record, so a marker inside a record's bytes is not a record.
It peeks the NDC type and version from the first compressed block, so an unknown version is refused
before the whole member is read and inflated; over a network share the read is most of the cost.
Unsupported layouts still fall back, and this reader never
substitutes for parser validation or cache preparation. Step 1 requests this direct voltage route
as soon as a `.ndax` is selected, before checksum/header inspection; startup warms its imports in
a background thread, and an early request joins the same warmup lock. Do not gate this display
route on cache building or source identity checks. The early and cache-backed capacity bundle use the same 600-point
display limit; keep the selected cycle extent full by default and preserve the first and last cycle
when sampling.

For a single source with a bounded cycle window, the continuation voltage preview maps global
cycles through the cycle cache, then uses the raw layout index to read only the required row groups
and columns. Its optional `preview_time_origin_s` preserves the source's original elapsed-time
origin when the selected window is a subset; older indexes omit it and safely fall back to the full
raw cache. Compute this origin with a linear scan rather than sorting/copying the entire decoded
frame. Do not apply this shortcut to multi-source chains until each segment's offset and mapping
semantics are preserved.

Stage A of registration does not hash: `_prepare_import_source_filesystem` reuses the inspected
hash whenever size and `mtime_ns` still match, with one stat per source on a header-cache hit and
no header read. Registration then hashes every source **once** in
`_validate_prepared_source_fingerprints` (locked invariant: a same-size, same-mtime rewrite between
inspection and commit must be caught). Since Spec 128 that pass runs **before the first relational
write**, so no SQLite write transaction is open during it; a stat guard per source
(`_stat_guard_prepared_sources`) runs immediately before `db.commit()` and covers the relational
write itself. Keep that order: the earlier hash-after-flush held the write lock for the whole hash
pass, longer than the 5 s `busy_timeout` on a network share. The always-hashing
`_source_identity_snapshot_or_error` is reached through `_validate_staged_source_snapshots` on the
continuation-attach path, where a network attach hashes before the `UPDATE tests` write lock and
stat-guards before commit. Measured shares of the pre-commit path for 1,000 local files: `scandir`
discovery 0.01 s, inspection hashing 0.89 s and header reads 1.60 s at four workers, Stage A ~1.4 s.

## Network imports (Spec 128)

Network behaviour is decided by `network_paths.is_network_path` (UNC names, `\\?\UNC\`, and mapped
drives through `GetDriveTypeW`, a local query). The MCP refusal keeps the text-only
`is_unc_path`. Tests and the profiler use the `network_paths.treat_as_network(root)` seam; it is
process-local, so a cache job carries `network_source: True` into process-pool workers instead.
Local imports keep the serial, direct-read paths.

- **One bounded pool per import job.** `ImportFilesystemPool` runs Stage A, the hash pass and the
  commit stat guard on at most 16 threads for network batches of 4 or more sources; smaller
  batches stay serial. Never nest pools. Errors are collected and the earliest source in request
  order is raised, so parallel and serial runs report the same error.
- **Staging copies.** A network cache build (`cache.build(..., network_source=True)`) streams the
  source once into `cache/tmp/<8 hex>/<original name>` while hashing
  (`cache.copy_source_to_staging`), then parses the copy. The bytes parsed are the bytes hashed.
  Guards that only bracket reads of the copy are skipped; the pre-publish and post-write guards
  still stat the **original** path. Files over 512 MB, less than size + 256 MB free disk, a staging
  path near 260 characters, or a failed staging write fall back to the direct read
  (`cache.staging_statistics()` counts which). Keep the staging prefix short: the copy keeps the
  original file name for suffix dispatch, and Windows still limits ordinary paths. Errors and
  remembered rejections are renamed to the original path (`source_paths.rename_paths_in_exception`,
  `parse_timeseries(staged_from=...)`); a staging path must never reach a message, a row or a cache.
  The cache maintenance thread sweeps staging folders untouched for an hour; the cache inventory
  skips `cache/tmp`.
- **Inspection** reuses the remembered header for every format when hash, size, mtime, read mode
  and path match (an MPR also needs its measurement times), and skips the trailing stat guard when
  nothing was read after the digest. A network NDAX, Excel or MPR source up to 64 MB is hashed
  while copied to a staging file and its header (and an MPR's measurement times) read from the
  copy. Otherwise an MPR inspection runs inside `biologic_mpr.shared_header_documents()`, so its
  metadata, read-mode and measurement-time reads share one opened document instead of opening and
  memory-mapping the file for each. Network inspection uses 64 threads (Spec 132.1).
- **Lean source opens (Spec 132.1).** On an SMB share CPython's `open()` costs one extra round
  trip per file: building `io.FileIO` queries the handle (`fstat`), and `os.fstat` always goes to the
  server. `lean_reads.LeanSourceFile` (`os.open` + `os.readinto`, wrapped in `io.BufferedReader` by
  `open_source_buffered`) avoids it, and `handle_identity(fd)` reads size, last-write time and the
  directory flag with `GetFileInformationByHandleEx`, which the client answers from the open
  response (0 ms; same `st_size`/`st_mtime_ns` as `os.stat`). `cache.copy_source_to_staging` (the
  inspection copy, the registration copy and the staged build), `range_reads.ReadThroughFile` (phase
  1/2 header hints) and the quick NDAX preview (`fast_neware`, one handle shared by `ZipFile` and the
  member read) use it. The identity before a copy comes from the handle, so the bracket starts at the
  open: a change before the open is read as the new version, a change during the read is refused.
  Each staging copy reserves its own size (known after the open) instead of 64 MB, so 64 threads fit.
  Do not reintroduce `open(path)` or a path `stat` before the read on these paths; tests in
  `tests/test_lean_reads.py` and `tests/test_network_import.py` count opens and stats. Measure with
  `scripts/benchmark_network_reads.py --modes copy-matrix,phase-reads` on small files only, and
  `scripts/sample_running_backend.py` to see where a running backend spends its time.
- **Check and update reads a changed network source once (Spec 132.2).** A manual check
  (`scan_mode="checksum"`) first compares each source's size and date with the stored
  `observed_size`/`observed_mtime_ns` and does not read an unchanged one (`skip_unchanged`, the rule
  automatic metadata checks already used; a source marked changed, offline or changing is read). With
  `update_after_check`, a network source is hashed into a local staging copy
  (`cache.hash_into_staging_copy`); a changed source's copy is held per job in
  `library._check_copies` (never in the job snapshot, at most `REGISTRATION_COPY_BUDGET_BYTES`,
  discarded when the job ends) and passed to `scanner.update_source_from_path(check_copy=...)`. The
  update uses it only under the Spec 128.2 P4 rule (`cache.COPY_SETTLED_NS`, size and date
  unchanged); otherwise it hashes a network source into a fresh copy. Either way the header is read
  from the copy and `cache.build(network_source=True, registration_copy=...)` parses it, so the share
  is read once per changed file instead of four times. The job collects the invalidated analyses in
  `deferred_warmup` and queues their saved plots once (`cache_maintenance.queue_warmup_for_analyses`);
  `WarmupCoordinator.enqueue_analyses` retires an older queued task of the same plot at once instead
  of walking its signature when reached. The benchmark is `scripts/profile_check_and_update.py`
  (disposable; its link model counts `os.readinto`, which the lean reads use).
- **What Check and update and an analysis opening ask the share (Spec 132.3).** A changed network
  file costs four file-info checks in the whole job (check, copy, adoption check, the build's
  post-write guard). A staged build skips the pre-write guard (its cache is keyed by the copy's
  verified hash), and `scanner.CheckCopy(source_confirmed=True)` lets the reuse test skip its stat
  when the adoption check just found the same size and date (and `scanner` then skips its
  `exists()`); `tests/test_check_and_update.py` counts them. On Python 3.14 for Windows
  `Path.exists()` calls `nt._path_exists`, not `os.stat`, so a stat counter misses it:
  `test_network_import._SourceIO` counts `os.path.exists` separately (`exists`), and a worker that
  needs "is it there" should catch `OSError` from its one `stat()` instead of asking twice. With `update_after_check` (checksum mode) a changed file is adopted as soon as its copy
  arrives, still one update at a time on the job thread, but only while
  `services/power_state.boost_allowed()` (mains power, energy saver, "Power saver" plan and "Best
  power efficiency" mode off, processor under 50 % busy, per Spec 132.2 D3); otherwise updates wait
  for the check. A non-scheduled check that covers the scheduled one (`_check_covers_scheduled`:
  every Cell, and updating when it would) started while it runs sets that job's `stop_requested` (its waits sleep on a condition that
  `_request_scheduled_source_check_stop` wakes), waits for it to stop, then builds its file list from
  a fresh session; the stopped job ends `superseded`, and `source_monitor` records that status and
  makes the run due again at once (it starts after the user's check, through the idle gate). Request-path badge stats share each network
  path's answer for `source_location.RECENT_STAT_SECONDS` (5 s) through one pool of 8 threads per
  share or drive (a hung share holds only its own threads); any `set_location_status`, source check
  or source update forgets it. A user's check waiting for the scheduled one has `waiting_for_job_id`
  (the toast says it waits); `_wait_for_source_check_to_stop` wakes the sleepers on every 0.2 s step,
  so a stop request that lands just before a sleeper starts its wait is not missed.
- **Saved-plot images (Specs 132.3 P4, 132.5).** `artifacts/fastPlotImages.ts` builds the portable
  SVG and both thumbnails from a Plotly frame (`fastPlotFrame.ts`). Each marker trace keeps, per
  "look" (a combination of per-point colour, size, symbol, opacity, outline colour and width), its
  per-axis extremes and one point to copy, so autorange is unchanged (Plotly's padding depends on a
  point's size, so extremes must be per look). The other points are clones of Plotly's own drawn point
  of the same look, placed with `_fullLayout[axis].c2p` rounded to two decimals, after checking every
  frame point sits exactly there and matches its look. A `lines+markers` trace is drawn as two frame
  traces (line half `mode: "lines"`, `showlegend: false`, all points; points half with the original
  mode so the legend is unchanged); after drawing, the points group is moved into the line half's
  `g.trace` and the points half's group dropped, so the SVG is structurally Plotly's. Splitting is only
  allowed when every trace has explicit colours (Plotly's default colour depends on trace position)
  and `layout.showlegend` is set: unset, Plotly shows a legend once two visible traces could have one,
  and it counts a trace with `showlegend: false` too (`_dfltShowLegend`), so a line half would add a
  legend. Arrow symbols back a line off from its markers by default (`line.backoff: "auto"`), so a
  `lines+markers` trace with any arrow symbol is never split; a per-point `marker.standoff` moves a
  marker and is part of its look.
  Plotly's lines are already simplified to the pixel, so line-only plots keep Plotly's export. The SVG
  is pixel-identical to `Plotly.toImage`; when a reduced per-point size/opacity/width array would change
  the legend's bounded mean, the SVG comes from `plotImages.portableSvg` but the thumbnails (no legend)
  stay fast. Thumbnails paint filled points on a canvas; a trace with stroked lines but unstroked points
  gets a lines-only SVG layer under its painted points (opacity applied once to both); stroked points
  keep a whole-trace layer. Layers load as stacked sheet images (16 per image): one image per layer
  made 24-trace plots slow, and a sheet row rasterizes identically. WebGL thumbnails were measured and
  rejected (visibly lighter lines). Any failed check (non-linear axis, colour-scale or angle arrays,
  stack groups, `cliponaxis: false`, `marker.maxdisplayed`, `line.backoff`, x/y of unequal length,
  hidden elements or `url(...)` fills on the canvas, unexpected elements, too few points) returns null
  and the caller uses `plotImages.portableSvg` as before. Verify changes with
  `frontend/scripts/benchmark_plot_images.js` (in-page; pixel counts against Plotly's export with PNG
  forced), not by eye. `CacheWarmupCoordinator` starts the next task at once when
  `/warmup/complete` returns `continue_now`. Thumbnails are PNG since Spec 132.6 (about 5 ms to
  encode instead of 20–30 ms for WebP; stored WebP ones stay valid). A card being redrawn keeps its
  last image in the `cx-plot-thumbnail-waiting` look (`thumbnailMemory.ts`, else
  `thumbnail/latest?stale=true`); both branches render `PlotThumbnailImage` so React keeps the same
  `<img>` and the colour fades back.
- **Registration copies (Spec 128.1).** Registration's final hash pass hashes each network source
  that will get a cache job into a staging copy (`files.RegistrationCopies`, at most 2 GiB per
  registration, the same fallbacks as above). Free space must cover the new copy, every copy still
  being written in this process (they are not on disk yet, and 16 hash threads check at once), and
  the 256 MB margin. The cache job passes it to
  `cache.build(registration_copy=...)`, which hashes the **local copy** (the build's one hash),
  parses it, and touches the original only in the pre-publish and post-write guards. A missing,
  altered, misnamed or out-of-folder copy falls back to the staged build. Ownership is strict:
  registration removes its copies on any failure, `hand_off()` passes them to the cache job, each
  build removes its own, `run_import_cache_jobs` removes the rest when it returns, and the staging
  sweep (every 5 minutes, folders untouched for an hour) covers a crash. A build claims its copy by
  touching the folder and then **moving the file into a fresh folder** (`os.replace`): the sweep
  decides by age and deletes by name, so after the move it cannot delete the copy, and if it got there
  first the build falls back to the share. **Move the file, not its folder**: Windows refuses to rename
  a folder while any handle is open on a file inside it, even an attributes-only handle that allows
  deletion (the search indexer, an antivirus scan), whereas such a file can still be moved. A handle
  without delete sharing blocks even the file move; the claim retries for up to 1 s, then falls back
  and logs the reason (`registration_copy_<reason>` in the staging statistics).
- **Inspection copies (Spec 128.2 P4).** A network import inspection keeps the copy it hashed only
  when asked: `keep_copies` on `/api/imports/inspect-paths` (default false), sent by the Inbox
  import and the MCP import tools. Previews, continuation checks and folder watching share that
  route or `inspect_file` but never register, so they must not keep copies (they would evict a
  pending import's). The copy is kept in
  `import_inspection.inspection_copies` (in-process; 1 GiB, oldest evicted; 15 minutes; folders named
  `i` + 7 hex so `sweep_inspection_copies` can remove a crashed process's after 15 minutes; emptied at
  shutdown). Registration `take`s the entry for the submitted or resolved path and the inspected
  identity, and **trusts it instead of re-hashing** only when a fresh stat of the original shows the
  inspected size and mtime and the copy finished at least 5 minutes after that mtime
  (`INSPECTION_COPY_SETTLED_NS`; the window also absorbs clock skew between the file server, whose
  clock stamps the mtime, and this PC). This is the owner's relaxation of Spec 128 invariant 1. A
  trusted copy becomes the registration copy (`RegistrationCopies.adopt`, within the 2 GiB budget,
  moved into a fresh staging folder so the `i*` sweep cannot take it); anything else, including a
  copy over the budget, falls back to the 128.1 path. Test files are freshly written, so P4 tests
  age them with `os.utime` first, or the settle rule silently sends them down the re-hash path.
- **Stage A folder resolution (Spec 128.2 P1).** `Path.resolve()` of a file on a share is two opens
  (`_getfinalpathname` twice: once to resolve, once to check the unprefixed spelling). Network Stage A
  uses `source_paths.ParentFolderResolver`: each folder is resolved and listed once, then one `lstat`
  per file is both the check that the leaf is a plain file and Stage A's stat. Only folders holding
  at least 3 of the registration's sources are listed. **Only a name the listing holds exactly takes
  the fast path** (it is then the on-disk spelling `resolve()` would return). Any case-insensitive
  matching is wrong somewhere: a case-sensitive folder or a Samba share can hold `Cell.ndax` and
  `cell.ndax`, or only `Cell.ndax` when `cell.ndax` was typed (a 404 that must stay a 404). Reviews
  1 and 3 each found such a match storing the wrong file. Folders are cached by their exact spelling
  for the same reason (review 2). On Windows `Path ==` ignores case, so tests of case handling must
  compare `str()` paths, and `fsutil file setCaseSensitiveInfo <dir> enable` makes a real
  case-sensitive folder without elevation. Links, reparse points, names the listing lacks (another
  case, 8.3 aliases), names ending in a dot or space (Win32 strips them unprefixed) and errors fall
  back to `resolved_source_io_path`.
- **Cache results are published one transaction each, deliberately.** Batching them (Spec 128.2 P3)
  breaks locked `test_import_flow` tests: each finished source must be visible as soon as its result
  arrives, and the job must stop at the first result after every imported Cell was deleted.
- **Publication.** `apply_import_cache_results` skips its stat only for a result marked
  `source_verified_after_write`, which the import worker sets for network jobs: every such build
  ends with a stat guard on the original after its last write.

I/O budget per network source (CI-asserted in `tests/test_network_import.py`): registration does 1
stat in Stage A on a header-cache hit, 1 full hash (into the registration copy when one is made)
and 1 commit-guard stat; a cache build from a registration copy never opens the original and stats
it twice; a staged cache build without one opens the original once, reads it sequentially with no
seeks, and stats it 4 times (a warm hit included); a repeated inspection reads no header. `scripts/profile_network_import.py` measures these
counts per phase and converts them into an SMB wall-time estimate (stat 167 ms, open 30 ms, seek
15 ms, 5 MB/s, matching the owner's per-file figures); use `--files 50 --latency` for a ~2 minute
run and the instant analytic estimate for larger corpora.

**Cache paths and the Windows path limit.** The longest cache path is the data folder plus a fixed
tail of 185 characters: the temporary `<name>.tmp-<32 hex>` of a thumbnail index under
`cache\analysis\thumbnail-index\<analysis>\<plot uuid>\`; the raw cache's `raw__p<parser
identity>.parquet.candidate-<32 hex>` is close behind. Temporary names set the limit, not final
ones. So the data folder may be at most 74 characters for the 259-character limit.
`services/data_path_length.py` measures the tail from the real path functions, logs one warning at
startup from a background thread (measuring imports the cache and parser modules, ~0.9 s) and feeds the orange warning in Settings → Cache (`/api/cache/inventory` `path_length`). A
default root such as `C:\Users\name\.cellxplorer` has ~40 characters to spare. The failures seen in
development came from `scripts/run_backend_tests.py` giving each module `<data root>\<module name>`
under a checkout in `.claude\worktrees\…`; the runner now uses `%TEMP%\cxt-<hash of checkout>` (with
9-character per-module folder names) when `.test-cellxplorer` would be too deep, and a test that
makes its own folders must put them under `CELLXPLORER_DATA`, not a hardcoded `.test-cellxplorer`.
Its `CACHE_PATH_TAIL_CHARS` constant must equal `cache_path_tail_units()` (a test checks it): update
it when a cache file name grows. Running `pytest` directly still uses `.test-cellxplorer`.

Cell deletion is a set operation, not a loop. `delete_cells_from_library` clears each dependent
table with one chunked statement for the whole batch and collects empty replicate groups **once** at
the end; `delete_empty_replicate_groups` uses a single aggregate query rather than a `COUNT` per
group. The per-cell form issued ~55,000 statements and took 8.7 s to delete 1,000 cells, almost
entirely because it re-scanned every replicate group for every cell; batching brought that to ~3,100
statements and 0.45 s. `delete_cell_from_library` delegates to the batch path so the single-cell and
multi-cell endpoints cannot diverge. Cells, sources, and replicate groups are still removed through
the ORM rather than bulk statements, because callers and tests hold those objects and must see them
leave the session. The residual per-cell reads are SQLAlchemy cascade loads on delete; they are not
worth removing with `passive_deletes` given the risk on a deletion path.

Cache removal for deleted sources happens **after** the relational commit and never blocks it. Above
`CACHE_CLEANUP_BACKGROUND_THRESHOLD` sources it becomes a `cache_cleanup` background job, because
1,000 sources is roughly 11 GB of Parquet; at or below it the work stays on the request so the
response can report the bytes reclaimed. Removal is I/O bound — stat every file, then unlink the
tree — so the job uses a four-thread pool, measured at 2.2x over serial on NTFS with little gain
beyond that. Threads rather than processes: the work never holds the GIL. Cleanup stays best-effort
in both paths; an orphaned cache is reclaimable by the normal cleanup action and must never make a
committed Cell deletion look like it failed. Offline or changed sources keep their cache because it
may be the only locally readable copy of that data.

Parsed file headers belong to `SourceFile.header_meta` as one JSON document per source, never
expanded into `CellMetadata` rows. `CellMetadata` is for Cell-level facts only: the curated header
summary, user entries, and `override.*` values. This is a hard performance boundary, not a
preference. A representative NDAX header carries ~977 fields, so flattening it onto the Cell put
~993,000 ORM inserts inside the registration transaction for a 1,000-file import: measured at 395 s
and 3.5 GB of peak Python memory, against 15 s and ~100 MB without it. Because imported Cells cannot
appear until that transaction commits, the expansion alone was what made a large import look frozen
with an empty Cell Database. Removing it took the real registration path from 20.16 s to 0.31 s for
200 cells. The ownership split is also the scientifically correct one: a continued Cell's sources
have their own start times, channels, protocols, and software versions, so a single merged header
misdescribes the Cell. Read a complete header through the per-source on-demand endpoint rather than
folding it into Cell detail, which would cost ~57 KB per source on every open.

Inspection strategy is adaptive at the second-to-third modal boundary: batches of 25 or fewer files
stay serial to avoid Windows process-pool startup overhead; larger batches inspect one first file as
a reusable timing sample, then use the bounded process pool for the remaining files. The inspection
job exposes `sampling`, `starting_workers`, `reading`, and `finalizing` phases. Raw file completion
stops at 90% so in-memory identity matching and response construction remain visible instead of
appearing stuck after all file reads finish. The estimate is approximate and uses the sample rate
and selected worker count; it is not a second benchmark pass.

The backfill must not assume that a per-cycle Parquet cache already exists. If a summary is
incomplete and the current cache is missing, it verifies the source against the stored checksum,
rebuilds the scientific cache at current parser/calculation versions, and then persists the
summary. A missing, changed, or unreadable source is a genuine per-source failure; absence of a
regenerable cache by itself is not.

The Projects explorer gets cell metrics from `/api/tree`. Keep that endpoint relational and
bounded too: cycle/capacity summaries and active-mass metadata are loaded in bulk for the complete
cell set, never through per-cell relationship traversal. Its capacity column is maximum specific
discharge capacity (mAh/g), resolved with the Cell Database precedence
`override → legacy metadata → source file`; raw mAh is tooltip context. Folder rows deliberately
have no scientific rollup because summing cycles across unrelated cells and choosing one subtree
capacity is not a meaningful sample statistic.

## Damaged versus unreadable search files (Spec 131 D)

The search catalog keeps `entries.failure_kind` beside an unavailable header: `format` (the
file's own bytes failed), `timeout` (the reader's deadline) or `io` (access failure, a change
during the read, a reader exit, or anything not proven a format error). NULL means unknown and is
treated as retryable. Only `format` lands in the **Damaged** attention group, which has no Retry,
is excluded from `metadata_unavailable` in `roots()`, and does not count as a scan warning, so a
location whose only failures are damaged files is `ready`, not "Some files need attention".

- `source_format_errors.source_format_damage(exc)` is the one rule: a format rejection kind or an
  archive/XML exception (`BadZipFile`, `zlib.error`, `EOFError`, `ParseError`) in the cause
  chain, and no `OSError` anywhere in it. `neware_excel._load` wraps `OSError` in
  `InvalidNewareExcelError`, so the chain check is what keeps a locked workbook retryable.
- `parsing.read_header_metadata` swallows exceptions into an error dict; its `error_damaged`
  key carries the same verdict so the indexer need not see the exception.
- The column is outside the Spec 127 parity snapshot's `ENTRY_COLUMNS`, and `search()` drops it
  from items; keep failure detail out of `metadata_state` and `metadata_json`, which parity
  compares.

## Online-only cloud files (Spec 129)

OneDrive and SharePoint Files On-Demand placeholders list with their real size and modified
time, but reading any byte downloads the whole file. `services/cloud_files.py` tells them apart
by stat attributes only (`RECALL_ON_DATA_ACCESS`, `RECALL_ON_OPEN`, `OFFLINE`); on the owner's
OneDrive every cloud-only file carried `RECALL_ON_DATA_ACCESS`. Downloading a file or freeing up
its space changes only these attributes and the pinned/unpinned bits, never size or mtime.

- Never read a cloud-only file without the user asking: search indexing stores it as
  `metadata_state = "online_only"`, header hints return `online_only` without reading, and the
  Load cells preview and Continue ask before downloading. The user's **Download without asking**
  setting lifts those prompts, never indexing or hints. Since Spec 131 E the server holds it
  (`AppSetting` `online_only_auto_download`, `/api/settings/online-only-files`), because folder
  tracking and the AI connection follow it too. The browser keeps no copy: until the server
  answers the setting is off (`onlineOnlyAutoDownloadValue`).
- Spec 131 E: the shared server guard is `import_inspection.online_only_refusal` (one stat, or the
  caller's stat; nothing when the request allows the download). `/imports/inspect-paths` refuses
  online-only paths (`source_error_kind = "online_only"`, the size in the message) unless
  the path is in `allow_online_only_paths` or the setting is on. The app names only the files the
  user agreed to in the ask-first dialog (the gate's `ask` resolves to `"download"`;
  `cloudFiles.listedOnlineOnlyPaths`) or the one file a preview chose to download, so a file the
  listing thought local is refused even in a request where the user agreed to others. The older
  all-files boolean `allow_online_only_download` remains for other callers only; no app caller
  sends it (`frontend/tests/cloudFiles.test.ts`). A refusal
  carries the file's `size`; Load cells and Add continuation then ask (`askAgain`) and re-read only
  those files with permission, and previews show the online-only notice
  (`cloudFiles.onlineOnlyRefusals` skips paths already agreed to, so the retry never loops;
  `previewRefusal`). Low-level `inspect_file`
  defaults to allowing (its I/O counts are pinned by the Spec 128 tests).
- Continued-Cell folder tracking marks a new online-only file `online_only` from the listing's
  stat (no open or hash; `import_inspection.online_only_refusal`) unless Download without asking
  is on. There is no Append action (Spec 131.1): the message tells the user to download it in
  OneDrive, and once it is local the ordinary pass reads and attaches it. `online_only` is not
  terminal, so every pass looks at it again by stat only. A waiting (unread) file keeps its place
  in the order: later new files (all others under the default start-time ordering, whose key needs
  the unread start time) are held as `waiting_for_earlier`. The hold is decided before inspection
  (names only), so a held file is never hashed, opened or copied until it can follow; under
  start-time ordering nothing is read until every waiting file is local, then all attach in order.
  When the listing completed (`_iter_files(watch, listing)`), waiting entries whose file is gone
  are deleted, and entries the watch's pattern or extensions no longer match are dropped on save
  and on each pass (`prune_unmatched_waiting`), so a stale entry never holds real files back.
  A waiting file whose size or mtime moves goes back to `pending_stability` but keeps holding
  later files: `stability_state` is `pending_holds_order` (`holds_later_files`), also after Retry
  and when it changes during inspection.
  A folder check commits (`cell_folder_watch._end_write_transaction`) before each file read and
  each chain inspection: SQLite has one writer, and a read may be a download (setting on) or a
  slow share read, so an open write transaction there made every other writer fail with
  "database is locked". The sessions neither autoflush nor expire on commit, so later marks are
  written in short transactions. Because of those commits a user's Ignore can land mid-check: the
  check re-reads the stored status just before attaching and before deleting attached rows
  (`_ignored_now`), attaches only the files ahead of an ignored one, and expires that row so the
  session never writes its old status back.
- An update-after-check job never adopts a changed tail that is now online only unless Download
  without asking is on (`library._source_adoption_skip_reason`, reason `online_only`); it stays
  `changed`.
- The AI tools `check_files`, `import_cells` and the continuation tools refuse online-only files
  (`mcp_file_inspect.refuse_online_only` before the approval; the route guard after), naming the
  size and the file only by its label while names are hidden.
- Anything that hashes or parses an existing source must stat first. Source checks (checksum,
  metadata, retries) never hash an online-only file unless Download without asking is on
  (`library._online_only_unread_result`): size and mtime equal to the recorded ones mean the
  registered file only when that recorded stat is the registered content's
  (`source_location.snapshot_matches_registered`), so it is online (a `changed` mark stays);
  otherwise the result is `online_only`, which leaves the source's status and recorded stat
  untouched. Background scientific preparation (`scanner._prepare_capacity_source_worker`) skips
  an online-only file the same way, and the startup identity bring-forward leaves it out (it
  never stats a network path for that check: it runs on the startup thread and in
  `POST /api/cache/scientific/prepare`). A skipped source gets back the summary state the job
  replaced with `pending` (`scanner._capacity_prior_summary_status`).
- A parser-identity bump re-reads every source of that format. When the bump changes no science
  (`reader_identity.SCIENCE_EQUIVALENT_CHANGES`, any adapter; today only `gcpl22` → `gcpl23`), an
  unpinned render of a source with no cache at the current identity reads its registered cache
  at the predecessor (`reader_identity.usable_parser_identity`, used by
  `resolve_source_parser_versions` and `current_source_refs`), so online-only and unreachable
  sources stay in new analyses, recompute and the Cell Database preview with a newer-parser
  notice. Only a file that cannot be read now without a download keeps the predecessor; a local
  file renders at the current identity and is read again. These are request paths (result-cache
  keys, previews, navigation), so the decision never waits on a share: an `offline` source keeps
  the predecessor without a stat, and a network path always keeps the predecessor whatever its
  stored `location_status` (a stored `online` says nothing about whether the share file grew, and
  the request-thread reparse would hash it over SMB); the startup identity bring-forward, which
  checks each source's fingerprint before reading, or Update from source moves it to the current
  identity. Only a local path is stat'ed (`source_readable_without_download_on_request`). Steps
  and DCIR never reparse, so they read the predecessor whenever the current-identity cache does
  not exist yet, even for a local readable file (`reader_identity.family_parser_versions`, applied in
  `build_analysis_request_context(family=...)`, the result key and their computes). The current identity also needs the stored
  status `online` and, on a local path, a stat equal to the recorded registered one
  (`source_location.stat_matches_registered`): a `changed`/`changing` source, or one whose bytes
  moved since its last check, keeps the predecessor, because the request-path reparse
  (`scanner.parse_file`) hashes the file and would turn it into a parse error. Other bumps
  (Spec 123's MB column, for example) still drop such sources until their cache is rebuilt.
  Every one of these reading decisions (and the inspection, per-file preview, request reparse and
  startup bring-forward ones below) lives in `services/reader_identity.py` (Spec 131.1 Part 3);
  callers ask it and keep no copy of a rule.
- Continuation inspection of a registered chain source (Files tab, folder tracking, Add
  continuation, the AI continuation tools, Cell merge; `files._continuation_existing_source`)
  reads its timing from the predecessor cache whenever there is none at the current identity
  (`reader_identity.inspection_parser_identity`, no stat), since timing is identical. When a
  cache is missing, `continuations.enrich_source_timing(build_refusal=...)` ends a local
  online-only placeholder's inspection with the online-only reason instead of scheduling a build
  (unless Download without asking is on), and the build is keyed on the stored identity
  (`cache.schedule_build(parser_identity=...)`) so no header is read on the request thread.
- Cache cleanup and the scientific size limit treat an online-only source like an offline one
  (`cache_maintenance._source_file_state`): rebuilding its cache would download it, and renders
  leave the Cell out rather than download, so its cache is the only usable copy.
- Passive revision-bound Cycles requests use recorded availability, including on a
  compute miss. Outside that path, the Cycles render's source check (`analysis_engine.source_status_badges`, serial and owner-side
  for family workers) never stats a network source stored `offline`, and stats the other network
  sources on a small pool within one per-request waiting budget (`SourceStatBudget`); an
  unanswered source keeps its stored status and badge. Tests use `network_paths.treat_as_network`
  and a stat that blocks only on threads named `source-stat*`.
- Request paths that rebuild a missing cache (Cycles, Time/Capacity, Chargeability, Rate
  capability compute; the Cell Database cycle preview and replicate cycle frame) go through
  `analysis_engine.request_reparse_allowed`: a local online-only placeholder is not read unless
  Download without asking is on; the Cell is left out with a `source_online_only` badge (a grouped
  light-blue header notice). A network path is not stat'ed there: its stored status decides
  (`offline` is unreadable), and the CP per-file preview (`reader_identity.preview_reading`) follows
  the same rule.
- The live search watcher subscribes to name and last-write changes only, so hydration and
  "Free up space" raise no events. Do not add `FILE_NOTIFY_CHANGE_ATTRIBUTES` without handling
  that.
- To test on a real OneDrive folder, `attrib -P +U` frees up space once OneDrive has adopted the
  folder (it becomes a reparse point, about a minute after creation). Locally, `attrib +O` sets
  `OFFLINE` on an ordinary file, which the app treats the same way. Ask the owner before writing
  into their OneDrive.

## Startup memory, bootstrap status, boot bundle and compute (Spec 138)

**BLAS threads (D1).** `backend/app/main.py` and `packaging/backend_entry.py` set
`OPENBLAS_NUM_THREADS=1` and `MKL_NUM_THREADS=1` with `os.environ.setdefault` before
anything imports NumPy, so an explicit user value still wins. Each OpenBLAS thread reserves
tens of MB of private memory and the backend's NumPy work is element-wise, so one thread
costs nothing. Never set `OMP_NUM_THREADS` or `OMP_THREAD_LIMIT`: Apache Arrow sizes its
global CPU pool from them, and a value of 1 makes every Parquet read in the app
single-threaded. `pyarrow.cpu_count()` must stay the machine's count in the backend and in
a spawned `time_capacity_workers` child; `python scripts/benchmark_spec138.py d1` reports
both, with each process's memory and threads. `tests/test_startup_import_is_light.py` checks
the variables a fresh backend process starts with. Worker processes inherit the
environment, so no per-worker setting is needed.

**Scientific cache budget (D2).** `enforce_scientific_limit` measures the cache folders
first and returns before any source query when the total is within budget. Over budget, it
asks only about the hashes it found on disk, with scalar columns (never `header_meta`), in
`IN` batches, and checks source availability lazily, oldest first, only until enough has
been removed. Network sources are stated through `source_location.recent_network_stat`
(the shared bounded pool), never one serial round trip each. Startup and the five-minute
maintenance pass close the policy-read session before the budget scan
(`_enforce_in_own_session`), so a scan within budget holds no database connection. Online-only cloud placeholders are still never read or downloaded, and
`retained_hashes` and pending preparations stay protected.

**Alpha/Beta status (D3).** `GET /api/{alpha|beta}-bootstrap/status?defer_source_inspection=true`
skips the source-library inspection only when setup is plainly complete: acknowledged for
this install, no apply failure, no outstanding stage and a readable marker. In every other
case it fails closed to the full status. A deferred response leaves the source fields
`null` and sets `sourceInspectionDeferred: true`; the frontend asks for deferral only when
the setup gate is not required on this launch (`bootstrapStatusPath` in
`betaBootstrapPolicy.ts`), and the choice screen, which reads those fields, is never
reached from a deferred response. A full inspection opens the source database read-only
once (`_inspect_database_direct`), sees un-checkpointed WAL content, and is cached by path,
channel, destination, schema revisions and the size and modification time of the
database and its `-wal`, `-shm` and `-journal` files. Any change re-inspects.
`clear_inspection_cache` is the module's `reset_for_tests`. Staging a copy still runs its
own integrity check on the staged copy.

**Boot bundle (D4).** `vite build` fails when `dist/index.html` preloads a lazy-only chunk
(Plotly, `AnalysisEditor`, `StepsPlotCard`, the `Plot` component, the closed dialogs) or
more than 1.8 MB of JavaScript in total (`frontend/src/bootBundlePolicy.ts`, the
`bootBundleBudget` plugin in `vite.config.ts`). Raising the limit or removing a pattern
needs a reason in the change. Two kinds of leak to watch for: a constant imported from a
heavy module (the MCP settings query key now lives in `features/mcp/mcpQueryKeys.ts`), and
a component that is always mounted but whose work only starts later (`McpRenderHost` is a
small watcher; drawing lives in `McpRenderRuntime.ts`, imported when the AI connection is
on and on the first request, and a failed load fails that request with a message).
Closed dialogs use `preloadable()` from `preloadableLazy.tsx` (listed in
`closedDialogs.ts`): before the chunk arrives the dialog renders inside `Suspense`; once
preloaded, it renders directly, with no Suspense boundary. `App.tsx` preloads them at the
first idle moment after the database is ready, and `prefetchAnalysisEditor()` 2 s later;
once preloaded, a first Ctrl+K opens synchronously, while one pressed earlier waits for the
chunk. A chunk that fails while its dialog opens must not reject `React.lazy` (it keeps the
rejection and blanks the window): the dialog closes with a message, and the next open retries. The update and Beta-install dialogs were always
mounted before and now mount on first open (`useMountedOnceOpened`, called before any early
return). Mantine's Modal plays its enter transition and records where to return focus only
when `opened` changes, never at mount, so those two are wrapped in `openAfterMount`: they
commit closed once, then open.

**Analysis compute (D5).** `cycle_energy.resolve` reads its columns once and runs on plain
lists (`_resolve_columnar`); per-row pandas access remains only where verified GCPL
evidence is written. Frames it cannot read column-wise (duplicate labels, rows missing from
the cumulative inputs, or a write into an absent column) keep the original row loop
(`_resolve_rows`), which defines the semantics. A one-source stitch skips `pd.concat` and,
when source cycles already ascend, the identity sort. `resolve_selection` loads Cells and
replicate groups with their links in one query per kind, then still asks `db.get` for each
reference so missing references behave as before. The session's identity map holds rows
weakly, so the prefetched rows must stay referenced while resolving: discarding the query
result let them be collected and brought back the per-row selects. Every family compute
and the Time/Capacity worker path resolve once and pass the result to
`ensure_canonical_cycling_available(..., resolved=...)`. Check any change here with
`python scripts/capture_analysis_parity.py --compare <snapshot>` (four cohorts × ten entry
points) against a snapshot captured on `main`, and time it with
`python scripts/benchmark_spec138.py d5`. Single runs on a laptop vary by about 30%, so
compare interleaved runs of both trees.

## Parsing and cache-build fast paths (Spec 138.1)

Each fast path keeps the original next to it, and the original defines the semantics:

- Maccor text chunks: `maccor_text._decode_lines` reads a chunk once with the pandas C parser and hands it to
  `_decode_columns` on any doubt (CR, NUL, non-ASCII, row count, any failed conversion). Never let the fast path
  raise its own rejection.
- Maccor record durations: `maccor_records._duration_minutes` (Arrow RE2, ASCII twin of the pattern) falls back
  to `_duration_minutes_rows` for the whole column when any row does not match.
- `time_capacity_derived._phase_capacity_columnar` returns None for anything other than numeric cycles with
  string phases; `_phase_capacity_rows` is the reference. Carries are summed in row order, not with `cumsum`,
  because `cumsum` can round differently.
- `cache._first_integer_cycles` uses `np.unique` below 2**53 and the set loop above it.
- `parsing.read_header_metadata(..., include_protocol=False)` is for file search only; import and registration
  keep the protocol, whose cut-offs they store.

Under pandas 3 the reader's string columns are the default `str` dtype, and `pd.to_numeric` converts them through
the same object path as Python `str` objects, so passing the objects is equivalent and skips one conversion.
Check any change with `python scripts/benchmark_spec138_1.py --write <file>` on the unchanged tree and `--compare`
afterwards; the comparison includes dtypes, index, NaN positions, the sign of zero and exception messages.

## Search indexing, query and folder watching (Spec 138.2)

- **Discovery** (`import_search_worker.scan_root`) lists folders of a network root with 8 threads and at most 16
  listings in flight; the walk, catalog lookups and spool publication stay on the worker thread, so entries,
  errors and the `complete` flag equal the serial walk. Previous facts come from one `IN (...)` query per 128 keys.
  Progress goes out at most every 0.5 s or 128 files: each message is a `roots` commit in the indexer.
- **Excel search headers**: with `fast_only`, `neware_excel._read_archive_metadata_inputs` reads the `test` and
  `unit` sheets from the already-open archive and raises `_ArchiveRowsUnsure` for anything it does not treat
  exactly like calamine (formulas, dates and custom number formats, rich text phonetics, odd cell types, CR in
  XML). Any exception falls back to calamine. Import and registration always use calamine.
- **Catalog connections**: only the indexer's catalog pools connections (`Catalog(pooled=True)`). An open handle
  stops Windows from renaming or deleting `catalog.sqlite` (WinError 32), so the indexer closes the pool on stop,
  `_open` closes a connection whose setup failed, and a replaced file (new `st_dev`/`st_ino`) drops the pool.
  A returned connection is rolled back and loses its temporary tables.
- **Full-text trigger**: `entries_au` fires only when `search_text` changes; an unchanged re-index writes no
  `search_fts` rows. `search_text` keeps each path form once (schema 9); the parity test compares the distinct
  lines of the stored text.
- **Read cache** (`Catalog._cached`): derived reads (techniques, a query's total, whole-catalog folder counts) are
  kept under the catalog and WAL files' size and `mtime_ns`, taken before the read, and every write method clears
  them. A read inside a transaction passes the state taken before `BEGIN`; one taken later could label an older
  snapshot as current. A total that reads the library is also keyed by the kept library snapshot.
- **Query route** (`import_search_filters._query`): the whole-catalog `folder_counts` table is built only to filter
  or sort by folder count, otherwise only the page's folders are counted. The whole library goes into the
  temporary `search_library` table only when a clause or the order reads it (`l.` or `search_library`), otherwise
  only the page's rows. `+e.extension` keeps the near-total format index from hiding the name and folder indexes.
- **Library snapshot cache**: `library_snapshot` reuses its result while `library_generation.database_key` is
  unchanged. The key is a commit counter (engine `commit` event at commit start and session `after_commit`) plus
  the size and `mtime_ns` of `cellxplorer.db` and its WAL, so writers outside the session factory, raw `sqlite3`
  connections and other processes also end it. `PRAGMA data_version` is not usable: it is per connection. A
  caller's own transaction is never served from the cache, and only engines passed to `install` are tracked.
  Callers must not change the returned mappings.
- **Folder watching** (`cell_folder_watch`): each distinct folder is listed once per pass (network folders on up to
  6 threads), names are filtered before anything is resolved, and a regular file's resolved path is the resolved
  folder joined with its listed name. Links, reparse points, names ending in a dot or space and long paths still
  call `resolve()`. Stability uses a fresh `stat` of matching files, never the listing's: on NTFS a directory
  entry can show the old size of a file another process is writing.

Measure with `python scripts/benchmark_spec138_2.py discovery|catalog|query|watch`. Set `CX_BENCH_TREE` to an
exported older tree to compare.

## Startup imports and the installer (Spec 138.3)

- **Alembic loads only to migrate.** `migrations/registry.py` lists each revision's identifiers and module name
  and imports a revision module only through `MigrationRevision.module`. The revision modules import Alembic
  (about 1.8 s of `import app.main` on the owner's PC). `_bundled_modules()` keeps static imports for
  PyInstaller and is never called. `database_migrations` imports Alembic inside `_apply_migrations`. A new
  revision goes in both places; `tests/test_database_migrations.py` checks the identifiers against the modules,
  and that a current database imports neither Alembic nor a revision.
- **Keep `pyarrow.dataset` and Acero in the bundle.** `pd.read_parquet` → `pyarrow.parquet.read_table` imports
  `pyarrow.dataset` at runtime, and `arrow_dataset.dll` loads `arrow_acero.dll`. Only modules nothing imports at
  runtime may be excluded (`unittest` and `pydoc_data` are).
- **`openpyxl` warm-up stays.** `maccor_records` and `neware_excel` import it at module level and `parsing`
  imports `maccor_records`, so every first preview, hint or inspection needs it. It costs about 0.9 s and 7 MiB
  of private memory, paid after the API listens.
- **Release executable profile.** `[profile.release]` stays fast to build (`lto = "off"`, incremental). The
  release workflow's two packaging steps, and `build-app.ps1 -Distribution`, set `CARGO_PROFILE_RELEASE_*` for
  thin LTO, stripped symbols, one codegen unit and no incremental build. The preflight Rust cache does not use them.
- **Installer compression stays `/SOLID lzma`.** Measured with `scripts/benchmark_installer_compression.py`:
  zlib extracts about 4× faster (3.7 s against 14.4 s) but the setup grows from 58 MB to 74 MB.

## AI connection latency (Spec 138.4)

- **Technique from the index.** `mcp_discovery.cell_facts` reads the technique by source id with
  `database_maintenance.picker_technique_sql`, so `ix_source_files_picker` answers it. A bound-parameter
  `json_extract` on `header_meta` parses every header document.
- **Bulk loads must be held.** The ORM identity map is weak: objects loaded only to warm it (`load_cells`,
  `preload_cell_sources`) are dropped before the next `db.get` unless the caller keeps a reference.
- **One serialisation per result.** `_text_result` returns a `_StructuredText` that remembers its structured
  values, so `_scrub_result` re-serialises only the scrubbed values. `mcp_sent_record.json_size` equals
  `len(json.dumps(..., ensure_ascii=True, separators=(",", ":"), default=str))` without serialising base64 figures.
- **Waiting without resources.** `/calls/{id}/events` closes its session after the key check and awaits
  `mcp_calls.events_waiting`; every change to a call wakes thread and loop waiters through `_notify_locked`. The
  bridge opens `/events` only after 60 ms, reuses one keep-alive connection per thread (replaced after 2 s idle,
  inside uvicorn's 5 s keep-alive, or at once when the backend closed it: checked before sending, because
  repeating a request could run a tool call twice) and caches `connector.json` by size and `mtime_ns`,
  but only once the file is 2 s old: two same-size writes within one clock tick look the same.
- **Task file.** `mcp_tools.call_tool` runs inside `mcp_tasks.batched_writes()`. A new wait inside a tool must
  call `mcp_tasks.flush_writes()` first, so the file is never older than what the scientist can see.
- **Hidden names.** The real-name → label mapping is cached on `library_generation.database_key`. A session with
  uncommitted edits reads afresh. `mcp_access.shared()` lets several reads in one request (`list_resources`) use
  one policy; each gets a copy with its own `keep`.

Measure with `python scripts/benchmark_spec138_4.py`, and `CX_BENCH_TREE` for an older tree.

## UI responsiveness and idle work (Spec 138.5)

- **Window listeners in a hook.** `useWindowPointerDrag` (`workspace/tabPointerDrag.ts`) adds its four window
  listeners once and reads the latest handlers through a ref. An effect without a dependency list re-adds them on
  every render. Measure each tab's rectangle once (`measureTabSlots`), never inside a sort comparator.
- **Plot callback identity is not a cost.** react-plotly.js re-binds handlers only inside `updatePlotly`, which runs
  for a figure change; `plotGeneration` moves only in `onInitialized`/`onUpdate`. Memoising `Plot.tsx` callbacks
  saves nothing and risks the Spec 133 runtime.
- **Polling roles.** React Query stops an interval while the document is hidden unless
  `refetchIntervalInBackground` is set; the app turns `refetchOnWindowFocus` off globally, so a background poll
  that should catch up when the window returns sets it back on per query. Notification polls (Analysis updates,
  AI changes, app updates) keep their hidden-window behaviour. Each observer with `refetchInterval` keeps its own
  timer, so one query polled from two components fetches twice: poll from one place
  (`source-check-job` from `BackgroundActivityController`; `mcp-settings` through `mcpSettingsRefetchInterval`,
  which stops while the AI connection is off).
- **Cache preparation timer.** `CacheWarmupCoordinator` keeps one `setTimeout` planned by `nextWarmupDelay`. After
  an empty `/api/cache/warmup/next` no timer runs until user activity, "Refresh cache now", a settings change or a
  changed `analyses`/`analysis`/`analysis-updates` query (`WARMUP_QUEUE_EVENT_ROOTS`; a save writes `["analysis",
  id]` with `setQueryData`, so a new saved-plot path must keep landing in one of these roots). "Only when hidden" rechecks the Tauri
  window every 5 s, because tray hiding fires no page event.
- **Update download progress** goes through `createDownloadProgressBatcher` (one state change per 150 ms, the byte
  total unchanged; flush before "finished" and after the download resolves, cancel on failure).
- **Window frame.** `main.rs` re-applies the DWM frame on `Resized` only when `(decorated, maximized)` changed for
  that window (`window_frame.rs`); focus, theme and scale changes always apply. `DesktopTitleBar` asks
  `isMaximized()` at the first resize event and then at most every 150 ms plus once after the last.
- **Backend idle loops read nothing while nothing changed.** `automation.is_paused_cached` and the source monitor's
  inputs are cached on `automation.library_key` (session factory's engine plus `library_generation.database_key`);
  `set_pause` clears the cache and calls the pause listeners, which wake the search coordinator and the source
  monitor at once. `Catalog.roots(counts=False)` is cached by `Catalog._cached` and returns copies; every root write
  (`root_state`, `sync_roots`, `rebuild`) must call `_changed()`. The paused idle loop writes a root's paused state
  only when it differs. The source monitor opens a short session per step, none across a wait, and commits its
  status only when it changes.
- **`WarmupCoordinator.complete`** clears `_active` under the lock, does the capability and thumbnail checks
  without it, then takes it again; the job end is recorded only if `_job_id` is still that job and nothing is
  active.
- **`background_jobs`** keeps `_item_index[job_id][item_id]` → the first item with that id (as the linear scan
  found). Replacing `items` through `update_job` or appending through `append_items` must keep it current;
  `has_running_job()` answers without copies.
- **Activity index.** `list_analysis_updates` reads `ix_activity_events_action_created_id` (migration 0010) with
  no temporary B-tree; `tests/test_database_migrations.py` checks the plan.
- **Startup snapshot writes** skip when every startup query still holds the data reference last written; a poll
  with equal data keeps its reference through structural sharing, so it neither schedules nor writes.

Measure the backend idle loops with a probe that counts `sqlite3.connect`, engine `checkout`/`commit` events and
`Catalog.connect` for the indexer with one empty root plus the source monitor (see the Spec 138.5 results).

## Frontend startup summaries

`frontend/src/startupQueryPersistence.ts` persists only compact navigation summaries:

- cells with an empty search,
- analyses with an empty search,
- replicate groups,
- the folder tree.

Raw cycling data, analysis-compute results, previews, searched result variants, and cell details are
intentionally excluded. The snapshot is namespaced by database UUID and schema revision.

These four summary queries use infinite in-session `gcTime`. This is deliberate: React Query's
normal garbage collection once caused whichever page had not been visited recently to disappear
from the next startup snapshot. Once the backend reports ready, all four summaries are refreshed
together and the snapshot is flushed. A `pagehide` flush protects quick close/reopen cycles.

During background verification, cached rows remain visible. Connectivity failures and HTTP 5xx,
408, 425, and 429 responses are transient and retried. Permanent client errors are surfaced. A
pending or failed analysis query must never be represented as a genuine empty database.

Tests live in `frontend/tests/startupQueryPersistence.test.ts` and
`frontend/tests/apiRetryPolicy.test.ts`.

## Analysis plots and artifacts

Reference lines are presentation-only `PlotStyle.reference_lines` JSON. The pure
`plotting/plotReferenceLines.ts` normalizer bounds imported settings, repairs IDs
deterministically and composes named shapes/annotations after family-owned geometry.
Every layout builder publishes scientific axis descriptors in layout metadata;
the editor uses that same metadata for its real-family draft preview. Bind numeric
positions and bounded perpendicular spans to axis identity, quantity and units,
never to editable title text. Unavailable or changed quantities hide a reference
until the user explicitly rebinds it; categorical axes cannot hold numeric
thresholds. Time/Capacity additionally binds voltage-channel selection, display
coordinate semantics and derivative normalization, and distinguishes stacked
lower-left `y2` from lower-right `y3`.

Reference labels use local axis-domain coordinates for free placement, including
stacked subplots. A full-domain vertical line spans the whole stacked figure;
its free label keeps paper Y coordinates so dragging in the lower panel does
not move the label into the upper voltage domain. The shared Plot wrapper converts completed owned annotation
moves using the actual resident axis ranges/domains and preserves existing
family relayout handlers and visibility-loop guards. Plotly 2.35 exposes only a
global annotation-position edit flag: activate it only when every annotation is
an owned reference label. Never enable shape or annotation-text editing, or
reposition foreign annotations. The modal owns its draft and preview; Apply
writes once, and Cancel/Escape discards it. Live, saved, thumbnail, image/PDF and
portable figures share layout composition; scientific traces, data exports and
cache identities remain unchanged. Tests include production-family layout
evaluation and the production Plot wrapper's update-event lifecycle.

Interactive plots may use WebGL for responsiveness, but saved thumbnails and portable-report
fallbacks are persisted artifacts. Updating a saved plot must invalidate and regenerate every
artifact derived from that plot's final figure and styling signature. Do not regenerate thumbnails
during every report export when the valid saved artifact already exists.
`SAVED_PLOT_THUMBNAIL_RENDER_VERSION` participates in `savedPlotPreviewSignature`, which
also keys the full saved figure reused by portable reports. Increment it when a renderer
change makes old figure annotations or provenance stale, even if the scientific data signature
is unchanged; otherwise the live plot can disagree with a retained report figure.

Stacked Time/Capacity current series use source, panel and quantity in their
appearance keys. Their lower-panel defaults and overrides are separate from
the voltage traces. Native data exports carry an explicit list of visible
current panels and names; an absent list preserves the older export contract.

Cycles member rendering, CE Appearance entries and visibility targets share
`cycleDisplayPolicy.ts`. An individual belongs to the displayed set when its
own group lacks an aggregate or individual members are enabled. Do not suppress
all grouped cells merely because another group has an aggregate. CE visibility
is independent of the primary quantity, and absent/nonfinite CE has no trace.

User-level series visibility is presentation state in
`AnalysisSpec.presentation.hidden_series_ids`, separate from scientific selection and cache
identity. The shared `frontend/src/components/Plot.tsx` wrapper keeps Plotly legends passive by
disabling both native item-click and double-click visibility mutations; it memoizes the derived
passive layout by incoming layout identity so this policy does not defeat Plotly relayout guards.
Family-owned header actions update the persistent set through `analysisVisibility.ts`. Applicable
series are rebuilt from the current data/filter context; first-class descriptors such as Cycles CE
and selected Time/capacity voltage channels have independent stable keys, while helper traces
follow their primary target and are not independent visibility entries. Because the presentation
state is part of the saved-plot view signature, isolating or restoring a series is a real saved-
plot edit and survives update/reopen.

Plot cards that remember their rendered size for export settings must guard the `setPlotSize`
update by comparing width and height with the current state. Plotly's `onUpdate` fires again after
React rerenders; storing an equivalent new size object on every callback creates an update loop
that becomes visible when opening or closing the style panel resizes the plot. Follow the guarded
`rememberPlotDiv` pattern used by the Cycles and Time/Capacity cards.

The Analysis Database and Projects explorer render saved-plot counts and hover previews through
the same `frontend/src/features/analyses/database/AnalysisPlotSummary.tsx` component. It uses the dedicated 4:3
`variant=preview` asset, not the wide saved-row thumbnail. Keep preview presentation and cache
lookup behavior there rather than rebuilding a second hover card in another page.

Each saved plot has two lightweight, legend-free image derivatives stored in the same cache record:
a compact wide thumbnail for saved-plot rows and portable-report selection, plus a separately
laid-out 4:3 preview for analysis-database hover panels. Do not make a 4:3 preview by fitting the
wide portable SVG into a 4:3 canvas; Plotly must first re-layout the figure at 4:3 or the result is
only a letterboxed wide plot. The renderer writes WebP when the browser supports it and falls back
to PNG. A cache record is prepared only when both derivatives exist. A thumbnail-rendering change
must bump both
`SAVED_PLOT_THUMBNAIL_RENDER_VERSION` in
`frontend/src/features/analyses/editor/policies/analysisPlotPolicy.ts` and
`THUMBNAIL_CACHE_VERSION` in `backend/app/services/analysis_cache.py`. Prepared markers record the
backend version, so the idle coordinator requeues obsolete thumbnails while reusing an existing
full plot artifact whenever possible. The coordinator's cheap analysis probe must include that
renderer version; otherwise a previously completed all-ready scan can suppress the migration.
Likewise, a thumbnail embedded in an older full artifact is not proof that the dedicated current-
version thumbnail exists: rebuild from the cached SVG and complete warmup only after the versioned
thumbnail cache has been written.

Time/capacity views limit each displayed trace to a bounded number of representative points. CSV
exports and scientific calculations must not silently inherit display-only downsampling. Portable
reports keep serialized Plotly figures for interactive browsers and frozen SVG fallbacks for
restricted viewers. See `docs/portable-analysis-html.md`.

Full-resolution Time/Capacity voltage/current data exports use the same indexed per-Cell boundary
as ordinary requests and may dispatch through the already-warmed bounded process pool when more
than one Cell is selected. The worker result is parity-checked against the established full
serial path and falls back to it when the indexed plan, pool, or publication boundary is not safe;
derivative and other unsupported full-resolution requests remain on the established path. The
frontend keeps the plot mounted and reports request and save stages beside the export controls.
Consecutive single-source CSV and Parquet exports use the backend-native `/time-capacity/export`
boundary: the frontend sends only resolved live visibility/naming metadata, while the backend
computes `precision=full`, `compact=True` rows and writes the file directly. Both full-series and
current-plot-range exports use this path; range filtering is inclusive and happens before file
serialization. This avoids a large JSON round trip and browser-side table construction. Compact
full-precision time-axis planning retains the established phase labels but omits unconsumed
capacity transforms: precision retains source rows, while compactness controls which scientific
arrays are calculated and returned. Do not persist these one-shot results in the analysis result
cache. XLSX, derivative,
and unsupported or multi-source layouts retain the established full-result browser fallback,
including source-boundary semantics. Parquet is the preferred large-export format because its
columnar encoding is much smaller and faster to write than text CSV.

Compact time/capacity responses are specific to the selected X-axis and display mode: the backend
ships `display_x` plus only the raw X array needed for that request. Therefore the frontend query
signature must include every setting that changes those values, including `x_axis`, `time_unit`,
`display_mode`, and an electrode-area override. Excluding one while changing only the displayed
axis title produces a convincing but scientifically wrong stale plot. Areal capacity resolves the
cell's `electrode_area_cm2` metadata unless the analysis supplies a positive override; keep both
the metadata value and override in the scientific/cache inputs.

For ordinary Time/Capacity, `display_mode = consecutive` with a capacity X axis is a backend-owned
acquisition-order display coordinate. It concatenates each active charge/discharge segment after
removing that segment's local origin, so phase/cycle/source counter resets never reset the plotted
X coordinate; neutral/rest rows hold the current displayed capacity. Each Cell starts at its own
zero, while an ordered continued Cell preserves the running coordinate across sources. The
scientific phase-capacity arrays and per-cycle quantities remain unchanged, and the same linear
transform is used by the indexed worker and the established fallback.
Viewport refinements reuse exact per-Cell cycle origins computed before
overview downsampling. The bounded request therefore reads only the requested
cycle window; it never replays a preceding raw prefix or reconstructs
scientific capacity in the frontend.

Since Spec 040.4, the compact response's `voltage_v` array (still that key regardless of the
selected channel — see `docs/agent-knowledge/canonical-cycling-data.md`) holds whichever canonical
voltage column `computation.time_capacity.voltage_channel` selects
(`voltage`/`working_potential`/`counter_potential`). This is a scientific input exactly like
`x_axis`, so `voltage_channel` must be in the frontend query signature too — omitting it would
reuse a cached primary-voltage response after the user switched to an electrode potential.
The frontend keeps that full `dataSignature` as the fetch/cache identity and carries a second
`timeCapacityCompatibilitySignature` in the React Query key. Only cycle-window, point-density, and
viewport-width changes reuse the previous result as placeholder data; changing selection, protocol filtering,
coordinate/unit/display meaning, normalization, voltage channel, or derivative semantics clears
the old visible result until the new response arrives. Both live and saved Time/Capacity POSTs
consume React Query's abort signal, while backend synchronous work remains outside the browser
cancellation guarantee. A retained placeholder is display-only: plot/image/vector export stays
disabled until the current query resolves, while the separate data-export path requests and validates
full-resolution data for the current identity.

Voltage/current requests must contain at least one selected voltage channel.
Missing or explicitly empty saved selections recover to primary `voltage` in
the frontend and backend, and the selector cannot remove its final channel.
A transport failure before an HTTP response is not a scientific empty result:
keep a compatible last-rendered figure visible and offer retry, but never label
data from a different voltage-channel selection as the current result. If no
compatible result has ever loaded and the API is unreachable, the plot cannot
show new data.

New Time/Capacity plots use line-only defaults (`marker_mode: none`), including
when a selected default preset carries marker modes in per-series rules or
overrides. Marker choices made after plot creation and existing saved plot
styles remain intact. Time/Capacity plots do not add synthetic source-boundary
marker traces; source identity remains in export provenance, while hover shows
global and local cycle identity.

Time/Capacity separates two time references under the internal `consecutive` transform.
`time_reference: selected_range` (the default for older saved plots) is labelled **Cycle-aligned**:
each Cell starts its selected range at zero, and duration differences accumulate inside the range.
Explicit x-axis bounds remain relative to each new range, including when they show no data.
`time_reference: test_start` is labelled **Continuous**: all cycles remain on the accumulated
recorded-test-time axis, cycle navigation is unavailable, and the x-axis range selects time.
For a chain beginning with OCV or an unpaired discharge, Continuous uses the first
recorded sample as zero. Cycle-aligned uses the first selected cycle and retains
earlier measurements at negative times when the full range includes those rows.
Continuous requests ignore saved cycle bounds/explicit cycle selections without mutating them;
switching back therefore restores the previous cycle selection. These references apply to the
time axis of voltage/current plots; derivative, overlap, and capacity navigation keep their contracts.

Indexed cycle-start metadata restores canonical coordinates without preceding raw reads, then
subtracts the selected origin. Per-cycle restoration preserves elapsed gaps across sparse cycles
whose step timers reset. The serial legacy fallback computes continuity before selection.
Refinement retains the overview's origin while reading its narrower cycle window; it must bypass
Continuous mode's ordinary full-range normalization. Live plots, thumbnails, and full-resolution
exports use the same coordinates. Time/Capacity result schema 11 and the frontend coordinate
revision invalidate results and previews carrying the earlier implicit-origin semantics.

Buffered viewport panning remains disabled experimental code: `timeCapacityPanningEnabled()` still
fails closed. Production slider movement publishes integer cycle windows, with latest-wins
backpressure and a mildly reduced point budget in Cycle-aligned mode. Placeholder data keeps the
previous complete figure until the matching window arrives. Each newly selected window starts
at its own zero; no old figure is relabelled while the replacement request is pending.

**Default window in one request (spec 122).** A new, untouched Time/Capacity plot sends
`default_window: {latest: 30, maximum}` with its stored `1-3` spec. Spec 136 takes the recorded
maximum from the selection readiness response, independently of the library picker. A
revision-bound request uses the actual stitched extent when the source plan proves it.
The server answers with `resolved_window` only when
that window is final: no cycle pairing, no specific cycles, no continuous time, and every Cell's
memoized source plan is complete and needs no paired-cycle check (`needs_cycle_check`). It then
computes the resolved window, whose spec alone owns the result-cache key, and adds
`resolved_window` to the response after persistence, never to the stored body. Otherwise it computes
the request unchanged. The client keeps discovery rows hidden until it knows the paired
extent and has the rows for the final range. An explicitly saved subset keeps its own range.
The client keys the
request with an extra `default-window:<latest>:<maximum>` part so the answer never lands in the
ordinary `1-3` entry, seeds the ordinary query for the settled range before adopting it, and only
adopts over the range it asked about. Navigation's own last-30 default is disabled once the server's
window is adopted. Do not drop the extra key part or the seeding: the first lets a later explicit
`1-3` request read a 192-221 result for 30 minutes, the second sends the second request this exists
to remove.

**First plot click.** The active family highlight and the New action must use the same
committed family. Deferring the switch by one animation frame plus a timer lets a
quick click create the previous family's draft. To check this, click New on the frame
after selecting each family and trace both the requested plot type and the card height.
Time/Capacity range discovery belongs inside the normal loading body. Reserve the real
navigation rows while hiding their provisional values. An early return with a status
line shrinks the 420 px empty workspace to one row until the first response arrives.

**Plot entrance (spec 122).** `<Plot entrance>` hides the surface in a layout effect, before the
browser paints Plotly's first frame, and `plotEntrance.ts` fades it in with one compositor-only
Web Animations opacity animation once Plotly has drawn. A per-series fade (redrawing Plotly's WebGL
scene with per-line opacity, about 0.5 ms per frame) worked but was removed by the owner as not
visible enough: the editor's busy spell after opening takes most of its frames.

Measured pitfalls, each of which made the fade invisible or slowed opening:
- A CSS animation started at mount runs while Plotly blocks the main thread.
- A surface hidden at opacity 0 is not painted, so its whole first paint (140-160 ms) landed on the
  fade's first frame. Hide at `PLOT_ENTRANCE_HIDDEN_OPACITY` (0.01) so it is painted while hidden.
- The editor is busy for up to about a second after a plot opens. Waiting for smooth frames before
  fading held a drawn plot back by that long; the fade therefore starts on the first frame, and when
  that work blocks painting the plot simply appears as it would without the entrance.
- The surface hold starts in the first frame Plotly has drawn into the surface
  (`_fullLayout`), not on react-plotly's initialized event, which came up to a second later on a
  busy page and held a drawn plot back that long.

A new figure, purge, draw error, pointer input, wheel or unmount ends the entrance at full opacity,
and a surface whose first draw does not arrive within 1.5 s is shown anyway, so a failed draw can
never stay hidden.

**Opening budget (spec 122, measured on a second opening in one session, production build).**
Plotly draws in about 190 ms and the editor re-renders in about 22 React commits totalling about
300 ms; most of that is the Time/Capacity card building its figure, which is necessary. The draft
thumbnail (a second hidden Plotly render plus a PNG, 300-410 ms on the main thread) is not part of
opening: `holdPlotOpening()` marks every opening surface and the portable-artifact queue awaits
`whenPlotOpeningsSettle()` (capped at 2 s) before its idle wait. Do not start thumbnail or export
rendering inside a plot's opening.

**WebGL shader warm-up (spec 122).** The first WebGL plot of a session compiles Plotly's shaders
(about 165 ms on an empty browser profile, about 30 ms once the profile's on-disk shader cache is
filled; Chromium and WebView2 keep that cache across restarts) and creates a context. Later plots
reuse them. `scheduleWebGlWarmup()` draws one 64 px off-screen line-and-marker scattergl plot 5 s
after startup at idle priority and purges it, unless a WebGL plot is already on screen. It is best
effort and must never block or show anything.

Ordinary committed cycle navigation has a separate request-admission boundary: the first selected
range remains the only in-flight query and subsequent button/jump/history selections replace one
latest pending range. The parent analysis spec is still updated for the intentional dirty state, so
the current range is persisted only by the explicit plot Update action. A semantic plot-setting
change or the start of slider preview cancels this committed-navigation session; slider preview and
buffered panning continue to use their own schedulers and are never routed through the committed
range request.

Adaptive Time/Capacity refinement is display-only and ephemeral. Completed pointer relayouts
start requests immediately; there is no debounce or animated reveal retaining the old coarse
lines before publication. On the first accepted response for a request generation, the card copies
the already-rendered WebGL data canvas once (at most 16 MiB of RGBA pixels), publishes the new
figure immediately, then crossfades that old bitmap out and the completed new canvas in over
220 ms using Web Animations. No coordinates, samples or Plotly traces are interpolated, and no
per-frame Plotly update is issued. Axes, legend and interactions are outside the snapshot.
The two true renderings briefly coexist during the dissolve; later chunks do not restart it.
Reduced motion, SVG fallback, oversized surfaces or snapshot failure use immediate replacement.
A resized/remounted canvas or changed axis range/geometry cannot accept a captured frame.
The completed Plotly data array must match the accepted render; unrelated update events cannot
start its fade. Visibility frame holds are excluded, and both WebGL context/focus layers are
captured together. New gestures, presentation changes,
cancellation, invalidation, tab deactivation and unmount cancel and remove the snapshot.
Request generations and cancellation reject stale responses. Each accepted cycle batch
is published immediately. Incomplete batches never enter the resident detail cache, and an
incomplete sequence failure falls back to the overview. Zoom memory preserves the axes during
replacement, including the explicitly retained stacked viewport.

The per-mounted-card time-axis detail LRU holds at most eight entries and a conservative 16 MiB estimate.
Admission estimates sample-array storage from array lengths, without walking sample values.
Inspection of trace headers and short string metadata is bounded; unfamiliar oversized metadata
fails admission. Both foreground and prefetched results use this same accounting path so a
final foreground batch does not pause painting for a per-point cache-size scan.
Reuse requires matching overview/scientific compatibility identities, every overview Cell,
viewport containment, cycle-range coverage, and explicit server `display_sampled: false` for
every trace. The overview supplies exact `display_cycle_spans` computed before sampling so a
wholly omitted cycle cannot be mistaken for absent data. Legacy metadata and sampled responses
fail closed. A completed cached foreground may trigger one optional 20% x-margin request
limited to 64 cycles; it never replaces or delays the foreground and is cancelled by a new
gesture. Reuse of that margin still requires the same completeness checks. Data/compatibility
changes clear the cache; it is not persisted or used for scientific exports. Capacity axes retain
immediate foreground refinement but are excluded from resident caching and margin prefetch:
their per-Cell origins depend on the requested cycle window, so matching data signatures alone
do not prove a buffered response has compatible coordinates.

Time/Capacity responses keep ordinary decimation continuous. `display_sampled` describes
resolution loss; it does not imply a real data discontinuity. `display_break_before` is reserved
for evidenced intervals removed by x-viewport clipping before sampling, where a curve leaves
and later re-enters the requested interval. The renderer inserts aligned null separators only
there, without multiplying Plotly traces. Existing masks, phase/cycle segmentation and source
provenance remain intact; an independent request boundary alone does not introduce a gap.
Overview sampling includes current extrema alongside selected voltage channels. Exact coordinates
and per-Cell origins are computed before display sampling. The response schema version is bumped
for the new metadata; scientific calculations and full-resolution exports retain their transforms.
A cold zoom can still briefly magnify a continuous coarse overview while real detail is fetched;
no completeness claim or scientific discontinuity is inferred merely from skipped sample rows.

The pointer-driven relayout handler is a hot path: build the Time/Capacity viewport index once
per resident overview result, then resolve zoomed cycle bounds by visiting cycle spans only. Do
not scan every plotted point or allocate per-point objects from each Plotly relayout event. Apply refined figures in one update; repeated
full Plotly redraws for opacity animation add work after detail is already available.

In the shared `Plot` wrapper, `traceVisibilityLayoutUpdate` is only a follow-up to an actual
trace-visibility restyle. `Plotly.react` already receives the declarative axis layout when a
figure mounts; an extra `Plotly.relayout` on that initial no-change path can leave Plotly's drag
zoom interaction unresponsive. Keep the supplemental relayout guarded by a non-empty visibility
change.

**Applying a plot view.** The range action reads only settled, pointer-armed
relayouts from the active plot. Plotly log ranges are exponents, while Style
stores data values. Matched stacked X axes share one setting. Only X, Y and Y2
have persistent range controls. For saved plots, inspect
`presentation.plot_styles[tab]` before the legacy `plot_style` fallback.
A combined apply-and-save must use the callback from the render containing the
committed limits. Sample swatches use stable series identities and the same
style rules as Series appearance. Preloaded plots must never publish swatches
to the active sample list.

Time/Capacity zoom memory (Spec 123) saves a relayout as a user zoom only while
`zoomArmLatch.ts` is armed by a pointer press on the plot (a drag, a double-click or a modebar
click; since Spec 133 the app's own pan and wheel gestures arm it too, through the navigation
`armUserZoom` hook). The latch disarms 1.5 s after pointer-up or pointer-cancel, so a
click that produced no relayout cannot turn a later programmatic range into a remembered zoom.
Sample membership is `selection.entries` only (`timeCapacityZoomScope.ts`) and is part of both
`zoomSignature` and `uirevision`: adding or removing a sample resets the zoom. The eye stores a
hidden Cell in `selection.exclusions` (and groups/series in their own hidden lists), so those must
stay out of the signature. Hiding keeps a mouse zoom and refits only Auto axes that hold no zoom.
Decide "held" from the zoom state (`useZoomMemory().held()`, the stacked viewport, the refinement
viewport, pan state), never from `layout.<axis>.range`: Plotly writes its computed `range` into the
layout object it is given while leaving `autorange: true`, so after the first draw every Auto axis
looks fixed, and a memoized layout can still carry a zoom that autoscale has released. Manual axes
are already absent from the fit. Stacked x axes are matched and the fit names `xaxis2`, so a held
x covers both. Only `yaxis` holds a stacked y zoom: a zoom drawn in the stacked current panel keeps
x on a hide, but `yaxis2`/`yaxis3` refit, as they already do on any layout rebuild. The stacked
viewport is scoped by `zoomSignature` plus the stacked flag. When checking this in a hidden in-app browser pane, note that `requestAnimationFrame`
never fires there: a relayout issued after a scattergl restyle stays pending until the next input,
so the drawn range lags one action behind. Check the relayout the wrapper issues instead.
Do not put visible-fit ranges into the declarative layout or make `uirevision` depend on hidden
state: either sends a `Plotly.react` on every hide/show, which reuses the resident trace objects
that `Plotly.restyle` already mutated, and a re-shown trace then keeps opacity 0. The wrapper
instead compares with the resident opacity and refits after every new declarative figure (Plotly
autorange counts opacity-0 traces again). It must not refit after other updates: react-plotly
reports the user's own zoom as an update too, and refitting then snaps the zoom back. Only the
echo of its own fit (an event whose every key carries the value the fit set) is withheld from
`onRelayout`; a user gesture during the fit still passes.

Image exports of Time/Capacity do not reuse the on-screen traces. They post the render spec to
`POST /analyses/{id}/time-capacity/figure` with the drawn x range and a per-Cell budget of
`min(250 000, max(20 000, 10 × export pixel width))`, reduced so all Cells together stay within
1 000 000 points (`timeCapacityExportPointBudget` in `plotExport.ts`). That route bypasses the
optimised worker path, keeps every row inside the range (plus one neighbour each side) up to the
budget, min/max-envelopes above it, and reports a re-entry into the range as a display break. On failure the export falls back to the screen data and says so.
Data exports accept `row_stride` (1 to 1000), which keeps every Nth row and always each Cell's
first and last exported row.

Every image export, single or batch, draws through `renderPlotImage` in `plotExport.ts` (Spec 125
D9). Plotly's `toImage` does **not** throw when the canvas is too large: above Chromium's limits
(32 767 px a side, 268 435 456 px in area) it resolves with an empty data URL, which used to be
saved as a broken file. `rasterSizeProblem` (`imageSizeLimits.ts`) refuses such sizes before drawing
and names the largest width at that shape; `isEmptyImageDataUrl` guards the result. WebGL traces
are drawn into a PNG at `plotGlPixelRatio` × layout size (default 2) and then scaled to the output,
which made large exports soft; `renderPlotImage` passes `config.plotGlPixelRatio` equal to the
export scale, clamped to 2–4 and to the GPU's `MAX_RENDERBUFFER_SIZE`/`MAX_VIEWPORT_DIMS`.

Batch image export of saved plots (`artifacts/savedPlotExportSource.ts`) rebuilds each plot's export
figure with the same family builders and arguments as the card's own export, as saved (no
on-screen zoom), and uses the tab's on-screen plot size as the layout reference. With equal settings
a batch PNG is byte-identical to the card's own PNG (checked for Cycles and Time/Capacity). The
node test runner cannot import `.tsx`, so this parity is verified in the browser, not in a unit test.
Inactive family panels stay mounted with `visibility: hidden` and keep their size, so a DOM size
probe must be scoped to `[data-retained-family="<tab>"]`.

The wrapper must suppress the `onUpdate` events generated by its own visibility restyle **and**
the accompanying axis relayout until both operations finish. `react-plotly.js` forwards both
events through `onUpdate`; invalidating the figure/visibility generation on the internal relayout
queues the same hidden-trace restyle and axis fit forever. A saved plot with hidden samples can
therefore freeze on mount, even before another eye click. A genuine replacement figure may still
complete during that interval, but its data/layout references must match the queued declarative
figure; an old restyle event cannot acknowledge that replacement. The behavioral regression is
`frontend/tests/plotVisibilityLifecycle.test.ts`, which executes the production wrapper against
Plotly's event-before-promise-resolution contract.

Specific-cycle selections are another evidenced display discontinuity. In consecutive time,
selecting distant cycles preserves their real elapsed-time gap, but the renderer inserts aligned
null separators between separate selected runs. Determine these runs from the explicit selection,
not jumps in sampled cycle labels: decimation can omit an entire cycle without a data gap.
Continuous time ignores the stored specific-cycle selection and stays continuous. The live,
image and export-column trace builders share this rule; full-resolution scientific arrays are
unchanged.

Spec 050.1 also makes `analysis_cache._scientific_spec(spec, kind)` an explicit dependency
projection. Cycles owns its generic calculation/filter/aggregation settings, Time/Capacity owns
its dedicated settings plus the generic cycle-range fallback and protocol filtering, Steps owns
its series and shared protocol targets, DCIR owns its private segments and series, and
Chargeability/Rate capability own their respective recognition settings. Shared selection and
the documented protocol-filter/segment inputs remain in the families that actually consume them;
presentation-only fields and unrelated computation blocks do not. `ANALYSIS_CACHE_VERSION` is
bumped for this identity-generation change; `CALC_VERSION` and response schema versions remain
unchanged. Unknown result kinds fail closed instead of falling back to a broad whole-spec hash.

## Plot navigation, editing and sample folders (Spec 133)

- **Box zoom** (Spec 137). Claim a mouse press on the numerical plot area before Plotly
  handles mousedown. Draw an HTML preview only, then send one settled relayout. Calling
  the live frame hook here starts a pan-margin request before the normal box refinement.
  On cancellation disarm the pointer latch without clearing remembered ranges. Stacked
  Time/Capacity restores matched X and the drawn Y ranges explicitly across refinement.
  Only an explicit change of axis role moves Y2 into `presentation.time_secondary_axes`.
  This keeps dormant settings with that plot, outside presets. Existing saved Y2 values
  have no reliable provenance and must be respected on load.
- **Live pan and wheel zoom** (`plotting/plotNavigationRuntime.ts`) set a target view on every
  pointer move or wheel step and run at most one Plotly relayout per animation frame; a target
  overtaken before it is drawn is dropped. The minified Plotly bundle does not export
  `_guiRelayout`, so `plotlyGuiRelayout` sets `_fullLayout._guiEditing` around a plain relayout,
  as Plotly's wrapper does: without it a later redraw of the same figure snaps the view back.
  The card hears a single completed relayout when the gesture ends (220 ms after the last wheel
  step), so zoom memory, Time/Capacity refinement and Cycles' viewport tracking see one user
  zoom. React's root capture listener runs before a native capture listener on the plot's
  parent, which is why the runtime listens on the graph's parent element.
- **CSS zoom.** `.cellxplorer-scaled-surface` scales the app with CSS `zoom` (1.1 at 1440 px).
  Plotly's axis offsets are in the element's own pixels while `getBoundingClientRect` and
  pointer positions are on screen; divide by `cssZoomScale(rect.width, offsetWidth)` or a pan
  moves the data about 10% further than the pointer.
- **Interactive time density** (Spec 135.2). `displayQuality.ts` selects a reference width
  and per-Cell ceiling for the query. Use both in the key and request. Saved plots retain
  their authored settings. Count expanded resident Cells when dividing the shared budget,
  including on refinement. Hiding a series must not trigger a recompute. A viewport image
  may have fewer series than its overview. Plan from the visible plot and carry over
  off-screen legend rows only when all their x values lie strictly beyond the same edge.
- **Continuous Time/Capacity margin** (`timeCapacityPanMargin.ts`). An initial box zoom
  requests a tenth of a view on either side, live pan and wheel refills one view per side. The refine route's `detail_width` (≤ 3 ×
  `viewport_width`) only widens the point budget; `viewport_width` stays the overview's own
  width because it is the overview identity a refinement belongs to (widening it made every
  response look stale). A refill during a gesture is one complete request, held until the
  gesture ends: drawing a few hundred thousand new points mid-gesture cost one 160–180 ms task.
  Outside the loaded detail the plot shows the overview, never a blank. Display only.
- **Double-click to edit** (`plotEditRuntime.ts`). Plotly clears `gd._hoverdata` when a press
  starts, so the second press of a double-click on a point finds no hovered series; the first
  press's target is reused within 4 px and 300 ms. Series hit radius is the layout's
  `hoverdistance` (default 20 px). Cycles delays a plain click's point selection by the 300 ms
  double-click window and cancels it on the second press.
- **Sample folders** live in `spec.sample_folders`, outside `selection`. Frontend compute and
  preview signatures pick named spec fields and the backend's `_scientific_spec` projects
  named fields per result kind, so folders and their order never recompute or invalidate a cache
  (`tests/test_sample_folders.py` checks every scientific result kind). Library deletion strips
  only `sample_folders` keys (`analysis_usage.strip_samples_from_sample_folders`).
- **Long sample panels** draw only rows within 900 px of the screen (`SampleDragRow`); each row is
  passed as a render function so an off-screen row builds nothing. Mounting 500 full rows cost
  2 s in production on clearing a search. Never swap a wrapper element type when a mode toggles
  (the drag context once became a fragment when dragging turned off): React remounts the whole
  list. Measure with `frontend/scripts/benchmark_sample_panel_run.mjs`; the Vite dev build is
  3–5× slower than production for this kind of work, so compare like with like.

## Analysis workspace tabs

- The process-level mounted-analysis registry can outlive the `/analyses/*` route, but its React
  editor instances cannot. `AnalysisWorkspaceContent` must therefore initialize from only the
  currently visible analysis (or none on the database home), then remount restored hidden tabs in
  idle slices. Initializing directly from the global registry makes navigation back to the Analysis
  Database synchronously reconstruct every remembered editor before the home table can paint.

`frontend/src/features/analyses/workspace/AnalysisWorkspaceTabs.tsx` persists open analysis IDs,
labels, order, routes, and a bounded newest-first closed-tab history in local storage. Reordering
changes that persisted order. `frontend/src/features/analyses/workspace/analysisWorkspace.ts` keeps
editor drafts and the set of analyses visited during the current process in memory. React Query
remains the owner of fetched server data and computed-result caching.

The performance setting has two policies. `keep-mounted` is the default: analyses actually visited
in this session remain mounted but visually hidden without collapsing their layout, preserving
their Plotly/WebGL dimensions and state for fast switching. After a reload, the active editor paints
first and the analyses represented by restored open tabs are remounted one at a time during browser
idle periods. This repopulates their React and Plotly state without creating a simultaneous startup
spike. `unmount` keeps only the active editor mounted to reduce RAM and graphics-memory use. Never
persist editor drafts or mounted DOM state across app restarts.

Switching through the workspace tab strip is a context switch and preserves the in-memory draft.
Reveal the selected mounted view before synchronizing the React Router URL or refreshing stale
queries; doing route work in the click's first paint produces a perceptible 200-300 ms dead period
on large editors. Tab reordering uses explicit pointer tracking across the whole tab surface (apart
from the close button) rather than native HTML drag-and-drop, which is unreliable in Windows
WebView.

The tab families inside one analysis deliberately use a lightweight controlled header separate
from the expensive panel container. The header acknowledges selection in its own render, then
commits the panel switch after that paint. Do not recombine their state into one Mantine `Tabs`
root: building the next Plotly/settings panel otherwise delays the selected-tab underline.
`RetainedAnalysisPanel` retains the last saved view visited in each of the six plot families,
plus Recap and Settings, under the `keep-mounted` policy. Hidden panels freeze their committed
children and spec, preserve their layout dimensions, disable scientific queries and transient
inspector listeners, and become inert. A draft or deleted saved view is not retained. Do not pass
the active family's changing spec into every hidden graph. Semantic view signatures and stable
Plotly config objects avoid redraws when restoring an equivalent saved spec.

Automatic preparation is separate from retention: after two seconds idle, the visible editor
admits one saved view at a time against a 100 MiB estimated memory budget per analysis for
unopened family views. Reserve 40 MiB before admission, then charge 8 MiB of view overhead plus
16 times the response JSON byte size (at most 2 MiB). This conservatively allows more small views
without treating response bytes as browser/GPU RAM. Visiting a view removes its speculative charge;
hiding a workspace preserves the charge because its graphs remain mounted. It yields to foreground
queries and requires the backend's `analysis_cache_only` health capability. All six scientific routes
support cache-only requests; misses and stored result bodies over 2 MiB return 409 before scientific
computation. This byte threshold bounds response size, not total browser or graphics memory.
Opening a deferred view uses its ordinary query path. The existing `unmount` policy disables
retention and speculative preparation. Saved-thumbnail warmup remains a separate system.
Steps, DCIR, Chargeability, Rate Capability, and Time/Capacity own dedicated scientific queries.
The generic cycle query must stay disabled while any of those tabs is active; otherwise a
saved-plot change starts an unrelated cycle computation beside the visible request. Their query
observers should retain previous data during a key change, and a delayed loading indicator should
appear only when no plot is available.
Time/Capacity sends its activity token immediately, but keeps token bookkeeping outside React state
until the delayed no-result progress surface is eligible. Job-status observation is unnecessary
while a usable plot remains visible; short navigation requests must not create polling-driven
renders. Cached Time/Capacity availability badges reuse the current request's resolved owner
context rather than repeating the selection and source queries.
Source availability (Spec 131 B): cached views rebuild `source_offline`/`source_changed` badges
from `SourceFile.location_status` only, never by statting files. Revision-bound interactive
reads follow the same rule. The stored status is corrected by explicit recomputation (its stat sets a missing file `offline` and puts a found `offline` file back
`online` only when its size and mtime equal the stored stat of the registered content) and by
source checks. Family workers hold path-less `WorkerSource` copies (`path=""`), so a worker never
checks sources (`compute(None, ...)` skips `source_status_badges`); for a promoted Cycles miss the
owner runs `analysis_engine.apply_source_status` after the merge with the same rule. A missing
cache whose source was not read because it is online only or can't be found gets that cause's
notice only, never `cache_missing` ("Recompute prepares it"); online-only also replaces the
chain notice (`left_out_only_online`, `missing_cache_notices`). Invariant (`services/source_location.py`): on a source not marked `changed`, a
non-null `observed_size`/`observed_mtime_ns` is a stat of the registered content; leaving
`changed` for `offline`/`changing` clears it (use `set_location_status`), so a changed file that
goes missing and returns is found changed again by the next hashing check instead of being put
back online from a stat. The schema has no registered mtime; without a stored stat the source
stays `offline` until a check hashes it. Source checks skip
complete Cells except their sources marked `offline` or `changing`, which are rechecked alone and
flagged `recheck_only` so an update-after-check job never adopts a complete Cell's source. A
scheduled check rechecks each such source at most once per 24 hours (`last_source_check_at`) and
at most `SCHEDULED_COMPLETE_RECHECK_LIMIT` per round, least recently checked first, so a
decommissioned share does not make every round wait on SMB timeouts; manual checks recheck all. A
recheck that ends online only or in error keeps its status but is stamped too, so such sources rotate
behind the others instead of taking every slot. The header
groups these badges and `cache_missing`/`cell_archived` into one notice per kind counting Cells
(`policies/sourceAvailabilityNotice.ts`); `source_offline` badges carry `path` for its popover,
and the MCP badge view (`mcp_cycles.plain_badges`) never forwards it.
The Time/Capacity settings sidebar is memoized by its normalized settings, callback identities,
and voltage-channel availability. Cycle start/end and explicit cycle selection belong to the
separate navigation component and do not invalidate that sidebar. Its change handlers must keep
reading the latest spec through the functional update callback; capturing a memoized spec would
restore stale cycle bounds after navigation. Keep the axis-reset callback stable at its caller.
Analysis editor persistence is explicit rather than timer-driven: plot Update, Save-as-new,
rename, and delete actions issue the save request deliberately, while local edits remain visibly
unsaved until the user saves or uses the existing leave flow. A successful explicit save writes its
returned `AnalysisFull` directly to `['analysis', analysisId]` and invalidates `['analyses']` for
compact index metadata. Source/cell/scientific mutations continue to use the broad scoped
invalidation helper. Saved-plot create/update/delete paths therefore own their explicit artifact,
thumbnail, prepared-marker, and preview lifecycle without depending on autosave side effects.
Portable-report per-plot compatibility preparation belongs to the open export flow. Resolving
each saved plot normalizes its scientific spec, so doing this while the dialog is closed adds
work to every editor change, including cycle navigation. Keep the toolbar's selection-level
compatibility checks live, calculate the initially supported selection when opening the dialog,
and resolve per-plot policies while it is open; do not reuse stale policy results across edits.
Within a newly mounted analysis family, the live plot has request priority. Saved rows may look up
and display already-cached thumbnails immediately, but missing saved-plot computations are admitted
sequentially during idle time only after the live plot is ready. Do not prefetch every thumbnail
ahead of the live compute: on a cold cache that makes the visible plot wait behind work the user did
not ask to see yet.
Closing a tab or leaving the analysis workspace uses the normal unsaved-change flow. Open tab
identities survive reload/restart, but unsaved editor drafts intentionally do not. Tests for the
storage parser live in `frontend/tests/analysisWorkspace.test.ts`.

Source changes must not make every hidden mounted editor recompute at once. Invalidate all
analysis-related React Query entries without refetching, refresh the visible analysis immediately,
and refetch a stale hidden analysis when its tab is activated. The backend remains responsible for
invalidating affected artifacts and queuing saved-plot warmup.

## Cache tiers, budgets, and background preparation

The cache has two independently budgeted tiers:

- **Scientific cache**: parsed raw and per-cycle Parquet data under the versioned cache root.
  It is keyed by source checksum and can be rebuilt only while the corresponding source file is
  available. Reads update the cache file timestamps; scientific budget cleanup therefore uses
  access-aware LRU rather than creation time.
- **Analysis cache**: computed analysis results and full plot artifacts. These are always
  regenerable from the database plus scientific cache/source data. Saved-plot thumbnails and their
  indexes are deliberately excluded from normal LRU pruning because they are small and provide the
  immediate library/editor experience.

The persisted policy and inventory API live in
`backend/app/services/cache_maintenance.py` and
`backend/app/routers/cache_management.py`. Defaults are 10 GB for scientific data and 1 GB for
analysis data; both can be changed or made unlimited in Settings. Automatic cleanup must never
remove the SQLite database, imported/source files, or a scientific cache whose source is offline.
The UI may allow an explicit, separately confirmed cleanup of an offline scientific item.

Spec 050.2 keeps the parser-versioned `raw__p<parser>.parquet` file as the one canonical raw
dataset and gives newly written/prepared files a separate physical access sidecar:
`raw_index__p<parser>__l<layout>.json`. `cache.RAW_CACHE_LAYOUT_VERSION` describes only that
row-group/index format; it is independent of `CANONICAL_RAW_VERSION`, parser identity,
`CALC_VERSION`, and analysis-result generations. The sidecar records exact observed source-local
cycle labels, row-group membership (including cycles spanning multiple groups), raw schema/shape
metadata, finite full-source availability for each canonical voltage quantity, and bounded timestamp
start/end facts. For ordinary consecutive Time refinement, the sidecar also stores per-cycle raw
start times and cumulative reset offsets so an indexed later-cycle read can retain the canonical
Time origin without loading preceding rows. It never stores source paths. `cache.load_raw_cycles()` returns exact requested
cycle rows after filtering the selected groups and exposes deterministic group/row/column
diagnostics; a missing or invalid sidecar is a layout fallback, not a scientifically missing raw
cache. Existing `load_raw()` and `load_raw_columns()` remain the compatibility readers.

The deliberate raw writer uses 4,096-row Parquet groups. This was selected under the pinned
`pyarrow 24.0.0` runtime from the approved `cycles_time_steps.ndax` regression source (71,190
rows, 193 observed cycles): the legacy writer produced one group; 4,096/8,192/16,384-row
prototypes produced 18/9/5 groups. The 4,096 layout physically selected 4,096 rows for one
cycle, 12,288 for the first 20 cycles, 57,344 for a 150-cycle range, and 71,190 for all cycles,
with about 0.3% file-size growth. Write timings varied across profiling runs, so the target was
chosen for the bounded structural read reduction rather than a single wall-clock result. It is
not a scientific constant or a cache-key input. `scripts/profile_raw_cache_layout.py` repeats the
baseline/candidate comparison.

Legacy raw caches are converted from Parquet bytes alone by the existing background scientific
preparation path. Conversion stages and parity-checks a temporary candidate, removes any old
sidecar before atomically replacing raw bytes, and publishes the validated sidecar last; a failure
leaves the old raw file readable and falls back to full reads. The existing per-hash cleanup
protection covers conversion, and sidecars/temporary artifacts stay inside the checksum directory
so scientific inventory, budget, LRU touches, and deletion remain authoritative. Offline sources
may be converted without their original path, while layout-only failures do not change
`SourceFile` lifecycle, parser, cycle, or capacity-summary fields. Normal startup only selects
compact raw-layout candidates for the already existing bounded background preparation worker; it
does not rewrite Parquet on a list/request path.

**Incremental build of a grown Neware source (Spec 132.4).** The scientific cache is keyed by
content hash, so a grown file gets a new, empty directory while the previous hash's cache of the
same file is still on disk (the update still holds the old `SourceFile.hash` while it builds).
`incremental_build.py` finds that cache through a pointer per source path,
`cache/incremental/<sha256 of the normalized path>.json` (no path in clear; skipped by
`cache_maintenance._scientific_directories`), and recomputes only rows from the *joint*, the first
row of the previous cache's last cycle. That is exact because Neware's software cycle and step
numbers are counters that a run started at a cycle's first row reproduces minus a constant,
`calc.per_cycle` is cycle-local, and the Time/Capacity carry restarts at every (cycle, phase)
change. Raw Parquet, its index and the derived Parquet are still written whole (Parquet cannot be
appended). Level A parses everything and proves rows before the joint equal by value (any Neware
layout); level B reads a one-member `data.ndc` v5 directly, proves the old records unchanged by a
SHA-256 of their plain 87-byte images, and decodes only pages from the joint on. Hash the plain
bytes: copying `fast_neware._REC_DTYPE`'s structured view keeps only its named fields and leaves
the gaps undefined, so a digest of it is not stable. B's digest is recorded only after an
incremental build, so a file that never grows pays only the pointer write. Every mismatch (no
pointer, other parser identity or cache versions, missing or unreadable previous cache, a single
previous cycle, changed earlier rows, non-Neware, `force`) is a full build; outcomes are counted in
`incremental_build.statistics()`. A digest recorded after an A build needs a second read of the
file; it is kept only when that read saw the parsed record count and indexes and a direct source
still has the build's size and modification time, or a file rewritten in that moment would let
the next growth join old rows to new bytes. `cache.protect_hash_from_cleanup` counts protectors per
hash, because the incremental read protects a hash other threads may also protect. Cache
maintenance prunes pointers whose cache folder is gone (`incremental_build.prune_pointers`).
`tests/test_incremental_cache.py` proves byte equality on every
golden source at many growth points; `scripts/profile_incremental_build.py` measures it. The
remaining build cost is mostly per-row Python loops (`time_capacity_derived.phase_capacity`,
`encode_phases`, the layout index's `_consecutive_time_metadata` and step sets) plus the whole
Parquet writes.

Spec 050.3 consumes that sidecar through `time_capacity_path.py`. Time/Capacity first builds the
dense global continuation map from each ordered source's observed-cycle list, then resolves the
requested global cycles before reading raw records. The indexed path calls `cache.load_raw_cycles`
only for contributing sources, projects the canonical fields used by the existing scientific
helpers, removes row-group spillover before transforms, and obtains full-source voltage
availability and descriptor timestamp bounds from index facts. It retains `stitch_raw()` as a
whole-Cell fallback for valid legacy/unusable layouts; a missing raw cache remains fail-closed and
never becomes a legacy fallback. The optional `compute_time_capacity(...,
access_diagnostics=...)` hook is test/profiler-only and is not part of the response payload. The
request path probes the raw-layout consistency boundary without waiting for background conversion;
when that boundary is busy, it uses the canonical legacy reader, and indexed row reads use the
same non-waiting boundary so a conversion that starts after planning falls back safely as well.
Range endpoints are clamped to the known dense global-cycle bounds before a request tuple is
materialized, so stale extreme saved endpoints cannot create work proportional to their numeric
distance from the Cell's actual cycles.

Spec 050.4 adds a local-only observation boundary around the live Time/Capacity card. Profiling is
disabled by default and is enabled for a session through
`window.cellxplorerPerformance.timeCapacity.enable()`; the helper retains at most 100 completed
records and exposes `reset()`, `records()`, and `exportJson()`. A record is closed only after the
current non-placeholder result has produced trace/layout props and the `react-plotly.js`
`onInitialized`/`onUpdate` callback completes. React Query data-signature changes supersede the
previous identity, so late HTTP or Plotly callbacks cannot close a newer record. The backend
accepts the profiling flag without adding it to the scientific cache key and returns a namespaced
`profiling` block only for that request; ordinary responses and persisted result bodies remain
unchanged. The block aggregates the existing 050.3 stage, row-group, selected-row, and returned-
point diagnostics without source paths, hashes, raw rows, or full specs. This boundary separates
backend compute/serialization and HTTP time from browser preparation and Plotly completion; it is
an instrumentation contract, not evidence that another optimization child is needed. The exported
record keeps `selection_count` as selection-entry count, `resolved_cell_count` as the unique
resolved Cell/unit count, and `trace_count` as the separate Plotly trace count. A result served from
the current React Query memory cache is marked `response_source: "react_query_memory"`, has zero
HTTP time, and does not inherit backend cache/access/timing facts from the older response; only a
real server response is marked `response_source: "http"`.
The profiling response path serializes a miss's scientific body once, appends the small profiling
object, and patches self-referential timing/byte numbers in the final bytes; a persisted hit uses
the existing body-splice path. Profiling therefore does not repeatedly encode a large result and
misclassify that extra work as HTTP or frontend time.

Spec 050.6 adds an optional, regenerable Time/Capacity derived sidecar owned by
`backend/app/services/cache.py` and the dependency-free
`backend/app/services/time_capacity_derived.py`. Each source-local row stores only
`record_index`, `cycle`, a stable `phase_code` (`0` rest, `1` charge, `2` discharge), and the exact
`phase_capacity_mah` vector. Its versioned index binds the payload to the source parser identity,
current `CALC_VERSION`, `CANONICAL_RAW_VERSION`, `RAW_CACHE_LAYOUT_VERSION`, raw shape fingerprint,
row/group counts, and physical schema/fingerprint; raw replacement invalidates every matching
prepared generation before publishing new raw bytes. Preparation uses the already validated raw
Parquet (or the in-memory frame at a normal cache build), is protected by the existing checksum
cleanup boundary, and is also reachable through the existing scientific-preparation worker for
offline current raw caches. A deliberately cleaned raw cache is not recreated only for this
optimization.

The indexed Time/Capacity path selects the same source-local cycle groups for raw and, when the
request consumes prepared values, derived reads. It accepts prepared values only after all
contributing sources pass metadata and row identity/order validation; a missing, stale, corrupt,
busy, or partially available sidecar returns immediately to the exact request-side phase/capacity
helpers for the whole Cell/unit. Prepared reads use a non-waiting raw-layout boundary, touch both
payload and index on success, and add no ordinary response fields. `TimeCapacityTransformNeeds`
is the dependency contract: compact Time-axis Voltage/Current skips phase-capacity, specific, and
areal arrays and intentionally does not open the phase-only sidecar; it computes phase from the
already-selected raw rows and reports `derived_access: not_needed`. Compact capacity and derivative
requests read only the exact prepared vectors they consume; full/non-compact responses retain all
existing arrays. The shared phase/capacity owner is important: cache preparation and fallback cannot
drift scientifically. A build owner can publish the sidecar from its in-memory raw frame while
another read mode for the same checksum is active. External readers wait until all active builds
for that checksum finish publishing raw, cycle, index and requested derived data. Focused parity and golden tests are the evidence
boundary; profiler output must keep raw/prepared group counts and phase/capacity source facts
separate from wall-clock claims.

Spec 050.7 keeps derivative science in `analysis_engine._derivative_curve()` unchanged while
removing two repeat costs: explicit-CV status is classified once for the selected frame through
`calc.status_matches()`, and contiguous `(cycle, segment, phase)` boundaries are computed once
before the exact per-run numerical kernels. The bounded derivative profile therefore reports a
separate `status_classification` stage alongside scan, prepare, rolling, gradient, ratio, and
postprocess. Any later derivative optimization must preserve the status mask's row-local behavior,
the exact run counters, committed golden digests, and the existing frontend trace-count evidence;
the derivative arrays are not a persisted cache or a new scientific version boundary.

Spec 050.11 composition evidence keeps the production path unchanged and selects **C — sequential
Rust kernel** as the only later architecture candidate. On the verified fixture plus real saved
Performance-analysis batch, a resident one-worker Rust boundary reduced broad 1/6/10-Cell dQ/dV
complete-backend time versus the current Python derivative path by 55.61%. Moving that same
composition to four Rayon workers added only 0.46% at the complete boundary, while a two-thread
indexed-read pool added 0.56% and the combined read/Rayon candidate improved over Rayon-only by
1.74%; pre-native transformation, native-buffer materialization and remaining Python assembly
dominated. Serialization was measured separately and excluded from every backend-wall comparison.
Normal Time/Capacity remained faster on the current Python/NumPy path by 3.49%, and small controls
did not justify unconditional dispatch. The corrected composition path performs one scientific
pre-native preparation pass, one native-buffer materialization pass and one coarse Rust request
per candidate while preserving exact output/order parity. Any 050.12+ implementation must
therefore gate a resident sequential native derivative path narrowly, retain the Python fallback
and exact output/order parity, and must not infer a production benefit for read threads, whole-Cell
Python threads, multi-worker Rayon, persistent Python processes, cache layout, or frontend/Plotly
behavior from the benchmark. The reproducible composition harness is
[`scripts/profile_time_capacity_composition.py`](../../scripts/profile_time_capacity_composition.py)
and its decision record is [`050.11-execution-strategy-composition-and-decision.md`](../specs/050.11-execution-strategy-composition-and-decision.md).

The repeatable `scripts/profile_time_capacity_path.py` matrix on the approved 71,190-row golden
source recorded the following medians under the pinned local runtime (wall time is descriptive,
not a universal threshold):

| request | path | groups | raw rows materialized | selected rows into transforms | returned points | peak traced memory |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| 1 cycle | legacy | full read | 71,190 | 2,590 | 2,590 | 8.05 MB |
| 1 cycle | indexed | 1/18 | 4,096 | 2,590 | 2,590 | 2.06 MB |
| 20 cycles | legacy | full read | 71,190 | 10,611 | 10,611 | 8.79 MB |
| 20 cycles | indexed | 3/18 | 12,288 | 10,611 | 10,611 | 8.80 MB |
| 150 cycles | legacy | full read | 71,190 | 56,044 | 56,044 | 45.84 MB |
| 150 cycles | indexed | 14/18 | 57,344 | 56,044 | 56,044 | 45.85 MB |
| all cycles | legacy | full read | 71,190 | 71,190 | 71,190 | 61.96 MB |
| all cycles | indexed | 18/18 | 71,190 | 71,190 | 71,190 | 61.97 MB |

Indexed and legacy payload sizes and scientific projections were equal for the matrix. The
one-cycle request also bypassed `load_raw()` entirely and reduced the measured backend median from
0.145 s to 0.115 s; broader requests are dominated by the unchanged scientific transforms and
JSON serialization, so their physical row/group reduction is the durable performance boundary.
The reserved 050.4 child is not justified by this backend evidence: no overview cache, RAM LRU,
prefetch, or frontend rendering optimization belongs in 050.3, and the profiler records that a
browser/Plotly manual profile was not run.

A Stable-to-Beta database snapshot deliberately excludes `cache/`. Staging writes the durable
`beta.scientific_preparation` setting into the copied database. After activation, the normal
background backfill uses that marker to prepare every missing current-version scientific cache,
reports file-count progress through the background-job registry, and marks the pass complete.
Before React renders, the Tauri setup gate reads this setting directly from the copied SQLite
database, so normal library content cannot appear interactive before the preparation surface.
The surface remains locked by default for this one-time pass, but the user may explicitly continue
in the background. While the blocking setup surface is open, only this copied-library pass may use
a bounded normal-priority process pool: at most half the logical CPUs and never more than four
files at once. `POST /api/beta-bootstrap/preparation-background` is a one-way drain request. It
stops new pool submissions, lets already-running cache writes finish, then continues the remaining
queue serially on a below-normal-priority thread. Worker processes never own SQLAlchemy sessions;
the coordinator alone commits source metadata and progress. Ordinary startup repair and
Settings-triggered scientific preparation stay serial and below normal from their first item.
An interrupted `pending` or `running` marker is resumable and gates the next launch again.
Ordinary later startups repair incomplete summaries only; they do not recreate a ready cache that
the user intentionally cleaned.

Since Spec 042, the same ordinary startup backfill also brings forward any parsed source whose
stored `SourceFile.parser_version` is behind `parsing.current_parser_identity_for_extension(sf.ext)`
— unconditionally, independent of `prepare_missing` — because `cache_maintenance.py` never writes
`parser_version`, so a mismatch can only mean an application upgrade changed the expected identity
(039's bundle change and 040.3's per-source identity both did this to the whole library at once),
never a deliberate clean (which leaves `parser_version` at the still-current identity with the
cache files simply absent). `scanner._needs_identity_bring_forward` is the relational, no-file-I/O
predicate; a source already excluded by `location_status != "online"` (proven unreachable/changed by
this backfill's own failed attempt, by `analysis_engine`, or by scan/monitor activity) is left alone
rather than retried every startup. A source pulled in only for this reason keeps its "ready"
`capacity_summary_status` rather than being flipped to "pending": its already-computed totals stay
truthful while only its preview cache rebuilds, and flipping it risked landing on "error" (blanking
a cell's totals) for a permanently unreachable source purely because the rebuild attempt failed.
This only brings a source's own registration forward to a fresh current-identity build; it is
unrelated to — and must never be confused with — the `analysis_engine` reparse gate below, which
protects a saved analysis pinned to an older identity. Both caches coexist under different
identity-keyed filenames (`cache.raw_path`/`cache.cycles_path` never touch another identity's file),
so a preparation pass rebuilding a source's current-identity cache cannot disturb a pinned analysis
still rendering from its own older-identity cache.

One exception is an adapter identity that has been scientifically withdrawn. Before the ordinary
parsed-source work set is selected, startup reconciles persisted BioLogic `bm:gcpl3:r1` and
pre-R8 `bm:gcpl4:r1` rows in one bounded extension-plus-identity query. It does not open source or
cache files, and it includes offline rows. A gcpl3 row becomes current `bm:gcpl12:r1`
metadata-only state, with live cycle and capacity fields cleared. A gcpl4 row becomes current
`bm:gcpl12:r1` only when its stored data header proves a registry-resolved layout; an unrecorded,
ambiguous, or non-resolvable layout instead clears the parser identity and marks the row
metadata-only with `requires_reinspection=true`. Old caches remain non-live forensic material. The
same retired/pre-R8 capability check is part of the shared source boundary, which
prevents pinned analysis resolution or any cache-backed scientific consumer from using stale data
if it runs before that startup pass.

Settings exposes category actions with different safety boundaries:

- **Clean eligible** scientific data removes only orphaned or currently regenerable caches and
  preserves offline/changed or actively written entries.
- **Prepare missing** verifies sources and rebuilds absent current-version scientific caches.
- Deleting a Cell removes its now-unregistered online `SourceFile` rows and their scientific
  caches after the database commit. Offline or changed sources remain registered as detached
  source records so their cache remains available; the original source file is never deleted.
- Thumbnail cleanup removes both image payloads and their lookup indexes atomically from the
  user's perspective; rebuilding them clears prepared markers and reuses the saved-plot warmup.
- A full saved-plot rebuild clears numerical results, plot artifacts, thumbnails, and prepared
  markers before forcing a fresh bounded warmup scan. It does not attempt to enumerate arbitrary
  unsaved plot configurations.

`frontend/src/features/analyses/editor/artifacts/CacheWarmupCoordinator.tsx` performs opportunistic preparation after an
idle delay. It requests one saved plot at a time, renders through the same analysis preview path,
and reports progress as a normal background job. Backend compute work from this path uses reduced
Windows thread priority. Browser/GPU thumbnail work cannot receive OS process priority, so it is
kept serialized and starts only while idle; the optional desktop-only policy restricts work to a
hidden window. Returning to the app prevents another item from starting but does not abandon the
item already in flight.

Warmup is resumable rather than a durable queue: on the next scan, plots whose fingerprint still
matches a completed run are skipped, while changed analyses or missing cache artifacts are offered
again. Any change to the saved-plot fingerprint inputs must be reflected in the coordinator so
stale plots are not treated as prepared.

The queue itself is built server-side from per-plot "prepared" markers
(`analysis_cache.load_prepared_marker`): a marker records the data signature and plot
`modified_at` the plot was last prepared for, written both when an artifact is stored and when a
warmup task completes ready. A plot whose marker still matches is left out of the queue entirely,
so saving one new plot yields a one-item job instead of a pass over every saved plot, and an
all-prepared scan must not spawn an empty job. Markers are wiped by
`invalidate_cell_dependents`, by per-analysis artifact cleanup, and by the visual cache category
cleanups (but not by cleaning computed results, which does not affect plot preparedness).

Treat prepared markers as hints rather than proof that the image payloads exist. Queue discovery
must verify that the saved-row thumbnail is physically readable before skipping a plot. Since Spec
132.6 the 4:3 hover preview is not part of the prepared state: the editor, warmup and portable export
make only the SVG and row thumbnail, and the Analysis Database/Projects hover panel makes the hover
preview on first hover from `GET …/figure/latest` (newest record for the current data, with its
record name) and stores it with `POST …/preview-thumbnail`, which writes only to that record while
its data is current, and to the signature-indexed copy named by the record's `client_signature`.
A row-only thumbnail record is complete; only the hover variant still needs its row counterpart. The
hover variant and `figure/latest` answer from the **newest** record for the current data only (mtime;
an older record may hold an older style), `add_preview_thumbnail` refuses a record that is no longer
the newest and rewrites keeping the mtime, and an indexed editor lookup hit touches its record. On the frontend, do not publish a newly rendered warmup thumbnail into React Query
or report the task complete until the authorized backend artifact write succeeds. Publishing it
first creates a race where completion retires the warmup token and the following store request is
rejected, leaving a matching marker with no persisted images.

Analysis cache keys cover the scientific inputs only. Source `location_status` is deliberately
excluded: results are computed from the cached Parquet, which transient offline/changed flips do
not touch, so a drive reconnect or a still-cycling source file must not invalidate every cached
result for the cell. Availability badges are therefore refreshed at response time from the
database status fields (`analysis_engine.refresh_availability_badges`) whenever a cached result
is served. The persisted canonical-cycling capability gate also applies to saved-artifact and
thumbnail reads/writes, warmup queue discovery, active-task admission, and completion: a source
retired to metadata-only cannot expose old visual bytes or record a prepared marker, including
when retirement races a browser render that was already admitted. These cache-hit guards use the
source's scalar parser identity/status/error state and leave the large deferred header untouched.
Warmup tasks must never
recompute a plot whose thumbnail or artifact is already cached; the background compute is gated
exactly like the visible preview path.

When one analysis endpoint changes its cached response schema, bump only that entry in
`analysis_cache.RESULT_SCHEMA_VERSIONS`. The per-kind schema version is part of `result_key`, so
legacy payloads cannot be mistaken for the new result shape without invalidating unrelated cycle
or time/capacity caches. Reserve `ANALYSIS_CACHE_VERSION` for changes that genuinely affect every
analysis result family.

When a source file adopts new bytes, its scientific and numerical analysis keys change naturally
because they include the source checksum. In addition, `cache_maintenance.invalidate_cell_dependents`
must remove visual artifacts and direct thumbnail indexes for every analysis that references the
cell either directly or through a replicate group. It then queues only those saved plots for idle
warmup. Do not invalidate every analysis globally. The same invalidation runs (with
`reason="cell_edit"`) when cell properties that enter the cache key change: name, archived flag,
and the mass/capacity/area overrides. Notes and display-only preset fields must not trigger it.
Editing such a cell property without invalidating would leave saved-plot thumbnails permanently
stale, because the thumbnail index is keyed by the client signature alone.

Two hot paths are intentionally incremental rather than re-scanned per call: the warmup
coordinator's `start()` short-circuits on a cheap analyses probe (count + latest `modified_at`)
before re-fingerprinting every plot, and its job fingerprint uses per-plot `modified_at` so an
analysis autosave that does not touch saved plots cannot spawn a new warmup job. Direct data
changes bypass the probe via `enqueue_analyses`. The analysis-cache budget keeps a running size
total adjusted on every store/unlink; the full directory walk happens only when the total says
the budget overflowed, and the periodic maintenance loop resets the total to self-heal drift. After the replacement source has parsed and its
new Parquet cache is durable, remove the previous source-checksum directory once no
`SourceFile` or pending analysis batch references it. Preserve that old directory when replacement parsing fails so
recovery remains possible. Old checksum-keyed multi-cell analysis results remain harmless and are
removed by normal LRU cleanup.

Every source-triggered warmup task carries the analysis modification timestamp and exact scientific
data signature that existed when it was queued. Validate both before rendering and again before
storing a generated artifact. Multiple source changes may leave older generations in the queue;
skip those generations and retain the newest one. If the user opens and successfully prepares a
queued plot first, retire its matching idle work. Deleted analyses/plots are skipped rather than
treated as failures. These rules prevent a slow background render from writing old data under a
new cache identity.

Idle warmup uses a finish-current-then-pause policy. User activity requests a pause, but an active
plot render is allowed to complete atomically. The background job then changes to `paused`, which
removes it from the header progress indicator while retaining its queue and progress. After the
configured idle interval the frontend resumes the same job. Do not cancel an in-flight render or
mark a paused queue as completed.

## Background worker processes outlive a killed backend

Every pool worker created through `process_priority.process_pool_executor` (on Windows, where it
sets the initializer) or the Time/Capacity `_new_pool` runs `background_pool_initializer`, which
starts a parent-death watchdog: a daemon thread
waiting on `multiprocessing.parent_process().sentinel` that calls `os._exit(0)` when the parent is
gone. A backend killed by a crash, Task Manager or an installer replacing the app runs no shutdown
code, and its workers otherwise lived on as stray Python processes holding CPU, memory and open
files. Use the sentinel, not the parent PID: multiprocessing opens it at the very start of the
worker, so a later process reusing the PID cannot be mistaken for the parent. The foreground
scientific-preparation pool in `scanner.py` keeps normal priority and passes
`install_parent_death_watchdog` as its initializer. Every dedicated `multiprocessing.Process` entry
point calls it first: the indexed-search scanner, change scanner, header readers, folder watcher and
regex search child. `tests/test_process_priority.py` lists every `ProcessPoolExecutor(...)` call and
every `Process(target=...)` call in the backend, so a new one fails there until it is watched. It does
not see `multiprocessing` `Pool` objects or a positional target, and it trusts that the `reader` and
`self.worker` parameters keep their default entry points: keep new process code to the two checked
forms.

A worker that exits this way abandons any `.<uuid>.tmp` file it was writing: cache publishes are
temp-then-`os.replace`, so nothing is corrupted, but no sweeper removes the temp file. This is the same
outcome as any hard kill of a worker.

An `atexit` hook that shuts a pool down is not a substitute: on a kill no hook runs, and on a normal
interpreter exit `concurrent.futures` joins its pools before `atexit` handlers, so the hook found
nothing left to do (measured: 12.6 s to exit with one running and two queued four-second tasks, with
or without it). The orderly path is the FastAPI lifespan, which already shuts the Time/Capacity pool
down with `cancel_futures=True`.

## Serving a cached analysis result

The registered revision and the location of its original file are independent.
An offline original with sufficient cached data remains usable. Build the offline
callout from stored availability on the first result as well as a cache hit.
An editor request binds to a revision and can explicitly request a view of
available samples. If a worker reports missing required inputs, recompute on
whole remaining entries inside the original revision guard. Drop a replicate
group as a unit if any required member is unavailable. The omitted-entry notice
and lack of a publication signature prevent reusing this view as a complete
result. Configuration saves are independent. Never opt background preparation,
provenance writes, portable reports or exports into this display path.

Idle saved-plot preparation remembers failed plot identities for the session.
A changed plot or source signature, explicit rebuild or targeted invalidation
can retry. Polling alone must never keep adding jobs for an unavailable plot.

The active Time/Capacity card admits one idle per-Cell preparation batch through
`useTimeCapacityProgressiveWarmup.ts` and `timeCapacityWarmupPolicy.ts` (Spec 058, superseding
the Spec 057 overlapping-window sweep). The `/time-capacity/prepare` endpoint builds exact sorted
cycle/time/voltage/current/source-cycle arrays through `time_capacity_reusable.py`. It does not
persist a recipe, provenance, or speculative window results. Only single-source, unfiltered,
compact standard consecutive selected-range Time plots using cell voltage are eligible; all
other configurations retain ordinary reads. Foreground workers only consume existing artifacts.
They select the requested rows, rebase the selected-range origin, and apply the unchanged
production downsampler. Labels, source metadata, visibility and provenance remain request-owned.

Artifacts include source/parser/layout/calculation identity and participate in the existing disk
budget as `.npz.gz` files under analysis results. Each artifact and each process's immutable LRU
is capped at 32 MiB, with at most eight retained entries. Admission checks full row count before
materialization; loads bound compressed/uncompressed payload sizes and never unpickle. Missing,
changed, corrupt, removed, unsupported and oversized artifacts fall back to indexed reads.
Atomic publication uses the existing cache writer. The shared pool is reused with at most four
preparation jobs in flight; no additional pool is created.

Explicit input, foreground queries, hidden/inactive views, and active gestures defer admission;
ordinary pointer movement and programmatic element focus do not. One shared HTTP slot remains
occupied across card unmounts until the admitted batch actually finishes. Completed/failed batches
do not retry continuously. No speculative result arrays enter React Query.

The HTTP lane cap does not resize the shared host-dependent process pool. Concurrent background
index probes use `cache.background_layout_reads` to wait at the existing raw/index consistency
boundary; otherwise reader-reader contention can unnecessarily select the full-read fallback.
This policy is context-local and leaves foreground probes nonblocking. Compatibility downsampling
must preserve omitted compact phase arrays as empty, not index them with selected row indices.
Retained-family `cacheOnly` query metadata excludes cache probes from foreground admission gates.

Do not use `source_data_signature` alone as a range-independent preparation identity: despite its name,
it includes the requested cycle window. Use `voltageChannelDataIdentity` source descriptors
alongside normalized plot/settings identity excluding range, width and density, or navigation restarts preparation.
The disabled buffered absolute-time experiment is unrelated and must remain disabled. Prepared
arrays retain each Cell's canonical time; requests apply their own selected-range alignment.

A cache hit must not pay for the payload twice. Results are stored as an immutable body plus a tiny
badge sidecar (`<key>.meta.json` beside `<key>.json.gz`), and `analysis_cache.splice_result_body`
prepends `cache_status` and `badges` onto the stored bytes without parsing them. `badges` is the
only part of a cached result that must never be replayed as stored: source-availability badges are
rebuilt from current database status on every response by `analysis_engine.availability_badges`.

Rules that keep this correct:

- Entries written before the split have no sidecar. `load_result_body` returns `None` for them so
  the caller falls back to parsing, and `upgrade_result_format` rewrites them. A backfill is
  mandatory for any change to stored cache layout: a warm cache never recomputes, so without one an
  existing install gets no benefit at all.
- Sidecars must be deleted with the body they describe. `_budget_files()` globs only `*.gz`, so
  anything else added beside a cached result is invisible to both pruning and the reported cache
  size and will orphan unless handled explicitly.
- Endpoints returning large payloads should return a `Response` built with `orjson`
  (`app/responses.py:fast_json`). Returning a bare dict makes FastAPI walk the whole structure with
  `jsonable_encoder` and then serialize it again.

## Warm-path costs on an analysis

Verified on a 25-cell database with ~40k metadata rows. When a warm analysis feels slow, check these
before looking anywhere else:

- **Scalar metadata reads.** `cell_active_mass_mg` and friends must never touch
  `cell.metadata_entries`; that loads every metadata row for the cell. Use
  `analysis_engine.load_scalar_metadata` for a selection, or the targeted per-cell query.
- **Relationship walks.** `cell_ordered_hashes` walks `cell.tests -> file_links -> file`, which is
  ~7 lazy queries per cell. `analysis_engine.preload_cell_sources` fetches the chain for a whole
  selection in one round trip with `header_meta` deferred — that column holds raw instrument headers
  and is only read when reconstructing protocols during a real compute.
- **Cache-key construction.** `result_key` runs before any cached bytes are read, so anything
  expensive inside it is paid on every request including hits.

Changing how `result_key` gathers its inputs is unusually unforgiving: a fingerprint that changes
for the same data invalidates every cached result (loud, harmless), but one that stops distinguishing
two different datasets serves a cached result for data it no longer describes (silent, wrong).
Verify any such change by recomputing keys both ways across every analysis and asserting the digests
are byte-identical before trusting it.

Spec 050.16 extends the immutable body/sidecar response path to Steps, DCIR,
Chargeability, and Rate Capability. Modern exact hits still perform the
request-local owner resolution needed to derive the key and current
availability badges, but they do not parse the stored scientific body, call a
family compute service, or read raw Parquet. On misses, the router builds one
request-local `AnalysisRequestContext` and shares its selection units, ordered
source files, parser identities, and scalar metadata with the cache key and
family service; direct service callers retain the resolving fallback.

The raw-layout sidecar may also carry an optional `step_to_row_groups` map.
Steps and DCIR use it only when the current sidecar is valid and ready; missing,
legacy, corrupt, or busy detail metadata falls back immediately to the full
raw reader. Current sidecars pair the map with bounded per-row-group step facts
and a detail fingerprint, and the non-waiting raw-layout lock stays held from
index validation through Parquet row-group filtering. The detail reader
preserves source cycle labels, timestamps, and record-index gaps so protocol
occurrence/block boundaries remain identical.
Chargeability and Rate Capability remain on their existing full raw path when
their measured materialization cost does not justify selective access. These
protocol-derived families continue to fail closed for multi-source Cells.

Spec 050.17 adds the repeatable cross-family measurement boundary used before
selecting another optimization: call the real family route in a disposable golden
fixture, report forced result-cache misses and exact persisted-body hits separately,
and keep nested helper timers out of the sibling-stage reconciliation. Source-distinct
content-identical Cell clones are acceptable for scaling only when their relational
Cell/SourceFile/TestFile rows and cache identities are real. The authoritative child
matrix covers Cycles, Steps, DCIR, Chargeability and Rate Capability; Time/Capacity's
existing opt-in request profile remains reference evidence rather than a new ranking
input. The profiler preserves observed timer parent/child edges plus inclusive and
exclusive elapsed values, and retains bounded SQL counts/timing without query text or
parameters. Rate Capability's `compute(..., profiling=...)` hook is opt-in only and
exposes execution-parent children for measurement grouping, phase-row filtering,
cutoff validation, capacity/current/rate extraction, candidate selection,
invalid-neighbour validation and result assembly without changing scientific results
or ordinary cache identity.

Spec 050.18 keeps Rate Capability serial and request-local. For each loaded raw
source, `rate_capability._ExecutionIndex` owns bounded step, cycle/step and
measurement-group position lookups, the `_ordered()` row rank, and reusable
numeric views for voltage, capacity, and current. Execution extraction consumes
those positions and arrays instead of rebuilding full-frame masks, temporary
measurement DataFrames, or repeated numeric coercions for every protocol pair
and occurrence. The index is not persistent cache state and is never created on
the exact persisted-result hit path. Any change to this boundary must retain
legacy grouping, ordered cycle association, cutoff extrema, NaN handling, and
result order; focused parity tests should compare both the indexed row/value
lookups and the complete scientific projection with the legacy implementation.
Request-local protocol reconstruction reuse is limited to identical immutable
header metadata plus nominal capacity and does not alter protocol semantics or
cache identity.

Spec 050.19 keeps DCIR serial and adds a request-local per-Cell compute context.
When multiple DCIR series consume the same Cell, the context reconstructs each
distinct immutable header once, unions the selected rest/pulse step indices for
one selective raw read (or one full-raw fallback), and reuses that stitched frame
for the configured series in their original order. `dcir.prepare_dcir_frame`
now owns one source-local numeric/timestamp normalization, boundary and compact
run construction, run metadata extraction, and adjacent-run index per distinct
source. `dcir.per_occurrence` receives that prepared frame and performs only
target-specific pair selection and quantity calculation for each configured
series. This prevents source-frame copies and run preparation from repeating
across series while retaining record-index gaps, cycle and time resets,
timestamp/time-s duration precedence, NaN handling, current sign, and
source-local ordering. The context, prepared frames, and protocol cache are
request-local only; equal immutable header documents may reuse the request-local
protocol result before the canonical JSON-key fallback, without changing cache
identity. Exact persisted hits still bypass raw access, protocol reconstruction,
run metadata, and occurrence extraction.

Direct DCIR stage profiling is opt-in and must remain absent from the ordinary
route's hot-path control flow: use a start/finish pair that returns immediately
when no profiling dictionary is supplied, rather than a context-manager boundary
around every stage. Keep the profiled stage names and non-overlapping residual
reconciliation stable so route comparisons can distinguish instrumentation cost
from scientific work.

Spec 050.20 Chargeability keeps protocol reconstruction request-local. The
cache key is the pinned parser identity, nominal capacity, and exact immutable
header metadata used by `protocol.reconstruct_protocol`; the source hash is not
an input to that pure reconstruction, so content-identical source headers may
reuse one result only within the active `chargeability.compute()` call. Changed
header state, parser identity, or nominal capacity misses the cache. Chargeability
then uses `cache.load_raw_step_rows` for the detected candidate/reference steps
and falls back to `cache.load_raw` when the optional sidecar cannot prove a safe
selective read. Request/protocol caches must remain local to the compute request,
and exact persisted result hits must not invoke either path.

Spec 050.21 Steps keeps the same request-local protocol-reuse boundary and applies
the normalized-frame rule to `step_blocks.per_block`. `assign_blocks` returns the
selected rows in record order, so downstream aggregation can use compact block
ranges instead of rebuilding a pandas group frame for each phase and capacity
quantity. `_aggregate_block_rows` converts the canonical numeric/timestamp columns
once and uses NumPy reductions for per-step time maxima, capacity min/max deltas,
and block metadata; the established CV kernel still owns CV classification. This
preserves record-index gaps, programmed-step ownership, status/NaN behavior,
source-local ordering, selective-reader fallback, and deterministic output. Keep
the route serial: the measured optimized six-Cell fixture miss is 132.69 ms p50,
and an all-pandas grouped variant was measurably slower than the prior route. Exact
persisted hits must continue to bypass protocol reconstruction, raw access, block
assignment, CV classification, and aggregation.

Spec 050.22 closes the Cycles direct-compute attribution gap with opt-in sibling
timers that are absent from the ordinary route when no profiling dictionary is
provided. The safe render-time optimization boundary is request-local numeric
work: reuse converted source arrays while constructing derived columns, append
derived values in one frame operation, project the complete quantity matrix in
one NaN-to-null conversion, and compute cell metrics from stable NumPy masks
instead of repeated DataFrame extrema and filtered-frame construction. These
changes preserve cycle/source order, missing values, retention and efficiency
formulas, active-mass normalization, and exact cache identity. The final
profile must reconcile direct children without overlap; do not dispatch
workers for Cycles unless serial cleanup leaves at least 100 ms of independent
CPU work, and exact persisted hits must continue to bypass the whole path.

Spec 050.23 promotes a bounded cross-family process boundary using the existing
four-worker application pool from `time_capacity_workers`; it does not create
family-specific pools or enlarge the global pool to eight workers. Cycles, DCIR,
Rate Capability, and Steps dispatch compact immutable one-Cell jobs at four or
more unique selected Cells, while Chargeability remains serial. The owner keeps
SQLAlchemy/request context, source/parser/cache identity, protocol facts, cache
lookup/store, progress/error ownership, and deterministic cross-Cell merging;
workers receive no ORM/session, original path, raw header, or DataFrame and read
canonical Parquet caches directly. Pool-not-ready, timeout, and broken-IPC
conditions fall back to the exact serial service; Cycles additionally require an
empty pending-hash set plus the exact parser/calc cycle cache, so a worker never
derives and writes a missing cycle cache. Scientific or merge errors remain
visible. The Cycles miss route builds one owner context and reuses it for the
worker threshold/helper and serial fallback; exact persisted hits stay above
this policy and dispatch zero jobs. Rate Capability merges preserve the owner
selection unit's `entry_kind` and `entry_ref_id`, including replicate groups.
The P4 benchmark evidence uses the real analysis route/helper; its P8 candidate
reuses the production job/compute/merge core in an isolated eight-worker pool.
P8 was rejected independently by the >=15%/>=15 ms timing gate and by the
parent-plus-distinct-worker warm-idle RSS gate, so do not add an eight-worker
pool without a new measured and reviewed decision.

## Presentation filters versus computation

`computeSignature` deliberately excludes `presentation`, so anything placed there costs no recompute
and no cache invalidation when toggled. Display-only filters belong there —
`presentation.hide_diagnostic_cycles` is the worked example.

Two rules follow:

- Filter the computed result once, before building traces, rather than at each trace. Capacity,
  coulombic efficiency, the replicate band and the below-minimum-n markers all read the same arrays,
  so filtering upstream makes "every quantity drops the same cycles" true by construction.
- `viewSignature` gates the trace memo. Any presentation field that changes *what is plotted* — not
  just how it looks — must be added there, or the plot will silently not update while the rest of
  the UI reacts normally.

## Transient Cycles inspection

The Cycles inspector owns its selected points and detail view independently of saved plot state.
Its always-visible detail uses the shared Time/Capacity scientific request and refinement lifecycle,
but an independent default presentation; retain the selected Cycles series colors explicitly.
Changing the detail's visible Cell is a trace filter and must not change scientific request membership.

Compact Time/Capacity responses materialize only requested coordinates. Keep capability metadata
across coordinate-query transitions for the same selected Cell set; an absent in-flight response is
not evidence that mass, area, or voltage channels became unavailable. Reset unsupported quantities
only after the matching response has settled. For a pending quantity change, retain the entire last
rendered figure (traces plus layout), rather than feeding old coordinates through the new request's
axis labels. Disable refinement of a retained figure until a matching response arrives.

Outside-click dismissal and gesture cancellation are different operations: a Ctrl click starting a
replacement selection must remove the old inspector without discarding already collected polygon
vertices. Keep the old inspector only for a Ctrl hit on an already selected point.

Cycle hit-testing and selection geometry use screen pixels. CSS UI zoom changes the rendered
rectangle without necessarily firing Plotly `onUpdate`; measure the overlay's rendered dimensions
for its SVG viewBox to avoid scaling coordinates twice. Ignore zero-size hidden surfaces. Portalled
Paper content can mount after its parent layout effect: observe the actual mounted element through
a callback ref, including its natural size changes, before relying on viewport placement.

Live Cycles gesture highlights use provisional shape membership over cached screen candidates.
Keep those highlights separate from committed records and inspector anchors: cursor movement must
not issue detail queries or move an existing inspector. Cancellation clears provisional geometry.

The Cycles inspector reserves fixed space for its heading and detail chart; only the bounded table
scrolls. Measure that fixed content when choosing an unobstructed viewport slot, and use document
placement if none can hold it. Table sorting is presentation-only: derive detail requests from the
unsorted series-filtered records and activate rows by scientific cycle identity, not row position.

## Measuring before optimizing

Separate these costs when profiling:

- sidecar extraction and Python import time,
- database migration and list-query time,
- Parquet/cache reads and scientific computation,
- JSON transfer and parsing,
- Plotly trace construction and browser rendering,
- thumbnail or export serialization.

A small exported CSV does not imply a cheap interactive plot: browser objects, multiple traces,
hover data, layout calculation, and GPU/DOM work can dominate the compact textual payload.


Ordinary Cycles point clicks observe pointer release at window capture: Plotly can add a drag
cover outside the React selection subtree after mouse-down. Do not take pointer ownership or
prevent default for this path. Track maximum movement across the gesture so an out-and-back zoom
or pan drag cannot become a point click. Continue using the shared nearest-point hit policy.


Time/Capacity cycle navigation must retain the displayed trace/layout identity until the matching
replacement result arrives. Memoizing the scientific render spec on the requested data signature
redraws the old figure at query admission. A changed range gets its viewport from the next
declarative layout; avoid synchronous `Plotly.relayout` of the old figure before starting that
request. Keep the explicit same-range fit path. Publish voltage-channel availability only when
its semantic fields or source/selection identity change; an equivalent fresh response map otherwise
rerenders the entire editor after every cycle response. The sample list reads only selection,
stable source facts, and current committed action delegates so navigation does not rebuild rows.

The Time/Capacity interaction profiler starts at request admission, after the parent React render.
For perceived latency, also measure native pointer-down to the matching Plotly completion.
Distinguish React Query memory, backend result-cache hits, and cache misses; warm frontend timing
is not evidence of faster cold scientific computation.

The moving-preview idle timer must not promote to full resolution while a moving request or
newer pending range exists. Sparse pointer events can exceed the 50 ms idle threshold even
during a continuous drag; promotion would cancel useful previews and overlap server work.
Keep held previews transient, preserve request backpressure, and keep the card's preview state
as a session sentinel: the scheduler owns the latest range. Interactive traces retain hover
identity but omit export-only columns; data exports rebuild them from full-resolution data.
Do not build the experimental panning cycle/X index when panning is disabled.

Single-source indexed planning facts are bounded (64 entries / 8 MiB) and reusable only after
the current nonblocking raw/index probe returns the identical retained validated object.
Raw shape alone is insufficient: same-shape replacement may change time offsets or voltage
capabilities. Share frozen source facts, not mutable request envelopes or ORM metadata;
missing/busy probes must still fall back. Source-plan reuse does not imply a complete-result
cache hit: selected-window downsampling, serialization, transport and Plotly remain necessary.

Data-update notifications share the cheap relational feed, never scientific preparation. In-app
read state tracks event versions; Windows delivery tracks event IDs once per producer batch, both
scoped to the database instance and bounded to 100 entries. First native setup baselines history;
disabled notifications do not replay a backlog. Windows polling continues when minimized, but the
app must remain running. Toast activation is a database-validated request to open Activity Center.
The Notifications settings tab preserves the existing app-update preference key and only merges
its notification flag, leaving update schedules and Beta discovery preferences intact.

Indexed source search stays mounted while the loader switches scope: hiding its surface pauses
search polling without losing query/filter/page/scroll state. Location management is inline;
adding a location uses one purpose-labelled folder chooser. Reconcile filters against enabled
configuration, and distinguish unavailable roots from partial traversal or header failures.
Unavailable locations retain searchable history but cannot stage files until refreshed.

Indexer configuration changes invalidate the active scan only if its root or content policy is
affected. Adding/removing other roots and changing refresh intervals must not restart healthy
scans. Rebuild explicitly cancels workers and invalidates generations before clearing derived
entries. Query registration checks retain Unicode casefold/mapped-root alias semantics but return
only paths matching the current page; they still scan relational paths and should be profiled
before replacing this boundary with a separate invalidation-sensitive cache.
Search indexing also obeys the global background-automation pause; its separate indexing switch
can keep scans paused after global automation resumes. Explicit search and previews remain usable.

Indexed match explanations label source-export header fields explicitly. Advanced search also
joins current Cell names/notes, curated metadata and shared analysis/replicate membership through
a temporary relational snapshot. Never copy these relationships into the disposable catalog.
SQLite legacy SELECT mode needs an explicit read BEGIN for a consistent multi-query snapshot;
release the owned read snapshot before waiting on an isolated regex process. Do not infer
chemistry/material from a part number. Persisted source cycling facts are usable only for an online
adopted source whose size/observed mtime matches the indexed version. A changed source's observed
mtime can advance before adoption, so timestamp equality alone does not establish scientific
freshness. Header-only recorded facts and Unknown remain separate from continued Cell totals.

Advanced filter requests operate on catalog facts and current local relationships; they never
stat/hash/parse sources or create scientific caches. Filter/count/sort before pagination. Regex
runs in at most two spawned stoppable processes with a three-second deadline. That deadline starts
when the child signals ready after its imports, never before spawning: a Windows spawn on a busy PC
(16 preflight workers) alone took over three seconds and refused `BQV_[0-9]+`. Start-up has its own
30-second allowance with a distinct "could not start" message. Send readiness synchronously on
the one-way pipe before calling `_query`. A multiprocessing queue can leave the message in a
local buffer while a long regex match prevents the feeder thread from running. The parent must
close its copy of the writer after starting the child so an early exit produces EOF. Retain literal
Unicode/path matching after trigram candidate lookup. Index upgrades add nullable disposable
columns without replacing entries; old facts remain Unknown until ordinary reconciliation.
Preview/Filters shares the loader panel; explicit result activation opens Preview, checkbox
inclusion and query refetch do not. Chips retain original draft-condition indices when removing
an applied condition. Profile with scripts/profile_import_search_filters.py using isolated data.

Live subtree enrichment publishes progress before every header and streams partial result batches
(16 facts or 0.5 seconds). The coordinator's silence watchdog must measure one stalled header,
not the aggregate duration of many successful network reads. Filename batches remain visible
before enrichment; slow metadata must not delay searchable discovery.

The release introduction is a channel-scoped local preference. Spec 105's cycling-analysis tour
uses its own `cycling-analysis-v1` key and is eligible in packaged versions after
0.29.0-alpha.0; seeing the older search introduction does not suppress it.
Startup waits for compatible backend, completed channel bootstrap and existing
dialogs. Manual replay in development does not consume the future announcement. Bundle tutorial
media in frontend/public/whats-new; no runtime encoder is needed. Verify next-release startup and
H.264 playback in a rebuilt WebView separately from development browser acceptance.

### Cell data update clock

`Cell.last_data_update_at` records import/source membership changes and successful
source data refreshes through model lifecycle hooks, in the writing transaction.
Historical dates remain unknown until an update. Source location checks and Cell
metadata edits do not advance it. Library reads use the stored scalar; no source
filesystem access is needed.

## Disposable Windows workspace cleanup

Windows TCP ownership enumeration can fail independently of actual connectivity.
On the current development host, a disposable socket proved to be listening while
`GetExtendedTcpTable` returned state 0, so both `Get-NetTCPConnection -State Listen`
and netstat's LISTENING filter missed its owner. Never reinterpret that invalid
state or a zero PID as proof for process termination. The development launcher
offers a confirmed alternate port, preserving the existing process and forwarding
the new backend port to Vite. CIM lookup failure must still reach the independent
netstat fallback. Native owner-based termination tests remain meaningful on hosts
with valid TCP state reporting; alternate-port tests cover the safe recovery path.

`filesystem_cleanup.py` owns bounded cleanup for explicitly owned temporary or
staging trees. Windows read-only directory attributes can propagate through
`copytree` from OneDrive-managed fixtures; directory/file deletion can also briefly
report access denied, sharing violation or directory-not-empty while handles close.
Clear only the readonly attribute inside the requested tree, never chmod reparse
points, and retry only those Windows errors under one two-second deadline. Missing
children during enumeration are already removed. Persistent failures still raise.
The shared `TemporaryDirectory` subclass is adopted explicitly by affected tests
and diagnostic workspaces; it does not monkeypatch Python or suppress assertions.
Golden candidate path guards and bootstrap stage ownership checks remain mandatory.

Windows `SHGetKnownFolderPath` returns a signed 32-bit HRESULT. Declare that ABI
with `ctypes.c_int32`; `ctypes.wintypes.HRESULT` is absent on Python 3.12 and would
silently disable every redirected-folder lookup through the fallback path.

### Foreground-first index admission

`index_admission` gates production scanner/watcher admission after backend startup
and current-install Alpha/Beta setup acknowledgement. Foreground middleware only
updates in-memory request counters; marker I/O belongs to the background gate.
Cheap progress/health polling must remain exempt so it cannot starve indexing.
Header admission waiting must not start a source deadline. Already dispatched
headers retain their original watchdog; cancellation and epochs still win.
Configuration applies pause/removal immediately with `start_watchers=False`; only
the admitted monitor thread spawns watchers. Direct isolated SearchIndexer tests
and benchmarks default to an always-open gate unless they supply admission.

## Full-history cumulative cycle quantities

`cycle_throughput.py` derives cumulative capacity/energy and FEC before protocol,
range and diagnostic projection. Keep complete member histories separately for
fixed-cohort aggregation: a hidden member row is not an unknown increment. Raw
counter availability matters because historical primitive summaries can sum an
all-missing step as zero. The additive qualifier checks Parquet null statistics
before materializing suspect counter columns; never reparse original sources.
It inspects only active-direction rows and preserves paired-source cycle identity.
Its bounded memo stores only each counter's first unknown cycle. Use raw file
identity and size, not mtime: cache reads touch mtime for reclamation. Cycles
result dependencies include that evidence identity so raw-cache arrival/removal
cannot preserve an obsolete FEC result. Primitive cache identities remain unchanged.
When a readable filesystem reports no stable inode, bypass the memo and put the
actual counter-availability outcome in result dependencies. Missing identity is
not missing evidence. FEC needs a positive effective nominal reference; energy
does not. GCPL capacity/voltage availability alone does not supply a recorded
energy summary, and a display range never restarts a cumulative quantity.

## Continued import recordings

BioLogic files from successive techniques can share the run's start timestamp.
Use the first and last measured rows for source-card times. Selected GCPL, CP
and OCV drafts read the two elapsed-time fields from the verified record layout.
Keep this out of folder browsing. The combined preview must carry each draft's
read mode in both its request and its query key because prepared raw data is
keyed by the corresponding parser identity.

## Frontend startup, polling isolation, and table lightness (Spec 113)

Keep `plotly.min` and `AnalysisEditor` out of `dist/index.html` modulepreloads:
lazy-load secondary routes, `AnalysisEditor`, preview panels (`CellDetailTabs`,
`ReplicatePreviewPanel`, `AnalysisCacheWarmupRenderer`), `ImportCellsLauncher`,
and `ReleaseIntroduction`; keep `frontend/src/useDelayedFlag.ts` free of Plotly
imports; and preserve idle plus sidebar-hover `prefetchAnalysisEditor()` so
opening analyses remains instantaneous without slowing cold boot or `/analyses`
database browsing.

Keep `#cx-boot-splash` inline and zero-JS in `frontend/index.html` so slow
WebView2 launches paint progress on frame 1 before React mounts.
Vite's `cellxplorer-boot-branding` HTML transform resolves its name, icon, and
light/dark accent from the same resolved `VITE_CELLXPLORER_CHANNEL` as the app.
`channelPalette.ts` shares the Beta/Alpha shades with Mantine; never defer splash
branding to React or another downloaded module, which would flash Stable first.

Keep `backgroundJobs` and `sourceCheckJob` polling isolated inside
`BackgroundActivityController.tsx`; never move high-frequency `refetchInterval`
queries back into `App.tsx`, where every tick cascades through the active route.

Keep dense Cell and Analysis table rows (`LibraryCellRow`), headers
(`CellTableColumnHeaders`), secondary sections (`ReplicateGroupsSection`), hover
popovers (`CellHoverCard`, `ReplicateMembershipCell`, `AnalysisPlotSummary`),
and closed modals memoized, lazy-mounted, or gated; keep `AnalysisDatabaseTable`
paginated (`25 / 50 / 100`, persisted in `cellxplorer-analysis-page-size`) and
column resizing on `ColumnResizeHandle` rather than persisting widths on every
`pointermove`.

Keep `useTimeCapacityProgressiveWarmup` event-driven (never restore a permanent
`setInterval`), `startupQueryPersistence` idle-scheduled and
`dataUpdatedAt`-deduplicated, and slow folder-navigation feedback gated behind
`useDelayedFlag(180, 280)` so fast local folder switches never flash spinners.

### Time/Capacity colour quantities

Series shades request their aligned numeric columns through the scoped plot's series overrides.
Include the sorted driver identities in scientific cache keys. Palette, opacity and scale edits
reuse those columns. Full-Cell domains and charge inventory must precede cycle filtering,
protocol masking, viewport clipping and downsampling. The current selection can contain no
finite value even when the full record has a valid domain. Refinement chunks must concatenate
the nested driver arrays at the same row offsets as voltage and current. Keep scientific export
rows and hover on the original traces. Interpolated colour strokes are marked as drawing geometry.

Counted and source-local cycle colours use the numeric cycle ID within the complete domain.
Allocate colours for observed cycles only. Never apply the continuous-measurement band limit
to cycle IDs. A single-cycle measured trace can carry its own colour. The mounted timeline
can batch disconnected native SVG paths into one trace per line style. Give each batch an
explicit Plotly UID and scope its path colours to the mounted plot. Plotly can repaint or
replace the SVG paths during a mixed WebGL/SVG redraw after the figure callback returns.
Image and portable figures need self-contained native per-colour strokes. Use the same
palette and data domain for the legend, the editor preview and both renderings.

The three Shades handles share a colour and opacity transfer function. Store endpoint limits in
driver units and the custom midpoint as a fraction strictly between zero and one within those
limits. The curve reaches half intensity at that fraction. In `seriesShadeRamp.ts`, exact cycles,
grouped intervals, bounded continuous line strokes and continuously coloured markers have distinct
sampling rules. Sample that same ramp for the editor’s fixed-value preview. Pointer movement updates
the editor locally and releases one presentation edit when a drag completes.

Cycle-number Shades can also read the counted cycle already aligned with every plotted row.
Older responses carry the full numbered range in the source segments. Preserve the segment
row indices through curve splits and leave display-only rows uncoloured by cycle.

BioLogic can supply `mpr_elapsed_time_s` for measured charge/discharge rows whose original
cycle assignment was unresolved. Once the analysis pairs them, reset mode uses elapsed time
or capacity from the first measurement of each polarity run. In mirrored mode subtract the
discharged span from its paired charge endpoint, also for discharge-first acquisition and
negative endpoints. Resolve both partners before protocol masking, windowing and sampling.
Inside a programmed label with multiple reversals, pair successive runs in acquisition
order. A neutral rest can interrupt a run. An uncounted discharge has no mirrored origin.
Preserve the native clock for wholly uninterpreted time curves.
The standard-resolution overlap should retain both recorded endpoints of a half together.
Keep phase labels shared across acquisition rows. Converting a multi-million-row phase
list to fixed-width NumPy strings, or turning such an array back into Python strings,
allocates hundreds of megabytes. The shared transform locates first/last measurements
by contiguous half and stores pairing metadata once per half.

### Windows source paths

Directory enumeration on Windows can return filenames whose full paths exceed
the legacy limit. Subsequent ordinary stat and open calls can then report an
existing file as missing. Use `source_paths.source_io_path` at filesystem
boundaries and `resolved_source_io_path` when resolving a selected source.
A mapped drive can resolve to a longer UNC name. Keep the picker path on
header hints, inspection responses and selection rows so they match the
original request. Registered long paths use the extended Windows spelling so
background readers can reopen them. Use `display_source_path` when comparing
those paths with browser entries.

## Colour slots and cache identity

`AnalysisSpec.color_slots` is analysis-wide and deliberately outside `selection` and `presentation`.
`selection` is part of every family's `_scientific_spec`, so a slot there would invalidate scientific
caches on a colour-only change. `presentation` is replaced whenever a saved plot opens or a new plot
starts. Opening an analysis derives missing slots and must not mark it unsaved; membership edits carry
them (`carryColorSlots`) and every save writes the complete map (`withColorSlots`).

Memo and thumbnail signatures use the *effective* map, so storing the derived values changes nothing.
`plotViewSignature` excludes slots on purpose: it decides whether a saved plot is edited, and adding a
sample must not dirty one. A retained Time/Capacity render spec takes `color_slots` from the live spec,
like its `selection`.
