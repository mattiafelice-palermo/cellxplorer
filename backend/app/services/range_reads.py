"""Read-through file object for header reads over slow links (Spec 130 Part B).

A ZIP archive's header lives in a few small places: the end-of-archive record
and central directory at the tail, and the members a header reader needs.
Python's buffered file turns each seek outside its buffer into a separate read
request, and on an SMB share every request is a network round trip.

``ReadThroughFile`` fetches the file's tail in one request when opened and
serves later reads from bytes it already holds. A miss fetches at least
``min_fetch`` bytes, never refetches a byte it holds, and ``prefetch`` lets a
caller fetch several known ranges with as few requests as their gaps allow.
It is read-only, owns its handle, closes it on every path and never holds
more than the file's size; ``max_held_bytes`` bounds it further for a reader
that streams long members. Archive parsing, ZIP64, CRC checks and
decompression stay in :mod:`zipfile`.

The file is opened exactly as ``zipfile.ZipFile(path)`` opens it: a plain open
by path, without ``header_io``'s reparse-point refusal.
"""
from __future__ import annotations

import bisect
import io
import os
import zipfile
from collections.abc import Iterable
from pathlib import Path

from .lean_reads import LeanSourceFile

# Covers the end-of-archive record behind the longest possible archive comment
# (zipfile searches 64 KiB + 22 bytes back), so the record and, for a typical
# `.ndax` or workbook, the whole central directory arrive in the first request.
DEFAULT_TAIL_BYTES = (64 << 10) + 22
# Python 3.14's buffered file reads 128 KiB per request, so a smaller miss
# would cost more requests than the code this replaces.
DEFAULT_MIN_FETCH_BYTES = 128 << 10
# A sequential reader (a streamed worksheet or shared-string table) doubles its
# fetch up to this size, so long members cost fewer requests than 128 KiB steps.
MAX_SEQUENTIAL_FETCH_BYTES = 1 << 20
# `prefetch` merges ranges whose gap is at most this many bytes, and fetches at
# most this many bytes in total; a larger request is left to lazy reads.
PREFETCH_MERGE_GAP_BYTES = 64 << 10
PREFETCH_MAX_BYTES = 8 << 20
# What a workbook opened once for indexing may keep (Spec 130 C): a shared-string
# table read whole streams through instead of staying in memory.
WORKBOOK_MAX_HELD_BYTES = 4 << 20


class ReadThroughFile(io.RawIOBase):
    """Seekable read-only view of one file that remembers the ranges it fetched."""

    def __init__(
        self,
        path: str | os.PathLike[str],
        *,
        tail_bytes: int = DEFAULT_TAIL_BYTES,
        min_fetch_bytes: int = DEFAULT_MIN_FETCH_BYTES,
        max_held_bytes: int | None = None,
    ) -> None:
        super().__init__()
        self._raw: LeanSourceFile | None = None
        self.name = str(path)
        self.requests = 0
        self.bytes_fetched = 0
        self._min_fetch = max(1, int(min_fetch_bytes))
        self._max_held = None if max_held_bytes is None else max(0, int(max_held_bytes))
        self._starts: list[int] = []
        self._chunks: list[bytes] = []
        self._position = 0
        self._last_fetch_end = -1
        self._sequential_fetch = self._min_fetch
        # Spec 132.1: no handle query on open (one network round trip fewer).
        self._raw = LeanSourceFile(self.name)
        try:
            # The same size query zipfile makes (`seek(0, 2)`); no extra stat.
            self.size = self._raw.seek(0, os.SEEK_END)
            if tail_bytes > 0 and self.size:
                start = max(0, self.size - int(tail_bytes))
                self._fetch(start, self.size)
        except BaseException:
            self.close()
            raise

    # -- io.RawIOBase ---------------------------------------------------
    def readable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return True

    def writable(self) -> bool:
        return False

    def fileno(self) -> int:
        raise io.UnsupportedOperation("ReadThroughFile does not expose its handle")

    def tell(self) -> int:
        self._check_open()
        return self._position

    def seek(self, offset: int, whence: int = os.SEEK_SET) -> int:
        self._check_open()
        if whence == os.SEEK_SET:
            target = offset
        elif whence == os.SEEK_CUR:
            target = self._position + offset
        elif whence == os.SEEK_END:
            target = self.size + offset
        else:
            raise ValueError(f"invalid whence ({whence!r})")
        # The handle judges the position, so a bad one raises exactly what a
        # plain file raised: OSError 22 when negative (zipfile relies on it for
        # files shorter than the end-of-archive record), and the buffered
        # reader's ValueError when it does not fit an offset (a corrupt ZIP64
        # header offset). Moving the file pointer is local: no request.
        try:
            self._raw.seek(target)
        except OverflowError:
            raise ValueError("cannot fit 'int' into an offset-sized integer") from None
        self._position = target
        return target

    def read(self, size: int | None = -1) -> bytes:
        self._check_open()
        if size is None or size < 0:
            end = self.size
        else:
            end = min(self.size, self._position + size)
        if end <= self._position:
            if size == 0 or self._position <= self.size:
                return b""
            # Past the end. A buffered read still asks the OS there, and the OS
            # refuses a position that cannot hold the read (a corrupt ZIP64
            # offset just under 2**63): make the same first raw read the
            # buffered reader makes, so the same error follows. Reads at the
            # end stay free, and a valid archive never reads past it.
            self._raw.seek(self._position)
            self.requests += 1
            block = io.DEFAULT_BUFFER_SIZE
            if size is None or size < 0:
                self._raw.readall()
            elif size >= block:
                self._raw.read(size - size % block)
            else:
                self._raw.read(block)
            return b""
        data = self._read_range(self._position, end)
        self._position += len(data)
        return data

    def readall(self) -> bytes:
        return self.read(-1)

    def readinto(self, buffer) -> int:  # type: ignore[override]
        view = memoryview(buffer).cast("B")
        data = self.read(len(view))
        view[: len(data)] = data
        return len(data)

    def close(self) -> None:
        if not self.closed:
            try:
                if self._raw is not None:
                    self._raw.close()
            finally:
                self._starts.clear()
                self._chunks.clear()
                super().close()

    # -- fetching -------------------------------------------------------
    def prefetch(self, ranges: Iterable[tuple[int, int]]) -> None:
        """Fetch ``[start, end)`` ranges ahead of reads, merging close ones.

        Ranges are clipped to the file. Bytes already held are not fetched
        again. When the missing bytes exceed ``PREFETCH_MAX_BYTES`` nothing is
        fetched and later reads fall back to lazy fetching.
        """
        self._check_open()
        clipped = sorted(
            (max(0, int(start)), min(self.size, int(end)))
            for start, end in ranges
            if int(end) > int(start)
        )
        merged: list[list[int]] = []
        for start, end in clipped:
            if start >= end:
                continue
            if merged and start - merged[-1][1] <= PREFETCH_MERGE_GAP_BYTES:
                merged[-1][1] = max(merged[-1][1], end)
            else:
                merged.append([start, end])
        missing = [gap for start, end in merged for gap in self._missing(start, end)]
        if sum(end - start for start, end in missing) > PREFETCH_MAX_BYTES:
            return
        # One request per merged range: fetch each range's missing span as a
        # whole, even when it straddles bytes already held, so a range costs
        # one round trip rather than one per gap.
        for start, end in merged:
            gaps = self._missing(start, end)
            if gaps:
                self._fetch(gaps[0][0], gaps[-1][1])

    def _check_open(self) -> None:
        if self.closed:
            raise ValueError("I/O operation on closed file.")

    def _missing(self, start: int, end: int) -> list[tuple[int, int]]:
        gaps: list[tuple[int, int]] = []
        cursor = start
        index = max(0, bisect.bisect_right(self._starts, cursor) - 1)
        while cursor < end and index < len(self._starts):
            chunk_start = self._starts[index]
            chunk_end = chunk_start + len(self._chunks[index])
            if chunk_end <= cursor:
                index += 1
                continue
            if chunk_start > cursor:
                gaps.append((cursor, min(end, chunk_start)))
            cursor = max(cursor, chunk_end)
            index += 1
        if cursor < end:
            gaps.append((cursor, end))
        return gaps

    def _read_range(self, start: int, end: int) -> bytes:
        self._evict_if_over_budget(start)
        gaps = self._missing(start, end)
        if gaps:
            gap_start, gap_end = gaps[0][0], gaps[-1][1]
            if gap_start == self._last_fetch_end:
                self._sequential_fetch = min(MAX_SEQUENTIAL_FETCH_BYTES, self._sequential_fetch * 2)
            else:
                self._sequential_fetch = self._min_fetch
            want_end = min(self.size, max(gap_end, gap_start + self._sequential_fetch))
            # Stop at the next byte already held so nothing is fetched twice.
            next_held = bisect.bisect_right(self._starts, gap_end - 1)
            if next_held < len(self._starts):
                want_end = max(gap_end, min(want_end, self._starts[next_held]))
            self._fetch(gap_start, want_end)
        return self._assemble(start, end)

    def _evict_if_over_budget(self, reading_from: int) -> None:
        """Over ``max_held_bytes``, drop every chunk but the tail and the one being read.

        Runs before a read works out what it is missing, so the read refetches
        whatever else it needs. The tail (end record and central directory) and
        the chunk holding ``reading_from`` stay, so a streamed member is not
        refetched read after read.
        """
        if self._max_held is None or self.held_bytes() <= self._max_held:
            return
        keep = [(start, chunk) for start, chunk in zip(self._starts, self._chunks, strict=True)
                if start + len(chunk) >= self.size or start <= reading_from < start + len(chunk)]
        self._starts[:] = [start for start, _chunk in keep]
        self._chunks[:] = [chunk for _start, chunk in keep]

    def _fetch(self, start: int, end: int) -> None:
        """Read ``[start, end)`` from the file in one request and keep it."""
        if end <= start:
            return
        self._raw.seek(start)
        wanted = end - start
        buffer = bytearray(wanted)
        view = memoryview(buffer)
        filled = 0
        self.requests += 1
        while filled < wanted:
            count = self._raw.readinto(view[filled:])
            if not count:
                break  # The file shrank since it was opened; keep what arrived.
            filled += count
            if filled < wanted:
                self.requests += 1
        del view
        if not filled:
            return
        self.bytes_fetched += filled
        self._last_fetch_end = start + filled
        self._store(start, bytes(buffer[:filled]))

    def _store(self, start: int, data: bytes) -> None:
        end = start + len(data)
        # Merge only with held chunks that overlap [start, end). Chunks that
        # merely touch stay separate, so a long sequential read appends rather
        # than copying everything held so far (linear, not quadratic), and
        # memory never exceeds the bytes held plus the merged range.
        first = bisect.bisect_left(self._starts, start)
        if first > 0 and self._starts[first - 1] + len(self._chunks[first - 1]) > start:
            first -= 1
        last = first
        while last < len(self._starts) and self._starts[last] < end:
            last += 1
        if first == last:
            self._starts.insert(first, start)
            self._chunks.insert(first, data)
            return
        merged_start = min(start, self._starts[first])
        merged_end = max(end, self._starts[last - 1] + len(self._chunks[last - 1]))
        merged = bytearray(merged_end - merged_start)
        for chunk_start, chunk in zip(self._starts[first:last], self._chunks[first:last], strict=True):
            offset = chunk_start - merged_start
            merged[offset:offset + len(chunk)] = chunk
        merged[start - merged_start:end - merged_start] = data
        self._starts[first:last] = [merged_start]
        self._chunks[first:last] = [bytes(merged)]

    def _assemble(self, start: int, end: int) -> bytes:
        index = bisect.bisect_right(self._starts, start) - 1
        if index < 0:
            return b""
        pieces: list[bytes] = []
        cursor = start
        # Held chunks are disjoint and sorted; a covered range may span several
        # touching chunks. A short result only happens when the file shrank
        # after it was opened.
        while cursor < end and index < len(self._starts):
            chunk_start = self._starts[index]
            chunk = self._chunks[index]
            if chunk_start > cursor:
                break
            offset = cursor - chunk_start
            if offset < len(chunk):
                piece = chunk[offset:offset + (end - cursor)]
                pieces.append(piece)
                cursor += len(piece)
            index += 1
        if len(pieces) == 1:
            return pieces[0]
        return b"".join(pieces)

    def held_bytes(self) -> int:
        return sum(len(chunk) for chunk in self._chunks)


def open_read_through(path: str | Path, **options) -> ReadThroughFile:
    return ReadThroughFile(path, **options)


def zip_member_extents(archive: zipfile.ZipFile, names: Iterable[str]) -> list[tuple[int, int]]:
    """Byte ranges holding each named member's local header and data.

    A member ends where the next member (in file order) or the central
    directory starts, which also covers a trailing data descriptor.
    """
    wanted = set(names)
    infos = sorted(archive.infolist(), key=lambda info: info.header_offset)
    directory_start = getattr(archive, "start_dir", None)
    extents: list[tuple[int, int]] = []
    for index, info in enumerate(infos):
        if info.filename not in wanted:
            continue
        start = info.header_offset
        if index + 1 < len(infos):
            end = infos[index + 1].header_offset
        elif isinstance(directory_start, int):
            end = directory_start
        else:
            end = start + 30 + len(info.filename.encode()) + len(info.extra) + info.compress_size + 24
        if end > start:
            extents.append((start, end))
    return extents
