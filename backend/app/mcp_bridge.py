"""Stdio MCP bridge for CellXplorer (Spec 126.1, 126.13).

Standard library only. Speaks MCP (JSON-RPC 2.0, one message per line) on
stdin/stdout and forwards tools, resources and prompts to the running backend
over loopback HTTP with the client's key (``CELLXPLORER_CLIENT_KEY``, Spec 126.14). It never
opens the database and never starts a backend. The connector file it reads holds only the
backend's port. Logs go to stderr only and never contain the key.

Since Spec 126.13 the bridge serves several requests at once: the thread that
reads stdin never blocks on the backend. ``tools/call`` runs on up to four worker
threads (more wait in a queue), other backend requests on four more. A call that
carries a progress token, or whose client can show approvals itself (MCP
elicitation), also long-polls the backend's per-call event channel. Client
cancellations are forwarded; a cancelled call gets no reply. At end of input the
bridge cancels what is running, ends its session and joins its threads.

Run in development as ``python -m app.mcp_bridge`` from ``backend/``.
"""

from __future__ import annotations

import http.client
import json
import os
import queue
import secrets
import select
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable, TextIO

from app import mcp_guide

SUPPORTED_PROTOCOLS = ("2025-06-18", "2025-03-26", "2024-11-05")
DEFAULT_PROTOCOL = SUPPORTED_PROTOCOLS[0]
LIST_TIMEOUT_S = 10
END_TIMEOUT_S = 3
# Figures may wait 20 s for the app and 60 s to draw, after the calculation.
CALL_TIMEOUT_S = 180

RESOURCE_TIMEOUT_S = 30
EVENT_WAIT_S = 10
EVENT_DELAY_S = 0.06
EVENT_TIMEOUT_S = EVENT_WAIT_S + 10
MAX_CALL_WORKERS = 4
MAX_LIGHT_WORKERS = 4
JOIN_SECONDS = 5.0
# At end of input, requests already read get this long to be answered before they are cancelled.
DRAIN_SECONDS = 5.0
ELICITATION_MIN_PROTOCOL = "2025-06-18"
# The client's own prompt offers only these; grants for a session come from the app window (Review 2 R2-F1).
DECISIONS = ("once", "category", "deny")
# A one-time approval (deletion, accepted findings) offers only these (Spec 126.18).
ONCE_ONLY_DECISIONS = ("once", "deny")
# What "Allow for this session" grants, per category (Spec 126.20).
SESSION_LABELS = {
    "create": "Allow creating new things for this session",
    "change": "Allow changes for this session",
    "work": "Allow task work for this session",
}

# The working guide the client gets at connect (Spec 126.19); the full text is get_working_guide.
INSTRUCTIONS = mcp_guide.INSTRUCTIONS

MSG_NOT_RUNNING = "CellXplorer is not running."
MSG_TIMEOUT = "CellXplorer did not answer in time."
MSG_NOT_RUNNING_OR_OFF = (
    "CellXplorer is not running, or its AI connection is off. Start CellXplorer and turn on "
    "Settings → AI connection."
)
MSG_OFF = "The CellXplorer AI connection is off. Turn it on in Settings → AI connection."
MSG_RECONNECT = (
    "CellXplorer refused this client's key. It may have been revoked or replaced: copy the setup "
    "command again from Settings → AI connection (New key)."
)
MSG_NO_KEY = (
    "This client has no CellXplorer key. Copy the setup command again from Settings → AI "
    "connection, so that CELLXPLORER_CLIENT_KEY is set."
)
CLIENT_KEY_ENV = "CELLXPLORER_CLIENT_KEY"

# transport(method, url, headers, body_bytes_or_None, timeout) -> (status, parsed_json_or_None)
Transport = Callable[[str, str, dict, "bytes | None", float], "tuple[int, Any]"]


class BridgeError(Exception):
    """A failure to reach the backend, carrying the user-facing message."""


class BridgeHttpError(BridgeError):
    """The backend answered with an error status that is not a connection problem."""

    def __init__(self, status: int, detail: str, message: str):
        super().__init__(message)
        self.status = status
        self.detail = detail


class _Inflight:
    """One ``tools/call`` the client is waiting for."""

    def __init__(self, request_id: Any, params: dict):
        self.request_id = request_id
        self.call_id = secrets.token_urlsafe(12)
        meta = params.get("_meta")
        token = meta.get("progressToken") if isinstance(meta, dict) else None
        self.progress_token = token if isinstance(token, (str, int)) and not isinstance(token, bool) else None
        self.cancelled = False
        self.finished = threading.Event()


class _Outgoing:
    """A request this bridge sent to the client (elicitation) and its answer."""

    def __init__(self, request_id: str, inflight: "_Inflight | None" = None):
        self.request_id = request_id
        self.inflight = inflight
        self.done = threading.Event()
        self.response: "dict | None" = None
        self.abandoned = False


def log(message: str) -> None:
    # A windowed executable may have no stderr. print(file=None) would write to
    # stdout, which is the protocol stream, so drop the message instead.
    stream = sys.stderr
    if stream is None:
        return
    try:
        print(f"[cellxplorer-mcp] {message}", file=stream, flush=True)
    except (OSError, ValueError):
        pass


# Spec 138.4 M4: one keep-alive connection per bridge thread. A connection idle
# longer than this is replaced rather than reused, well inside the backend's
# 5-second keep-alive, so a request never meets a socket the server closed.
# A backend that restarted sooner has closed it too: `_closed_by_peer` notices
# before anything is sent, so no request is ever repeated.
KEEP_ALIVE_IDLE_S = 2.0
CONNECTOR_SETTLED_NS = 2_000_000_000
_connections = threading.local()


def _closed_by_peer(connection: http.client.HTTPConnection) -> bool:
    """Whether an idle connection was closed or reset; between requests nothing else makes it readable."""
    if connection.sock is None:
        return False  # http.client opens a new one for the next request.
    try:
        return bool(select.select([connection.sock], [], [], 0)[0])
    except (OSError, ValueError):
        return True


def default_transport(method: str, url: str, headers: dict, body: "bytes | None", timeout: float):
    """One request on this thread's keep-alive connection to the local backend; never a proxy."""
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme != "http" or parsed.hostname != "127.0.0.1" or parsed.port is None:
        return _urllib_transport(method, url, headers, body, timeout)
    target = parsed.path + (f"?{parsed.query}" if parsed.query else "")
    held = getattr(_connections, "held", None)
    now = time.monotonic()
    if held is not None and (held[0] != parsed.port or now - held[2] > KEEP_ALIVE_IDLE_S or _closed_by_peer(held[1])):
        held[1].close()
        held = None
    connection = held[1] if held is not None else http.client.HTTPConnection("127.0.0.1", parsed.port, timeout=timeout)
    _connections.held = None
    connection.timeout = timeout
    if connection.sock is not None:
        connection.sock.settimeout(timeout)
    try:
        connection.request(method, target, body=body, headers=headers)
        response = connection.getresponse()
        status, raw = response.status, response.read()
    except BaseException:
        connection.close()
        raise
    if response.will_close:
        connection.close()
    else:
        _connections.held = (parsed.port, connection, time.monotonic())
    try:
        return status, json.loads(raw.decode("utf-8")) if raw else None
    except ValueError:
        return status, None


def _urllib_transport(method: str, url: str, headers: dict, body: "bytes | None", timeout: float):
    request = urllib.request.Request(url, data=body, headers=headers, method=method)
    # The connector file is trusted local state, but never follow a proxy setting.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(request, timeout=timeout) as response:
            status, raw = response.status, response.read()
    except urllib.error.HTTPError as error:
        status, raw = error.code, error.read()
    try:
        return status, json.loads(raw.decode("utf-8")) if raw else None
    except ValueError:
        return status, None


def resolve_connector_file(data_root: "Path | None" = None) -> Path:
    if data_root is None:
        from app.services.app_channel import resolve_data_root

        data_root = resolve_data_root(os.environ, Path.home())
    return Path(data_root) / "mcp" / "connector.json"


class Bridge:
    def __init__(
        self, connector_file: Path, transport: Transport = default_transport, client_key: "str | None" = None
    ):
        self.connector_file = Path(connector_file)
        self.transport = transport
        # The key identifies this client to the backend; it comes from the client's own configuration.
        self.client_key = (client_key if client_key is not None else os.environ.get(CLIENT_KEY_ENV, "")).strip()
        self.client_name: "str | None" = None
        # One bridge process is one session: the scientist's "for this session"
        # approvals (Spec 126.5) end with it.
        self.session_id = secrets.token_urlsafe(16)
        try:
            from app import process_identity

            self._bridge_started = process_identity.start_token()
            # Spec 126.19: a bridge started by a script or shell is not offered deletion questions.
            self._bridge_parent = process_identity.parent_image()
        except Exception:
            self._bridge_started = None
            self._bridge_parent = None
        self.app_version = "unknown"
        # What the client said it can do (Spec 126.13).
        self.protocol_version = DEFAULT_PROTOCOL
        self.client_capabilities: dict = {}
        self.elicitation_form = False
        self._out_lock = threading.Lock()
        self._stdout: "TextIO | None" = None
        self._write_failed = False
        self._state = threading.Lock()
        self._inflight: "dict[Any, _Inflight]" = {}
        self._outgoing: "dict[str, _Outgoing]" = {}
        self._elicitations: "dict[str, _Outgoing]" = {}
        # Approvals already answered or withdrawn: a prompt must not open for them afterwards.
        self._resolved_approvals: "set[tuple[str, str]]" = set()
        # Ids of the last calls that ended, so a late approval_resolved cannot re-add a mark.
        self._ended_calls: "list[str]" = []
        self._outgoing_seq = 0
        self._closing = threading.Event()
        self._idle = threading.Condition()
        self._pending_jobs = 0
        self._call_queue: "queue.Queue" = queue.Queue()
        self._light_queue: "queue.Queue" = queue.Queue()
        self._threads: "list[threading.Thread]" = []
        self._connector_cache: "tuple[tuple[int, int], dict] | None" = None

    # ---- backend access

    def _read_connector(self) -> dict:
        # Spec 138.4 M4: read again only when the file changed. A token or port change rewrites it.
        try:
            stat = self.connector_file.stat()
        except OSError:
            raise BridgeError(MSG_NOT_RUNNING_OR_OFF) from None
        key = (stat.st_mtime_ns, stat.st_size)
        cached = self._connector_cache
        if cached is not None and cached[0] == key:
            return dict(cached[1])
        connector = self._load_connector()
        # Two writes within one clock tick leave the same time and size, so a file
        # that has only just been written is read again rather than kept.
        settled = time.time_ns() - stat.st_mtime_ns > CONNECTOR_SETTLED_NS
        self._connector_cache = (key, connector) if settled else None
        return dict(connector)

    def _load_connector(self) -> dict:
        try:
            data = json.loads(self.connector_file.read_text(encoding="utf-8"))
            port = int(data["port"])
        except (OSError, ValueError, KeyError, TypeError):
            raise BridgeError(MSG_NOT_RUNNING_OR_OFF) from None
        if not 1 <= port <= 65535:
            raise BridgeError(MSG_NOT_RUNNING_OR_OFF)
        if isinstance(data.get("app_version"), str):
            self.app_version = data["app_version"]
        return {"port": port}

    def _request(self, method: str, path: str, body: "dict | None", timeout: float) -> Any:
        payload = None if body is None else json.dumps(body).encode("utf-8")
        if not self.client_key:
            raise BridgeError(MSG_NO_KEY)
        # The port is read on every call, so a backend restarted on another port is found.
        connector = self._read_connector()
        headers = {"Authorization": f"Bearer {self.client_key}", "Accept": "application/json"}
        if payload is not None:
            headers["Content-Type"] = "application/json"
        url = f"http://127.0.0.1:{connector['port']}{path}"
        try:
            status, parsed = self.transport(method, url, headers, payload, timeout)
        except TimeoutError:
            raise BridgeError(MSG_TIMEOUT) from None
        except urllib.error.URLError as error:
            # A connect timeout arrives wrapped; the backend is there but busy.
            if isinstance(error.reason, TimeoutError):
                raise BridgeError(MSG_TIMEOUT) from None
            raise BridgeError(MSG_NOT_RUNNING) from None
        except OSError:
            raise BridgeError(MSG_NOT_RUNNING) from None
        except http.client.HTTPException:  # e.g. IncompleteRead when the backend stops mid-reply
            raise BridgeError("CellXplorer stopped before it finished answering.") from None
        if status == 403:
            raise BridgeError(MSG_OFF)
        if status == 401:
            raise BridgeError(MSG_RECONNECT)
        if status != 200 or not isinstance(parsed, dict):
            detail = parsed.get("detail") if isinstance(parsed, dict) else None
            detail_text = detail if isinstance(detail, str) else ""
            raise BridgeHttpError(
                status, detail_text, f"CellXplorer returned an unexpected response ({status}). {detail or ''}".strip()
            )
        return parsed

    # ---- MCP methods

    def initialize(self, params: dict) -> dict:
        info = params.get("clientInfo") if isinstance(params, dict) else None
        if isinstance(info, dict) and isinstance(info.get("name"), str):
            self.client_name = info["name"][:200]
        requested = params.get("protocolVersion") if isinstance(params, dict) else None
        self.protocol_version = requested if requested in SUPPORTED_PROTOCOLS else DEFAULT_PROTOCOL
        capabilities = params.get("capabilities") if isinstance(params, dict) else None
        self.client_capabilities = capabilities if isinstance(capabilities, dict) else {}
        self.elicitation_form = _supports_form_elicitation(self.protocol_version, self.client_capabilities)
        try:
            self._read_connector()
        except BridgeError:
            pass
        return {
            "protocolVersion": self.protocol_version,
            "capabilities": {
                "tools": {"listChanged": False},
                "resources": {"listChanged": False, "subscribe": False},
                "prompts": {"listChanged": False},
            },
            "serverInfo": {"name": "cellxplorer", "version": self.app_version},
            "instructions": INSTRUCTIONS,
        }

    def tools_list(self) -> dict:
        try:
            return {"tools": self._request("GET", "/api/mcp/tools", None, LIST_TIMEOUT_S).get("tools", [])}
        except BridgeError as error:
            log(f"tools/list unavailable: {error}")
            return {"tools": []}

    def tools_call(self, params: dict, inflight: "_Inflight | None" = None) -> dict:
        call_id = inflight.call_id if inflight is not None else secrets.token_urlsafe(12)
        wants_progress = inflight is not None and inflight.progress_token is not None
        body = {
            "name": params["name"],
            "arguments": params.get("arguments") or {},
            "client_name": self.client_name,
            "session_id": self.session_id,
            "call_id": call_id,
            "elicitation_form": self.elicitation_form,
            "progress": wants_progress,
            **self._process_identity(),
        }
        if inflight is not None and (wants_progress or self.elicitation_form):
            self._spawn(self._watch_events_soon, (inflight,), "mcp-bridge-events")
        try:
            return self._request("POST", "/api/mcp/tools/call", body, CALL_TIMEOUT_S)
        except BridgeError as error:
            if inflight is not None and not inflight.cancelled:
                # The bridge gives up on this call: tell the backend, so a late call changes nothing.
                self._cancel_at_backend(inflight)
            return {"content": [{"type": "text", "text": str(error)}], "isError": True}
        finally:
            if inflight is not None:
                inflight.finished.set()
                self._abandon_elicitations(inflight)
                self._forget_call(inflight)

    def _forget_call(self, inflight: "_Inflight") -> None:
        """The call ended: drop its answered-approval marks (the set stays bounded by live calls)."""
        with self._state:
            self._resolved_approvals = {key for key in self._resolved_approvals if key[0] != inflight.call_id}
            self._ended_calls.append(inflight.call_id)
            del self._ended_calls[:-64]

    def resources_list(self) -> dict:
        try:
            return self._request("POST", "/api/mcp/resources/list", self._identity(), RESOURCE_TIMEOUT_S)
        except BridgeError as error:
            log(f"resources/list unavailable: {error}")
            return {"resources": []}

    def resource_templates(self) -> dict:
        try:
            return self._request("GET", "/api/mcp/resources/templates", None, LIST_TIMEOUT_S)
        except BridgeError as error:
            log(f"resources/templates/list unavailable: {error}")
            return {"resourceTemplates": []}

    def prompts_list(self) -> dict:
        try:
            return self._request("GET", "/api/mcp/prompts", None, LIST_TIMEOUT_S)
        except BridgeError as error:
            log(f"prompts/list unavailable: {error}")
            return {"prompts": []}

    def _identity(self) -> dict:
        return {"client_name": self.client_name, "session_id": self.session_id, **self._process_identity()}

    def _process_identity(self) -> dict:
        """This process, so the backend can end the session when a client kills the bridge (no goodbye)."""
        identity: dict = {"bridge_pid": os.getpid()}
        if self._bridge_started is not None:
            identity["bridge_started"] = self._bridge_started
        if self._bridge_parent:
            identity["bridge_parent"] = self._bridge_parent
        return identity

    def _forward(self, request_id: Any, path: str, body: dict, timeout: float, not_found: int = -32602) -> dict:
        """A request whose failure is a JSON-RPC error: 404/422 map to MCP's codes, the rest to -32603."""
        try:
            return _result(request_id, self._request("POST", path, body, timeout))
        except BridgeHttpError as error:
            if error.status == 404:
                return _error(request_id, -32002, error.detail or "Not found")
            if error.status == 422:
                return _error(request_id, -32602, error.detail or "Invalid params")
            return _error(request_id, -32603, str(error))
        except BridgeError as error:
            return _error(request_id, -32603, str(error))

    def _spawn(self, target: Any, args: tuple, name: str) -> None:
        thread = threading.Thread(target=target, args=args, name=name, daemon=True)
        with self._state:
            # Keep the list to live threads; a long session starts many short ones. A thread another
            # call appended but has not started yet is not alive either, and must stay listed.
            self._threads[:] = [t for t in self._threads if t.ident is None or t.is_alive()]
            self._threads.append(thread)
        thread.start()

    # ---- events, progress and elicitation (Spec 126.13)

    def _watch_events_soon(self, inflight: "_Inflight") -> None:
        # Spec 138.4 M4: a call that answers within 60 ms needs no event stream.
        if not inflight.finished.wait(EVENT_DELAY_S):
            self._watch_events(inflight)

    def _watch_events(self, inflight: "_Inflight") -> None:
        after = 0
        unknown_polls = 0
        while not inflight.finished.is_set() and not self._closing.is_set() and not inflight.cancelled:
            try:
                reply = self._request(
                    "GET",
                    f"/api/mcp/calls/{inflight.call_id}/events?after={after}&wait={EVENT_WAIT_S}",
                    None,
                    EVENT_TIMEOUT_S,
                )
            except BridgeError:
                if inflight.finished.wait(0.5):
                    return
                continue
            if reply.get("state") == "unknown":
                # The call has not reached the backend yet (or is already gone).
                unknown_polls += 1
                if unknown_polls > 100 or inflight.finished.wait(0.1):
                    return
                continue
            for event in reply.get("events") or []:
                if isinstance(event, dict):
                    after = max(after, int(event.get("seq") or 0))
                    self._on_event(inflight, event)
            if reply.get("done"):
                return

    def _on_event(self, inflight: "_Inflight", event: dict) -> None:
        kind = event.get("type")
        if kind == "progress" and inflight.progress_token is not None and not inflight.cancelled:
            params: dict = {
                "progressToken": inflight.progress_token,
                "progress": event.get("progress", 0),
            }
            if isinstance(event.get("total"), (int, float)):
                params["total"] = event["total"]
            if isinstance(event.get("message"), str):
                params["message"] = event["message"]
            self._notify("notifications/progress", params)
        elif kind == "approval_wait" and self.elicitation_form and not inflight.cancelled:
            self._spawn(self._elicit, (inflight, event), "mcp-bridge-elicit")
        elif kind == "approval_resolved":
            approval_id = str(event.get("approval_id"))
            with self._state:
                # Per call: a retry of a call whose wait timed out is a new call with its own prompt.
                if inflight.call_id not in self._ended_calls:
                    self._resolved_approvals.add((inflight.call_id, approval_id))
            self._abandon_elicitation(approval_id)

    def _new_outgoing(self, inflight: "_Inflight | None" = None) -> "_Outgoing":
        with self._state:
            self._outgoing_seq += 1
            outgoing = _Outgoing(f"cx-{self._outgoing_seq}", inflight)
            self._outgoing[outgoing.request_id] = outgoing
            return outgoing

    def _elicit(self, inflight: "_Inflight", event: dict) -> None:
        """Ask the client to show an approval; post its answer to the backend (first answer wins)."""
        approval_id = str(event.get("approval_id") or "")
        summary = str(event.get("summary") or "A CellXplorer action")
        outgoing = self._new_outgoing(inflight)
        with self._state:
            if (
                inflight.finished.is_set()
                or self._closing.is_set()
                or (inflight.call_id, approval_id) in self._resolved_approvals
            ):
                # Ended, or answered before this prompt could open (Review 2 R2-F9).
                self._outgoing.pop(outgoing.request_id, None)
                return
            self._elicitations[approval_id] = outgoing
        once_only = bool(event.get("once_only"))
        labels = {
            "once": "Allow once",
            "category": SESSION_LABELS.get(str(event.get("category") or ""), "Allow this kind of action for this session"),
            "deny": "Deny",
        }
        choices = ONCE_ONLY_DECISIONS if once_only else DECISIONS
        message = _question_text(summary, event.get("consequences"), once_only)
        self._send(
            {
                "jsonrpc": "2.0",
                "id": outgoing.request_id,
                "method": "elicitation/create",
                "params": {
                    "message": message,
                    "requestedSchema": {
                        "type": "object",
                        "properties": {
                            "decision": {
                                "type": "string",
                                "title": "Your answer",
                                "enum": list(choices),
                                "enumNames": [labels[key] for key in choices],
                            }
                        },
                        "required": ["decision"],
                    },
                },
            }
        )
        outgoing.done.wait()
        with self._state:
            self._outgoing.pop(outgoing.request_id, None)
            if self._elicitations.get(approval_id) is outgoing:
                del self._elicitations[approval_id]
        if outgoing.abandoned or outgoing.response is None:
            # The approval was answered elsewhere, or the call ended: close the client's prompt.
            self._notify("notifications/cancelled", {"requestId": outgoing.request_id, "reason": "No longer needed"})
            return
        decision = _decision_of(outgoing.response)
        if decision is None or (once_only and decision not in ONCE_ONLY_DECISIONS):
            decision = "dismiss"  # unusable: nothing runs, and the call is told the question was not answered
        try:
            self._request(
                "POST",
                f"/api/mcp/approvals/{approval_id}/client-decision",
                {"decision": decision, "session_id": self.session_id},
                LIST_TIMEOUT_S,
            )
        except BridgeHttpError as error:
            # 404/409: the first answer was somewhere else. Anything else is a real failure.
            if error.status not in (404, 409):
                log(f"approval answer refused ({error.status}): {error.detail or error}")
        except BridgeError as error:
            log(f"approval answer not delivered: {error}")

    def _abandon_elicitation(self, approval_id: str) -> None:
        with self._state:
            outgoing = self._elicitations.pop(approval_id, None)
        if outgoing is not None:
            outgoing.abandoned = True
            outgoing.done.set()

    def _abandon_elicitations(self, inflight: "_Inflight | None" = None) -> None:
        """Close the prompts of one call (it ended) or, without one, every prompt (the session ended)."""
        with self._state:
            keys = [
                key
                for key, outgoing in self._elicitations.items()
                if inflight is None or outgoing.inflight is inflight
            ]
            pending = [self._elicitations.pop(key) for key in keys]
        for outgoing in pending:
            outgoing.abandoned = True
            outgoing.done.set()

    # ---- cancellation (Spec 126.13)

    def _on_cancelled(self, params: Any) -> None:
        request_id = params.get("requestId") if isinstance(params, dict) else None
        with self._state:
            inflight = self._inflight.get(request_id)
            if inflight is None or inflight.cancelled:
                return
            inflight.cancelled = True
        self._spawn(self._cancel_at_backend, (inflight,), "mcp-bridge-cancel")

    def _cancel_at_backend(self, inflight: "_Inflight") -> None:
        try:
            self._request("POST", f"/api/mcp/calls/{inflight.call_id}/cancel", {"session_id": self.session_id}, END_TIMEOUT_S)
        except BridgeError as error:
            log(f"cancel not delivered: {error}")
        except Exception as error:
            log(f"cancel failed: {error!r}")
        finally:
            # Whatever the backend answers, the client no longer waits for this call.
            inflight.finished.set()
            self._abandon_elicitations(inflight)
            self._forget_call(inflight)

    # ---- JSON-RPC

    def handle(self, message: Any) -> "dict | None":
        if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
            return _error(message.get("id") if isinstance(message, dict) else None, -32600, "Invalid request")
        if not isinstance(message.get("method"), str):
            if "id" in message and ("result" in message or "error" in message):
                self._route_response(message)  # the client's answer to a request of ours
                return None
            return _error(message.get("id"), -32600, "Invalid request")
        method = message["method"]
        is_notification = "id" not in message
        request_id = message.get("id")
        params = message.get("params")
        if params is None:
            params = {}
        if is_notification:
            if method == "notifications/cancelled":
                self._on_cancelled(params)
            return None
        if not isinstance(params, dict):
            return _error(request_id, -32602, "Invalid params")
        if method == "initialize":
            return _result(request_id, self.initialize(params))
        if method == "ping":
            return _result(request_id, {})
        if method == "tools/list":
            return _result(request_id, self.tools_list())
        if method == "tools/call":
            invalid = _invalid_call(request_id, params)
            if invalid is not None:
                return invalid
            inflight = _Inflight(request_id, params)
            return _result(request_id, self.tools_call(params, inflight if self._stdout is not None else None))
        if method == "resources/list":
            return _result(request_id, self.resources_list())
        if method == "resources/templates/list":
            return _result(request_id, self.resource_templates())
        if method == "resources/read":
            if not isinstance(params.get("uri"), str) or not params["uri"]:
                return _error(request_id, -32602, "resources/read requires a uri")
            return self._forward(request_id, "/api/mcp/resources/read", {**self._identity(), "uri": params["uri"]}, RESOURCE_TIMEOUT_S)
        if method == "prompts/list":
            return _result(request_id, self.prompts_list())
        if method == "prompts/get":
            if not isinstance(params.get("name"), str) or not params["name"]:
                return _error(request_id, -32602, "prompts/get requires a prompt name")
            arguments = params.get("arguments")
            if arguments is not None and not isinstance(arguments, dict):
                return _error(request_id, -32602, "arguments must be an object")
            return self._forward(
                request_id, "/api/mcp/prompts/get", {"name": params["name"], "arguments": arguments or {}}, LIST_TIMEOUT_S
            )
        return _error(request_id, -32601, f"Method not found: {method}")

    def handle_line(self, line: str) -> "dict | None":
        try:
            message = json.loads(line)
        except ValueError:
            return _error(None, -32700, "Parse error")
        return self.handle_message(message)

    def handle_message(self, message: Any) -> "dict | None":
        """A parsed message (Spec 138.4 M4: each line is parsed once)."""
        try:
            return self.handle(message)
        except Exception as error:  # never let one message kill the session
            log(f"internal error: {error!r}")
            request_id = message.get("id") if isinstance(message, dict) else None
            return _error(request_id, -32603, "Internal error")

    def _route_response(self, message: dict) -> None:
        with self._state:
            outgoing = self._outgoing.get(message.get("id"))
        if outgoing is not None:
            outgoing.response = message
            outgoing.done.set()

    def end_session(self) -> None:
        """Tell the backend this session is over (best effort, short timeout)."""
        try:
            self._request("POST", f"/api/mcp/sessions/{self.session_id}/end", {}, END_TIMEOUT_S)
        except BridgeError as error:
            log(f"session end not delivered: {error}")
        except Exception as error:  # never let the goodbye raise
            log(f"session end failed: {error!r}")

    # ---- the serve loop

    def _send(self, message: dict) -> None:
        line = json.dumps(message, ensure_ascii=True) + "\n"
        with self._out_lock:
            if self._stdout is None or self._write_failed:
                return
            try:
                self._stdout.write(line)
                self._stdout.flush()
            except (OSError, ValueError):
                self._write_failed = True  # the client went away; the reader sees end of input soon

    def _notify(self, method: str, params: dict) -> None:
        self._send({"jsonrpc": "2.0", "method": method, "params": params})

    def _enqueue(self, jobs: "queue.Queue", job: Any) -> None:
        with self._idle:
            self._pending_jobs += 1
        jobs.put(job)

    def _worker(self, jobs: "queue.Queue") -> None:
        while True:
            job = jobs.get()
            if job is None:
                return
            try:
                job()
            except Exception as error:  # one failed job must not kill the worker
                log(f"worker error: {error!r}")
            finally:
                with self._idle:
                    self._pending_jobs -= 1
                    self._idle.notify_all()

    def _start_workers(self) -> None:
        for number in range(MAX_CALL_WORKERS):
            self._threads.append(
                threading.Thread(target=self._worker, args=(self._call_queue,), name=f"mcp-bridge-call-{number}", daemon=True)
            )
        for number in range(MAX_LIGHT_WORKERS):
            self._threads.append(
                threading.Thread(target=self._worker, args=(self._light_queue,), name=f"mcp-bridge-light-{number}", daemon=True)
            )
        for thread in self._threads:
            thread.start()

    def _run_light(self, message: Any) -> None:
        try:
            response = self.handle(message)
        except Exception as error:
            log(f"internal error: {error!r}")
            response = _error(message.get("id") if isinstance(message, dict) else None, -32603, "Internal error")
        if response is not None:
            self._send(response)

    def _run_call(self, message: dict, inflight: "_Inflight") -> None:
        try:
            if inflight.cancelled:
                return  # cancelled while it waited for a worker: never sent to the backend
            result = self.tools_call(message["params"], inflight)
            if not inflight.cancelled:  # a cancelled call gets no reply (MCP)
                self._send(_result(message["id"], result))
        finally:
            with self._state:
                self._inflight.pop(message["id"], None)
            inflight.finished.set()

    def _dispatch_line(self, line: str) -> None:
        try:
            message = json.loads(line)
        except ValueError:
            self._send(_error(None, -32700, "Parse error"))
            return
        if not isinstance(message, dict) or not isinstance(message.get("method"), str) or "id" not in message:
            # Responses, notifications and malformed messages are handled at once.
            response = self.handle_message(message)
            if response is not None:
                self._send(response)
            return
        method = message["method"]
        if method in ("initialize", "ping"):
            self._send(self.handle_message(message))
            return
        if method == "tools/call":
            params = message.get("params")
            params = {} if params is None else params
            if message.get("jsonrpc") != "2.0" or not isinstance(params, dict):
                self._send(self.handle_message(message))
                return
            invalid = _invalid_call(message["id"], params)
            if invalid is not None:
                self._send(invalid)
                return
            message["params"] = params
            inflight = _Inflight(message["id"], params)
            with self._state:
                self._inflight[message["id"]] = inflight
            self._enqueue(self._call_queue, lambda: self._run_call(message, inflight))
            return
        self._enqueue(self._light_queue, lambda: self._run_light(message))

    def serve(self, stdin: TextIO, stdout: TextIO) -> None:
        self._stdout = stdout
        self._start_workers()
        try:
            for line in stdin:
                if not line.strip():
                    continue
                self._dispatch_line(line)
        finally:
            self._shutdown()

    def _shutdown(self) -> None:
        """End of input: stop what runs, say goodbye, and join every thread this bridge started."""
        # Requests the client already sent are answered first, within a short grace period.
        with self._idle:
            self._idle.wait_for(lambda: self._pending_jobs == 0, DRAIN_SECONDS)
        self._closing.set()
        with self._state:
            running = list(self._inflight.values())
        for inflight in running:
            inflight.cancelled = True  # no reply to a client that has gone
        # One request ends the session at the backend, which also cancels its calls and approvals.
        self.end_session()
        for inflight in running:
            inflight.finished.set()
        self._abandon_elicitations()
        for _ in range(MAX_CALL_WORKERS):
            self._call_queue.put(None)
        for _ in range(MAX_LIGHT_WORKERS):
            self._light_queue.put(None)
        deadline = time.monotonic() + JOIN_SECONDS
        for thread in list(self._threads):
            thread.join(max(0.0, deadline - time.monotonic()))
        with self._out_lock:
            self._stdout = None


def _supports_form_elicitation(protocol_version: str, capabilities: dict) -> bool:
    if protocol_version < ELICITATION_MIN_PROTOCOL:
        return False
    elicitation = capabilities.get("elicitation")
    if not isinstance(elicitation, dict):
        return False
    # ``{}`` means form mode only; newer clients list the modes they support.
    return not elicitation or "form" in elicitation


def _invalid_call(request_id: Any, params: dict) -> "dict | None":
    if not isinstance(params.get("name"), str) or not params["name"]:
        return _error(request_id, -32602, "tools/call requires a tool name")
    if not isinstance(params.get("arguments", {}), (dict, type(None))):
        return _error(request_id, -32602, "arguments must be an object")
    return None


MAX_QUESTION_LINES = 12


def _question_text(summary: str, details: Any, once_only: bool) -> str:
    """The client's question: the action and its consequences (Spec 126.19). CellXplorer asks only here."""
    lines = [f"CellXplorer asks before this runs: {summary}"]
    if isinstance(details, list):
        shown = [str(line)[:300] for line in details if isinstance(line, str) and line.strip()][:MAX_QUESTION_LINES]
        if shown:
            lines.append("")
            for line in shown:
                text = line.strip()
                # A heading ("Findings the assistant accepts on your behalf:") stays; items are bulleted once.
                lines.append(text if text.endswith(":") else f"- {text.removeprefix('- ')}")
    lines.append("")
    if once_only:
        lines.append("CellXplorer asks every time for this; Allow once applies to this one call.")
    else:
        lines.append("Allow for this session covers this kind of action until this connection ends.")
    lines.append("If you close this question, nothing runs.")
    return "\n".join(lines)


def _decision_of(response: dict) -> "str | None":
    """The scientist's choice from an elicitation answer; ``None`` for nonsense.

    ``decline`` is Deny. ``cancel`` (closed without an answer) and an error are ``dismiss``: the call
    stops waiting and the approval is withdrawn (Spec 126.20).
    """
    if "error" in response:
        return "dismiss"
    result = response.get("result")
    if not isinstance(result, dict):
        return None
    action = result.get("action")
    if action == "decline":
        return "deny"
    if action == "cancel":
        return "dismiss"
    if action != "accept":
        return None
    content = result.get("content")
    choice = content.get("decision") if isinstance(content, dict) else None
    return choice if choice in DECISIONS else None


def _result(request_id: Any, result: dict) -> dict:
    return {"jsonrpc": "2.0", "id": request_id, "result": result}


def _error(request_id: Any, code: int, message: str) -> dict:
    return {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}


def _standard_stream(fd: int, mode: str) -> "TextIO | None":
    """Open an inherited standard handle that the interpreter left unset.

    The packaged backend is a windowed executable (Spec 126.4). When an MCP
    client starts it with pipes, Python may still leave ``sys.stdin`` /
    ``sys.stdout`` as None, so open the descriptor or, on Windows, the Win32
    standard handle directly.
    """
    newline = "\n" if "w" in mode else None
    try:
        return open(fd, mode, encoding="utf-8", newline=newline, closefd=False)
    except OSError:
        pass
    if os.name != "nt":
        return None
    try:
        import ctypes
        import msvcrt

        get_std_handle = ctypes.windll.kernel32.GetStdHandle
        get_std_handle.restype = ctypes.c_void_p
        handle = get_std_handle({0: -10, 1: -11, 2: -12}[fd])
        if not handle or handle == ctypes.c_void_p(-1).value:
            return None
        flags = os.O_RDONLY if "r" in mode else os.O_WRONLY
        return open(msvcrt.open_osfhandle(handle, flags), mode, encoding="utf-8", newline=newline)
    except (OSError, ValueError, AttributeError, KeyError):
        return None


def main(argv: "list[str] | None" = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    data_root: "Path | None" = None
    if "--data" in args:
        index = args.index("--data")
        if index + 1 >= len(args):
            log("--data needs a folder")
            return 2
        data_root = Path(args[index + 1])
    if sys.stderr is None:
        sys.stderr = _standard_stream(2, "w")
    stdin = sys.stdin if sys.stdin is not None else _standard_stream(0, "r")
    stdout = sys.stdout if sys.stdout is not None else _standard_stream(1, "w")
    if stdin is None or stdout is None:
        log("no standard input or output; an MCP client starts the bridge with pipes")
        return 2
    for stream in (stdin, stdout):
        try:
            stream.reconfigure(encoding="utf-8", newline="\n" if stream is stdout else None)
        except (AttributeError, ValueError):
            pass
    Bridge(resolve_connector_file(data_root)).serve(stdin, stdout)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
