"""Guard the startup invariant from spec 031.

Importing `app.main` must not pull the science stack (pandas, numpy, pyarrow,
NewareNDA). Those cost ~1.9 s and block uvicorn from binding the port the desktop
shell polls; they are deferred to first actual use via `LazyModule`. A future
eager import in any router — the easy mistake — would silently reintroduce the
slow cold start, so this pins it.

Run in a subprocess: the rest of the suite imports pandas, so an in-process check
would always see it already loaded.
"""
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

_PROBE = """
import sys
sys.path.insert(0, r"{backend}")
from app import main  # noqa: F401
import json, os
heavy = [m for m in ("pandas", "numpy", "pyarrow", "NewareNDA") if m in sys.modules]
names = ("OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "OMP_NUM_THREADS", "OMP_THREAD_LIMIT")
print(json.dumps({{"heavy": heavy, "env": {{name: os.environ.get(name) for name in names}}}}))
"""
# Spec 138 D1: the probe starts without inherited thread variables (the test
# runner sets them) except an explicit MKL value that must survive.
_THREAD_VARIABLES = ("OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "OMP_NUM_THREADS", "OMP_THREAD_LIMIT")


class StartupImportIsLightTests(unittest.TestCase):
    def test_importing_app_main_does_not_load_the_science_stack(self):
        env = {key: value for key, value in os.environ.items() if key not in _THREAD_VARIABLES}
        env["CELLXPLORER_DATA"] = str(ROOT / ".test-startup-import")
        env["MKL_NUM_THREADS"] = "3"
        result = subprocess.run(
            [sys.executable, "-c", _PROBE.format(backend=ROOT / "backend")],
            capture_output=True,
            text=True,
            env=env,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        probe = json.loads(result.stdout.strip().splitlines()[-1])
        leaked = probe["heavy"]
        self.assertEqual(
            leaked,
            [],
            f"importing app.main eagerly loaded {leaked}; a router or service imported one "
            "of them at module load. Wrap it in services.lazy_module.LazyModule (spec 031).",
        )
        # Spec 138 D1: single-threaded BLAS by default, an explicit value kept,
        # and never OMP_NUM_THREADS (Arrow sizes its CPU pool from it).
        self.assertEqual(
            probe["env"],
            {"OPENBLAS_NUM_THREADS": "1", "MKL_NUM_THREADS": "3", "OMP_NUM_THREADS": None, "OMP_THREAD_LIMIT": None},
        )


if __name__ == "__main__":
    unittest.main()
