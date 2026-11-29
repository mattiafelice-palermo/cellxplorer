"""Whole-file Time/Capacity matrix. Private collections run wherever their originals are installed."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
BIOLOGIC = Path(os.environ.get("CELLXPLORER_PRIVATE_CORPUS", ROOT / ".local-regression/parser-corpus"))
MACCOR = ROOT / "data/maccor-audit"


class TimeCapacityReferenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        work = tempfile.TemporaryDirectory(prefix="cx-report-")
        cls.addClassCleanup(work.cleanup)
        report = Path(os.environ.get("CELLXPLORER_REFERENCE_REPORT", Path(work.name) / "reference.html"))
        command = [sys.executable, str(ROOT / "scripts/verify_time_capacity_reference.py"), "--output", str(report),
                   "--family", "Neware"]
        if BIOLOGIC.is_dir():
            command += ["--family", "BioLogic"]
        if MACCOR.is_dir():
            command += ["--family", "Maccor"]
        chain = json.loads(os.environ.get("CELLXPLORER_REFERENCE_CHAIN", "[]"))
        if chain:
            command += ["--chain", *chain]
        run = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, encoding="utf-8",
                             env={**os.environ, "PYTHONUTF8": "1"})
        if run.returncode:
            raise AssertionError(run.stdout[-3500:] + run.stderr[-4500:])
        text = report.read_text(encoding="utf-8")
        cls.evidence = json.loads(text.split('<script type="application/json" id="evidence">', 1)[1].split("</script>", 1)[0])

    def verify_collection(self, family):
        sources = [c for c in self.evidence["cases"] if c["family"] == family]
        self.assertTrue(sources, family)
        for case in sources:
            with self.subTest(source=case["name"]):
                self.assertTrue(case["hashes"])
                if case["status"] == "Verified":
                    self.assertEqual(12, len({(v["pairing"], v["axis"], v["mode"]) for v in case["views"]}))
                    self.assertTrue(all(len(v["checks"]) == 3 for v in case["views"]))
                else:
                    self.assertIn(case["status"], ("Metadata only", "Stop snapshots only", "Expected exclusion"))

    def test_full_neware_references(self):
        self.verify_collection("Neware")
        expected = json.loads((ROOT / "tests/fixtures/golden_analysis/manifest.json").read_text())["sources"]
        self.assertEqual({r["key"] for r in expected}, {c["name"] for c in self.evidence["cases"] if c["family"] == "Neware"})

    @unittest.skipUnless(BIOLOGIC.is_dir(), "Private BioLogic references unavailable on this checkout")
    def test_all_retained_mpr_recordings(self):
        self.verify_collection("BioLogic")

    @unittest.skipUnless(MACCOR.is_dir(), "Private Maccor references unavailable on this checkout")
    def test_all_retained_maccor_recordings(self):
        self.verify_collection("Maccor")

    @unittest.skipUnless(os.environ.get("CELLXPLORER_REFERENCE_CHAIN"), "No continued-cell reference configured")
    def test_continued_cell_endpoints(self):
        self.verify_collection("Continued cell")
        chain, = [c for c in self.evidence["cases"] if c["family"] == "Continued cell"]
        for view in chain["views"]:
            if view["mode"] == "overlap_mirror" and view["pairing"] == "programmed":
                pairs = {p["cycle"]: p for p in view["pairs"]}
                self.assertLess(pairs[22]["finish"], 0)
                self.assertGreater(pairs[51]["finish"], 0)
