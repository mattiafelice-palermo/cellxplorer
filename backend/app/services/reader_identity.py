"""Which reading of a registered source each path uses (Spec 131.1 Part 3).

A source's cached data is keyed by its parser identity
(``<prefix>:<adapter_revision>:r<raw>`` plus optional suffixes such as
BioLogic's ``:cpN`` and ``:p1``; see ``parsing._identity_for_format``). When an
adapter revision changes, every source registered by the earlier revision looks
out of date and its cache is rebuilt by reading the source file again.

Most revision changes alter scientific values, and then the earlier cache must
never stand in for the new one. Some only *add* display-only data: every value
of the earlier reading is unchanged. Such a change is a
**science-equivalent identity change**, declared once in
:data:`SCIENCE_EQUIVALENT_CHANGES` (or with
:func:`declare_science_equivalent_change`) by any adapter: Neware binary or
Excel, Maccor text, binary or Excel, BioLogic. For a declared change, a source
whose cache cannot be built at the newer identity yet (stored online only,
unreachable, on a share, changed, not prepared) keeps using its registered
cache at the earlier identity, with the usual newer-parser notice, instead of
dropping out of analyses or being read (and downloaded) on a request thread.
A change that is not declared never falls back.

This module owns that registry and every decision about which reading is used:

- unpinned renders, previews and the Cell Database preview:
  :func:`usable_parser_identity`;
- continuation inspection and the MCP source times:
  :func:`inspection_parser_identity`, and :func:`inspection_build_refusal`
  for whether an inspection may start a cache build;
- the families that never reparse (Steps, DCIR): :func:`family_parser_versions`;
- the per-file preview of a source whose identity moved: :func:`preview_reading`;
- whether a request path may read a source to rebuild a missing cache:
  :func:`request_reparse_refusal`;
- the startup identity bring-forward: :func:`bring_forward_without_download`.

The rules they share: a request path never does network I/O for this decision
(a network source keeps its registered reading; an ``offline`` one is not
stat'ed); a local file costs at most one stat; a ``changed`` or ``changing``
source, or a local one whose stat moved since its last check, is never re-read
on a request path; an online-only placeholder is never read unless **Download
without asking** is on. Callers ask this module and keep no copy of a rule.

The source-status check that marks sources offline or changed (and its bounded
network stat budget) is not a reading decision and stays with the analysis
engine (``analysis_engine.source_status_badges``).
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Literal

from sqlalchemy.orm import object_session

from ..models import SourceFile
from . import cache, cloud_files, network_paths, parsing, source_location


# ------------------------------------------------- science-equivalent registry


@dataclass(frozen=True)
class ScienceEquivalentChange:
    """Results read with ``newer`` equal those read with ``older``; ``newer`` only adds display data.

    ``format_id`` is the adapter's format (``parsing.FORMAT_*``). ``newer`` and
    ``older`` are adapter revisions, or the leading component of a composite
    revision (BioLogic's ``gcpl23`` in ``gcpl23cpocv3``): the rest of the
    revision and every identity suffix (``:cpN``, ``:p1``) are kept as they are.
    """

    format_id: str
    newer: str
    older: str
    adds: str


SCIENCE_EQUIVALENT_CHANGES: list[ScienceEquivalentChange] = [
    # Spec 131 A (review H1): gcpl23 adds the derived CV current column (written
    # only when a value exists); every other column, the cycles and the
    # capacities are those of gcpl22.
    ScienceEquivalentChange(
        format_id=parsing.FORMAT_BIOLOGIC_MPR,
        newer="gcpl23",
        older="gcpl22",
        adds="the display-only derived CV current column (Spec 131 A)",
    ),
]


def declare_science_equivalent_change(format_id: str, newer: str, older: str, adds: str) -> ScienceEquivalentChange:
    """Declare that ``format_id``'s revision ``newer`` reads exactly what ``older`` read.

    Only for a change that adds display-only data: a change that alters any
    value, cycle, capacity or step must never be declared.
    """
    parsing.identity_prefix_for_format(format_id)  # unknown formats fail loudly
    change = ScienceEquivalentChange(format_id=format_id, newer=newer, older=older, adds=adds)
    if change not in SCIENCE_EQUIVALENT_CHANGES:
        SCIENCE_EQUIVALENT_CHANGES.append(change)
    return change


def _revision_component_matches(revision: str, component: str) -> bool:
    """``component`` is ``revision`` or its leading component (not a longer number)."""
    if not revision.startswith(component):
        return False
    rest = revision[len(component):]
    return not rest or not (rest[0].isdigit() and component[-1:].isdigit())


def science_equivalent_predecessor_identity(identity: str | None) -> str | None:
    """The previous identity whose cached science equals ``identity``'s, or None.

    Only the immediate predecessor of a declared change; chains are not followed.
    """
    parts = str(identity or "").split(":")
    if len(parts) < 3:
        return None
    for change in SCIENCE_EQUIVALENT_CHANGES:
        if parts[0] != parsing.identity_prefix_for_format(change.format_id):
            continue
        if _revision_component_matches(parts[1], change.newer):
            parts[1] = change.older + parts[1][len(change.newer):]
            return ":".join(parts)
    return None


def _registered_is_predecessor(source_file: SourceFile, current: str) -> str | None:
    """The registered identity when it is ``current``'s science-equivalent predecessor."""
    registered = getattr(source_file, "parser_version", None)
    if not registered or registered == current:
        return None
    if registered != science_equivalent_predecessor_identity(current):
        return None
    return registered


# ------------------------------------------------------------ identity choices


def current_parser_identity(source_file: SourceFile) -> str:
    """Cheap current expected parser identity for one registered source.

    Resolved from the source's stored extension and CP electrode evidence — no file I/O, no
    parser import (see `parsing.current_parser_identity_for_extension`).
    Falls back to the legacy transitional bundle only for an extension the
    format registry does not recognize, which should not happen for a
    successfully registered source.
    """
    return parsing.current_parser_identity_for_source(source_file) or parsing.PARSER_VERSION


def usable_parser_identity(source_file: SourceFile) -> str:
    """The identity an unpinned render reads a source at (Spec 131 review H1).

    The current identity, except while a source has no cache there yet but its
    registered cache is at a science-equivalent predecessor
    (:func:`science_equivalent_predecessor_identity`): then the registered
    cache keeps the source in new analyses, recompute and the Cell Database
    preview instead of the source dropping out or being re-read (an online-only
    file would download; an unreachable one cannot be read). The mismatch with
    the current identity still raises the newer-parser notice. Costs no I/O for
    a source already at its current identity; otherwise two cache-file checks
    and at most one stat (:func:`source_readable_without_download_on_request`),
    never a read of the source file.

    Review round 2 (L6): only a source that cannot be read now without a
    download keeps the earlier reading; a local, readable one is rendered at
    the current identity, so the render (and Recompute) reads it again as
    before.
    """
    current = current_parser_identity(source_file)
    registered = _registered_is_predecessor(source_file, current)
    if registered is None:
        return current
    if cache.raw_path(source_file.hash, current).is_file():
        return current
    if not cache.raw_path(source_file.hash, registered).is_file():
        return current
    if source_readable_without_download_on_request(source_file):
        return current
    return registered


def inspection_parser_identity(source_file: SourceFile) -> str:
    """The identity a continuation inspection (and the MCP source times) reads a chain source at.

    Spec 131 review round 7 (H1). An inspection needs only the source's timing
    and cycle range, which a science-equivalent predecessor cache gives exactly.
    So while there is no cache at the current identity, the registered cache
    there counts as present, whatever the file's state (local, online only, on
    a share, changed, missing): no stat, no header read, no cache build, no
    download. Broader than :func:`usable_parser_identity` (which re-reads a
    local readable file for a render) because nothing is drawn from it but
    timing.
    """
    current = current_parser_identity(source_file)
    registered = _registered_is_predecessor(source_file, current)
    if registered is None:
        return current
    if cache.raw_path(source_file.hash, current).is_file():
        return current
    if cache.raw_path(source_file.hash, registered).is_file():
        return registered
    return current


# Spec 131 review round 9 (L1): families that read only the prepared caches and
# never reparse a source on a miss.
NON_REPARSING_FAMILIES = frozenset({"steps", "dcir"})


def non_reparsing_parser_identity(source_file: SourceFile, resolved: str) -> str:
    """The identity a family that never reparses reads a source at.

    Review round 9 (L1): ``resolved`` is the render identity
    (``analysis_engine.resolve_source_parser_versions``). Where that is the
    current identity but no cache exists there yet, a registered cache at the
    science-equivalent predecessor is read instead
    (:func:`inspection_parser_identity`): Steps and DCIR would otherwise read
    nothing, since they never rebuild a cache. The identity returned is the one
    read, so it is also the result-cache key's; the result refreshes once the
    current-identity cache exists. Two cache-file checks, no source I/O.
    """
    if resolved != current_parser_identity(source_file):
        return resolved
    return inspection_parser_identity(source_file)


def family_parser_versions(family: str | None, files, versions: dict[str, str]) -> dict[str, str]:
    """``versions`` with the non-reparsing rule applied for Steps and DCIR (review round 9, L1)."""
    if family not in NON_REPARSING_FAMILIES:
        return versions
    return {f.hash: non_reparsing_parser_identity(f, versions[f.hash]) for f in files}


# --------------------------------------------------- may this path read the file


def stat_readable_without_download(source_file: SourceFile, source_stat) -> bool:
    """Reading the file behind ``source_stat`` downloads nothing (or Download without asking is on)."""
    if not cloud_files.stat_cloud_only(source_stat):
        return True
    return cloud_files.auto_download_enabled(object_session(source_file))


def source_readable_without_download_on_request(source_file: SourceFile) -> bool:
    """Whether a request path may read a source again now, without touching a share.

    Review round 3 (M1): an ``offline`` source is unreadable without a stat.
    Review round 6 (M1): a network path always keeps the registered reading,
    without file-system I/O. A local path gets the one stat (online-only
    placeholders are local files).
    """
    status = getattr(source_file, "location_status", None)
    if status != "online":
        # Review round 5 (H1): a `changed` or `changing` source is never
        # re-read on a request path (its bytes no longer match the hash, so a
        # reparse would fail and mark the source as a parse error); it keeps
        # the registered reading until it is updated from source.
        return False
    path = getattr(source_file, "path", None)
    if not path:
        return False
    if network_paths.is_network_path(path):
        # Review round 6 (M1): the stored status says nothing about whether
        # the file grew since its last check, and a request path may not stat
        # a share; reparsing it here would hash over SMB on the request
        # thread and turn a grown file into a parse error. The background
        # identity bring-forward (which checks the fingerprint first) or an
        # update from source builds the current-identity cache.
        return False
    source_stat = source_location.stat_or_none(path)
    if source_stat is None:
        return False
    # Review round 5 (H1): an online local file whose size or modified time
    # moved since its last check may have changed; only a source check (which
    # hashes it) decides, so the render keeps the registered reading.
    if not source_location.stat_matches_registered(source_file, source_stat):
        return False
    return stat_readable_without_download(source_file, source_stat)


def _stored_offline(source_file: SourceFile) -> bool:
    """The last source check found the file missing; no file-system I/O."""
    return getattr(source_file, "location_status", None) == "offline"


UNREADABLE = "unreadable"
ONLINE_ONLY = "online_only"


def request_reparse_refusal(source_file: SourceFile) -> Literal["unreadable", "online_only"] | None:
    """Why a request path may not read a source to rebuild its missing cache, or None.

    Review round 5 (L4): a local online-only placeholder is not read (reading
    downloads it) unless Download without asking is on (:data:`ONLINE_ONLY`); a
    file that can't be found is :data:`UNREADABLE`. A network path is not
    stat'ed (placeholders are local): its stored status decides, and an
    ``offline`` one is :data:`UNREADABLE`.
    """
    path = getattr(source_file, "path", None)
    if not path:
        return UNREADABLE
    if network_paths.is_network_path(path):
        return UNREADABLE if _stored_offline(source_file) else None
    source_stat = source_location.stat_or_none(path)
    if source_stat is None:
        return UNREADABLE
    if stat_readable_without_download(source_file, source_stat):
        return None
    return ONLINE_ONLY


def inspection_build_refusal(source_file: SourceFile) -> str | None:
    """Why no cache build may start for a registered chain source with no cache (review round 7, H1).

    A build reads the whole file, so an online-only placeholder would download
    without the user's say: refused unless Download without asking is on. A
    network path is not stat'ed (placeholders are local OneDrive/SharePoint
    files); its build runs in the background as before, keyed on the stored
    identity so no header is read on the request thread.
    """
    path = getattr(source_file, "path", None)
    if not path or network_paths.is_network_path(path):
        return None
    source_stat = source_location.stat_or_none(path)
    if source_stat is None or not cloud_files.stat_cloud_only(source_stat):
        return None
    if cloud_files.auto_download_enabled(object_session(source_file)):
        return None
    return cloud_files.online_only_refusal_text(source_file.filename, source_stat.st_size)


@dataclass(frozen=True)
class PreviewReading:
    """How the per-file preview reads a source whose registered identity is not the current one.

    ``action``: ``"cache"`` reads the cache at ``identity``; ``"reparse"`` reads
    the source file again first; ``"file_missing"`` and ``"not_prepared"`` are
    refusals (no cache to use, and the file is not here or may not be read now).
    """

    action: Literal["cache", "reparse", "file_missing", "not_prepared"]
    identity: str | None = None


def preview_reading(source_file: SourceFile, expected: str | None) -> PreviewReading:
    """The request-path reading rules for the per-file preview (review rounds 8 L3 and 9 L2).

    A science-equivalent registered cache is used as it is while the file can't
    be read here without a download, a share or a check; the source is read
    again only when a render would read it. With the current-identity cache
    prepared, that cache is read and the file is not.
    """
    usable = usable_parser_identity(source_file)
    if usable != expected:
        return PreviewReading("cache", usable)
    if network_paths.is_network_path(source_file.path):
        missing = _stored_offline(source_file)  # a share is not stat'ed here
    else:
        missing = not Path(source_file.path).is_file()
    if missing:
        return PreviewReading("file_missing")
    if source_readable_without_download_on_request(source_file):
        return PreviewReading("reparse")
    if cache.raw_path(source_file.hash, expected).is_file():
        return PreviewReading("cache", expected)
    return PreviewReading("not_prepared")


# ---------------------------------------------------------- startup bring-forward


def _local_path_cloud_only(path: str, drive_types: dict[str, int | None]) -> bool:
    """Stat-only placeholder check that never touches a network location.

    ``drive_types`` memoises the drive-type lookup for one pass.
    """

    def drive_type(drive_root: str) -> int | None:
        if drive_root not in drive_types:
            drive_types[drive_root] = network_paths.windows_drive_type(drive_root)
        return drive_types[drive_root]

    if network_paths.is_network_path(path, drive_type=drive_type):
        return False
    return cloud_files.path_cloud_only(path)


def bring_forward_without_download(db, sources: Iterable[SourceFile], ids: set[int]) -> set[int]:
    """The ``ids`` the startup identity bring-forward may read now (Spec 131 review H1).

    Bringing an identity forward re-reads the whole source, which downloads an
    online-only OneDrive/SharePoint file. Such a source keeps its registered
    cache (still used by analyses, see :func:`usable_parser_identity`) until
    the user downloads it or turns on Download without asking. A stat only;
    nothing is read. Review round 2 (L1): this runs on the startup thread and in
    the prepare request, so network paths are never stat'ed here (an
    unreachable share could hang it); placeholders are local OneDrive paths.
    The background worker still checks each source before reading.
    """
    if not ids or cloud_files.auto_download_enabled(db):
        return ids
    drive_types: dict[str, int | None] = {}
    return {
        sf.id
        for sf in sources
        if sf.id in ids and not _local_path_cloud_only(sf.path, drive_types)
    }
