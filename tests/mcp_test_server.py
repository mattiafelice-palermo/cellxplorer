"""Real MCP integration server on a host that uses serial plotting."""
import os
from pathlib import Path
import subprocess
import sys
from unittest.mock import patch

BACKEND = Path(__file__).resolve().parents[1] / "backend"


def serial_plot_host():
    # Connector tests exercise the real lifespan, but never render a parallel
    # plot. Exercise the normal two-CPU warmup decision in these tests only.
    from app.services import time_capacity_workers as workers

    resources = workers.HostResources(
        logical_cpus=2, total_memory_bytes=8 * 1024**3, available_memory_bytes=4 * 1024**3,
    )
    return patch.object(workers, "host_resources", return_value=resources)


def launch(port: int, env: dict[str, str]) -> subprocess.Popen:
    return subprocess.Popen(
        [sys.executable, str(Path(__file__).resolve()), str(port)],
        env=env, cwd=BACKEND, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )


if __name__ == "__main__":
    if not os.environ.get("CELLXPLORER_DATA"):
        raise SystemExit("Set a disposable test data directory first.")
    sys.path.insert(0, str(BACKEND))
    import uvicorn
    from app.main import app

    with serial_plot_host():
        uvicorn.run(app, host="127.0.0.1", port=int(sys.argv[1]), log_level="warning", ws="none")
