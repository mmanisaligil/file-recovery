"""Recovery: copies found files to a folder on another drive. Never overwrites and never writes to the source."""
import hashlib
import os
import re
import threading
from datetime import datetime

from .checks import DAMAGED, GONE, RANK, check, ext_of
from .private import is_private
from .scan import Problem, content_of
from .source import SourceError, open_volume
from .volume import MAX_CHECK

RESERVED = re.compile(r'(con|prn|aux|nul|com[0-9¹²³]|lpt[0-9¹²³])(\..*)?$', re.I)


def safe_name(name):
    """A name Windows accepts. Names come from the scanned drive, so they can contain anything."""
    name = re.sub(r'[\x00-\x1f<>:"/\\|?*\ud800-\udfff]', '_', name).rstrip('. ')
    if not name.strip('._ '):
        name = 'recovered' + name
    if RESERVED.match(name):
        name = '_' + name
    if len(name) > 180:
        stem, dot, ext = name.rpartition('.')
        name = stem[:160] + dot + ext if dot and len(ext) < 12 else name[:180]
    return name


def check_folder(text, scan, pc):
    """The output folder as a full path. Raises Problem when it must not be used."""
    s = (text or '').strip().strip('"').strip().replace('/', '\\')
    if not re.match(r'[A-Za-z]:\\', s):
        raise Problem('folder', 'Type a full folder path, for example C:\\Recovered.')
    s = os.path.normpath(s)
    if is_private(s, pc.private):
        raise Problem('folder', 'This is your private folder. The tool never writes to it.')
    volume = scan.target.volume if scan.plan['raw'] else ''
    if volume and same_volume(s, volume):
        raise Problem('folder', f'This folder is on {volume}, the drive you are recovering from. Saving there could '
                                'overwrite the files you want back. Choose a folder on another drive.')
    if os.path.exists(s) and not os.path.isdir(s):
        raise Problem('folder', 'This is a file, not a folder.')
    return s


def same_volume(folder, volume):
    """True when `folder` ends up on `volume`, also through links and substituted drive letters."""
    if folder[:2].upper() == volume.upper():
        return True
    at = folder
    while not os.path.exists(at) and os.path.dirname(at) != at:
        at = os.path.dirname(at)
    real = os.path.realpath(at)
    if real[:2].upper() == volume.upper():
        return True
    try:
        return os.stat(real).st_dev == os.stat(volume + '\\').st_dev
    except OSError:
        return False


def open_new(folder, name):
    """Create a file that does not exist yet: name.pdf, name (2).pdf, ..."""
    stem, dot, ext = name.rpartition('.')
    if not stem:
        stem, dot, ext = name, '', ''
    for n in range(1, 100000):
        tried = name if n == 1 else f'{stem} ({n}){dot}{ext}'
        try:
            return open('\\\\?\\' + os.path.join(folder, tried), 'xb'), tried
        except FileExistsError:
            continue
    raise OSError('no free name')


class Recovery:
    def __init__(self, scan, ids, folder, pc):
        self.scan, self.folder = scan, check_folder(folder, scan, pc)
        self.items = [scan.items[i] for i in dict.fromkeys(ids) if i in scan.items and scan.items[i].can_recover]
        if not self.items:
            raise Problem('selection', 'None of the selected files can be recovered.')
        self.total = sum(i.size for i in self.items) or 1
        self.done, self.current, self.status = 0, '', 'running'
        self.results, self.problem = [], None
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self._run, daemon=True)

    def start(self):
        self.thread.start()
        return self

    def snapshot(self):
        return dict(status=self.status, folder=self.folder, current=self.current, count=len(self.items),
                    progress=min(1, self.done / self.total), results=list(self.results), problem=self.problem)

    def _run(self):
        vol = None
        try:
            if any(not i.path for i in self.items):
                t = self.scan.target
                vol = open_volume(t.image or t.volume, t.volume or None)
                if vol.identity != self.scan.identity:
                    raise SourceError('changed', 'A different drive is plugged in now. Plug in the one that was scanned.')
            os.makedirs(self.folder, exist_ok=True)
            for item in self.items:
                if self.stop.is_set():
                    break
                self.current = item.name
                self.results.append(self._one(item, vol))
            self.status = 'cancelled' if self.stop.is_set() else 'done'
        except SourceError as e:
            self._fail('The drive was removed. Plug it in and recover the remaining files again.'
                       if e.code == 'removed' else str(e))
        except PermissionError:
            self._fail('Windows did not allow saving in this folder. Choose another one.')
        except OSError as e:
            full = getattr(e, 'winerror', None) in (39, 112) or e.errno == 28
            self._fail('The drive you are saving to is full.' if full else 'This folder can\'t be written to.')
        except Exception as e:
            self._fail(f'Recovery stopped because of a fault in the tool ({type(e).__name__}).')
        finally:
            if vol:
                vol.close()

    def _fail(self, text):
        self.problem = text
        self.status = 'failed'

    def _one(self, item, vol):
        row = dict(id=item.id, name=item.name, saved='', state='failed', reason='', sha256='', size=0)
        try:
            content = content_of(item, vol and vol.src)
            content.read(0, 1)
        except OSError:
            row['reason'] = 'The original can no longer be opened.'
            return row
        reused = not item.path and not vol.still_free(content)
        out, name = open_new(self.folder, safe_name(item.save_as or item.name))
        full, digest, finished = out.name, hashlib.sha256(), False
        try:
            with out:
                for part in content.chunks():
                    if self.stop.is_set():
                        break
                    out.write(part)
                    digest.update(part)
                    self.done += len(part)
                else:
                    finished = True
        finally:
            if not finished:  # only ever removes the unfinished copy made just above
                os.unlink(full)
        if not finished:
            row['reason'] = 'Stopped before it was saved.'
            return row
        state, reason, size = item.state, item.reason, os.path.getsize(full)
        data, saved = b'', hashlib.sha256()
        with open(full, 'rb') as f:
            if size <= MAX_CHECK:
                data = f.read()
                saved.update(data)
            else:
                while part := f.read(1 << 22):
                    saved.update(part)
        if data:
            r = check(data, ext_of(item.name))
            if RANK[r.state] < RANK[state] and not (item.source == 'recycle' and not r.kind):
                state, reason = (DAMAGED if r.state == GONE else r.state), r.reason
        if content.unreadable():
            state, reason = DAMAGED, 'The drive could not read part of it.'
        if reused:
            state, reason = DAMAGED, 'Other files were saved in the same place after the scan.'
        if saved.digest() != digest.digest():
            state, reason = DAMAGED, 'The saved copy differs from what was read. Try another folder or drive.'
        if item.modified:
            try:
                ts = datetime.strptime(item.modified, '%Y-%m-%d %H:%M').timestamp()
                os.utime(full, (ts, ts))
            except (ValueError, OSError, OverflowError):
                pass
        row.update(saved=name, state=state, reason=reason, sha256=digest.hexdigest(), size=size)
        return row
