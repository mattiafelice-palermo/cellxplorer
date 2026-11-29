"""Whole-file Time/Capacity matrix. Private collections run wherever their originals are installed."""
import base64
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from scripts.verify_time_capacity_reference import CELL41_MANIFEST, Case, load_plot_exports, read_json, render_sample

ROOT = Path(__file__).resolve().parents[1]
BIOLOGIC = Path(os.environ.get("CELLXPLORER_PRIVATE_CORPUS", ROOT / ".local-regression/parser-corpus"))
MACCOR = ROOT / "data/maccor-audit"


class ReportFigureTests(unittest.TestCase):
    def test_export_gallery_retains_original_bytes_and_checks_source_and_version(self):
        png = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+/l9sAAAAASUVORK5CYII=")
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            (root / "figure.png").write_bytes(png)
            manifest = root / "manifest.json"
            item = dict(file="figure.png", sources=["abc"], sha256=hashlib.sha256(png).hexdigest(), title="Reset", caption="One charge")
            manifest.write_text(json.dumps(dict(version="1", groups=[dict(title="Example", note="", figures=[item])])), encoding="utf8")
            case = Case("Neware", "sample", [], ["abc"])
            gallery = load_plot_exports(manifest, "1", [case])
            self.assertEqual(base64.b64decode(gallery[0]["figures"][0]["src"].split(",")[1]), png)
            with self.assertRaisesRegex(ValueError, "expected 2"):
                load_plot_exports(manifest, "2", [case])
            with self.assertRaisesRegex(ValueError, "Unmatched"):
                load_plot_exports(manifest, "1", [])

    def test_voltage_envelope_preserves_an_excursion_and_never_bridges_a_missing_measurement(self):
        from backend.app.services.analysis_engine import _downsample_indices

        x = list(range(201))
        voltage = [3.0] * len(x)
        voltage[53], voltage[100], x[152] = 4.2, None, None
        trace = {"cycle": [1] * len(x), "phase": ["charge"] * len(x), "display_x": x,
                 "voltage_v": voltage, "shade_values": {"cycle": [1] * len(x)}, "display_break_before": [175]}
        runs = render_sample(trace, _downsample_indices)
        self.assertEqual([(r["x"][0], r["x"][-1]) for r in runs], [(0, 99), (101, 151), (153, 174), (175, 200)])
        self.assertIn(4.2, runs[0]["y"])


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
        if not chain and CELL41_MANIFEST.is_file():
            from scripts.verify_time_capacity_reference import retained_cell41_chain
            chain = [str(p) for p in retained_cell41_chain()]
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
                    for view in case["views"]:
                        if not view["measured_halves"]:
                            self.assertEqual(view["plotted"], {"charge": 0, "discharge": 0})
                            self.assertEqual(view["checked"], 0)
                            self.assertFalse(any(view["figures"]["cycle"].values()))
                        self.assertEqual({c["quantity"] for c in view["checks"]}, set(view["drivers"]))
                        self.assertIn("cycle", view["drivers"])
                        self.assertGreaterEqual(len(view["drivers"]), 3)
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

    @unittest.skipUnless(os.environ.get("CELLXPLORER_REFERENCE_CHAIN") or CELL41_MANIFEST.is_file(),
                         "No continued-cell reference configured")
    def test_continued_cell_endpoints(self):
        self.verify_collection("Continued cell")
        chain, = [c for c in self.evidence["cases"] if c["family"] == "Continued cell"]
        frozen = read_json(CELL41_MANIFEST) if CELL41_MANIFEST.is_file() else {}
        known_chain = chain["hashes"] == [s["sha256"] for s in frozen.get("sources", [])]
        for view in chain["views"]:
            if view["mode"] != "overlap_mirror":
                continue
            pairs = {p["cycle"]: p for p in view["pairs"]}
            self.assertLess(pairs[22]["finish"], 0)
            self.assertGreater(pairs[51]["finish"], 0)
            if known_chain:
                for cycle, bounds in frozen["mirrored_endpoints"][view["pairing"]][view["axis"]].items():
                    for field, expected in zip(("start", "finish"), bounds, strict=True):
                        self.assertAlmostEqual(pairs[int(cycle)][field], expected, delta=0.00002)
