"""AI-client connection state and connector file (Specs 126.1, 126.14).

The connection is off by default. Turning it on creates the client "Default" and its key
(``mcp_clients``: only the SHA-256 of a key is stored) and writes the backend's port and process ID
to ``<data root>/mcp/connector.json`` so the stdio bridge finds the running backend. The file holds
no secret: each AI client carries its own key (``CELLXPLORER_CLIENT_KEY``). Turning the connection
off deletes the file and every client key. See ``docs/agent-knowledge/architecture.md`` (AI
connector boundary).
"""

from __future__ import annotations

import json
import re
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
from . import app_channel, database_identity, mcp_access, mcp_approvals, mcp_clients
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
# The single token of 126.1-126.13; replaced by per-client keys (Spec 126.14) and only deleted now.
LEGACY_TOKEN_HASH_KEY = "mcp.token_sha256"
# "Approve in the AI client too" (Spec 126.13): CellXplorer may also ask the client to show an
# approval (MCP elicitation). Off unless the scientist turned it on; the client may answer only
# "Allow once" or "Deny" (Review 2 R2-F1).
APPROVE_IN_CLIENT_KEY = "mcp.approve_in_client"

CONNECTOR_FILE_VERSION = 2
CLIENT_KEY_ENV = "CELLXPLORER_CLIENT_KEY"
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
        # The app's sessions do not autoflush, and ``db.get`` does not see a pending row: without
        # this a second ``_set`` of the same key in one request inserted it twice (qualification
        # run, 2026-12-05: the legacy saving switch carried over, then the create policy set).
        db.flush()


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
    """Off unless the scientist turned it on (Review 2 R2-F1): a client may then answer only "once" or "deny"."""
    return _get(db, APPROVE_IN_CLIENT_KEY) == "1"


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


def _write_connector_file(db: Session) -> None:
    """Port and owner only: the file holds no secret (Spec 126.14)."""
    path = connector_file_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "version": CONNECTOR_FILE_VERSION,
        "port": backend_port(),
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


def _drop_legacy_token(db: Session) -> None:
    legacy = db.get(AppSetting, LEGACY_TOKEN_HASH_KEY)
    if legacy is not None:
        db.delete(legacy)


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
        "access": mcp_access.settings_payload(db),
        "clients": mcp_clients.runtime_rows(db) if enabled else [],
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
    access: dict | None = None,
) -> dict:
    """Apply settings. The result carries ``issued_key`` (client and key, once) when a client was created."""
    was_enabled = is_enabled(db)
    issued: dict | None = None
    events: list[tuple[str, str]] = []
    changes = {category: value for category, value in (policies or {}).items() if value is not None}
    for category, value in changes.items():
        if category not in POLICY_KEYS or value not in POLICY_VALUES[category]:
            raise ValueError(f"Unknown policy {category}={value}.")
    before = get_policies(db)

    if enabled is not None and enabled != was_enabled:
        if enabled:
            _set(db, ENABLED_KEY, "1")
            _drop_legacy_token(db)
            _write_connector_file(db)
            if mcp_clients.count(db) == 0:
                client, key = mcp_clients.create_client(db, mcp_clients.DEFAULT_NAME)
                issued = {"client": client, "key": key}
                events.append(("mcp_client_created", f"AI client '{client['name']}' was created."))
            events.append(("mcp_connection_enabled", "AI connection turned on."))
            # Raw data files an earlier turn-off could not delete (one still open) go now (Spec 126.16).
            from . import mcp_raw_data

            mcp_raw_data.retry_pending_purge()
        else:
            _set(db, ENABLED_KEY, "0")
            remove_connector_file()
            # The raw data files the assistant was given go with the connection (Spec 126.16).
            from . import mcp_raw_data

            mcp_raw_data.purge_all()
            # Keys, grants and waiting approvals belong to the connection that is gone.
            mcp_clients.clear_all(db)
            mcp_approvals.end_all_sessions()
            events.append(("mcp_connection_disabled", "AI connection turned off; all client keys were removed."))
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
    if access:
        events.extend(
            mcp_access.update_settings(
                db,
                scope_mode=access.get("scope_mode"),
                folder_ids=access.get("folder_ids"),
                hide_names=access.get("hide_names"),
                share=access.get("share"),
            )
        )
    for action, message in events:
        record_activity(db, category="settings", action=action, message=message)
    db.commit()
    state = connector_state(db)
    if issued is not None:
        state["issued_key"] = issued
    return state


def rotate_on_startup(db: Session) -> bool:
    """Publish this process's port when the connection is on (client keys persist across launches).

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
    _drop_legacy_token(db)
    _write_connector_file(db)
    db.commit()
    return True


def verify_key(db: Session, presented: str | None) -> dict | None:
    """The client a presented key belongs to while the connection is on, else ``None``."""
    if not presented or not is_enabled(db):
        return None
    return mcp_clients.verify_key(db, presented)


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


_SAFE_ARGUMENT = re.compile(r"^[A-Za-z0-9_@%+=:,./\-]+$")


def _quote(argument: str) -> str:
    """One argument for the copied command, which is meant for PowerShell (Windows).

    Anything but plain path/word characters is single-quoted with ``'`` doubled, so ``& ; ( ) $``,
    spaces and quotes are never interpreted by the shell.
    """
    if _SAFE_ARGUMENT.match(argument):
        return argument
    return "'" + argument.replace("'", "''") + "'"


def bridge_command(
    frozen: bool | None = None, executable: str | None = None, client_key: str | None = None
) -> dict:
    """The command an AI client runs to start the stdio bridge.

    Installed (frozen): the running sidecar executable with ``--mcp-bridge``
    (Spec 126.4). It pins the channel and this backend's exact data root, which
    the desktop shell passes to the sidecar, so the bridge reaches this library.
    Development: ``python -m app.mcp_bridge`` with ``backend/`` on the path.

    ``client_key`` is the client's key, known only when it was just created; the command then carries
    it as ``CELLXPLORER_CLIENT_KEY``. Without a key the commands are the same without that variable
    and are not shown to the scientist.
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
    if client_key:
        env[CLIENT_KEY_ENV] = client_key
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
        "has_key": bool(client_key),
        "installed": bool(frozen),
        "command": command,
        "args": args,
        "env": env,
        "cwd": cwd,
        "codex_command": codex_line,
        "mcp_servers_json": json.dumps({"mcpServers": {name: server}}, indent=2),
    }
