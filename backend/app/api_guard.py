"""Who may call the local API (Spec 126.14).

Two checks that sit in front of every request:

* **Host check.** The backend only answers requests addressed to ``127.0.0.1``, ``localhost``,
  ``[::1]`` or ``tauri.localhost`` (any port). A web page that resolves its own name to this
  computer (DNS rebinding) sends its own name as ``Host`` and gets ``421``, including for GET
  requests that carry no ``Origin``. Extra names for tests or special setups can be listed in
  ``CELLXPLORER_ALLOWED_HOSTS`` (comma separated).
* **Window token.** The desktop shell makes a random token per launch, passes it to the backend as
  ``CELLXPLORER_API_TOKEN`` and gives it to its own window. When it is set, every ``/api`` request
  must carry it in ``X-CellXplorer-Token`` (``403`` otherwise), except ``/api/health`` and the
  *connector* routes, which the stdio bridge calls with an AI client's own key and which check it
  themselves. Without the variable (``python run.py``, the preview setups) nothing is required, as
  before, and one warning says so.

The list of connector routes below is the single definition of "an AI client may call this". A test
compares it with the routes that depend on ``require_connector``.
"""

from __future__ import annotations

import hmac
import logging
import os
import re

from fastapi import Request
from fastapi.responses import JSONResponse

logger = logging.getLogger(__name__)

TOKEN_ENV = "CELLXPLORER_API_TOKEN"
TOKEN_HEADER = "X-CellXplorer-Token"
HOSTS_ENV = "CELLXPLORER_ALLOWED_HOSTS"
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "[::1]", "tauri.localhost"})
UNPROTECTED_PATHS = frozenset({"/api/health"})

# Paths an AI client reaches through the bridge, each authenticated by a client key.
CONNECTOR_PATTERNS = tuple(
    re.compile(pattern)
    for pattern in (
        r"^/api/mcp/tools$",
        r"^/api/mcp/tools/call$",
        r"^/api/mcp/calls/[^/]+/events$",
        r"^/api/mcp/calls/[^/]+/cancel$",
        # The scientist answering inside the AI client's own prompt (the one approval route a client key may use).
        r"^/api/mcp/approvals/[^/]+/client-decision$",
        r"^/api/mcp/resources/templates$",
        r"^/api/mcp/resources/list$",
        r"^/api/mcp/resources/read$",
        r"^/api/mcp/prompts$",
        r"^/api/mcp/prompts/get$",
        r"^/api/mcp/sessions/[^/]+/end$",
    )
)

_warned = False


def window_token() -> str | None:
    return os.environ.get(TOKEN_ENV) or None


def is_connector_path(path: str) -> bool:
    return any(pattern.match(path) for pattern in CONNECTOR_PATTERNS)


def requires_window_token(path: str) -> bool:
    return path.startswith("/api/") and path not in UNPROTECTED_PATHS and not is_connector_path(path)


def host_name(host_header: str | None) -> str:
    """The host part of a ``Host`` header, lower case, without its port."""
    host = (host_header or "").strip().lower()
    if host.startswith("["):
        end = host.find("]")
        return host[: end + 1] if end > 0 else host
    return host.split(":", 1)[0]


def allowed_hosts() -> frozenset[str]:
    extra = {h.strip().lower() for h in os.environ.get(HOSTS_ENV, "").split(",") if h.strip()}
    return LOOPBACK_HOSTS | extra


def warn_if_unprotected() -> None:
    """One log line at startup when no per-launch token is set."""
    global _warned
    if window_token() is None and not _warned:
        _warned = True
        logger.warning(
            "%s is not set: the local API accepts requests from any program on this computer. "
            "The desktop app always sets it; this is only expected for development runs.",
            TOKEN_ENV,
        )


def reset_warning_for_tests() -> None:
    global _warned
    _warned = False


async def host_guard(request: Request, call_next):
    if host_name(request.headers.get("host")) not in allowed_hosts():
        return JSONResponse({"detail": "This address is not served by CellXplorer."}, status_code=421)
    return await call_next(request)


async def token_guard(request: Request, call_next):
    token = window_token()
    if (
        token is not None
        and request.method != "OPTIONS"
        and requires_window_token(request.url.path)
    ):
        presented = request.headers.get(TOKEN_HEADER, "")
        if not hmac.compare_digest(presented.encode("utf-8"), token.encode("utf-8")):
            return JSONResponse({"detail": "This request did not come from the CellXplorer window."}, status_code=403)
    return await call_next(request)
