"""Search of free space: files whose folder entries are gone."""
import unittest

from recovery.checks import DAMAGED, OK

from . import images, samples
from .base import Case

FILES = {'jpg': samples.fixture('photo.jpg'), 'png': samples.png(), 'gif': samples.fixture('picture.gif'),
         'bmp': samples.bmp(), 'tiff': samples.fixture('scan.tif'), 'webp': samples.fixture('picture.webp'),
         'heic': samples.heic(), 'pdf': samples.pdf(), 'docx': samples.docx(), 'xlsx': samples.xlsx(),
         'pptx': samples.pptx(), 'doc': samples.ole('WordDocument'), 'xls': samples.ole('Workbook', seed=7),
         'ppt': samples.ole('PowerPoint Document', seed=8)}


class CarveTest(Case):
    def lost(self, im, files, **kw):
        """Files written straight to free space: contents on the drive, nothing in any folder."""
        at = 200
        for data in files:
            n = im.need(len(data))
            im.store(list(range(at, at + n)), data)
            at += n + 2
        return self.scan(im, deep=True, **kw)

    def by_kind(self, s):
        return {i.kind: i for i in s.items.values()}

    def every_type(self, im):
        s = self.lost(im, FILES.values())
        found = self.by_kind(s)
        self.assertEqual(set(found), set(FILES))
        self.assertEqual(len(s.items), len(FILES))
        rows = {r['id']: r for r in self.recover(s, list(s.items.values()))}
        for kind, data in FILES.items():
            i = found[kind]
            self.assertNotEqual(i.state, DAMAGED, kind)
            self.assertEqual(self.saved(rows[i.id]), data, kind)
        # The Office formats share a container and are told apart by what is inside.
        self.assertEqual((found['docx'].name, found['xlsx'].name), ('Word 0001.docx', 'Excel 0001.xlsx'))

    def test_every_type_fat32(self):
        self.every_type(self.image(images.Fat32, clusters=5000))

    def test_every_type_exfat(self):
        self.every_type(self.image(images.ExFat, clusters=5000, spc_shift=2))

    def test_whole_drive_even_with_a_folder(self):
        im = self.image(images.Fat32, clusters=5000)
        im.mkdir('Scans')
        s = self.lost(im, [FILES['pdf']], folder='Scans')
        self.assertEqual([i.folder for i in s.items.values()], ['Name and folder lost'])

    def test_named_file_is_not_listed_twice(self):
        im = self.image(images.Fat32, clusters=5000)
        im.write('Belge.pdf', FILES['pdf'], start=3000)
        im.delete('Belge.pdf')
        s = self.lost(im, [FILES['png']])
        self.assertEqual(self.names(s), {'Belge.pdf', 'Picture 0001.png'})

    def test_live_files_are_left_out(self):
        im = self.image(images.Fat32, clusters=5000)
        im.write('Duran.pdf', FILES['pdf'])
        self.assertFalse(self.scan(im, deep=True).items)

    def test_around_a_live_file(self):
        im, data = self.image(images.Fat32, clusters=5000), FILES['docx']
        im.write('LIVE.BIN', samples.noise(512 * 3), clusters=[205, 206, 207])
        cl = ([c for c in range(200, 300) if not 205 <= c <= 207])[:im.need(len(data))]
        im.store(cl, data)
        s = self.scan(im, deep=True)
        i = self.one(s, 'Word 0001.docx')
        self.assertEqual((i.state, i.facts['pieces']), (OK, 2))
        self.assertRecovers(s, i, data)

    def test_cut_off_picture_is_called_damaged(self):
        im = self.image(images.Fat32, clusters=5000)
        s = self.lost(im, [FILES['jpg'][:40000]])
        self.assertEqual([i.state for i in s.items.values()], [DAMAGED])

    def test_type_filter(self):
        im = self.image(images.Fat32, clusters=5000)
        s = self.lost(im, FILES.values(), groups=['excel'])
        self.assertEqual({i.kind for i in s.items.values()}, {'xlsx', 'xls'})

    def test_later_version_of_a_pdf_is_kept_whole(self):
        """An edited PDF has an earlier end mark inside it. The file ends at the last one."""
        first = samples.pdf()
        x = first.rfind(b'xref\n0')
        body = first + b'3 0 obj\n<</Type/Font/Subtype/Type1/BaseFont/Courier>>\nendobj\n'
        data = body + b'xref\n3 1\n%010d 00000 n \ntrailer\n<</Size 8/Root 1 0 R/Prev %d>>\nstartxref\n%d\n%%%%EOF\n' \
            % (len(first), x, len(body))
        im = self.image(images.Fat32, clusters=5000)
        s = self.lost(im, [data])
        self.assertRecovers(s, self.one(s, 'PDF 0001.pdf'), data)


if __name__ == '__main__':
    unittest.main()
