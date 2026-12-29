"""MCP source tools end to end with real files (Spec 126.17, independent review 1).

The golden Neware sources are copied into a disposable folder whose name contains spaces and the
real import inspection, registration job, continuation analysis, attach, reorder and merge run
against a throw-away SQLite library. Only the background cache hand-off is replaced; caches are
built directly. Nothing here touches a real library, a real AI client configuration or a running
CellXplorer.
"""

import json
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
# The runner's per-module data folder when there is one: a deep checkout's
# .test-cellxplorer is too long for these tests' cache paths on Windows.
TEST_ROOT = Path(os.environ.setdefault("CELLXPLORER_DATA", str(ROOT / ".test-cellxplorer")))
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT))

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.models import ActivityEvent, Analysis, Base, Cell, ImportSubmission, Folder, FolderCell, ReplicateGroup, ReplicateGroupCell, SourceFile
from tests.db_template import copy_schema  # noqa: E402
from app.routers import files as files_router
from app.services import (
    analysis_updates,
    background_jobs,
    cache,
    mcp_access,
    mcp_approvals,
    mcp_calls,
    mcp_changes,
    mcp_connector,
    mcp_file_inspect,
    mcp_sources,
    mcp_tasks,
    mcp_tools,
)
from app.services.filesystem_cleanup import remove_tree
from tests import cache_assets  # noqa: E402
from tests.mcp_client_answer import ClientAnswers, client_call

GOLDEN = ROOT / "tests" / "fixtures" / "golden_analysis" / "sources"
COPIES = {
    "cell one.ndax": "cycles_time_steps.ndax",
    "cell two.ndax": "dcir_source.ndax",
    "cell three.ndax": "chargeability_source.ndax",
    "cell three copy.ndax": "rate_capability_source.ndax",  # identical bytes to "cell three.ndax"
}


def call(db, tool, /, **arguments):
    return mcp_tools.call_tool(db, tool, arguments)


def call_asking(db, tool, /, **arguments):
    """A call that must ask (it carries accepted findings): the scientist allows it once in the client's question."""
    with ClientAnswers("once"):
        return client_call(db, tool, arguments)


def ask(db, tool, answer=None, /, **arguments):
    """The call from a client that asks; the scientist answers ``answer`` (None: leaves it open).

    ``(result, asked, approvals)``: the client's questions and the approvals stored on the server for them.
    """
    approvals = []

    def answering(event):
        approvals.append(mcp_approvals._approvals[event["approval_id"]])
        return answer(event) if callable(answer) else answer

    with mock.patch("app.services.mcp_approvals.WAIT_SECONDS", 0.01), ClientAnswers(answering) as answers:
        result = client_call(db, tool, arguments)
    return result, answers.asked, approvals


def structured(result):
    assert not result.get("isError"), result
    return result["structuredContent"]


def error_text(result):
    assert result["isError"], result
    return result["content"][0]["text"]


class Env:
    """A disposable library on disk with the golden files in a folder whose name has spaces."""

    def __init__(self, test: unittest.TestCase):
        TEST_ROOT.mkdir(parents=True, exist_ok=True)
        self.root = Path(tempfile.mkdtemp(prefix="e", dir=TEST_ROOT))
        test.addCleanup(lambda: remove_tree(self.root, ignore_errors=True))
        self.src = self.root / "my data"
        self.src.mkdir()
        for name, golden in COPIES.items():
            shutil.copy(GOLDEN / golden, self.src / name)
        self.engine = create_engine(f"sqlite:///{(self.root / 'e.db').as_posix()}", connect_args={"check_same_thread": False})
        copy_schema(self.engine, Base.metadata)
        test.addCleanup(self.engine.dispose)
        self.factory = sessionmaker(bind=self.engine, autoflush=False, expire_on_commit=False)
        self.db = self.factory()
        test.addCleanup(self.db.close)
        self.jobs = threading.Condition()
        update = background_jobs.update_job

        def observe(job_id, **values):
            update(job_id, **values)
            if values.get("status") in {"completed", "failed"}:
                with self.jobs:
                    self.jobs.notify_all()

        for patcher in (
            mock.patch.object(background_jobs, "update_job", observe),
            mock.patch.object(cache, "CACHE_DIR", self.root / "cache"),
            mock.patch.object(files_router, "SessionLocal", side_effect=self.factory),
            mock.patch.object(
                files_router, "start_import_cache_jobs",
                return_value={"queued": True, "count": 0, "job_id": 99, "status": "running"},
            ),
        ):
            patcher.start()
            test.addCleanup(patcher.stop)
        mcp_connector.set_connector(self.db, enabled=True, policies={"work": "allow", "create": "allow", "change": "allow"})

    def path(self, name: str) -> str:
        return str(self.src / name)

    def wait(self, result: dict) -> dict:
        job_id = structured(result)["job_id"]

        def terminal():
            job = background_jobs.get_job(job_id)
            if not job or job["status"] not in ("completed", "failed"):
                return None
            # "completed" is shown once the Cells are saved; the submission row follows, then this mark.
            return job if job["status"] == "failed" or job["cache_handoff_complete"] else None

        with self.jobs:
            job = self.jobs.wait_for(terminal, timeout=30)
        if not job:
            raise AssertionError("the import did not finish")
        assert job["status"] == "completed", job
        return job

    def prepare(self, *names):
        """Let the app prepare the sources the way an AI client does: check them as a new chain until ready."""
        paths = [self.path(n) for n in names]
        if not paths:
            return None
        for _ in range(600):
            view = structured(mcp_tools.call_tool(self.db, "check_continuation", {"paths": paths}))
            if view["ready"]:
                return view
            time.sleep(0.1)
        raise AssertionError("the sources were not prepared")

    def import_cells(self, cells, **extra):
        self.prepare(*{Path(f).name for entry in cells for f in entry["files"] if len(entry["files"]) > 1})
        result = call(self.db, "import_cells", cells=cells, **extra)
        job = self.wait(result)
        self.db.expire_all()
        for source in self.db.query(SourceFile).all():
            # Prepare the same source cache once for the workers in this run.
            cache_assets.build_source(cache, source.hash, source.path)
        return job

    def cell_id(self, name: str) -> int:
        return self.db.query(Cell).filter(Cell.name == name).one().id

    def source_names(self, cell_name: str) -> list[str]:
        cell = self.db.query(Cell).filter(Cell.name == cell_name).one()
        return [link.file.filename for link in sorted(cell.tests[0].file_links, key=lambda l: l.position)]


class EndToEndBase(unittest.TestCase):
    def setUp(self):
        for module in (mcp_approvals, mcp_tasks, mcp_changes):
            module.reset_for_tests()
            self.addCleanup(module.reset_for_tests)
        mcp_file_inspect.reset_for_tests()
        self.addCleanup(mcp_file_inspect.reset_for_tests)
        background_jobs.clear_jobs()
        self.addCleanup(background_jobs.clear_jobs)
        self.env = Env(self)
        self.db = self.env.db
        self.addCleanup(lambda: mcp_access.update_settings(self.db, scope_mode="library", hide_names=False, share={"paths": False}))


class ImportTests(EndToEndBase):
    def test_single_and_multi_file_import_then_retry_after_completion(self):
        env = self.env
        cells = [
            {"name": "Single", "files": [env.path("cell one.ndax")]},
            {"name": "Chained", "files": [env.path("cell three.ndax"), env.path("cell two.ndax")]},  # given out of order
        ]
        env.prepare("cell two.ndax", "cell three.ndax")
        first = call(self.db, "import_cells", cells=cells, request_id="e2e-import-1")
        job = env.wait(first)
        self.assertEqual(len(job["created_cell_ids"]), 2)
        self.db.expire_all()
        self.assertEqual(env.source_names("Single"), ["cell one.ndax"])
        self.assertEqual(env.source_names("Chained"), ["cell two.ndax", "cell three.ndax"])  # the app's suggested order
        before = self.db.query(Cell).count()
        # The same request once the import is finished: its job at once, nothing planned or read again.
        with mock.patch.object(files_router, "inspect_import_paths", side_effect=AssertionError("no file is read again")):
            again = structured(call(self.db, "import_cells", cells=cells, request_id="e2e-import-1"))
        self.assertTrue(again["already_started"])
        self.assertEqual(again["job_id"], structured(first)["job_id"])
        self.assertEqual(self.db.query(Cell).count(), before)
        # The same request_id for different arguments is not an answer to the first import.
        different = call(self.db, "import_cells", cells=cells[:1], request_id="e2e-import-1")
        self.assertIn("different import", error_text(different))
        self.assertEqual(structured(call(self.db, "get_import_job", request_id="e2e-import-1"))["status"], "completed")
        # Through the real import there is exactly one cell of each name after the two calls.
        self.assertEqual(self.db.query(Cell).filter(Cell.name == "Single").count(), 1)
        self.assertEqual(self.db.query(Cell).filter(Cell.name == "Chained").count(), 1)

    def test_imports_and_request_ids_belong_to_one_client_and_survive_a_restart(self):
        env = self.env
        cells = [{"name": "Single", "files": [env.path("cell one.ndax")]}]

        def as_client(client, tool, **arguments):
            return mcp_tools.call_tool(self.db, tool, arguments, client, None, client_id=client)

        first = as_client("client-a", "import_cells", cells=cells, request_id="shared-id")
        job = env.wait(first)
        job_id = structured(first)["job_id"]
        token = self.db.query(ImportSubmission).one().token
        self.assertRegex(token, r"^mcp-[0-9a-f]{12}-[0-9a-f]{32}-[0-9a-f]{16}$")
        # Another client reads neither the job nor the request_id of the first.
        self.assertIn("No such import job", error_text(as_client("client-b", "get_import_job", job_id=job_id)))
        self.assertIn("No such import job", error_text(as_client("client-b", "get_import_job", request_id="shared-id")))
        self.assertEqual(structured(as_client("client-a", "get_import_job", job_id=job_id))["status"], "completed")
        # After a restart (no live jobs left) the request_id is still bound to its arguments.
        background_jobs.clear_jobs()
        different = as_client("client-a", "import_cells", cells=[{"name": "Other", "files": [env.path("cell two.ndax")]}], request_id="shared-id")
        self.assertIn("different import", error_text(different))
        self.assertEqual(self.db.query(Cell).filter(Cell.name == "Other").count(), 0)
        again = structured(as_client("client-a", "import_cells", cells=cells, request_id="shared-id"))
        self.assertTrue(again["already_started"])
        self.assertIsNone(again["job_id"])  # no live job: the answer comes from the stored submission
        self.assertEqual(again["status"], "completed")
        self.assertEqual(self.db.query(Cell).filter(Cell.name == "Single").count(), 1)
        self.assertEqual(job["status"], "completed")

    def test_a_reused_job_id_after_a_restart_is_not_taken_for_the_submission_job(self):
        env = self.env
        cells = [{"name": "Single", "files": [env.path("cell one.ndax")]}]
        first = call(self.db, "import_cells", cells=cells, request_id="reuse-id")
        env.wait(first)
        job_id = structured(first)["job_id"]
        background_jobs.clear_jobs()  # a restart: the counter starts again, so the next job gets the same number
        other = background_jobs.create_job(
            kind="import_register", title="t", description="d", total=1, items=[{"id": "0", "label": "x"}], token="somebody-else"
        )
        self.assertEqual(other, job_id)
        again = structured(call(self.db, "import_cells", cells=cells, request_id="reuse-id"))
        self.assertTrue(again["already_started"])
        self.assertIsNone(again["job_id"])
        self.assertEqual(again["status"], "completed")
        self.assertEqual(structured(call(self.db, "get_import_job", request_id="reuse-id"))["status"], "completed")

    def test_a_repeated_call_still_asks_and_its_card_says_it_only_reports(self):
        env = self.env
        cells = [{"name": "Single", "files": [env.path("cell one.ndax")]}]
        env.wait(call(self.db, "import_cells", cells=cells, request_id="e2e-repeat"))
        mcp_connector.set_connector(self.db, policies={"create": "ask"})
        result, asked, approvals = ask(self.db, "import_cells", cells=cells, request_id="e2e-repeat")
        self.assertEqual(result["structuredContent"]["state"], "unanswered")
        self.assertEqual(len(asked), 1)  # it still asks in the client
        for lines in (approvals[0].details, asked[0]["consequences"]):  # stored, and in the client's question
            text = " ".join(lines)
            self.assertIn("already started", text)
            self.assertIn("only reports", text)

    def test_only_imports_started_by_an_ai_client_are_readable(self):
        job_id = background_jobs.create_job(
            kind="import_register", title="t", description="d", total=1, items=[{"id": "0", "label": "x"}], token="app-token"
        )
        self.assertIn("No such import job", error_text(call(self.db, "get_import_job", job_id=job_id)))

    def test_a_duplicate_names_its_owner_or_only_counts_it_out_of_reach(self):
        env = self.env
        env.import_cells([{"name": "Three", "files": [env.path("cell three.ndax")]}])
        copy = env.path("cell three copy.ndax")
        mcp_connector.set_connector(self.db, policies={"create": "ask"})
        call(self.db, "check_files", paths=[copy])  # reading it first lets the refusal come before the approval
        result, asked, _ = ask(self.db, "import_cells", cells=[{"name": "Fresh", "files": [copy]}])
        self.assertIn("already in the library, in cell 'Three'", error_text(result))
        self.assertEqual(asked, [])  # refused before the client was asked
        # Reach: with only another folder in scope the owner is neither named nor identifiable.
        folder = Folder(name="Mine")
        self.db.add(folder)
        self.db.commit()
        mcp_access.update_settings(self.db, scope_mode="folders", folder_ids=[folder.id])
        self.db.commit()
        hidden_result, asked, _ = ask(self.db, "import_cells", cells=[{"name": "Fresh", "files": [copy]}])
        hidden = error_text(hidden_result)
        self.assertEqual(asked, [])
        self.assertNotIn("Three", hidden)
        self.assertIn("cells the assistant cannot see", hidden)
        row = structured(call(self.db, "check_files", paths=[copy]))["files"][0]
        self.assertEqual(row["already_imported"], {"id": None, "name": None})
        self.assertIn("cannot see", row["imported_note"])  # the search says the same in its own words


class ContinuationTests(EndToEndBase):
    def setUp(self):
        super().setUp()
        self.env.import_cells(
            [{"name": "One", "files": [self.env.path("cell one.ndax")]}, {"name": "Two", "files": [self.env.path("cell two.ndax")]}]
        )
        self.one = self.env.cell_id("One")

    def test_attach_and_reorder_with_the_apps_own_confirmation_findings(self):
        env = self.env
        source = self.db.query(SourceFile).filter(SourceFile.filename == "cell one.ndax").one()
        source.nominal_capacity_mah = 25.0  # the app's own check compares the nominal capacity of the sources
        self.db.commit()
        three = env.path("cell three.ndax")
        env.prepare("cell three.ndax")
        view = structured(call(self.db, "check_continuation", cell_id=self.one, paths=[three]))
        self.assertEqual([f["code"] for f in view["needs_confirmation"]], ["nominal_capacity_mismatch"])
        refused = call(self.db, "attach_continuation", cell_id=self.one, files=[three])
        self.assertIn("accept_findings", error_text(refused))
        attached = structured(call_asking(self.db, "attach_continuation", cell_id=self.one, files=[three], accept_findings=["nominal_capacity_mismatch"]))
        ids = [s["source_id"] for s in attached["sources"]]
        self.assertEqual(len(ids), 2)
        # Reversed order raises the app's own order_reversed finding too: both must be accepted.
        refused = error_text(call(self.db, "reorder_sources", cell_id=self.one, source_ids=ids[::-1], accept_findings=["nominal_capacity_mismatch"]))
        self.assertIn("order_reversed", refused)
        done = structured(
            call_asking(self.db, "reorder_sources", cell_id=self.one, source_ids=ids[::-1],
                        accept_findings=["nominal_capacity_mismatch", "order_reversed"])
        )
        self.assertEqual([s["source_id"] for s in done["sources"]], ids[::-1])
        self.db.expire_all()
        self.assertEqual(env.source_names("One"), ["cell three.ndax", "cell one.ndax"])

    def test_real_findings_must_be_checked_first_and_cannot_change_between_card_and_handler(self):
        env = self.env
        source = self.db.query(SourceFile).filter(SourceFile.filename == "cell one.ndax").one()
        source.nominal_capacity_mah = 25.0
        self.db.commit()
        three = env.path("cell three.ndax")
        env.prepare("cell three.ndax")
        mcp_file_inspect.reset_for_tests()  # nothing was checked yet
        accept = ["nominal_capacity_mismatch"]
        refused, asked, _ = ask(self.db, "attach_continuation", "once", cell_id=self.one, files=[three], accept_findings=accept)
        self.assertIn("check_continuation or check_files first", error_text(refused))
        self.assertEqual(asked, [])  # refused before the client was asked
        structured(call(self.db, "check_continuation", cell_id=self.one, paths=[three]))
        real = files_router.inspect_cell_continuation_sources

        def reworded(*args, **kwargs):  # the same real chain, whose finding now says something else
            analysis = real(*args, **kwargs)
            return {**analysis, "findings": [dict(f, message=f["message"] + " Check the capacity again.") for f in analysis["findings"]]}

        rewording = mock.patch.object(files_router, "inspect_cell_continuation_sources", side_effect=reworded)
        self.addCleanup(rewording.stop)

        def allow_then_reword(event):  # the finding changes after the scientist saw it and before the handler runs
            rewording.start()
            return "once"

        result, asked, _ = ask(self.db, "attach_continuation", allow_then_reword, cell_id=self.one, files=[three], accept_findings=accept)
        rewording.stop()
        self.assertEqual(len(asked), 1)
        # The client's question lists the real message the scientist accepts.
        self.assertTrue(any("differs by more than 5%" in line for line in asked[0]["consequences"]))
        self.assertFalse(any(str(env.src) in line for line in asked[0]["consequences"]))  # no folder path
        self.assertIn("findings changed", error_text(result))
        self.db.expire_all()
        self.assertEqual(env.source_names("One"), ["cell one.ndax"])

    def test_hidden_names_replace_file_names_in_finding_text(self):
        three = self.env.path("cell three.ndax")
        self.env.prepare("cell three.ndax")
        mcp_access.update_settings(self.db, hide_names=True)
        self.db.commit()
        view = structured(call(self.db, "check_continuation", cell_id=self.one, paths=[three]))
        text = json.dumps(view)
        for real in ("cell one.ndax", "cell three.ndax", "my data"):
            self.assertNotIn(real, text)
        label = lambda path: f"File {mcp_file_inspect.make_ref(path)[2:14]}.ndax"  # the file's own id, in every tool
        self.assertIn(label(three), text)
        self.assertIn("Source 1.ndax", text)
        two = self.env.path("cell two.ndax")
        files = structured(call(self.db, "check_files", paths=[three, two]))["files"]
        self.assertEqual([f["filename"] for f in files], [label(three), label(two)])
        # The same file keeps its label whatever else is in the call.
        again = structured(call(self.db, "check_files", paths=[two]))["files"]
        self.assertEqual(again[0]["filename"], label(two))
        # With paths shared the real names are part of the path anyway.
        mcp_access.update_settings(self.db, share={"paths": True})
        self.db.commit()
        shared = structured(call(self.db, "check_files", paths=[three]))["files"][0]
        self.assertEqual(shared["path"], three)

    def test_paths_with_spaces_and_forward_slashes(self):
        env = self.env
        forward = env.src.as_posix() + "/cell three.ndax"
        upper = env.path("CELL THREE.ndax")  # the same file, written another way
        data = structured(call(self.db, "check_files", paths=[forward, env.path("cell three.ndax"), upper]))
        self.assertEqual(data["readable"], 1)
        self.assertEqual(len(data["files"]), 1)
        # The path is never left in a message, spaces or not.
        with mock.patch.object(files_router, "inspect_import_paths", side_effect=files_router.HTTPException(409, f"Broken at {env.src}\\cell three.ndax")):
            mcp_file_inspect.reset_for_tests()
            text = error_text(call(self.db, "check_files", paths=[env.path("cell three.ndax")]))
        self.assertNotIn("my data", text)
        self.assertNotIn(str(env.root), text)

    def test_unknown_paths_in_text_become_a_generic_message(self):
        mcp_file_inspect.reset_call_context()
        mcp_file_inspect.note_path("C:\\Lab data\\run 1\\cell.ndax")
        self.assertEqual(mcp_sources.clean_text("Cannot read c:/lab data/run 1/cell.ndax: truncated"), "Cannot read cell.ndax: truncated")
        generic = mcp_sources.clean_text("Cannot read D:\\Other place\\x.ndax", "some_code")
        self.assertNotIn("Other place", generic)
        self.assertIn("some_code", generic)
        self.assertNotIn("share", mcp_sources.clean_text("Cannot read \\\\server\\share\\x.ndax").lower())

    def test_merge_keeps_sources_and_caches_and_records_the_update(self):
        env = self.env
        env.import_cells([{"name": "Three", "files": [env.path("cell three.ndax")]}])
        three = env.cell_id("Three")
        self.db.add(Analysis(title="Study", spec={"selection": {"entries": [{"kind": "cell", "ref_id": self.one}]}, "saved_plots": []}))
        self.db.commit()
        hashes = {s.filename: s.hash for s in self.db.query(SourceFile).all()}
        cache_before = sorted(str(p.relative_to(env.root)) for p in (env.root / "cache").rglob("*"))
        data = structured(call(self.db, "merge_continuation_cell", cell_id=self.one, from_cell_id=three))
        self.assertEqual(data["removed_cell"]["name"], "Three")
        self.db.expire_all()
        self.assertEqual(env.source_names("One"), ["cell one.ndax", "cell three.ndax"])
        self.assertIsNone(self.db.get(Cell, three))
        self.assertEqual({s.filename: s.hash for s in self.db.query(SourceFile).all()}, hashes)  # no row or hash changed
        self.assertEqual(sorted(str(p.relative_to(env.root)) for p in (env.root / "cache").rglob("*")), cache_before)  # nothing parsed again
        updates = analysis_updates.list_analysis_updates(self.db)
        self.assertTrue(updates and any(item["title"] == "Study" for item in updates[0]["analyses"]), updates)
        event = self.db.query(ActivityEvent).filter_by(action="cell_merged").one()
        self.assertTrue(event.message.startswith("An AI client merged"))
        self.assertTrue(any("merged cell 'Three'" in e["text"] for e in mcp_changes.since(0)))

    def test_merge_refusal_names_uses_in_reach_and_counts_those_outside(self):
        env = self.env
        two = env.cell_id("Two")
        analysis = Analysis(title="Secret study", spec={"selection": {"entries": [{"kind": "cell", "ref_id": two}]}, "saved_plots": []})
        group = ReplicateGroup(name="Secret group")
        self.db.add_all([analysis, group])
        self.db.flush()
        self.db.add(ReplicateGroupCell(group_id=group.id, cell_id=two))
        folder = Folder(name="Mine")
        self.db.add(folder)
        self.db.flush()
        self.db.add_all([FolderCell(folder_id=folder.id, cell_id=self.one), FolderCell(folder_id=folder.id, cell_id=two)])
        self.db.commit()
        text = error_text(call(self.db, "merge_continuation_cell", cell_id=self.one, from_cell_id=two))
        self.assertIn("Secret study", text)
        self.assertIn("Secret group", text)
        mcp_access.update_settings(self.db, scope_mode="folders", folder_ids=[folder.id])
        self.db.commit()
        hidden = error_text(call(self.db, "merge_continuation_cell", cell_id=self.one, from_cell_id=two))
        self.assertNotIn("Secret", hidden)
        self.assertIn("other uses the assistant cannot see", hidden)
        view = structured(call(self.db, "check_continuation", cell_id=self.one, from_cell_id=two))
        self.assertNotIn("Secret", json.dumps(view))
        self.assertGreaterEqual(view["other_uses_not_visible"], 2)

    def test_merge_edge_cases_status_open_task_and_user_values(self):
        env = self.env
        env.import_cells([{"name": "Three", "files": [env.path("cell three.ndax")]}])
        three = env.cell_id("Three")
        one = self.db.get(Cell, self.one)
        other = self.db.get(Cell, three)
        # An entry the import wrote from the header is not the user's; one the user changed is.
        from app.models import CellMetadata

        channel = next(e for e in other.metadata_entries if e.key == "channel")
        self.assertEqual(structured(call(self.db, "check_continuation", cell_id=self.one, from_cell_id=three))["can_merge"], True)
        channel.value = "my own channel"
        self.db.commit()
        view = structured(call(self.db, "check_continuation", cell_id=self.one, from_cell_id=three))
        self.assertFalse(view["can_merge"])
        self.assertIn("user metadata", json.dumps(view["used_by"]))
        channel.value = next(s.channel for s in self.db.query(SourceFile).filter(SourceFile.filename == "cell three.ndax"))
        self.db.commit()
        # An open AI task whose samples include the cell is a use.
        with mock.patch.object(mcp_tasks, "open_tasks_using", return_value=[{"task_id": "t1", "title": "Plot three", "client_name": "x", "owned": True, "samples": []}]):
            self.assertIn("Plot three", json.dumps(structured(call(self.db, "check_continuation", cell_id=self.one, from_cell_id=three))["used_by"]))
        # An active last source makes the merged cell active again; the preview says so.
        one.cycling_status, other.cycling_status = "complete", "active"
        self.db.commit()
        view = structured(call(self.db, "check_continuation", cell_id=self.one, from_cell_id=three))
        self.assertIn("becomes active", view["status_change"])
        structured(call(self.db, "merge_continuation_cell", cell_id=self.one, from_cell_id=three))
        self.db.expire_all()
        self.assertEqual(self.db.get(Cell, self.one).cycling_status, "active")


class ApprovalAndPrecheckTests(EndToEndBase):
    def test_nothing_is_read_before_the_approval_and_details_stay_in_the_app(self):
        env = self.env
        one = env.path("cell one.ndax")
        mcp_connector.set_connector(self.db, policies={"create": "ask"})
        unc = "\\\\nas.example\\lab share\\run.ndax"
        from app.services import import_search_index
        from tests.test_import_search import config as index_config

        import_search_index.save_config(self.db, index_config("\\\\nas.example\\lab share"))  # a folder the scientist chose
        with mock.patch.object(files_router, "inspect_import_paths", side_effect=AssertionError("a file was read")), \
                mock.patch.object(Path, "is_file", autospec=True, side_effect=lambda p: False if str(p).startswith("\\\\") and (_ for _ in ()).throw(AssertionError("network path touched")) else Path.exists(p)):
            result, asked, approvals = ask(self.db, "import_cells", cells=[{"name": "Fresh", "files": [one, unc]}])
        # The client was asked; nothing was hashed or parsed to get there.
        self.assertEqual(result["structuredContent"]["state"], "unanswered")
        self.assertEqual(len(asked), 1)
        details = "\n".join(approvals[0].details)
        self.assertIn(one, details)  # the real path, kept on the server only
        self.assertIn(unc, details)
        sent = "\n".join([asked[0]["summary"], *asked[0].get("consequences", [])])
        for folder in (str(env.src), "my data", "nas.example", "lab share"):
            self.assertNotIn(folder, sent)  # never a folder path in the client's question
            self.assertNotIn(folder, json.dumps(result))
        self.assertNotIn(env.src.name, approvals[0].summary)

    def test_the_clients_own_prompt_never_gets_the_detail_lines(self):
        one = self.env.path("cell one.ndax")
        mcp_connector.set_connector(self.db, policies={"create": "ask"})
        mcp_calls.reset_for_tests()
        call_result, events, approvals = ask(self.db, "import_cells", cells=[{"name": "Fresh", "files": [one]}])
        self.assertTrue(call_result["isError"])
        self.assertTrue(events)  # the client was asked, with what it may see
        for event in events:
            text = "\n".join([json.dumps(event), event["summary"], *event.get("consequences", [])])
            for forbidden in ("details", "findings", "my data", str(self.env.src), one):
                self.assertNotIn(forbidden, text)
        self.assertTrue(approvals[0].details)  # the detail lines stay on the server
        self.assertTrue(any(one in line for line in approvals[0].details))

    def test_a_new_index_folder_on_a_network_path_is_not_looked_at_before_approval(self):
        from app.services import mcp_index_tools

        args = mcp_index_tools.AddIndexFolderInput(path="\\\\nas.example\\lab share")
        with mock.patch.object(Path, "is_dir", side_effect=AssertionError("network path touched")):
            mcp_index_tools._precheck_add_folder(self.db, args)  # no error, nothing touched
        with self.assertRaises(mcp_index_tools.ToolInputError):  # the handler does look, after the approval
            mcp_index_tools._precheck_add_folder(self.db, args, before_approval=False)


class CycleValueParityTests(EndToEndBase):
    def values(self, env, cell_name):
        cell_id = env.cell_id(cell_name)
        data = structured(
            call(env.db, "get_cycle_values", samples=[{"kind": "cell", "id": cell_id}], settings={"quantity": "discharge_capacity"})
        )
        return json.dumps(data["samples"][0], sort_keys=True)

    def test_merged_cycle_values_equal_a_cell_imported_from_both_files(self):
        def finish_mocked_import(target):
            # Only the parity check consumes scientific rows. Complete the
            # mocked worker transition here after its real caches exist.
            for source in target.db.query(SourceFile).filter_by(parse_status="parsing"):
                source.parser_version = cache.parsing.parser_identity(source.path)
                self.assertTrue(cache.raw_path(source.hash, source.parser_version).is_file())
                source.parse_status = "parsed"
            target.db.commit()

        env = self.env
        env.import_cells(
            [{"name": "A", "files": [env.path("cell one.ndax")]}, {"name": "B", "files": [env.path("cell three.ndax")]}]
        )
        finish_mocked_import(env)
        structured(call(self.db, "merge_continuation_cell", cell_id=env.cell_id("A"), from_cell_id=env.cell_id("B")))
        merged = self.values(env, "A")
        # A second library where the same two files were imported together as one continued cell.
        other = Env(self)
        # Reuse the two immutable source assets before continuation inspection.
        # The second library still imports its own files and computes its own chain.
        for source in env.db.query(SourceFile):
            cache_assets.build_source(cache, source.hash, other.path(source.filename))
        other.import_cells([{"name": "A", "files": [other.path("cell one.ndax"), other.path("cell three.ndax")]}])
        finish_mocked_import(other)
        together = self.values(other, "A")
        merged_cell = json.loads(merged)
        together_cell = json.loads(together)
        merged_cell.pop("name", None), together_cell.pop("name", None)
        self.assertEqual(merged_cell, together_cell)
        self.assertGreater(len(json.dumps(merged_cell)), 2000)  # real cycle values, not an empty answer


if __name__ == "__main__":
    unittest.main()
