"""Identify local Moments videos by their published content digest, never by time or size alone."""
import hashlib
import os
import threading
from collections import defaultdict

from .paths import is_link


def _boxes(stream, start, end):
    # Seek over mdat. A partial download can have both a valid header and playable frames.
    while start < end:
        stream.seek(start)
        header = stream.read(8)
        if len(header) != 8:
            raise ValueError()
        size = int.from_bytes(header[:4], 'big')
        offset = 8
        if size == 1:
            extended = stream.read(8)
            if len(extended) != 8:
                raise ValueError()
            size = int.from_bytes(extended, 'big')
            offset = 16
        elif size == 0:
            size = end - start
        if size < offset or start + size > end:
            raise ValueError()
        yield header[4:], start + offset, start + size
        start += size


def mp4_info(path):
    """Return duration in seconds (zero if unspecified), or None for an incomplete MP4."""
    try:
        with path.open('rb') as stream:
            end = os.fstat(stream.fileno()).st_size
            if stream.read(8)[4:] != b'ftyp':
                return None
            duration = 0
            movie = data = False
            for name, start, stop in _boxes(stream, 0, end):
                if name == b'mdat' and stop > start:
                    data = True
                if name != b'moov':
                    continue
                movie = stop > start
                for tag, pos, limit in _boxes(stream, start, stop):
                    if tag != b'mvhd':
                        continue
                    stream.seek(pos)
                    header = stream.read(min(limit - pos, 32))
                    offset, width = (20, 8) if header[:1] == b'\x01' else (12, 4)
                    scale = int.from_bytes(header[offset:offset+4], 'big')
                    if scale and len(header) >= offset + 4 + width:
                        duration = int.from_bytes(header[offset+4:offset+4+width], 'big') / scale
                    break
            return duration if movie and data else None
    except (OSError, ValueError):
        return None


class LocalVideos:
    """One transient index shared by export workers. No file paths or hashes are persisted."""
    def __init__(self):
        self.paths = []
        self.sizes = defaultdict(list)
        self.seconds = defaultdict(list)
        self.digests = {}
        self.lock = threading.Lock()

    def _index(self, cancel):
        for path in self.paths:
            cancel()
            try:
                if is_link(path) or not path.is_file() or path.resolve() != path:
                    continue
                size = path.stat().st_size
                duration = mp4_info(path)
            except OSError:
                continue
            if duration is not None:
                self.sizes[size].append(path)
                if duration:
                    self.seconds[int(duration)].append(path)
        self.paths = None

    def _digest(self, path, cancel):
        if is_link(path) or path.resolve() != path:
            return None
        before = path.stat()
        stamp = before.st_size, before.st_mtime_ns
        cached = self.digests.get(path)
        if cached and cached[0] == stamp:
            return cached[1]
        checksum = hashlib.md5(usedforsecurity=False)
        with path.open('rb') as stream:
            while block := stream.read(1024 * 1024):
                cancel()
                checksum.update(block)
        after = path.stat()
        if stamp != (after.st_size, after.st_mtime_ns):
            return None
        digest = checksum.hexdigest()
        self.digests[path] = stamp, digest
        return digest

    def matches(self, info, cancel):
        # Some desktop snapshots put the cover size in totalSize. Duration is
        # only a cheap fallback for narrowing the search, never an identity.
        with self.lock:
            if self.paths is not None:
                self._index(cancel)
            primary = self.sizes.get(info['size'], ())
            seconds = info['seconds']
            if seconds:
                fallback = (path for s in range(seconds-1, seconds+2) for path in self.seconds.get(s, ()))
            elif not info['size']:
                fallback = (path for group in self.sizes.values() for path in group)
            else:
                fallback = ()
            found = []
            for group in (primary, fallback):
                for path in group:
                    cancel()
                    try:
                        digest = self._digest(path, cancel)
                    except OSError:
                        continue
                    if digest == info['digests'][0]:
                        return [path]
                    if digest in info['digests'] and path not in found:
                        found.append(path)
            return found
