"""The outer part of every ``cellxplorer://`` link another program makes (Spec 139).

A link comes from a web page, so it is untrusted. It is decoded here within fixed limits; what the
document means is checked by the service it is for.
"""
from __future__ import annotations

import base64
import binascii
import re
import unicodedata
import zlib
from urllib.parse import parse_qs, urlsplit

MAX_LINK_CHARS = 32_768
MAX_JSON_BYTES = 1024 * 1024
SCHEMES = frozenset({"cellxplorer", "cellxplorer-beta", "cellxplorer-alpha"})
DAMAGED_LINK = "This link is damaged or incomplete. Open it again from the program that made it."

_BASE64URL = re.compile(r"[A-Za-z0-9_-]+={0,2}\Z")


class DeepLinkError(ValueError):
    """A link that cannot be used; the message is shown to the user."""


def read_payload(link: str, kind: str, *, wrong: str, newer: str) -> bytes:
    """The document inside ``cellxplorer://<kind>?v=1&z=…`` (or ``d=…``), decoded within the limits."""
    if not isinstance(link, str) or not link or len(link) > MAX_LINK_CHARS:
        raise DeepLinkError(DAMAGED_LINK)
    try:
        parts = urlsplit(link)
        query = parse_qs(parts.query, keep_blank_values=True, max_num_fields=16)
    except ValueError:
        raise DeepLinkError(DAMAGED_LINK) from None
    if parts.scheme.lower() not in SCHEMES or parts.netloc.lower() != kind or parts.path not in ("", "/"):
        raise DeepLinkError(wrong)
    if any(len(query.get(key, ())) > 1 for key in ("v", "z", "d")) or "v" not in query:
        raise DeepLinkError(DAMAGED_LINK)
    if query["v"][0] != "1":
        raise DeepLinkError(newer)
    if ("z" in query) == ("d" in query):
        raise DeepLinkError(DAMAGED_LINK)
    text = query["z" if "z" in query else "d"][0]
    if not _BASE64URL.match(text):
        raise DeepLinkError(DAMAGED_LINK)
    text = text.rstrip("=")
    try:
        data = base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
    except (binascii.Error, ValueError):
        raise DeepLinkError(DAMAGED_LINK) from None
    if "d" in query:
        return data
    stream = zlib.decompressobj(-15)
    try:
        # The limit holds while decompressing, so a small link cannot fill the memory.
        plain = stream.decompress(data, MAX_JSON_BYTES + 1)
    except zlib.error:
        raise DeepLinkError(DAMAGED_LINK) from None
    if len(plain) > MAX_JSON_BYTES or not stream.eof or stream.unused_data:
        raise DeepLinkError(DAMAGED_LINK)
    return plain


def clean_text(text: str) -> str:
    """Without control, text-direction and other invisible format characters."""
    kept = "".join(" " if c in "\t\r\n" else c for c in text
                   if c in "\t\r\n" or unicodedata.category(c) not in ("Cc", "Cf", "Cs", "Zl", "Zp"))
    return " ".join(kept.split())
