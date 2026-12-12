"""Routine Time/Capacity matrix. An explicit HTML report requests the full originals."""
import base64
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from scripts import verify_time_capacity_reference as reference
from scripts.verify_time_capacity_reference import CELL41_MANIFEST, Case, load_plot_exports, read_json, render_sample
from scripts.run_backend_tests import reference_jobs
from tests.reference_assets import LIMIT

ROOT = Path(__file__).resolve().parents[1]
BIOLOGIC = Path(os.environ.get("CELLXPLORER_PRIVATE_CORPUS", ROOT / ".local-regression/parser-corpus"))
MACCOR = ROOT / "data/maccor-audit"


class ReportFigureTests(unittest.TestCase):
    def test_prepared_measurements_respect_pairing_order_and_consumer_mutation(self):
        load = Mock(side_effect=lambda refs, **kw: [{"labels": list(refs)}])
        read = reference._prepared_sources(load)
        read(["a", "b"], charge_first=True)[0]["labels"].clear()
        self.assertEqual(read(["a", "b"], charge_first=True)[0]["labels"], ["a", "b"])
        self.assertEqual(load.call_count, 1)
        read(["a", "b"], charge_first=False)
        read(["b", "a"], charge_first=False)
        self.assertEqual(load.call_count, 3)

    def test_failed_preparation_is_retried_and_a_new_case_starts_empty(self):
        load = Mock(side_effect=[ValueError("incomplete"), ["ready"], ["later"]])
        first = reference._prepared_sources(load)
        with self.assertRaisesRegex(ValueError, "incomplete"):
            first(["source"])
        self.assertEqual(first(["source"]), ["ready"])
        self.assertEqual(reference._prepared_sources(load)(["source"]), ["later"])
        self.assertEqual(load.call_count, 3)

    def test_row_transforms_detect_edits_and_return_independent_values(self):
        import numpy as np
        import pandas as pd

        frame = pd.DataFrame(dict(cycle=[1, 1], charge_capacity_mah=[0., 1.],
                                  discharge_capacity_mah=[0., 0.], source_cycle=[1, 2]))
        phases = ["charge", "charge"]
        compute = Mock(side_effect=lambda data, _: data.charge_capacity_mah.to_numpy(copy=True))
        read = reference._last_transform(compute, reference._capacity_inputs, np.copy)
        read(frame, phases)[1] = -1
        read(frame.copy(), phases)[1] = -2
        self.assertEqual(read(frame, phases).tolist(), [0., 1.])
        self.assertEqual(compute.call_count, 1)
        frame.loc[1, "charge_capacity_mah"] = 2.
        self.assertEqual(read(frame, phases).tolist(), [0., 2.])
        phases[0] = "rest"
        read(frame, phases)
        frame["maccor_standby_phase"] = ["charge", None]
        read(frame, phases)
        read(frame.iloc[::-1], phases)
        read(frame.iloc[::-1].astype({"cycle": "float64"}), phases)
        self.assertEqual(compute.call_count, 6)

        source = SimpleNamespace(hash="a", filename="first")
        project = Mock(side_effect=lambda data, files: [files[0].filename, *data.source_cycle])
        provenance = reference._last_transform(project, reference._source_inputs, list.copy)
        provenance(frame, [source]).clear()
        self.assertEqual(provenance(frame, [source]), ["first", 1, 2])
        source.filename = "second"
        self.assertEqual(provenance(frame, [source]), ["second", 1, 2])
        frame.loc[1, "source_cycle"] = 3
        self.assertEqual(provenance(frame, [source]), ["second", 1, 3])
        frame["display_only_cycle"] = [True, False]
        provenance(frame, [source])
        self.assertEqual(project.call_count, 4)

    def test_prepared_voltage_context_tracks_header_edits_and_finite_channels(self):
        import pandas as pd

        frame = pd.DataFrame(dict(source_hash=["a", "b"], voltage_v=[3.5, None]))
        source = SimpleNamespace(hash="a", header_meta={"role": "cell"})
        compute = Mock(return_value=({"role": "cell"}, {}))
        read = reference._last_transform(compute, reference._voltage_inputs, reference.deepcopy)
        read(frame, [source])[0].clear()
        self.assertEqual(read(frame.copy(), [source])[0], {"role": "cell"})
        self.assertEqual(compute.call_count, 1)
        source.header_meta["role"] = "reference"
        read(frame, [source])
        frame.loc[1, "voltage_v"] = 2.
        read(frame, [source])
        read(frame, [source], parser_versions={"a": "changed"})
        self.assertEqual(compute.call_count, 4)

    def test_phase_and_programmed_inputs_are_not_reused_after_edits(self):
        import pandas as pd

        frame = pd.DataFrame(dict(status=["rest"], current_ma=[0.]))
        phase = Mock(return_value=["rest"])
        read = reference._last_transform(phase, reference._phase_inputs, list.copy)
        read(frame).clear()
        self.assertEqual(read(frame), ["rest"])
        frame.loc[0, "current_ma"] = 1.
        read(frame)
        frame.loc[0, "status"] = "charge"
        read(frame)
        self.assertEqual(phase.call_count, 3)

        fallback = Mock(return_value={"runs": [1]})
        prepare = reference._last_transform(fallback, reference._programmed_inputs, reference.deepcopy)
        segments = [{"cycle_start": 1}]
        prepare(["a"], frame, segments, [])["runs"].clear()
        self.assertEqual(prepare(["a"], frame, segments, [])["runs"], [1])
        segments[0]["cycle_start"] = 2
        prepare(["a"], frame, segments, [])
        frame.attrs["cross_source_gcpl_cycle_ids"] = [3]
        prepare(["a"], frame, segments, [])
        prepare(["a"], frame, segments, ["b"])
        self.assertEqual(fallback.call_count, 4)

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
        cls.routine = not os.environ.get("CELLXPLORER_REFERENCE_REPORT")
        report = Path(os.environ.get("CELLXPLORER_REFERENCE_REPORT") or Path(work.name) / "reference.json")
        command = [sys.executable, str(ROOT / "scripts/verify_time_capacity_reference.py"), "--output", str(report),
                   "--family", "Neware"]
        if cls.routine:
            jobs = reference_jobs(ROOT, int(os.environ.get("CELLXPLORER_BACKEND_TEST_JOBS", "16")))
            command += ["--routine", "--jobs", str(jobs)]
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
            detail = next((line for line in run.stderr.splitlines() if line.startswith("RuntimeError: Reference ")), "")
            raise AssertionError(f"Reference verifier exited {run.returncode}. {detail}")
        text = report.read_text(encoding="utf-8")
        if not cls.routine:
            text = text.split('<script type="application/json" id="evidence">', 1)[1].split("</script>", 1)[0]
        cls.evidence = json.loads(text)

    def verify_collection(self, family):
        sources = [c for c in self.evidence["cases"] if c["family"] == family]
        self.assertTrue(sources, family)
        for ordinal, case in enumerate(sources, 1):
            with self.subTest(family=family, ordinal=ordinal):
                self.assertTrue(case["hashes"])
                if case["status"] == "Verified":
                    if self.routine:
                        self.assertEqual(len(case["sources"]), len(case["hashes"]))
                        if len(case["sources"]) == 1:
                            source, = case["sources"]
                            self.assertEqual(source["cycles"], min(LIMIT, source["original_cycles"]))
                            if source["original_cycles"] < LIMIT:
                                self.assertEqual(source["rows"], source["original_rows"])
                    self.assertEqual(12, len({(v["pairing"], v["axis"], v["mode"]) for v in case["views"]}))
                    for view in case["views"]:
                        if self.routine:
                            self.assertLessEqual(len(view["window"]), LIMIT)
                            self.assertTrue(set(view["selected"]).issubset(view["window"]))
                        if not view["measured_halves"]:
                            self.assertEqual(view["plotted"], {"charge": 0, "discharge": 0})
                            self.assertEqual(view["checked"], 0)
                            self.assertFalse(any(view["figures"]["cycle"].values()))
                        self.assertEqual({c["quantity"] for c in view["checks"]}, set(view["drivers"]))
                        self.assertIn("cycle", view["drivers"])
                        self.assertGreaterEqual(len(view["drivers"]), 3)
                else:
                    self.assertIn(case["status"], ("Metadata only", "Stop snapshots only", "Expected exclusion"))

    def test_neware_references(self):
        self.verify_collection("Neware")
        expected = json.loads((ROOT / "tests/fixtures/golden_analysis/manifest.json").read_text())["sources"]
        self.assertEqual({r["key"] for r in expected}, {c["name"] for c in self.evidence["cases"] if c["family"] == "Neware"})
        if self.routine:
            for role in expected:
                case, = [c for c in self.evidence["cases"] if c["family"] == "Neware" and c["name"] == role["key"]]
                self.assertEqual(case["hashes"], [role["sha256"]])
                source, = case["sources"]
                self.assertEqual((source["original_rows"], source["original_cycles"]), (role["row_count"], role["cycle_count"]))
                self.assertEqual(source["cycles"], LIMIT)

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
            if self.routine and known_chain:
                self.assertEqual(view["window"], list(range(22, 52)))
            if view["mode"] != "overlap_mirror":
                continue
            pairs = {p["cycle"]: p for p in view["pairs"]}
            self.assertLess(pairs[22]["finish"], 0)
            self.assertGreater(pairs[51]["finish"], 0)
            if known_chain:
                for cycle, bounds in frozen["mirrored_endpoints"][view["pairing"]][view["axis"]].items():
                    for field, expected in zip(("start", "finish"), bounds, strict=True):
                        self.assertAlmostEqual(pairs[int(cycle)][field], expected, delta=0.00002)
