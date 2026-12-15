"""MCP tasks, render queue and saving (Spec 126.3)."""

import asyncio
import base64
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from fastapi import FastAPI

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("CELLXPLORER_DATA", str(ROOT / ".test-cellxplorer"))
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT))

from app import config
from app.db import get_db
from app.models import Analysis
from app.routers import analyses as analyses_router
from app.routers import mcp as mcp_router
from app.services import mcp_approvals, mcp_connector, mcp_render_queue, mcp_tasks, mcp_tools
from tests import test_mcp_read_tools as base
from tests.test_mcp_connector import asgi_request

call = base.call
structured = base.structured


def raw_request(app, method, path, *, body=b"", headers=None, query="", connected=True):
    """Drive one request with a raw (non-JSON) body through ASGI.

    ``connected`` keeps the client connected after its body, as a real server
    does; ``False`` reports a disconnect at once (a window that went away).
    """
    scope = {
        "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1",
        "method": method, "path": path, "raw_path": path.encode(), "query_string": query.encode(),
        "headers": [(k.lower().encode(), v.encode()) for k, v in (headers or {}).items()]
        + [(b"host", b"127.0.0.1")],
        "scheme": "http", "server": ("127.0.0.1", 8642), "client": ("127.0.0.1", 50000),
    }
    sent = []
    messages = [{"type": "http.request", "body": body, "more_body": False}]

    async def receive():
        if messages:
            return messages.pop(0)
        if connected:
            await asyncio.Event().wait()
        return {"type": "http.disconnect"}

    async def send(message):
        sent.append(message)

    asyncio.run(app(scope, receive, send))
    start = next(m for m in sent if m["type"] == "http.response.start")
    data = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
    return start["status"], data


JSON = {"Content-Type": "application/json"}


def claim(app, wait="0", connected=True):
    return raw_request(app, "POST", "/api/mcp/render-queue/next", body=b"{}", headers=JSON,
                       query=f"wait={wait}", connected=connected)


class TasksBase(base.ReadToolsBase):
    initial_policies = None

    def _seed_library(self, db):
        super()._seed_library(db)
        # Record the same enable and policy events once in the class snapshot.
        # Publication, task state and approvals still belong to each test.
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(config, "APP_DATA_DIR", Path(folder)):
            mcp_connector.set_connector(db, enabled=True)
            if self.initial_policies:
                mcp_connector.set_connector(db, policies=self.initial_policies)

    def setUp(self):
        super().setUp()
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        patcher = mock.patch.object(config, "APP_DATA_DIR", Path(self.temp.name))
        patcher.start()
        self.addCleanup(patcher.stop)
        mcp_tasks.reset_for_tests()
        mcp_render_queue.reset_for_tests()
        mcp_approvals.reset_for_tests()
        self.addCleanup(mcp_approvals.reset_for_tests)
        self.addCleanup(mcp_tasks.reset_for_tests)
        self.addCleanup(mcp_render_queue.reset_for_tests)
        self.assertTrue(mcp_connector.rotate_on_startup(self.db))

    def samples(self):
        return [
            {"kind": "group", "id": self.group.id},
            {"kind": "cell", "id": self.cells["c2"].id},
        ]

    def start(self, **extra):
        return structured(
            call(self.db, "start_task", title="WP7 retention", samples=self.samples(),
                 settings={"cycle_end": 10, **extra})
        )


class TaskTests(TasksBase):
    def test_connector_changes_stay_in_the_current_library_and_directory(self):
        original = mcp_connector.get_policies(self.db)
        mcp_connector.set_connector(self.db, enabled=False, policies={"create": "off"})
        self.assertNotEqual(mcp_connector.get_policies(self.db), original)
        self.assertFalse(mcp_connector.connector_file_path().exists())
        other = self.library.session(self)
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(config, "APP_DATA_DIR", Path(folder)):
            self.assertTrue(mcp_connector.rotate_on_startup(other))
            self.assertTrue(mcp_connector.connector_file_path().is_file())
            self.assertEqual(mcp_connector.get_policies(other), original)
        self.assertFalse(mcp_connector.is_enabled(self.db))
        self.assertFalse(mcp_connector.connector_file_path().exists())

    def test_start_get_list(self):
        task = self.start()
        self.assertTrue(task["task_id"].startswith("t_"))
        self.assertEqual(len(task["task_id"]), 18)
        self.assertEqual((task["revision"], task["state"]), (1, "ready"))
        self.assertEqual(
            [action["text"] for action in task["actions"][:2]],
            ["Started task 'WP7 retention'", "Selected group Group-G and cell cell-c2"],
        )
        self.assertEqual(task["actions"][0]["seq"], 1)
        got = structured(call(self.db, "get_task", task_id=task["task_id"]))
        self.assertEqual(got["settings"]["cycle_end"], 10)
        listed = structured(call(self.db, "list_tasks"))
        self.assertEqual([t["task_id"] for t in listed["tasks"]], [task["task_id"]])
        ids = {structured(call(self.db, "start_task", title=f"t{i}", samples=self.samples()))["task_id"] for i in range(5)}
        self.assertEqual(len(ids), 5)

    def test_start_validates_like_settings(self):
        result = call(self.db, "start_task", title="x", samples=self.samples(), settings={"quantity": "bogus"})
        self.assertTrue(result["isError"])
        self.assertIn("bogus", result["content"][0]["text"])
        self.assertEqual(structured(call(self.db, "list_tasks"))["tasks"], [])

    def test_update_merges_and_bumps_revision(self):
        task = self.start()
        updated = structured(
            call(self.db, "update_task", task_id=task["task_id"], expected_revision=1,
                 settings={"cycle_end": 20, "quantity": "capacity_retention"})
        )
        self.assertEqual(updated["revision"], 2)
        self.assertEqual(updated["settings"]["cycle_end"], 20)
        self.assertEqual(updated["settings"]["cycle_start"], 1)
        self.assertEqual(updated["settings"]["quantity"], "capacity_retention")
        self.assertIn("Set cycles 1–20", updated["actions"][-1]["text"])
        self.assertEqual(updated["actions"][-1]["revision"], 2)
        # An explicit null clears the end; samples are replaced as a whole.
        again = structured(
            call(self.db, "update_task", task_id=task["task_id"], expected_revision=2,
                 settings={"cycle_end": None}, samples=[{"kind": "cell", "id": self.cells["c1"].id}])
        )
        self.assertIsNone(again["settings"]["cycle_end"])
        self.assertEqual([s["name"] for s in again["samples"]], ["cell-c1"])
        self.assertIn("Selected cell cell-c1", again["actions"][-1]["text"])

    def test_stale_revision_returns_current_snapshot(self):
        task = self.start()
        call(self.db, "update_task", task_id=task["task_id"], expected_revision=1, settings={"cycle_end": 5})
        result = call(self.db, "update_task", task_id=task["task_id"], expected_revision=1, settings={"cycle_end": 6})
        self.assertTrue(result["isError"])
        text = result["content"][0]["text"]
        self.assertIn("expected revision 1", text)
        self.assertIn("retry with expected_revision 2", text)
        self.assertNotIn("{'", text)  # no Python dict repr in client text
        current = result["structuredContent"]
        self.assertEqual((current["revision"], current["settings"]["cycle_end"]), (2, 5))
        self.assertEqual(structured(call(self.db, "get_task", task_id=task["task_id"]))["settings"]["cycle_end"], 5)

    def test_invalid_update_changes_nothing(self):
        task = self.start()
        result = call(self.db, "update_task", task_id=task["task_id"], expected_revision=1,
                      settings={"cycle_start": 30, "cycle_end": 3})
        self.assertTrue(result["isError"])
        self.assertEqual(structured(call(self.db, "get_task", task_id=task["task_id"]))["revision"], 1)
        unknown = call(self.db, "update_task", task_id="t_nope", expected_revision=1)
        self.assertTrue(unknown["isError"])
        self.assertIn("t_nope", unknown["content"][0]["text"])

    def test_task_limit_and_finish(self):
        ids = [structured(call(self.db, "start_task", title=f"t{i}", samples=self.samples()))["task_id"] for i in range(20)]
        refused = call(self.db, "start_task", title="one too many", samples=self.samples())
        self.assertTrue(refused["isError"])
        self.assertIn("20 tasks", refused["content"][0]["text"])
        finished = structured(call(self.db, "finish_task", task_id=ids[0]))
        self.assertEqual(finished["state"], "finished")
        self.assertTrue(structured(call(self.db, "get_task", task_id=ids[0]))["state"] == "finished")
        structured(call(self.db, "start_task", title="fits now", samples=self.samples()))
        self.assertEqual(len(structured(call(self.db, "list_tasks"))["tasks"]), 20)
        self.assertTrue(call(self.db, "get_task", task_id=ids[0])["isError"])  # the finished one made room

    def test_idle_tasks_expire_after_24_hours(self):
        now = [1_000_000.0]
        mcp_tasks.set_clock_for_tests(lambda: now[0])
        task = self.start()
        now[0] += 23 * 3600
        structured(call(self.db, "get_task", task_id=task["task_id"]))  # use refreshes the idle time
        now[0] += 23 * 3600
        structured(call(self.db, "get_task", task_id=task["task_id"]))
        now[0] += 25 * 3600
        result = call(self.db, "get_task", task_id=task["task_id"])
        self.assertTrue(result["isError"])
        self.assertIn("expired", result["content"][0]["text"])
        self.assertEqual(structured(call(self.db, "list_tasks"))["tasks"], [])

    def test_a_failed_calculation_logs_no_exception_text(self):
        # Exception text may carry source paths; the model and the log of actions get none (review F3).
        task = self.start()
        with mock.patch(
            "app.services.cycles_compute.compute_cycles_result",
            side_effect=PermissionError("/data/private-share/secret-cell.nda"),
        ), self.assertLogs("app.services.mcp_tools"):
            result = call(self.db, "get_task_values", task_id=task["task_id"])
        self.assertTrue(result["isError"])
        self.assertEqual(result["content"][0]["text"], mcp_tools.UNEXPECTED_ERROR)
        got = structured(call(self.db, "get_task", task_id=task["task_id"]))
        self.assertEqual(got["actions"][-1]["text"], "Calculation failed: internal error")
        self.assertNotIn("secret", json.dumps(got))

    def test_action_log_cap_with_marker(self):
        task = self.start()
        for number in range(250):
            mcp_tasks.add_action(task["task_id"], f"step {number}")
        full = mcp_tasks.get_task(task["task_id"], after_seq=0)
        self.assertEqual(len(full["actions"]), mcp_tasks.MAX_ACTIONS)
        self.assertEqual(full["earlier_actions_dropped"], 252 - 200)
        self.assertEqual(full["n_actions"], 252)
        default = mcp_tasks.get_task(task["task_id"])
        self.assertEqual(len(default["actions"]), 20)
        self.assertEqual(default["actions"][-1]["text"], "step 249")
        after = mcp_tasks.get_task(task["task_id"], after_seq=250)
        self.assertEqual([a["seq"] for a in after["actions"]], [251, 252])

    def test_values_match_get_cycle_values_and_log_an_action(self):
        task = self.start()
        values = structured(call(self.db, "get_task_values", task_id=task["task_id"]))
        direct = structured(
            call(self.db, "get_cycle_values", samples=self.samples(), settings={"cycle_end": 10})
        )
        self.assertEqual(values["samples"], direct["samples"])
        self.assertEqual(values["revision"], 1)
        got = structured(call(self.db, "get_task", task_id=task["task_id"]))
        self.assertTrue(got["actions"][-1]["text"].startswith("Calculated "))
        self.assertEqual(got["state"], "ready")


class SaveTests(TasksBase):
    def save(self, task_id, **extra):
        args = {"task_id": task_id, "title": "WP7 retention", "request_id": "req-0001", **extra}
        return call(self.db, "save_as_new_analysis", **args)

    def test_refused_when_create_is_off(self):
        mcp_connector.set_connector(self.db, policies={"create": "off"})
        task = self.start()
        result = self.save(task["task_id"])
        self.assertTrue(result["isError"])
        self.assertEqual(
            result["content"][0]["text"], "Creating new things is off in Settings → AI connection."
        )
        self.assertEqual(self.db.query(Analysis).count(), 0)

    def test_save_creates_one_analysis_and_is_repeat_safe(self):
        mcp_connector.set_connector(self.db, policies={"create": "allow"})
        task = self.start(quantity="capacity_retention")
        first = structured(self.save(task["task_id"], plot_name="Retention"))
        self.assertFalse(first["already_saved"])
        again = structured(self.save(task["task_id"], plot_name="Retention"))
        self.assertTrue(again["already_saved"])
        self.assertEqual(
            (again["analysis_id"], again["plot_id"], again["title"]),
            (first["analysis_id"], first["plot_id"], first["title"]),
        )
        self.assertEqual(self.db.query(Analysis).count(), 1)
        analysis = self.db.get(Analysis, first["analysis_id"])
        self.assertEqual(analysis.title, "WP7 retention")
        self.assertIsNone(analysis.folder_id)
        plots = analysis.spec["saved_plots"]
        self.assertEqual(len(plots), 1)
        self.assertEqual(plots[0]["name"], "Retention")
        self.assertEqual(plots[0]["tab"], "cycles")
        self.assertEqual(plots[0]["id"], first["plot_id"])
        self.assertEqual(plots[0]["presentation"]["quantity"], "capacity_retention")
        self.assertEqual(plots[0]["computation"]["cycle_range"], {"start": 1, "end": 10})
        entries = analysis.spec["selection"]["entries"]
        self.assertEqual(entries[0], {"kind": "replicate_group", "ref_id": self.group.id})
        # No invented style: nothing is stored unless a default preset exists.
        self.assertNotIn("plot_styles", plots[0]["presentation"])
        provenance = analysis.provenance
        marker = provenance["mcp_save_request"]
        self.assertEqual(
            (marker["request_id"], marker["task_id"], marker["revision"]),
            ("req-0001", task["task_id"], 1),
        )
        self.assertIn("saved_at", marker)
        for key in ("computed_at", "parser_version", "calc_version", "sources"):
            self.assertIn(key, provenance)
        self.assertEqual(
            structured(call(self.db, "get_task", task_id=task["task_id"]))["saved_analysis_id"],
            first["analysis_id"],
        )
        self.assertIn(
            "Saved as analysis", structured(call(self.db, "get_task", task_id=task["task_id"]))["actions"][-1]["text"]
        )

    def test_a_request_id_is_scoped_to_its_task(self):
        # A client reusing a simple ID in a later task still saves (review F7).
        mcp_connector.set_connector(self.db, policies={"create": "allow"})
        first = structured(self.save(self.start()["task_id"]))
        second = structured(self.save(self.start()["task_id"]))
        self.assertFalse(second["already_saved"])
        self.assertNotEqual(second["analysis_id"], first["analysis_id"])
        self.assertEqual(second["title"], "WP7 retention (2)")
        self.assertEqual(self.db.query(Analysis).count(), 2)

    def test_a_blank_title_is_refused(self):
        mcp_connector.set_connector(self.db, policies={"create": "allow"})
        result = self.save(self.start()["task_id"], title="   ")
        self.assertTrue(result["isError"])
        self.assertIn("title must contain text", result["content"][0]["text"])
        self.assertEqual(self.db.query(Analysis).count(), 0)

    def test_name_clash_gets_a_number_and_logs_activity(self):
        from app.models import ActivityEvent

        mcp_connector.set_connector(self.db, policies={"create": "allow"})
        task = self.start()
        first = structured(self.save(task["task_id"]))
        second = structured(self.save(task["task_id"], request_id="req-0002"))
        third = structured(self.save(task["task_id"], request_id="req-0003"))
        self.assertEqual(
            [first["title"], second["title"], third["title"]],
            ["WP7 retention", "WP7 retention (2)", "WP7 retention (3)"],
        )
        events = self.db.query(ActivityEvent).filter_by(action="analysis_created_by_ai").all()
        self.assertEqual(len(events), 3)
        self.assertEqual(set(events[0].details), {"title", "client", "session", "folder_id"})

    def test_saved_analysis_computes_with_existing_routes(self):
        mcp_connector.set_connector(self.db, policies={"create": "allow"})
        task = self.start()
        saved = structured(self.save(task["task_id"]))
        response = analyses_router.compute_analysis(
            saved["analysis_id"], analyses_router.ComputeRequest(), self.db
        )
        body = json.loads(response.body) if hasattr(response, "body") else response
        values = structured(call(self.db, "get_task_values", task_id=task["task_id"]))
        series = {s["cell_id"]: s for s in body["cell_series"]}
        mean = body["aggregates"][0]["quantities"]["discharge_capacity_mah"]["mean"]
        self.assertEqual([p["value"] for p in values["samples"][0]["mean"]["points"]], mean)
        self.assertIn(self.cells["c2"].id, series)

    def test_client_name_is_recorded(self):
        mcp_connector.set_connector(self.db, policies={"create": "allow"})
        started = mcp_tools.call_tool(
            self.db, "start_task", {"title": "x", "samples": self.samples()}, "Codex"
        )
        task_id = started["structuredContent"]["task_id"]
        self.assertEqual(started["structuredContent"]["client_name"], "Codex")
        mcp_tools.call_tool(
            self.db, "save_as_new_analysis",
            {"task_id": task_id, "title": "x", "request_id": "req-client"}, "Codex",
        )
        analysis = self.db.query(Analysis).one()
        self.assertEqual(analysis.provenance["mcp_save_request"]["client_name"], "Codex")


class RenderQueueTests(TasksBase):
    def submit(self, task_id=None, revision=1, fmt="png", width=800, height=None):
        return mcp_render_queue.submit(
            task_id=task_id or "t_a", revision=revision, spec={"s": 1}, plot={"p": 1},
            result_key="k", fmt=fmt, width=width, height=height,
        )

    def test_claim_is_exclusive_and_oldest_first(self):
        first, second = self.submit("t_a"), self.submit("t_b")
        claimed = mcp_render_queue.try_claim()
        self.assertEqual(claimed.id, first.id)
        self.assertEqual(mcp_render_queue.try_claim().id, second.id)
        self.assertIsNone(mcp_render_queue.try_claim())

    def test_concurrent_pollers_claim_once(self):
        request = self.submit()

        async def run():
            return await asyncio.gather(*[mcp_render_queue.claim_next(0.05) for _ in range(5)])

        claims = asyncio.run(run())
        self.assertEqual([c.id for c in claims if c is not None], [request.id])

    def test_wait_returns_nothing_after_timeout(self):
        started = time.monotonic()
        self.assertIsNone(asyncio.run(mcp_render_queue.claim_next(0.2)))
        self.assertGreaterEqual(time.monotonic() - started, 0.18)

    def test_long_poll_wakes_when_a_request_arrives(self):
        async def run():
            task = asyncio.ensure_future(mcp_render_queue.claim_next(5))
            await asyncio.sleep(0.1)
            await asyncio.get_running_loop().run_in_executor(None, self.submit)
            return await asyncio.wait_for(task, 2)

        claimed = asyncio.run(run())
        self.assertIsNotNone(claimed)

    def test_queue_and_per_task_limits(self):
        for name in ("t_a", "t_b", "t_c", "t_d"):
            self.submit(name)
        with self.assertRaises(mcp_tasks.ToolInputError) as caught:
            self.submit("t_e")
        self.assertIn("4 figures", str(caught.exception))
        with self.assertRaises(mcp_tasks.ToolInputError) as caught:
            self.submit("t_a")
        self.assertIn("already has a figure", str(caught.exception))

    def test_size_limit(self):
        with self.assertRaises(mcp_tasks.ToolInputError):
            self.submit(width=4001)
        too_big = call(self.db, "render_figure", task_id="t_x", width_px=4001)
        self.assertTrue(too_big["isError"])

    def test_claim_times_out_after_60_seconds(self):
        now = [100.0]
        mcp_render_queue.set_monotonic_for_tests(lambda: now[0])
        request = self.submit()
        mcp_render_queue.try_claim()
        mcp_render_queue.acknowledge(request.id)  # the window fetched the result and is drawing
        now[0] += 59
        self.assertEqual(mcp_render_queue.get(request.id).state, "claimed")
        now[0] += 2
        self.assertEqual(mcp_render_queue.get(request.id).state, "failed")
        self.assertIn("60 s", mcp_render_queue.get(request.id).message)

    def test_an_unacknowledged_claim_goes_back_to_the_queue(self):
        # A reloaded window whose poll a proxy kept open claims but never fetches
        # the result; the next window must still draw the figure (review F5).
        now = [100.0]
        mcp_render_queue.set_monotonic_for_tests(lambda: now[0])
        request = self.submit()
        self.assertEqual(mcp_render_queue.try_claim().id, request.id)
        now[0] += mcp_render_queue.ACK_SECONDS - 0.5
        self.assertIsNone(mcp_render_queue.try_claim())
        now[0] += 1
        again = mcp_render_queue.try_claim()
        self.assertEqual((again.id, again.state), (request.id, "claimed"))
        self.assertTrue(mcp_render_queue.acknowledge(request.id))
        now[0] += 30
        self.assertIsNone(mcp_render_queue.try_claim())
        self.assertEqual(mcp_render_queue.get(request.id).state, "claimed")

    def test_a_waiting_poll_picks_up_a_released_claim(self):
        request = self.submit()
        mcp_render_queue.try_claim()  # a dead window's claim

        async def run():
            with (
                mock.patch.object(mcp_render_queue, "ACK_SECONDS", 0.3),
                mock.patch.object(mcp_render_queue, "RECHECK_SECONDS", 0.1),
            ):
                return await mcp_render_queue.claim_next(3)

        started = time.monotonic()
        claimed = asyncio.run(run())
        self.assertEqual(claimed.id, request.id)
        self.assertLess(time.monotonic() - started, 2)

    def test_a_busy_window_keeps_a_queued_request_past_20_seconds(self):
        now = [100.0]
        mcp_render_queue.set_monotonic_for_tests(lambda: now[0])
        self.submit("t_a")
        mcp_render_queue.try_claim()  # the window is drawing the first figure
        second = self.submit("t_b")
        now[0] += 25
        finished = []
        thread = threading.Thread(target=lambda: finished.append(mcp_render_queue.wait(second)))
        thread.start()
        self.addCleanup(thread.join, 5)
        time.sleep(0.8)
        self.assertEqual((finished, second.state), ([], "queued"))
        now[0] += 60  # 20 s for a window plus one more draw have passed
        thread.join(5)
        self.assertEqual(second.state, "withdrawn")
        self.assertEqual(second.message, mcp_render_queue.BUSY_MESSAGE)

    def test_no_window_deadline_is_injectable(self):
        task = self.start()
        with mock.patch.object(mcp_render_queue, "WAIT_FOR_WINDOW_SECONDS", 0.2):
            started = time.monotonic()
            result = call(self.db, "render_figure", task_id=task["task_id"])
        self.assertLess(time.monotonic() - started, 5)
        self.assertTrue(result["isError"])
        self.assertEqual(
            result["content"][0]["text"],
            "Open CellXplorer to draw figures. The values are available with get_task_values.",
        )
        got = structured(call(self.db, "get_task", task_id=task["task_id"]))
        self.assertEqual(got["state"], "failed")
        self.assertEqual(got["settings"]["cycle_end"], 10)
        self.assertEqual(got["actions"][-1]["outcome"], "failed")
        # The request was withdrawn, so a later poll finds nothing.
        self.assertIsNone(mcp_render_queue.try_claim())

    def serve(self, *, data=b"\x89PNG-figure", model=None, width=1600, height=800, revision_bump=False, task_id_box=None):
        """A fake window: claim, optionally upload a model copy, upload the figure."""
        def run():
            deadline = time.monotonic() + 5
            claimed = None
            while claimed is None and time.monotonic() < deadline:
                claimed = mcp_render_queue.try_claim()
                time.sleep(0.01)
            self.assertIsNotNone(claimed)
            self.served = claimed
            if revision_bump:
                mcp_tasks.update_task(
                    self.db, claimed.task_id, 1, {"cycle_end": 4}, None
                )
            try:
                if model is not None:
                    mcp_render_queue.store_image(
                        claimed.id, variant="model", data=model, content_type="image/png", width=None, height=None
                    )
                mcp_render_queue.store_image(
                    claimed.id, variant="full", data=data, content_type="image/png", width=width, height=height
                )
            except mcp_render_queue.RenderUploadRejected as error:
                self.rejected = error

        thread = threading.Thread(target=run)
        thread.start()
        self.addCleanup(thread.join)
        return thread

    def test_render_figure_writes_the_task_file_at_most_twice(self):
        """Spec 138.4 M5: once before the app draws and once at the end, not once per step."""
        task = self.start()
        self.rejected = None
        self.serve(model=b"\x89PNG-small")
        with mock.patch.object(mcp_tasks, "_persist", True), \
                mock.patch.object(mcp_tasks, "_write_locked", wraps=mcp_tasks._write_locked) as write:
            result = call(self.db, "render_figure", task_id=task["task_id"], width_px=1600)
        self.assertFalse(result["isError"], result)
        self.assertIn(write.call_count, (1, 2))
        saved = json.loads(mcp_tasks.tasks_file_path().read_text(encoding="utf-8"))["tasks"]
        self.assertIn("Drew PNG 1600 × 800 px", json.dumps(saved, ensure_ascii=False))

    def test_render_returns_image_and_structured_values(self):
        task = self.start()
        self.rejected = None
        self.serve(model=b"\x89PNG-small")
        result = call(self.db, "render_figure", task_id=task["task_id"], width_px=1600)
        self.assertFalse(result["isError"], result)
        data = result["structuredContent"]
        self.assertEqual(
            (data["format"], data["width_px"], data["height_px"], data["revision"]), ("png", 1600, 800, 1)
        )
        self.assertEqual(data["bytes"], len(b"\x89PNG-figure"))
        image = result["content"][1]
        self.assertEqual(image["type"], "image")
        self.assertEqual(base64.b64decode(image["data"]), b"\x89PNG-small")
        self.assertIn("reduced copy", data["note"])
        self.assertNotIn("_extra_content", data)
        request = self.served
        self.assertEqual(request.plot["tab"], "cycles")
        self.assertEqual(request.plot["id"], f"mcp-{task['task_id']}-r1")
        self.assertEqual(request.plot["presentation"]["quantity"], "discharge_capacity")
        self.assertEqual(request.spec["selection"]["entries"][0]["ref_id"], self.group.id)
        got = structured(call(self.db, "get_task", task_id=task["task_id"]))
        self.assertEqual(got["state"], "ready")
        texts = [a["text"] for a in got["actions"]]
        self.assertTrue(any(t.startswith("Drawing PNG 1600 px wide") for t in texts))
        self.assertIn("Drew PNG 1600 × 800 px", texts)
        files = sorted(p.name for p in mcp_render_queue.render_dir().iterdir())
        self.assertEqual(files, [f"{request.id}.model.png", f"{request.id}.png"])

    def test_svg_and_pdf_content_items(self):
        task = self.start()
        for fmt, mime, key in (("svg", "image/svg+xml", "text"), ("pdf", "application/pdf", "blob")):
            payload = b"<svg/>" if fmt == "svg" else b"%PDF-1.4"

            def run(fmt=fmt, mime=mime, payload=payload):
                claimed = None
                deadline = time.monotonic() + 5
                while claimed is None and time.monotonic() < deadline:
                    claimed = mcp_render_queue.try_claim()
                    time.sleep(0.01)
                mcp_render_queue.store_image(
                    claimed.id, variant="full", data=payload, content_type=mime, width=800, height=400
                )

            thread = threading.Thread(target=run)
            thread.start()
            result = call(self.db, "render_figure", task_id=task["task_id"], format=fmt, width_px=800)
            thread.join()
            self.assertFalse(result["isError"], result)
            resource = result["content"][1]["resource"]
            self.assertEqual(resource["mimeType"], mime)
            self.assertTrue(resource["uri"].endswith(f".{fmt}"))
            self.assertIn(key, resource)
            if fmt == "pdf":
                self.assertEqual(base64.b64decode(resource["blob"]), payload)
            else:
                self.assertEqual(resource["text"], "<svg/>")

    def test_stale_revision_upload_is_discarded(self):
        task = self.start()
        self.rejected = None
        self.serve(revision_bump=True)
        result = call(self.db, "render_figure", task_id=task["task_id"])
        self.assertTrue(result["isError"])
        self.assertIn("changed while the figure was being drawn", result["content"][0]["text"])
        self.assertEqual(self.rejected.status, 409)
        directory = mcp_render_queue.render_dir()
        self.assertEqual(list(directory.iterdir()) if directory.exists() else [], [])

    def test_app_failure_message_reaches_the_client(self):
        task = self.start()

        def run():
            claimed = None
            while claimed is None:
                claimed = mcp_render_queue.try_claim()
                time.sleep(0.01)
            mcp_render_queue.fail(claimed.id, "WebGL is not available")

        thread = threading.Thread(target=run)
        thread.start()
        result = call(self.db, "render_figure", task_id=task["task_id"])
        thread.join()
        self.assertTrue(result["isError"])
        self.assertIn("WebGL is not available", result["content"][0]["text"])

    def test_upload_checks(self):
        request = self.submit()
        mcp_render_queue.try_claim()
        with self.assertRaises(mcp_render_queue.RenderUploadRejected) as caught:
            mcp_render_queue.store_image(
                request.id, variant="full", data=b"x", content_type="image/svg+xml", width=1, height=1
            )
        self.assertEqual(caught.exception.status, 409)  # task t_a does not exist, so it is stale
        with self.assertRaises(mcp_render_queue.RenderUploadRejected) as caught:
            mcp_render_queue.store_image(
                "r_missing", variant="full", data=b"x", content_type="image/png", width=1, height=1
            )
        self.assertEqual(caught.exception.status, 404)

    def test_file_limits_remove_oldest_first(self):
        directory = mcp_render_queue.render_dir()
        directory.mkdir(parents=True)
        for number in range(8):
            path = directory / f"r_old{number}.png"
            path.write_bytes(b"x" * 10)
            os.utime(path, (1000 + number, 1000 + number))
        with mock.patch.object(mcp_render_queue, "MAX_FILES", 5):
            mcp_render_queue.enforce_file_limits()
        self.assertEqual(
            sorted(p.name for p in directory.iterdir()),
            [f"r_old{n}.png" for n in range(3, 8)],
        )
        with mock.patch.object(mcp_render_queue, "MAX_TOTAL_BYTES", 25):
            mcp_render_queue.enforce_file_limits(keep={"r_old3"})
        self.assertEqual(
            sorted(p.name for p in directory.iterdir()), ["r_old3.png", "r_old7.png"]
        )

    def test_startup_cleanup_removes_files(self):
        directory = mcp_render_queue.render_dir()
        directory.mkdir(parents=True)
        (directory / "r_a.png").write_bytes(b"x")
        mcp_render_queue.cleanup_on_startup()
        self.assertEqual(list(directory.iterdir()), [])
        mcp_render_queue.cleanup_on_startup()  # nothing there is fine


class AppRouteTests(TasksBase):
    def setUp(self):
        super().setUp()
        self.app = FastAPI()
        self.app.include_router(mcp_router.router)

        def override():
            db = self.factory()
            try:
                yield db
            finally:
                db.close()

        self.factory = lambda: self.db
        self.app.dependency_overrides[get_db] = override

    def test_task_routes_list_and_detail(self):
        task = self.start()
        status, _, body = asgi_request(self.app, "GET", "/api/mcp/tasks")
        self.assertEqual(status, 200)
        row = body["tasks"][0]
        self.assertEqual((row["task_id"], row["state"], row["last_action"]["text"][:7]), (task["task_id"], "ready", "Selecte"))
        self.assertEqual(body["working"], 0)
        self.assertNotIn("settings", row)
        status, _, detail = asgi_request(self.app, "GET", f"/api/mcp/tasks/{task['task_id']}")
        self.assertEqual(status, 200)
        self.assertEqual(detail["plot"]["tab"], "cycles")
        self.assertEqual(detail["spec"]["presentation"]["quantity"], "discharge_capacity")
        self.assertEqual(detail["plot"]["selection"]["entries"], detail["spec"]["selection"]["entries"])
        self.assertEqual(asgi_request(self.app, "GET", "/api/mcp/tasks/t_nope")[0], 404)

    def test_render_routes_need_the_connection_on(self):
        mcp_connector.set_connector(self.db, enabled=False)
        self.assertEqual(asgi_request(self.app, "POST", "/api/mcp/render-queue/next", body={})[0], 403)
        self.assertEqual(asgi_request(self.app, "GET", "/api/mcp/render-queue/r_x/result")[0], 403)
        self.assertEqual(
            asgi_request(self.app, "POST", "/api/mcp/render-queue/r_x/failed", body={"message": "x"})[0], 403
        )
        self.assertEqual(raw_request(self.app, "POST", "/api/mcp/render-queue/r_x/image", body=b"x")[0], 403)

    def test_next_returns_204_then_the_request_then_204(self):
        status, _ = claim(self.app)
        self.assertEqual(status, 204)
        task = self.start()
        request = mcp_render_queue.submit(
            task_id=task["task_id"], revision=1, spec={"a": 1}, plot={"b": 2}, result_key="k",
            fmt="png", width=1000, height=None,
        )
        status, data = claim(self.app, "1")
        self.assertEqual(status, 200)
        payload = json.loads(data)
        self.assertEqual((payload["id"], payload["revision"], payload["width"], payload["height"]), (request.id, 1, 1000, None))
        self.assertEqual(payload["plot"], {"b": 2})
        self.assertEqual(claim(self.app)[0], 204)

    def test_claim_must_be_json(self):
        # A claim changes state; a typeless body could come from another site (review F4).
        status, _ = raw_request(self.app, "POST", "/api/mcp/render-queue/next", body=b"{}", query="wait=0")
        self.assertEqual(status, 415)
        self.assertEqual(raw_request(self.app, "GET", "/api/mcp/render-queue/next", query="wait=0")[0], 405)

    def test_a_claim_for_a_window_that_went_away_is_put_back(self):
        # A reloaded window's abandoned long poll must not swallow the figure (review F5).
        task = self.start()
        request = mcp_render_queue.submit(
            task_id=task["task_id"], revision=1, spec={"a": 1}, plot={"b": 2}, result_key="k",
            fmt="png", width=1000, height=None,
        )
        self.assertEqual(claim(self.app, connected=False)[0], 204)
        self.assertEqual(mcp_render_queue.get(request.id).state, "queued")
        status, data = claim(self.app)
        self.assertEqual((status, json.loads(data)["id"]), (200, request.id))

    def test_viewing_a_task_neither_keeps_it_alive_nor_reorders_it(self):
        now = [1_000_000.0]
        mcp_tasks.set_clock_for_tests(lambda: now[0])
        old = self.start()
        now[0] += 60
        new = structured(call(self.db, "start_task", title="newer", samples=self.samples()))
        now[0] += 60
        self.assertEqual(asgi_request(self.app, "GET", f"/api/mcp/tasks/{old['task_id']}")[0], 200)
        rows = asgi_request(self.app, "GET", "/api/mcp/tasks")[2]["tasks"]
        self.assertEqual([r["task_id"] for r in rows], [new["task_id"], old["task_id"]])
        now[0] += 24 * 3600 - 60 + 1  # 24 h after old's last real use, not after the view
        self.assertEqual(asgi_request(self.app, "GET", f"/api/mcp/tasks/{old['task_id']}")[0], 404)

    def test_result_image_and_failed_routes(self):
        task = self.start()
        spec, plot, _ = __import__("app.services.mcp_task_tools", fromlist=["x"]).task_spec_and_plot(
            self.db, task["task_id"]
        )
        request = mcp_render_queue.submit(
            task_id=task["task_id"], revision=1, spec=spec, plot=plot, result_key=None,
            fmt="png", width=1000, height=None,
        )
        # Not claimed yet: nothing to fetch or upload.
        self.assertEqual(asgi_request(self.app, "GET", f"/api/mcp/render-queue/{request.id}/result")[0], 404)
        mcp_render_queue.try_claim()
        status, data = raw_request(self.app, "GET", f"/api/mcp/render-queue/{request.id}/result")
        self.assertEqual(status, 200)
        result = json.loads(data)
        self.assertIn("cell_series", result)
        self.assertIn("data_signature", result)
        path = f"/api/mcp/render-queue/{request.id}/image"
        self.assertEqual(
            raw_request(self.app, "POST", path, body=b"abc", headers={"Content-Type": "text/plain"})[0], 415
        )
        status, _ = raw_request(
            self.app, "POST", path, body=b"\x89PNG-small", headers={"Content-Type": "image/png"}, query="variant=model"
        )
        self.assertEqual(status, 200)
        status, _ = raw_request(
            self.app, "POST", path, body=b"\x89PNG-full", headers={"Content-Type": "image/png"},
            query="variant=full&width=1000&height=500",
        )
        self.assertEqual(status, 200)
        done = mcp_render_queue.get(request.id)
        self.assertEqual((done.state, done.pixel_width, done.pixel_height), ("done", 1000, 500))
        # A second upload for a finished request is refused.
        self.assertEqual(
            raw_request(self.app, "POST", path, body=b"x", headers={"Content-Type": "image/png"})[0], 409
        )

    def test_failed_route_and_disable_cancels_queue(self):
        task = self.start()
        request = mcp_render_queue.submit(
            task_id=task["task_id"], revision=1, spec={}, plot={}, result_key=None, fmt="png", width=800, height=None
        )
        mcp_render_queue.try_claim()
        status, _, _ = asgi_request(
            self.app, "POST", f"/api/mcp/render-queue/{request.id}/failed", body={"message": "no GPU"}
        )
        self.assertEqual(status, 200)
        self.assertEqual(mcp_render_queue.get(request.id).message, "no GPU")
        other = mcp_render_queue.submit(
            task_id=task["task_id"], revision=1, spec={}, plot={}, result_key=None, fmt="png", width=800, height=None
        )
        status, _, _ = asgi_request(self.app, "PUT", "/api/mcp/settings", body={"enabled": False})
        self.assertEqual(status, 200)
        self.assertEqual(mcp_render_queue.get(other.id).state, "failed")


if __name__ == "__main__":
    unittest.main()
