"""Is this really a complete file? Structure checks for each supported type.

Every check returns a Result. `ok` means the check read through the contents, `check` means the outline
is right but damage inside cannot be ruled out, `damaged` means something is missing or wrong.
"""
import io
import re
import struct
import zipfile
import zlib
from dataclasses import dataclass

OK, CHECK, DAMAGED, GONE = 'ok', 'check', 'damaged', 'gone'
RANK = {OK: 3, CHECK: 2, DAMAGED: 1, GONE: 0}
WIPED = bytes(4096)

GROUPS = {
    'pictures': 'jpg jpeg jpe png gif bmp dib tif tiff webp heic heif'.split(),
    'pdf': ['pdf'],
    'word': 'docx docm dotx doc dot rtf asd wbk odt'.split(),
    'excel': 'xlsx xlsm xlsb xltx xls xlt csv xlk ods'.split(),
    'powerpoint': 'pptx pptm ppsx ppt pps odp'.split(),
}
ALIASES = {'jpeg': 'jpg', 'jpe': 'jpg', 'dib': 'bmp', 'tif': 'tiff', 'heif': 'heic', 'mov': 'mp4', 'm4v': 'mp4',
           'm4a': 'mp4', '3gp': 'mp4', 'docm': 'docx', 'dotx': 'docx', 'xlsm': 'xlsx', 'xlsb': 'xlsx',
           'xltx': 'xlsx', 'pptm': 'pptx', 'ppsx': 'pptx', 'dot': 'doc', 'xlt': 'xls', 'pps': 'ppt'}
TEXT = set('txt csv md json xml html htm log ini py js css srt sql yaml yml tex'.split())
# What the first bytes may legitimately be for a given extension.
FAMILY = {
    **{k: {'jpg', 'png', 'gif', 'bmp', 'tiff', 'webp', 'heic'} for k in
       ('jpg', 'png', 'gif', 'bmp', 'tiff', 'webp', 'heic')},
    'pdf': {'pdf'}, 'mp4': {'mp4'}, 'rtf': {'rtf'},
    'docx': {'zip', 'ole'}, 'xlsx': {'zip', 'ole'}, 'pptx': {'zip', 'ole'}, 'zip': {'zip'},
    'odt': {'zip'}, 'ods': {'zip'}, 'odp': {'zip'},
    'doc': {'ole', 'zip', 'rtf'}, 'xls': {'ole', 'zip'}, 'ppt': {'ole', 'zip'},
    'asd': {'ole', 'zip', 'rtf'}, 'wbk': {'ole', 'zip', 'rtf'}, 'xlk': {'ole', 'zip'},
}
LABELS = {'jpg': 'JPEG picture', 'png': 'PNG picture', 'gif': 'GIF picture', 'bmp': 'BMP picture',
          'tiff': 'TIFF picture', 'webp': 'WebP picture', 'heic': 'HEIC picture', 'pdf': 'PDF',
          'docx': 'Word document', 'xlsx': 'Excel workbook', 'pptx': 'PowerPoint presentation',
          'doc': 'Word document (old format)', 'xls': 'Excel workbook (old format)',
          'ppt': 'PowerPoint presentation (old format)', 'zip': 'ZIP archive', 'mp4': 'Video or audio',
          'rtf': 'Rich text', 'ole': 'Old Office container', 'txt': 'Text'}


@dataclass
class Result:
    state: str
    reason: str
    kind: str = ''       # what the contents are, by content rather than by name
    end: int = 0         # where the structure ends
    strong: bool = False  # contents verified with checksums or full parsing
    other: bool = False   # probably a different file than the one asked for


def ext_of(name):
    return name.rsplit('.', 1)[1].lower() if '.' in name.lstrip('.') else ''


def group_of(ext):
    for g, exts in GROUPS.items():
        if ext in exts:
            return g
    return 'other'


def sniff(h):
    """The container type from the first bytes, or ''."""
    if h[:3] == b'\xff\xd8\xff' and len(h) > 3 and (0xC0 <= h[3] <= 0xEF or h[3] == 0xFE):
        return 'jpg'
    if h[:8] == b'\x89PNG\r\n\x1a\n':
        return 'png'
    if h[:6] in (b'GIF87a', b'GIF89a'):
        return 'gif'
    if h[:2] == b'BM' and len(h) >= 30 and h[6:10] == b'\0\0\0\0' and h[14] in (12, 40, 52, 56, 64, 108, 124) \
            and h[15:18] == b'\0\0\0':
        return 'bmp'
    if h[:4] in (b'II*\0', b'MM\0*'):
        return 'tiff'
    if h[:4] == b'RIFF' and h[8:12] == b'WEBP':
        return 'webp'
    if h[4:8] == b'ftyp':
        return 'heic' if h[8:12] in (b'heic', b'heix', b'heim', b'heis', b'hevc', b'hevx', b'mif1', b'msf1') else 'mp4'
    if h[:5] == b'%PDF-':
        return 'pdf'
    if h[:4] == b'PK\3\4':
        return 'zip'
    if h[:8] == b'\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1':
        return 'ole'
    if h[:5] == b'{\\rtf':
        return 'rtf'
    return ''


def check(b, ext=''):
    """Check bytes `b`. `ext` only decides how files without a recognisable header are treated."""
    if not b:
        return Result(GONE, 'The file is empty.')
    if b.count(0) == len(b):
        return Result(GONE, 'Its space is blank. The contents were wiped.')
    kind = sniff(b[:64])
    if not kind and b[:1024].find(b'%PDF-') >= 0:
        kind = 'pdf'
    want = ALIASES.get(ext, ext)
    fam = FAMILY.get(want)
    if kind:
        try:
            return CHECKS[kind](b)
        except (struct.error, IndexError, ValueError, OverflowError, RecursionError, MemoryError):
            return Result(DAMAGED, 'Its structure is broken part-way through.', kind)
    if fam and not (want in ('xls', 'doc') and _is_text(b)):
        return Result(GONE, 'Other or damaged data is where the beginning of this file should be.')
    if ext in TEXT or fam:
        if _is_text(b):
            return Result(CHECK if b'\0' * 64 in b else OK, 'Reads as plain text from start to end.', 'txt', len(b))
        return Result(DAMAGED, 'Parts of it are not readable text.', 'txt', len(b))
    if WIPED in b:
        return Result(CHECK, 'This file type can\'t be checked, and part of it is blank.', '', len(b))
    return Result(CHECK, 'This file type can\'t be checked automatically.', '', len(b))


def _is_text(b):
    if b[:2] in (b'\xff\xfe', b'\xfe\xff'):
        try:
            b.decode('utf-16')
            return True
        except UnicodeDecodeError:
            return False
    # Control characters do not appear in text. Bytes above 0x7F may be UTF-8 or a Windows code page.
    if len(b.translate(None, bytes(c for c in range(32) if c not in (9, 10, 12, 13)))) != len(b):
        return False
    try:
        b.decode('utf-8')
        return True
    except UnicodeDecodeError:
        return sum(1 for c in b[:65536] if c > 127) < min(len(b), 65536) * 0.3


def _tail(b, end):
    """True when nothing but padding follows the structure."""
    return not b[end:end + (1 << 16)].strip(b'\0\r\n\t ')


# --- pictures ---------------------------------------------------------------------------------------------------

_JPG_STOP = re.compile(rb'\xff[^\x00\xff]', re.S)


def check_jpg(b, start=0, stop=None):
    n = len(b) if stop is None else stop
    p, sof, scans, restart, blank = start + 2, False, 0, 0, False

    def bad(why):
        return Result(DAMAGED, why, 'jpg', p)

    while True:
        if p + 2 > n:
            return bad('The end of the picture is missing.')
        if b[p] != 0xFF:
            return bad('The picture data breaks off part-way through.')
        m = b[p + 1]
        if m == 0xFF:
            p += 1
            continue
        if m == 0xD9:
            if not (sof and scans):
                return bad('The picture data is missing.')
            if blank:
                return Result(CHECK, 'The picture has a beginning and an end, but part of it is blank.', 'jpg', p + 2)
            return Result(OK, 'The picture data was read through to its end.', 'jpg', p + 2)
        if m == 0x01:
            p += 2
            continue
        if m < 0xC0 or 0xD0 <= m <= 0xD8 or p + 4 > n:
            return bad('The picture data breaks off part-way through.')
        ln = struct.unpack_from('>H', b, p + 2)[0]
        if ln < 2 or p + 2 + ln > n:
            return bad('The picture data breaks off part-way through.')
        if 0xC0 <= m <= 0xCF and m not in (0xC4, 0xC8, 0xCC):
            sof = b[p + 7] > 0 or b[p + 8] > 0
        if m == 0xDD:
            restart = struct.unpack_from('>H', b, p + 4)[0]
        p += 2 + ln
        if m == 0xDA:
            if not sof:
                return bad('The picture data is missing.')
            scans, q, expect = scans + 1, p, 0
            while True:
                hit = _JPG_STOP.search(b, q, n)
                if not hit:
                    p = n
                    return bad('The end of the picture is missing.')
                q = hit.start()
                r = b[q + 1]
                if 0xD0 <= r <= 0xD7:
                    if not restart or r - 0xD0 != expect:
                        p = q
                        return bad('Data from something else is mixed into the picture.')
                    expect = (expect + 1) % 8
                    q += 2
                    continue
                break
            blank = blank or b.find(WIPED, p, q) >= 0
            p = q


def check_png(b):
    p, data = 8, False
    while p + 12 <= len(b):
        ln, typ = struct.unpack_from('>I4s', b, p)
        end = p + 12 + ln
        if end > len(b):
            return Result(DAMAGED, 'The end of the picture is missing.', 'png', p)
        if zlib.crc32(b[p + 4:end - 4]) != struct.unpack_from('>I', b, end - 4)[0]:
            return Result(DAMAGED, 'Part of the picture data is wrong.', 'png', p)
        data = data or typ == b'IDAT'
        p = end
        if typ == b'IEND':
            if not data:
                break
            return Result(OK, 'Every part of the picture passed its checksum.', 'png', p, True)
    return Result(DAMAGED, 'The end of the picture is missing.', 'png', p)


def check_gif(b):
    flags = b[10]
    p = 13 + (3 << ((flags & 7) + 1) if flags & 0x80 else 0)
    frames = 0

    def blocks(p):
        while b[p]:
            p += b[p] + 1
        return p + 1

    try:
        while True:
            t = b[p]
            if t == 0x3B:
                if not frames:
                    return Result(DAMAGED, 'The picture data is missing.', 'gif', p)
                return Result(OK, 'The picture data was read through to its end.', 'gif', p + 1)
            if t == 0x21:
                p = blocks(p + 2)
            elif t == 0x2C:
                f = b[p + 9]
                p += 10 + (3 << ((f & 7) + 1) if f & 0x80 else 0)
                p = blocks(p + 1)
                frames += 1
            else:
                return Result(DAMAGED, 'The picture data breaks off part-way through.', 'gif', p)
    except IndexError:
        return Result(DAMAGED, 'The end of the picture is missing.', 'gif', len(b))


INSIDE = 'The outline is complete, but damage inside the picture can\'t be ruled out.'


def _outline(b, kind, end, why=INSIDE):
    if end > len(b):
        return Result(DAMAGED, 'The end of the file is missing.', kind, len(b))
    return Result(CHECK, why if b.find(WIPED, 0, end) < 0 else 'The outline is complete, but part of it is blank.',
                  kind, end)


def check_bmp(b):
    size, _, off = struct.unpack_from('<III', b, 2)
    if b[14] != 12:
        w, h, planes, bits, comp = struct.unpack_from('<iiHHI', b, 18)
        if planes != 1 or bits not in (1, 4, 8, 16, 24, 32) or not 0 < w < 100000 or not 0 < abs(h) < 100000:
            return Result(DAMAGED, 'The picture header is broken.', 'bmp')
        if comp in (0, 3):
            size = max(size, off + (w * bits + 31) // 32 * 4 * abs(h))
    if size < 54:
        return Result(DAMAGED, 'The picture header is broken.', 'bmp')
    return _outline(b, 'bmp', size)


def check_webp(b):
    end = struct.unpack_from('<I', b, 4)[0] + 8
    p, image = 12, False
    while p + 8 <= min(end, len(b)):
        typ, ln = struct.unpack_from('<4sI', b, p)
        if typ not in (b'VP8 ', b'VP8L', b'VP8X', b'ALPH', b'ANIM', b'ANMF', b'ICCP', b'EXIF', b'XMP '):
            return Result(DAMAGED, 'The picture data breaks off part-way through.', 'webp', p)
        image = image or typ in (b'VP8 ', b'VP8L', b'ANMF')
        p += 8 + ln + (ln & 1)
    if end > len(b) or p > end + 1 or not image:
        return Result(DAMAGED, 'The end of the picture is missing.', 'webp', min(end, len(b)))
    return _outline(b, 'webp', end)


def check_tiff(b):
    e = '<' if b[:1] == b'I' else '>'
    size = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 6: 1, 7: 1, 8: 2, 9: 4, 10: 8, 11: 4, 12: 8, 13: 4}
    end, seen, image = 8, set(), False
    todo = [struct.unpack_from(e + 'I', b, 4)[0]]
    while todo:
        p = todo.pop()
        if not p or p in seen:
            continue
        seen.add(p)
        if p + 2 > len(b) or len(seen) > 5000:
            return Result(DAMAGED, 'The end of the picture is missing.', 'tiff', len(b))
        count = struct.unpack_from(e + 'H', b, p)[0]
        last = p + 2 + count * 12
        if not 0 < count < 1000 or last + 4 > len(b):
            return Result(DAMAGED, 'The picture\'s index is broken or missing.', 'tiff', min(p, len(b)))
        tags = {}
        for i in range(count):
            q = p + 2 + i * 12
            tag, typ, cnt = struct.unpack_from(e + 'HHI', b, q)
            if typ not in size:
                continue
            ln = size[typ] * cnt
            at = q + 8 if ln <= 4 else struct.unpack_from(e + 'I', b, q + 8)[0]
            end = max(end, at + ln, last + 4)
            if at + ln > len(b):
                return Result(DAMAGED, 'The end of the picture is missing.', 'tiff', len(b))
            if tag in (273, 279, 324, 325, 330, 513, 514) and typ in (3, 4, 13):
                tags[tag] = struct.unpack_from(e + str(cnt) + ('H' if typ == 3 else 'I'), b, at)
        for offs, lens in ((273, 279), (324, 325), (513, 514)):
            for o, n in zip(tags.get(offs, ()), tags.get(lens, ())):
                end, image = max(end, o + n), True
        todo += tags.get(330, ())
        todo.append(struct.unpack_from(e + 'I', b, last)[0])
    if not image:
        return Result(DAMAGED, 'The picture data is missing.', 'tiff', end)
    return _outline(b, 'tiff', end)


def _check_boxes(b, kind, need, why):
    p, seen = 0, set()
    while p + 8 <= len(b):
        ln, typ = struct.unpack_from('>I4s', b, p)
        if not re.fullmatch(rb'[\x20-\x7e\xa9]{4}', typ):
            break
        if ln == 1:
            ln = struct.unpack_from('>Q', b, p + 8)[0]
        elif ln == 0:
            ln = len(b) - p
        if ln < 8:
            break
        seen.add(typ)
        if p + ln > len(b):
            return Result(DAMAGED, 'The end of the file is missing.', kind, len(b))
        p += ln
    if not need <= seen:
        return Result(DAMAGED, 'Parts of the file are missing.', kind, p)
    return _outline(b, kind, p, why)


def check_heic(b):
    return _check_boxes(b, 'heic', {b'ftyp', b'meta', b'mdat'}, INSIDE)


def check_mp4(b):
    return _check_boxes(b, 'mp4', {b'ftyp', b'moov', b'mdat'},
                        'The outline is complete, but damage inside the recording can\'t be ruled out.')


# --- Office -----------------------------------------------------------------------------------------------------

def zip_kind(names):
    s = set(names)
    if '[Content_Types].xml' in s:
        for part, kind in (('word/document', 'docx'), ('xl/workbook', 'xlsx'), ('ppt/presentation', 'pptx')):
            if any(n.startswith(part + '.') for n in s):
                return kind
    return 'zip'


def zip_end(b):
    """End of the first complete archive that starts at 0, or None."""
    p = b.find(b'PK\5\6')
    while p >= 0:
        if p + 22 <= len(b):
            size, off, note = struct.unpack_from('<IIH', b, p + 12)
            # A 64-bit archive puts its own end records between the directory and this one.
            if off + size == p or b[p - 20:p - 16] == b'PK\6\7':
                return p + 22 + note
        p = b.find(b'PK\5\6', p + 1)
    return None


def check_zip(b):
    end = zip_end(b)
    if end is None or end > len(b):
        text = b[:1 << 20]
        kind = 'docx' if b'word/' in text else 'xlsx' if b'xl/' in text else 'pptx' if b'ppt/' in text else 'zip'
        return Result(DAMAGED, 'The end of the file is missing.', kind, len(b))
    kind = 'zip'
    try:
        with zipfile.ZipFile(io.BytesIO(b[:end])) as z:
            kind = zip_kind(z.namelist())
            if any(i.flag_bits & 1 for i in z.infolist()):
                return Result(CHECK, 'It is password protected, so the inside can\'t be checked.', kind, end)
            broken = z.testzip()
    except NotImplementedError:
        return Result(CHECK, 'It uses a compression this tool can\'t check.', kind, end)
    except (zipfile.BadZipFile, zlib.error, EOFError, OSError, RuntimeError, ValueError):
        broken = True
    if broken:
        return Result(DAMAGED, 'Part of the contents is wrong or missing.', kind, end)
    return Result(OK, 'Every part inside the file passed its checksum.', kind, end, True)


def ole_streams(b):
    """(streams {name: (start, size)}, end of file) of an OLE container. Raises ValueError when broken."""
    shift = struct.unpack_from('<H', b, 30)[0]
    if b[28:30] != b'\xfe\xff' or shift not in (9, 12):
        raise ValueError
    ss = 1 << shift
    nfat, first_dir = struct.unpack_from('<I', b, 44)[0], struct.unpack_from('<I', b, 48)[0]
    cutoff, first_mini, _, difat, ndifat = struct.unpack_from('<5I', b, 56)
    sectors = [s for s in struct.unpack_from('<109I', b, 76) if s < 0xFFFFFFFC]
    while difat < 0xFFFFFFFC and ndifat:
        row = struct.unpack_from('<%dI' % (ss // 4), b, (difat + 1) * ss)
        sectors += [s for s in row[:-1] if s < 0xFFFFFFFC]
        difat, ndifat = row[-1], ndifat - 1
    if not sectors or len(sectors) != nfat:
        raise ValueError
    fat = []
    for s in sectors:
        fat += struct.unpack_from('<%dI' % (ss // 4), b, (s + 1) * ss)
    used = max((i for i, v in enumerate(fat) if v != 0xFFFFFFFF), default=0)

    def chain(s):
        out = []
        while s < 0xFFFFFFFC:
            if s >= len(fat) or len(out) > len(fat):
                raise ValueError
            out.append(s)
            s = fat[s]
        if s != 0xFFFFFFFE:
            raise ValueError
        return out

    raw = b''.join(b[(s + 1) * ss:(s + 2) * ss] for s in chain(first_dir))
    streams = {}
    for i in range(0, len(raw) - 127, 128):
        n, typ = struct.unpack_from('<HB', raw, i + 64)
        if typ not in (1, 2, 5) or not 2 <= n <= 64:
            continue
        name = raw[i:i + n - 2].decode('utf-16le', 'replace')
        start, size = struct.unpack_from('<IQ', raw, i + 116)
        size &= 0xFFFFFFFF if shift == 9 else 0xFFFFFFFFFFFFFFFF
        streams.setdefault(name, (start, size))
        if typ == 5 or (typ == 2 and size >= cutoff):
            if size and len(chain(start)) * ss < size:
                raise ValueError
    if first_mini < 0xFFFFFFFC:
        chain(first_mini)
    if 'Root Entry' not in streams and 'R' not in streams:
        raise ValueError
    return streams, (used + 2) * ss


def check_ole(b):
    kind = 'ole'
    names = b[:len(b)]
    for mark, k in (('WordDocument', 'doc'), ('Workbook', 'xls'), ('PowerPoint Document', 'ppt'), ('Book', 'xls')):
        if (mark + '\0').encode('utf-16le') in names:
            kind = k
            break
    try:
        streams, end = ole_streams(b)
    except (ValueError, struct.error):
        return Result(DAMAGED, 'Its internal index is broken or missing.', kind, len(b))
    if 'EncryptedPackage' in streams:
        return Result(CHECK, 'It is password protected, so the inside can\'t be checked.', 'ole', end)
    # Writers may leave out the unused tail of the last sector.
    if end - (1 << struct.unpack_from('<H', b, 30)[0]) >= len(b):
        return Result(DAMAGED, 'The end of the file is missing.', kind, len(b))
    return _outline(b, kind, min(end, len(b)),
                    'The outline is complete, but this old format has no way to rule out damage inside.')


def check_rtf(b):
    end = b.rstrip(b'\0\r\n ').rfind(b'}') + 1
    if b.count(b'{') != b.count(b'}') and abs(b.count(b'{') - b.count(b'}')) > b.count(b'\\{') + b.count(b'\\}'):
        return Result(DAMAGED, 'The end of the document is missing.', 'rtf', len(b))
    return _outline(b, 'rtf', end, 'It has a beginning and an end, but damage inside can\'t be ruled out.')


# --- PDF --------------------------------------------------------------------------------------------------------

_OBJ = re.compile(rb'\s*(\d+)\s+(\d+)\s+obj\b')
_STREAM = re.compile(rb'stream\r?\n')
_FILTER = re.compile(rb'/Filter\s*(?:\[\s*)?/(\w+)')
_LENGTH = re.compile(rb'/Length\s+(\d+)(\s+\d+\s+R)?')
_INT = {k: re.compile(rb'/' + k + rb'\s+(\d+)') for k in (b'Prev', b'XRefStm', b'Size')}


class _Broken(Exception):
    pass


def _inflate(data, limit=1 << 29):
    d = zlib.decompressobj()
    out, total = [], 0
    while data and not d.eof:
        part = d.decompress(data, 1 << 22)
        total += len(part)
        if total <= 1 << 24:
            out.append(part)
        if total > limit:
            return b''.join(out)
        data = d.unconsumed_tail
        if not part and not data:
            break
    if not d.eof:
        raise zlib.error('cut short')
    return b''.join(out)


def _pdf_xref(b, base, start):
    """All object offsets, following the chain of cross-reference sections."""
    where, seen, todo, locked = {}, set(), [start], False
    while todo:
        x = todo.pop()
        if x in seen:
            continue
        seen.add(x)
        p = base + x
        if p >= len(b) or len(seen) > 2000:
            raise _Broken
        if b[p:p + 24].lstrip().startswith(b'xref'):
            p = b.index(b'xref', p) + 4
            while True:
                m = re.compile(rb'\s*(\d+)[ \t]+(\d+)\s*').match(b, p)
                if not m:
                    break
                first, count = int(m[1]), int(m[2])
                p = m.end()
                for i in range(count):
                    row = b[p:p + 20]
                    if not re.match(rb'\d{10} \d{5} [nf]', row):
                        raise _Broken
                    if row[17:18] == b'n':
                        where.setdefault(first + i, int(row[:10]))
                    else:
                        where.setdefault(first + i, None)
                    p += 20 if row[18:20] in (b'\r\n', b' \n', b' \r') else 19
            t = b.find(b'trailer', p, p + 64)
            if t < 0:
                raise _Broken
            head = b[t:b.find(b'startxref', t) if b.find(b'startxref', t) > 0 else t + 4096]
        else:
            m = _OBJ.match(b, p)
            s = _STREAM.search(b, p, p + 65536)
            if not m or not s:
                raise _Broken
            head = b[m.end():s.start()]
            ln = _LENGTH.search(head)
            if not ln or ln[2]:
                raise _Broken
            raw = b[s.end():s.end() + int(ln[1])]
            if b'/FlateDecode' in head:
                try:
                    raw = _inflate(raw)
                except zlib.error:
                    raise _Broken
            w = re.search(rb'/W\s*\[\s*(\d+)\s+(\d+)\s+(\d+)', head)
            if not w:
                raise _Broken
            w = [int(v) for v in w.groups()]
            size = sum(w)
            pred = re.search(rb'/Predictor\s+(\d+)', head)
            if pred and int(pred[1]) >= 10:
                rows, prev = [], bytes(size)
                for i in range(0, len(raw) - size, size + 1):
                    if raw[i] not in (0, 2):
                        raise _Broken
                    row = raw[i + 1:i + 1 + size]
                    prev = bytes((c + d) & 255 for c, d in zip(row, prev)) if raw[i] == 2 else row
                    rows.append(prev)
                raw = b''.join(rows)
            sz = _INT[b'Size'].search(head)
            idx = re.search(rb'/Index\s*\[([\d\s]+)\]', head)
            pairs = [int(v) for v in idx[1].split()] if idx else [0, int(sz[1]) if sz else 0]
            i = 0
            for first, count in zip(pairs[::2], pairs[1::2]):
                for k in range(count):
                    row = raw[i:i + size]
                    if len(row) < size:
                        raise _Broken
                    i += size
                    typ = int.from_bytes(row[:w[0]]) if w[0] else 1
                    where.setdefault(first + k, int.from_bytes(row[w[0]:w[0] + w[1]]) if typ == 1 else None)
        locked = locked or b'/Encrypt' in head
        if b'/Root' not in head and len(seen) == 1:
            raise _Broken
        for key in (b'Prev', b'XRefStm'):
            m = _INT[key].search(head)
            if m:
                todo.append(int(m[1]))
    return where, locked


def pdf_ends(b):
    """End offsets of every %%EOF that follows a startxref."""
    return [m.end() for m in re.finditer(rb'startxref\s+\d+\s+%%EOF(?:\r\n|\r|\n)?', b)]


def check_pdf(b):
    base = b[:1024].find(b'%PDF-')
    ends = pdf_ends(b)
    if not ends:
        return Result(DAMAGED, 'The end of the document is missing.', 'pdf', len(b))
    end = ends[-1]
    if not _tail(b, end) and len(b) - end > 2048:
        return Result(DAMAGED, 'The end of the document is missing.', 'pdf', len(b))
    x = int(re.search(rb'startxref\s+(\d+)', b[max(0, end - 64):end])[1])
    try:
        where, locked = _pdf_xref(b, base, x)
    except (_Broken, ValueError, IndexError):
        return Result(DAMAGED, 'The document\'s index is broken, so some pages may be missing.', 'pdf', end)
    spots = {k: base + v for k, v in where.items() if v is not None}
    if not spots:
        return Result(DAMAGED, 'The document has no contents.', 'pdf', end)
    order = sorted(set(spots.values())) + [end]
    after = dict(zip(order, order[1:]))
    heads, wrong = {}, 0
    for num, p in spots.items():
        m = _OBJ.match(b, max(0, p - 2), p + 40) or _OBJ.match(b, p, p + 40)
        if m and int(m[1]) == num:
            heads[num] = (m.end(), after[p])
        else:
            wrong += 1
    if wrong:
        return Result(DAMAGED, f'{wrong} of {len(spots)} parts of the document are not where they should be.', 'pdf', end)
    unsure = ''
    for num, (p, limit) in heads.items():
        # The dictionary ends at the first "stream" or "endobj".
        s = _STREAM.search(b, p, min(limit, p + (1 << 20)))
        e = b.find(b'endobj', p, limit)
        if not s or 0 <= e < s.start():
            if e < 0:
                return Result(DAMAGED, 'Part of the document is wrong or missing.', 'pdf', end)
            continue
        head = b[p:s.start()]
        ln = _LENGTH.search(head)
        size = None
        if ln:
            size = int(ln[1])
            if ln[2]:
                ref = heads.get(size)
                m = re.match(rb'\s*(\d+)', b[ref[0]:ref[0] + 32]) if ref else None
                size = int(m[1]) if m else None
        if size is None or not b[s.end() + size:s.end() + size + 16].lstrip().startswith(b'endstream'):
            stop = b.find(b'endstream', s.end(), limit)
            if stop < 0:
                return Result(DAMAGED, 'Part of the document is wrong or missing.', 'pdf', end)
            size = stop - s.end()
        if locked:
            continue
        f = _FILTER.search(head)
        f = f[1] if f else b''
        if f in (b'FlateDecode', b'Fl'):
            try:
                _inflate(b[s.end():s.end() + size])
            except zlib.error:
                return Result(DAMAGED, 'Part of the document\'s contents is wrong.', 'pdf', end)
        elif f in (b'DCTDecode', b'DCT'):
            r = check_jpg(b, s.end(), s.end() + size)
            if r.state == DAMAGED:
                return Result(DAMAGED, 'A picture inside the document is damaged.', 'pdf', end)
            if r.state == CHECK:
                unsure = 'A picture inside the document has a blank part.'
        elif size > 4096:
            unsure = unsure or 'All parts are in place, but some pictures or fonts inside can\'t be checked.'
    if locked:
        return Result(CHECK, 'All parts are in place, but it is encrypted, so the inside can\'t be checked.', 'pdf', end)
    if unsure:
        return Result(CHECK, unsure, 'pdf', end)
    return Result(OK, 'All parts of the document are in place and readable.', 'pdf', end, True)


CHECKS = {'jpg': check_jpg, 'png': check_png, 'gif': check_gif, 'bmp': check_bmp, 'webp': check_webp,
          'tiff': check_tiff, 'heic': check_heic, 'mp4': check_mp4, 'zip': check_zip, 'ole': check_ole,
          'rtf': check_rtf, 'pdf': check_pdf}
