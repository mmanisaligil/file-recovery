"""FAT32 reader: walks the folders and yields deleted entries. Grew out of docs/seed/fatscan.py."""
import struct
import sys
from array import array

from .source import SourceError
from .volume import Entry, Volume, identify, in_folder

BAD_CHARS = set('"*/:<>?\\|')
MAX_DEPTH = 64


def stamp(d, t):
    y, mo, day, h, mi = 1980 + (d >> 9), (d >> 5) & 15, d & 31, t >> 11, (t >> 5) & 63
    if not (1 <= mo <= 12 and 1 <= day <= 31 and h < 24 and mi < 60):
        return ''
    return f'{y}-{mo:02}-{day:02} {h:02}:{mi:02}'


def short_checksum(raw):
    s = 0
    for c in raw:
        s = ((s & 1) << 7 | s >> 1) + c & 255
    return s


def lost_first_byte(raw, checksum):
    """The erased first byte of a short name, solved from the checksum stored with its long name."""
    for c in range(0x20, 0x100):
        if short_checksum(bytes([c]) + raw[1:11]) == checksum:
            return c
    return None


def _oem(b):
    try:
        return b.decode('oem', 'replace')
    except LookupError:
        return b.decode('cp437')


class Fat32(Volume):
    kind = 'FAT32'

    def __init__(self, src, boot):
        self.src = src
        self.sector, spc = struct.unpack_from('<H', boot, 11)[0], boot[13]
        reserved, copies = struct.unpack_from('<H', boot, 14)[0], boot[16]
        total, fat_size = struct.unpack_from('<II', boot, 32)
        self.root = struct.unpack_from('<I', boot, 44)[0]
        self.identity = identify(boot)
        self.label = ''
        if self.sector not in (512, 1024, 2048, 4096) or not spc or spc & (spc - 1) or not fat_size or not copies:
            raise SourceError('broken', 'The drive\'s format information is damaged.')
        self.cluster = self.sector * spc
        self.data = (reserved + copies * fat_size) * self.sector
        self.count = min((total - reserved - copies * fat_size) // spc, fat_size * self.sector // 4 - 2)
        if self.count < 1:
            raise SourceError('broken', 'The drive\'s format information is damaged.')
        raw = src.read(reserved * self.sector, (self.count + 2) * 4)
        if len(raw) != (self.count + 2) * 4:
            raise SourceError('broken', 'The drive\'s format information is damaged.')
        src.end = src.base + total * self.sector
        self.fat = array('I')
        self.fat.frombytes(raw)
        if sys.byteorder == 'big':
            self.fat.byteswap()
        self.empty = self.renamed = self.lost_folders = 0
        self.folder_seen = False

    def is_free(self, c):
        return not self.fat[c] & 0x0FFFFFFF

    def chain(self, c):
        out, seen = [], set()
        while self.valid_cluster(c) and c not in seen:
            seen.add(c)
            out.append(c)
            c = self.fat[c] & 0x0FFFFFFF
        return out

    def entries(self, wanted=(), stopped=lambda: False):
        """Yield deleted files under the folder `wanted`. Yields None between folders so callers can report."""
        live, found = set(), []
        # (path, clusters, folder is deleted, first cluster)
        todo, visited = [([], self.chain(self.root), False, self.root)], {self.root}
        while todo:
            if stopped():
                return
            path, clusters, dead, home = todo.pop()
            if wanted and in_folder(path, wanted):
                self.folder_seen = True
            for rec in self._parse(clusters, dead):
                name, is_dir, gone, hi, lo, size, when, facts = rec
                sub = path + [name]
                first = hi << 16 | lo
                if is_dir:
                    if gone:
                        near = in_folder(sub, wanted) or in_folder(wanted, sub)
                        c = self._deleted_folder(hi, lo)
                        if c and c not in visited and len(path) < MAX_DEPTH:
                            visited.add(c)
                            todo.append((sub, self._folder_run(c), True, c))
                        elif not c and near:
                            self.lost_folders += 1
                    elif first not in visited and self.valid_cluster(first) and len(path) < MAX_DEPTH:
                        visited.add(first)
                        todo.append((sub, self.chain(first), False, first))
                elif not gone:
                    live.add((lo, size))
                elif in_folder(path, wanted):
                    if size:
                        found.append((Entry(name, path, size, self._starts(hi, lo), when, home=home, facts=facts), lo))
                    else:
                        self.empty += 1
            yield None
        for e, lo in found:
            # Renaming or moving leaves the old entry behind, marked deleted, with the same place and size.
            if (lo, e.size) in live and any(self.valid_cluster(c) and not self.is_free(c) for c in e.starts):
                self.renamed += 1
            else:
                yield e

    def _starts(self, hi, lo):
        if hi:
            return [hi << 16 | lo]
        return [c for c in (h << 16 | lo for h in range((self.count + 1 >> 16) + 1)) if self.valid_cluster(c)]

    def _deleted_folder(self, hi, lo):
        """A folder's first record names its own cluster, which survives deletion and settles the location."""
        for c in self._starts(hi, lo):
            if self.is_free(c):
                b = self.src.read(self.offset(c), 64)
                if b[:11] == b'.          ' and b[32:43] == b'..         ':
                    own = struct.unpack_from('<H', b, 20)[0] << 16 | struct.unpack_from('<H', b, 26)[0]
                    if own == c:
                        return c
        return None

    def _folder_run(self, c):
        """Following clusters of a deleted folder, as long as they still look like folder records."""
        out = [c]
        while len(out) < 1024 and self.valid_cluster(c + 1) and self.is_free(c + 1):
            last = self.src.read(self.offset(c) + self.cluster - 32, 32)
            head = self.src.read(self.offset(c + 1), 64)
            if not last[0] or not self._plausible(last) or not self._plausible(head[:32]) or head[:1] == b'.':
                break
            c += 1
            out.append(c)
        return out

    @staticmethod
    def _plausible(e):
        if len(e) < 32 or not e[0]:
            return False
        if e[11] == 0x0F:
            return e[12] == 0 and e[26:28] == b'\0\0'
        return not e[11] & 0xC0 and all(c >= 0x20 for c in e[1:11]) and not set(map(chr, e[1:11])) & BAD_CHARS

    def _parse(self, clusters, dead):
        parts, past_end = [], False
        buf = b''.join(self.src.read(self.offset(c), self.cluster) for c in clusters)
        for i in range(0, len(buf) - 31, 32):
            e = buf[i:i + 32]
            if e[0] == 0:
                past_end, parts = True, []
                continue
            if not self._plausible(e):
                parts = []
                continue
            gone = e[0] == 0xE5
            if past_end and not gone:  # stale records after the end marker: trust only deleted ones
                parts = []
                continue
            if e[11] == 0x0F:
                if parts and (parts[0][1] != e[13] or parts[0][2] != gone):
                    parts = []
                parts.insert(0, (e[1:11] + e[14:26] + e[28:32], e[13], gone))
                continue
            long_parts, parts = parts, []
            if e[11] & 0x08 or e[:11] in (b'.          ', b'..         '):
                if e[11] & 0x08 and not gone and not self.label:
                    self.label = _oem(e[:11]).strip()
                continue
            raw, name, facts = e[:11], '', {}
            if long_parts and long_parts[0][2] == gone:
                if gone:
                    c = lost_first_byte(raw, long_parts[0][1])
                    good = c is not None and chr(c) not in BAD_CHARS and not 0x61 <= c <= 0x7A
                    raw = bytes([c]) + raw[1:] if good else raw
                else:
                    good = short_checksum(raw) == long_parts[0][1]
                if good:
                    name = b''.join(p[0] for p in long_parts).decode('utf-16le', 'replace').split('\0')[0]
            if not name:
                if raw[0] == 0xE5:
                    raw = b'_' + raw[1:]
                    facts['first_letter_lost'] = True
                elif raw[0] == 0x05:
                    raw = b'\xe5' + raw[1:]
                base, ext = _oem(raw[:8]).rstrip(), _oem(raw[8:11]).rstrip()
                base = base.lower() if e[12] & 8 else base
                ext = ext.lower() if e[12] & 16 else ext
                name = base + ('.' + ext if ext else '')
            hi, lo = struct.unpack_from('<H', e, 20)[0] & 0x0FFF, struct.unpack_from('<H', e, 26)[0]
            tm, dt = struct.unpack_from('<HH', e, 22)
            size = struct.unpack_from('<I', e, 28)[0]
            yield name, bool(e[11] & 0x10), gone or dead, hi, lo, size, stamp(dt, tm), facts
