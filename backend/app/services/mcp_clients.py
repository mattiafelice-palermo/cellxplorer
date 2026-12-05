"""Named AI clients and their keys (Spec 126.14).

Every AI client the scientist connects has its own key. Only the SHA-256 of a key is stored (in
``AppSetting``); the key itself is shown once, inside the copied setup commands, and then lives in
the AI client's own configuration (``CELLXPLORER_CLIENT_KEY``). The backend names a session's
client from the key, never from what the client says about itself. Revoking a client removes its
key at once and ends its sessions. A short-lived internal test key lets the app's "Test" button run
the bridge for a client without knowing its real key.

Library state is the stored client list; "last call" and "active sessions" are in memory.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import threading
import time
from datetime import datetime, timezone
from typing import Callable

from sqlalchemy.orm import Session

from ..models import AppSetting
from . import mcp_sessions

CLIENTS_KEY = "mcp.clients"
KEY_PREFIX = "cxk_"
MAX_CLIENTS = 10
NAME_LIMIT = 60
DEFAULT_NAME = "Default"
TEST_KEY_SECONDS = 120.0
MAX_TEST_KEYS = 20

_lock = threading.RLock()
_last_call: dict[str, float] = {}
# hash -> (client_id, expiry); internal keys for the app's own connection test.
_test_keys: dict[str, tuple[str, float]] = {}
_clock: Callable[[], float] = time.time


class ClientError(ValueError):
    """A client name or id the scientist can fix."""


def set_clock_for_tests(clock: Callable[[], float] | None) -> None:
    global _clock
    _clock = clock or time.time


def reset_for_tests() -> None:
    with _lock:
        _last_call.clear()
        _test_keys.clear()
    set_clock_for_tests(None)


def hash_key(key: str) -> str:
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


def _new_key() -> str:
    return KEY_PREFIX + secrets.token_urlsafe(32)


def _iso(seconds: float) -> str:
    return datetime.fromtimestamp(seconds, timezone.utc).isoformat()


def _load(db: Session) -> list[dict]:
    row = db.get(AppSetting, CLIENTS_KEY)
    if row is None or not row.value:
        return []
    try:
        data = json.loads(row.value)
    except ValueError:
        return []
    out = []
    for item in data if isinstance(data, list) else []:
        if (
            isinstance(item, dict)
            and isinstance(item.get("id"), str)
            and isinstance(item.get("name"), str)
            and isinstance(item.get("key_hash"), str)
        ):
            out.append(item)
    return out


def _save(db: Session, clients: list[dict]) -> None:
    value = json.dumps(clients, separators=(",", ":"))
    row = db.get(AppSetting, CLIENTS_KEY)
    if row:
        row.value = value
    else:
        db.add(AppSetting(key=CLIENTS_KEY, value=value))
        db.flush()  # ``db.get`` does not see a pending row; a second save would insert it again


def _clean_name(name: str | None) -> str:
    clean = " ".join(str(name or "").split())
    if not clean:
        raise ClientError("Give the client a name.")
    if len(clean) > NAME_LIMIT:
        raise ClientError(f"Client names are at most {NAME_LIMIT} characters.")
    return clean


def _public(client: dict) -> dict:
    return {"id": client["id"], "name": client["name"], "created_at": client.get("created_at")}


def list_clients(db: Session) -> list[dict]:
    """Stored clients without their key hashes."""
    return [_public(client) for client in _load(db)]


def count(db: Session) -> int:
    return len(_load(db))


def get_client(db: Session, client_id: str) -> dict | None:
    client = next((c for c in _load(db) if c["id"] == client_id), None)
    return _public(client) if client else None


def create_client(db: Session, name: str | None) -> tuple[dict, str]:
    """A new client and its key. The caller shows the key once; it cannot be read again."""
    clean = _clean_name(name)
    clients = _load(db)
    if len(clients) >= MAX_CLIENTS:
        raise ClientError(f"At most {MAX_CLIENTS} clients can be connected. Revoke one first.")
    if any(c["name"].casefold() == clean.casefold() for c in clients):
        raise ClientError(f"A client named '{clean}' already exists.")
    key = _new_key()
    client = {
        "id": "c_" + secrets.token_hex(6),
        "name": clean,
        "key_hash": hash_key(key),
        "created_at": _iso(_clock()),
    }
    clients.append(client)
    _save(db, clients)
    return _public(client), key


def rotate_key(db: Session, client_id: str) -> tuple[dict, str]:
    """A new key for a client; the old one stops working at once."""
    clients = _load(db)
    client = next((c for c in clients if c["id"] == client_id), None)
    if client is None:
        raise KeyError(client_id)
    key = _new_key()
    client["key_hash"] = hash_key(key)
    _save(db, clients)
    return _public(client), key


def remove_client(db: Session, client_id: str) -> dict | None:
    """Drop a client and its key; returns the removed client."""
    clients = _load(db)
    client = next((c for c in clients if c["id"] == client_id), None)
    if client is None:
        return None
    _save(db, [c for c in clients if c["id"] != client_id])
    with _lock:
        _last_call.pop(client_id, None)
        for digest in [d for d, (cid, _exp) in _test_keys.items() if cid == client_id]:
            del _test_keys[digest]
    return _public(client)


def clear_all(db: Session) -> list[str]:
    """Remove every client (the connection was turned off); returns their ids."""
    ids = [c["id"] for c in _load(db)]
    row = db.get(AppSetting, CLIENTS_KEY)
    if row is not None:
        db.delete(row)
    with _lock:
        _last_call.clear()
        _test_keys.clear()
    return ids


def verify_key(db: Session, presented: str | None) -> dict | None:
    """The client a key belongs to, or ``None``. A test key counts for the client it was issued for."""
    if not presented or not presented.startswith(KEY_PREFIX) or len(presented) > 200:
        return None
    digest = hash_key(presented)
    now = _clock()
    with _lock:
        for stale in [d for d, (_cid, expiry) in _test_keys.items() if expiry < now]:
            del _test_keys[stale]
        test = _test_keys.get(digest)
    clients = _load(db)
    if test is not None:
        found = next((c for c in clients if c["id"] == test[0]), None)
        return _public(found) if found else None
    for client in clients:
        if hmac.compare_digest(digest, client["key_hash"]):
            return _public(client)
    return None


def issue_test_key(db: Session, client_id: str) -> str:
    """A key that works for two minutes for ``client_id`` and is never stored."""
    if get_client(db, client_id) is None:
        raise KeyError(client_id)
    key = _new_key()
    with _lock:
        while len(_test_keys) >= MAX_TEST_KEYS:
            del _test_keys[min(_test_keys, key=lambda d: _test_keys[d][1])]
        _test_keys[hash_key(key)] = (client_id, _clock() + TEST_KEY_SECONDS)
    return key


def revoke_test_keys(client_id: str) -> None:
    with _lock:
        for digest in [d for d, (cid, _exp) in _test_keys.items() if cid == client_id]:
            del _test_keys[digest]


def note_call(client_id: str) -> None:
    with _lock:
        _last_call[client_id] = _clock()


def runtime_rows(db: Session) -> list[dict]:
    """Clients for the Settings page: last call and live sessions."""
    live = mcp_sessions.snapshot()
    rows = []
    for client in list_clients(db):
        with _lock:
            last = _last_call.get(client["id"])
        sessions = [s for s in live if s.get("client_id") == client["id"]]
        rows.append(
            {
                **client,
                "last_call_at": _iso(last) if last else None,
                "active_sessions": len(sessions),
            }
        )
    return rows

