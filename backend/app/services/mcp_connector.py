"""AI-client connection state and connector token file (Spec 126.1).

The connection is off by default. Turning it on creates a token, stores only its
SHA-256 in ``AppSetting`` and writes the token and backend port to
``<data root>/mcp/connector.json`` for the stdio bridge. The file is the only
place the token exists. Turning the connection off deletes it. See
``docs/agent-knowledge/architecture.md`` (AI connector boundary).
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import secrets
import sys
import threading
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy.orm import Session

from .. import config
from ..models import AppSetting
from . import app_channel, database_identity, mcp_approvals
from .activity_log import record_activity

logger = logging.getLogger(__name__)

ENABLED_KEY = "mcp.enabled"
# Replaced by the create policy (Spec 126.5); only read to carry a stored "1" over.
LEGACY_ALLOW_SAVE_KEY = "mcp.allow_save"
POLICY_KEYS = {
    "work": "mcp.policy.work",
    "create": "mcp.policy.create",
    "change": "mcp.policy.change",
}
POLICY_VALUES = {
    "work": ("allow", "ask"),
    "create": ("allow", "ask", "off"),
    "change": ("allow", "ask", "off"),
}
POLICY_DEFAULTS = {"work": "allow", "create": "ask", "change": "ask"}
POLICY_LABELS = {"work": "Work", "create": "Create", "change": "Change"}
TOKEN_HASH_KEY = "mcp.token_sha256"
# "Approve in the AI client too" (Spec 126.13): CellXplorer may also ask the client to show an
# approval (MCP elicitation). On unless the scientist turned it off.
APPROVE_IN_CLIENT_KEY = "mcp.approve_in_client"

CONNECTOR_FILE_VERSION = 1
DEFAULT_PORT = 8642
SERVER_NAME = "cellxplorer"


def server_name(channel: str | None = None) -> str:
    """The client-side server name; channel-specific so editions can coexist."""
    channel = channel or app_channel.app_channel()
    return SERVER_NAME if channel == "stable" else f"{SERVER_NAME}-{channel}"

OFF_MESSAGES = {
    "create": "Creating new things is off in Settings → AI connection.",
    "change": "Changing existing things is off in Settings → AI connection.",
}
OFF_MESSAGE = "The CellXplorer AI connection is off. Turn it on in Settings → AI connection."

_lock = threading.Lock()
_last_contact_at: datetime | None = None
_last_client_name: str | None = None


# ----------------------------------------------------------------- helpers


def connector_file_path() -> Path:
    return Path(config.APP_DATA_DIR) / "mcp" / "connector.json"


def backend_port() -> int:
    try:
        port = int(os.environ.get("CELLXPLORER_PORT", str(DEFAULT_PORT)))
    except ValueError:
        return DEFAULT_PORT
    return port if 1 <= port <= 65535 else DEFAULT_PORT


def _get(db: Session, key: str) -> str | None:
    row = db.get(AppSetting, key)
    return row.value if row else None


def _set(db: Session, key: str, value: str | None) -> None:
    row = db.get(AppSetting, key)
    if row:
        row.value = value
    else:
        db.add(AppSetting(key=key, value=value))


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def is_enabled(db: Session) -> bool:
    return _get(db, ENABLED_KEY) == "1"


def get_policies(db: Session) -> dict[str, str]:
    """The policy of each category that can be configured (read is always allowed)."""
    policies = {}
    for category, key in POLICY_KEYS.items():
        stored = _get(db, key)
        if stored in POLICY_VALUES[category]:
            policies[category] = stored
        elif category == "create" and stored is None and _get(db, LEGACY_ALLOW_SAVE_KEY) == "1":
            policies[category] = "allow"
        else:
            policies[category] = POLICY_DEFAULTS[category]
    return policies


def approve_in_client(db: Session) -> bool:
    return _get(db, APPROVE_IN_CLIENT_KEY) != "0"


def policy_for(db: Session, category: str) -> str:
    """``allow``, ``ask`` or ``off`` for a tool category."""
    if category == "read":
        return "allow"
    return get_policies(db)[category]


def _carry_over_legacy_save(db: Session) -> None:
    """Persist the old saving switch as the create policy, then forget it."""
    legacy = db.get(AppSetting, LEGACY_ALLOW_SAVE_KEY)
    if legacy is None:
        return
    if _get(db, POLICY_KEYS["create"]) is None and legacy.value == "1":
        _set(db, POLICY_KEYS["create"], "allow")
    db.delete(legacy)


# -------------------------------------------------------------- token file


def _write_connector_file(db: Session, token: str) -> None:
    path = connector_file_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "version": CONNECTOR_FILE_VERSION,
        "port": backend_port(),
        "token": token,
        "channel": app_channel.app_channel(),
        "library_id": database_identity.ensure_database_instance_id(db),
        "app_version": config.APP_VERSION,
        # The backend that owns the file: a second backend on the same data root
        # (one that will fail to bind its port) must leave it alone.
        "pid": os.getpid(),
    }
    temp = path.with_name(f"{path.name}.{os.getpid()}.{secrets.token_hex(4)}.tmp")
    try:
        temp.write_text(json.dumps(payload), encoding="utf-8")
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def remove_connector_file() -> None:
    try:
        connector_file_path().unlink(missing_ok=True)
    except OSError:
        logger.warning("Could not remove the AI connector file", exc_info=True)


def _file_owner_pid() -> int | None:
    try:
        pid = json.loads(connector_file_path().read_text(encoding="utf-8")).get("pid")
    except (OSError, ValueError, AttributeError):
        return None
    return pid if isinstance(pid, int) and pid > 0 else None


def _process_alive(pid: int) -> bool:
    if pid == os.getpid():
        return True
    if os.name == "nt":
        import ctypes

        kernel32 = ctypes.windll.kernel32
        kernel32.OpenProcess.restype = ctypes.c_void_p
        kernel32.GetExitCodeProcess.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong)]
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
        handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return False
        try:
            code = ctypes.c_ulong()
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return False
            return code.value == 259  # STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def owned_by_another_backend() -> bool:
    """The connector file belongs to another backend process that is still running."""
    pid = _file_owner_pid()
    return pid is not None and pid != os.getpid() and _process_alive(pid)


def release_on_shutdown() -> None:
    """Remove the connector file at shutdown only if this process wrote it."""
    if _file_owner_pid() == os.getpid():
        remove_connector_file()


def _issue_token(db: Session) -> None:
    token = secrets.token_urlsafe(32)
    _write_connector_file(db, token)
    _set(db, TOKEN_HASH_KEY, _hash(token))


# ------------------------------------------------------------------- state


def connector_state(db: Session) -> dict:
    enabled = is_enabled(db)
    with _lock:
        contact = _last_contact_at
        client = _last_client_name
    return {
        "enabled": enabled,
        "policies": get_policies(db),
        "approve_in_client": approve_in_client(db),
        "connector_file": str(connector_file_path()),
        "last_contact_at": contact.isoformat() if contact else None,
        "last_client_name": client,
        "port": backend_port(),
    }


def set_connector(
    db: Session,
    enabled: bool | None = None,
    policies: dict[str, str | None] | None = None,
    approve_in_client_too: bool | None = None,
) -> dict:
    was_enabled = is_enabled(db)
    events: list[tuple[str, str]] = []
    changes = {category: value for category, value in (policies or {}).items() if value is not None}
    for category, value in changes.items():
        if category not in POLICY_KEYS or value not in POLICY_VALUES[category]:
            raise ValueError(f"Unknown policy {category}={value}.")
    before = get_policies(db)

    if enabled is not None and enabled != was_enabled:
        if enabled:
            _set(db, ENABLED_KEY, "1")
            _issue_token(db)
            events.append(("mcp_connection_enabled", "AI connection turned on."))
        else:
            _set(db, ENABLED_KEY, "0")
            _set(db, TOKEN_HASH_KEY, None)
            remove_connector_file()
            # Grants and waiting approvals belong to the connection that is gone.
            mcp_approvals.end_all_sessions()
            events.append(("mcp_connection_disabled", "AI connection turned off."))
    if changes:
        _carry_over_legacy_save(db)
    for category, value in changes.items():
        _set(db, POLICY_KEYS[category], value)
        if value != before[category]:
            events.append(
                (
                    "mcp_policy_changed",
                    f"AI connection: {POLICY_LABELS[category]} actions set to {value}.",
                )
            )
    if approve_in_client_too is not None and approve_in_client_too != approve_in_client(db):
        _set(db, APPROVE_IN_CLIENT_KEY, "1" if approve_in_client_too else "0")
        events.append(
            (
                "mcp_approve_in_client_changed",
                "AI connection: approvals are also asked in the AI client."
                if approve_in_client_too
                else "AI connection: approvals are asked in CellXplorer only.",
            )
        )
    for action, message in events:
        record_activity(db, category="settings", action=action, message=message)
    db.commit()
    return connector_state(db)


def rotate_on_startup(db: Session) -> bool:
    """Issue a fresh token for this process when the connection is on.

    Lifespan startup runs before the port is bound, so a second backend started
    on the same data root (which then fails to bind) gets here too. While the
    file's owner is still running it is left as it is.
    """
    if owned_by_another_backend():
        logger.warning("Another CellXplorer backend owns the AI connector file; leaving it unchanged")
        return False
    if not is_enabled(db):
        remove_connector_file()
        return False
    _issue_token(db)
    db.commit()
    return True


def verify_token(db: Session, presented: str | None) -> bool:
    if not presented or not is_enabled(db):
        return False
    stored = _get(db, TOKEN_HASH_KEY)
    if not stored:
        return False
    return hmac.compare_digest(_hash(presented), stored)


def record_contact(client_name: str | None) -> None:
    global _last_contact_at, _last_client_name
    clean = (client_name or "").strip()[:80] or None
    with _lock:
        _last_contact_at = datetime.now(timezone.utc)
        if clean:
            _last_client_name = clean


def reset_contact_for_tests() -> None:
    global _last_contact_at, _last_client_name
    with _lock:
        _last_contact_at = None
        _last_client_name = None


# ----------------------------------------------------------- bridge command


def _quote(argument: str) -> str:
    if argument and not any(c in argument for c in ' \t"'):
        return argument
    return '"' + argument.replace('"', '\\"') + '"'


def bridge_command(frozen: bool | None = None, executable: str | None = None) -> dict:
    """The command an AI client runs to start the stdio bridge.

    Installed (frozen): the running sidecar executable with ``--mcp-bridge``
    (Spec 126.4). It pins the channel and this backend's exact data root, which
    the desktop shell passes to the sidecar, so the bridge reaches this library.
    Development: ``python -m app.mcp_bridge`` with ``backend/`` on the path.
    """
    frozen = getattr(sys, "frozen", False) if frozen is None else frozen
    executable = executable or sys.executable
    channel = app_channel.app_channel()
    name = server_name(channel)
    data_root = str(Path(config.APP_DATA_DIR))
    if frozen:
        command, args, cwd = executable, ["--mcp-bridge"], None
        env = {"CELLXPLORER_CHANNEL": channel, "CELLXPLORER_DATA": data_root}
    else:
        backend_dir = str(Path(config.__file__).resolve().parents[1])
        command, args, cwd = executable, ["-m", "app.mcp_bridge"], backend_dir
        env = {"CELLXPLORER_DATA": data_root, "PYTHONPATH": backend_dir}
    server: dict = {"command": command, "args": args, "env": env}
    if cwd:
        server["cwd"] = cwd
    env_flags = " ".join(f"--env {_quote(f'{k}={v}')}" for k, v in env.items())
    codex_line = (
        f"codex mcp add {name} {env_flags} -- "
        + " ".join(_quote(part) for part in [command, *args])
    )
    return {
        "server_name": name,
        "installed": bool(frozen),
        "command": command,
        "args": args,
        "env": env,
        "cwd": cwd,
        "codex_command": codex_line,
        "mcp_servers_json": json.dumps({"mcpServers": {name: server}}, indent=2),
    }
