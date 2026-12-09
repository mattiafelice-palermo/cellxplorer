"""Spec 131.1 Part 3: one registry of science-equivalent reader changes, for any adapter."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("CELLXPLORER_DATA", str(ROOT / ".test-cellxplorer"))
sys.path.insert(0, str(ROOT / "backend"))

from app.models import SourceFile
from app.services import analysis_engine, cache, cloud_files, network_paths, parsing, reader_identity
from app.services.filesystem_cleanup import TemporaryDirectory


def _with_revision(identity: str, revision: str) -> str:
    parts = identity.split(":")
    parts[1] = revision
    return ":".join(parts)


def _names_current_revision(change: reader_identity.ScienceEquivalentChange) -> bool:
    """The format's own declared identity: an extension may belong to several
    formats (.xlsx) or to none (Maccor's numbered channel files)."""
    prefix, revision = parsing._identity_for_format(change.format_id).split(":")[:2]
    assert prefix == parsing.identity_prefix_for_format(change.format_id)
    return reader_identity._revision_component_matches(revision, change.newer)


class RegistryTests(unittest.TestCase):
    def test_every_declared_change_names_its_format_s_current_revision(self):
        """A stale entry (its newer revision no longer current) is noticed here."""
        self.assertTrue(reader_identity.SCIENCE_EQUIVALENT_CHANGES)
        for change in reader_identity.SCIENCE_EQUIVALENT_CHANGES:
            with self.subTest(change=change):
                self.assertTrue(_names_current_revision(change))
                self.assertNotEqual(change.newer, change.older)

    def test_the_guard_uses_each_format_s_own_revision(self):
        """Maccor Excel shares .xlsx with Neware Excel; Maccor binary has no plain extension."""
        for format_id, other in (
            (parsing.FORMAT_MACCOR_EXCEL, parsing.FORMAT_NEWARE_EXCEL),
            (parsing.FORMAT_MACCOR_BINARY, parsing.FORMAT_MACCOR_TEXT),
        ):
            with self.subTest(format_id=format_id):
                own = parsing._FORMAT_DESCRIPTORS[format_id].adapter_revision
                foreign = parsing._FORMAT_DESCRIPTORS[other].adapter_revision
                change = reader_identity.ScienceEquivalentChange(format_id, own, "0", "nothing")
                self.assertTrue(_names_current_revision(change))
                if foreign != own:
                    stale = reader_identity.ScienceEquivalentChange(format_id, foreign, "0", "nothing")
                    self.assertFalse(_names_current_revision(stale))

    def test_composite_biologic_identities_keep_their_other_components(self):
        current = parsing.current_parser_identity_for_extension("mpr")
        previous = current.replace("gcpl23", "gcpl22", 1)
        for suffix in ("", ":cp3", ":p1", ":cp3:p1"):
            with self.subTest(suffix=suffix):
                self.assertEqual(
                    reader_identity.science_equivalent_predecessor_identity(current + suffix),
                    previous + suffix,
                )

    def test_a_longer_revision_number_is_not_the_declared_one(self):
        self.assertIsNone(reader_identity.science_equivalent_predecessor_identity("bm:gcpl231cpocv3:r1"))
        self.assertIsNone(reader_identity.science_equivalent_predecessor_identity("nb:gcpl23cpocv3:r1"))

    def test_declaring_needs_a_known_format(self):
        with patch.object(reader_identity, "SCIENCE_EQUIVALENT_CHANGES", []):
            with self.assertRaises(KeyError):
                reader_identity.declare_science_equivalent_change("no_such_format", "b", "a", "nothing")
            change = reader_identity.declare_science_equivalent_change(
                parsing.FORMAT_MACCOR_TEXT, "9", "8", "a display column",
            )
            reader_identity.declare_science_equivalent_change(parsing.FORMAT_MACCOR_TEXT, "9", "8", "a display column")
            self.assertEqual(reader_identity.SCIENCE_EQUIVALENT_CHANGES, [change])
            self.assertEqual(reader_identity.science_equivalent_predecessor_identity("mt:9:r1"), "mt:8:r1")


class NewareFallbackTests(unittest.TestCase):
    """A synthetic Neware binary pair gets exactly the BioLogic fallback once declared."""

    OLDER_REVISION = "v2000.01.01"

    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        cache_dir = patch.object(cache, "CACHE_DIR", self.root / "cache")
        cache_dir.start()
        self.addCleanup(cache_dir.stop)
        local_file = patch.object(cloud_files, "stat_cloud_only", return_value=False)
        local_file.start()
        self.addCleanup(local_file.stop)
        self.current = parsing.current_parser_identity_for_extension("ndax")
        self.revision = self.current.split(":")[1]
        self.previous = _with_revision(self.current, self.OLDER_REVISION)
        path = self.root / "cell.ndax"
        path.write_bytes(b"synthetic neware source")
        stat = path.stat()
        self.source = SourceFile(
            hash=hashlib.sha256(path.read_bytes()).hexdigest(), path=str(path), filename=path.name,
            size=stat.st_size, ext="ndax", parser_version=self.previous, parse_status="parsed",
            location_status="online", observed_size=stat.st_size, observed_mtime_ns=stat.st_mtime_ns,
        )
        self.touch_cache(self.previous)

    def touch_cache(self, identity: str) -> None:
        target = cache.raw_path(self.source.hash, identity)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"cache")

    def declared(self):
        change = reader_identity.ScienceEquivalentChange(
            parsing.FORMAT_NEWARE_BINARY, self.revision, self.OLDER_REVISION, "a synthetic display column",
        )
        return patch.object(
            reader_identity, "SCIENCE_EQUIVALENT_CHANGES",
            [*reader_identity.SCIENCE_EQUIVALENT_CHANGES, change],
        )

    def readings(self) -> dict[str, str]:
        files = [self.source]
        return {
            "render": reader_identity.usable_parser_identity(self.source),
            "analysis": analysis_engine.resolve_source_parser_versions(files, None, 1, True)[self.source.hash],
            "cell_preview": analysis_engine.current_source_refs(files)[0].parser_version,
            "inspection": reader_identity.inspection_parser_identity(self.source),
            "steps": reader_identity.family_parser_versions(
                "steps", files, {self.source.hash: self.current})[self.source.hash],
        }

    def preview(self) -> tuple[str, str | None]:
        reading = reader_identity.preview_reading(self.source, self.current)
        return reading.action, reading.identity

    def test_a_declared_neware_pair_keeps_the_registered_reading_where_it_cannot_be_read(self):
        with self.declared():
            self.assertEqual(reader_identity.science_equivalent_predecessor_identity(self.current), self.previous)
            for status in ("offline", "changed", "changing"):
                with self.subTest(status=status):
                    self.source.location_status = status
                    self.assertEqual(set(self.readings().values()), {self.previous})
                    self.assertEqual(self.preview(), ("cache", self.previous))
            self.source.location_status = "online"
            with network_paths.treat_as_network(self.root), patch.object(
                reader_identity.source_location, "stat_or_none",
                side_effect=AssertionError("source stat on a request path"),
            ):
                self.assertEqual(set(self.readings().values()), {self.previous})
                self.assertEqual(self.preview(), ("cache", self.previous))

    def test_a_declared_neware_pair_is_read_again_when_local_and_readable(self):
        with self.declared():
            readings = self.readings()
            self.assertEqual(
                {name: readings[name] for name in ("render", "analysis", "cell_preview")},
                dict.fromkeys(("render", "analysis", "cell_preview"), self.current),
            )
            # Timing and the non-reparsing families still read the registered cache.
            self.assertEqual((readings["inspection"], readings["steps"]), (self.previous, self.previous))
            self.assertEqual(self.preview(), ("reparse", None))
            # Once the current cache exists, every path reads it.
            self.touch_cache(self.current)
            self.source.location_status = "offline"
            self.assertEqual(set(self.readings().values()), {self.current})
            self.assertEqual(self.preview(), ("cache", self.current))

    def test_a_network_source_is_decided_by_its_stored_status_without_a_stat(self):
        """Owner item 8: the preview and the reparse decision never stat a share."""
        Path(self.source.path).unlink()  # a stat would now say "missing"
        with network_paths.treat_as_network(self.root):
            for status, refusal, preview in (
                ("online", None, ("not_prepared", None)),
                ("offline", reader_identity.UNREADABLE, ("file_missing", None)),
            ):
                with self.subTest(status=status):
                    self.source.location_status = status
                    self.assertEqual(reader_identity.request_reparse_refusal(self.source), refusal)
                    self.assertEqual(self.preview(), preview)

    def test_an_undeclared_neware_pair_never_falls_back(self):
        self.assertIsNone(reader_identity.science_equivalent_predecessor_identity(self.current))
        for status in ("offline", "online"):
            with self.subTest(status=status):
                self.source.location_status = status
                self.assertEqual(set(self.readings().values()), {self.current})
                self.assertNotEqual(self.preview(), ("cache", self.previous))


if __name__ == "__main__":
    unittest.main()
