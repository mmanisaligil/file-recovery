"""What FAT32 and exFAT have in common: finding where a deleted file's bytes are and judging them."""
from dataclasses import dataclass, field

from .checks import (ALIASES, CHECK, DAMAGED, FAMILY, GONE, OK, RANK, TEXT, Result, check, ext_of, sniff)
from .source import Content

MAX_CHECK = 512 << 20


@dataclass
class Entry:
    """A deleted directory entry."""
    name: str
    folder: list
    size: int
    starts: list            # possible first clusters; more than one when part of the number was erased
    modified: str = ''
    contiguous: bool = False  # the file system itself says the file was in one piece
    valid: int = None       # bytes really written (exFAT); the rest reads as zeros
    home: int = 0           # first cluster of the folder, used to rank equal candidates
    facts: dict = field(default_factory=dict)


def same_name(a, b):
    """Compare names as Windows does. A leading '_' stands for a letter erased on deletion."""
    a, b = ''.join(map(_up, a)), ''.join(map(_up, b))
    return a == b or (len(a) == len(b) and '_' in (a[:1], b[:1]) and a[1:] == b[1:])


def _up(c):
    u = c.upper()
    return u if len(u) == 1 else c


def in_folder(path, wanted):
    return len(path) >= len(wanted) and all(same_name(a, b) for a, b in zip(path, wanted))


def identify(boot):
    """What stays the same about a drive between two readings, to notice when another one was plugged in."""
    if boot[3:11] == b'EXFAT   ':
        return boot[64:104]
    return boot[11:64] + boot[67:71]


class Volume:
    """Subclasses set: src, kind, cluster, count (clusters), data (offset of cluster 2), and is_free()."""

    def offset(self, c):
        return self.data + (c - 2) * self.cluster

    def valid_cluster(self, c):
        return 2 <= c < self.count + 2

    def close(self):
        self.src.close()

    def pieces(self, clusters, size):
        """Merge a cluster list (None = lost) into (offset, length) pieces."""
        out, left = [], size
        for c in clusters:
            n = min(self.cluster, left)
            if n <= 0:
                break
            off = None if c is None else self.offset(c)
            if out and (out[-1][0] is None) == (off is None) and (off is None or out[-1][0] + out[-1][1] == off):
                out[-1][1] += n
            else:
                out.append([off, n])
            left -= n
        if left > 0:
            out.append([None, left])
        return [tuple(p) for p in out]

    def run(self, start, need):
        """`need` clusters in a row; those now used by other files are lost."""
        return [c if self.valid_cluster(c) and self.is_free(c) else None for c in range(start, start + need)]

    def skip_used(self, start, need, reach=1 << 16):
        """`need` free clusters from `start`, stepping over space used by other files."""
        out, c, misses = [], start, 0
        while len(out) < need and c < self.count + 2 and misses < reach:
            if self.is_free(c):
                out.append(c)
            else:
                misses += 1
            c += 1
        return out if len(out) == need else None

    def old_chain(self, start, need):
        return None

    def locate(self, e, stopped=lambda: False):
        """Try every place the file could have been. Returns (Result, Content or None, notes, facts)."""
        need = -(-e.size // self.cluster)
        ext = ext_of(e.name)
        family = FAMILY.get(ALIASES.get(ext, ext))
        starts = [c for c in e.starts if self.valid_cluster(c)]
        free = [c for c in starts if self.is_free(c)]
        guessed = len(starts) > 1
        facts = dict(e.facts, places_tried=len(starts))
        if not starts:
            return Result(GONE, 'The drive no longer records where it was.'), None, [], facts
        if not free:
            return Result(GONE, 'Its space is now used by other files.'), None, [], facts

        def fits(c):
            head = self.src.read(self.offset(c), 1024)
            if not head.strip(b'\0'):
                return -1
            k = sniff(head)
            if family:
                return 2 if k in family or ('pdf' in family and b'%PDF-' in head) else 0
            return 0 if k else 1

        scored = [(fits(c), c) for c in free] if guessed else [(0, free[0])]
        if guessed and family:
            # Only a matching beginning is evidence once the exact place is unknown.
            keep = [c for s, c in scored if s == 2]
            if not keep:
                why = ('Its space is now blank or holds other data.' if len(free) == len(starts)
                       else 'Its space is now used by other files or holds other data.')
                return Result(GONE, why), None, [], facts
        else:
            keep = [c for s, c in sorted(scored, key=lambda t: (-t[0], abs(t[1] - e.home))) if s >= 0]
            if not keep:
                return Result(GONE, 'Its space is blank. The contents were wiped.'), None, [], facts
            if guessed and ext not in TEXT:
                keep = keep[:1]
        best = None
        for c in keep:
            for how, clusters in self._layouts(e, c, need):
                if stopped():
                    return Result(CHECK, 'The scan was stopped before this file was checked.'), None, [], facts
                content = Content(self._trim(clusters, e), self.src)
                r = self._judge(content, ext, clusters, e)
                score = (RANK[r.state], r.end == e.size, how == 'one piece')
                if best is None or score > best[0]:
                    best = (score, r, content, how, c, clusters)
                if r.state == OK or (r.state == CHECK and None not in clusters):
                    break
            if best[0][:2] == (RANK[OK], True) and best[1].strong:
                break
        _, r, content, how, c, clusters = best
        notes = []
        if guessed:
            facts['place_inferred'] = True
            if family or (ext in TEXT and r.state == OK):
                notes.append('Its exact location was erased. It was found again by matching the contents.')
            else:
                notes.append(f'Its exact location was erased. This is the best guess out of {len(starts)} places.')
            if r.state == OK and not r.strong and ext in TEXT:
                r = Result(CHECK, 'It reads as text, but it may be the text of another file.', r.kind, r.end)
        lost = clusters.count(None)
        if lost and r.state != GONE:
            pct = max(1, round(100 * lost / need))
            r = Result(DAMAGED, f'About {pct}% of it was overwritten by other files.', r.kind, r.end)
        if how == 'pieces' and r.state in (OK, CHECK):
            notes.append('It was stored in pieces. They were put back together by skipping space used by other files.')
        elif how == 'chain' and len(content.pieces) > 1:
            notes.append('It was stored in pieces. The drive still listed where they were.')
        elif r.state == DAMAGED and not lost and not e.contiguous:
            notes.append('It may have been stored in pieces, with the rest elsewhere on the drive.')
        if content.unreadable():
            r = Result(DAMAGED, 'The drive could not read part of it.', r.kind, r.end)
        facts.update(first_cluster=c, clusters=need, pieces=len(content.pieces), lost_clusters=lost)
        if r.state == GONE:
            content = None
        return r, content, notes, facts

    def _trim(self, clusters, e):
        """Bytes past the written length read as zeros on exFAT."""
        p = self.pieces(clusters, e.size)
        if e.valid is None or e.valid >= e.size:
            return p
        out, pos = [], 0
        for off, n in p:
            keep = max(0, min(n, e.valid - pos))
            if keep:
                out.append((off, keep))
            if keep < n:
                out.append((None, n - keep))
            pos += n
        return out

    def _layouts(self, e, start, need):
        chain = None if e.contiguous else self.old_chain(start, need)
        if chain:
            yield 'chain', [c if self.is_free(c) else None for c in chain]
        run = self.run(start, need)
        yield 'one piece', run
        if None in run and not e.contiguous:
            skipped = self.skip_used(start, need)
            if skipped:
                yield 'pieces', skipped

    def _judge(self, content, ext, clusters, e):
        if content.size > MAX_CHECK:
            k = sniff(content.read(0, 64))
            return Result(CHECK, 'It is too large to check in full.', k, content.size)
        r = check(content.read(0, content.size), ext)
        family = FAMILY.get(ALIASES.get(ext, ext))
        box = {'docx': 'zip', 'xlsx': 'zip', 'pptx': 'zip', 'doc': 'ole', 'xls': 'ole', 'ppt': 'ole'}.get(r.kind, r.kind)
        if family and r.kind and r.kind != 'txt' and box not in family and (r.state == DAMAGED or r.end != e.size):
            return Result(GONE, 'Its space now holds data from another file.')
        if r.state in (OK, CHECK) and r.kind and e.size - r.end > 4096:
            # Phones append a second picture or a clip to a JPEG; anything else after the end is suspicious.
            extra = content.read(r.end, 4096).lstrip(b'\0')[:64]
            if not (r.kind == 'jpg' and sniff(extra)):
                return Result(CHECK, 'What is there is shorter than the lost file. '
                                     'It may be another file that was saved in the same place later.',
                              r.kind, r.end, other=True)
        return r

    def still_free(self, content):
        """False when another file has since taken any of the space this content was read from."""
        for off, n in content.pieces:
            if off is None:
                continue
            a = (off - self.data) // self.cluster + 2
            b = (off + n - 1 - self.data) // self.cluster + 2
            if not all(self.is_free(c) for c in range(a, b + 1)):
                return False
        return True
