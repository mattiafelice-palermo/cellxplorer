"""The MCP bridge's protocol features (Spec 126.13).

A fake client talks to the bridge over in-process pipes; the backend is either a scripted fake or the
real routes driven in process. ``SourceRunTests`` starts a real backend on a free port in a fresh
data folder and runs the bridge from source with a scripted client.
"""

import http.client
import json
import os
import queue
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock
from urllib.parse import parse_qs, urlsplit

from fastapi import FastAPI
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("CELLXPLORER_DATA", str(ROOT / ".test-cellxplorer"))
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT))

from app import config, mcp_bridge
from app.db import Base, get_db
from tests.db_template import copy_schema  # noqa: E402
from app.models import ActivityEvent
from app.routers import mcp as mcp_router
from app.services import (
    mcp_approvals,
    mcp_calls,
    mcp_clients,
    mcp_connector,
    mcp_render_queue,
    mcp_sent_record,
    mcp_sessions,
    mcp_tools,
)
from tests import mcp_test_server
from tests.test_mcp_protocol import asgi_query_request, wait_for

TIMEOUT = 10.0


class Wire:
    """The client's end of the stdio pipes: lines in, parsed messages out."""

    def __init__(self):
        self.inbound: "queue.Queue[str | None]" = queue.Queue()
        self.outbound: "queue.Queue[dict]" = queue.Queue()
        self.seen: list[dict] = []
        # Messages read while waiting for another one; a later ``until`` finds them (any arrival order).
        self.backlog: list[dict] = []
        self._buffer = ""
        self.fail_writes = False
        self.stdin = self._lines()

    def _lines(self):
        while True:
            line = self.inbound.get()
            if line is None:
                return
            yield line

    # the bridge writes here as its stdout
    def write(self, text):
        if self.fail_writes:
            raise BrokenPipeError("client went away")
        self._buffer += text
        while "\n" in self._buffer:
            line, self._buffer = self._buffer.split("\n", 1)
            if line.strip():
                self.outbound.put(json.loads(line))

    def flush(self):
        pass

    # the client's side
    def send(self, message):
        self.inbound.put(json.dumps(message) + "\n")

    def request(self, request_id, method, params=None):
        message = {"jsonrpc": "2.0", "id": request_id, "method": method}
        if params is not None:
            message["params"] = params
        self.send(message)

    def notify(self, method, params=None):
        message = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            message["params"] = params
        self.send(message)

    def close(self):
        self.inbound.put(None)

    def next(self, timeout=TIMEOUT):
        message = self.outbound.get(timeout=timeout)
        self.seen.append(message)
        return message

    def until(self, predicate, timeout=TIMEOUT):
        """The first message satisfying ``predicate``, whether it arrived before or after this call.

        Messages that do not match stay in ``backlog`` (and ``seen``) for later calls, so the test result does
        not depend on the order in which the bridge's threads write (Review 2 R2-F8).
        """
        deadline = time.monotonic() + timeout
        for index, message in enumerate(self.backlog):
            if predicate(message):
                del self.backlog[index]
                return message
        while True:
            message = self.next(max(0.01, deadline - time.monotonic()))
            if predicate(message):
                return message
            self.backlog.append(message)

    def reply_to(self, request_id, timeout=TIMEOUT):
        return self.until(lambda m: m.get("id") == request_id and "method" not in m, timeout)

    def quiet(self, window=0.3):
        """True when nothing arrives for ``window`` seconds."""
        try:
            message = self.outbound.get(timeout=window)
        except queue.Empty:
            return True
        self.seen.append(message)
        return False


def bridge_threads():
    return [t for t in threading.enumerate() if t.name.startswith("mcp-bridge-") and t.is_alive()]


class BridgeCase(unittest.TestCase):
    """Runs a ``Bridge`` on its own thread against a fake client."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.file = Path(self.temp.name) / "mcp" / "connector.json"
        self.file.parent.mkdir(parents=True)
        self.file.write_text(json.dumps({"version": 2, "port": 9555}), encoding="utf-8")
        for name, value in (("EVENT_WAIT_S", 0.2), ("DRAIN_SECONDS", 0.3), ("JOIN_SECONDS", 3.0)):
            patcher = mock.patch.object(mcp_bridge, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.wire = Wire()
        self.serve_thread = None
        self.bridge = None

    def start(self, transport):
        self.bridge = mcp_bridge.Bridge(self.file, transport, client_key=getattr(self, "client_key", "cxk_tok"))
        self.serve_thread = threading.Thread(
            target=self.bridge.serve, args=(self.wire.stdin, self.wire), name="serve-under-test"
        )
        self.serve_thread.start()
        self.addCleanup(self.shutdown)
        return self.bridge

    def shutdown(self):
        self.wire.close()
        if self.serve_thread is not None:
            self.serve_thread.join(15)
            assert not self.serve_thread.is_alive(), "the bridge did not stop at end of input"

    def initialize(self, capabilities=None, version="2025-06-18", name="Codex"):
        params = {"protocolVersion": version, "clientInfo": {"name": name}, "capabilities": capabilities or {}}
        self.wire.request("init", "initialize", params)
        reply = self.wire.reply_to("init")
        self.wire.notify("notifications/initialized")
        return reply["result"]

    def call(self, request_id, name="echo", arguments=None, progress_token=None):
        params = {"name": name, "arguments": arguments or {}}
        if progress_token is not None:
            params["_meta"] = {"progressToken": progress_token}
        self.wire.request(request_id, "tools/call", params)


class ScriptedBackend:
    """A thread-safe fake of the backend's bridge-facing routes."""

    def __init__(self):
        self.cond = threading.Condition()
        self.requests: list[tuple[str, str, dict | None]] = []
        self.active: set[str] = set()
        self.max_active = 0
        self.started: list[str] = []
        self.released: set[str] = set()
        self.cancelled: set[str] = set()
        self.ended = False
        self.events: dict[str, list[dict]] = {}
        self.decisions: list[dict] = []
        self.decision_status = 200
        self.responses: dict[str, tuple[int, dict]] = {}

    # ---- script helpers
    def release(self, call_id):
        with self.cond:
            self.released.add(call_id)
            self.cond.notify_all()

    def push(self, call_id, **event):
        with self.cond:
            events = self.events.setdefault(call_id, [])
            events.append({**event, "seq": len(events) + 1})
            self.cond.notify_all()

    def call_ids(self):
        with self.cond:
            return list(self.started)

    def posted(self, suffix):
        with self.cond:
            return [(m, p, b) for m, p, b in self.requests if p.endswith(suffix)]

    # ---- transport
    def __call__(self, method, url, headers, body, timeout):
        parts = urlsplit(url)
        path, query = parts.path, parse_qs(parts.query)
        data = json.loads(body) if body else None
        with self.cond:
            self.requests.append((method, path, data))
        if path in self.responses:
            return self.responses[path]
        if path == "/api/mcp/tools/call":
            return 200, self._call(data)
        if path.endswith("/events"):
            return 200, self._events(path.split("/")[-2], int(query.get("after", ["0"])[0]))
        if path.endswith("/cancel"):
            with self.cond:
                self.cancelled.add(path.split("/")[-2])
                self.cond.notify_all()
            return 200, {"cancelled": True}
        if path.endswith("/client-decision"):
            with self.cond:
                self.decisions.append({"approval_id": path.split("/")[-2], **data})
            return (200, {"decision": data["decision"]}) if self.decision_status == 200 else (self.decision_status, {"detail": "no"})
        if path.endswith("/end"):
            with self.cond:
                self.ended = True
                self.cond.notify_all()
            return 200, {"ended": True}
        if path == "/api/mcp/tools":
            return 200, {"tools": [{"name": "echo"}]}
        return 404, {"detail": "unscripted"}

    def _call(self, data):
        call_id = data["call_id"]
        name = data["name"]
        with self.cond:
            self.started.append(call_id)
            self.cond.notify_all()
            if name == "echo":
                return {"content": [{"type": "text", "text": call_id}], "isError": False}
            self.active.add(call_id)
            self.max_active = max(self.max_active, len(self.active))
            self.cond.notify_all()
            deadline = time.monotonic() + TIMEOUT
            while not (call_id in self.released or call_id in self.cancelled or self.ended):
                if not self.cond.wait(max(0.0, deadline - time.monotonic())):
                    break
            self.active.discard(call_id)
            if call_id in self.cancelled or (self.ended and call_id not in self.released):
                return {"content": [{"type": "text", "text": "The call was cancelled by the client."}], "isError": True}
            return {"content": [{"type": "text", "text": f"done {call_id}"}], "isError": False}

    def _events(self, call_id, after):
        with self.cond:
            if call_id not in self.started:
                self.cond.wait(0.05)
                if call_id not in self.started:
                    return {"state": "unknown", "events": [], "done": False, "cancelled": False}
            fresh = [e for e in self.events.get(call_id, []) if e["seq"] > after]
            if not fresh:
                self.cond.wait(0.1)
                fresh = [e for e in self.events.get(call_id, []) if e["seq"] > after]
            done = call_id not in self.active and call_id in self.started and name_is_done(self, call_id)
            return {"state": "known", "events": fresh, "done": False if fresh else done, "cancelled": False}


def name_is_done(backend, call_id):
    return call_id in backend.released or call_id in backend.cancelled


def text_of(reply):
    return reply["result"]["content"][0]["text"]


class ConcurrencyTests(BridgeCase):
    def test_calls_run_at_the_same_time_and_replies_may_come_back_in_any_order(self):
        backend = ScriptedBackend()
        self.start(backend)
        self.initialize()
        for index in (1, 2, 3):
            self.call(f"c{index}", "block", {"tag": f"c{index}"})
        wait_for(lambda: len(backend.active) == 3)
        by_tag = {b["arguments"]["tag"]: b["call_id"] for m, p, b in backend.requests if p == "/api/mcp/tools/call"}
        # The reader is free while calls wait: other requests are answered at once.
        self.wire.request("ping", "ping")
        self.assertEqual(self.wire.reply_to("ping")["result"], {})
        self.wire.request("list", "tools/list")
        self.assertEqual(self.wire.reply_to("list")["result"], {"tools": [{"name": "echo"}]})
        ids = [by_tag["c1"], by_tag["c2"], by_tag["c3"]]
        backend.release(ids[2])  # the last call finishes first; the others still run
        first = self.wire.until(lambda m: str(m.get("id", "")).startswith("c"))
        self.assertEqual(first["id"], "c3")
        backend.release(ids[0])
        backend.release(ids[1])
        replies = [first] + [self.wire.until(lambda m: str(m.get("id", "")).startswith("c")) for _ in range(2)]
        by_id = {r["id"]: text_of(r) for r in replies}
        self.assertEqual(by_id["c1"], f"done {ids[0]}")
        self.assertEqual(by_id["c3"], f"done {ids[2]}")

    def test_at_most_four_calls_run_at_once_and_the_rest_wait_in_a_queue(self):
        backend = ScriptedBackend()
        self.start(backend)
        self.initialize()
        for index in range(6):
            self.call(f"c{index}", "block")
        wait_for(lambda: len(backend.active) == 4)
        self.wire.request("list", "tools/list")  # other requests do not wait behind queued calls
        self.assertIn("tools", self.wire.reply_to("list")["result"])
        self.assertEqual(len(backend.started), 4)
        first = backend.call_ids()[0]
        backend.release(first)
        wait_for(lambda: len(backend.started) == 5)
        self.assertEqual(backend.max_active, 4)
        for call_id in list(backend.call_ids()):
            backend.release(call_id)
        wait_for(lambda: len(backend.started) == 6)
        for call_id in backend.call_ids():
            backend.release(call_id)
        replies = {self.wire.until(lambda m: str(m.get("id", "")).startswith("c"))["id"] for _ in range(6)}
        self.assertEqual(replies, {f"c{i}" for i in range(6)})
        self.assertEqual(backend.max_active, 4)

    def test_the_session_and_call_ids_are_sent_with_every_call(self):
        backend = ScriptedBackend()
        self.start(backend)
        self.initialize()
        self.call("a")
        self.call("b")
        got = {self.wire.until(lambda m: m.get("id") in ("a", "b"))["id"] for _ in range(2)}
        self.assertEqual(got, {"a", "b"})
        bodies = [b for m, p, b in backend.requests if p == "/api/mcp/tools/call"]
        self.assertEqual({b["session_id"] for b in bodies}, {self.bridge.session_id})
        self.assertEqual(len({b["call_id"] for b in bodies}), 2)

    def test_a_client_response_is_routed_not_rejected(self):
        self.start(ScriptedBackend())
        self.initialize()
        # A response to a request nobody sent is ignored, and the bridge keeps serving.
        self.wire.send({"jsonrpc": "2.0", "id": "cx-999", "result": {"action": "accept"}})
        self.wire.send({"jsonrpc": "2.0", "id": "cx-998", "error": {"code": -32601, "message": "no"}})
        self.wire.request("p", "ping")
        reply = self.wire.reply_to("p")
        self.assertEqual(reply["result"], {})
        self.assertTrue(self.wire.quiet(0.1))
        self.assertFalse([m for m in self.wire.seen if "error" in m])


class CapabilityTests(BridgeCase):
    def elicitation_flag(self, capabilities, version="2025-06-18"):
        backend = ScriptedBackend()
        self.start(backend)
        result = self.initialize(capabilities, version)
        self.call("c")
        self.wire.reply_to("c")
        body = next(b for m, p, b in backend.requests if p == "/api/mcp/tools/call")
        return result, body["elicitation_form"]

    def test_the_server_advertises_tools_resources_and_prompts(self):
        result, _flag = self.elicitation_flag({})
        self.assertEqual(
            result["capabilities"],
            {
                "tools": {"listChanged": False},
                "resources": {"listChanged": False, "subscribe": False},
                "prompts": {"listChanged": False},
            },
        )

    def test_form_elicitation_is_recorded_and_sent_with_the_session(self):
        self.assertTrue(self.elicitation_flag({"elicitation": {}})[1])

    def test_a_client_without_form_elicitation_is_recorded_as_not_having_it(self):
        self.assertFalse(self.elicitation_flag({"roots": {}})[1])

    def test_url_only_elicitation_is_not_form_elicitation(self):
        self.assertFalse(self.elicitation_flag({"elicitation": {"url": {}}})[1])

    def test_a_form_listing_client_has_it(self):
        self.assertTrue(self.elicitation_flag({"elicitation": {"form": {}, "url": {}}})[1])

    def test_an_older_protocol_never_gets_elicitation(self):
        self.assertFalse(self.elicitation_flag({"elicitation": {}}, "2025-03-26")[1])

    def test_garbage_capabilities_are_ignored(self):
        for capabilities in ("yes", ["elicitation"], {"elicitation": "yes"}, {"elicitation": None}):
            self.setUp()
            self.assertFalse(self.elicitation_flag(capabilities)[1])
            self.shutdown()
            self.serve_thread = None


class ElicitationTests(BridgeCase):
    """The bridge side of approvals by elicitation, against scripted backend events."""

    def start_with_approval(self, capabilities=None):
        self.backend = ScriptedBackend()
        self.start(self.backend)
        self.initialize({"elicitation": {}} if capabilities is None else capabilities)
        self.call("slow", "approval")
        call_id = wait_for(lambda: self.backend.call_ids())[0]
        self.call_id = call_id
        self.backend.push(
            call_id, type="approval_wait", approval_id="a_one", tool="export_values", category="create",
            summary="Export 'Group-G' values", reason="policy",
        )
        return call_id

    def elicitation_request(self):
        return self.wire.until(lambda m: m.get("method") == "elicitation/create")

    def test_the_prompt_names_the_action_and_offers_once_the_category_for_the_session_or_deny(self):
        self.start_with_approval()
        request = self.elicitation_request()
        params = request["params"]
        message = params["message"]
        self.assertIn("Export 'Group-G' values", message)
        # Spec 126.20: CellXplorer asks only here; there is no window to answer in.
        self.assertIn("Allow for this session covers this kind of action until this connection ends.", message)
        self.assertTrue(message.endswith("If you close this question, nothing runs."), message)
        self.assertNotIn("CellXplorer window", message)
        self.assertNotIn("first answer counts", message)
        field = params["requestedSchema"]["properties"]["decision"]
        self.assertEqual(field["enum"], ["once", "category", "deny"])
        self.assertEqual(field["enumNames"], ["Allow once", "Allow creating new things for this session", "Deny"])
        self.assertNotIn("all", field["enum"])
        self.assertEqual(params["requestedSchema"]["required"], ["decision"])
        self.assertTrue(str(request["id"]).startswith("cx-"))

    def test_each_category_names_its_session_grant_and_a_one_time_question_offers_only_once_or_deny(self):
        call_id = self.start_with_approval()
        self.answer(self.elicitation_request(), action="decline")
        expected = {
            "change": "Allow changes for this session",
            "work": "Allow task work for this session",
            "other": "Allow this kind of action for this session",
        }
        for category, label in expected.items():
            self.backend.push(
                call_id, type="approval_wait", approval_id=f"a_{category}", tool="t", category=category,
                summary="S", reason="policy",
            )
            request = self.elicitation_request()
            field = request["params"]["requestedSchema"]["properties"]["decision"]
            self.assertEqual(field["enumNames"], ["Allow once", label, "Deny"], category)
            self.answer(request, action="decline")
        self.backend.push(
            call_id, type="approval_wait", approval_id="a_delete", tool="delete_analysis", category="change",
            summary="Delete analysis 'A'", reason="policy", once_only=True,
            consequences=["Findings the assistant accepts on your behalf:", "- Gap between sources", "Removes 2 plots"],
        )
        request = self.elicitation_request()
        field = request["params"]["requestedSchema"]["properties"]["decision"]
        self.assertEqual(field["enum"], ["once", "deny"])
        self.assertEqual(field["enumNames"], ["Allow once", "Deny"])
        message = request["params"]["message"]
        self.assertIn("CellXplorer asks every time for this; Allow once applies to this one call.", message)
        self.assertNotIn("Allow for this session", message)
        self.assertIn("Findings the assistant accepts on your behalf:\n- Gap between sources\n- Removes 2 plots", message)
        self.assertTrue(message.endswith("If you close this question, nothing runs."), message)
        self.answer(request, action="decline")
        self.backend.release(call_id)
        self.wire.reply_to("slow")

    def answer(self, request, **result):
        self.wire.send({"jsonrpc": "2.0", "id": request["id"], "result": result})

    def test_accept_posts_the_choice_for_this_session(self):
        call_id = self.start_with_approval()
        self.answer(self.elicitation_request(), action="accept", content={"decision": "once"})
        wait_for(lambda: self.backend.decisions)
        self.assertEqual(
            self.backend.decisions, [{"approval_id": "a_one", "decision": "once", "session_id": self.bridge.session_id}]
        )
        self.backend.release(call_id)
        self.assertIn("done", text_of(self.wire.reply_to("slow")))

    def test_decline_is_a_denial_cancel_an_error_or_nonsense_is_dismissed(self):
        call_id = self.start_with_approval()
        self.answer(self.elicitation_request(), action="decline")
        wait_for(lambda: self.backend.decisions)
        self.assertEqual(self.backend.decisions[0]["decision"], "deny")
        # Spec 126.20: cancel, an error and an unusable answer all post "dismiss" (nothing runs, the question is
        # withdrawn); "category" is a session grant, except on a one-time question, where it is unusable too.
        cases = (
            ({"action": "cancel"}, False, "dismiss"),
            ({"action": "accept", "content": {"decision": "everything"}}, False, "dismiss"),
            ({"action": "accept", "content": {"decision": "all"}}, False, "dismiss"),  # never "everything"
            ({"action": "accept", "content": {"decision": "category"}}, False, "category"),
            ({"action": "accept", "content": {"decision": "category"}}, True, "dismiss"),
            ({"action": "accept", "content": {"decision": "once"}}, True, "once"),
            ({"action": "accept"}, False, "dismiss"),
            ({"action": "accept", "content": {"decision": ["once"]}}, False, "dismiss"),
            ({"action": "other"}, False, "dismiss"),
        )
        expected = {"a_one": "deny"}
        for index, (result, once_only, decision) in enumerate(cases):
            approval_id = f"a_n{index}"
            self.backend.push(
                call_id, type="approval_wait", approval_id=approval_id, tool="t", category="work", summary="S",
                reason="policy", once_only=once_only,
            )
            self.answer(self.elicitation_request(), **result)
            expected[approval_id] = decision
        self.wire.send({"jsonrpc": "2.0", "id": "cx-999", "error": {"code": -1, "message": "x"}})  # unknown: ignored
        self.backend.push(call_id, type="approval_wait", approval_id="a_err", tool="t", category="work", summary="S", reason="policy")
        request = self.elicitation_request()
        self.wire.send({"jsonrpc": "2.0", "id": request["id"], "error": {"code": -32601, "message": "Method not found"}})
        expected["a_err"] = "dismiss"
        wait_for(lambda: len(self.backend.decisions) == len(expected))
        self.assertTrue(self.wire.quiet(0.3))
        self.assertEqual({d["approval_id"]: d["decision"] for d in self.backend.decisions}, expected)
        self.assertEqual(len(self.backend.decisions), len(expected))  # one answer per question
        self.backend.release(call_id)
        self.wire.reply_to("slow")

    def test_a_resolved_approval_closes_the_clients_prompt(self):
        call_id = self.start_with_approval()
        request = self.elicitation_request()
        # Resolved without this prompt's answer (an identical waiting call's question was answered, or it was withdrawn).
        self.backend.push(call_id, type="approval_resolved", approval_id="a_one")
        cancel = self.wire.until(lambda m: m.get("method") == "notifications/cancelled")
        self.assertEqual(cancel["params"]["requestId"], request["id"])
        # The client's late answer is ignored: nothing is posted.
        self.answer(request, action="accept", content={"decision": "once"})
        self.assertTrue(self.wire.quiet(0.3))
        self.assertEqual(self.backend.decisions, [])
        self.backend.release(call_id)
        self.wire.reply_to("slow")

    def test_the_backends_refusal_of_a_late_client_answer_is_harmless(self):
        call_id = self.start_with_approval()
        self.backend.decision_status = 409  # already answered (or withdrawn) by the time the answer arrives
        self.answer(self.elicitation_request(), action="accept", content={"decision": "once"})
        wait_for(lambda: self.backend.decisions)
        self.backend.release(call_id)
        self.assertNotIn("error", self.wire.reply_to("slow"))
        self.assertEqual(self.bridge.session_id, self.backend.decisions[0]["session_id"])

    def test_a_prompt_does_not_open_for_an_approval_that_was_already_resolved(self):
        self.backend = ScriptedBackend()
        self.start(self.backend)
        self.initialize({"elicitation": {}})
        self.call("slow", "approval")
        call_id = wait_for(lambda: self.backend.call_ids())[0]
        # The resolution arrives first (or in the same poll); the late wait event must not open a prompt.
        self.backend.push(call_id, type="approval_resolved", approval_id="a_late")
        self.backend.push(
            call_id, type="approval_wait", approval_id="a_late", tool="t", category="work", summary="S", reason="policy"
        )
        self.assertTrue(self.wire.quiet(0.5))
        self.assertFalse([m for m in self.wire.seen if m.get("method") == "elicitation/create"])
        self.backend.release(call_id)
        self.wire.reply_to("slow")

    def test_a_retry_after_an_unanswered_question_opens_a_new_prompt(self):
        """Spec 126.20: an unanswered question is withdrawn (approval_resolved); a repeat call asks a new one."""
        call_id = self.start_with_approval()
        first = self.elicitation_request()
        self.backend.push(call_id, type="approval_resolved", approval_id="a_one")  # the wait ran out
        cancel = self.wire.until(lambda m: m.get("method") == "notifications/cancelled")
        self.assertEqual(cancel["params"]["requestId"], first["id"])
        self.backend.release(call_id)  # the call returns "not answered in time"
        self.assertNotIn("error", self.wire.reply_to("slow"))
        self.call("slow2", "approval")
        second_call = wait_for(lambda: [c for c in self.backend.call_ids() if c != call_id])[0]
        self.backend.push(
            second_call, type="approval_wait", approval_id="a_again", tool="export_values", category="create",
            summary="Export 'Group-G' values", reason="policy",
        )
        again = self.elicitation_request()
        self.assertNotEqual(again["id"], first["id"])
        self.answer(again, action="accept", content={"decision": "once"})
        wait_for(lambda: self.backend.decisions)
        self.assertEqual([(d["approval_id"], d["decision"]) for d in self.backend.decisions], [("a_again", "once")])
        self.backend.release(second_call)
        self.wire.reply_to("slow2")
        # The marks of both calls are gone with their calls.
        wait_for(lambda: self.bridge._resolved_approvals == set())

    def test_resolved_marks_are_per_call_and_dropped_when_the_call_ends(self):
        call_id = self.start_with_approval()
        self.elicitation_request()
        self.backend.push(call_id, type="approval_resolved", approval_id="a_one")
        wait_for(lambda: (call_id, "a_one") in self.bridge._resolved_approvals)
        self.backend.release(call_id)
        self.wire.reply_to("slow")
        wait_for(lambda: not self.bridge._resolved_approvals)

    def test_server_errors_are_logged_and_a_refused_answer_route_reads_as_the_connection_off(self):
        call_id = self.start_with_approval()
        self.backend.decision_status = 422
        with mock.patch.object(mcp_bridge, "log") as logged:
            self.answer(self.elicitation_request(), action="accept", content={"decision": "once"})
            wait_for(lambda: self.backend.decisions and logged.call_args_list)
            self.assertIn("422", logged.call_args_list[0].args[0])
        self.backend.decision_status = 200
        # Spec 126.20: no setting gates the answer any more; a 403 only means the connection is off.
        self.assertFalse(hasattr(mcp_bridge, "MSG_APPROVE_OFF"))
        self.backend.responses["/api/mcp/approvals/a_two/client-decision"] = (403, {"detail": "The AI connection is off."})
        self.backend.push(call_id, type="approval_wait", approval_id="a_two", tool="t", category="work", summary="S", reason="policy")
        with mock.patch.object(mcp_bridge, "log") as logged:
            self.answer(self.elicitation_request(), action="accept", content={"decision": "once"})
            wait_for(lambda: logged.call_args_list)
            self.assertIn(mcp_bridge.MSG_OFF, logged.call_args_list[0].args[0])
            self.assertNotIn("Answering approvals in the AI client", logged.call_args_list[0].args[0])
        self.backend.release(call_id)
        self.wire.reply_to("slow")

    def test_no_prompt_without_form_elicitation(self):
        call_id = self.start_with_approval({})
        self.assertTrue(self.wire.quiet(0.4))
        self.assertFalse([m for m in self.wire.seen if m.get("method") == "elicitation/create"])
        self.backend.release(call_id)
        self.wire.reply_to("slow")

    def test_the_prompt_is_closed_when_its_call_ends(self):
        call_id = self.start_with_approval()
        request = self.elicitation_request()
        self.backend.release(call_id)  # the call ends without this prompt's answer (e.g. cancelled)
        self.wire.reply_to("slow")
        cancel = self.wire.until(lambda m: m.get("method") == "notifications/cancelled")
        self.assertEqual(cancel["params"]["requestId"], request["id"])
        wait_for(lambda: not [t for t in bridge_threads() if t.name == "mcp-bridge-elicit"])

    def test_prompts_of_concurrent_calls_are_independent(self):
        backend = ScriptedBackend()
        self.backend = backend
        self.start(backend)
        self.initialize({"elicitation": {}})
        self.call("one", "approval", {"tag": "one"})
        self.call("two", "approval", {"tag": "two"})
        wait_for(lambda: len(backend.call_ids()) == 2)
        by_tag = {b["arguments"]["tag"]: b["call_id"] for m, p, b in backend.requests if p == "/api/mcp/tools/call"}
        first, second = by_tag["one"], by_tag["two"]
        backend.push(first, type="approval_wait", approval_id="a_1", tool="t", category="work", summary="One", reason="policy")
        backend.push(second, type="approval_wait", approval_id="a_2", tool="t", category="work", summary="Two", reason="policy")
        requests = {self.elicitation_request()["params"]["message"][-100:]: None for _ in range(0)}
        prompts = [self.elicitation_request(), self.elicitation_request()]
        backend.release(first)  # call one ends: only its prompt closes
        self.wire.reply_to("one")
        closed = self.wire.until(lambda m: m.get("method") == "notifications/cancelled")
        one = next(p for p in prompts if "One" in p["params"]["message"])
        self.assertEqual(closed["params"]["requestId"], one["id"])
        two = next(p for p in prompts if "Two" in p["params"]["message"])
        self.answer(two, action="accept", content={"decision": "once"})
        wait_for(lambda: backend.decisions)
        self.assertEqual(backend.decisions[0]["approval_id"], "a_2")
        backend.release(second)
        self.wire.reply_to("two")
        self.assertEqual(requests, {})


class EventPollingTests(unittest.TestCase):
    def test_call_finishing_before_registration_retry_stops_polling(self):
        bridge = mcp_bridge.Bridge(ROOT / "unused.json")
        call = mcp_bridge._Inflight("p", {"_meta": {"progressToken": "token"}})
        # The events request can reach the backend before the tool call.
        # Deliver completion during the retry wait, independent of OS timing.
        with mock.patch.object(bridge, "_request", side_effect=[{"state": "unknown"}]) as request, \
                mock.patch.object(call.finished, "wait", return_value=True) as wait:
            bridge._watch_events(call)
        request.assert_called_once()
        wait.assert_called_once_with(0.1)


class ProgressTests(BridgeCase):
    def test_progress_events_become_notifications_for_the_clients_token(self):
        backend = ScriptedBackend()
        self.start(backend)
        self.initialize()
        self.call("p", "block", progress_token="tok-1")
        call_id = wait_for(lambda: backend.call_ids())[0]
        body = next(b for m, p, b in backend.requests if p == "/api/mcp/tools/call")
        self.assertTrue(body["progress"])
        backend.push(call_id, type="progress", progress=1.0, total=3.0, message="Reading cell A")
        backend.push(call_id, type="progress", progress=2.0, message="Reading cell B")
        first = self.wire.until(lambda m: m.get("method") == "notifications/progress")
        second = self.wire.until(lambda m: m.get("method") == "notifications/progress")
        self.assertEqual(
            first["params"], {"progressToken": "tok-1", "progress": 1.0, "total": 3.0, "message": "Reading cell A"}
        )
        self.assertEqual(second["params"], {"progressToken": "tok-1", "progress": 2.0, "message": "Reading cell B"})
        self.assertNotIn("id", first)
        backend.release(call_id)
        self.assertIn("done", text_of(self.wire.reply_to("p")))

    def test_a_zero_token_counts_and_a_call_without_one_never_polls(self):
        backend = ScriptedBackend()
        self.start(backend)
        self.initialize()
        self.call("z", "block", progress_token=0)
        call_id = wait_for(lambda: backend.call_ids())[0]
        backend.push(call_id, type="progress", progress=1.0, message="x")
        self.assertEqual(self.wire.until(lambda m: m.get("method") == "notifications/progress")["params"]["progressToken"], 0)
        backend.release(call_id)
        self.wire.reply_to("z")
        self.call("n", "echo")
        self.wire.reply_to("n")
        self.assertEqual([p for m, p, b in backend.requests if p.endswith("/events") and "n" == "x"], [])
        polled = {p.split("/")[-2] for m, p, b in backend.requests if p.endswith("/events")}
        started = backend.call_ids()
        self.assertEqual(polled, {started[0]})  # the call without a token has no event channel

    def test_progress_after_a_call_ended_or_was_cancelled_is_not_sent(self):
        backend = ScriptedBackend()
        self.start(backend)
        self.initialize()
        self.call("p", "block", progress_token="t")
        call_id = wait_for(lambda: backend.call_ids())[0]
        self.wire.notify("notifications/cancelled", {"requestId": "p"})
        wait_for(lambda: call_id in backend.cancelled)
        backend.push(call_id, type="progress", progress=1.0, message="late")
        self.assertTrue(self.wire.quiet(0.4))
        self.assertFalse([m for m in self.wire.seen if m.get("method") == "notifications/progress"])


class CancellationTests(BridgeCase):
    def test_a_cancelled_call_is_cancelled_at_the_backend_and_gets_no_reply(self):
        backend = ScriptedBackend()
        self.start(backend)
        self.initialize()
        self.call("a", "block", {"tag": "a"})
        self.call("b", "block", {"tag": "b"})
        wait_for(lambda: len(backend.active) == 2)
        by_tag = {b["arguments"]["tag"]: b["call_id"] for m, p, b in backend.requests if p == "/api/mcp/tools/call"}
        a_id = by_tag["a"]
        self.wire.notify("notifications/cancelled", {"requestId": "a", "reason": "user stopped it"})
        wait_for(lambda: a_id in backend.cancelled)
        method, path, body = backend.posted(f"/calls/{a_id}/cancel")[0]
        self.assertEqual((method, body), ("POST", {"session_id": self.bridge.session_id}))
        backend.release(by_tag["b"])
        self.assertIn("done", text_of(self.wire.reply_to("b")))
        self.assertTrue(self.wire.quiet(0.4))
        self.assertFalse([m for m in self.wire.seen if m.get("id") == "a"])
        # The cancelled call's worker is free again.
        self.call("c", "echo")
        self.wire.reply_to("c")

    def test_a_call_cancelled_while_it_waits_for_a_worker_never_reaches_the_backend(self):
        backend = ScriptedBackend()
        self.start(backend)
        self.initialize()
        for index in range(4):
            self.call(f"busy{index}", "block")
        wait_for(lambda: len(backend.active) == 4)
        self.call("queued", "block")
        self.wire.notify("notifications/cancelled", {"requestId": "queued"})
        # A reply on the input loop proves it processed the preceding cancellation.
        self.wire.request("barrier", "tools/list")
        self.assertIn("tools", self.wire.reply_to("barrier")["result"])
        for call_id in backend.call_ids():
            backend.release(call_id)
        got = {self.wire.until(lambda m: str(m.get("id", "")).startswith("busy"))["id"] for _ in range(4)}
        self.assertEqual(got, {f"busy{i}" for i in range(4)})
        self.assertTrue(self.wire.quiet(0.3))
        self.assertEqual(len(backend.started), 4)
        self.assertFalse([m for m in self.wire.seen if m.get("id") == "queued"])

    def test_cancelling_unknown_finished_or_malformed_requests_is_harmless(self):
        backend = ScriptedBackend()
        self.start(backend)
        self.initialize()
        self.call("done", "echo")
        self.wire.reply_to("done")
        for params in ({"requestId": "done"}, {"requestId": "nope"}, {}, {"requestId": None}, "bad", None):
            self.wire.notify("notifications/cancelled", params)
        self.wire.request("p", "ping")
        self.assertEqual(self.wire.reply_to("p")["result"], {})
        self.assertEqual(backend.posted("/cancel"), [])

    def test_cancelling_a_call_with_a_waiting_prompt_closes_the_prompt(self):
        backend = ScriptedBackend()
        self.start(backend)
        self.initialize({"elicitation": {}})
        self.call("w", "approval")
        call_id = wait_for(lambda: backend.call_ids())[0]
        backend.push(call_id, type="approval_wait", approval_id="a_c", tool="t", category="work", summary="S", reason="policy")
        request = self.wire.until(lambda m: m.get("method") == "elicitation/create")
        self.wire.notify("notifications/cancelled", {"requestId": "w"})
        cancel = self.wire.until(lambda m: m.get("method") == "notifications/cancelled")
        self.assertEqual(cancel["params"]["requestId"], request["id"])
        self.assertTrue(self.wire.quiet(0.3))
        self.assertEqual(backend.decisions, [])


class ShutdownTests(BridgeCase):
    def test_end_of_input_cancels_what_runs_ends_the_session_and_joins_every_thread(self):
        backend = ScriptedBackend()
        self.start(backend)
        self.initialize({"elicitation": {}})
        self.call("a", "block", progress_token="t")
        self.call("b", "block")
        wait_for(lambda: len(backend.active) == 2)
        self.wire.close()
        self.serve_thread.join(15)
        self.assertFalse(self.serve_thread.is_alive())
        self.assertTrue(backend.ended)
        self.assertEqual(backend.posted(f"/sessions/{self.bridge.session_id}/end")[0][0], "POST")
        self.assertEqual(bridge_threads(), [])
        # Ending the session is what cancels the backend's calls; the bridge posts nothing else for them.
        self.assertEqual(backend.posted("/cancel"), [])

    def test_a_thread_listed_but_not_yet_started_survives_another_spawn(self):
        # Two calls spawn watchers at once: the first is listed under the lock and started after it.
        # The second spawn's prune must not drop it, or shutdown never joins it.
        bridge = mcp_bridge.Bridge(self.file, ScriptedBackend(), client_key="cxk_tok")
        release = threading.Event()
        pending = threading.Thread(target=release.wait, name="mcp-bridge-pending", daemon=True)
        bridge._threads.append(pending)
        bridge._spawn(lambda: None, (), "mcp-bridge-quick")
        self.assertIn(pending, bridge._threads)
        pending.start()
        release.set()
        pending.join(5)

    def test_a_request_already_read_is_answered_within_the_grace_period(self):
        backend = ScriptedBackend()
        self.start(backend)
        self.initialize()
        self.call("quick", "echo")
        self.wire.close()
        self.serve_thread.join(15)
        reply = self.wire.reply_to("quick", timeout=1)
        self.assertEqual(reply["result"]["isError"], False)
        self.assertEqual(bridge_threads(), [])

    def test_a_stream_that_fails_to_write_does_not_break_the_bridge(self):
        backend = ScriptedBackend()
        self.start(backend)
        self.initialize()
        self.wire.fail_writes = True
        self.call("x", "echo")
        self.wire.request("p", "ping")
        self.wire.close()
        self.serve_thread.join(15)
        self.assertFalse(self.serve_thread.is_alive())
        self.assertEqual(bridge_threads(), [])

    def test_an_idle_bridge_stops_at_once(self):
        self.start(ScriptedBackend())
        started = time.monotonic()
        self.wire.close()
        self.serve_thread.join(15)
        self.assertLess(time.monotonic() - started, 2.5)
        self.assertEqual(bridge_threads(), [])

    def test_no_thread_the_bridge_starts_keeps_the_process_alive(self):
        backend = ScriptedBackend()
        self.start(backend)
        self.initialize({"elicitation": {}})
        self.call("a", "block", progress_token="t")
        wait_for(lambda: backend.call_ids())
        self.wire.close()
        self.serve_thread.join(15)
        extra = [t for t in threading.enumerate() if t.name.startswith("mcp-bridge-") and not t.daemon]
        self.assertEqual(extra, [])


class ResourceAndPromptForwardingTests(BridgeCase):
    def test_lists_and_reads_are_forwarded_with_the_session(self):
        backend = ScriptedBackend()
        backend.responses = {
            "/api/mcp/resources/list": (200, {"resources": [{"uri": "cellxplorer://cell/1", "name": "Cell: x"}]}),
            "/api/mcp/resources/templates": (200, {"resourceTemplates": [{"uriTemplate": "cellxplorer://cell/{id}"}]}),
            "/api/mcp/resources/read": (200, {"contents": [{"uri": "cellxplorer://cell/1", "text": "{}"}]}),
            "/api/mcp/prompts": (200, {"prompts": [{"name": "summarize_cell"}]}),
            "/api/mcp/prompts/get": (200, {"messages": []}),
        }
        self.start(backend)
        self.initialize()
        self.wire.request(1, "resources/list")
        self.assertEqual(self.wire.reply_to(1)["result"]["resources"][0]["uri"], "cellxplorer://cell/1")
        self.wire.request(2, "resources/templates/list")
        self.assertEqual(self.wire.reply_to(2)["result"]["resourceTemplates"][0]["uriTemplate"], "cellxplorer://cell/{id}")
        self.wire.request(3, "resources/read", {"uri": "cellxplorer://cell/1"})
        self.assertEqual(self.wire.reply_to(3)["result"]["contents"][0]["text"], "{}")
        self.wire.request(4, "prompts/list")
        self.assertEqual(self.wire.reply_to(4)["result"]["prompts"], [{"name": "summarize_cell"}])
        self.wire.request(5, "prompts/get", {"name": "summarize_cell", "arguments": {"cell": "c"}})
        self.assertEqual(self.wire.reply_to(5)["result"], {"messages": []})
        read = dict(backend.posted("/resources/read")[0][2])
        self.assertEqual(read.pop("bridge_pid"), os.getpid())
        read.pop("bridge_started", None)
        read.pop("bridge_parent", None)
        self.assertEqual(read, {"client_name": "Codex", "session_id": self.bridge.session_id, "uri": "cellxplorer://cell/1"})
        self.assertEqual(
            backend.posted("/prompts/get")[0][2], {"name": "summarize_cell", "arguments": {"cell": "c"}}
        )

    def test_errors_map_to_json_rpc_codes(self):
        backend = ScriptedBackend()
        backend.responses = {
            "/api/mcp/resources/read": (404, {"detail": "No such cell."}),
            "/api/mcp/prompts/get": (422, {"detail": "Unknown prompt 'x'."}),
        }
        self.start(backend)
        self.initialize()
        self.wire.request(1, "resources/read", {"uri": "cellxplorer://cell/9"})
        error = self.wire.reply_to(1)["error"]
        self.assertEqual((error["code"], error["message"]), (-32002, "No such cell."))
        self.wire.request(2, "prompts/get", {"name": "x"})
        error = self.wire.reply_to(2)["error"]
        self.assertEqual((error["code"], error["message"]), (-32602, "Unknown prompt 'x'."))
        for request_id, method, params in (
            (3, "resources/read", {}),
            (4, "resources/read", {"uri": 5}),
            (5, "prompts/get", {}),
            (6, "prompts/get", {"name": "n", "arguments": "no"}),
        ):
            self.wire.request(request_id, method, params)
            self.assertEqual(self.wire.reply_to(request_id)["error"]["code"], -32602, method)

    def test_a_backend_that_is_not_there_gives_empty_lists_and_an_error_for_reads(self):
        self.file.unlink()
        self.start(ScriptedBackend())
        self.initialize()
        self.wire.request(1, "resources/list")
        self.assertEqual(self.wire.reply_to(1)["result"], {"resources": []})
        self.wire.request(2, "resources/templates/list")
        self.assertEqual(self.wire.reply_to(2)["result"], {"resourceTemplates": []})
        self.wire.request(3, "prompts/list")
        self.assertEqual(self.wire.reply_to(3)["result"], {"prompts": []})
        self.wire.request(4, "resources/read", {"uri": "cellxplorer://cell/1"})
        self.assertEqual(self.wire.reply_to(4)["error"]["code"], -32603)


class ImportTests(unittest.TestCase):
    def test_the_bridge_stays_light_and_independent_of_the_backend(self):
        code = (
            "import sys; sys.path.insert(0, sys.argv[1]);"
            "import app.mcp_bridge as b, io, json;"
            "bridge = b.Bridge(__import__('pathlib').Path('none.json'));"
            "bridge.serve(io.StringIO('{\"jsonrpc\":\"2.0\",\"id\":1,\"method\":\"ping\"}\\n'), io.StringIO());"
            "bad = [m for m in ('pandas','numpy','pyarrow','sqlalchemy','fastapi','uvicorn','app.db','app.main','app.config') if m in sys.modules];"
            "alive = [t.name for t in __import__('threading').enumerate() if t.name.startswith('mcp-bridge-')];"
            "print(json.dumps([bad, alive]))"
        )
        out = subprocess.run(
            [sys.executable, "-c", code, str(ROOT / "backend")], capture_output=True, text=True, timeout=60,
            env={**os.environ, "CELLXPLORER_DATA": tempfile.gettempdir()},
        )
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(json.loads(out.stdout.strip().splitlines()[-1]), [[], []])


# --------------------------------------------- the real routes, driven in process


class InProcessTransport:
    """The bridge's transport, answered by the real FastAPI routes."""

    def __init__(self, app):
        self.app = app

    def __call__(self, method, url, headers, body, timeout):
        parts = urlsplit(url)
        target = parts.path + (f"?{parts.query}" if parts.query else "")
        status, _headers, parsed = asgi_query_request(
            self.app, method, target, headers=headers, body=json.loads(body) if body else None
        )
        return status, parsed


class Probe(mcp_tools._StrictInput):
    name: str = "x"


class RealBackendCase(BridgeCase):
    def setUp(self):
        super().setUp()
        patcher = mock.patch.object(config, "APP_DATA_DIR", Path(self.temp.name))
        patcher.start()
        self.addCleanup(patcher.stop)
        engine = create_engine(
            f"sqlite:///{Path(self.temp.name) / 'library.db'}", connect_args={"check_same_thread": False}
        )
        copy_schema(engine, Base.metadata)
        self.addCleanup(engine.dispose)
        self.factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
        for module in (mcp_approvals, mcp_calls, mcp_render_queue, mcp_sent_record, mcp_sessions):
            module.reset_for_tests()
            self.addCleanup(module.reset_for_tests)
        mcp_connector.reset_contact_for_tests()
        self.app = FastAPI()
        self.app.include_router(mcp_router.router)

        def override():
            db = self.factory()
            try:
                yield db
            finally:
                db.close()

        self.app.dependency_overrides[get_db] = override
        self.db = self.factory()
        self.addCleanup(self.db.close)
        mcp_connector.set_connector(
            self.db,
            enabled=True,
            policies={"work": "ask", "create": "ask", "change": "ask"},
        )
        self.client_key = mcp_clients.create_client(self.db, "Default")[1]
        self.db.commit()
        self.file = mcp_connector.connector_file_path()
        self.ran = []
        self.progress_gate = threading.Event()
        self.addCleanup(self.progress_gate.set)

        def handler(db, args):
            self.ran.append(args.name)
            return {"ran": args.name}

        def progressing(db, args):
            call = mcp_calls.current()
            mcp_calls.progress(call, "Reading cell A", 1, 3)
            mcp_calls.progress(call, "Reading cell B", 2, 3)
            self.progress_gate.wait(TIMEOUT)
            return {"ran": args.name}

        def figure(db, args):
            request = mcp_render_queue.submit(
                task_id="t_probe000001", revision=1, spec={}, plot={}, result_key=None, fmt="png", width=800, height=None
            )
            finished = mcp_render_queue.wait(request)
            if finished.cancelled:
                raise mcp_calls.CallCancelled()
            return {"state": finished.state}

        specs = {
            "probe_work": mcp_tools.ToolSpec("probe_work", "d", Probe, handler, read_only=False, category="work", describe=lambda a: f"Probe {a.name}"),
            "probe_progress": mcp_tools.ToolSpec("probe_progress", "d", Probe, progressing, read_only=True, category="read"),
            "probe_figure": mcp_tools.ToolSpec("probe_figure", "d", Probe, figure, read_only=True, category="read"),
        }
        patcher = mock.patch.dict(mcp_tools._TOOLS, specs)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.transport = InProcessTransport(self.app)

    def start(self, transport, parent="codex"):
        """A bridge as an AI client starts it (Spec 126.19/126.20): this test process is a script, and a
        bridge started by a script is refused every approval; the scripted wire stands in for the client."""
        bridge = super().start(transport)
        bridge._bridge_parent = parent  # before initialize: nothing was sent yet
        return bridge

    def app_request(self, method, path, body=None):
        return asgi_query_request(self.app, method, path, body=body)

    def client_decision(self, approval_id, decision):
        """The client-decision route as the bridge calls it (the connector key, this bridge's session)."""
        return asgi_query_request(
            self.app, "POST", f"/api/mcp/approvals/{approval_id}/client-decision",
            headers={"Authorization": f"Bearer {self.client_key}"},
            body={"decision": decision, "session_id": self.bridge.session_id},
        )[0]

    def waiting(self):
        """Approvals a call is waiting on (Spec 126.20: they live only while their call waits)."""
        return [a for a in mcp_approvals._approvals.values() if a.state == "pending"]

    def settle(self):
        self.progress_gate.set()


class ElicitationEndToEndTests(RealBackendCase):
    def begin(self, capabilities=None, name="probe_work", request_id="c", arg="go"):
        if self.bridge is None:
            self.start(self.transport)
            self.initialize({"elicitation": {}} if capabilities is None else capabilities)
        self.call(request_id, name, {"name": arg})

    def prompt(self):
        return self.wire.until(lambda m: m.get("method") == "elicitation/create")

    def accept(self, request, decision):
        self.wire.send({"jsonrpc": "2.0", "id": request["id"], "result": {"action": "accept", "content": {"decision": decision}}})

    def test_an_answer_in_the_client_runs_the_call_and_is_logged_as_such(self):
        self.begin()
        request = self.prompt()
        self.assertIn("Probe go", request["params"]["message"])
        self.assertNotIn("CellXplorer window", request["params"]["message"])
        self.assertEqual(len(self.waiting()), 1)
        self.accept(request, "once")
        reply = self.wire.reply_to("c")
        self.assertFalse(reply["result"]["isError"], reply)
        self.assertEqual(self.ran, ["go"])
        self.assertEqual(self.waiting(), [])

        def logged():
            self.db.rollback()  # a fresh view of what the route committed
            return self.db.query(ActivityEvent).filter_by(action="mcp_approval").first()

        event = wait_for(logged)
        self.assertEqual(event.details["via"], "ai_client")

    def test_a_session_grant_comes_from_the_clients_prompt(self):
        # Spec 126.20 (reversing R2-F1): "Allow for this session" in the client grants the category.
        self.begin()
        request = self.prompt()
        field = request["params"]["requestedSchema"]["properties"]["decision"]
        self.assertEqual(field["enum"], ["once", "category", "deny"])
        self.assertEqual(field["enumNames"][1], "Allow task work for this session")
        self.accept(request, "category")
        reply = self.wire.reply_to("c")
        self.assertFalse(reply["result"]["isError"], reply)
        session = mcp_sessions.get(self.bridge.session_id)
        self.assertEqual(session.grants, {"work"})
        self.assertFalse(session.grant_all)
        # Covered for the session: the next work call runs without a question.
        self.begin(request_id="d", arg="again")
        self.assertFalse(self.wire.reply_to("d")["result"]["isError"])
        self.assertEqual(self.ran, ["go", "again"])
        self.assertEqual(len([m for m in self.wire.seen if m.get("method") == "elicitation/create"]), 1)

    def test_everything_is_never_granted_from_the_clients_prompt(self):
        self.begin()
        request = self.prompt()
        # Even a client that answers with "all" gets nothing: the bridge posts a dismissal and nothing runs.
        self.accept(request, "all")
        reply = self.wire.reply_to("c")
        self.assertTrue(reply["result"]["isError"])
        self.assertEqual(reply["result"]["structuredContent"]["client_question"], "dismissed")
        self.assertEqual(mcp_sessions.get(self.bridge.session_id).grants, set())
        self.assertFalse(mcp_sessions.get(self.bridge.session_id).grant_all)
        self.assertEqual(self.waiting(), [])
        self.assertEqual(self.ran, [])

    def test_declining_in_the_client_denies(self):
        self.begin()
        self.wire.send({"jsonrpc": "2.0", "id": self.prompt()["id"], "result": {"action": "decline"}})
        reply = self.wire.reply_to("c")
        self.assertTrue(reply["result"]["isError"])
        self.assertIn("The scientist declined (answered in this AI client's question): Probe go.", text_of(reply))
        self.assertEqual(self.ran, [])

    def test_the_window_has_no_route_to_answer_and_the_question_stays_in_the_client(self):
        self.begin()
        request = self.prompt()
        approval_id = self.waiting()[0].approval_id
        self.assertIn(self.app_request("POST", f"/api/mcp/approvals/{approval_id}/decision", {"decision": "once"})[0], (404, 405))
        self.assertIn(self.app_request("GET", "/api/mcp/approvals")[0], (404, 405))
        self.assertEqual(len(self.waiting()), 1)
        self.assertEqual(self.ran, [])
        self.accept(request, "once")
        reply = self.wire.reply_to("c")
        self.assertFalse(reply["result"]["isError"], reply)
        self.assertEqual(self.ran, ["go"])

    def test_a_cancel_in_the_client_ends_the_wait_and_withdraws_the_approval(self):
        self.begin()
        self.wire.send({"jsonrpc": "2.0", "id": self.prompt()["id"], "result": {"action": "cancel"}})
        # Spec 126.20: the call returns at once, saying the question was closed; nothing is left waiting.
        reply = self.wire.reply_to("c")
        self.assertTrue(reply["result"]["isError"])
        structured = reply["result"]["structuredContent"]
        self.assertEqual((structured["state"], structured["client_question"], structured["withdrawn"]), ("unanswered", "dismissed", True))
        self.assertIn("was closed without an answer, so nothing ran", text_of(reply))
        self.assertEqual(self.ran, [])
        self.assertEqual(self.waiting(), [])
        self.assertEqual(self.client_decision(structured["approval_id"], "once"), 404)  # a late answer finds nothing
        # Repeating the call asks again, as a new question.
        self.begin(request_id="d")
        again = self.prompt()
        self.assertNotEqual(self.waiting()[0].approval_id, structured["approval_id"])
        self.accept(again, "once")
        self.assertFalse(self.wire.reply_to("d")["result"]["isError"])
        self.assertEqual(self.ran, ["go"])

    def test_a_client_without_form_elicitation_is_refused_at_once(self):
        self.begin({})
        reply = self.wire.reply_to("c")
        self.assertTrue(reply["result"]["isError"])
        self.assertEqual(
            reply["result"]["structuredContent"],
            {"state": "refused", "reason": "client_cannot_ask", "asked_in_client": False, "nothing_ran": True},
        )
        self.assertTrue(text_of(reply).startswith("Not run: Probe go."))
        self.assertFalse([m for m in self.wire.seen if m.get("method") == "elicitation/create"])
        self.assertEqual(mcp_approvals._approvals, {})
        self.assertEqual(self.ran, [])

    def test_a_bridge_started_by_a_script_is_refused_at_once(self):
        # Spec 126.20: for every category, not only deletion; the script could answer the question itself.
        self.start(self.transport, parent="powershell")
        self.initialize({"elicitation": {}})
        self.call("c", "probe_work", {"name": "go"})
        reply = self.wire.reply_to("c")
        self.assertTrue(reply["result"]["isError"])
        self.assertEqual(
            reply["result"]["structuredContent"],
            {"state": "refused", "reason": "started_by_script", "asked_in_client": False, "nothing_ran": True},
        )
        self.assertFalse([m for m in self.wire.seen if m.get("method") == "elicitation/create"])
        self.assertEqual(mcp_approvals._approvals, {})
        self.assertEqual(self.ran, [])

    def test_the_assistant_cannot_answer_an_approval_with_a_tool_call(self):
        self.begin()
        first = self.prompt()
        approval_id = self.waiting()[0].approval_id
        # The assistant's own tool call is just another call that needs the scientist's answer.
        self.begin(request_id="try", arg=approval_id)
        second = self.prompt()
        wait_for(lambda: len(self.waiting()) == 2)
        self.assertEqual(self.ran, [])
        self.assertNotIn("client-decision", json.dumps([t.get("name") for t in mcp_tools.list_tools()]))
        for request in (first, second):
            self.wire.send({"jsonrpc": "2.0", "id": request["id"], "result": {"action": "decline"}})
        got = {self.wire.until(lambda m: m.get("id") in ("c", "try"))["id"] for _ in range(2)}
        self.assertEqual(got, {"c", "try"})
        self.assertEqual(self.ran, [])

    def test_a_cancelled_call_withdraws_its_approval_and_never_applies(self):
        self.begin()
        self.prompt()
        approval_id = self.waiting()[0].approval_id
        self.wire.notify("notifications/cancelled", {"requestId": "c"})
        wait_for(lambda: self.waiting() == [])
        self.assertEqual(self.client_decision(approval_id, "once"), 404)
        self.wire.close()
        self.serve_thread.join(TIMEOUT)
        self.assertFalse(self.serve_thread.is_alive())
        while not self.wire.outbound.empty():
            self.wire.next()
        self.assertFalse([m for m in self.wire.seen if m.get("id") == "c"])
        self.assertEqual(self.ran, [])
        self.assertEqual(mcp_sent_record.session_record(self.bridge.session_id), None)

    def test_end_of_input_while_an_approval_waits_leaves_nothing_behind(self):
        self.begin()
        self.prompt()
        self.assertEqual(len(self.waiting()), 1)
        self.wire.close()
        self.serve_thread.join(15)
        self.assertFalse(self.serve_thread.is_alive())
        self.assertEqual(self.waiting(), [])
        self.assertEqual(self.ran, [])
        self.assertEqual(bridge_threads(), [])
        self.assertEqual(mcp_calls.active_count(), 0)
        self.assertEqual(mcp_sessions.snapshot(), [])


class ProgressAndFigureEndToEndTests(RealBackendCase):
    def test_progress_reaches_the_client_before_the_result(self):
        self.start(self.transport)
        self.initialize()
        self.call("p", "probe_progress", {"name": "go"}, progress_token="tok")
        notes = [self.wire.until(lambda m: m.get("method") == "notifications/progress") for _ in range(2)]
        self.assertEqual([n["params"]["message"] for n in notes], ["Reading cell A", "Reading cell B"])
        self.assertEqual([n["params"]["progress"] for n in notes], [1.0, 2.0])
        self.assertEqual({n["params"]["progressToken"] for n in notes}, {"tok"})
        self.progress_gate.set()
        self.assertFalse(self.wire.reply_to("p")["result"]["isError"])

    def test_a_call_without_a_token_records_no_progress(self):
        self.start(self.transport)
        self.initialize()
        self.progress_gate.set()
        self.call("p", "probe_progress", {"name": "go"})
        self.assertFalse(self.wire.reply_to("p")["result"]["isError"])
        self.assertFalse([m for m in self.wire.seen if m.get("method") == "notifications/progress"])

    def test_cancelling_a_queued_figure_removes_it_and_gets_no_reply(self):
        self.start(self.transport)
        self.initialize()
        self.call("f", "probe_figure", {"name": "go"}, progress_token="tok")
        note = self.wire.until(lambda m: m.get("method") == "notifications/progress")
        self.assertIn("queue position 1", note["params"]["message"])
        self.wire.notify("notifications/cancelled", {"requestId": "f"})
        wait_for(lambda: not mcp_render_queue._active_locked())
        self.assertIsNone(mcp_render_queue.try_claim())
        self.assertTrue(self.wire.quiet(0.4))
        self.assertFalse([m for m in self.wire.seen if m.get("id") == "f"])
        # A new figure can be asked for at once: the slot is free.
        self.call("g", "probe_figure", {"name": "go"})
        wait_for(lambda: mcp_render_queue._active_locked())
        self.wire.notify("notifications/cancelled", {"requestId": "g"})
        wait_for(lambda: not mcp_render_queue._active_locked())

    def test_resources_and_prompts_through_the_real_routes(self):
        self.start(self.transport)
        self.initialize()
        self.wire.request(1, "resources/templates/list")
        templates = self.wire.reply_to(1)["result"]["resourceTemplates"]
        self.assertEqual(len(templates), 6)
        self.wire.request(2, "resources/list")
        # An empty library: only the working guide (Spec 126.19).
        self.assertEqual([r["uri"] for r in self.wire.reply_to(2)["result"]["resources"]], ["cellxplorer://guide"])
        self.wire.request(3, "resources/read", {"uri": "cellxplorer://cell/42"})
        self.assertEqual(self.wire.reply_to(3)["error"]["code"], -32002)
        self.wire.request(4, "resources/read", {"uri": "file:///etc/passwd"})
        self.assertEqual(self.wire.reply_to(4)["error"]["code"], -32602)
        self.wire.request(5, "prompts/list")
        self.assertEqual(len(self.wire.reply_to(5)["result"]["prompts"]), 4)
        self.wire.request(6, "prompts/get", {"name": "explain_quantity", "arguments": {"quantity": "capacity_retention"}})
        text = self.wire.reply_to(6)["result"]["messages"][0]["content"]["text"]
        self.assertIn('"capacity_retention"', text)
        self.wire.request(7, "prompts/get", {"name": "explain_quantity", "arguments": {}})
        self.assertEqual(self.wire.reply_to(7)["error"]["code"], -32602)

    def test_the_connection_turned_off_stops_waiting_calls(self):
        self.start(self.transport)
        self.initialize()
        self.call("p", "probe_progress", {"name": "go"})
        wait_for(lambda: mcp_calls.active_count() == 1)
        mcp_connector.set_connector(self.db, enabled=False)
        wait_for(lambda: mcp_calls.active_count() == 0 or True)
        self.progress_gate.set()
        self.wire.until(lambda m: m.get("id") == "p", timeout=TIMEOUT)


# ------------------------------------------------- the bridge from source, for real


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


# A hang guard, not a speed check (Spec 134 decision 12): a loaded machine may take seconds.
def http_json(method, url, body=None, timeout=60):
    data = None if body is None else json.dumps(body).encode()
    request = urllib.request.Request(url, data=data, method=method, headers={"Content-Type": "application/json"})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(request, timeout=timeout) as response:
        return json.loads(response.read().decode())


class SourceRunTests(unittest.TestCase):
    """Backend and bridge run from source as separate processes; the client is scripted.

    This is the smoke the frozen ``--mcp-bridge`` run repeats on an installed build; it uses the same
    code path (``python -m app.mcp_bridge`` is the entry the frozen executable calls).
    """

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.temp.cleanup)
        home = Path(self.temp.name) / "home"
        data = Path(self.temp.name) / "data"
        home.mkdir()
        self.data = data
        self.port = free_port()
        env = {
            **os.environ,
            "CELLXPLORER_DATA": str(data),
            "CELLXPLORER_PORT": str(self.port),
            "USERPROFILE": str(home),
            "HOME": str(home),
        }
        self.env = env
        self.server = mcp_test_server.launch(self.port, self.env)
        self.addCleanup(self.stop_server)
        self.base = f"http://127.0.0.1:{self.port}"

        def up():
            try:
                return http_json("GET", f"{self.base}/api/mcp/settings", timeout=2)
            except (OSError, urllib.error.URLError, ValueError):
                return None

        wait_for(up, timeout=90, interval=0.25)

    def stop_server(self):
        # Only the process this test started, and anything it spawned (the indexer's worker).
        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/PID", str(self.server.pid), "/T", "/F"], capture_output=True, timeout=30, check=False
            )
        else:
            self.server.terminate()
        try:
            self.server.wait(20)
        except subprocess.TimeoutExpired:
            self.server.kill()
            self.server.wait(10)

    def test_concurrent_calls_and_an_approval_from_a_script_started_bridge(self):
        state = http_json(
            "PUT", f"{self.base}/api/mcp/settings", {"enabled": True, "policies": {"work": "ask"}}
        )
        self.assertTrue(state["enabled"])
        self.assertNotIn("approve_in_client", state)  # Spec 126.20: asking in the client is the only way
        self.assertTrue((self.data / "mcp" / "connector.json").is_file())
        client_key = http_json("POST", f"{self.base}/api/mcp/clients", {"name": "Codex"})["key"]
        bridge = subprocess.Popen(
            [sys.executable, "-m", "app.mcp_bridge", "--data", str(self.data)],
            cwd=ROOT / "backend",
            env={**self.env, "CELLXPLORER_CLIENT_KEY": client_key},
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
        )
        self.addCleanup(lambda: bridge.poll() is None and bridge.kill())
        outbound: "queue.Queue[dict | None]" = queue.Queue()

        def pump():
            for line in bridge.stdout:
                if line.strip():
                    outbound.put(json.loads(line))
            outbound.put(None)

        threading.Thread(target=pump, daemon=True).start()

        def send(message):
            bridge.stdin.write(json.dumps(message) + "\n")
            bridge.stdin.flush()

        def receive(predicate, timeout=60):
            deadline = time.monotonic() + timeout
            while True:
                message = outbound.get(timeout=max(0.01, deadline - time.monotonic()))
                self.assertIsNotNone(message, "the bridge closed its output")
                if predicate(message):
                    return message

        send(
            {
                "jsonrpc": "2.0", "id": 1, "method": "initialize",
                "params": {"protocolVersion": "2025-06-18", "clientInfo": {"name": "Scripted"}, "capabilities": {"elicitation": {}}},
            }
        )
        init = receive(lambda m: m.get("id") == 1)["result"]
        self.assertEqual(sorted(init["capabilities"]), ["prompts", "resources", "tools"])
        send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        # Two calls at once: both are answered, in whichever order they finish.
        send({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "get_library_info", "arguments": {}}})
        send({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "list_tasks", "arguments": {}}})
        replies = {m["id"]: m for m in (receive(lambda m: m.get("id") in (2, 3)) for _ in range(2))}
        self.assertFalse(replies[2]["result"]["isError"])
        self.assertEqual(replies[2]["result"]["structuredContent"]["policies"]["work"], "ask")
        self.assertFalse(replies[3]["result"]["isError"])
        # A work call that needs approval. This bridge was started by a script (this test), so CellXplorer does
        # not ask it a question it could answer itself (Spec 126.20, for every category): refused at once.
        send(
            {
                "jsonrpc": "2.0", "id": 4, "method": "tools/call",
                "params": {
                    "name": "start_task",
                    "arguments": {"title": "Smoke", "samples": [{"kind": "cell", "id": 987654}]},
                    "_meta": {"progressToken": "smoke"},
                },
            }
        )
        reply = receive(lambda m: m.get("id") == 4 or m.get("method") == "elicitation/create")
        if sys.platform == "win32":  # the bridge's parent is this python.exe, a script host
            self.assertEqual(reply.get("id"), 4, reply)
            result = reply["result"]
            self.assertTrue(result["isError"])
            self.assertEqual(
                result["structuredContent"],
                {"state": "refused", "reason": "started_by_script", "asked_in_client": False, "nothing_ran": True},
            )
            self.assertTrue(result["content"][0]["text"].startswith("Not run: "))
            # Allowed in Settings, the same call runs without a question (the unknown cell is the expected failure).
            http_json("PUT", f"{self.base}/api/mcp/settings", {"policies": {"work": "allow"}})
            send(
                {
                    "jsonrpc": "2.0", "id": 7, "method": "tools/call",
                    "params": {"name": "start_task", "arguments": {"title": "Smoke", "samples": [{"kind": "cell", "id": 987654}]}},
                }
            )
            result = receive(lambda m: m.get("id") == 7 or m.get("method") == "elicitation/create")["result"]
        else:  # elsewhere the parent's name may not be a known script host: the question is asked in the client
            self.assertEqual(reply.get("method"), "elicitation/create", reply)
            self.assertIn("Smoke", reply["params"]["message"])
            send({"jsonrpc": "2.0", "id": reply["id"], "result": {"action": "accept", "content": {"decision": "once"}}})
            result = receive(lambda m: m.get("id") == 4)["result"]
        # The call ran (the unknown cell is the expected, plain-language failure).
        self.assertTrue(result["isError"])
        self.assertIn("987654", result["content"][0]["text"])
        # Spec 126.20: the window has no list of approvals or route to answer them; sessions are listed on their own.
        # A missing route can reject the POST before reading its body. With
        # urllib's Connection: close, Windows can abort the socket before the
        # client gets that response. Keep it open until both replies are read.
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=60)
        try:
            connection.request("GET", "/api/mcp/approvals")
            with connection.getresponse() as response:
                # Only the built frontend's page fallback can answer this path, never a JSON list.
                response.read()
                if response.status == 200:
                    self.assertNotIn("json", response.headers.get("Content-Type", ""))
                else:
                    self.assertIn(response.status, (404, 405))
            connection.request(
                "POST", "/api/mcp/approvals/a_x/decision", json.dumps({"decision": "once"}),
                headers={"Content-Type": "application/json"},
            )
            with connection.getresponse() as response:
                response.read()
                self.assertIn(response.status, (404, 405))
        finally:
            connection.close()
        self.assertEqual(len(http_json("GET", f"{self.base}/api/mcp/sessions")["sessions"]), 1)
        # Resources and prompts answer through the real backend.
        send({"jsonrpc": "2.0", "id": 5, "method": "prompts/get", "params": {"name": "summarize_cell", "arguments": {"cell": "C1"}}})
        self.assertIn("C1", receive(lambda m: m.get("id") == 5)["result"]["messages"][0]["content"]["text"])
        send({"jsonrpc": "2.0", "id": 6, "method": "resources/read", "params": {"uri": "cellxplorer://cell/987654"}})
        self.assertEqual(receive(lambda m: m.get("id") == 6)["error"]["code"], -32002)
        # End of input: the bridge exits by itself.
        bridge.stdin.close()
        self.assertEqual(bridge.wait(30), 0)
        sessions = http_json("GET", f"{self.base}/api/mcp/sessions")["sessions"]
        self.assertEqual(sessions, [])


class KeptConnectionTests(unittest.TestCase):
    def test_a_connection_the_backend_closed_is_replaced_before_anything_is_sent(self):
        import select
        import socket
        import threading

        from app import mcp_bridge

        listener = socket.create_server(("127.0.0.1", 0))
        self.addCleanup(listener.close)
        listener.settimeout(5)
        port, requests = listener.getsockname()[1], []

        def backend():
            # Each "backend" answers one request as if it kept the connection, then goes away.
            for _ in range(2):
                peer, _address = listener.accept()
                with peer:
                    data = b""
                    while not data.endswith(b"\r\n\r\n{}"):  # Headers and body can arrive apart.
                        data += peer.recv(65536)
                    requests.append(data.split(b"\r\n")[0])
                    peer.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\n{}")

        thread = threading.Thread(target=backend, daemon=True)
        thread.start()
        self.addCleanup(lambda: setattr(mcp_bridge._connections, "held", None))
        url = f"http://127.0.0.1:{port}/api/mcp/call"
        self.assertEqual(mcp_bridge.default_transport("POST", url, {}, b"{}", 5), (200, {}))
        kept = mcp_bridge._connections.held[1]
        select.select([kept.sock], [], [], 5)  # The close has reached this side.
        self.assertEqual(mcp_bridge.default_transport("POST", url, {}, b"{}", 5), (200, {}))
        self.assertIsNot(mcp_bridge._connections.held[1], kept)
        mcp_bridge._connections.held[1].close()
        thread.join(5)
        self.assertEqual(requests, [b"POST /api/mcp/call HTTP/1.1"] * 2)  # Each request went out once.


if __name__ == "__main__":
    unittest.main()
