"""Writing an exported file into the scientist's download folder (Spec 126.11, D13).

``POST /api/downloads`` (folder mode) and the MCP export tools write through the same two
functions: a name that is never overwritten, and a record in the Downloads history that the header
button lists. Callers answer with the file name; the full path stays in the history only.
"""

from __future__ import annotations

import os
from pathlib import Path
from shutil import copyfileobj
from typing import BinaryIO

from . import download_registry


def safe_filename(filename: str | None) -> str | None:
    """The last path segment of ``filename``, or None when nothing usable is left."""
    name = (filename or "download").replace("\\", "/").split("/")[-1].strip()
    return None if not name or name in {".", ".."} else name


def available_path(folder: Path, filename: str) -> Path:
    candidate = folder / filename
    if not candidate.exists():
        return candidate
    stem, suffix = candidate.stem, candidate.suffix
    counter = 2
    while True:
        candidate = folder / f"{stem} ({counter}){suffix}"
        if not candidate.exists():
            return candidate
        counter += 1


def write_file(folder: Path, filename: str, source: BinaryIO | bytes) -> tuple[Path, dict]:
    """Write ``source`` under a free name in ``folder`` and record it; returns ``(path, history entry)``.

    Raises ``OSError`` when the file cannot be written; nothing partial is left behind.
    """
    destination = available_path(folder, filename)
    try:
        with destination.open("xb") as output:
            if isinstance(source, (bytes, bytearray)):
                output.write(source)
            else:
                copyfileobj(source, output, length=1024 * 1024)
    except OSError:
        destination.unlink(missing_ok=True)
        raise
    entry = download_registry.record(
        filename=destination.name,
        path=str(destination),
        bytes_=destination.stat().st_size if destination.is_file() else None,
    )
    return destination, entry


def writable_folder(raw_path: str) -> Path | None:
    """``raw_path`` as an existing, writable folder, or None."""
    try:
        folder = Path(raw_path).expanduser().resolve(strict=True)
    except (OSError, RuntimeError):
        return None
    return folder if folder.is_dir() and os.access(folder, os.W_OK) else None
