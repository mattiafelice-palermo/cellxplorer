"""MCP source tools, regressions of independent review 4 (Spec 126.17).

Prechecks that read nothing of a network file, state refreshed after the preparation wait, the one call
deadline, accepted findings on the card, a retried import, folder references in a merge and the
no-derivation rule of a check before an approval. Every test runs on disposable data and no test touches
a real network path.
"""

import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("CELLXPLORER_DATA", str(ROOT / ".test-cellxplorer"))
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT))

from sqlalchemy.orm import sessionmaker

from app.models import Cell, CellMetadata, Folder, FolderCell, ImportSubmission, SourceFile, TestFile
from app.routers import files as files_router
from app.services import (
    cell_merge,
    continuations,
    header_io,
    import_search_index,
    mcp_calls,
    mcp_connector,
    mcp_file_inspect,
    mcp_sources,
    mcp_tools,
)
from tests import test_mcp_sources_imports as base
from tests import test_mcp_sources_review2 as review2
from tests.test_mcp_sources_imports import HASH_A, HASH_B, call, call_asking, error_text, finding, make_files, structured

BS = chr(92)
NAS = BS * 2 + "nas.example" + BS + "lab"
UNC = NAS + BS + "next.ndax"
HASH_C = "f3" * 32


def network(path) -> bool:
    return str(path).replace("/", BS).startswith(BS * 2)


class StrictGuard(review2.NetworkGuard):
    """Review 2's guard, and also ``lstat``, ``is_symlink``, ``resolve`` and the header fingerprint."""

    def guard(self):
        super().guard()
        real_lstat, real_is_symlink, real_resolve, real_fp = os.lstat, Path.is_symlink, Path.resolve, header_io.path_fingerprint

        def trap(real):
            def wrapper(path, *args, **kwargs):
                if network(path):
                    raise AssertionError(f"a network path was touched: {path}")
                return real(path, *args, **kwargs)

            return wrapper

        for target, name, real in (
            (os, "lstat", real_lstat), (Path, "is_symlink", real_is_symlink),
            (Path, "resolve", real_resolve), (header_io, "path_fingerprint", real_fp),
        ):
            patcher = mock.patch.object(target, name, trap(real))
            patcher.start()
            self.addCleanup(patcher.stop)


def other_session(db):
    return sessionmaker(bind=db.get_bind(), autoflush=False, expire_on_commit=False)()


# ------------------------------------------------------------------ 1, 10: a memoised network file


class MemoisedNetworkFileTests(StrictGuard, base.FileCheckBase, base.IndexBase):
    def test_prechecks_of_a_memoised_network_file_read_nothing_of_it(self):
        cell = self.make_cell("A-cell", HASH_A, cycles=10)
        import_search_index.save_config(self.db, base.index_config(NAS))
        mcp_connector.set_connector(self.db, policies={"change": "ask", "create": "ask", "work": "allow"})
        two = NAS + BS + "two.ndax"
        real_is_file = Path.is_file
        # The check tool read both files once (as it may after the scientist chose the folder).
        with mock.patch.object(mcp_file_inspect, "_stat_key", side_effect=lambda path, mode: (path, 10, 1, mode)),                 mock.patch.object(Path, "is_file", lambda p, *a, **k: True if network(p) else real_is_file(p, *a, **k)):
            structured(call(self.db, "check_files", paths=[UNC, two]))
        self.assertTrue(mcp_file_inspect.memoised([UNC, two]))
        self.guard()
        attach, asked_attach = base.ask(self.db, "attach_continuation", cell_id=cell.id, files=[UNC])
        imported, asked_import = base.ask(self.db, "import_cells", cells=[{"name": "Fresh", "files": [UNC, two]}])  # a memoised chain
        base.unanswered(attach)
        base.unanswered(imported)
        self.assertEqual(len(asked_attach.asked) + len(asked_import.asked), 2)  # both asked in the client
        self.assertEqual(self.inspect_calls, [[UNC, two]])  # nothing was read again

    def test_the_staged_chain_row_of_a_new_file_comes_from_its_receipt_before_an_approval(self):
        touched = []
        draft = files_router.ContinuationInspectSourceRequest(
            staged_name="mcp-1", source_path=UNC,
            inspection=files_router.ImportIdentityReceipt(hash="cd" * 32, size=10, mtime_ns="1"),
        )
        with continuations.without_cache_scheduling(), \
                mock.patch.object(files_router, "_continuation_read_path", side_effect=lambda d: touched.append("read_path")), \
                mock.patch.object(files_router, "_import_file_stat", side_effect=lambda p: touched.append("stat")), \
                mock.patch.object(files_router, "_continuation_header", side_effect=lambda *a: touched.append("header")):
            row = files_router._continuation_staged_source(draft, self.db, existing_test_id=None, input_order=0)
        self.assertEqual(touched, [])
        self.assertEqual(row["hash"], "cd" * 32)
        self.assertEqual(row["inspection_status"], "pending")  # no cached header: reading it is for after the approval


# ------------------------------------------------------------------ 2, 10: state refreshed after the wait


class Stop(Exception):
    pass


class StaleWaitTests(base.ContinuationBase):
    def test_a_metadata_entry_written_on_b_during_the_wait_keeps_the_merge_from_going_ahead(self):
        real_preview = cell_merge.preview
        calls = {"n": 0}

        def preview(db, a, b):
            result = real_preview(db, a, b)
            calls["n"] += 1
            return {**result, "inspection_complete": False} if calls["n"] == 2 else result  # 1: precheck, 2: still preparing

        def sleep(_seconds):
            writer = other_session(self.db)
            writer.add(CellMetadata(cell_id=self.b.id, key="lab_book", value="written during the wait"))
            writer.commit()
            writer.close()

        with mock.patch.object(cell_merge, "preview", preview), mock.patch.object(mcp_sources.time, "sleep", sleep):
            text = error_text(call(self.db, "merge_continuation_cell", cell_id=self.a.id, from_cell_id=self.b.id))
        self.assertIn("user metadata", text)
        verify = other_session(self.db)
        self.addCleanup(verify.close)
        self.assertIsNotNone(verify.get(Cell, self.b.id))

    def test_a_source_appended_during_the_wait_is_not_overwritten_by_an_attach(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        (path,) = make_files(directory.name, "next.ndax")
        analysis = {
            "sources": [{"key": "mcp-1", "kind": "staged", "filename": "next.ndax", "inspection_status": "ready"}],
            "suggested_order": ["mcp-1"], "findings": [], "inspection_complete": True, "can_submit": True,
        }
        states = [dict(analysis, inspection_complete=False), analysis]
        recorded = {}

        def sleep(_seconds):
            writer = other_session(self.db)
            source = SourceFile(hash=HASH_C, path="C:/Data/x.ndax", filename="x.ndax", size=1, ext="ndax")
            writer.add(source)
            writer.flush()
            test_id = self.db.query(TestFile).filter(TestFile.file_id == self.source_of(self.a)[0].id).one().test_id
            writer.add(TestFile(test_id=test_id, file_id=source.id, position=1))
            writer.commit()
            writer.close()

        def attach(cell_id, req, db):
            _cell, test = files_router._load_cell_single_test_or_404(db, cell_id)
            recorded["links_seen"] = sorted(link.position for link in test.file_links)
            return {"cell": {"id": cell_id, "name": "A"}, "sources": [], "invalidated_analysis_ids": []}

        with mock.patch.object(files_router, "inspect_import_paths",
                               return_value={"files": [base.fake_preview(path, "cd" * 32)], "failures": []}), \
                mock.patch.object(files_router, "inspect_cell_continuation_sources", side_effect=lambda *a, **k: states.pop(0) if len(states) > 1 else states[0]), \
                mock.patch.object(files_router, "attach_cell_continuations", side_effect=attach), \
                mock.patch.object(mcp_sources.time, "sleep", sleep), \
                mock.patch.object(mcp_sources, "PREPARE_POLL_S", 0.001):
            structured(call(self.db, "attach_continuation", cell_id=self.a.id, files=[path]))
        self.assertEqual(recorded["links_seen"], [0, 1])  # the handler acts on what is stored now

    def test_the_apps_attach_takes_the_next_position_by_query_after_the_write_lock(self):
        cell, test = files_router._load_cell_single_test_or_404(self.db, self.a.id)
        self.assertEqual(sorted(link.position for link in test.file_links), [0])  # loaded and now stale
        writer = other_session(self.db)
        source = SourceFile(hash=HASH_C, path="C:/Data/y.ndax", filename="y.ndax", size=1, ext="ndax")
        writer.add(source)
        writer.flush()
        writer.add(TestFile(test_id=test.id, file_id=source.id, position=1))
        writer.commit()
        writer.close()
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        (path,) = make_files(directory.name, "z.ndax")
        analysis = {"sources": [{"key": "s", "kind": "staged", "hash": "ab" * 32}], "findings": [], "inspection_complete": True,
                    "can_submit": True, "suggested_order": ["s"]}
        positions = []

        def register(db, **kwargs):
            return SimpleNamespace(id=999, hash="ab" * 32, parse_status="metadata_only", header_meta={}, observed_size=1, size=1, observed_mtime_ns=1)

        original_add = self.db.add

        def add(obj):
            if isinstance(obj, TestFile):
                positions.append(obj.position)
                raise Stop  # the position it chose is all this test needs
            return original_add(obj)

        request = files_router.AttachContinuationsRequest(sources=[files_router.ContinuationInspectSourceRequest(
            staged_name="s", source_path=path, inspection=files_router.ImportIdentityReceipt(hash="ab" * 32, size=10, mtime_ns="1"))])
        with mock.patch.object(files_router, "_inspect_test_chain", return_value=analysis), \
                mock.patch.object(files_router, "_register_or_refresh_source_file", side_effect=register), \
                mock.patch.object(files_router, "_validate_staged_source_snapshots"), \
                mock.patch.object(self.db, "add", add), \
                mock.patch.object(files_router.continuations, "ensure_submittable_chain"):
            with self.assertRaises(Stop):
                files_router.attach_continuations(test.id, request, self.db)
        self.assertEqual(positions, [2])


# ------------------------------------------------------------------ 4, 10: one deadline per call


class CallDeadlineTests(base.FileCheckBase):
    def setUp(self):
        super().setUp()
        self.addCleanup(mcp_calls.reset_for_tests)

    def test_the_deadline_is_shared_and_bounds_every_wait(self):
        clock = {"now": 1000.0}
        mcp_calls.set_clock_for_tests(lambda: clock["now"])
        call_object = mcp_calls.Call("c" * 12, "s", "client")
        token = mcp_calls.CURRENT.set(call_object)
        self.addCleanup(mcp_calls.CURRENT.reset, token)
        self.assertEqual(call_object.deadline_left(), mcp_calls.CALL_DEADLINE_SECONDS)
        clock["now"] += 100.0  # the approval waited
        self.assertEqual(call_object.deadline_left(), 50.0)
        polls = []

        def sleep(seconds):
            clock["now"] += 20.0

        def compute():
            polls.append(clock["now"])
            return None

        waited = []
        with mock.patch.object(mcp_sources.time, "sleep", sleep), \
                mock.patch.object(mcp_sources.time, "monotonic", lambda: clock["now"]), \
                mock.patch.object(mcp_calls, "progress", side_effect=lambda *a, **k: waited.append(1)):
            mcp_sources.await_ready(compute, lambda value: False)
        self.assertLessEqual(clock["now"] - 1100.0, 50.0 + 20.0)  # never past what was left of the shared deadline
        clock["now"] = 1000.0 + mcp_calls.CALL_DEADLINE_SECONDS
        self.assertEqual(call_object.deadline_left(), 0.0)

    def test_a_late_or_cancelled_call_changes_nothing(self):
        call_object = mcp_calls.Call("d" * 12, "s", "client")
        token = mcp_calls.CURRENT.set(call_object)
        self.addCleanup(mcp_calls.CURRENT.reset, token)
        mcp_sources.ensure_still_wanted(self.db)  # on time
        call_object.cancelled = True
        with self.assertRaises(mcp_calls.CallCancelled):
            mcp_sources.ensure_still_wanted(self.db)
        call_object.cancelled = False
        with mock.patch.object(call_object, "deadline_left", return_value=0.0):
            with self.assertRaises(mcp_tools.ToolInputError):
                mcp_sources.ensure_still_wanted(self.db)

    def test_an_import_past_its_deadline_is_not_started(self):
        accepted = []
        (a,) = self.paths("a.ndax")
        with mock.patch.object(files_router, "_accept_imported_cells", side_effect=lambda *a, **k: accepted.append(1)),                 mock.patch.object(mcp_calls.Call, "deadline_left", return_value=0.0):
            result = mcp_tools.call_tool(self.db, "import_cells", {"cells": [{"name": "Late", "files": [a]}]}, call_id="e" * 12)
        text = error_text(result)
        self.assertIn("time limit", text)
        self.assertEqual(accepted, [])

    def test_the_bridge_tells_the_backend_when_it_gives_up_on_a_call(self):
        from app import mcp_bridge

        bridge = mcp_bridge.Bridge.__new__(mcp_bridge.Bridge)
        sent = []
        inflight = SimpleNamespace(call_id="g" * 12, progress_token=None, cancelled=False, finished=mock.Mock())
        bridge.client_name, bridge.session_id, bridge.elicitation_form = "client", "s", False
        bridge._state = mock.MagicMock()
        bridge._resolved_approvals, bridge._ended_calls = set(), []
        bridge._process_identity = lambda: {}
        bridge._abandon_elicitations = lambda *_: None

        def request(method, path, body, timeout):
            if path.endswith("/cancel"):
                sent.append(path)
                return {}
            raise mcp_bridge.BridgeError("timed out")

        bridge._request = request
        result = bridge.tools_call({"name": "import_cells", "arguments": {}}, inflight)
        self.assertTrue(result["isError"])
        self.assertEqual(sent, [f"/api/mcp/calls/{'g' * 12}/cancel"])


# ------------------------------------------------------------------ 3, 8, 10: accepted findings on the card


class CardTests(base.ContinuationBase):
    def setUp(self):
        super().setUp()
        self.source_of(self.b)[0].nominal_capacity_mah = 3.5
        self.db.commit()
        mcp_connector.set_connector(self.db, policies={"change": "ask"})

    def test_a_long_card_keeps_the_accepted_findings_in_their_own_uncut_list(self):
        for number in range(100):
            self.db.add(Folder(name=f"Folder {number:03}"))
        self.db.commit()
        args = dict(cell_id=self.a.id, from_cell_id=self.b.id, accept_findings=["nominal_capacity_mismatch"])
        structured(call(self.db, "check_continuation", cell_id=self.a.id, from_cell_id=self.b.id))
        with mock.patch.object(mcp_tools, "MAX_DETAIL_LINES", 2):
            result, asked = base.ask(self.db, "merge_continuation_cell", **args)
        base.unanswered(result)
        approval = asked.approvals[0]
        lines = asked.asked[0]["consequences"]
        self.assertTrue(any("apacity" in line for line in approval.accepted))
        self.assertEqual(lines[: len(approval.accepted)], approval.accepted)  # the question lists them first and uncut
        self.assertLessEqual(len(lines) - len(approval.accepted), 2)  # only the other lines are cut
        self.assertFalse(any("apacity" in line for line in approval.details))
        self.assertTrue(approval.details[-1].startswith("…"))  # the details are cut, the accepted findings are not

    def test_the_shown_token_follows_the_finding_text_not_only_its_id(self):
        shown = [mcp_sources.finding_token(finding("gap", "confirmation"))]
        changed = dict(finding("gap", "confirmation"), message="another text")
        token = mcp_sources.SHOWN_FINDING_IDS.set(shown)
        self.addCleanup(mcp_sources.SHOWN_FINDING_IDS.reset, token)
        mcp_sources.ensure_findings_were_shown([finding("gap", "confirmation")])
        with self.assertRaises(mcp_tools.ToolInputError):
            mcp_sources.ensure_findings_were_shown([changed])

    def test_more_than_fifty_accepted_findings_are_refused_before_asking(self):
        result, asked = base.ask(self.db, "merge_continuation_cell", "once", cell_id=self.a.id, from_cell_id=self.b.id,
                                 accept_findings=[f"code_{n}" for n in range(51)])
        self.assertTrue(result["isError"])
        self.assertNotIn("state", result.get("structuredContent") or {})
        self.assertEqual(asked.asked, [])
        self.assertIsNotNone(self.db.get(Cell, self.b.id))


# ------------------------------------------------------------------ 5: a retried import


class RetriedImportTests(base.FileCheckBase):
    def test_a_retry_with_accepted_findings_after_the_import_finished_answers_with_its_job(self):
        def inspect_chain(draft, db, *, existing_test_id=None):
            keys = [s.staged_name for s in draft.sources]
            return dict(base.chain(keys), findings=[finding("nominal_capacity_mismatch", "confirmation")])

        accepted = []

        def accept(req, *, db=None):
            accepted.append(req)
            return {"accepted": True, "job_id": 41, "job_token": req.job_token, "submitted_cells": 1, "submitted_sources": 2, "status": "running"}

        for name, fn in (("_inspect_cell_draft_chain", inspect_chain), ("_accept_imported_cells", accept)):
            patcher = mock.patch.object(files_router, name, side_effect=fn)
            patcher.start()
            self.addCleanup(patcher.stop)
        mcp_file_inspect.reset_for_tests()
        a, b = self.paths("a.ndax", "b.ndax")
        args = dict(cells=[{"name": "Chained", "files": [a, b]}], accept_findings=["nominal_capacity_mismatch"], request_id="req-0001")
        structured(call(self.db, "check_continuation", paths=[a, b]))
        structured(call_asking(self.db, "import_cells", **args))
        self.db.add(ImportSubmission(token=accepted[0].job_token, fingerprint="f" * 64, job_id=41, status="completed",
                                     submitted_cells=1, submitted_sources=2))
        self.db.add(Cell(name="Chained"))
        self.db.commit()
        mcp_file_inspect.reset_for_tests()  # the files are no longer in the memo, and the cell now exists
        again = structured(call_asking(self.db, "import_cells", **args))
        self.assertTrue(again["already_started"])
        self.assertEqual(len(accepted), 1)


# ------------------------------------------------------------------ 6: folder references in a merge


class FolderReferenceTests(base.ContinuationBase):
    def test_a_folder_reference_of_b_does_not_block_and_goes_with_it(self):
        folder = Folder(name="Shelf")
        self.db.add(folder)
        self.db.flush()
        self.db.add(FolderCell(folder_id=folder.id, cell_id=self.b.id))
        self.db.commit()
        preview = cell_merge.preview(self.db, self.a.id, self.b.id)
        self.assertEqual(preview["uses"], [])
        self.assertEqual([f["name"] for f in preview["removed_from_folders"]], ["Shelf"])
        self.assertTrue(preview["can_merge"])
        mcp_connector.set_connector(self.db, policies={"change": "ask"})
        result, asked = base.ask(self.db, "merge_continuation_cell", cell_id=self.a.id, from_cell_id=self.b.id)
        base.unanswered(result)
        self.assertIn("Removed from folders: Shelf", "\n".join(asked.approvals[0].details))  # kept on the server
        sent = "\n".join(asked.asked[0]["consequences"])
        self.assertIn("Its reference in 1 folder(s) is removed with it", sent)  # the client's question counts them
        self.assertNotIn("Shelf", sent)  # never the folder names
        result = cell_merge.merge(self.db, self.a.id, self.b.id)
        self.assertEqual([f["name"] for f in result["removed_from_folders"]], ["Shelf"])
        self.assertEqual(self.db.query(FolderCell).count(), 0)
        self.assertEqual(self.db.get(Folder, folder.id).name, "Shelf")

    def test_other_uses_still_block(self):
        self.db.add(CellMetadata(cell_id=self.b.id, key="lab_book", value="mine"))
        self.db.commit()
        self.assertFalse(cell_merge.preview(self.db, self.a.id, self.b.id)["can_merge"])


# ------------------------------------------------------------------ 7: no derivation before an approval


class NoDerivationTests(unittest.TestCase):
    def test_a_check_before_an_approval_reports_pending_and_never_derives_or_waits(self):
        from app.services import cache

        source = {"hash": "ab" * 32, "filename": "x.ndax", "read_mode": "safe", "key": "k", "canonical_cycling": True}
        with continuations.without_cache_scheduling(), \
                mock.patch.object(cache, "has_cycles", return_value=False), \
                mock.patch.object(cache, "raw_path", return_value=SimpleNamespace(is_file=lambda: True)), \
                mock.patch.object(cache, "try_load_raw_layout_index", return_value=None), \
                mock.patch.object(cache, "load_raw", side_effect=AssertionError("a raw cache was loaded")), \
                mock.patch.object(cache, "load_cycles", side_effect=AssertionError("cycles were derived or waited for")), \
                mock.patch.object(cache, "schedule_build", side_effect=AssertionError("a build was started")):
            result = continuations.enrich_source_timing(source)
        self.assertEqual(result["inspection_status"], "pending")


# ------------------------------------------------------------------ 9: nits


class NitTests(base.FileCheckBase):
    def test_the_path_index_is_pruned_with_the_memo(self):
        paths = self.paths(*[f"f{n}.ndax" for n in range(5)])
        with mock.patch.object(mcp_file_inspect, "MEMO_LIMIT", 2):
            for path in paths:
                mcp_file_inspect.inspect(self.db, [path])
        self.assertLessEqual(len(mcp_file_inspect._memo), 2)
        self.assertLessEqual(len(mcp_file_inspect._path_memo), 2)

    def test_failed_items_of_an_import_are_named_by_place_under_hidden_names(self):
        from app.services import background_jobs, mcp_access, mcp_import_tools

        background_jobs.clear_jobs()
        self.addCleanup(background_jobs.clear_jobs)
        token = mcp_import_tools._request_prefix("req-9999") + "0" * 16
        job_id = background_jobs.create_job(
            kind="import_register", title="t", description="d", total=2, token=token,
            items=[{"id": "0", "label": "Real cell name"}, {"id": "1", "label": "Another real name"}],
        )
        self.db.add(ImportSubmission(token=token, fingerprint="f" * 64, job_id=job_id, status="running", submitted_cells=2, submitted_sources=2))
        self.db.commit()
        with background_jobs._lock:
            background_jobs._jobs[job_id]["items"][1].update(status="failed", error="could not read it")
        mcp_access.update_settings(self.db, hide_names=True)
        self.db.commit()
        failures = structured(call(self.db, "get_import_job", request_id="req-9999"))["failures"]
        self.assertEqual(failures[0]["item"], "cell 2 of this import")
        self.assertNotIn("Real", str(failures))


if __name__ == "__main__":
    unittest.main()
