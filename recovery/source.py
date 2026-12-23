"""Read-only access to a drive or a disk image file."""
import os
import struct
import threading

ALIGN = 4096
CHUNK = 1 << 20
# Windows error codes that mean the drive itself has gone away.
GONE = {15, 20, 21, 31, 55, 433, 483, 1006, 1110, 1167, 1617}


class SourceError(Exception):
    """A problem with the drive as a whole. `code` picks the wording in the interface."""

    def __init__(self, code, text):
        super().__init__(text)
        self.code = code


class Source:
    """A volume such as 'D:' or an image file. Every read is aligned, as raw volumes require."""

    def __init__(self, path, volume=None):
        self.path = path
        self.volume = volume  # drive letter with colon, or None for an image file
        self.base = 0         # start of the file system inside a whole-disk image
        self.end = None       # end of the file system; a raw volume fails when read past it
        self.bad = []         # (offset, length) that could not be read
        self._lock = threading.Lock()
        try:
            self._f = open(r'\\.\%s' % volume if volume else path, 'rb', buffering=0)
        except PermissionError:
            raise SourceError('denied', 'Windows refused direct access to this drive.')
        except OSError as e:
            if volume:
                raise SourceError('removed', 'The drive is not there or is not ready.') from e
            raise SourceError('missing', 'The image file could not be opened.') from e
        self.size = None if volume else os.path.getsize(path)

    def close(self):
        self._f.close()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()

    def _raw(self, off, n):
        self._f.seek(off)
        out = bytearray()
        while len(out) < n:
            part = self._f.read(min(CHUNK, n - len(out)))
            if not part:
                break
            out += part
        return out

    def _still_there(self):
        try:
            self._f.seek(0)
            return bool(self._f.read(ALIGN))
        except OSError:
            return False

    def read(self, off, n):
        """Bytes at `off`. Unreadable blocks come back as zeros and are noted in `bad`."""
        if n <= 0:
            return b''
        off += self.base
        start = off // ALIGN * ALIGN
        end = -(-(off + n) // ALIGN) * ALIGN
        if self.end:
            end = min(end, self.end)
            if start >= end:
                return b''
        with self._lock:
            try:
                buf = self._raw(start, end - start)
            except (OSError, ValueError) as e:
                if getattr(e, 'winerror', None) in GONE or not self._still_there():
                    raise SourceError('removed', 'The drive was removed or stopped answering.') from e
                buf = bytearray()
                for o in range(start, end, ALIGN):
                    size = min(ALIGN, end - o)
                    try:
                        part = self._raw(o, size)
                    except OSError as e2:
                        if getattr(e2, 'winerror', None) in GONE:
                            raise SourceError('removed', 'The drive was removed or stopped answering.') from e2
                        part = b''
                        self.bad.append((o - self.base, ALIGN))
                    buf += part.ljust(size, b'\0')
        return bytes(buf[off - start:off - start + n])

    def bad_in(self, off, n):
        return any(o < off + n and off < o + ln for o, ln in self.bad)


def open_volume(path, volume=None):
    """Open a source and return the matching file system reader."""
    from .exfat import ExFat
    from .fat32 import Fat32
    src = Source(path, volume)
    try:
        boot = src.read(0, 512)
        starts = [0]
        if boot[510:512] == b'\x55\xaa' and not _fs(boot):
            # A whole-disk image: look at the four primary partitions.
            starts = [struct.unpack_from('<I', boot, 446 + i * 16 + 8)[0] * 512 for i in range(4)]
        for s in starts:
            src.base = 0
            head = src.read(s, 512)
            kind = _fs(head)
            src.base = s
            if kind == 'FAT32':
                return Fat32(src, head)
            if kind == 'exFAT':
                return ExFat(src, head)
            if kind:
                raise SourceError('unsupported', kind)
        raise SourceError('unsupported', 'an unknown format')
    except BaseException:
        src.close()
        raise


def _fs(b):
    if len(b) < 512 or b[510:512] != b'\x55\xaa':
        return None
    if b[3:11] == b'EXFAT   ':
        return 'exFAT'
    if b[3:7] == b'NTFS':
        return 'NTFS'
    if b[3:11] == b'-FVE-FS-':
        return 'BitLocker'
    if b[82:87] == b'FAT32' and struct.unpack_from('<H', b, 22)[0] == 0:
        return 'FAT32'
    if b[54:57] == b'FAT':
        return 'FAT16'
    return None


class Content:
    """The bytes of one found file: pieces of a source, or an ordinary file on disk.

    A piece is (offset, length); offset None means the original bytes are gone and read as zeros.
    """

    def __init__(self, pieces=None, source=None, path=None):
        self.pieces = pieces or []
        self.source = source
        self.path = path
        self.size = os.path.getsize(path) if path else sum(n for _, n in self.pieces)

    def read(self, off, n):
        n = min(n, self.size - off)
        if n <= 0:
            return b''
        if self.path:
            with open(self.path, 'rb') as f:
                f.seek(off)
                return f.read(n)
        out, pos = [], 0
        for start, length in self.pieces:
            a, b = max(off, pos), min(off + n, pos + length)
            if a < b:
                if start is None:
                    out.append(bytes(b - a))
                else:
                    part = self.source.read(start + a - pos, b - a)
                    out.append(part.ljust(b - a, b'\0'))
            pos += length
            if pos >= off + n:
                break
        return b''.join(out)

    def chunks(self, step=4 << 20):
        for off in range(0, self.size, step):
            yield self.read(off, step)

    def unreadable(self):
        return bool(self.source) and any(o is not None and self.source.bad_in(o, n) for o, n in self.pieces)
