"""The Settings "Test" button: run a client's bridge and talk MCP to it (Spec 126.14).

The backend starts the same command a client would (``mcp_connector.bridge_command``) with a
short-lived test key for that client, sends ``initialize``, ``tools/list`` and a ``get_library_info``
call over its stdio, and reports each step. It checks the bridge program, the data folder it
finds, the connection and the tools. It cannot check the key stored in an AI client's own
configuration (only a hash is kept here); a wrong key shows up in that client as "refused".
"""

from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import threading
import time
from typing import Any

from .. import api_guard

STEP_TIMEOUT_SECONDS = 20.0
TOTAL_TIMEOUT_SECONDS = 45.0
PROTOCOL = "2025-06-18"


def _read_lines(stream, lines: "queue.Queue[str | None]") -> None:
    try:
        for line in stream:
            lines.put(line)
    except (OSError, ValueError):
        pass
    finally:
        lines.put(None)


def _tail(stream_text: str, limit: int = 400) -> str:
    clean = " ".join(stream_text.split())
    return clean[-limit:]


def run(command: dict, *, timeout: float = TOTAL_TIMEOUT_SECONDS) -> dict:
    """Run ``command`` (a ``bridge_command`` dict) and return ``{"ok", "steps": [{"name", "ok", "detail"}]}``."""
    steps: list[dict] = []

    def step(name: str, ok: bool, detail: str) -> None:
        steps.append({"name": name, "ok": ok, "detail": detail})

    # An AI client starts the bridge without the window's token; so does the test (Spec 126.14 review).
    inherited = {k: v for k, v in os.environ.items() if k != api_guard.TOKEN_ENV}
    env = {**inherited, **{k: str(v) for k, v in (command.get("env") or {}).items()}}
    argv = [command["command"], *command.get("args", [])]
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
    try:
        process = subprocess.Popen(
            argv,
            cwd=command.get("cwd") or None,
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            creationflags=flags,
        )
    except OSError as error:
        step("Start the bridge", False, f"The bridge program could not be started: {error.strerror or error}.")
        return {"ok": False, "steps": steps}
    lines: "queue.Queue[str | None]" = queue.Queue()
    errors: list[str] = []
    threading.Thread(target=_read_lines, args=(process.stdout, lines), daemon=True).start()
    threading.Thread(target=lambda: errors.append(process.stderr.read() or ""), daemon=True).start()
    deadline = time.monotonic() + timeout

    def send(message: dict) -> None:
        process.stdin.write(json.dumps(message) + "\n")
        process.stdin.flush()

    def receive(request_id: int, name: str) -> dict | None:
        limit = min(deadline, time.monotonic() + STEP_TIMEOUT_SECONDS)
        while True:
            remaining = limit - time.monotonic()
            if remaining <= 0:
                step(name, False, f"The bridge did not answer within {int(STEP_TIMEOUT_SECONDS)} seconds.")
                return None
            try:
                line = lines.get(timeout=remaining)
            except queue.Empty:
                continue
            if line is None:
                time.sleep(0.2)
                code = process.poll()
                detail = f"The bridge stopped (exit code {code})." if code is not None else "The bridge closed its output."
                if errors and errors[0].strip():
                    detail += f" {_tail(errors[0])}"
                step(name, False, detail)
                return None
            try:
                message = json.loads(line)
            except ValueError:
                continue
            if isinstance(message, dict) and message.get("id") == request_id:
                return message

    try:
        send(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": PROTOCOL,
                    "capabilities": {},
                    "clientInfo": {"name": "CellXplorer connection test", "version": "1"},
                },
            }
        )
        reply = receive(1, "Start the bridge")
        if reply is None:
            return {"ok": False, "steps": steps}
        info = (reply.get("result") or {}).get("serverInfo") or {}
        if "error" in reply or not info:
            step("Start the bridge", False, "The bridge answered initialize with an error.")
            return {"ok": False, "steps": steps}
        step("Start the bridge", True, f"The bridge started (CellXplorer {info.get('version', 'unknown')}).")
        send({"jsonrpc": "2.0", "method": "notifications/initialized"})

        send({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        reply = receive(2, "List the tools")
        if reply is None:
            return {"ok": False, "steps": steps}
        tools = (reply.get("result") or {}).get("tools") or []
        if not tools:
            step(
                "List the tools",
                False,
                "The bridge listed no tools. CellXplorer may not be running, or its AI connection is off.",
            )
            return {"ok": False, "steps": steps}
        step("List the tools", True, f"{len(tools)} tools are available.")

        send(
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {"name": "get_library_info", "arguments": {}},
            }
        )
        reply = receive(3, "Read the library")
        if reply is None:
            return {"ok": False, "steps": steps}
        result: Any = reply.get("result") or {}
        if "error" in reply or result.get("isError"):
            text = " ".join(str(item.get("text", "")) for item in result.get("content") or [] if isinstance(item, dict))
            step("Read the library", False, _tail(text) or "get_library_info failed.")
            return {"ok": False, "steps": steps}
        data = result.get("structuredContent") or {}
        step(
            "Read the library",
            True,
            f"get_library_info worked: {data.get('cells', '?')} cells, {data.get('replicate_groups', '?')} replicate groups, "
            f"{data.get('analyses', '?')} analyses.",
        )
        return {"ok": True, "steps": steps}
    except (BrokenPipeError, OSError, ValueError):
        step("Talk to the bridge", False, "The bridge closed the connection unexpectedly.")
        return {"ok": False, "steps": steps}
    finally:
        try:
            process.stdin.close()
        except OSError:
            pass
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)
