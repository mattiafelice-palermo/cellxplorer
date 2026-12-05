"""MCP source tools, regressions of independent review 3 (Spec 126.17).

Job IDs reused after a restart, mixed-slash network paths, a file_ref whose index folder was removed,
findings the scientist could not have seen, a new chain checked without a cell and the wait after an
approval. Every test runs on disposable data; no test touches a real network path.
"""

import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("CELLXPLORER_DATA", str(ROOT / ".test-cellxplorer"))
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT))

from app.models import ImportSubmission
from app.routers import files as files_router
from app.services import (
    background_jobs,
    cell_merge,
    import_search_index,
    mcp_approvals,
    mcp_calls,
    mcp_connector,
    mcp_file_inspect,
    mcp_import_tools,
    mcp_sources,
    mcp_tools,
)
from tests import test_mcp_sources_imports as base
from tests import test_mcp_sources_review2 as review2
from tests.test_mcp_sources_imports import HASH_A, HASH_B, call, error_text, finding, make_files, structured

BS = chr(92)
NAS = BS * 2 + "nas.example" + BS + "lab"
FORMS = (
    "/" + BS + "evil.example" + BS + "share",
    BS + "/evil.example/share",
    "//evil.example/share",
    BS * 2 + "evil.example/share",
)


def strong_is_network(path) -> bool:
    """The guard of review 2 with every slash spelling, so a mixed form that slips through is caught."""
    text = str(path).replace("/", BS)
    return text.startswith(BS * 2)


class Review3Base(review2.NetworkGuard, base.FileCheckBase, base.IndexBase):
    def setUp(self):
        super().setUp()
        patcher = mock.patch.object(review2, "is_network", strong_is_network)
        patcher.start()
        self.addCleanup(patcher.stop)


# ------------------------------------------------------------------ 1: job IDs after a restart


class RestartTests(base.SourcesBase):
    def test_a_job_with_a_reused_id_is_not_the_job_of_a_stored_submission(self):
        background_jobs.clear_jobs()
        self.addCleanup(background_jobs.clear_jobs)
        token = mcp_import_tools._request_prefix("req-1234") + "0" * 16
        self.db.add(ImportSubmission(token=token, fingerprint="f" * 64, job_id=1, status="completed", submitted_cells=1, submitted_sources=1))
        self.db.commit()
        other = background_jobs.create_job(  # the scientist's own work, which got the number again after the restart
            kind="import_register", title="app import", description="d", total=1,
            items=[{"id": "0", "label": "SECRET-APP-FILE.ndax"}], token="app-own-token",
        )
        self.assertEqual(other, 1)
        data = structured(call(self.db, "get_import_job", request_id="req-1234"))
        self.assertEqual(data["status"], "completed")
        self.assertNotIn("SECRET-APP-FILE", base.dump(data))
        self.assertNotEqual(data.get("job_id"), other)


# ------------------------------------------------------------------ 2, 5: network paths


class MixedSlashTests(Review3Base):
    def setUp(self):
        super().setUp()
        self.cell = self.make_cell("A-cell", HASH_A, cycles=10)
        self.guard()

    def test_every_spelling_is_a_network_path(self):
        for form in FORMS + (BS * 2 + "host" + BS + "share",):
            self.assertTrue(mcp_file_inspect.is_network_path(form), form)
        for local in ("C:/data/x.ndax", "C:" + BS + "data", "/data/x.ndax", "relative" + BS + "x"):
            self.assertFalse(mcp_file_inspect.is_network_path(local), local)

    def test_add_index_folder_does_not_look_at_any_spelling_before_the_approval(self):
        mcp_connector.set_connector(self.db, policies={"change": "ask"})
        questions = []
        for form in FORMS:
            result, asked = base.ask(self.db, "add_index_folder", path=form)
            base.unanswered(result)
            self.assertNotIn("evil.example", error_text(result))
            questions += asked.asked
        self.assertEqual(len(questions), len(FORMS))  # each one asked in the client, nothing looked at

    def test_the_file_tools_refuse_every_spelling_outside_the_index_before_any_approval(self):
        mcp_connector.set_connector(self.db, policies={"create": "ask", "change": "ask"})
        for form in FORMS:
            path = form + "/x.ndax"
            for tool, args in (
                ("check_files", dict(paths=[path])),
                ("check_continuation", dict(cell_id=self.cell.id, paths=[path])),
                ("check_continuation", dict(paths=[path])),
                ("attach_continuation", dict(cell_id=self.cell.id, files=[path])),
                ("import_cells", dict(cells=[{"name": "Fresh", "files": [path]}])),
            ):
                result, asked = base.ask(self.db, tool, **args)
                self.assertIn("add_index_folder", error_text(result), (tool, form))
                self.assertEqual(asked.asked, [], (tool, form))
        self.assertEqual(self.inspect_calls, [])

    def test_a_mixed_spelling_inside_an_index_folder_is_the_folders_file(self):
        import_search_index.save_config(self.db, base.index_config(NAS))
        mixed = "/" + BS + "nas.example/lab/run.ndax"
        mcp_connector.set_connector(self.db, policies={"create": "ask"})
        result, asked = base.ask(self.db, "import_cells", cells=[{"name": "Fresh", "files": [mixed]}])
        base.unanswered(result)
        self.assertEqual(len(asked.asked), 1)
        self.assertEqual(self.inspect_calls, [])

    def test_a_file_ref_loses_its_index_folder_when_the_folder_is_removed(self):
        config = base.index_config(NAS)
        import_search_index.save_config(self.db, config)
        ref = mcp_file_inspect.make_ref(NAS + BS + "run.ndax")
        mcp_connector.set_connector(self.db, policies={"create": "ask"})
        result, asked = base.ask(self.db, "import_cells", cells=[{"name": "Fresh", "files": [ref]}])
        base.unanswered(result)
        self.assertEqual(len(asked.asked), 1)
        import_search_index.save_config(self.db, dict(config, roots=[]))
        mcp_approvals.reset_for_tests()
        for tool, args in (
            ("check_files", dict(file_refs=[ref])),
            ("check_continuation", dict(cell_id=self.cell.id, file_refs=[ref])),
            ("import_cells", dict(cells=[{"name": "Fresh", "files": [ref]}])),
        ):
            result, asked = base.ask(self.db, tool, **args)
            self.assertIn("add_index_folder", error_text(result), tool)
            self.assertEqual(asked.asked, [], tool)


# ------------------------------------------------------------------ 3: findings the scientist could not see


class AcceptedFindingsTests(base.ContinuationBase):
    def setUp(self):
        super().setUp()
        self.directory = __import__("tempfile").TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        (self.path,) = make_files(self.directory.name, "next.ndax")
        self.analysis = {
            "sources": [{"key": "mcp-1", "kind": "staged", "filename": "next.ndax", "inspection_status": "ready"}],
            "suggested_order": ["mcp-1"], "findings": [finding("nominal_capacity_mismatch", "confirmation")],
            "inspection_complete": True, "can_submit": True,
        }
        self.attached = []
        self.patches = [
            mock.patch.object(files_router, "inspect_import_paths",
                              side_effect=lambda req, db: {"files": [base.fake_preview(self.path, "cd" * 32)], "failures": []}),
            mock.patch.object(files_router, "inspect_cell_continuation_sources", side_effect=lambda *a, **k: self.analysis),
            mock.patch.object(files_router, "attach_cell_continuations", side_effect=self.fake_attach),
        ]
        for patch in self.patches:
            patch.start()
            self.addCleanup(patch.stop)
        mcp_file_inspect.reset_for_tests()
        mcp_connector.set_connector(self.db, policies={"change": "allow"})

    def fake_attach(self, cell_id, req, db):
        self.attached.append(cell_id)
        return {"cell": {"id": cell_id, "name": "A-cell"}, "sources": [{"file_id": 1, "filename": "x.ndax"}], "invalidated_analysis_ids": []}

    def attach(self, accept, answer=None):
        """The attach from a client that asks; ``(result, asked)``."""
        return base.ask(self.db, "attach_continuation", answer, cell_id=self.a.id, files=[self.path], accept_findings=accept)

    def test_accepting_findings_without_a_prior_check_is_refused_before_any_approval(self):
        result, asked = self.attach(["nominal_capacity_mismatch"], "once")
        self.assertIn("check_continuation or check_files first", error_text(result))
        self.assertEqual(asked.asked, [])  # refused before the client was asked
        self.assertEqual(self.attached, [])

    def test_after_a_check_the_card_is_asked_and_the_call_goes_through(self):
        structured(call(self.db, "check_continuation", cell_id=self.a.id, paths=[self.path]))
        result, asked = self.attach(["nominal_capacity_mismatch"], "once")
        done = structured(result)
        self.assertEqual(len(asked.asked), 1)
        self.assertIn("  - nominal_capacity_mismatch text", asked.asked[0]["consequences"])  # shown in the client's question
        self.assertEqual(done["accepted_findings"], ["nominal_capacity_mismatch"])
        self.assertEqual(self.attached, [self.a.id])

    def test_a_finding_that_appears_between_the_card_and_the_call_is_refused(self):
        structured(call(self.db, "check_continuation", cell_id=self.a.id, paths=[self.path]))
        accept = ["nominal_capacity_mismatch", "order_reversed"]  # the assistant already names a finding that is not there yet

        def appears_then_allow(event):  # the finding appears after the question was shown, before the handler
            self.analysis["findings"] = [finding("nominal_capacity_mismatch", "confirmation"), finding("order_reversed", "confirmation")]
            return "once"

        result, asked = self.attach(accept, appears_then_allow)
        self.assertEqual(len(asked.asked), 1)
        self.assertFalse(any("order_reversed text" in line for line in asked.asked[0]["consequences"]))  # not shown
        self.assertIn("findings changed", error_text(result))
        self.assertEqual(self.attached, [])

    def test_shown_findings_never_travel_through_the_assistant(self):
        structured(call(self.db, "check_continuation", cell_id=self.a.id, paths=[self.path]))
        result, asked = self.attach(["nominal_capacity_mismatch"])
        self.assertNotIn("shown", " ".join(base.unanswered(result)))
        self.assertNotIn("shown", " ".join(asked.asked[0]))  # nor through the client's question
        self.assertNotIn("-id:", base.dump(asked.asked[0]))
        approval = asked.approvals[0]
        self.assertTrue(any(token.startswith("nominal_capacity_mismatch-id:") for token in approval.shown_findings))


# ------------------------------------------------------------------ 4: the wait, and a chain checked without a cell


class ChainWaitTests(base.FileCheckBase):
    def setUp(self):
        super().setUp()
        self.states = []

        def inspect_chain(draft, db, *, existing_test_id=None):
            keys = [s.staged_name for s in draft.sources]
            complete = self.states.pop(0) if self.states else True
            return base.chain(keys, complete=complete)

        patcher = mock.patch.object(files_router, "_inspect_cell_draft_chain", side_effect=inspect_chain)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.accepted = []

        def accept(req, *, db=None):
            self.accepted.append(req)
            return {"accepted": True, "job_id": 41, "job_token": req.job_token, "submitted_cells": len(req.cells),
                    "submitted_sources": 2, "status": "running"}

        patcher = mock.patch.object(files_router, "_accept_imported_cells", side_effect=accept)
        patcher.start()
        self.addCleanup(patcher.stop)
        for name, value in (("PREPARE_WAIT_S", 5.0), ("PREPARE_POLL_S", 0.01)):
            patcher = mock.patch.object(mcp_sources, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        mcp_file_inspect.reset_for_tests()
        mcp_connector.set_connector(self.db, policies={"create": "allow"})

    def test_a_new_chain_is_checked_without_a_cell_and_reports_preparation(self):
        a, b = self.paths("a.ndax", "b.ndax")
        self.states = [False, True]
        first = structured(call(self.db, "check_continuation", paths=[a, b]))
        self.assertFalse(first["ready"])
        self.assertFalse(first["can_import"])
        second = structured(call(self.db, "check_continuation", paths=[a, b]))
        self.assertTrue(second["ready"])
        self.assertTrue(second["can_import"])

    def test_after_the_approval_the_import_waits_for_the_preparation(self):
        a, b = self.paths("a.ndax", "b.ndax")
        structured(call(self.db, "check_continuation", paths=[a, b]))
        self.states = [False, False, True]
        data = structured(call(self.db, "import_cells", cells=[{"name": "Chained", "files": [a, b]}]))
        self.assertEqual(data["job_id"], 41)
        self.assertEqual(len(self.accepted), 1)

    def test_a_preparation_that_does_not_finish_is_refused_not_started(self):
        a, b = self.paths("a.ndax", "b.ndax")
        structured(call(self.db, "check_continuation", paths=[a, b]))
        self.states = [False] * 1000
        with mock.patch.object(mcp_sources, "PREPARE_WAIT_S", 0.05):
            text = error_text(call(self.db, "import_cells", cells=[{"name": "Chained", "files": [a, b]}]))
        self.assertIn("prepared", text)
        self.assertEqual(self.accepted, [])


class AwaitReadyTests(unittest.TestCase):
    def test_it_stops_when_ready_and_reports_progress(self):
        results = iter([1, 2, 3])
        messages = []
        with mock.patch.object(mcp_sources, "PREPARE_POLL_S", 0.001), \
                mock.patch.object(mcp_calls, "progress", side_effect=lambda call, message, *a, **k: messages.append(message)):
            result = mcp_sources.await_ready(lambda: next(results), lambda value: value == 3)
        self.assertEqual(result, 3)
        self.assertEqual(len(messages), 2)

    def test_it_gives_up_after_its_limit_and_returns_the_last_result(self):
        with mock.patch.object(mcp_sources, "PREPARE_WAIT_S", 0.05), mock.patch.object(mcp_sources, "PREPARE_POLL_S", 0.01):
            self.assertEqual(mcp_sources.await_ready(lambda: "never", lambda value: False), "never")

    def test_a_cancelled_call_stops_the_wait(self):
        cancelled = SimpleNamespace(cancelled=True, deadline_left=lambda: 100.0)
        with mock.patch.object(mcp_calls, "current", return_value=cancelled), mock.patch.object(mcp_calls, "progress"):
            with self.assertRaises(mcp_calls.CallCancelled):
                mcp_sources.await_ready(lambda: None, lambda value: False)


# ------------------------------------------------------------------ 7, 8: labels and the merge


class LabelTests(Review3Base):
    def test_a_hidden_name_label_has_twelve_hex_digits_and_is_the_same_everywhere(self):
        (path,) = self.paths("secret.ndax")
        label = mcp_file_inspect.file_label(SimpleNamespace(hide_names=True, share_paths=False), path, "secret.ndax")
        self.assertRegex(label, r"^File [0-9a-f]{12}\.ndax$")
        self.assertEqual(label, f"File {mcp_file_inspect.make_ref(path)[2:14]}.ndax")


class MergeStatusTests(base.ContinuationBase):
    def test_the_merged_cell_takes_the_status_of_the_cell_moved_in_for_every_case(self):
        for number, (first, second) in enumerate((("active", "complete"), ("complete", "active"), ("complete", "stopped"))):
            a = self.make_cell(f"A-{number}", f"{number:02x}a1" * 16)
            b = self.make_cell(f"B-{number}", f"{number:02x}b2" * 16)
            a.cycling_status, b.cycling_status = first, second
            self.db.commit()
            preview = cell_merge.preview(self.db, a.id, b.id)
            self.assertIn(second, preview["status_change"], (first, second))


if __name__ == "__main__":
    unittest.main()
