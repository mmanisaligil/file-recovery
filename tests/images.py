"""Builds FAT32 and exFAT images for the tests, and deletes files in them the way Windows does."""
import struct

STAMP = ((2026 - 1980) << 9 | 12 << 5 | 20, 14 << 11 | 30 << 5)  # 2026-12-20 14:30


def split(path):
    parts = path.strip('/').split('/')
    return parts[:-1], parts[-1]


class _Image:
    def _open(self, path, size):
        self.path = str(path)
        self.f = open(path, 'w+b')
        self.f.truncate(size)
        self.next = 0

    def put(self, off, data):
        self.f.seek(off)
        self.f.write(data)

    def get(self, off, n):
        self.f.seek(off)
        return self.f.read(n)

    def off(self, c):
        return self.data + (c - 2) * self.cluster

    def close(self):
        self.f.close()

    def need(self, n):
        return -(-n // self.cluster)

    def free_run(self, n, start=None):
        c = start or self.next
        while True:
            if all(self.is_free(k) for k in range(c, c + n)):
                self.next = max(self.next, c + n)
                return list(range(c, c + n))
            c += 1

    def store(self, clusters, data):
        for i, c in enumerate(clusters):
            self.put(self.off(c), data[i * self.cluster:(i + 1) * self.cluster])


class Fat32(_Image):
    def __init__(self, path, clusters=70000, spc=1, sector=512, label='TESTSTICK'):
        self.sector, self.cluster, self.count = sector, sector * spc, clusters
        fat = -(-(clusters + 2) * 4 // sector)
        total = 32 + 2 * fat + clusters * spc
        self._open(path, total * sector)
        self.fat, self.fat_size, self.data = 32 * sector, fat * sector, (32 + 2 * fat) * sector
        b = bytearray(512)
        b[0:11] = b'\xeb\x58\x90MSDOS5.0'
        struct.pack_into('<HBHB', b, 11, sector, spc, 32, 2)
        struct.pack_into('<BHHH', b, 21, 0xF8, 0, 63, 255)
        struct.pack_into('<IIHHIHH', b, 32, total, fat, 0, 0, 2, 1, 6)
        b[66], b[82:90], b[510:512] = 0x29, b'FAT32   ', b'\x55\xaa'
        b[67:71], b[71:82] = b'\x12\x34\x56\x78', label.encode().ljust(11)
        self.put(0, b)
        self.set(0, 0x0FFFFFF8), self.set(1, 0x0FFFFFFF), self.set(2, 0x0FFFFFFF)
        self.put(self.off(2), label.encode().ljust(11) + b'\x08' + bytes(20))
        self.next = 3
        self.shorts = 0

    def set(self, c, v):
        for k in (0, 1):
            self.put(self.fat + k * self.fat_size + c * 4, struct.pack('<I', v))

    def entry(self, c):
        return struct.unpack('<I', self.get(self.fat + c * 4, 4))[0]

    def is_free(self, c):
        return self.entry(c) == 0

    def chain(self, c):
        out = []
        while 2 <= c < 0x0FFFFFF0:
            out.append(c)
            c = self.entry(c)
        return out

    def link(self, clusters):
        for a, b in zip(clusters, clusters[1:] + [0x0FFFFFFF]):
            self.set(a, b)

    def slots(self, first):
        for c in self.chain(first):
            for i in range(0, self.cluster, 32):
                yield self.off(c) + i

    def folder(self, parts):
        c = 2
        for p in parts:
            c = self.find(c, p)[1]
        return c

    def find(self, first, name):
        """(offsets of all records, first cluster) of a live entry."""
        long, run = b'', []
        for o in self.slots(first):
            e = self.get(o, 32)
            if e[0] == 0:
                break
            if e[0] == 0xE5:
                long, run = b'', []
            elif e[11] == 0x0F:
                long, run = e[1:11] + e[14:26] + e[28:32] + long, run + [o]
            else:
                got = long.decode('utf-16le').split('\0')[0] or \
                    (e[:8].decode().rstrip() + '.' + e[8:11].decode().rstrip()).rstrip('.')
                if got == name:
                    return run + [o], struct.unpack_from('<H', e, 20)[0] << 16 | struct.unpack_from('<H', e, 26)[0]
                long, run = b'', []
        raise KeyError(name)

    def add(self, path, first, size, attr):
        parts, name = split(path)
        home = self.folder(parts)
        base, _, ext = name.rpartition('.') if '.' in name else (name, '', '')
        plain = name.isascii() and name == name.upper() and len(base) <= 8 and len(ext) <= 3 and ' ' not in name
        recs = []
        if plain:
            short = base.encode().ljust(8) + ext.encode().ljust(3)
        else:
            self.shorts += 1
            keep = ''.join(ch for ch in base.upper() if ch.isascii() and ch.isalnum())[:4] or 'X'
            tail = ''.join(ch for ch in ext.upper() if ch.isascii() and ch.isalnum())[:3]
            short = f'{keep}~{self.shorts}'.encode().ljust(8) + tail.encode().ljust(3)
            s = 0
            for ch in short:
                s = ((s & 1) << 7 | s >> 1) + ch & 255
            u = name.encode('utf-16le')
            u += b'\0\0' if len(u) % 26 else b''
            u = u.ljust(-(-len(u) // 26) * 26, b'\xff')
            n = len(u) // 26
            for k in range(n, 0, -1):
                p = u[(k - 1) * 26:k * 26]
                recs.append(bytes([k | (0x40 if k == n else 0)]) + p[:10] + b'\x0f\0' + bytes([s]) + p[10:22]
                            + b'\0\0' + p[22:])
        d, t = STAMP
        recs.append(short + struct.pack('<BBBHHHHHHHI', attr, 0, 0, t, d, d, first >> 16, t, d, first & 0xFFFF, size))
        at, run = None, []
        for o in self.slots(home):
            run = run + [o] if self.get(o, 1) == b'\0' else []
            if len(run) == len(recs):
                at = run
                break
        if at is None:  # grow the folder by one cluster and fill the hole left at its end
            new = self.free_run(1)[0]
            last = self.chain(home)[-1]
            self.set(last, new), self.set(new, 0x0FFFFFFF)
            self.put(self.off(new), bytes(self.cluster))
            for o in run:
                self.put(o, b'\xe5' + bytes(31))
            return self.add(path, first, size, attr)
        for o, r in zip(at, recs):
            self.put(o, r)

    def write(self, path, data, clusters=None, start=None):
        cl = clusters or (self.free_run(self.need(len(data)), start) if data else [])
        self.link(cl)
        self.store(cl, data)
        self.add(path, cl[0] if cl else 0, len(data), 0x20)
        return cl

    def mkdir(self, path, start=None):
        parts, _ = split(path)
        up = self.folder(parts)
        c = self.free_run(1, start)[0]
        self.set(c, 0x0FFFFFFF)
        d, t = STAMP
        up = 0 if up == 2 else up
        dots = b''
        for n, k in ((b'.', c), (b'..', up)):
            dots += n.ljust(11) + struct.pack('<BBBHHHHHHHI', 0x10, 0, 0, t, d, d, k >> 16, t, d, k & 0xFFFF, 0)
        self.put(self.off(c), dots.ljust(self.cluster, b'\0'))
        self.add(path, c, 0, 0x10)
        return c

    def delete(self, path, keep_high=False):
        """First byte becomes E5, the high half of the cluster number is zeroed, the FAT chain is cleared."""
        parts, name = split(path)
        recs, first = self.find(self.folder(parts), name)
        for o in recs:
            self.put(o, b'\xe5')
        if not keep_high:
            self.put(recs[-1] + 20, b'\0\0')
        for c in self.chain(first):
            self.set(c, 0)

    def rename_away(self, path):
        """What a rename leaves behind: the old record deleted, the clusters still in use."""
        parts, name = split(path)
        recs, first = self.find(self.folder(parts), name)
        size = struct.unpack('<I', self.get(recs[-1] + 28, 4))[0]
        for o in recs:
            self.put(o, b'\xe5')
        self.put(recs[-1] + 20, b'\0\0')
        self.add(path + '.new', first, size, 0x20)


class ExFat(_Image):
    def __init__(self, path, clusters=4000, spc_shift=3, label='EXSTICK'):
        self.sector, self.cluster, self.count = 512, 512 << spc_shift, clusters
        fat = -(-(clusters + 2) * 4 // 512)
        heap = 128 + fat
        total = heap + (clusters << spc_shift)
        self._open(path, total * 512)
        self.fat, self.data = 128 * 512, heap * 512
        b = bytearray(512)
        b[0:11], b[510:512] = b'\xeb\x76\x90EXFAT   ', b'\x55\xaa'
        bm = self.need((clusters + 7) // 8)
        self.root = 2 + bm
        struct.pack_into('<QQIIIIII', b, 64, 0, total, 128, fat, heap, clusters, self.root, 0xCAFE1234)
        struct.pack_into('<HHBBBB', b, 104, 0x100, 0, 9, spc_shift, 1, 0x80)
        self.put(0, b)
        self.set(0, 0xFFFFFFF8), self.set(1, 0xFFFFFFFF)
        self.next = 2
        for cl in (list(range(2, 2 + bm)), [self.root]):
            self.link(cl)
            self.mark(cl, 1)
        name = label.encode('utf-16le')
        self.put(self.off(self.root), bytes([0x83, len(label)]) + name.ljust(30, b'\0')
                 + b'\x81' + bytes(19) + struct.pack('<IQ', 2, (clusters + 7) // 8))
        self.next = self.root + 1

    def set(self, c, v):
        self.put(self.fat + c * 4, struct.pack('<I', v))

    def link(self, clusters):
        for a, b in zip(clusters, clusters[1:] + [0xFFFFFFFF]):
            self.set(a, b)

    def mark(self, clusters, bit):
        for c in clusters:
            o = self.off(2) + (c - 2 >> 3)
            v = self.get(o, 1)[0]
            self.put(o, bytes([v | 1 << (c - 2 & 7) if bit else v & ~(1 << (c - 2 & 7))]))

    def is_free(self, c):
        return not self.get(self.off(2) + (c - 2 >> 3), 1)[0] >> (c - 2 & 7) & 1

    def sets(self, first):
        """Live entry sets in a one-cluster folder: (offset, records, name, first cluster, size, flags)."""
        i, buf = 0, self.get(self.off(first), self.cluster)
        while i < len(buf):
            if buf[i] == 0x85:
                n = buf[i + 1] + 1
                name = b''.join(buf[i + k * 32 + 2:i + k * 32 + 32] for k in range(2, n))[:buf[i + 35] * 2]
                c, size = struct.unpack_from('<IQ', buf, i + 52)
                yield self.off(first) + i, n, name.decode('utf-16le'), c, size, buf[i + 33]
                i += n * 32
            else:
                i += 32

    def folder(self, parts):
        c = self.root
        for p in parts:
            c = next(s[3] for s in self.sets(c) if s[2] == p)
        return c

    def add(self, path, first, size, attr, flags, valid=None):
        parts, name = split(path)
        u = name.encode('utf-16le')
        n = len(u) // 2
        k = -(-n // 15)
        d, t = STAMP
        when = struct.pack('<HH', t, d)
        r = bytearray(b'\x85' + bytes([k + 1, 0, 0]) + struct.pack('<HH', attr, 0) + when * 3 + bytes(12))
        r += b'\xc0' + bytes([flags, 0, n]) + bytes(4)
        r += struct.pack('<QIIQ', size if valid is None else valid, 0, first, size)
        for i in range(k):
            r += b'\xc1\0' + u[i * 30:(i + 1) * 30].ljust(30, b'\0')
        s = 0
        for i, c in enumerate(r):
            if i not in (2, 3):
                s = ((s & 1) << 15 | s >> 1) + c & 0xFFFF
        struct.pack_into('<H', r, 2, s)
        home = self.off(self.folder(parts))
        buf = self.get(home, self.cluster)
        for i in range(0, self.cluster - len(r) + 1, 32):
            if not any(buf[i:i + len(r)]):
                self.put(home + i, r)
                return
        raise RuntimeError('folder full')

    def write(self, path, data, clusters=None, start=None, valid=None):
        cl = clusters or self.free_run(self.need(len(data)), start)
        one = cl == list(range(cl[0], cl[0] + len(cl)))
        if not one:
            self.link(cl)
        self.mark(cl, 1)
        self.store(cl, data)
        self.add(path, cl[0], len(data), 0x20, 3 if one else 1, valid)
        return cl

    def mkdir(self, path):
        c = self.free_run(1)[0]
        self.mark([c], 1)
        self.put(self.off(c), bytes(self.cluster))
        self.add(path, c, self.cluster, 0x10, 3)
        return c

    def delete(self, path):
        """The in-use bit of every record and of every cluster is cleared. The FAT is left as it was."""
        parts, name = split(path)
        o, n, _, first, size, flags = next(s for s in self.sets(self.folder(parts)) if s[2] == name)
        for k in range(n):
            self.put(o + k * 32, bytes([self.get(o + k * 32, 1)[0] & 0x7F]))
        cl, c = [], first
        while len(cl) < self.need(size):
            cl.append(c)
            c = c + 1 if flags & 2 else struct.unpack('<I', self.get(self.fat + c * 4, 4))[0]
        self.mark(cl, 0)
