"""One scan: works out which sources apply to what was typed, runs them, and keeps the results in memory."""
import itertools
import os
import re
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime

from . import carve, office, recyclebin
from .checks import (ALIASES, CHECK, DAMAGED, GONE, GROUPS, LABELS, OK, Result, check, ext_of, group_of, sniff)
from .drives import MISSING, NETWORK
from .private import is_private
from .source import Content, Source, SourceError, open_volume
from .volume import MAX_CHECK, identify, in_folder

CHECKING, UNCHECKED, DROPPED = 'checking', 'unchecked', 'dropped'
KIND_GROUP = {'jpg': 'pictures', 'png': 'pictures', 'gif': 'pictures', 'bmp': 'pictures', 'tiff': 'pictures',
              'webp': 'pictures', 'heic': 'pictures', 'pdf': 'pdf', 'docx': 'word', 'doc': 'word', 'rtf': 'word',
              'xlsx': 'excel', 'xls': 'excel', 'pptx': 'powerpoint', 'ppt': 'powerpoint'}
ALL_GROUPS = list(GROUPS) + ['other']
RAW = ('FAT32', 'exFAT')
WORKING_COPY = ('tmp', 'asd', 'wbk', 'xar', 'xlk')


class Problem(Exception):
    """Something the person can fix. `code` lets the interface choose where to show it."""

    def __init__(self, code, text):
        super().__init__(text)
        self.code = code


@dataclass
class Target:
    shown: str                 # as the person would write it
    volume: str = ''           # 'D:' or ''
    image: str = ''            # path of an image file or ''
    folder: list = field(default_factory=list)
    path: str = ''             # full path when it is a folder on a volume
    lost_name: str = ''        # set when a file name was typed instead of a folder


@dataclass
class Item:
    id: int
    source: str                # deleted | search | recycle | office
    name: str
    folder: str
    size: int
    modified: str = ''
    deleted: str = ''
    state: str = CHECKING
    reason: str = ''
    notes: list = field(default_factory=list)
    kind: str = ''
    facts: dict = field(default_factory=dict)
    pieces: list = None        # where the bytes are on the scanned drive
    path: str = ''             # or the intact file on disk
    save_as: str = ''
    other: bool = False        # the contents are probably those of a different file
    rev: int = 0

    @property
    def can_recover(self):
        return self.state in (OK, CHECK, DAMAGED) and bool(self.pieces or self.path)

    @property
    def group(self):
        return KIND_GROUP.get(self.kind) or group_of(ext_of(self.name))

    def public(self):
        ext = ext_of(self.name)
        label = LABELS.get(self.kind) or LABELS.get(ALIASES.get(ext, ext)) or (ext.upper() + ' file' if ext else 'File')
        return dict(id=self.id, source=self.source, name=self.name, folder=self.folder, size=self.size,
                    modified=self.modified, deleted=self.deleted, state=self.state, reason=self.reason,
                    notes=self.notes, type=label, group=self.group, can=self.can_recover, facts=self.facts,
                    save_as=self.save_as or self.name)


def parse_target(text, pc):
    s = (text or '').strip().strip('"').strip().replace('/', '\\')
    if not s:
        raise Problem('path', 'Type a drive or folder first, for example D:\\ or D:\\Scans.')
    if s.startswith('\\\\'):
        raise Problem('path', 'Network and device paths don\'t work here. Use a drive letter, for example D:\\Scans.')
    if re.fullmatch(r'[A-Za-z]:?', s):
        s = s[0] + ':\\'
    if not re.match(r'[A-Za-z]:\\', s):
        raise Problem('path', 'Start with a drive letter, for example D:\\ or D:\\Scans.')
    s = os.path.normpath(s)
    s = s[0].upper() + s[1:]
    if is_private(s, pc.private):
        raise Problem('private', 'This is your private folder. The tool never looks in it.')
    letter, parts = s[:2], [p for p in s[3:].split('\\') if p]
    at = letter + '\\'
    for i, p in enumerate(parts):
        at = os.path.join(at, p)
        if os.path.isfile(at):
            if _looks_like_image(at):
                return Target('\\'.join(parts[i:]), image=at, folder=parts[i + 1:])
            break
    lost = ''
    if parts and not os.path.isdir(s) and group_of(ext_of(parts[-1])) != 'other':
        lost, parts = parts[-1], parts[:-1]
        s = letter + '\\' + '\\'.join(parts)
    return Target(s, volume=letter, folder=parts, path=s, lost_name=lost)


def _looks_like_image(path):
    try:
        with open(path, 'rb') as f:
            return f.read(512)[510:512] == b'\x55\xaa'
    except OSError:
        return False


def plan(target, pc):
    """Which sources apply here, and what the person should know before scanning."""
    if target.image:
        return dict(raw=True, recycle='', office=False, notes=[], title='Drive image')
    v = target.volume
    info = pc.info(v)
    fs, system = info['fs'], v == pc.system
    name = 'This PC' if system else f'{info["label"] or "Drive"} ({v})'
    if info['type'] in MISSING:
        raise Problem('removed', f'There is no drive {v} right now. Plug it in and try again.')
    if info['type'] == NETWORK:
        raise Problem('unsupported', f'{v} is a network drive. Look for its deleted files on the computer that holds it.')
    if fs in RAW:
        return dict(raw=True, recycle=pc.recycle_bin(v), office=False, notes=[], title=name)
    if fs == 'NTFS':
        if system:
            notes = ['On this PC\'s own drive, this version looks in the Recycle Bin and in the places where Office '
                     'keeps unsaved files.',
                     'Files that are no longer in the Recycle Bin can\'t be found by this version. On most SSDs, Windows '
                     'clears deleted data soon after deletion.']
            if pc.private:
                notes.append('Your private folders are left out.')
        else:
            notes = [f'{v} uses the NTFS format. This version can only look in its Recycle Bin. Finding other deleted '
                     'files on NTFS drives comes in a later version.']
        return dict(raw=False, recycle=pc.recycle_bin(v), office=system, notes=notes, title=name)
    if not fs:
        raise Problem('removed', f'Windows can\'t read {v}. It may be empty, locked or not ready. '
                                 'If Windows offers to format it, choose Cancel.')
    raise Problem('unsupported', f'{v} uses the {fs} format, which this version can\'t search.')


class Scan:
    _ids = itertools.count(int(time.time()))  # a page left open over a restart must not match new results

    def __init__(self, target, groups, deep, pc):
        self.number = next(Scan._ids)
        self.target, self.pc, self.groups = target, pc, set(groups) or set(ALL_GROUPS)
        self.plan = plan(target, pc)
        self.deep = bool(deep and self.plan['raw'])
        self.lock = threading.RLock()
        self.items, self.rev = {}, 1
        self.stop = threading.Event()
        self.status, self.problem = 'running', None
        self.phase, self.progress, self.notes = 'Starting', None, []
        self.identity, self.base = None, 0
        self.thread = threading.Thread(target=self._run, daemon=True)

    # --- results ---

    def add(self, **kw):
        item = Item(id=next(Scan._ids), **kw)  # never reused, so an old page can't pick a file of a new scan
        with self.lock:
            self.items[item.id] = item
            self.touch(item)
        return item

    def touch(self, item=None):
        with self.lock:
            self.rev += 1
            if item:
                item.rev = self.rev

    def drop(self, item):
        with self.lock:
            item.state = DROPPED
            self.touch(item)

    def settle(self, item, r, content=None, notes=(), facts=None):
        with self.lock:
            item.state, item.reason, item.kind, item.other = r.state, r.reason, r.kind, r.other
            item.notes = item.notes + list(notes)
            item.facts = {**item.facts, **(facts or {})}
            if content is not None and content.source is not None:
                item.pieces = content.pieces
            self.touch(item)

    def report(self, phase=None, progress=None):
        with self.lock:
            self.phase = phase or self.phase
            self.progress = progress

    def snapshot(self, since=0):
        with self.lock:
            changed = [i for i in self.items.values() if i.rev > since]
            return dict(status=self.status, phase=self.phase, progress=self.progress, notes=list(self.notes),
                        problem=self.problem, target=self.target.shown, title=self.plan['title'], deep=self.deep,
                        folder=bool(self.target.folder), lost_name=self.target.lost_name, office=self.plan['office'],
                        raw=self.plan['raw'], rev=self.rev,
                        items=[i.public() for i in changed if i.state != DROPPED],
                        dropped=[i.id for i in changed if i.state == DROPPED])

    # --- running ---

    def start(self):
        self.thread.start()
        return self

    def _run(self):
        try:
            if self.plan['office']:
                self._office()
            if self.plan['recycle']:
                self._recycle()
            if self.plan['raw']:
                self._drive()
            end = 'cancelled' if self.stop.is_set() else 'done'
        except SourceError as e:
            self.problem = dict(code=e.code, text=explain(e))
            end = 'failed'
        except MemoryError:
            self.problem = dict(code='error', text='The PC ran out of memory during the scan.')
            end = 'failed'
        except Exception as e:  # never leave the page waiting; name the fault without file names
            self.problem = dict(code='error', text=f'The scan stopped because of a fault in the tool ({type(e).__name__}).')
            end = 'failed'
        with self.lock:
            for i in self.items.values():
                if i.state == CHECKING:
                    i.state, i.reason = UNCHECKED, 'The scan ended before this file was checked. Scan again to check it.'
                    self.touch(i)
            self.status = end
            self.touch()

    def _check_file(self, item, in_bin):
        """Check an intact file on disk (Recycle Bin or Office)."""
        try:
            item.size = os.path.getsize(item.path)
            if item.size > MAX_CHECK:
                r = Result(CHECK, 'It is too large to check in full.', '', item.size)
            else:
                with open(item.path, 'rb') as f:
                    data = f.read()
                r = check(data, ext_of(item.name))
                if ext_of(item.name) in WORKING_COPY and KIND_GROUP.get(r.kind):
                    ext = 'xlsb' if r.kind == 'xlsx' and b'xl/workbook.bin' in data else r.kind
                    item.save_as = item.name.rsplit('.', 1)[0] + '.' + ext
        except FileNotFoundError:
            self.drop(item)
            return
        except OSError:
            self.settle(item, Result(UNCHECKED, 'Another program is using this file, or Windows refused access. '
                                                'Close Office and scan again.'))
            return
        if in_bin and not r.kind and item.size:
            r = Result(CHECK, 'The whole file is still in the Recycle Bin. This type can\'t be checked automatically.')
        self.settle(item, r)

    def _office(self):
        self.report('Looking for unsaved Office files')
        extra = self.target.path if self.target.folder else None
        for path, where in office.find(self.pc.office_folders(), self.pc.private, self.stop.is_set, extra):
            temp = ext_of(path) == 'tmp'
            try:
                with open(path, 'rb') as f:
                    kind = sniff(f.read(64))
                when = local_time(os.path.getmtime(path))
            except OSError:
                kind, when = 'locked', ''
            # Most .tmp files have nothing to do with Office. Its working copies are recognised by their contents.
            if temp and kind not in ('zip', 'ole', 'rtf'):
                continue
            item = self.add(source='office', name=os.path.basename(path), folder=os.path.dirname(path), size=0,
                            path=path, modified=when, facts={'found_in': where})
            self._check_file(item, False)
            if item.group not in self.groups or (temp and not KIND_GROUP.get(item.kind)):
                self.drop(item)

    def _recycle(self):
        self.report('Looking in the Recycle Bin')
        for d in recyclebin.find(self.plan['recycle'], self.pc.private, self.stop.is_set):
            if d == 'denied':
                self.notes.append('Windows did not allow access to part of the Recycle Bin. '
                                  'It may belong to another user of this PC.')
                continue
            parts = [p for p in d['original'][3:].split('\\') if p]
            if not parts or not in_folder(parts[:-1], self.target.folder) or group_of(ext_of(parts[-1])) not in self.groups:
                continue
            item = self.add(source='recycle', name=parts[-1], folder=os.path.dirname(d['original']),
                            size=d['size'] or 0, deleted=d['deleted'], path=d['path'] or '')
            if d['path']:
                try:
                    item.modified = local_time(os.path.getmtime(d['path']))
                except OSError:
                    pass
                self._check_file(item, True)
            else:
                self.settle(item, Result(GONE, 'The Recycle Bin still lists it, but its contents are no longer there.'))

    def _drive(self):
        self.report('Opening the drive')
        t = self.target
        vol = open_volume(t.image or t.volume, t.volume or None)
        try:
            self.identity, self.base = vol.identity, vol.src.base
            self._deleted(vol)
            if self.deep and not self.stop.is_set():
                self._free_space(vol)
        finally:
            vol.close()

    def _deleted(self, vol):
        """Deleted files that the drive's folders still list."""
        t = self.target
        root = t.volume or os.path.basename(t.image)
        pairs, folders = [], 0
        for e in vol.entries(t.folder, self.stop.is_set):
            if e is None:
                folders += 1
                self.report(f'Reading folders ({folders:,} so far)')
            elif group_of(ext_of(e.name)) in self.groups:
                pairs.append((self.add(source='deleted', name=e.name, folder='\\'.join([root] + (e.folder or [''])),
                                       size=e.size, modified=e.modified), e))
        total, done = sum(e.size for _, e in pairs) or 1, 0
        for n, (item, e) in enumerate(pairs, 1):
            self.report(f'Checking file {n:,} of {len(pairs):,}', done / total)
            r, content, notes, facts = vol.locate(e, self.stop.is_set)
            if self.stop.is_set():
                break
            self.settle(item, r, content, notes, facts)
            done += e.size
        self._overlaps()
        if vol.renamed:
            self.notes.append(_plural(vol.renamed, 'old name was', 'old names were')
                              + ' left out because the file is still on the drive under another name or in another folder.')
        if vol.empty:
            self.notes.append(_plural(vol.empty, 'empty file was', 'empty files were') + ' left out.')
        if vol.lost_folders:
            self.notes.append(_plural(vol.lost_folders, 'deleted folder has', 'deleted folders have')
                              + ' been overwritten, so the names of the files inside are lost.')
        if t.folder and not vol.folder_seen and not self.stop.is_set():
            self.notes.append(f'No folder called "{t.folder[-1]}" was found there, neither present nor deleted. '
                              'Check the spelling, or search the whole drive.')

    def _free_space(self, vol):
        """Files that no folder lists any more. Always covers the whole drive."""
        self.report('Preparing to search free space')
        known, damaged = {}, set()
        for i in self.items.values():
            if i.pieces and i.source == 'deleted':
                if i.state in (OK, CHECK) and not i.other and i.kind:
                    known[i.pieces[0][0]] = i.size
                else:
                    damaged.add(i.pieces[0][0])
        numbers = {}

        def report(done, total):
            self.report(f'Searching free space: {done / 1e9:.1f} of {total / 1e9:.1f} GB', done / total if total else 1)
        for f in carve.search(vol, self.groups, known, self.stop.is_set, report):
            kind = f.result.kind
            group = KIND_GROUP.get(kind, 'other')
            if group not in self.groups or (f.result.state == DAMAGED and f.pieces[0][0] in damaged):
                continue
            word = {'pictures': 'Picture', 'pdf': 'PDF', 'word': 'Word', 'excel': 'Excel', 'powerpoint': 'PowerPoint'}[group]
            numbers[word] = numbers.get(word, 0) + 1
            item = self.add(source='search', name=f'{word} {numbers[word]:04}.{kind}', folder='Name and folder lost',
                            size=f.size, modified=f.when, facts={'pieces': len(f.pieces), 'offset': f.pieces[0][0]})
            notes = []
            if len(f.pieces) > 1:
                notes.append('It was stored in pieces. They were put back together by skipping space used by other files.')
            self.settle(item, f.result, Content(f.pieces, vol.src), notes)

    def _overlaps(self):
        """Two files that claim the same space can't both be right. Files verified by checksums win."""
        spans = []
        for i in self.items.values():
            if i.pieces and i.state in (OK, CHECK) and not i.other:
                spans += [(o, o + n, i) for o, n in i.pieces if o is not None]
        spans.sort(key=lambda s: s[:2])
        reach = []
        for a, b, i in spans:
            reach = [r for r in reach if r[1] > a]
            for a2, _, j in reach:
                if i is j or (a == a2 and i.size == j.size):
                    continue
                for x in (i, j):
                    if x.state == OK and x.kind not in ('png', 'pdf', 'docx', 'xlsx', 'pptx', 'zip'):
                        x.state, x.reason = CHECK, ('Another deleted file used some of the same space, so part of the '
                                                    'contents may belong to that file.')
                        self.touch(x)
            reach.append((a, b, i))


def _plural(n, one, many):
    return f'{n:,} {one if n == 1 else many}'


def local_time(ts):
    return datetime.fromtimestamp(ts).strftime('%Y-%m-%d %H:%M')


def explain(e):
    if e.code == 'removed':
        return 'The drive was removed or stopped answering. What was found before that is still listed, but it can ' \
               'only be recovered when the same drive is plugged in again.'
    if e.code == 'denied':
        return 'Windows refused direct access to this drive. Close programs that are using it and try again. If that ' \
               'does not help, right-click start.cmd and choose "Run as administrator".'
    if e.code == 'unsupported':
        return f'This drive uses {e}, which this version can\'t search.'
    return str(e)


def reopen(scan):
    """Open the scanned drive again for reading, and make sure it is still the same one."""
    t = scan.target
    src = Source(t.image or t.volume, t.volume or None)
    try:
        src.base = scan.base
        if identify(src.read(0, 512)) != scan.identity:
            raise SourceError('changed', 'A different drive is plugged in now. Plug in the one that was scanned.')
        return src
    except BaseException:
        src.close()
        raise


def content_of(item, src):
    return Content(path=item.path) if item.path else Content(item.pieces, src)
