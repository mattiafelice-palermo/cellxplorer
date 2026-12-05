"""Add CellXplorer to Claude Desktop or Codex without touching their other settings (Spec 126.14).

Two small, careful editors. Each one *plans* the new file text first (``plan``), shows the
scientist exactly what will change (``preview``), and writes only on ``apply``, which the app calls
after the scientist confirms. Rules for both:

* The target is the one ``mcpServers`` entry (Claude Desktop, ``claude_desktop_config.json``) or the
  one ``[mcp_servers.<name>]`` table with its ``.env`` sub-table (Codex, ``config.toml``).
* Anything else in the file stays as it is. The TOML edit changes only those two tables' text and
  is checked by parsing the old and the new file and comparing everything else. The JSON edit
  re-serialises the file with the same indentation and key order, so its formatting (not its
  content) can change; the ``.bak`` copy keeps the original bytes.
* A file that cannot be parsed, or whose relevant part has an unexpected type, is refused untouched.
* A backup is written next to the file before the change. ``<file>.bak`` is the user's file as it
  was before CellXplorer first touched it and is never overwritten. Later applies write
  ``<file>.bak-<time>`` (the last three are kept) with CellXplorer's own entry, key included,
  taken out, so no backup carries a key CellXplorer wrote.
* A symlinked configuration is written through to its target; the link stays a link.

File locations come from ``claude_desktop_path`` and ``codex_path``. Tests set
``CELLXPLORER_CLAUDE_DESKTOP_CONFIG`` and ``CELLXPLORER_CODEX_CONFIG`` to temporary files; nothing
here reads or writes a real client's configuration unless the scientist confirms in the app.
Detection only checks that things exist.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import time
import tomllib
from pathlib import Path

CLAUDE_ENV = "CELLXPLORER_CLAUDE_DESKTOP_CONFIG"
CODEX_ENV = "CELLXPLORER_CODEX_CONFIG"
TARGETS = ("claude_desktop", "codex")
LABELS = {"claude_desktop": "Claude Desktop", "codex": "Codex"}
MAX_CONFIG_BYTES = 2_000_000


class ConfigRefused(Exception):
    """The file cannot be changed safely; the message says why in plain words."""


def claude_desktop_path() -> Path:
    override = os.environ.get(CLAUDE_ENV)
    if override:
        return Path(override)
    base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
    return Path(base) / "Claude" / "claude_desktop_config.json"


def codex_path() -> Path:
    override = os.environ.get(CODEX_ENV)
    if override:
        return Path(override)
    return Path.home() / ".codex" / "config.toml"


def path_for(target: str) -> Path:
    if target == "claude_desktop":
        return claude_desktop_path()
    if target == "codex":
        return codex_path()
    raise ConfigRefused("Unknown client.")


def detect() -> dict[str, bool]:
    """Whether each client appears to be installed. Existence checks only; nothing is read."""
    found = {}
    for target in TARGETS:
        path = path_for(target)
        present = path.exists() or path.parent.is_dir()
        if target == "codex" and not present and os.environ.get(CODEX_ENV) is None:
            present = shutil.which("codex") is not None
        found[target] = bool(present)
    return found


def mask(key: str) -> str:
    return f"{key[:8]}…{key[-4:]}" if len(key) > 16 else "…"


# ------------------------------------------------------------------- reading


def _read(path: Path) -> tuple[bytes | None, str]:
    """``(original bytes or None, text)``; a missing file is an empty one."""
    if not path.exists():
        return None, ""
    try:
        if path.stat().st_size > MAX_CONFIG_BYTES:
            raise ConfigRefused("The configuration file is unexpectedly large, so it was left alone.")
        raw = path.read_bytes()
    except OSError:
        raise ConfigRefused("The configuration file could not be read.") from None
    try:
        return raw, raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise ConfigRefused("The configuration file is not UTF-8 text, so it was left alone.") from None


# --------------------------------------------------------------- Claude Desktop


def _indent_of(text: str):
    for line in text.splitlines():
        stripped = line.lstrip(" \t")
        if stripped and stripped != line:
            prefix = line[: len(line) - len(stripped)]
            return "\t" if prefix.startswith("\t") else len(prefix)
    return 2


def _plan_claude(path: Path, name: str, server: dict) -> dict:
    raw, text = _read(path)
    if text.strip():
        try:
            data = json.loads(text)
        except ValueError:
            raise ConfigRefused(
                "The Claude Desktop configuration is not valid JSON, so CellXplorer was not added. Fix or remove it, then try again."
            ) from None
        if not isinstance(data, dict):
            raise ConfigRefused("The Claude Desktop configuration is not a JSON object, so it was left alone.")
    else:
        data = {}
    servers = data.get("mcpServers")
    if servers is None:
        servers = {}
    elif not isinstance(servers, dict):
        raise ConfigRefused("The 'mcpServers' setting in the Claude Desktop configuration is not an object, so it was left alone.")
    replaced = name in servers
    others = [key for key in servers if key != name]
    updated = {**data, "mcpServers": {**servers, name: server}}
    new_text = json.dumps(updated, indent=_indent_of(text), ensure_ascii=False)
    if text.endswith("\n") or raw is None:
        new_text += "\n"
    bom = raw is not None and raw.startswith(b"\xef\xbb\xbf")
    without_text = None
    if replaced:
        stripped = {**data, "mcpServers": {k: v for k, v in servers.items() if k != name}}
        without_text = json.dumps(stripped, indent=_indent_of(text), ensure_ascii=False)
        if text.endswith("\n"):
            without_text += "\n"
    return {
        "raw": raw,
        "without_text": without_text,
        "new_text": new_text,
        "bom": bom,
        "replaced": replaced,
        "others": others,
        "entry": json.dumps({"mcpServers": {name: server}}, indent=2, ensure_ascii=False),
    }


# ------------------------------------------------------------------------ Codex

_BARE = re.compile(r"^[A-Za-z0-9_-]+$")


def _toml_string(value: str) -> str:
    if "'" not in value and not any(ord(c) < 32 or ord(c) == 127 for c in value):
        return f"'{value}'"
    out = []
    for char in value:
        if char == "\\":
            out.append("\\\\")
        elif char == '"':
            out.append('\\"')
        elif char == "\n":
            out.append("\\n")
        elif char == "\t":
            out.append("\\t")
        elif char == "\r":
            out.append("\\r")
        elif ord(char) < 32 or ord(char) == 127:
            out.append(f"\\u{ord(char):04x}")
        else:
            out.append(char)
    return '"' + "".join(out) + '"'


def _toml_key(key: str) -> str:
    return key if _BARE.match(key) else _toml_string(key)


def _codex_block(name: str, server: dict, newline: str) -> str:
    table = _toml_key(name)
    lines = [f"[mcp_servers.{table}]", f"command = {_toml_string(server['command'])}"]
    lines.append("args = [" + ", ".join(_toml_string(a) for a in server.get("args", [])) + "]")
    if server.get("cwd"):
        lines.append(f"cwd = {_toml_string(server['cwd'])}")
    env = server.get("env") or {}
    if env:
        lines += ["", f"[mcp_servers.{table}.env]"]
        lines += [f"{_toml_key(k)} = {_toml_string(str(v))}" for k, v in env.items()]
    return newline.join(lines) + newline


def _header_re(name: str) -> "re.Pattern[str]":
    quoted = re.escape(name)
    return re.compile(
        rf"""^[ \t]*\[[ \t]*mcp_servers[ \t]*\.[ \t]*(?:"{quoted}"|'{quoted}'|{quoted})[ \t]*(?:\.[ \t]*env[ \t]*)?\][ \t]*(?:\#.*)?$"""
    )


_ANY_HEADER = re.compile(r"^[ \t]*\[")


def _plan_codex(path: Path, name: str, server: dict) -> dict:
    raw, text = _read(path)
    try:
        before = tomllib.loads(text)
    except tomllib.TOMLDecodeError:
        raise ConfigRefused(
            "The Codex configuration is not valid TOML, so CellXplorer was not added. Fix or remove it, then try again."
        ) from None
    servers = before.get("mcp_servers")
    if servers is not None and not isinstance(servers, dict):
        raise ConfigRefused("The 'mcp_servers' setting in the Codex configuration is not a table, so it was left alone.")
    newline = "\r\n" if "\r\n" in text else "\n"
    lines = text.splitlines(keepends=True)
    header = _header_re(name)
    spans: list[tuple[int, int]] = []  # [start, end) line ranges of this server's table and .env table
    index = 0
    while index < len(lines):
        if header.match(lines[index].rstrip("\r\n")):
            end = index + 1
            while end < len(lines) and not _ANY_HEADER.match(lines[end]):
                end += 1
            # Comment lines just before the next table belong to that table: keep them.
            run = end
            while run > index + 1 and (not lines[run - 1].strip() or lines[run - 1].lstrip().startswith("#")):
                run -= 1
            first_comment = next((i for i in range(run, end) if lines[i].lstrip().startswith("#")), None)
            if first_comment is not None:
                end = first_comment
            spans.append((index, end))
            index = end
        else:
            index += 1
    replaced = isinstance(servers, dict) and name in servers
    if replaced and not spans:
        raise ConfigRefused(
            f"The Codex configuration defines '{name}' in a form this editor does not change (for example inline). "
            "Edit it by hand or remove it first."
        )
    block = _codex_block(name, server, newline)
    if spans:
        first = spans[0][0]
        kept = [line for i, line in enumerate(lines) if not any(a <= i < b for a, b in spans)]
        # The new block goes where the first old one was, with a blank line kept between tables.
        position = first - sum(b - a for a, b in spans if b <= first)
        new_text = "".join(kept[:position]) + block + ("" if position >= len(kept) else newline) + "".join(kept[position:])
    else:
        body = text
        if body and not body.endswith(("\n", "\r")):
            body += newline
        new_text = body + (newline if body.strip() else "") + block
    try:
        after = tomllib.loads(new_text)
    except tomllib.TOMLDecodeError:
        raise ConfigRefused("The edited Codex configuration did not parse, so nothing was changed.") from None
    expected = {k: v for k, v in before.items() if k != "mcp_servers"}
    expected_servers = {k: v for k, v in (servers or {}).items() if k != name}
    after_servers = after.get("mcp_servers") or {}
    mine = after_servers.get(name)
    wanted = {"command": server["command"], "args": list(server.get("args", []))}
    if server.get("cwd"):
        wanted["cwd"] = server["cwd"]
    if server.get("env"):
        wanted["env"] = {k: str(v) for k, v in server["env"].items()}
    # Parts of this server's table that this editor does not write (extra sub-tables) may remain.
    if (
        not isinstance(mine, dict)
        or any(mine.get(k) != v for k, v in wanted.items())
        or {k: v for k, v in after.items() if k != "mcp_servers"} != expected
        or {k: v for k, v in after_servers.items() if k != name} != expected_servers
    ):
        raise ConfigRefused("The edit would change more than CellXplorer's entry, so nothing was changed.")
    without_text = None
    if spans:
        without_text = "".join(line for i, line in enumerate(lines) if not any(a <= i < b for a, b in spans))
    return {
        "raw": raw,
        "without_text": without_text,
        "new_text": new_text,
        "bom": raw is not None and raw.startswith(b"\xef\xbb\xbf"),
        "replaced": replaced,
        "others": [k for k in (servers or {}) if k != name],
        "entry": block.rstrip("\r\n"),
    }


# ------------------------------------------------------------------ public API


def _server_spec(bridge: dict) -> dict:
    spec = {"command": bridge["command"], "args": list(bridge["args"]), "env": dict(bridge["env"])}
    if bridge.get("cwd"):
        spec["cwd"] = bridge["cwd"]
    return spec


def plan(target: str, bridge: dict) -> dict:
    path = path_for(target)
    name = bridge["server_name"]
    server = _server_spec(bridge)
    planner = _plan_claude if target == "claude_desktop" else _plan_codex
    return {"path": path, **planner(path, name, server)}


def preview(target: str, bridge: dict, masked_bridge: dict) -> dict:
    """What will change, with the key shown masked. Nothing is written."""
    real = plan(target, bridge)
    shown = plan(target, masked_bridge) if masked_bridge is not bridge else real
    return {
        "target": target,
        "client": LABELS[target],
        "path": str(real["path"]),
        "file_exists": real["raw"] is not None,
        "action": "replace" if real["replaced"] else "add",
        "other_entries": real["others"],
        "entry": shown["entry"],
        "backup": _backup_label(real["path"]) if real["raw"] is not None else None,
    }


KEEP_BACKUPS = 3


def _backup_label(path: Path) -> str:
    original = path.with_name(path.name + ".bak")
    return str(original) if not original.exists() else str(path) + ".bak-<time>"


def _backup(path: Path, target: Path, planned: dict) -> str:
    """Back the file up before it changes; returns the backup's path (see the module notes)."""
    original = path.with_name(path.name + ".bak")
    if not original.exists():
        shutil.copyfile(target, original)
        return str(original)
    data = planned["raw"]
    if planned["without_text"] is not None:
        data = planned["without_text"].encode("utf-8")
        if planned["bom"]:
            data = b"\xef\xbb\xbf" + data
    stamp = time.strftime("%Y%m%d-%H%M%S")
    backup = path.with_name(f"{path.name}.bak-{stamp}")
    counter = 1
    while backup.exists():
        counter += 1
        backup = path.with_name(f"{path.name}.bak-{stamp}-{counter}")
    backup.write_bytes(data)
    older = sorted(path.parent.glob(glob_escape(path.name) + ".bak-*"), key=lambda p: (p.stat().st_mtime, p.name))
    for stale in older[:-KEEP_BACKUPS]:
        stale.unlink(missing_ok=True)
    return str(backup)


def glob_escape(name: str) -> str:
    return "".join(f"[{c}]" if c in "*?[" else c for c in name)


def apply(target: str, bridge: dict) -> dict:
    """Write the change after the scientist confirmed it; see the module notes for the backups."""
    planned = plan(target, bridge)
    path: Path = planned["path"]
    data = planned["new_text"].encode("utf-8")
    if planned["bom"]:
        data = b"\xef\xbb\xbf" + data
    backup = None
    try:
        # A symlinked file is written through to its target so the link stays a link.
        real = Path(os.path.realpath(path))
        real.parent.mkdir(parents=True, exist_ok=True)
        if planned["raw"] is not None:
            backup = _backup(path, real, planned)
        temp = real.with_name(real.name + ".cellxplorer.tmp")
        try:
            temp.write_bytes(data)
            os.replace(temp, real)
        finally:
            temp.unlink(missing_ok=True)
    except OSError:
        raise ConfigRefused("The configuration file could not be written. Nothing was changed.") from None
    return {
        "target": target,
        "client": LABELS[target],
        "path": str(path),
        "backup": backup,
        "replaced": planned["replaced"],
    }
