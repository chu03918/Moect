"""Read just the changed members of a signed native model ZIP over authenticated HTTPS."""
from contextlib import contextmanager
from io import BytesIO
import os
import time
import zipfile

from .plugin_access import UNREACHABLE


class RangeUnavailable(Exception):
    """The origin ignored Range. The caller can still use its verified full download."""


class ModelArchive:
    # Published model ZIPs contain <=64 short paths, no comments or Zip64 entries.
    # Read only the final directory, then grant ZipFile access to one member at a time.
    TAIL = 16 * 1024

    def __init__(self, access, spec, cancelled=lambda: False):
        self.access, self.spec = access, spec
        self.cancelled = cancelled
        self.deadline = time.monotonic() + 7200
        self.size = spec['size']
        self.tail = max(0, self.size - self.TAIL)
        self.pos = 0
        self.stream = None
        with self._range(self.tail, self.size) as response:
            self.index = self._receive(response, self.size - self.tail)

    def _receive(self, response, length):
        read = getattr(response, 'read1', response.read)
        data = bytearray()
        while len(data) < length:
            if self.cancelled():
                raise InterruptedError()
            self.access.require(self.spec['id'])
            block = read(min(length - len(data), 256 * 1024))
            if not block or time.monotonic() > self.deadline:
                raise ValueError(UNREACHABLE)
            data.extend(block)
        return bytes(data)

    @contextmanager
    def _range(self, start, stop):
        if not 0 <= start < stop <= self.size:
            raise ValueError('Invalid model interval')
        last = stop - 1
        with self.access.download_response(self.spec, start, last if stop < self.size else None) as res:
            if res.status == 200:
                if start or stop != self.size:
                    raise RangeUnavailable()
            elif res.status != 206 or res.getheader('Content-Range') != f'bytes {start}-{last}/{self.size}':
                raise ValueError(UNREACHABLE)
            if res.getheader('Content-Length') != str(stop - start):
                raise ValueError(UNREACHABLE)
            yield res

    def tell(self):
        return self.pos

    def seekable(self):
        return True

    def seek(self, offset, whence=os.SEEK_SET):
        self.pos = (0, self.pos, self.size)[whence] + offset
        if self.pos < 0:
            raise OSError('Invalid model offset')
        return self.pos

    def read(self, n=-1):
        if self.stream is None:
            if self.pos < self.tail:
                raise zipfile.BadZipFile('Oversized ZIP directory')
            i = self.pos - self.tail
            data = self.index[i:] if n < 0 else self.index[i:i+n]
        else:
            if self.pos != self.cursor or not 0 <= n <= self.stop - self.cursor:
                raise zipfile.BadZipFile('Invalid member boundaries')
            data = self._receive(self.stream, n)
            self.cursor += n
        self.pos += len(data)
        return data

    @contextmanager
    def member(self, archive, entry):
        start = entry.header_offset
        stop = min((i.header_offset for i in archive.infolist() if i.header_offset > start),
                   default=archive.start_dir)
        if not (0 <= start < stop <= archive.start_dir and
                entry.compress_type in (zipfile.ZIP_DEFLATED, zipfile.ZIP_STORED) and
                0 < entry.compress_size <= entry.file_size + entry.file_size // 64 + 1024 and
                entry.compress_size + 30 <= stop-start <= entry.compress_size + 1024):
            raise zipfile.BadZipFile('Unexpected model member')
        # A small model fixture or the last few license files can already be in memory.
        with (BytesIO(self.index[start-self.tail:stop-self.tail]) if start >= self.tail
              else self._range(start, stop)) as stream:
            self.stream, self.cursor, self.stop = stream, start, stop
            try:
                with archive.open(entry) as reader:
                    yield reader
            finally:
                self.stream = None
