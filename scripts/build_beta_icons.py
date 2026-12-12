#!/usr/bin/env python3
"""Derive unmistakable, size-specific Beta icons from the Stable source art."""

from __future__ import annotations

import io
import math
import struct
import sys
from pathlib import Path

from PIL import Image

if __name__ == "__main__" and not __package__:
    from channel_badge import render_badge
else:
    from scripts.channel_badge import render_badge

ROOT = Path(__file__).resolve().parents[1]
STABLE_ICON = ROOT / "frontend" / "public" / "app-icon.png"
BETA_PUBLIC = ROOT / "frontend" / "public" / "app-icon-beta.png"
BETA_DIR = ROOT / "src-tauri" / "icons-beta"

BETA_RGB = (0x7D, 0xB7, 0xE8)
BADGE_RGB = (0x26, 0x54, 0x87)
ICO_SIZES = (16, 24, 32, 48, 256)
STABLE_BRAND_ANCHORS = (
    (0x12, 0xB8, 0x86),
    (0x20, 0xC9, 0x97),
    (0x0C, 0xA6, 0x78),
    (0x63, 0xE6, 0xB7),
    (0x96, 0xF2, 0xD7),
)


def _distance(a: tuple[int, int, int], b: tuple[int, int, int]) -> float:
    return math.sqrt(sum((x - y) ** 2 for x, y in zip(a, b)))


def _is_brand_teal(r: int, g: int, b: int, a: int) -> bool:
    if a < 16 or g <= r or g <= b:
        return False
    return min(_distance((r, g, b), anchor) for anchor in STABLE_BRAND_ANCHORS) <= 72


def recolor_icon(source: Path) -> Image.Image:
    image = Image.open(source).convert("RGBA")
    pixels = image.load()
    for y in range(image.height):
        for x in range(image.width):
            r, g, b, a = pixels[x, y]
            if not _is_brand_teal(r, g, b, a):
                continue
            anchor = min(STABLE_BRAND_ANCHORS, key=lambda color: _distance((r, g, b), color))
            anchor_luma = sum(anchor) / 3
            scale = max(0.55, min(1.35, ((r + g + b) / 3) / anchor_luma))
            pixels[x, y] = tuple(
                max(0, min(255, int(value * scale))) for value in BETA_RGB
            ) + (a,)
    return image


def render_size(base: Image.Image, size: int) -> Image.Image:
    return render_badge(base, size, "BETA", BADGE_RGB)


def write_rgba(image: Image.Image, destination: Path) -> None:
    destination.write_bytes(image.convert("RGBA").tobytes())


def _png_bytes(image: Image.Image) -> bytes:
    payload = io.BytesIO()
    image.save(payload, format="PNG", optimize=False, compress_level=9)
    return payload.getvalue()


def write_ico(base: Image.Image, destination: Path) -> None:
    """Write PNG-backed ICO frames without allowing automatic downscaling.

    Pillow's ordinary ICO saver derives requested sizes from one primary image.
    Building the ICONDIR ourselves preserves the separately rendered `B` and
    `BETA` artwork for every Windows icon size.
    """

    frames = [(size, _png_bytes(render_size(base, size))) for size in ICO_SIZES]
    header_size = 6 + 16 * len(frames)
    offset = header_size
    entries: list[bytes] = []
    payloads: list[bytes] = []

    for size, payload in frames:
        dimension = 0 if size == 256 else size
        entries.append(
            struct.pack(
                "<BBBBHHII",
                dimension,
                dimension,
                0,
                0,
                1,
                32,
                len(payload),
                offset,
            )
        )
        payloads.append(payload)
        offset += len(payload)

    destination.write_bytes(
        struct.pack("<HHH", 0, 1, len(frames)) + b"".join(entries) + b"".join(payloads)
    )


def main() -> int:
    if not STABLE_ICON.is_file():
        print(f"Missing stable icon source: {STABLE_ICON}", file=sys.stderr)
        return 1

    base = recolor_icon(STABLE_ICON)
    beta_256 = render_size(base, 256)
    BETA_DIR.mkdir(parents=True, exist_ok=True)
    beta_256.save(BETA_PUBLIC, format="PNG", optimize=False, compress_level=9)
    beta_256.save(BETA_DIR / "icon.png", format="PNG", optimize=False, compress_level=9)
    write_rgba(beta_256, BETA_DIR / "icon-256.rgba")
    write_ico(base, BETA_DIR / "icon.ico")

    print("Wrote Beta icons with BETA/B size-specific badges")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
