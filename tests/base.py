"""Shared steps: build an image, scan it, recover from it, and confirm that it did not change."""
import hashlib
import os
import shutil
import tempfile
import unittest

from recovery.checks import OK
from recovery.save import Recovery
from recovery.scan import ALL_GROUPS, Scan, parse_target

from .fakes import FakePC


def sha(path):
    with open(path, 'rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


class Case(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='recovery-test-')
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.pc = FakePC(self.tmp)
        self.hashes = {}
        self.addCleanup(self._sources_unchanged)

    def path(self, *parts):
        return os.path.join(self.tmp, *parts)

    def image(self, cls, name='stick.img', **kw):
        im = cls(self.path(name), **kw)
        self.addCleanup(im.close)
        return im

    def scan(self, source, folder='', groups=ALL_GROUPS, deep=False):
        """`source` is an image builder, an image path, or something typed by the person such as 'U:\\'."""
        if hasattr(source, 'f'):
            source.f.flush()
            source = source.path
        if os.path.isfile(source):
            self.hashes[source] = sha(source)
        s = Scan(parse_target(os.path.join(source, folder) if folder else source, self.pc), groups, deep, self.pc)
        s.start().thread.join(60)
        self.assertEqual(s.status, 'done', s.problem)
        s.items = {k: v for k, v in s.items.items() if v.state != 'dropped'}
        return s

    def recover(self, s, items, folder='out'):
        r = Recovery(s, [i.id for i in items], self.path(folder), self.pc)
        r.start().thread.join(60)
        self.assertEqual(r.status, 'done', r.problem)
        self.out = r.folder
        for path, before in self.hashes.items():
            self.assertEqual(sha(path), before, 'the source image was changed')
        return r.results

    def saved(self, row):
        with open(os.path.join(self.out, row['saved']), 'rb') as f:
            return f.read()

    def names(self, s):
        return {i.name for i in s.items.values()}

    def one(self, s, name):
        found = [i for i in s.items.values() if i.name == name]
        self.assertEqual(len(found), 1, f'{name} in {self.names(s)}')
        return found[0]

    def assertRecovers(self, s, item, data, name=None):
        row = self.recover(s, [item])[0]
        self.assertEqual(row['state'], OK, row['reason'])
        self.assertEqual(hashlib.sha256(self.saved(row)).hexdigest(), hashlib.sha256(data).hexdigest())
        self.assertEqual(row['sha256'], hashlib.sha256(data).hexdigest())
        if name:
            self.assertEqual(row['saved'], name)

    def _sources_unchanged(self):
        pass
