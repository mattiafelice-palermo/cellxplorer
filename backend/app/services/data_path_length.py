"""Whether the data folder leaves room for the longest cache paths (Spec 128 follow-up).

Windows limits an ordinary path to 259 characters. Cache paths carry the
64-character content hash in a directory name, the parser identity and
version tags in the file name, and a 32-character random suffix on the
temporary file written before each atomic rename, so the longest cache path
is the data folder plus a fixed tail of about 185 characters. A default data folder
such as ``C:\\Users\\name\\.cellxplorer`` leaves ample room; a deep
``CELLXPLORER_DATA`` (or a development checkout nested several folders down)
does not, and then some cache writes fail with "file not found".

The tail is measured from the real path functions, so it follows any change
to the cache naming. The check is advisory: it logs a warning at startup and
Settings shows it. Nothing is moved or refused.
"""
from __future__ import annotations

import logging
import os
from pathlib import Path

logger = logging.getLogger(__name__)

WINDOWS_MAX_PATH_CHARS = 259
# A representative content hash, saved-plot id and analysis id.
_HASH = "f" * 64
_PLOT_ID = "0" * 36
_ANALYSIS_ID = 999_999
# Temporary names written next to the final file before an atomic rename:
# cache._publish_optimized_raw and analysis_cache's writers. They are longer
# than any final name, so they set the tail. A test checks both spellings
# still occur in those modules.
RAW_CANDIDATE_SUFFIX = ".candidate-" + "0" * 32
ANALYSIS_TEMPORARY_SUFFIX = ".tmp-" + "0" * 32


def _units(text: str) -> int:
    """Path length in UTF-16 code units, which is what Windows counts."""
    return len(text.encode("utf-16-le", errors="surrogatepass")) // 2


def _representative_cache_paths() -> list[Path]:
    from . import analysis_cache, cache, parsing

    identity = "x" * parsing._MAX_PARSER_IDENTITY_LENGTH
    raw = cache.raw_path(_HASH, identity)
    scientific = [
        raw,
        raw.with_name(raw.name + RAW_CANDIDATE_SUFFIX),
        cache.raw_index_path(_HASH, identity),
        cache.parser_diagnostics_path(_HASH, identity),
        cache.cycles_path(_HASH, identity),
        cache.time_capacity_derived_path(_HASH, identity),
        cache.time_capacity_derived_index_path(_HASH, identity),
    ]
    analysis = [
        analysis_cache._result_path("time_capacity_overview", _HASH),
        analysis_cache._sidecar_path("time_capacity_overview", _HASH),
        analysis_cache._artifact_path(_ANALYSIS_ID, _PLOT_ID, _HASH),
        analysis_cache._thumbnail_path(_ANALYSIS_ID, _PLOT_ID, _HASH),
        analysis_cache._thumbnail_index_path(_ANALYSIS_ID, _PLOT_ID, _HASH),
    ]
    return scientific + analysis + [path.with_name(path.name + ANALYSIS_TEMPORARY_SUFFIX) for path in analysis]


def cache_path_tail_units() -> int:
    """Units the longest cache path adds after the data folder (separator included)."""
    from ..config import APP_DATA_DIR

    root = _units(os.path.abspath(str(APP_DATA_DIR)))
    return max(_units(os.path.abspath(str(path))) - root for path in _representative_cache_paths())


def check(data_root: str | Path) -> dict:
    """The data folder's length, the longest cache path it implies, and the verdict."""
    root_units = _units(os.path.abspath(str(data_root)))
    tail = cache_path_tail_units()
    longest = root_units + tail
    return {
        "status": "ok" if longest <= WINDOWS_MAX_PATH_CHARS else "too_long",
        "data_path_chars": root_units,
        "longest_cache_path_chars": longest,
        "limit_chars": WINDOWS_MAX_PATH_CHARS,
        "max_data_path_chars": WINDOWS_MAX_PATH_CHARS - tail,
    }


def warn_if_too_long(data_root: str | Path) -> dict | None:
    """Log one warning at startup when the data folder is too deep. Never raises."""
    try:
        result = check(data_root)
    except Exception:
        logger.exception("could not check the data folder path length")
        return None
    if result["status"] != "ok":
        logger.warning(
            "The data folder path is %d characters long; cache paths can reach %d characters, "
            "over the Windows limit of %d. Use a data folder of at most %d characters.",
            result["data_path_chars"], result["longest_cache_path_chars"],
            result["limit_chars"], result["max_data_path_chars"],
        )
    return result
