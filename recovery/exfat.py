"""exFAT reader. Layout: https://learn.microsoft.com/windows/win32/fileio/exfat-specification"""
import struct
import sys
from array import array

from .fat32 import MAX_DEPTH, stamp
from .source import SourceError
from .volume import Entry, Volume, identify, in_folder

NO_CHAIN = 2  # stream flag: the file is in one piece and the FAT is not used


def set_checksum(b):
    s = 0
    for i, c in enumerate(b):
        if i not in (2, 3):
            s = ((s & 1) << 15 | s >> 1) + c & 0xFFFF
    return s


class ExFat(Volume):
    kind = 'exFAT'

    def __init__(self, src, boot):
        self.src = src
        fat_off, _, heap, self.count, self.root = struct.unpack_from('<5I', boot, 80)
        ss, sc = boot[108], boot[109]
        if not 9 <= ss <= 12 or sc > 25 - ss or not self.count:
            raise SourceError('broken', 'The drive\'s format information is damaged.')
        self.sector, self.cluster = 1 << ss, 1 << ss + sc
        self.data = heap << ss
        self.identity = identify(boot)
        self.label = ''
        src.end = src.base + (struct.unpack_from('<Q', boot, 72)[0] << ss)
        self.fat = array('I')
        raw = src.read(fat_off << ss, (self.count + 2) * 4)
        if len(raw) != (self.count + 2) * 4 or not self.valid_cluster(self.root):
            raise SourceError('broken', 'The drive\'s format information is damaged.')
        self.fat.frombytes(raw)
        if sys.byteorder == 'big':
            self.fat.byteswap()
        self.bitmap = b''
        root = self._load(self.chain(self.root))
        for i in range(0, len(root), 32):
            if root[i] == 0x81 and not root[i + 1] & 1:
                first, size = struct.unpack_from('<IQ', root, i + 20)
                need = -(-size // self.cluster)
                clusters = self.chain(first)
                if len(clusters) < need:
                    clusters = range(first, first + need)
                self.bitmap = self._load(clusters)[:size]
            elif root[i] == 0x83:
                n = min(root[i + 1], 11)
                self.label = root[i + 2:i + 2 + n * 2].decode('utf-16le', 'replace')
        if len(self.bitmap) * 8 < self.count:
            raise SourceError('broken', 'The drive\'s record of used space is damaged.')
        self.empty = self.renamed = self.lost_folders = 0
        self.folder_seen = False

    def _load(self, clusters):
        return b''.join(self.src.read(self.offset(c), self.cluster) for c in clusters)

    def is_free(self, c):
        return not self.bitmap[c - 2 >> 3] >> (c - 2 & 7) & 1

    def chain(self, c):
        out, seen = [], set()
        while self.valid_cluster(c) and c not in seen:
            seen.add(c)
            out.append(c)
            c = self.fat[c]
        return out

    def old_chain(self, start, need):
        """Deleting on exFAT usually leaves the old chain in the FAT. Use it only if it fits exactly."""
        out, c = [], start
        while self.valid_cluster(c) and len(out) <= need:
            out.append(c)
            c = self.fat[c]
        return out if len(out) == need and c == 0xFFFFFFFF and len(set(out)) == need else None

    def entries(self, wanted=(), stopped=lambda: False):
        live, found, visited = set(), [], {self.root}
        todo = [([], self.chain(self.root), False, self.root)]
        while todo:
            if stopped():
                return
            path, clusters, dead, home = todo.pop()
            if wanted and in_folder(path, wanted):
                self.folder_seen = True
            for name, is_dir, gone, flags, first, size, valid, when, facts in self._parse(clusters):
                gone = gone or dead
                sub = path + [name]
                if is_dir:
                    if not self.valid_cluster(first) or first in visited or len(path) >= MAX_DEPTH:
                        continue
                    need = min(-(-size // self.cluster), 1 << 14) or 1
                    if flags & NO_CHAIN:
                        cl = [c for c in range(first, first + need) if self.valid_cluster(c)]
                    else:
                        cl = (self.old_chain(first, need) or [first]) if gone else self.chain(first)
                    if gone and not self.is_free(first):
                        if in_folder(sub, wanted) or in_folder(wanted, sub):
                            self.lost_folders += 1
                        continue
                    visited.add(first)
                    todo.append((sub, cl, gone, first))
                elif not gone:
                    live.add((first, size))
                elif in_folder(path, wanted):
                    if size:
                        found.append(Entry(name, path, size, [first], when, bool(flags & NO_CHAIN), valid, home, facts))
                    else:
                        self.empty += 1
            yield None
        for e in found:
            if (e.starts[0], e.size) in live:
                self.renamed += 1
            else:
                yield e

    def _parse(self, clusters):
        """Entry sets: one file record, one stream record, then the name. Deletion clears the top bit of each."""
        buf = self._load(clusters)
        i = 0
        while i + 96 <= len(buf):
            t = buf[i]
            if t & 0x7F != 0x05:
                i += 32
                continue
            gone, more = not t & 0x80, buf[i + 1]
            s = bytearray(buf[i:i + (more + 1) * 32])
            top = 0 if gone else 0x80
            n = s[35] if len(s) > 35 else 0
            names = -(-n // 15)
            if not (2 <= more <= 18 and n and names < more and len(s) == (more + 1) * 32 and s[32] == top | 0x40
                    and all(s[64 + k * 32] == top | 0x41 for k in range(names))):
                i += 32
                continue
            for k in range(0, len(s), 32):
                s[k] |= 0x80
            facts = {}
            if set_checksum(s) != struct.unpack_from('<H', s, 2)[0]:
                if gone:  # partly overwritten record: do not trust its location
                    i += 32
                    continue
                facts['record_checksum'] = 'wrong'
            name = b''.join(bytes(s[66 + k * 32:96 + k * 32]) for k in range(names))[:n * 2]
            valid = struct.unpack_from('<Q', s, 40)[0]
            first, size = struct.unpack_from('<IQ', s, 52)
            tm, dt = struct.unpack_from('<HH', s, 12)
            yield (name.decode('utf-16le', 'replace'), bool(s[4] & 0x10), gone, s[33], first, size,
                   min(valid, size), stamp(dt, tm), facts)
            i += (more + 1) * 32
