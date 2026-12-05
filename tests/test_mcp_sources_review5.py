"""MCP source tools, regressions of independent review 5 (Spec 126.17).

Approvals with accepted findings are answered in CellXplorer only, a call that is cancelled or late during
the last digest of an attach changes nothing, failure reasons of an import never carry a file name while
names are hidden, and a memo-only chain row reads nothing but the cached header.
"""

import os
import sys
import unittest
from pathlib import Path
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
    continuations,
    import_inspection,
    mcp_access,
    mcp_approvals,
    mcp_calls,
    mcp_connector,
    mcp_import_tools,
    mcp_tools,
    source_readability,
)
from tests import test_mcp_sources_e2e as e2e
from tests import test_mcp_sources_imports as base
from tests.test_mcp_sources_imports import call, error_text, structured
from tests.mcp_client_answer import ClientAnswers, client_call

BS = chr(92)
UNC = BS * 2 + "nas.example" + BS + "lab" + BS + "next.ndax"


# ------------------------------------------------------------------ 1: approvals with accepted findings


class ClientPromptTests(base.ContinuationBase):
    """Spec 126.20: every approval, including one that accepts findings, is asked in the client's own question."""

    def setUp(self):
        super().setUp()
        self.addCleanup(mcp_calls.reset_for_tests)
        mcp_connector.set_connector(self.db, policies={"change": "ask"})

    def ask(self, answer, **extra):
        return base.ask(self.db, "merge_continuation_cell", answer, cell_id=self.a.id, from_cell_id=self.b.id, **extra)

    def test_an_approval_with_accepted_findings_is_asked_in_the_client_with_the_findings_once_only(self):
        self.source_of(self.b)[0].nominal_capacity_mah = 3.5
        self.db.commit()
        base.structured(call(self.db, "check_continuation", cell_id=self.a.id, from_cell_id=self.b.id))
        accept = dict(accept_findings=["nominal_capacity_mismatch"])
        result, asked = self.ask("category", **accept)
        question = asked.asked[0]
        self.assertTrue(question["once_only"])
        self.assertEqual(question["consequences"][0], "Findings the assistant accepts on your behalf:")
        self.assertTrue(any(line.startswith("  - ") and "apacity" in line for line in question["consequences"]))
        # The session grant is not on offer for a call that accepts findings; the question stays open.
        self.assertEqual([type(error) for error in asked.errors], [ValueError])
        base.unanswered(result)
        self.db.expire_all()
        self.assertIsNotNone(self.db.get(base.Cell, self.b.id))
        result, asked = self.ask("once", **accept)  # the repeat call asks again; allowed once, it runs
        self.assertEqual(len(asked.asked), 1)
        structured(result)
        self.db.expire_all()
        self.assertIsNone(self.db.get(base.Cell, self.b.id))

    def test_every_other_approval_is_asked_in_the_client_and_bound_to_its_session(self):
        def other_session_then_allow(event):
            with self.assertRaises(KeyError):  # another session cannot answer this question
                mcp_approvals.decide(event["approval_id"], "once", session_id="some-other-session")
            return "once"

        result, asked = self.ask(other_session_then_allow)
        self.assertEqual(len(asked.asked), 1)
        self.assertFalse(asked.asked[0]["once_only"])
        self.assertEqual(asked.approvals[0].answered_via, "client")
        structured(result)


# ------------------------------------------------------------------ 2: a late or cancelled call does not commit


class LateCallTests(e2e.EndToEndBase):
    def setUp(self):
        super().setUp()
        self.addCleanup(mcp_calls.reset_for_tests)
        self.env.import_cells([{"name": "One", "files": [self.env.path("cell one.ndax")]}])
        self.one = self.env.cell_id("One")
        self.three = self.env.path("cell three.ndax")
        self.env.prepare("cell three.ndax")

    def attach_during_digest(self, during):
        real = files_router._validate_registered_source_fingerprints
        clock = {"now": 1000.0}
        mcp_calls.set_clock_for_tests(lambda: clock["now"])

        def digest(db, ids):
            during(clock)
            return real(db, ids)

        with mock.patch.object(files_router, "_validate_registered_source_fingerprints", digest):
            result = mcp_tools.call_tool(
                self.db, "attach_continuation", {"cell_id": self.one, "files": [self.three]}, call_id="r5-attach-call"
            )
        self.db.expire_all()
        return result

    def test_a_call_cancelled_during_the_final_digest_changes_nothing(self):
        result = self.attach_during_digest(lambda clock: mcp_calls.cancel("r5-attach-call"))
        self.assertTrue(result["isError"])
        self.assertEqual(self.env.source_names("One"), ["cell one.ndax"])

    def test_a_call_that_ran_past_its_deadline_during_the_final_digest_changes_nothing(self):
        result = self.attach_during_digest(lambda clock: clock.update(now=clock["now"] + 500.0))
        self.assertIn("time limit", error_text(result))
        self.assertEqual(self.env.source_names("One"), ["cell one.ndax"])

    def test_the_app_attach_without_the_callback_still_commits(self):
        self.assertIsNone(files_router.ATTACH_BEFORE_COMMIT.get())
        structured(mcp_tools.call_tool(self.db, "attach_continuation", {"cell_id": self.one, "files": [self.three]}, call_id="r5-fine-call"))
        self.db.expire_all()
        self.assertEqual(self.env.source_names("One"), ["cell one.ndax", "cell three.ndax"])


class LateMergeAndReorderTests(base.ContinuationBase):
    def late(self):
        return mock.patch.object(mcp_calls.Call, "deadline_left", return_value=0.0)

    def test_a_late_merge_changes_nothing(self):
        with self.late():
            result = mcp_tools.call_tool(
                self.db, "merge_continuation_cell", {"cell_id": self.a.id, "from_cell_id": self.b.id}, call_id="r5-merge-call"
            )
        self.assertIn("time limit", error_text(result))
        self.db.expire_all()
        self.assertIsNotNone(self.db.get(base.Cell, self.b.id))

    def test_a_late_reorder_changes_nothing(self):
        merged = cell_merge.merge(self.db, self.a.id, self.b.id, [])
        ids = [s["file_id"] for s in merged["sources"]]
        accept = ["order_reversed"]
        args = {"cell_id": self.a.id, "source_ids": ids[::-1], "accept_findings": accept}
        mcp_connector.set_connector(self.db, policies={"change": "ask"})
        with self.late(), ClientAnswers("once") as answers:  # allowed in the client, then the call is past its deadline
            result = client_call(self.db, "reorder_sources", args, call_id="r5-reorder-1")
        self.assertEqual(len(answers.asked), 1)
        self.assertIn("time limit", error_text(result))
        self.db.expire_all()
        self.assertEqual([s.id for s in self.source_of(self.a)], ids)


# ------------------------------------------------------------------ 3: reasons without names


class ImportReasonTests(base.SourcesBase):
    def make_job(self, error, job_error=None):
        background_jobs.clear_jobs()
        self.addCleanup(background_jobs.clear_jobs)
        self.db.query(ImportSubmission).delete()
        self.db.commit()
        token = mcp_import_tools._request_prefix("req-5555") + "0" * 16
        job_id = background_jobs.create_job(
            kind="import_register", title="t", description="d", total=1, token=token, items=[{"id": "0", "label": "Secret cell"}]
        )
        self.db.add(ImportSubmission(token=token, fingerprint="f" * 64, job_id=job_id, status="failed", submitted_cells=1, submitted_sources=1))
        self.db.commit()
        with background_jobs._lock:
            job = background_jobs._jobs[job_id]
            job["items"][0].update(status="failed", error=error)
            job["status"] = "failed"
            if job_error:
                job["error"] = job_error

    def failures(self):
        return structured(call(self.db, "get_import_job", request_id="req-5555"))["failures"]

    def test_reasons_are_generic_sentences_while_names_are_hidden(self):
        cases = {
            "Source file is missing: cell one.ndax": "the file was missing",
            "cell one.ndax is already registered": "the file is already registered",
            "cell one.ndax changed while it was read": "the file became unavailable",
            "something odd about cell one.ndax": "the file could not be registered",
        }
        mcp_access.update_settings(self.db, hide_names=True)
        self.db.commit()
        for text, expected in cases.items():
            self.make_job(text, job_error=text)
            reasons = [f["reason"] for f in self.failures()]
            self.assertEqual(reasons, [expected, expected], text)
            self.assertNotIn("cell one", str(self.failures()))

    def test_reasons_keep_their_text_when_names_are_shown(self):
        self.make_job("Source file is missing: cell one.ndax")
        self.assertIn("missing", self.failures()[0]["reason"])


# ------------------------------------------------------------------ 4: the cached header, nothing else


class MemoOnlyHeaderTests(base.SourcesBase):
    def test_a_cached_header_and_a_recorded_rejection_do_not_make_the_row_touch_the_file(self):
        digest = "cd" * 32
        import_inspection.remember_header_metadata(digest, 10, 1, {"raw": {}, "start_time": None})
        identity = source_readability.FileIdentity(source_readability._key(UNC), 10, 1, 1, 1)
        with source_readability._lock:
            source_readability._rejections[identity.path] = source_readability.SourceRejection(identity, "unsupported layout", "unsupported", "x")
            source_readability._rejection_aliases[identity.path] = set()
            source_readability._remember_alias_locked(identity.path, identity.path)
        self.addCleanup(source_readability._rejections.clear)
        touched = []
        draft = files_router.ContinuationInspectSourceRequest(
            staged_name="mcp-1", source_path=UNC,
            inspection=files_router.ImportIdentityReceipt(hash=digest, size=10, mtime_ns="1"),
        )
        with continuations.without_cache_scheduling(), \
                mock.patch.object(source_readability, "file_identity", side_effect=lambda p, *a, **k: touched.append(str(p))), \
                mock.patch.object(files_router, "_continuation_header", side_effect=lambda *a: touched.append("header")):
            row = files_router._continuation_staged_source(draft, self.db, existing_test_id=None, input_order=0)
        self.assertEqual(touched, [])
        self.assertEqual(row["hash"], digest)


if __name__ == "__main__":
    unittest.main()
