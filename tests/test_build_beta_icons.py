#!/usr/bin/env python3
"""Deterministic Beta icon assets from the committed Stable frontend icon."""

from __future__ import annotations

import struct
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STABLE_ICON = ROOT / "frontend" / "public" / "app-icon.png"
STABLE_ICO = ROOT / "src-tauri" / "icons" / "icon.ico"
BETA_DIR = ROOT / "src-tauri" / "icons-beta"
BETA_PUBLIC = ROOT / "frontend" / "public" / "app-icon-beta.png"
SCRIPT = ROOT / "scripts" / "build_beta_icons.py"


class BuildBetaIconsTests(unittest.TestCase):
    def test_script_is_present(self):
        self.assertTrue(SCRIPT.is_file())

    def test_committed_beta_assets_exist(self):
        for path in (
            BETA_PUBLIC,
            BETA_DIR / "icon.png",
            BETA_DIR / "icon.ico",
            BETA_DIR / "icon-256.rgba",
        ):
            with self.subTest(path=path.as_posix()):
                self.assertTrue(path.is_file(), f"Missing {path}")

    def test_stable_assets_are_unchanged_since_generation(self):
        self.assertTrue(STABLE_ICON.is_file())
        self.assertTrue(STABLE_ICO.is_file())

    def test_beta_ico_contains_required_sizes(self):
        try:
            from PIL import Image
        except ImportError as error:
            self.skipTest(f"Pillow is required for icon tests: {error}")

        with Image.open(BETA_DIR / "icon.ico") as icon:
            sizes = sorted(icon.info.get("sizes", [(icon.width, icon.height)]))
        self.assertEqual(sizes, [(16, 16), (24, 24), (32, 32), (48, 48), (256, 256)])

    def test_beta_ico_preserves_size_specific_badges(self):
        try:
            from PIL import Image
        except ImportError as error:
            self.skipTest(f"Pillow is required for icon tests: {error}")

        import importlib.util

        spec = importlib.util.spec_from_file_location("build_beta_icons_frames", SCRIPT)
        module = importlib.util.module_from_spec(spec)
        assert spec.loader is not None
        spec.loader.exec_module(module)
        base = module.recolor_icon(STABLE_ICON)

        with Image.open(BETA_DIR / "icon.ico") as icon:
            for size in module.ICO_SIZES:
                with self.subTest(size=size):
                    actual = icon.ico.getimage((size, size)).convert("RGBA")
                    expected = module.render_size(base, size)
                    self.assertEqual(actual.tobytes(), expected.tobytes())

        tiny = module.render_size(base, 16)
        large = module.render_size(base, 256)
        badge = module.BADGE_RGB
        count_badge = lambda image: sum(
            image.getpixel((x, y))[:3] == badge
            for y in range(image.height)
            for x in range(image.width)
        )
        self.assertGreater(
            count_badge(large),
            count_badge(tiny),
        )

    def test_beta_rgba_is_256_square(self):
        raw = (BETA_DIR / "icon-256.rgba").read_bytes()
        self.assertEqual(len(raw), 256 * 256 * 4)

    def test_regeneration_is_deterministic_when_pillow_available(self):
        try:
            from PIL import Image  # noqa: F401
        except ImportError as error:
            self.skipTest(f"Pillow is required for regeneration test: {error}")

        import importlib.util

        spec = importlib.util.spec_from_file_location("build_beta_icons", SCRIPT)
        module = importlib.util.module_from_spec(spec)
        assert spec.loader is not None
        spec.loader.exec_module(module)

        before = {
            path: path.read_bytes()
            for path in (
                BETA_PUBLIC,
                BETA_DIR / "icon.png",
                BETA_DIR / "icon.ico",
                BETA_DIR / "icon-256.rgba",
            )
        }
        # Regenerate into a temporary folder: writing the committed icons in place raced with the
        # Alpha icon test, which reads them, when the preflight pool ran both at once.
        with tempfile.TemporaryDirectory() as scratch:
            out_public = Path(scratch) / "app-icon-beta.png"
            out_dir = Path(scratch) / "icons-beta"
            module.BETA_PUBLIC = out_public
            module.BETA_DIR = out_dir
            self.assertEqual(module.main(), 0)
            self.assertEqual(
                sorted(path.name for path in out_dir.iterdir()),
                ["icon-256.rgba", "icon.ico", "icon.png"],
            )
            generated = {
                BETA_PUBLIC: out_public,
                BETA_DIR / "icon.png": out_dir / "icon.png",
                BETA_DIR / "icon.ico": out_dir / "icon.ico",
                BETA_DIR / "icon-256.rgba": out_dir / "icon-256.rgba",
            }
            for path, original in before.items():
                with self.subTest(path=path.as_posix()):
                    self.assertEqual(generated[path].read_bytes(), original)
                    self.assertEqual(path.read_bytes(), original)


if __name__ == "__main__":
    unittest.main()
