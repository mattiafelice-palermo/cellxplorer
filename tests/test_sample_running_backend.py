"""Spec 132.1: the running-backend sampler summarises code locations only."""
from __future__ import annotations

import contextlib
import io
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import sample_running_backend as sampler  # noqa: E402


class SampleRunningBackendTests(unittest.TestCase):
    def test_summary_groups_busy_samples_and_skips_idle_waits(self):
        report = {
            "duration_s": 1.0, "samples": 20, "errors": {},
            "stacks": {"100": {
                "_bootstrap@threading.py:1;inspect_file@import_inspection.py:610;"
                "copy_source_to_staging@cache.py:2962": 12,
                "_bootstrap@threading.py:1;inspect_file@import_inspection.py:610;Path.stat@__init__.py:654": 5,
                "_bootstrap@threading.py:1;Condition.wait@threading.py:369": 40,
                "_main@spawn.py:1;PipeConnection._recv_bytes@connection.py:332": 40,
            }},
        }
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            sampler.summarize(report)
        text = output.getvalue()
        self.assertIn("17 busy thread-samples", text)
        self.assertIn("copy_source_to_staging@cache.py:2962", text)
        self.assertNotIn("Condition.wait", text)
        self.assertNotIn("_recv_bytes", text)

    def test_idle_frames_match_qualified_names(self):
        self.assertTrue(sampler._is_idle("Condition.wait"))
        self.assertTrue(sampler._is_idle("PipeConnection._recv_bytes"))
        self.assertFalse(sampler._is_idle("copy_source_to_staging"))

    def test_sampling_needs_a_process_and_an_output_folder(self):
        with self.assertRaises(SystemExit):
            sampler.main([])


if __name__ == "__main__":
    unittest.main()
