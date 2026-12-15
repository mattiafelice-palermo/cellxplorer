"""Spec 138.3 B6: setup size and silent extraction time for each NSIS compressor.

Packs the built desktop executable and the staged backend folder, the same
payload the product installer carries, into minimal per-user NSIS installers
that only copy files. Each one is run silently into a disposable folder under
the repository's ``tmp/``, timed, and removed. Nothing is registered, no
shortcut or uninstaller is written, and the product installer is never run, so
no installed CellXplorer is touched.

    python scripts/benchmark_installer_compression.py [--repeats 3]
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from check_installer_scope import nsis_compiler  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
MODES = {"solid-lzma": "/SOLID lzma", "lzma": "lzma", "zlib": "zlib"}


def folder_size(folder: Path) -> tuple[int, int]:
    files = [path for path in folder.rglob("*") if path.is_file()]
    return sum(path.stat().st_size for path in files), len(files)


def build(work: Path, mode: str, executable: Path, backend: Path) -> Path:
    setup = work / f"setup-{mode}.exe"
    script = work / f"setup-{mode}.nsi"
    script.write_text(f'''Unicode true
RequestExecutionLevel user
SilentInstall silent
SetCompressor {MODES[mode]}
OutFile "{setup}"
InstallDir "{work / 'unused'}"
Section
  SetOutPath "$INSTDIR"
  File "{executable}"
  SetOutPath "$INSTDIR\\binaries\\backend"
  File /r "{backend}\\*.*"
SectionEnd
''', encoding="utf-8")
    result = subprocess.run([str(nsis_compiler()), "/INPUTCHARSET", "UTF8", "/V2", str(script)],
                            capture_output=True, text=True, timeout=1800)
    if result.returncode:
        raise RuntimeError(result.stdout + result.stderr)
    return setup


def extract(setup: Path, target: Path) -> float:
    started = time.perf_counter()
    result = subprocess.run([str(setup), "/S", f"/D={target}"], timeout=1800)
    elapsed = time.perf_counter() - started
    if result.returncode:
        raise RuntimeError(f"{setup.name} exited with {result.returncode}")
    return elapsed


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--executable", type=Path, default=ROOT / "src-tauri/target/release/cellxplorer.exe")
    parser.add_argument("--backend", type=Path, default=ROOT / "src-tauri/binaries/backend")
    args = parser.parse_args()
    for required in (args.executable, args.backend / "cellxplorer-backend.exe"):
        if not required.is_file():
            raise SystemExit(f"Build the app first; missing {required}")
    scratch = ROOT / "tmp"
    scratch.mkdir(exist_ok=True)
    payload_bytes, payload_files = folder_size(args.backend)
    payload_bytes += args.executable.stat().st_size
    rows = []
    with tempfile.TemporaryDirectory(prefix="compression-", dir=scratch) as directory:
        work = Path(directory)
        for mode in MODES:
            started = time.perf_counter()
            setup = build(work, mode, args.executable, args.backend)
            compile_seconds = time.perf_counter() - started
            times = []
            for repeat in range(args.repeats):
                target = work / f"target-{mode}-{repeat}"
                times.append(extract(setup, target))
                extracted_bytes, extracted_files = folder_size(target)
                if (extracted_bytes, extracted_files) != (payload_bytes, payload_files + 1):
                    raise RuntimeError(f"{mode} extracted {extracted_files} files, {extracted_bytes} bytes")
                shutil.rmtree(target)
            rows.append(dict(mode=mode, setup_mb=round(setup.stat().st_size / 1e6, 2),
                             extract_s=round(min(times), 2), extract_all_s=[round(value, 2) for value in times],
                             compile_s=round(compile_seconds, 1)))
            setup.unlink()
    print(json.dumps(dict(payload_mb=round(payload_bytes / 1e6, 2), payload_files=payload_files + 1, results=rows),
                     indent=2))


if __name__ == "__main__":
    main()
