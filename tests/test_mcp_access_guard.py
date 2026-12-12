"""Window token, Host check, client keys, connection test and client setup (Spec 126.14)."""

import asyncio
import http.client
import json
import logging
import os
import socket
import subprocess
import sys
import time
import tempfile
import textwrap
import threading
import tomllib
import unittest
from pathlib import Path
from unittest import mock

from fastapi import FastAPI

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("CELLXPLORER_DATA", str(ROOT / ".test-cellxplorer"))
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT))

from app import api_guard
from app.db import get_db
from app.models import AppSetting
from app.routers import mcp as mcp_router
from app.services import (
    mcp_approvals,
    mcp_client_config,
    mcp_client_test,
    mcp_clients,
    mcp_connector,
    mcp_sessions,
    mcp_tools,
)
from tests import test_mcp_approvals as approvals_base
from tests.mcp_client_answer import call_id as new_call_id

SESSION = approvals_base.SESSION
OTHER = approvals_base.OTHER
TOKEN = "window-token-for-tests-0123456789"


def asgi(app, method, path, *, headers=None, body=None, host="127.0.0.1:8642"):
    """One in-process request with a chosen ``Host`` header."""
    payload = b"" if body is None else json.dumps(body).encode()
    raw = [(k.lower().encode(), v.encode()) for k, v in (headers or {}).items()]
    if body is not None:
        raw.append((b"content-type", b"application/json"))
    target, _, query = path.partition("?")
    scope = {
        "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": method,
        "path": target, "raw_path": target.encode(), "query_string": query.encode(),
        "headers": raw + [(b"host", host.encode())], "scheme": "http",
        "server": ("127.0.0.1", 8642), "client": ("127.0.0.1", 50000),
    }
    sent = []
    messages = [{"type": "http.request", "body": payload, "more_body": False}]

    async def receive():
        return messages.pop(0) if messages else {"type": "http.disconnect"}

    async def send(message):
        sent.append(message)

    asyncio.run(app(scope, receive, send))
    start = next(m for m in sent if m["type"] == "http.response.start")
    data = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
    kinds = {k.decode().lower(): v.decode() for k, v in start["headers"]}
    return start["status"], json.loads(data) if data and "json" in kinds.get("content-type", "") else None


class GuardedAppBase(approvals_base.ApprovalBase):
    """The AI-connection router behind the real guards, with the connection on."""

    def setUp(self):
        super().setUp()
        mcp_clients.reset_for_tests()
        self.addCleanup(mcp_clients.reset_for_tests)
        self.app = FastAPI()
        self.app.middleware("http")(api_guard.token_guard)
        self.app.middleware("http")(api_guard.host_guard)
        self.app.include_router(mcp_router.router)

        @self.app.get("/api/health")
        def health():
            return {"ok": True}

        def override():
            yield self.db

        self.app.dependency_overrides[get_db] = override
        mcp_connector.set_connector(self.db, enabled=True)
        self.key = mcp_clients.create_client(self.db, "Default")[1]
        self.db.commit()

    def request(self, method, path, body=None, *, window=False, key=None, host="127.0.0.1:8642"):
        headers = {}
        if window:
            headers[api_guard.TOKEN_HEADER] = TOKEN
        if key:
            headers["Authorization"] = f"Bearer {key}"
        return asgi(self.app, method, path, headers=headers, body=body, host=host)

    def start_waiting_call(self, name, client_id):
        """A create call from an asking client, waiting for the scientist's answer in the client (Spec 126.20).

        Returns the waiting approval's ID and a function that joins the call and returns its result.
        """
        patcher = mock.patch.object(mcp_approvals, "WAIT_SECONDS", 5.0)
        patcher.start()
        self.addCleanup(patcher.stop)
        out = {}

        def run():
            db = self.factory()
            try:
                out["result"] = mcp_tools.call_tool(
                    db, "probe_create", {"name": name}, "A", SESSION, call_id=new_call_id(), elicitation_form=True,
                    client_id=client_id,
                )
            finally:
                db.close()

        announced = threading.Event()
        emit = mcp_approvals.mcp_calls.emit

        def observe(call, event):
            emit(call, event)
            if event["type"] == "approval_wait":
                announced.set()

        thread = threading.Thread(target=run)
        with mock.patch.object(mcp_approvals.mcp_calls, "emit", observe):
            thread.start()
            self.addCleanup(thread.join, 10)
            self.assertTrue(announced.wait(5))
        self.assertEqual(len(self.waiting()), 1)

        def finish():
            thread.join(10)
            return out["result"]

        return self.waiting()[0].approval_id, finish


class WindowTokenTests(GuardedAppBase):
    def test_without_the_variable_nothing_is_required(self):
        with mock.patch.dict(os.environ):
            os.environ.pop(api_guard.TOKEN_ENV, None)
            self.assertEqual(self.request("GET", "/api/mcp/settings")[0], 200)

    def test_one_warning_when_unprotected(self):
        api_guard.reset_warning_for_tests()
        self.addCleanup(api_guard.reset_warning_for_tests)
        with mock.patch.dict(os.environ):
            os.environ.pop(api_guard.TOKEN_ENV, None)
            with self.assertLogs(api_guard.logger, level=logging.WARNING) as logs:
                api_guard.warn_if_unprotected()
                api_guard.warn_if_unprotected()
        self.assertEqual(len(logs.records), 1)
        with mock.patch.dict(os.environ, {api_guard.TOKEN_ENV: TOKEN}):
            api_guard.reset_warning_for_tests()
            with self.assertNoLogs(api_guard.logger, level=logging.WARNING):
                api_guard.warn_if_unprotected()

    def test_the_token_is_required_and_accepted(self):
        with mock.patch.dict(os.environ, {api_guard.TOKEN_ENV: TOKEN}):
            self.assertEqual(self.request("GET", "/api/mcp/settings")[0], 403)
            self.assertEqual(self.request("GET", "/api/mcp/sessions")[0], 403)
            self.assertEqual(self.request("GET", "/api/mcp/settings", window=True)[0], 200)
            wrong = asgi(self.app, "GET", "/api/mcp/settings", headers={api_guard.TOKEN_HEADER: TOKEN + "x"})
            self.assertEqual(wrong[0], 403)
            self.assertEqual(
                asgi(self.app, "OPTIONS", "/api/mcp/settings", headers={"Origin": "http://localhost"})[0] in (200, 400, 405),
                True,
            )

    def test_health_and_connector_routes_skip_the_window_token(self):
        with mock.patch.dict(os.environ, {api_guard.TOKEN_ENV: TOKEN}):
            self.assertEqual(self.request("GET", "/api/health")[0], 200)
            # Past the window guard the route's own check answers: 401 without a key, 200 with one.
            self.assertEqual(self.request("GET", "/api/mcp/tools")[0], 401)
            self.assertEqual(self.request("GET", "/api/mcp/tools", key=self.key)[0], 200)

    def test_the_client_key_cannot_use_any_app_session_or_settings_route(self):
        client = mcp_connector.verify_key(self.db, self.key)
        approval_id, finish = self.start_waiting_call("r", client["id"])
        with mock.patch.dict(os.environ, {api_guard.TOKEN_ENV: TOKEN}):
            for method, path, body in (
                ("GET", "/api/mcp/sessions", None),
                ("POST", f"/api/mcp/sessions/{SESSION}/revoke", {}),
                ("PUT", "/api/mcp/settings", {"enabled": False}),
                ("POST", "/api/mcp/clients", {"name": "Other"}),
                ("POST", "/api/mcp/client-config/apply", {"target": "codex", "client_id": "x", "key": "k" * 12, "confirm": True}),
            ):
                status, _ = self.request(method, path, body, key=self.key)
                self.assertEqual(status, 403, path)
            self.assertEqual(len(self.waiting()), 1)
            self.assertTrue(mcp_connector.connector_state(self.db)["enabled"])
            # With the window token the app routes work (and need no key at all) ...
            status, sessions = self.request("GET", "/api/mcp/sessions", window=True)
            self.assertEqual((status, [row["session_id"] for row in sessions["sessions"]]), (200, [SESSION]))
            # ... but none answers the question: Spec 126.20 removed the window's decision route.
            self.assertIn(
                self.request("POST", f"/api/mcp/approvals/{approval_id}/decision", {"decision": "once"}, window=True)[0],
                (404, 405),
            )
            self.assertEqual(len(self.waiting()), 1)
            # The scientist answers in the client: the client-decision route needs the key, not the window token.
            path = f"/api/mcp/approvals/{approval_id}/client-decision"
            self.assertEqual(self.request("POST", path, {"decision": "once", "session_id": SESSION}, key=self.key)[0], 200)
        self.assertFalse(finish()["isError"])
        self.assertEqual(self.calls, ["r"])

    def test_connector_paths_match_the_routes_that_check_a_client_key(self):
        def depends_on_connector(dependant):
            return any(
                sub.call is mcp_router.require_connector or depends_on_connector(sub) for sub in dependant.dependencies
            )

        for route in mcp_router.router.routes:
            concrete = route.path.replace("{", "").replace("}", "")
            self.assertEqual(
                depends_on_connector(route.dependant),
                api_guard.is_connector_path(concrete),
                f"{route.path} must agree with api_guard.CONNECTOR_PATTERNS",
            )
        # The one approval route a client key may reach, and nothing else about approvals or sessions
        # (the window's own list is GET /api/mcp/sessions, Spec 126.20).
        reachable = {
            route.path
            for route in mcp_router.router.routes
            if api_guard.is_connector_path(route.path.replace("{", "").replace("}", ""))
            and ("approvals" in route.path or "sessions" in route.path)
        }
        self.assertEqual(
            reachable, {"/api/mcp/approvals/{approval_id}/client-decision", "/api/mcp/sessions/{session_id}/end"}
        )


class HostCheckTests(GuardedAppBase):
    def test_loopback_names_pass_with_any_port(self):
        for host in ("127.0.0.1:8642", "localhost:5173", "[::1]:9", "tauri.localhost", "LOCALHOST"):
            self.assertEqual(self.request("GET", "/api/health", host=host)[0], 200, host)

    def test_other_names_get_421_even_for_a_get_without_origin(self):
        for host in ("evil.example.com", "evil.example.com:8642", "127.0.0.1.evil.com", ""):
            self.assertEqual(self.request("GET", "/api/health", host=host)[0], 421, host)
        self.assertEqual(self.request("GET", "/api/mcp/tools", key=self.key, host="rebind.test")[0], 421)

    def test_extra_hosts_can_be_listed(self):
        with mock.patch.dict(os.environ, {api_guard.HOSTS_ENV: "preview.test, other.test"}):
            self.assertEqual(self.request("GET", "/api/health", host="preview.test:1")[0], 200)


class ClientKeyTests(GuardedAppBase):
    def test_keys_are_stored_hashed_and_the_connector_file_has_none(self):
        stored = self.db.get(AppSetting, mcp_clients.CLIENTS_KEY).value
        self.assertNotIn(self.key, stored)
        self.assertIn(mcp_clients.hash_key(self.key), stored)
        self.assertNotIn(self.key, mcp_connector.connector_file_path().read_text(encoding="utf-8"))
        self.assertNotIn("token", json.loads(mcp_connector.connector_file_path().read_text(encoding="utf-8")))

    def test_client_names_are_unique_and_limited(self):
        status, body = self.request("POST", "/api/mcp/clients", {"name": "Claude Desktop"})
        self.assertEqual(status, 200)
        self.assertTrue(body["key"].startswith("cxk_"))
        self.assertTrue(body["bridge"]["has_key"])
        self.assertIn(body["key"], body["bridge"]["codex_command"])
        self.assertEqual(self.request("POST", "/api/mcp/clients", {"name": "claude desktop"})[0], 409)
        self.assertEqual(self.request("POST", "/api/mcp/clients", {"name": " "})[0], 409)
        settings = self.request("GET", "/api/mcp/settings")[1]
        self.assertEqual([c["name"] for c in settings["clients"]], ["Default", "Claude Desktop"])
        self.assertNotIn(body["key"], json.dumps(settings))
        self.assertFalse(settings["bridge"]["has_key"])

    def test_revoking_a_client_stops_its_key_and_ends_its_sessions(self):
        second = self.request("POST", "/api/mcp/clients", {"name": "Second"})[1]
        first_client = mcp_connector.verify_key(self.db, self.key)
        mcp_tools.call_tool(self.db, "get_library_info", {}, "A", SESSION, client_id=first_client["id"])
        mcp_tools.call_tool(self.db, "get_library_info", {}, "B", OTHER, client_id=second["client"]["id"])
        self.assertEqual({s["session_id"] for s in mcp_sessions.snapshot()}, {SESSION, OTHER})
        status, body = self.request("POST", f"/api/mcp/clients/{second['client']['id']}/revoke", {})
        self.assertEqual((status, body["revoked"], body["sessions_ended"]), (200, True, 1))
        self.assertEqual({s["session_id"] for s in mcp_sessions.snapshot()}, {SESSION})
        self.assertEqual(self.request("GET", "/api/mcp/tools", key=second["key"])[0], 401)
        self.assertEqual(self.request("GET", "/api/mcp/tools", key=self.key)[0], 200)
        self.assertEqual(self.request("POST", f"/api/mcp/clients/{second['client']['id']}/revoke", {})[0], 404)

    def test_a_new_key_replaces_the_old_one(self):
        client = mcp_connector.verify_key(self.db, self.key)
        status, body = self.request("POST", f"/api/mcp/clients/{client['id']}/new-key", {})
        self.assertEqual(status, 200)
        self.assertEqual(self.request("GET", "/api/mcp/tools", key=self.key)[0], 401)
        self.assertEqual(self.request("GET", "/api/mcp/tools", key=body["key"])[0], 200)

    def test_a_session_belongs_to_one_client(self):
        second = self.request("POST", "/api/mcp/clients", {"name": "Second"})[1]["client"]
        first = mcp_connector.verify_key(self.db, self.key)
        ok = mcp_tools.call_tool(self.db, "get_library_info", {}, "A", SESSION, client_id=first["id"])
        self.assertFalse(ok["isError"])
        stolen = mcp_tools.call_tool(self.db, "get_library_info", {}, "B", SESSION, client_id=second["id"])
        self.assertTrue(stolen["isError"])
        self.assertIn("belongs to another client", stolen["content"][0]["text"])

    def test_a_client_key_grants_only_the_asked_category_to_its_own_session(self):
        # Spec 126.20 (reversing R2-F1): the scientist's "Allow for this session" in the client grants the
        # asked category to that session; never everything.
        first = mcp_connector.verify_key(self.db, self.key)
        mcp_tools.call_tool(self.db, "get_library_info", {}, "A", SESSION, client_id=first["id"])
        approval_id, finish = self.start_waiting_call("g", first["id"])
        path = f"/api/mcp/approvals/{approval_id}/client-decision"
        for grant in ("all", "session"):
            status = self.request("POST", path, {"decision": grant, "session_id": SESSION}, key=self.key)[0]
            self.assertEqual(status, 422, grant)
        session = mcp_sessions.get(SESSION)
        self.assertEqual((session.grants, session.grant_all), (set(), False))
        self.assertEqual(len(self.waiting()), 1)
        self.assertEqual(self.request("POST", path, {"decision": "category", "session_id": SESSION}, key=self.key)[0], 200)
        self.assertFalse(finish()["isError"])
        session = mcp_sessions.get(SESSION)
        self.assertEqual((session.grants, session.grant_all), ({"create"}, False))
        self.assertEqual(mcp_sessions.get(OTHER), None)  # no other session gained anything

    def test_client_decision_is_bound_to_the_clients_own_session(self):
        second = self.request("POST", "/api/mcp/clients", {"name": "Second"})[1]
        first = mcp_connector.verify_key(self.db, self.key)
        mcp_tools.call_tool(self.db, "get_library_info", {}, "A", SESSION, client_id=first["id"])
        approval_id, finish = self.start_waiting_call("r", first["id"])
        path = f"/api/mcp/approvals/{approval_id}/client-decision"
        body = {"decision": "once", "session_id": SESSION}
        self.assertEqual(self.request("POST", path, body, key=second["key"])[0], 404)
        self.assertEqual(self.request("POST", path, {**body, "decision": "dismiss"}, key=second["key"])[0], 404)
        self.assertEqual(self.request("POST", path, body)[0], 401)
        self.assertEqual(len(self.waiting()), 1)
        self.assertEqual(self.calls, [])
        self.assertEqual(self.request("POST", path, {**body, "decision": "deny"}, key=self.key)[0], 200)
        self.assertIn("declined", finish()["content"][0]["text"])
        self.assertEqual(self.calls, [])

    def test_turning_the_connection_off_removes_every_key(self):
        self.request("POST", "/api/mcp/clients", {"name": "Second"})
        mcp_connector.set_connector(self.db, enabled=False)
        self.assertEqual(mcp_clients.count(self.db), 0)
        self.assertEqual(self.request("GET", "/api/mcp/tools", key=self.key)[0], 403)


FAKE_BRIDGE = textwrap.dedent(
    """
    import json, os, sys
    mode = sys.argv[1]
    if mode == "tokenless" and "CELLXPLORER_API_TOKEN" in os.environ:
        mode = "die"  # an AI client never hands the bridge the window's token
    for line in sys.stdin:
        message = json.loads(line)
        if "id" not in message:
            continue
        method, ident = message.get("method"), message["id"]
        if mode == "die":
            sys.stderr.write("the key was refused")
            sys.exit(3)
        if method == "initialize":
            result = {"serverInfo": {"name": "fake", "version": "9.9"}, "capabilities": {}}
        elif method == "tools/list":
            result = {"tools": [] if mode == "notools" else [{"name": "get_library_info"}]}
        else:
            result = {"content": [{"type": "text", "text": "x"}], "isError": mode == "toolerror",
                      "structuredContent": {"cells": 3, "replicate_groups": 1, "analyses": 2}}
        print(json.dumps({"jsonrpc": "2.0", "id": ident, "result": result}), flush=True)
    """
)


class ConnectionTestRunnerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.script = Path(self.temp.name) / "fake_bridge.py"
        self.script.write_text(FAKE_BRIDGE, encoding="utf-8")

    def run_fake(self, mode, **kw):
        return mcp_client_test.run(
            {"command": sys.executable, "args": [str(self.script), mode], "env": {}, "cwd": None}, **kw
        )

    def test_a_working_bridge_passes_every_step(self):
        result = self.run_fake("ok")
        self.assertTrue(result["ok"], result)
        self.assertEqual([s["name"] for s in result["steps"]], ["Start the bridge", "List the tools", "Read the library"])
        self.assertIn("3 cells", result["steps"][2]["detail"])

    def test_the_bridge_runs_without_the_window_token_like_a_real_client(self):
        with mock.patch.dict(os.environ, {"CELLXPLORER_API_TOKEN": "window-secret"}):
            result = self.run_fake("tokenless")
        self.assertTrue(result["ok"], result)

    def test_a_bridge_that_stops_reports_why(self):
        result = self.run_fake("die")
        self.assertFalse(result["ok"])
        self.assertIn("refused", result["steps"][-1]["detail"])

    def test_no_tools_and_a_failing_tool_are_reported(self):
        self.assertFalse(self.run_fake("notools")["ok"])
        failed = self.run_fake("toolerror")
        self.assertFalse(failed["ok"])
        self.assertEqual(failed["steps"][-1]["name"], "Read the library")

    def test_a_missing_program_is_reported(self):
        result = mcp_client_test.run({"command": str(Path(self.temp.name) / "nope.exe"), "args": []})
        self.assertFalse(result["ok"])
        self.assertIn("could not be started", result["steps"][0]["detail"])


class ConnectionTestRouteTests(GuardedAppBase):
    def test_the_route_runs_the_command_with_a_short_lived_key(self):
        client = mcp_connector.verify_key(self.db, self.key)
        seen = {}

        def fake_run(command, **_kw):
            seen["key"] = command["env"][mcp_connector.CLIENT_KEY_ENV]
            seen["valid_during"] = mcp_connector.verify_key(self.db, seen["key"])
            return {"ok": True, "steps": []}

        with mock.patch.object(mcp_client_test, "run", fake_run):
            status, body = self.request("POST", f"/api/mcp/clients/{client['id']}/test", {})
        self.assertEqual((status, body["ok"]), (200, True))
        self.assertEqual(seen["valid_during"]["id"], client["id"])
        self.assertNotEqual(seen["key"], self.key)
        self.assertIsNone(mcp_connector.verify_key(self.db, seen["key"]))  # gone again
        self.assertEqual(self.request("POST", "/api/mcp/clients/c_nope/test", {})[0], 404)


class ClientConfigTests(GuardedAppBase):
    """Only temporary files: the environment overrides point both clients away from real settings."""

    def setUp(self):
        super().setUp()
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        root = Path(self.dir.name)
        self.claude = root / "Claude" / "claude_desktop_config.json"
        self.codex = root / ".codex" / "config.toml"
        patcher = mock.patch.dict(
            os.environ,
            {mcp_client_config.CLAUDE_ENV: str(self.claude), mcp_client_config.CODEX_ENV: str(self.codex)},
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        self.client = mcp_connector.verify_key(self.db, self.key)
        self.name = mcp_connector.bridge_command()["server_name"]

    def body(self, target, **extra):
        return {"target": target, "client_id": self.client["id"], "key": self.key, **extra}

    def test_detect_checks_existence_only(self):
        self.assertEqual(self.request("GET", "/api/mcp/client-config/detect")[1], {"claude_desktop": False, "codex": False})
        self.claude.parent.mkdir(parents=True)
        self.assertTrue(self.request("GET", "/api/mcp/client-config/detect")[1]["claude_desktop"])

    def test_claude_desktop_entry_is_merged_with_a_backup(self):
        self.claude.parent.mkdir(parents=True)
        original = json.dumps({"theme": "dark", "mcpServers": {"other": {"command": "x"}}}, indent=2)
        self.claude.write_text(original, encoding="utf-8")
        status, preview = self.request("POST", "/api/mcp/client-config/preview", self.body("claude_desktop"))
        self.assertEqual(status, 200)
        self.assertEqual(preview["action"], "add")
        self.assertEqual(preview["other_entries"], ["other"])
        self.assertNotIn(self.key, json.dumps(preview))
        self.assertEqual(self.claude.read_text(encoding="utf-8"), original)  # a preview writes nothing
        self.assertEqual(self.request("POST", "/api/mcp/client-config/apply", self.body("claude_desktop"))[0], 422)
        self.assertEqual(self.claude.read_text(encoding="utf-8"), original)  # not confirmed
        status, done = self.request("POST", "/api/mcp/client-config/apply", self.body("claude_desktop", confirm=True))
        self.assertEqual(status, 200)
        data = json.loads(self.claude.read_text(encoding="utf-8"))
        self.assertEqual(data["theme"], "dark")
        self.assertEqual(data["mcpServers"]["other"], {"command": "x"})
        self.assertEqual(data["mcpServers"][self.name]["env"][mcp_connector.CLIENT_KEY_ENV], self.key)
        self.assertEqual(Path(done["backup"]).read_text(encoding="utf-8"), original)

    def test_an_unparsable_file_is_never_touched(self):
        self.claude.parent.mkdir(parents=True)
        self.claude.write_text("{ not json", encoding="utf-8")
        self.codex.parent.mkdir(parents=True)
        self.codex.write_text("[broken\nkey = ", encoding="utf-8")
        for target, path in (("claude_desktop", self.claude), ("codex", self.codex)):
            before = path.read_bytes()
            self.assertEqual(self.request("POST", "/api/mcp/client-config/preview", self.body(target))[0], 409)
            self.assertEqual(self.request("POST", "/api/mcp/client-config/apply", self.body(target, confirm=True))[0], 409)
            self.assertEqual(path.read_bytes(), before)
            self.assertFalse(path.with_name(path.name + ".bak").exists())

    def test_codex_edit_touches_only_its_own_table(self):
        self.codex.parent.mkdir(parents=True)
        original = (
            '# my settings\nmodel = "gpt"\n\n[mcp_servers.other]\ncommand = "x"\n\n'
            f'[mcp_servers.{self.name}]\ncommand = "old"\nargs = ["a"]\n\n[history]\npersist = true\n'
        )
        self.codex.write_text(original, encoding="utf-8")
        status, preview = self.request("POST", "/api/mcp/client-config/preview", self.body("codex"))
        self.assertEqual((status, preview["action"]), (200, "replace"))
        self.assertEqual(self.request("POST", "/api/mcp/client-config/apply", self.body("codex", confirm=True))[0], 200)
        text = self.codex.read_text(encoding="utf-8")
        data = tomllib.loads(text)
        self.assertEqual(data["model"], "gpt")
        self.assertEqual(data["history"], {"persist": True})
        self.assertEqual(data["mcp_servers"]["other"], {"command": "x"})
        self.assertNotEqual(data["mcp_servers"][self.name]["command"], "old")
        self.assertEqual(data["mcp_servers"][self.name]["env"][mcp_connector.CLIENT_KEY_ENV], self.key)
        self.assertIn("# my settings", text)
        self.assertEqual(Path(str(self.codex) + ".bak").read_text(encoding="utf-8"), original)

    def test_a_missing_file_is_created_and_a_stale_key_is_refused(self):
        self.assertEqual(self.request("POST", "/api/mcp/client-config/apply", self.body("codex", confirm=True))[0], 200)
        self.assertEqual(tomllib.loads(self.codex.read_text(encoding="utf-8"))["mcp_servers"][self.name]["command"], mcp_connector.bridge_command()["command"])
        stale = {**self.body("codex", confirm=True), "key": "cxk_" + "z" * 40}
        self.assertEqual(self.request("POST", "/api/mcp/client-config/apply", stale)[0], 409)


class RealServerTests(unittest.TestCase):
    """A real backend process on a free port with a fresh, disposable data folder and a window token."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.temp.cleanup)
        home = Path(self.temp.name) / "home"
        home.mkdir()
        self.data = Path(self.temp.name) / "data"
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            self.port = sock.getsockname()[1]
        self.env = {
            **os.environ,
            "CELLXPLORER_DATA": str(self.data),
            "CELLXPLORER_PORT": str(self.port),
            api_guard.TOKEN_ENV: TOKEN,
            "USERPROFILE": str(home),
            "HOME": str(home),
        }
        self.server = subprocess.Popen(
            [
                sys.executable, "-c",
                "import sys; sys.path.insert(0, sys.argv[1]); import uvicorn; from app.main import app; "
                "uvicorn.run(app, host='127.0.0.1', port=int(sys.argv[2]), log_level='warning', ws='none')",
                str(ROOT / "backend"), str(self.port),
            ],
            env=self.env, cwd=ROOT / "backend", stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        self.addCleanup(self.stop_server)
        deadline = time.monotonic() + 90
        while True:
            try:
                if self.get("/api/health")[0] == 200:
                    break
            except OSError:
                pass
            if time.monotonic() > deadline or self.server.poll() is not None:
                self.fail("the test backend did not start")
            time.sleep(0.25)

    def stop_server(self):
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(self.server.pid), "/T", "/F"], capture_output=True, timeout=30, check=False)
        else:
            self.server.terminate()
        try:
            self.server.wait(20)
        except subprocess.TimeoutExpired:
            self.server.kill()
            self.server.wait(10)

    def get(self, path, *, headers=None, method="GET", body=None, host=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            sent = dict(headers or {})
            if host:
                sent["Host"] = host
            if body is not None:
                sent["Content-Type"] = "application/json"
            connection.request(method, path, body=None if body is None else json.dumps(body), headers=sent)
            response = connection.getresponse()
            raw = response.read()
            return response.status, json.loads(raw) if raw else None
        finally:
            connection.close()

    def test_the_window_works_with_the_token_and_a_direct_request_is_refused(self):
        window = {api_guard.TOKEN_HEADER: TOKEN}
        self.assertEqual(self.get("/api/health")[0], 200)
        self.assertEqual(self.get("/api/mcp/settings")[0], 403)
        self.assertEqual(self.get("/api/mcp/settings", headers={api_guard.TOKEN_HEADER: "wrong"})[0], 403)
        self.assertEqual(self.get("/api/mcp/settings", headers=window)[0], 200)
        # Everything else under /api is covered too, not only the AI routes.
        self.assertEqual(self.get("/api/cells")[0], 403)
        self.assertNotEqual(self.get("/api/cells", headers=window)[0], 403)
        self.assertEqual(self.get("/api/health", host="evil.example.com")[0], 421)

    def test_a_client_key_reaches_only_the_connector_routes_and_the_bridge_works_end_to_end(self):
        window = {api_guard.TOKEN_HEADER: TOKEN}
        status, state = self.get("/api/mcp/settings", headers=window, method="PUT", body={"enabled": True})
        self.assertEqual(status, 200)
        self.assertNotIn("issued_key", state)  # turning on connects no client (Spec 126.16 Revision 2)
        status, created = self.get("/api/mcp/clients", headers=window, method="POST", body={"name": "Codex"})
        self.assertEqual(status, 200)
        key = created["key"]
        bearer = {"Authorization": f"Bearer {key}"}
        self.assertEqual(self.get("/api/mcp/tools")[0], 401)
        self.assertEqual(self.get("/api/mcp/tools", headers=bearer)[0], 200)
        self.assertEqual(self.get("/api/mcp/settings", headers=bearer)[0], 403)
        self.assertEqual(self.get("/api/mcp/sessions", headers=bearer)[0], 403)
        connector = json.loads((self.data / "mcp" / "connector.json").read_text(encoding="utf-8"))
        self.assertNotIn(key, json.dumps(connector))
        backend_dir = str(ROOT / "backend")
        result = mcp_client_test.run(
            {
                "command": sys.executable,
                "args": ["-m", "app.mcp_bridge", "--data", str(self.data)],
                "cwd": backend_dir,
                "env": {"CELLXPLORER_DATA": str(self.data), "PYTHONPATH": backend_dir, mcp_connector.CLIENT_KEY_ENV: key},
            }
        )
        self.assertTrue(result["ok"], result)
        # A bridge without a key says so instead of working without one.
        without = mcp_client_test.run(
            {
                "command": sys.executable,
                "args": ["-m", "app.mcp_bridge", "--data", str(self.data)],
                "cwd": backend_dir,
                "env": {"CELLXPLORER_DATA": str(self.data), "PYTHONPATH": backend_dir, mcp_connector.CLIENT_KEY_ENV: ""},
            }
        )
        self.assertFalse(without["ok"])


if __name__ == "__main__":
    unittest.main()
