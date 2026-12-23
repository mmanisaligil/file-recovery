"""Search of free space for files that no folder lists any more. Names and folders can't be recovered this way.

Free space is treated as one long stream with the used parts left out, so a file that was stored around another
file reads as if it were in one piece. Files always begin at the start of a cluster.
"""
import io
import re
import struct
import zipfile
from bisect import bisect_right
from dataclasses import dataclass

from .checks import CHECK, DAMAGED, OK, Result, check, check_pdf, ole_streams, pdf_ends, sniff, zip_end
from .source import Content

STEP = 4 << 20
WINDOWS = [1 << 20, 4 << 20, 16 << 20, 64 << 20, 256 << 20]
HEADS = {b'\xff\xd8', b'\x89P', b'GI', b'BM', b'II', b'MM', b'RI', b'%P', b'PK', b'\xd0\xcf'}
GROUP_KINDS = {'pictures': {'jpg', 'png', 'gif', 'bmp', 'tiff', 'webp', 'heic'}, 'pdf': {'pdf'},
               'word': {'zip', 'ole'}, 'excel': {'zip', 'ole'}, 'powerpoint': {'zip', 'ole'}}
WEAK = {'bmp', 'tiff', 'heic', 'zip', 'ole'}  # when damaged, too likely to be a chance match


@dataclass
class Found:
    result: Result
    pieces: list
    size: int
    when: str = ''


class FreeSpace:
    """All free clusters of a volume, joined together."""

    def __init__(self, vol):
        self.vol = vol
        self.at, self.start = [], []  # position in the stream and first cluster of each free run
        n, inside = 0, False
        for c in range(2, vol.count + 2):
            if vol.is_free(c):
                if not inside:
                    self.at.append(n)
                    self.start.append(c)
                    inside = True
                n += 1
            else:
                inside = False
        self.count = n
        self.size = n * vol.cluster

    def pieces(self, off, n):
        """(offset on the volume, length) for a part of the stream."""
        cl, out = self.vol.cluster, []
        n = min(n, self.size - off)
        k = bisect_right(self.at, off // cl) - 1
        while n > 0:
            end = (self.at[k + 1] if k + 1 < len(self.at) else self.count) * cl
            take = min(n, end - off)
            out.append((self.vol.offset(self.start[k]) + off - self.at[k] * cl, take))
            off, n, k = off + take, n - take, k + 1
        return out

    def read(self, off, n):
        return b''.join(self.vol.src.read(o, ln).ljust(ln, b'\0') for o, ln in self.pieces(off, n))


def search(vol, groups, known=None, stopped=lambda: False, report=lambda done, total: None):
    """Yield Found for every file in free space. `known` maps places on the volume to sizes of files already listed."""
    kinds = set().union(*(GROUP_KINDS.get(g, set()) for g in groups))
    known = known or {}
    free = FreeSpace(vol)
    cl, pos = vol.cluster, 0
    while kinds and pos < free.size and not stopped():
        report(pos, free.size)
        base, buf = pos, free.read(pos, max(STEP, cl))
        pos += len(buf)
        i = 0
        while i < len(buf):
            two = buf[i:i + 2]
            if two not in HEADS and not (two == b'\0\0' and buf[i + 4:i + 8] == b'ftyp'):
                i += cl
                continue
            kind = sniff(buf[i:i + 64])
            if kind not in kinds:
                i += cl
                continue
            if stopped():
                return
            here = base + i
            place = free.pieces(here, 1)[0][0]
            found, size = None, known.get(place, 0)
            if not size:
                found = _carve(free, here, kind, stopped)
                if found and found.result.state in (OK, CHECK):
                    size = found.size
            if found:
                yield found
            i += max(1, -(-size // cl)) * cl
        pos = max(pos, base + i)
    report(free.size, free.size)


def _carve(free, off, kind, stopped):
    cl = free.vol.cluster
    b, end, last = b'', None, False
    for window in WINDOWS:
        if stopped():
            return None
        b += free.read(off + len(b), window - len(b))
        last = window == WINDOWS[-1] or off + len(b) >= free.size
        if kind in ('pdf', 'zip'):
            # The next file of the same kind marks the furthest this one can reach.
            for k in range(cl, len(b), cl):
                if b[k:k + 2] in (b'%P', b'PK') and sniff(b[k:k + 64]) == kind and (kind == 'pdf' or b'[Content_Types]' in b[k:k + 64]):
                    b, last = b[:k], True
                    break
        end = _end(kind, b, last)
        if end is not None or last:
            break
    if not end:
        return None
    b = b[:end]
    r = check(b)
    content = Content(free.pieces(off, end), free.vol.src)
    if r.state not in (OK, CHECK, DAMAGED) or r.kind == 'ole' or (r.state == DAMAGED and (kind in WEAK or end < 2048)):
        return None
    if content.unreadable():
        r = Result(DAMAGED, 'The drive could not read part of it.', r.kind, r.end)
    return Found(r, content.pieces, end, _date(b, r.kind))


def _end(kind, b, last):
    """Where the file that starts `b` ends. None: read more. 0: not a file worth listing."""
    if kind == 'pdf':
        ends = pdf_ends(b)
        for e in reversed(ends[-20:]):
            if check_pdf(b[:e]).state != DAMAGED:
                return e
        if not last:
            return None
        return ends[-1] if ends else b.rfind(b'endobj') + 6 if b'endobj' in b else 0
    if kind == 'zip':
        return zip_end(b) or (0 if last else None)
    if kind == 'ole':
        try:
            return ole_streams(b)[1]
        except (ValueError, struct.error, IndexError):
            most = (struct.unpack_from('<I', b, 44)[0] * 1024 + 1) * 4096 if len(b) > 512 else 0
            return 0 if last or len(b) >= most else None
    r = check(b)
    if r.state == DAMAGED:
        if r.reason.startswith('The end') and not last:
            return None
        return min(r.end, len(b))
    return r.end


_EXIF = re.compile(rb'((?:19|20)\d\d):(\d\d):(\d\d) (\d\d):(\d\d):\d\d\0')
_PDF = re.compile(rb'/(?:ModDate|CreationDate)\s*\(D:((?:19|20)\d\d)(\d\d)(\d\d)(\d\d)?(\d\d)?')
_CORE = re.compile(rb'<dcterms:modified[^>]*>(\d{4})-(\d\d)-(\d\d)T(\d\d):(\d\d)')


def _date(b, kind):
    """The date stored inside the file, which helps to recognise it without a name."""
    m = None
    if kind in ('jpg', 'tiff', 'heic'):
        m = _EXIF.search(b, 0, 1 << 17)
    elif kind == 'pdf':
        m = _PDF.search(b)
    elif kind in ('docx', 'xlsx', 'pptx'):
        try:
            with zipfile.ZipFile(io.BytesIO(b)) as z:
                m = _CORE.search(z.read('docProps/core.xml'))
        except Exception:  # no date inside, or damaged: the file is listed without one
            m = None
    if not m:
        return ''
    y, mo, d, h, mi = (int(v or 0) for v in m.groups())
    return f'{y}-{mo:02}-{d:02} {h:02}:{mi:02}' if 1 <= mo <= 12 and 1 <= d <= 31 and h < 24 and mi < 60 else ''
