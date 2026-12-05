"""MCP source tools, regressions of independent review 2 (Spec 126.17).

Network paths, nothing prepared before an approval, what the file index search can reveal, other
clients' tasks, approval cards and the merge. Every test runs on disposable data; no test touches a
real network path (the ``os.stat``/``Path.is_dir``/``Path.is_file`` guards raise if one is looked at),
a real library, an AI client configuration or a running CellXplorer.
"""

import hashlib
import json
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

from app.models import ActivityEvent, Analysis, Cell, CellMetadata, Folder, FolderCell
from app.routers import files as files_router
from app.services import (
    cache,
    cell_merge,
    import_search_index,
    mcp_access,
    mcp_approvals,
    mcp_connector,
    mcp_file_inspect,
    mcp_sessions,
    mcp_tasks,
    mcp_tools,
)
from tests import test_mcp_sources_imports as base
from tests.test_mcp_sources_imports import HASH_A, HASH_B, call, call_asking, dump, error_text, structured

BS = chr(92)
UNC = BS * 2 + "evil.example" + BS + "share" + BS + "x.ndax"
NAS = BS * 2 + "nas.example" + BS + "lab"


def is_network(path) -> bool:
    text = str(path)
    return text.startswith(BS * 2) or text.startswith("//")


class NetworkGuard:
    """Raises when a network path is looked at; local paths behave as usual."""

    def guard(self):
        real_stat, real_is_dir, real_is_file = os.stat, Path.is_dir, Path.is_file

        def stat(path, *args, **kwargs):
            if is_network(path):
                raise AssertionError(f"a network path was touched: {path}")
            return real_stat(path, *args, **kwargs)

        def is_dir(path, *args, **kwargs):
            if is_network(path):
                raise AssertionError(f"a network path was touched: {path}")
            return real_is_dir(path, *args, **kwargs)

        def is_file(path, *args, **kwargs):
            if is_network(path):
                raise AssertionError(f"a network path was touched: {path}")
            return real_is_file(path, *args, **kwargs)

        for target, name, replacement in ((os, "stat", stat), (Path, "is_dir", is_dir), (Path, "is_file", is_file)):
            patcher = mock.patch.object(target, name, replacement)
            patcher.start()
            self.addCleanup(patcher.stop)


class Review2Base(NetworkGuard, base.FileCheckBase, base.IndexBase):
    """Fake file inspection (no real hashing), a throw-away search catalog and a library."""


# ----------------------------------------------------------------------------- 1, 13: network paths


class NetworkPathTests(Review2Base):
    def setUp(self):
        super().setUp()
        self.cell = self.make_cell("A-cell", HASH_A, cycles=10)
        self.guard()

    def test_a_network_path_outside_the_index_is_refused_by_every_tool_before_any_approval(self):
        mcp_connector.set_connector(self.db, policies={"create": "ask", "change": "ask"})
        calls = (
            ("check_files", dict(paths=[UNC])),
            ("check_continuation", dict(cell_id=self.cell.id, paths=[UNC])),
            ("attach_continuation", dict(cell_id=self.cell.id, files=[UNC])),
            ("import_cells", dict(cells=[{"name": "Fresh", "files": [UNC]}])),
        )
        for tool, args in calls:
            result, asked = base.ask(self.db, tool, **args)
            text = error_text(result)
            self.assertIn("add_index_folder", text, tool)
            self.assertNotIn("evil.example", text, tool)
            self.assertEqual(asked.asked, [], tool)  # refused before the client was asked
        self.assertEqual(self.inspect_calls, [])

    def test_a_network_path_inside_an_index_folder_is_asked_about_without_being_touched(self):
        import_search_index.save_config(self.db, base.index_config(NAS))
        inside = NAS + BS + "run one.ndax"
        mcp_connector.set_connector(self.db, policies={"create": "ask", "change": "ask"})
        questions = []
        for tool, args in (
            ("import_cells", dict(cells=[{"name": "Fresh", "files": [inside]}])),
            ("attach_continuation", dict(cell_id=self.cell.id, files=[inside])),
        ):
            result, asked = base.ask(self.db, tool, **args)
            base.unanswered(result)
            questions += asked.asked
        self.assertEqual([q["tool"] for q in questions], ["import_cells", "attach_continuation"])
        for question in questions:  # the client's question names the file, never its network folder
            self.assertNotIn("nas.example", "\n".join([question["summary"], *question.get("consequences", [])]))
        self.assertEqual(self.inspect_calls, [])

    def test_the_folder_test_is_text_only_and_exact(self):
        import_search_index.save_config(self.db, base.index_config(NAS))
        inside = lambda path: mcp_file_inspect.in_index_folder(self.db, path)
        self.assertTrue(inside(NAS + BS + "a.ndax"))
        self.assertTrue(inside(NAS.upper() + BS + "SUB" + BS + "a.ndax"))
        self.assertTrue(inside("//nas.example/lab/a.ndax"))
        self.assertFalse(inside(NAS + "2" + BS + "a.ndax"))  # a longer sibling name is another folder
        import_search_index.save_config(self.db, base.index_config(NAS + BS + "data"))
        self.assertTrue(inside(NAS + BS + "data" + BS + "sub" + BS + ".." + BS + "a.ndax"))
        self.assertFalse(inside(NAS + BS + "data" + BS + ".." + BS + "other" + BS + "a.ndax"))  # no escaping by ..
        self.assertFalse(inside(BS * 2 + "other" + BS + "lab" + BS + "a.ndax"))

    def test_a_network_path_is_never_counted_as_already_read(self):
        self.assertFalse(mcp_file_inspect.memoised([UNC]))
        previews, failures = mcp_file_inspect.inspect(self.db, [UNC], "safe", memo_only=True)
        self.assertEqual((previews, failures), ({}, {}))

    def test_a_network_folder_is_not_looked_at_before_the_approval_of_add_index_folder(self):
        from app.services import mcp_index_tools

        mcp_index_tools._precheck_add_folder(self.db, mcp_index_tools.AddIndexFolderInput(path=NAS))
        mcp_connector.set_connector(self.db, policies={"change": "ask"})
        result, asked = base.ask(self.db, "add_index_folder", path=NAS)
        base.unanswered(result)
        self.assertIn(NAS, "\n".join(asked.approvals[0].details))


# ----------------------------------------------------------------------------- 2, 13: no build before


class NothingPreparedBeforeApprovalTests(Review2Base):
    def real_mtime(self, name):
        real = os.stat(Path(self.files_dir.name) / name)
        orig = base.fake_preview

        def fake(path, digest, **kwargs):
            preview = orig(path, digest, **kwargs)
            preview["inspection"]["mtime_ns"] = str(real.st_mtime_ns)
            return preview

        patcher = mock.patch.object(base, "fake_preview", fake)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_the_attach_precheck_and_card_never_schedule_a_cache_build(self):
        cell = self.make_cell("A-cell", HASH_A, cycles=10)
        (path,) = self.paths("cont.ndax")
        self.real_mtime("cont.ndax")
        self.hashes["cont.ndax"] = "9a" * 32
        structured(call(self.db, "check_files", paths=[path]))  # reads it, so the precheck reaches the chain check
        mcp_connector.set_connector(self.db, policies={"change": "ask"})
        scheduled = []
        with mock.patch.object(files_router, "_continuation_header", return_value={"raw": {}, "start_time": "2026-01-05 00:00:00"}), \
                mock.patch.object(cache, "schedule_build", side_effect=lambda *a, **k: scheduled.append(a) or AssertionError("a build was scheduled")):
            result, asked = base.ask(self.db, "attach_continuation", cell_id=cell.id, files=[path])
        base.unanswered(result)  # a chain that is not prepared yet passes; the handler decides later
        self.assertEqual(scheduled, [])
        self.assertEqual(len(asked.asked), 1)

    def test_the_merge_and_reorder_prechecks_never_schedule_a_cache_build(self):
        a = self.make_cell("A-cell", HASH_A, cycles=10)
        b = self.make_cell("B-cell", HASH_B, cycles=6)
        mcp_connector.set_connector(self.db, policies={"change": "ask"})
        with mock.patch.object(cache, "schedule_build", side_effect=AssertionError("a build was scheduled")):
            result, asked = base.ask(self.db, "merge_continuation_cell", cell_id=a.id, from_cell_id=b.id)
        text = error_text(result)
        self.assertNotIn("internal error", text)
        self.assertEqual(len(asked.asked), 1)  # the precheck and the question were built without a build


# ----------------------------------------------------------------------------- 3, 6, 8, 12: the index


class IndexPrivacyTests(base.IndexBase):
    def setUp(self):
        super().setUp()
        self.paths = [f"C:{BS}cycling{BS}{n}" for n in ("zeta.ndax", "alpha.ndax", "mid.ndax", "other.ndax")]
        self.facts = [base.index_fact(p) for p in self.paths]
        for number, fact in enumerate(self.facts):
            fact.update(size=1000 + number)
        self.set_index(self.facts)

    def search(self, **args):
        return call(self.db, "search_indexed_files", **args)

    def total(self, **args):
        result = self.search(count_only=True, **args)
        return structured(result)["total"] if not result["isError"] else error_text(result)

    def condition(self, field, value):
        return dict(conditions=[{"field": field, "operator": "contains", "value": value}])

    def test_metadata_conditions_match_only_the_users_own_entries(self):
        cell = self.make_cell("Lib1", HASH_A, path=self.paths[1])
        for key, value in (("barcode", BARCODE_TEXT), ("channel", "CH-9-SECRET"), ("remarks", "REM-SECRET"), ("Project", "Apollo-77"), ("device_serial", "SN-SECRET")):
            self.db.add(CellMetadata(cell_id=cell.id, key=key, value=value))
        self.db.commit()
        self.share(user_metadata=True)
        for secret in ("BARCODE", "CH-9", "REM-SECRET", "SN-SECRET"):
            self.assertEqual(self.total(**self.condition("cell_metadata", secret)), 0, secret)
        self.assertEqual(self.total(**self.condition("cell_metadata", "Apollo")), 1)
        self.assertEqual(self.total(**self.condition("cell_metadata", "nothing like this")), 0)
        # Not ticked: the condition is refused outright.
        self.share(user_metadata=False)
        self.assertIn("need that field to be shared", self.total(**self.condition("cell_metadata", "Apollo")))

    def test_notes_are_searched_only_with_the_notes_tick(self):
        cell = self.make_cell("Lib2", HASH_A, path=self.paths[1])
        cell.description = "private lab note zebra"
        self.db.commit()
        self.assertIn("need that field", self.total(**self.condition("cell_notes", "zebra")))
        self.share(notes=True)
        self.assertEqual(self.total(**self.condition("cell_notes", "zebra")), 1)

    def test_analysis_and_replicate_titles_outside_reach_are_not_an_oracle(self):
        shared = Folder(name="Shared")
        self.db.add(shared)
        self.db.flush()
        cell = self.make_cell("Lib3", HASH_A, path=self.paths[1], folder=shared)
        hidden = Analysis(title="TopSecretStudy", spec={"selection": {"entries": [{"kind": "cell", "ref_id": cell.id}]}, "saved_plots": []})
        visible = Analysis(title="OpenStudy", folder_id=shared.id, spec={"selection": {"entries": [{"kind": "cell", "ref_id": cell.id}]}, "saved_plots": []})
        self.db.add_all([hidden, visible])
        self.db.commit()
        mcp_access.update_settings(self.db, scope_mode="folders", folder_ids=[shared.id])
        self.db.commit()
        self.assertEqual(self.total(**self.condition("analysis", "TopSecret")), 0)
        self.assertEqual(self.total(**self.condition("analysis", "OpenStudy")), 1)
        self.assertEqual(self.total(**self.condition("analysis", "Study")), 1)

    def test_a_file_in_a_cell_out_of_reach_is_imported_but_names_no_cell_and_cannot_be_searched_by_it(self):
        self.make_cell("TheirSecretCell", HASH_B, path=self.paths[2])
        mine = Folder(name="Mine")
        self.db.add(mine)
        self.db.commit()
        mcp_access.update_settings(self.db, scope_mode="folders", folder_ids=[mine.id])
        self.db.commit()
        row = next(r for r in structured(self.search(imported="yes"))["files"] if r["filename"] == "mid.ndax")
        self.assertTrue(row["imported"])
        self.assertEqual(row["imported_as"], [])
        self.assertEqual(self.total(**self.condition("cell_name", "TheirSecret")), 0)
        self.assertNotIn("TheirSecretCell", dump(self.search()))

    def test_hidden_names_never_order_by_name(self):
        self.share(hide_names=True)
        key = mcp_file_inspect.neutral_order_key()
        canonical = {f["path"]: f["canonical"] for f in self.facts}
        expected = sorted(
            self.paths,
            key=lambda p: hashlib.sha256(f"{key}|{canonical[p]}".encode()).hexdigest(),
        )
        # All files share one modified time: the order is the keyed hash of the path, whatever the names are.
        shown = structured(self.search())["files"]
        label = lambda p: f"File {mcp_file_inspect.make_ref(p)[2:14]}.ndax"
        self.assertEqual([r["filename"] for r in shown], [label(p) for p in expected])
        # A sort by another field breaks ties the same way.
        by_size = structured(self.search(sort="size_desc"))["files"]
        self.assertEqual([r["size"] for r in by_size], [1003, 1002, 1001, 1000])
        self.assertEqual(structured(self.search(sort="modified"))["files"][0]["filename"], label(expected[0]))
        # With real names and paths the order is the usual one.
        self.share(hide_names=False)
        self.assertEqual(
            [r["filename"] for r in structured(self.search())["files"]],
            ["alpha.ndax", "mid.ndax", "other.ndax", "zeta.ndax"],
        )


BARCODE_TEXT = "BARCODE-SECRET-77"


class LabelAcrossToolsTests(Review2Base):
    def test_search_and_check_files_label_a_file_the_same(self):
        (path,) = self.paths("same.ndax")
        self.set_index([base.index_fact(path)])
        self.share(hide_names=True)
        searched = structured(call(self.db, "search_indexed_files"))["files"][0]
        checked = structured(call(self.db, "check_files", file_refs=[searched["file_ref"]]))["files"][0]
        via_path = structured(call(self.db, "check_files", paths=[path.upper().replace("SAME.NDAX", "same.ndax")]))["files"][0]
        self.assertEqual(searched["filename"], checked["filename"])
        self.assertEqual(searched["filename"], via_path["filename"])
        self.assertRegex(searched["filename"], r"^File [0-9a-f]{12}\.ndax$")
        # The same file in a different company keeps its label.
        other = self.paths("another.ndax")[0]
        both = structured(call(self.db, "check_files", paths=[other, path]))["files"]
        self.assertEqual(both[1]["filename"], searched["filename"])


# ----------------------------------------------------------------------------- 4, 7, 10, 11, 12: merge


class MergeReview2Tests(base.ContinuationBase):
    def test_another_clients_task_is_counted_never_named(self):
        started = structured(
            mcp_tools.call_tool(
                self.db, "start_task",
                dict(title="ClientA secret plan", samples=[{"kind": "cell", "id": self.b.id}], settings={"cycle_end": 5}),
                "client A", None, client_id="client-a",
            )
        )
        self.assertTrue(started["task_id"])

        def check(client):
            return mcp_tools.call_tool(
                self.db, "check_continuation", dict(cell_id=self.a.id, from_cell_id=self.b.id), client, None, client_id=client
            )

        other = check("client-b")
        text = dump(other)
        self.assertNotIn("ClientA secret plan", text)
        self.assertNotIn(started["task_id"], text)
        view = structured(other)
        self.assertEqual(view["used_by"], [])
        self.assertEqual(view["other_uses_not_visible"], 1)
        refused = mcp_tools.call_tool(
            self.db, "merge_continuation_cell", dict(cell_id=self.a.id, from_cell_id=self.b.id), "client-b", None, client_id="client-b"
        )
        self.assertNotIn("ClientA secret plan", dump(refused))
        self.assertNotIn(started["task_id"], dump(refused))
        # The client that made the task is told about it (its own samples are within reach).
        own = structured(check("client-a"))
        self.assertIn("ClientA secret plan", dump(own["used_by"]))
        # The app (no client) sees every task.
        uses = cell_merge.uses_of(self.db, self.b)
        self.assertIn("ClientA secret plan", dump(uses))

    def test_a_task_of_the_client_with_samples_out_of_reach_is_counted(self):
        shared = Folder(name="Shared")
        self.db.add(shared)
        self.db.flush()
        self.db.add(FolderCell(folder_id=shared.id, cell_id=self.a.id))
        self.db.add(FolderCell(folder_id=shared.id, cell_id=self.b.id))
        self.db.commit()
        started = structured(
            mcp_tools.call_tool(
                self.db, "start_task",
                dict(title="Mixed task", samples=[{"kind": "cell", "id": self.b.id}, {"kind": "cell", "id": self.a.id}], settings={"cycle_end": 5}),
                "client A", None, client_id="client-a",
            )
        )
        self.assertTrue(started["task_id"])
        self.db.query(FolderCell).filter(FolderCell.cell_id == self.a.id).delete()  # A leaves the shared folder
        self.db.commit()
        # Not reachable any more as a whole: only the use through B's own folder stays visible.
        mcp_access.update_settings(self.db, scope_mode="folders", folder_ids=[shared.id])
        self.db.commit()
        used = mcp_tools.call_tool(
            self.db, "check_continuation", dict(cell_id=self.a.id, from_cell_id=self.b.id), "client-a", None, client_id="client-a"
        )
        self.assertNotIn("Mixed task", dump(used))

    def test_a_folder_reference_does_not_block_and_is_reported_by_name_or_counted(self):
        shelf, other = Folder(name="Shelf"), Folder(name="Elsewhere")
        self.db.add_all([shelf, other])
        self.db.flush()
        self.db.add_all([FolderCell(folder_id=shelf.id, cell_id=self.b.id), FolderCell(folder_id=other.id, cell_id=self.b.id),
                         FolderCell(folder_id=shelf.id, cell_id=self.a.id)])
        self.db.commit()
        mcp_access.update_settings(self.db, scope_mode="folders", folder_ids=[shelf.id])
        self.db.commit()
        self.share(hide_names=True)
        view = structured(call(self.db, "check_continuation", cell_id=self.a.id, from_cell_id=self.b.id))
        self.assertEqual(view["used_by"], [])
        self.assertTrue(view["can_merge"])
        self.assertEqual(view["removed_from_folders"], ["Shelf"])
        self.assertEqual(view["other_folders_not_visible"], 1)
        self.assertNotIn("Elsewhere", dump(view))
        merged = structured(call(self.db, "merge_continuation_cell", cell_id=self.a.id, from_cell_id=self.b.id))
        self.assertEqual(merged["removed_from_folders"], ["Shelf"])
        self.assertEqual(self.db.query(FolderCell).filter(FolderCell.cell_id == self.b.id).count(), 0)
        self.assertIsNone(self.db.get(Cell, self.b.id))

    def test_entries_that_are_not_kept_are_information_only(self):
        for cell, value in ((self.a, "4.3"), (self.b, "4.2")):
            self.db.add(CellMetadata(cell_id=cell.id, key="charge_cutoff_v", value=value))
            self.db.add(CellMetadata(cell_id=cell.id, key="technique", value="same"))
        self.db.commit()
        preview = cell_merge.preview(self.db, self.a.id, self.b.id)
        self.assertEqual([e["key"] for e in preview["entries_not_kept"]], ["charge_cutoff_v"])
        self.assertTrue(preview["can_merge"])
        view = structured(call(self.db, "check_continuation", cell_id=self.a.id, from_cell_id=self.b.id))
        self.assertEqual(view["entries_not_kept"], 1)
        self.assertNotIn("4.2", dump(view))
        merged = structured(call(self.db, "merge_continuation_cell", cell_id=self.a.id, from_cell_id=self.b.id))
        self.assertEqual(merged["entries_not_kept"], 1)

    def test_a_failure_after_the_commit_is_reported_as_done(self):
        with mock.patch.object(files_router, "_post_commit_source_invalidation", side_effect=RuntimeError("invalidation broke")):
            result = call(self.db, "merge_continuation_cell", cell_id=self.a.id, from_cell_id=self.b.id)
        data = structured(result)
        self.assertIn("caches will refresh", data["note"])
        self.db.expire_all()
        self.assertIsNone(self.db.get(Cell, self.b.id))
        self.assertEqual(len(self.source_of(self.a)), 2)
        self.assertEqual(self.db.query(ActivityEvent).filter_by(action="cell_merged").count(), 1)
        from app.services import mcp_changes

        self.assertTrue(mcp_changes.describe("merge_continuation_cell", {"cell_id": self.a.id, "from_cell_id": self.b.id}, data))

    def test_the_apps_confirm_request_must_name_every_finding_it_showed(self):
        from fastapi import HTTPException

        self.source_of(self.b)[0].nominal_capacity_mah = 3.5
        self.db.commit()
        preview = files_router.preview_cell_merge(self.a.id, self.b.id, self.db)
        ids = [f["id"] for f in preview["confirmation_findings"]]
        self.assertTrue(ids)
        with self.assertRaises(HTTPException) as caught:
            files_router.merge_cell_from(
                self.a.id, self.b.id,
                files_router.MergeCellRequest(accept_findings=["nominal_capacity_mismatch"], confirmed_finding_ids=[]),
                self.db,
            )
        self.assertEqual(caught.exception.status_code, 409)
        self.assertEqual(caught.exception.detail["code"], "findings_changed")
        self.assertIsNotNone(self.db.get(Cell, self.b.id))
        done = files_router.merge_cell_from(
            self.a.id, self.b.id,
            files_router.MergeCellRequest(accept_findings=["nominal_capacity_mismatch"], confirmed_finding_ids=ids),
            self.db,
        )
        self.assertEqual(done["removed_cell"]["id"], self.b.id)

    def test_inspect_sample_returns_no_header_summary_key_as_user_metadata(self):
        for key, value in (("channel", "CH-4"), ("start_time", "2026-01-01"), ("Project", "Apollo")):
            self.db.add(CellMetadata(cell_id=self.a.id, key=key, value=value))
        self.db.commit()
        self.share(user_metadata=True)
        entries = structured(call(self.db, "inspect_sample", kind="cell", id=self.a.id))["user_metadata"]
        self.assertEqual(entries, {"Project": "Apollo"})


# ----------------------------------------------------------------------------- 5: approval cards


class ApprovalCardTests(base.ContinuationBase):
    def make_finding(self):
        self.source_of(self.b)[0].nominal_capacity_mah = 3.5
        self.db.commit()

    def test_accepted_findings_always_ask_even_when_the_category_allows(self):
        self.make_finding()
        mcp_connector.set_connector(self.db, policies={"change": "allow"})
        args = dict(cell_id=self.a.id, from_cell_id=self.b.id, accept_findings=["nominal_capacity_mismatch"])
        result, asked = base.ask(self.db, "merge_continuation_cell", "deny", **args)
        self.assertEqual(len(asked.asked), 1)  # asked in the client although the category allows
        question = asked.asked[0]
        self.assertTrue(question["once_only"])
        lines = question["consequences"]
        accepted = chr(10).join(lines[: len(asked.approvals[0].accepted)])  # its own list, first and never cut
        self.assertEqual(lines[0], "Findings the assistant accepts on your behalf:")
        self.assertRegex(accepted, r"(?m)^  - .*apacity")  # the finding's own message, indented
        self.assertNotIn("accepts on your behalf", chr(10).join(asked.approvals[0].details))
        self.assertIn("The scientist declined (answered in this AI client's question)", error_text(result))
        self.assertIsNotNone(self.db.get(Cell, self.b.id))
        self.assertEqual(mcp_approvals._approvals, {})  # nothing is left waiting

    def test_a_call_without_accepted_findings_runs_at_once_when_the_category_allows(self):
        mcp_connector.set_connector(self.db, policies={"change": "allow"})
        result, asked = base.ask(self.db, "merge_continuation_cell", cell_id=self.a.id, from_cell_id=self.b.id)
        structured(result)
        self.assertEqual(asked.asked, [])
        self.assertIsNone(self.db.get(Cell, self.b.id))

    def test_off_still_refuses_a_call_with_accepted_findings(self):
        self.make_finding()
        mcp_connector.set_connector(self.db, policies={"change": "off"})
        result, asked = base.ask(self.db, "merge_continuation_cell", "once", cell_id=self.a.id, from_cell_id=self.b.id,
                                 accept_findings=["nominal_capacity_mismatch"])
        self.assertIn("off", error_text(result).lower())
        self.assertEqual(asked.asked, [])
        self.assertIsNotNone(self.db.get(Cell, self.b.id))

    def test_the_agreement_for_a_session_does_not_cover_accepted_findings(self):
        self.make_finding()
        mcp_connector.set_connector(self.db, policies={"change": "ask"})
        args = dict(cell_id=self.a.id, from_cell_id=self.b.id, accept_findings=["nominal_capacity_mismatch"])
        # A question with accepted findings offers only once or deny: "this category for the session" is refused.
        result, asked = base.ask(self.db, "merge_continuation_cell", "category", **args)
        self.assertTrue(asked.asked[0]["once_only"])
        self.assertEqual([type(e) for e in asked.errors], [ValueError])
        base.unanswered(result)
        self.assertIsNotNone(self.db.get(Cell, self.b.id))
        # Even with the category granted to the session, a call that accepts findings asks again.
        session = mcp_sessions.touch(None, "Codex")
        mcp_sessions.grant(session.id, "change")
        self.assertTrue(session.covers("change"))
        result, asked = base.ask(self.db, "merge_continuation_cell", "once", **args)
        self.assertEqual(len(asked.asked), 1)
        done = structured(result)
        self.assertEqual(done["cell_id"], self.a.id)

    def test_the_reorder_card_lists_the_accepted_finding_text(self):
        from app.services import mcp_sources

        lines = mcp_sources.accepted_lines(
            [{"id": "1", "code": "gap", "severity": "confirmation", "message": "There is a gap of 3 days between A.ndax and B.ndax."}],
            ["gap", "unknown_code"],
        )
        self.assertEqual(lines[0], "Findings the assistant accepts on your behalf:")
        self.assertIn("  - There is a gap of 3 days between A.ndax and B.ndax.", lines)
        self.assertTrue(any("unknown_code" in line and "no current finding" in line for line in lines))
        self.assertIn("not known", mcp_sources.accepted_lines(None, ["gap"])[1])

    def test_a_long_card_ends_with_a_count_and_lines_keep_their_indentation(self):
        spec = SimpleNamespace(name="x", details=lambda db, args: [f"  line {i}" for i in range(100)])
        lines = mcp_tools._details(self.db, spec, object())
        self.assertEqual(len(lines), 80)
        self.assertEqual(lines[0], "  line 0")
        self.assertEqual(lines[-1], "… and 21 more")
        self.assertEqual(mcp_tools._detail_line("   a    b   "), "   a b")
        self.assertTrue(mcp_tools._detail_line("x" * 1000).endswith("…"))
        self.assertEqual(len(mcp_tools._details(self.db, SimpleNamespace(name="x", details=lambda db, a: ["one"] * 80), object())), 80)


if __name__ == "__main__":
    unittest.main()
