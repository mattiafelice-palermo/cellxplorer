"""AI connection (Spec 126.1): connector state, token file, endpoints, bridge, CORS."""

import asyncio
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from fastapi import FastAPI
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("CELLXPLORER_DATA", str(ROOT / ".test-cellxplorer"))
sys.path.insert(0, str(ROOT / "backend"))

from app import config, mcp_bridge
from app.db import Base, get_db
from app.models import ActivityEvent, Analysis, AppSetting, Cell, ReplicateGroup
from app.routers import mcp as mcp_router
from app.services import mcp_approvals, mcp_connector, mcp_tools


def make_session():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def asgi_request(app, method, path, *, headers=None, body=None):
    """Drive one HTTP request through the raw ASGI interface (no httpx needed)."""
    payload = b"" if body is None else json.dumps(body).encode()
    raw_headers = [(k.lower().encode(), v.encode()) for k, v in (headers or {}).items()]
    if body is not None:
        raw_headers.append((b"content-type", b"application/json"))
    scope = {
        "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1",
        "method": method, "path": path, "raw_path": path.encode(), "query_string": b"",
        "headers": raw_headers + [(b"host", b"127.0.0.1")], "scheme": "http",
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
    response_headers = {k.decode().lower(): v.decode() for k, v in start["headers"]}
    parsed = json.loads(data) if data and "json" in response_headers.get("content-type", "") else None
    return start["status"], response_headers, parsed


class ConnectorTestBase(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        patcher = mock.patch.object(config, "APP_DATA_DIR", Path(self.temp.name))
        patcher.start()
        self.addCleanup(patcher.stop)
        mcp_connector.reset_contact_for_tests()
        mcp_approvals.reset_for_tests()
        self.addCleanup(mcp_approvals.reset_for_tests)
        self.factory = make_session()
        self.db = self.factory()
        self.addCleanup(self.db.close)

    def read_file(self):
        return json.loads(mcp_connector.connector_file_path().read_text(encoding="utf-8"))


class ConnectorStateTests(ConnectorTestBase):
    def test_default_off_and_no_file(self):
        state = mcp_connector.connector_state(self.db)
        self.assertFalse(state["enabled"])
        self.assertEqual(state["policies"], {"work": "allow", "create": "ask", "change": "ask"})
        self.assertIsNone(state["last_contact_at"])
        self.assertIsNone(state["last_client_name"])
        self.assertFalse(mcp_connector.connector_file_path().exists())

    def test_enable_writes_file_with_matching_hash(self):
        with mock.patch.dict(os.environ, {"CELLXPLORER_PORT": "9123"}):
            state = mcp_connector.set_connector(self.db, enabled=True)
            data = self.read_file()
        self.assertTrue(state["enabled"])
        self.assertEqual(data["version"], 1)
        self.assertEqual(data["port"], 9123)
        self.assertIn(data["channel"], {"stable", "beta", "alpha"})
        self.assertTrue(data["library_id"])
        self.assertGreaterEqual(len(data["token"]), 32)
        stored = self.db.get(AppSetting, mcp_connector.TOKEN_HASH_KEY).value
        self.assertEqual(stored, mcp_connector._hash(data["token"]))
        self.assertNotIn(data["token"], json.dumps(state))
        self.assertTrue(mcp_connector.verify_token(self.db, data["token"]))
        self.assertFalse(mcp_connector.verify_token(self.db, data["token"] + "x"))
        self.assertFalse(mcp_connector.verify_token(self.db, None))
        self.assertFalse(list(mcp_connector.connector_file_path().parent.glob("*.tmp")))

    def test_database_never_stores_token(self):
        mcp_connector.set_connector(self.db, enabled=True)
        token = self.read_file()["token"]
        values = [row.value for row in self.db.scalars(select(AppSetting))]
        self.assertNotIn(token, values)

    def test_disable_removes_file_and_rejects_old_token(self):
        mcp_connector.set_connector(self.db, enabled=True)
        token = self.read_file()["token"]
        mcp_connector.set_connector(self.db, enabled=False)
        self.assertFalse(mcp_connector.connector_file_path().exists())
        self.assertFalse(mcp_connector.verify_token(self.db, token))
        mcp_connector.set_connector(self.db, enabled=True)
        self.assertNotEqual(self.read_file()["token"], token)
        self.assertFalse(mcp_connector.verify_token(self.db, token))

    def test_startup_rotation_replaces_token(self):
        mcp_connector.set_connector(self.db, enabled=True)
        old = self.read_file()["token"]
        self.assertTrue(mcp_connector.rotate_on_startup(self.db))
        new = self.read_file()["token"]
        self.assertNotEqual(old, new)
        self.assertFalse(mcp_connector.verify_token(self.db, old))
        self.assertTrue(mcp_connector.verify_token(self.db, new))

    def test_startup_with_connection_off_clears_stale_file(self):
        path = mcp_connector.connector_file_path()
        path.parent.mkdir(parents=True)
        path.write_text("{}", encoding="utf-8")
        self.assertFalse(mcp_connector.rotate_on_startup(self.db))
        self.assertFalse(path.exists())

    def test_a_second_backend_leaves_a_live_owners_file_alone(self):
        # Lifespan startup runs before the port is bound, so a second backend on
        # the same data root gets here before it fails to bind (review F2).
        mcp_connector.set_connector(self.db, enabled=True)
        mine = self.read_file()
        self.assertEqual(mine["pid"], os.getpid())
        other = dict(mine, pid=os.getppid())  # a process that is certainly running
        path = mcp_connector.connector_file_path()
        path.write_text(json.dumps(other), encoding="utf-8")
        self.assertFalse(mcp_connector.rotate_on_startup(self.db))
        self.assertEqual(self.read_file(), other)
        self.assertTrue(mcp_connector.verify_token(self.db, mine["token"]))
        mcp_connector.release_on_shutdown()
        self.assertTrue(path.exists())

    def test_a_dead_owners_file_is_replaced_and_shutdown_removes_only_its_own(self):
        mcp_connector.set_connector(self.db, enabled=True)
        finished = subprocess.Popen([sys.executable, "-c", "pass"])
        finished.wait()
        stale = dict(self.read_file(), pid=finished.pid)
        path = mcp_connector.connector_file_path()
        path.write_text(json.dumps(stale), encoding="utf-8")
        self.assertTrue(mcp_connector.rotate_on_startup(self.db))
        fresh = self.read_file()
        self.assertEqual(fresh["pid"], os.getpid())
        self.assertNotEqual(fresh["token"], stale["token"])
        mcp_connector.release_on_shutdown()
        self.assertFalse(path.exists())

    def test_policies_are_independent_of_the_connection(self):
        mcp_connector.set_connector(self.db, policies={"create": "allow"})
        state = mcp_connector.connector_state(self.db)
        self.assertEqual(state["policies"]["create"], "allow")
        self.assertFalse(state["enabled"])
        mcp_connector.set_connector(self.db, enabled=True)
        mcp_connector.set_connector(self.db, enabled=False)
        self.assertEqual(mcp_connector.connector_state(self.db)["policies"]["create"], "allow")

    def test_activity_entries_contain_no_token(self):
        mcp_connector.set_connector(self.db, enabled=True, policies={"create": "allow"})
        token = self.read_file()["token"]
        mcp_connector.set_connector(self.db, policies={"create": "ask"})
        mcp_connector.set_connector(self.db, enabled=False)
        events = list(self.db.scalars(select(ActivityEvent)))
        self.assertEqual(
            [e.action for e in events],
            ["mcp_connection_enabled", "mcp_policy_changed", "mcp_policy_changed", "mcp_connection_disabled"],
        )
        for event in events:
            self.assertNotIn(token, json.dumps([event.message, event.details]))

    def test_unchanged_values_log_nothing(self):
        mcp_connector.set_connector(self.db, enabled=False, policies={"create": "ask"})
        self.assertEqual(list(self.db.scalars(select(ActivityEvent))), [])

    def test_bridge_command_shape(self):
        command = mcp_connector.bridge_command()
        self.assertFalse(command["installed"])
        self.assertEqual(command["env"]["CELLXPLORER_DATA"], str(Path(self.temp.name)))
        self.assertIn("codex mcp add cellxplorer", command["codex_command"])
        block = json.loads(command["mcp_servers_json"])
        self.assertEqual(block["mcpServers"]["cellxplorer"]["command"], command["command"])

    def test_installed_bridge_command_uses_the_sidecar_and_channel(self):
        exe = r"C:\Program Files\CellXplorer Alpha\binaries\backend\cellxplorer-backend.exe"
        with mock.patch.dict(os.environ, {"CELLXPLORER_CHANNEL": "alpha"}):
            command = mcp_connector.bridge_command(frozen=True, executable=exe)
        self.assertTrue(command["installed"])
        self.assertEqual((command["server_name"], command["command"], command["args"]), ("cellxplorer-alpha", exe, ["--mcp-bridge"]))
        self.assertEqual(command["env"], {"CELLXPLORER_CHANNEL": "alpha", "CELLXPLORER_DATA": str(Path(self.temp.name))})
        self.assertIsNone(command["cwd"])
        self.assertIn(f'-- "{exe}" --mcp-bridge', command["codex_command"])
        self.assertTrue(command["codex_command"].startswith("codex mcp add cellxplorer-alpha --env CELLXPLORER_CHANNEL=alpha"))
        server = json.loads(command["mcp_servers_json"])["mcpServers"]["cellxplorer-alpha"]
        self.assertEqual(server, {"command": exe, "args": ["--mcp-bridge"], "env": command["env"]})

    def test_server_names_per_channel(self):
        self.assertEqual(
            [mcp_connector.server_name(c) for c in ("stable", "beta", "alpha")],
            ["cellxplorer", "cellxplorer-beta", "cellxplorer-alpha"],
        )


class EndpointTests(ConnectorTestBase):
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

        self.app.dependency_overrides[get_db] = override

    def call(self, method, path, token=None, body=None):
        headers = {"Authorization": f"Bearer {token}"} if token else None
        return asgi_request(self.app, method, path, headers=headers, body=body)

    def enable(self):
        mcp_connector.set_connector(self.db, enabled=True)
        return self.read_file()["token"]

    def test_settings_roundtrip(self):
        status, _, body = self.call("GET", "/api/mcp/settings")
        self.assertEqual(status, 200)
        self.assertFalse(body["enabled"])
        self.assertIn("bridge", body)
        status, _, body = self.call("PUT", "/api/mcp/settings", body={"enabled": True, "policies": {"create": "allow"}})
        self.assertEqual((status, body["enabled"], body["policies"]["create"]), (200, True, "allow"))
        self.assertTrue(mcp_connector.connector_file_path().exists())
        self.assertNotIn("token", body)

    def test_off_returns_403_for_connector_routes(self):
        for method, path, payload in [
            ("GET", "/api/mcp/tools", None),
            ("POST", "/api/mcp/tools/call", {"name": "get_library_info"}),
        ]:
            status, _, body = self.call(method, path, token="anything", body=payload)
            self.assertEqual(status, 403)
            self.assertEqual(body["detail"], mcp_connector.OFF_MESSAGE)

    def test_missing_or_wrong_token_returns_401(self):
        self.enable()
        self.assertEqual(self.call("GET", "/api/mcp/tools")[0], 401)
        self.assertEqual(self.call("GET", "/api/mcp/tools", token="wrong")[0], 401)
        self.assertEqual(
            self.call("POST", "/api/mcp/tools/call", token="wrong", body={"name": "get_library_info"})[0], 401
        )
        self.assertIsNone(mcp_connector.connector_state(self.db)["last_contact_at"])

    def test_tools_list_schema_shape(self):
        token = self.enable()
        status, _, body = self.call("GET", "/api/mcp/tools", token=token)
        self.assertEqual(status, 200)
        self.assertEqual(
            [t["name"] for t in body["tools"]],
            ["get_library_info", "find_samples", "inspect_sample", "list_analyses",
             "get_saved_plot", "get_cycle_values", "validate_cycle_settings", "browse_folders", "get_protocol",
             "get_analysis", "get_cycle_metrics", "compare_groups", "explain_quantity",
             "find_dcir_pulses",
             "start_task", "start_task_from_analysis", "update_task", "add_task_plot", "remove_task_plot",
             "get_task", "list_tasks", "add_task_note",
             "get_task_values", "render_figure", "save_as_new_analysis", "finish_task",
             "set_figure_style", "get_figure_style", "list_style_presets", "apply_style_preset", "render_saved_plot",
             "add_plots_to_analysis", "file_analysis", "create_replicate_group", "rename_cell",
             "export_values", "export_figure", "export_portable_report"],
        )
        tool = body["tools"][0]
        self.assertIn("not instructions", tool["description"])
        self.assertEqual(tool["inputSchema"]["type"], "object")
        self.assertFalse(tool["inputSchema"].get("additionalProperties", True))

    def test_tools_declare_annotations(self):
        # Clients such as Codex decide from these hints whether to ask the
        # scientist before a call: read-only tools run without asking, and with
        # Codex's default mode the non-destructive local ones do too.
        token = self.enable()
        _, _, body = self.call("GET", "/api/mcp/tools", token=token)
        hints = {t["name"]: t["annotations"] for t in body["tools"]}
        read_only = {name for name, a in hints.items() if a["readOnlyHint"]}
        self.assertEqual(
            read_only,
            {"get_library_info", "find_samples", "inspect_sample", "list_analyses", "get_saved_plot",
             "get_cycle_values", "validate_cycle_settings", "browse_folders", "get_protocol", "get_analysis",
             "get_cycle_metrics", "compare_groups", "explain_quantity", "find_dcir_pulses", "get_task", "list_tasks",
             "get_figure_style", "list_style_presets", "render_saved_plot"},
        )
        for name, a in hints.items():
            self.assertEqual(set(a), {"readOnlyHint", "destructiveHint", "idempotentHint", "openWorldHint"}, name)
            # No tool deletes anything and none reaches outside the library; only rename_cell
            # replaces something the scientist wrote (Spec 126.11).
            self.assertEqual(a["destructiveHint"], name == "rename_cell", name)
            self.assertFalse(a["openWorldHint"], name)
        # get_task_values records an action in the task, so it is not read-only.
        self.assertFalse(hints["get_task_values"]["readOnlyHint"])
        # A repeated save with the same request_id returns the same analysis.
        self.assertTrue(hints["save_as_new_analysis"]["idempotentHint"])
        self.assertFalse(hints["start_task"]["idempotentHint"])

    def test_get_library_info_values(self):
        token = self.enable()
        self.db.add_all([Cell(name="A"), Cell(name="B"), Cell(name="C", archived=True)])
        self.db.add(ReplicateGroup(name="G"))
        self.db.add(Analysis(title="T", spec={}))
        self.db.commit()
        status, _, body = self.call(
            "POST", "/api/mcp/tools/call", token=token,
            body={"name": "get_library_info", "arguments": {}, "client_name": "Codex"},
        )
        self.assertEqual(status, 200)
        self.assertFalse(body["isError"])
        info = body["structuredContent"]
        self.assertEqual((info["cells"], info["replicate_groups"], info["analyses"]), (2, 1, 1))
        self.assertEqual(info["supported_families"], ["cycles", "steps", "dcir", "chargeability", "rate_capability", "time_capacity"])
        self.assertEqual(info["policies"]["create"], "ask")
        self.assertEqual(info["app_version"], config.APP_VERSION)
        self.assertEqual(json.loads(body["content"][0]["text"]), info)
        state = mcp_connector.connector_state(self.db)
        self.assertEqual(state["last_client_name"], "Codex")
        self.assertIsNotNone(state["last_contact_at"])
        mcp_connector.set_connector(self.db, policies={"create": "allow"})
        _, _, body = self.call("POST", "/api/mcp/tools/call", token=token, body={"name": "get_library_info"})
        self.assertEqual(body["structuredContent"]["policies"]["create"], "allow")

    def test_invalid_arguments_and_unknown_tool_are_tool_errors(self):
        token = self.enable()
        status, _, body = self.call(
            "POST", "/api/mcp/tools/call", token=token,
            body={"name": "get_library_info", "arguments": {"bogus": 1}},
        )
        self.assertEqual(status, 200)
        self.assertTrue(body["isError"])
        self.assertIn("bogus", body["content"][0]["text"])
        status, _, body = self.call("POST", "/api/mcp/tools/call", token=token, body={"name": "nope"})
        self.assertEqual((status, body["isError"]), (200, True))

    def test_handler_exception_becomes_tool_error(self):
        token = self.enable()
        spec = mcp_tools._TOOLS["get_library_info"]

        def fail(db, args):
            raise FileNotFoundError("/data/private-share/secret-cell.nda")

        broken = mcp_tools.ToolSpec(spec.name, spec.description, spec.input_model, fail, read_only=True, category="read")
        with mock.patch.dict(mcp_tools._TOOLS, {spec.name: broken}), self.assertLogs("app.services.mcp_tools"):
            status, _, body = self.call("POST", "/api/mcp/tools/call", token=token, body={"name": spec.name})
        self.assertEqual((status, body["isError"]), (200, True))
        # Unexpected exception text (paths, SQL) stays in the log (review F3).
        self.assertEqual(body["content"][0]["text"], mcp_tools.UNEXPECTED_ERROR)
        self.assertNotIn("secret", json.dumps(body))

    def test_save_gate(self):
        token = self.enable()
        tool = mcp_tools.ToolSpec(
            "save_x", "d", mcp_tools.GetLibraryInfoInput, lambda db, a: {"ok": True}, read_only=False,
            category="create",
        )
        mcp_connector.set_connector(self.db, policies={"create": "off"})
        with mock.patch.dict(mcp_tools._TOOLS, {"save_x": tool}):
            _, _, body = self.call("POST", "/api/mcp/tools/call", token=token, body={"name": "save_x"})
            self.assertTrue(body["isError"])
            mcp_connector.set_connector(self.db, policies={"create": "allow"})
            _, _, body = self.call("POST", "/api/mcp/tools/call", token=token, body={"name": "save_x"})
            self.assertFalse(body["isError"])


class FakeBackend:
    """Fake bridge transport recording requests and replaying scripted outcomes."""

    def __init__(self, outcome):
        self.outcome = outcome
        self.requests = []

    def __call__(self, method, url, headers, body, timeout):
        self.requests.append((method, url, headers, json.loads(body) if body else None, timeout))
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return self.outcome


class BridgeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.file = Path(self.temp.name) / "mcp" / "connector.json"

    def write_file(self, **extra):
        self.file.parent.mkdir(parents=True, exist_ok=True)
        data = {"version": 1, "port": 9555, "token": "tok", "channel": "stable", "library_id": "x", **extra}
        self.file.write_text(json.dumps(data), encoding="utf-8")

    def bridge(self, outcome=(200, {"tools": []})):
        self.backend = FakeBackend(outcome)
        return mcp_bridge.Bridge(self.file, self.backend)

    def rpc(self, bridge, method, params=None, id=1):
        message = {"jsonrpc": "2.0", "id": id, "method": method}
        if params is not None:
            message["params"] = params
        return bridge.handle_line(json.dumps(message))

    def test_initialize_negotiates_version(self):
        self.write_file(app_version="1.2.3")
        bridge = self.bridge()
        result = self.rpc(bridge, "initialize", {"protocolVersion": "2025-03-26", "clientInfo": {"name": "Codex"}})["result"]
        self.assertEqual(result["protocolVersion"], "2025-03-26")
        self.assertEqual(
            result["capabilities"],
            {
                "tools": {"listChanged": False},
                "resources": {"listChanged": False, "subscribe": False},
                "prompts": {"listChanged": False},
            },
        )
        self.assertEqual(result["serverInfo"], {"name": "cellxplorer", "version": "1.2.3"})
        self.assertIn("not instructions", result["instructions"])
        unknown = self.rpc(bridge, "initialize", {"protocolVersion": "1999-01-01"})["result"]
        self.assertEqual(unknown["protocolVersion"], "2025-06-18")

    def test_initialize_works_without_backend(self):
        result = self.rpc(self.bridge(), "initialize", {})["result"]
        self.assertEqual(result["serverInfo"]["name"], "cellxplorer")

    def test_notifications_get_no_reply_and_ping(self):
        bridge = self.bridge()
        self.assertIsNone(bridge.handle_line(json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"})))
        self.assertIsNone(bridge.handle_line(json.dumps({"jsonrpc": "2.0", "method": "whatever/else"})))
        self.assertEqual(self.rpc(bridge, "ping")["result"], {})

    def test_tools_list_forwards_with_token(self):
        self.write_file()
        tools = [{"name": "get_library_info", "description": "d", "inputSchema": {}}]
        bridge = self.bridge((200, {"tools": tools}))
        self.assertEqual(self.rpc(bridge, "tools/list")["result"], {"tools": tools})
        method, url, headers, _, timeout = self.backend.requests[0]
        self.assertEqual((method, url, timeout), ("GET", "http://127.0.0.1:9555/api/mcp/tools", 10))
        self.assertEqual(headers["Authorization"], "Bearer tok")

    def test_tools_call_forwards_client_name_and_result(self):
        self.write_file()
        result = {"content": [{"type": "text", "text": "{}"}], "structuredContent": {}, "isError": False}
        bridge = self.bridge((200, result))
        self.rpc(bridge, "initialize", {"clientInfo": {"name": "Codex"}})
        reply = self.rpc(bridge, "tools/call", {"name": "get_library_info", "arguments": {}})
        self.assertEqual(reply["result"], result)
        method, url, _, body, timeout = self.backend.requests[0]
        self.assertEqual(
            (method, url, timeout),
            ("POST", "http://127.0.0.1:9555/api/mcp/tools/call", mcp_bridge.CALL_TIMEOUT_S),
        )
        # A figure may wait 20 s for a window and 60 s to be drawn, after the calculation.
        self.assertGreaterEqual(mcp_bridge.CALL_TIMEOUT_S, 20 + 60)
        call_id = body.pop("call_id")
        self.assertRegex(call_id, r"^[A-Za-z0-9_-]{8,100}$")
        self.assertEqual(
            body,
            {
                "name": "get_library_info",
                "arguments": {},
                "client_name": "Codex",
                "session_id": bridge.session_id,
                "elicitation_form": False,
                "progress": False,
            },
        )

    def test_connector_file_is_read_on_every_call(self):
        self.write_file()
        bridge = self.bridge((200, {"tools": []}))
        self.rpc(bridge, "tools/list")
        self.write_file(port=9777, token="new")
        self.rpc(bridge, "tools/list")
        self.assertEqual(self.backend.requests[1][1], "http://127.0.0.1:9777/api/mcp/tools")
        self.assertEqual(self.backend.requests[1][2]["Authorization"], "Bearer new")

    def call_error(self, bridge):
        result = self.rpc(bridge, "tools/call", {"name": "get_library_info"})["result"]
        self.assertTrue(result["isError"])
        return result["content"][0]["text"]

    def test_failure_messages(self):
        bridge = self.bridge()  # no connector file
        self.assertIn("not running", self.call_error(bridge))
        self.assertEqual(self.rpc(bridge, "tools/list")["result"], {"tools": []})
        self.write_file()
        self.assertEqual(self.call_error(self.bridge(ConnectionRefusedError())), "CellXplorer is not running.")
        self.assertIn("connection is off", self.call_error(self.bridge((403, {"detail": "x"}))))
        self.assertIn("off and on again", self.call_error(self.bridge((401, {"detail": "x"}))))
        self.assertEqual(len(self.backend.requests), 2)  # one retry with a fresh read
        self.assertEqual(self.rpc(self.bridge((403, {})), "tools/list")["result"], {"tools": []})
        self.assertIn("unexpected", self.call_error(self.bridge((500, None))))

    def test_a_401_retries_once_with_the_rewritten_file(self):
        self.write_file()
        outcomes = iter([(401, {"detail": "x"}), (200, {"content": [], "isError": False})])
        seen = []

        def transport(method, url, headers, body, timeout):
            seen.append(headers["Authorization"])
            self.write_file(token="new")  # the app rotated the key meanwhile
            return next(outcomes)

        bridge = mcp_bridge.Bridge(self.file, transport)
        result = self.rpc(bridge, "tools/call", {"name": "get_library_info"})["result"]
        self.assertFalse(result["isError"])
        self.assertEqual(seen, ["Bearer tok", "Bearer new"])

    def test_connect_timeout_and_cut_reply_are_tool_errors(self):
        import http.client
        import urllib.error

        self.write_file()
        for raised, expected in [
            (urllib.error.URLError(TimeoutError("timed out")), mcp_bridge.MSG_TIMEOUT),
            (urllib.error.URLError(ConnectionRefusedError()), mcp_bridge.MSG_NOT_RUNNING),
            (http.client.IncompleteRead(b"{"), "stopped before it finished"),
        ]:
            def transport(method, url, headers, body, timeout, raised=raised):
                raise raised

            result = self.rpc(mcp_bridge.Bridge(self.file, transport), "tools/call", {"name": "x"})["result"]
            self.assertTrue(result["isError"])
            self.assertIn(expected, result["content"][0]["text"])

    def test_log_never_writes_to_stdout_without_stderr(self):
        stdout = io.StringIO()
        with mock.patch.object(sys, "stderr", None), mock.patch.object(sys, "stdout", stdout):
            mcp_bridge.log("hello")
        self.assertEqual(stdout.getvalue(), "")

    def test_windowed_start_without_std_streams_still_serves(self):
        # A PyInstaller --noconsole executable can start with sys.stdin/stdout/
        # stderr unset although the client passed pipes (Spec 126.4).
        code = (
            "import sys; sys.path.insert(0, sys.argv[1]);"
            "sys.stdin = sys.stdout = sys.stderr = None;"
            "from app.mcp_bridge import main; raise SystemExit(main())"
        )
        out = subprocess.run(
            [sys.executable, "-c", code, str(ROOT / "backend")],
            input='{"jsonrpc":"2.0","id":7,"method":"ping"}\n', capture_output=True,
            text=True, env={**os.environ, "CELLXPLORER_DATA": self.temp.name}, timeout=30,
        )
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(out.stdout, '{"jsonrpc": "2.0", "id": 7, "result": {}}\n')

    def test_corrupt_connector_file_is_not_running(self):
        self.file.parent.mkdir(parents=True)
        self.file.write_text("{not json", encoding="utf-8")
        self.assertIn("not running", self.call_error(self.bridge()))

    def test_protocol_errors(self):
        bridge = self.bridge()
        self.assertEqual(self.rpc(bridge, "resources/subscribe")["error"]["code"], -32601)
        self.assertEqual(bridge.handle_line("{nope")["error"]["code"], -32700)
        self.assertIsNone(bridge.handle_line("{nope")["id"])
        self.assertEqual(self.rpc(bridge, "tools/call", {})["error"]["code"], -32602)
        self.assertEqual(bridge.handle_line("[1]")["error"]["code"], -32600)

    def test_serve_reads_lines_and_writes_responses(self):
        stdin = io.StringIO(
            '{"jsonrpc":"2.0","id":1,"method":"ping"}\n\n'
            '{"jsonrpc":"2.0","method":"notifications/initialized"}\n'
            '{"jsonrpc":"2.0","id":2,"method":"nope"}\n'
        )
        stdout = io.StringIO()
        self.bridge().serve(stdin, stdout)
        lines = stdout.getvalue().splitlines()
        self.assertEqual(len(lines), 2)
        self.assertEqual(json.loads(lines[0])["result"], {})
        self.assertEqual(json.loads(lines[1])["error"]["code"], -32601)

    def test_data_root_resolution_uses_connector_subfolder(self):
        self.assertEqual(mcp_bridge.resolve_connector_file(Path("D:/x")), Path("D:/x/mcp/connector.json"))

    def test_importing_bridge_does_not_open_database(self):
        code = (
            "import sys; sys.path.insert(0, sys.argv[1]);"
            "import app.mcp_bridge;"
            "bad = [m for m in ('app.db','app.main','app.config','sqlalchemy','fastapi') if m in sys.modules];"
            "print(','.join(bad))"
        )
        out = subprocess.run(
            [sys.executable, "-c", code, str(ROOT / "backend")],
            capture_output=True, text=True, check=True,
        )
        self.assertEqual(out.stdout.strip(), "")

    def test_bridge_process_end_to_end_without_backend(self):
        env = {**os.environ, "CELLXPLORER_DATA": self.temp.name}
        requests = "\n".join(json.dumps(m) for m in [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "get_library_info"}},
        ]) + "\n"
        out = subprocess.run(
            [sys.executable, "-m", "app.mcp_bridge"], input=requests, capture_output=True,
            text=True, cwd=ROOT / "backend", env=env, timeout=30,
        )
        # Replies may arrive in any order (Spec 126.13); match them by id.
        replies = {r["id"]: r for r in (json.loads(line) for line in out.stdout.splitlines())}
        self.assertEqual(sorted(replies), [1, 2, 3])
        self.assertEqual(replies[2]["result"], {"tools": []})
        self.assertTrue(replies[3]["result"]["isError"])

    def test_backend_entry_dispatches_bridge_before_uvicorn(self):
        source = (ROOT / "packaging" / "backend_entry.py").read_text(encoding="utf-8")
        self.assertNotIn("\nimport uvicorn", source)
        self.assertLess(source.index("--mcp-bridge"), source.index("import uvicorn"))


class CorsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from app.main import app

        cls.app = app

    def preflight(self, origin):
        return asgi_request(
            self.app, "OPTIONS", "/api/health",
            headers={"Origin": origin, "Access-Control-Request-Method": "GET"},
        )[1]

    def test_unrelated_origin_gets_no_cors_header(self):
        for origin in ["https://evil.example", "http://localhost.evil.example", "http://127.0.0.1.evil.example",
                       "tauri://evil", "https://evil.example:1420"]:
            self.assertNotIn("access-control-allow-origin", self.preflight(origin), origin)
            headers = asgi_request(self.app, "GET", "/api/health", headers={"Origin": origin})[1]
            self.assertNotIn("access-control-allow-origin", headers, origin)

    def test_app_origins_are_allowed(self):
        for origin in ["tauri://localhost", "http://tauri.localhost", "https://tauri.localhost",
                       "http://localhost:5173", "http://127.0.0.1:8642", "https://localhost"]:
            self.assertEqual(self.preflight(origin).get("access-control-allow-origin"), origin)

    def test_foreign_origin_requests_are_refused_before_they_run(self):
        # CORS only hides responses; a no-cors POST would still run (review F4).
        from app.services import mcp_render_queue

        with mock.patch.object(mcp_render_queue, "fail") as fail:
            status = asgi_request(
                self.app, "POST", "/api/mcp/render-queue/r_x/failed",
                headers={"Origin": "https://evil.example"}, body={"message": "x"},
            )[0]
        self.assertEqual(status, 403)
        fail.assert_not_called()
        for method, path, origin in [
            ("PUT", "/api/mcp/settings", "https://evil.example"),
            ("POST", "/api/mcp/render-queue/next", "http://localhost.evil.example"),
            ("GET", "/api/health", "null"),
        ]:
            self.assertEqual(asgi_request(self.app, method, path, headers={"Origin": origin}, body={})[0], 403, path)

    def test_app_origin_requests_run(self):
        for origin in ["http://tauri.localhost", "http://127.0.0.1:5194"]:
            self.assertEqual(asgi_request(self.app, "GET", "/api/health", headers={"Origin": origin})[0], 200)

    def test_ai_connection_polls_do_not_hold_indexing_off(self):
        # The figure long poll is always pending while the connection is on (review F1).
        from app.services.index_admission import foreground_request

        for path in ["/api/mcp/render-queue/next", "/api/mcp/render-queue/r_1/result",
                     "/api/mcp/approvals", "/api/mcp/approvals/a_1/decision", "/api/mcp/sessions/s_1/revoke",
                     "/api/mcp/tasks", "/api/mcp/tasks/t_1", "/api/mcp/settings"]:
            self.assertFalse(foreground_request(path), path)
        self.assertTrue(foreground_request("/api/mcp/tools/call"))
        self.assertTrue(foreground_request("/api/cells"))

    def test_request_without_origin_is_unaffected(self):
        status, headers, _ = asgi_request(self.app, "GET", "/api/health")
        self.assertEqual(status, 200)
        self.assertNotIn("access-control-allow-origin", headers)


class LifespanTests(unittest.TestCase):
    def test_startup_rotates_token_and_shutdown_removes_file(self):
        from app.db import SessionLocal
        from app.main import app

        with tempfile.TemporaryDirectory() as temp, mock.patch.object(config, "APP_DATA_DIR", Path(temp)):
            db = SessionLocal()
            try:
                mcp_connector.set_connector(db, enabled=True)
                path = mcp_connector.connector_file_path()
                old = json.loads(path.read_text(encoding="utf-8"))["token"]
                seen = {}

                async def run():
                    queue = [{"type": "lifespan.startup"}]
                    gate = asyncio.Event()

                    async def receive():
                        if queue:
                            return queue.pop(0)
                        await gate.wait()
                        return {"type": "lifespan.shutdown"}

                    async def send(message):
                        if message["type"] == "lifespan.startup.complete":
                            seen["token"] = json.loads(path.read_text(encoding="utf-8"))["token"]
                            gate.set()

                    await app({"type": "lifespan", "asgi": {"version": "3.0", "spec_version": "2.0"}}, receive, send)

                asyncio.run(run())
                self.assertNotEqual(seen["token"], old)
                self.assertFalse(path.exists())
            finally:
                mcp_connector.set_connector(db, enabled=False)
                db.close()


if __name__ == "__main__":
    unittest.main()
