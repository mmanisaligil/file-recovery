import unittest

from recovery.checks import CHECK, DAMAGED, GONE, OK

from . import images, samples
from .base import Case

LONG = 'Çok uzun Türkçe dosya adı – ĞÜŞİÖÇ ğüşıöç imza sirküleri ve ekleri 2026.pdf'


class Fat32Test(Case):
    def stick(self, **kw):
        return self.image(images.Fat32, **kw)

    def test_contiguous_file(self):
        im, data = self.stick(clusters=3000), samples.pdf()
        im.write('IMAGE.PDF', data)
        im.write('KEEP.TXT', b'still here' * 100)
        im.delete('IMAGE.PDF')
        s = self.scan(im)
        self.assertEqual(self.names(s), {'_MAGE.PDF'})
        i = self.one(s, '_MAGE.PDF')
        self.assertEqual((i.state, i.size, i.modified), (OK, len(data), '2026-12-20 14:30'))
        self.assertRecovers(s, i, data)

    def test_zeroed_high_word(self):
        """The real case: start above cluster 65,535, with decoys at the other places the number could mean."""
        im, data = self.stick(clusters=140000), samples.pdf()
        start = 70000
        im.write('NOTES.TXT', b'x' * 2000, start=start - 65536)
        im.write('Belge.pdf', data, start=start)
        im.delete('Belge.pdf')
        s = self.scan(im)
        i = self.one(s, 'Belge.pdf')
        self.assertEqual(i.state, OK)
        self.assertEqual(i.facts['first_cluster'], start)
        self.assertTrue(i.facts['place_inferred'])
        self.assertIn('location was erased', i.notes[0])
        self.assertRecovers(s, i, data)

    def test_zeroed_high_word_prefers_the_whole_file(self):
        """Two places start like a PDF. Only one holds a complete file of the right size."""
        im, data = self.stick(clusters=140000), samples.pdf()
        im.write('OLD.PDF', samples.pdf(1, 30000, 77)[:20000], start=4500)
        im.write('NEW.PDF', data, start=4500 + 65536)
        im.delete('OLD.PDF')
        im.delete('NEW.PDF')
        s = self.scan(im)
        self.assertEqual(self.one(s, '_EW.PDF').facts['first_cluster'], 4500 + 65536)
        self.assertRecovers(s, self.one(s, '_EW.PDF'), data)

    def test_unknown_type_with_erased_place_is_only_a_guess(self):
        im = self.stick(clusters=140000)
        im.write('PART.DWG', samples.noise(3000), start=70000)
        im.delete('PART.DWG')
        i = self.one(self.scan(im), '_ART.DWG')
        self.assertEqual(i.state, CHECK)
        self.assertIn('best guess', i.notes[0])

    def test_partly_overwritten(self):
        im, data = self.stick(clusters=3000), samples.pdf()
        cl = im.write('Rapor.pdf', data)
        im.delete('Rapor.pdf')
        im.write('NEWER.BIN', samples.noise(512 * 5, 9), clusters=cl[10:15])
        s = self.scan(im)
        i = self.one(s, 'Rapor.pdf')
        self.assertEqual(i.state, DAMAGED)
        self.assertIn('overwritten by other files', i.reason)
        out = self.recover(s, [i])
        self.assertEqual(out[0]['state'], DAMAGED)
        got = self.saved(out[0])
        self.assertEqual(got[:5120], data[:5120])
        self.assertEqual(got[5120:7680], bytes(2560))  # never another file's data
        self.assertEqual(got[7680:], data[7680:])

    def test_wholly_overwritten(self):
        im = self.stick(clusters=3000)
        cl = im.write('Rapor.pdf', samples.pdf())
        im.delete('Rapor.pdf')
        im.write('NEWER.BIN', samples.noise(512 * len(cl), 9), clusters=cl)
        i = self.one(self.scan(im), 'Rapor.pdf')
        self.assertEqual((i.state, i.can_recover), (GONE, False))

    def test_overwritten_by_a_file_deleted_since(self):
        """The space is free again, so only the contents can tell."""
        im = self.stick(clusters=3000)
        cl = im.write('Rapor.pdf', samples.pdf())
        im.delete('Rapor.pdf')
        im.write('NEWER.BIN', samples.noise(512 * 5, 9), clusters=cl[10:15])
        im.delete('NEWER.BIN')
        self.assertEqual(self.one(self.scan(im), 'Rapor.pdf').state, DAMAGED)

    def test_smaller_file_of_the_same_type_in_the_same_place(self):
        im = self.stick(clusters=3000)
        cl = im.write('Big.jpg', samples.fixture('photo.jpg'))
        im.delete('Big.jpg')
        im.write('Small.jpg', samples.fixture('progressive.jpg'), start=cl[0])
        im.delete('Small.jpg')
        s = self.scan(im)
        self.assertEqual(self.one(s, 'Small.jpg').state, OK)
        self.assertNotEqual(self.one(s, 'Big.jpg').state, OK)

    def test_wiped(self):
        im = self.stick(clusters=3000)
        cl = im.write('Rapor.pdf', samples.pdf())
        im.delete('Rapor.pdf')
        im.store(cl, bytes(512 * len(cl)))
        i = self.one(self.scan(im), 'Rapor.pdf')
        self.assertEqual(i.state, GONE)
        self.assertIn('blank', i.reason)

    def test_fragmented_around_a_live_file(self):
        im, data = self.stick(clusters=3000), samples.docx()
        im.write('LIVE.BIN', samples.noise(512 * 4), clusters=[105, 106, 107, 108])
        n = im.need(len(data))
        im.write('Teklif.docx', data, clusters=(list(range(100, 105)) + list(range(109, 200)))[:n])
        im.delete('Teklif.docx')
        s = self.scan(im)
        i = self.one(s, 'Teklif.docx')
        self.assertEqual((i.state, i.facts['pieces']), (OK, 2))
        self.assertIn('stored in pieces', i.notes[0])
        self.assertRecovers(s, i, data)

    def test_fragmented_beyond_repair_is_not_called_good(self):
        im, data = self.stick(clusters=3000), samples.docx()
        n = im.need(len(data))
        im.write('Teklif.docx', data, clusters=list(range(100, 105)) + list(range(900, 895 + n)))
        im.delete('Teklif.docx')
        i = self.one(self.scan(im), 'Teklif.docx')
        self.assertEqual(i.state, DAMAGED)
        self.assertIn('may have been stored in pieces', i.notes[0])

    def test_long_turkish_name(self):
        im, data = self.stick(clusters=3000, spc=4), samples.pdf()
        im.write(LONG, data)
        im.delete(LONG)
        s = self.scan(im)
        self.assertRecovers(s, self.one(s, LONG), data, LONG)

    def test_deleted_subfolder(self):
        im, data = self.stick(clusters=140000), samples.docx()
        im.mkdir('Projeler', start=68000)
        im.mkdir('Projeler/İmalat 2026', start=69000)
        im.write('Projeler/İmalat 2026/Ölçüler.docx', data, start=70000)
        for p in ('Projeler/İmalat 2026/Ölçüler.docx', 'Projeler/İmalat 2026', 'Projeler'):
            im.delete(p)
        s = self.scan(im)
        i = self.one(s, 'Ölçüler.docx')
        self.assertEqual(i.folder, 'stick.img\\Projeler\\İmalat 2026')
        self.assertRecovers(s, i, data)

    def test_many_files_in_a_deleted_folder(self):
        """The folder itself spans several clusters, and its chain is gone."""
        im = self.stick(clusters=3000)
        im.mkdir('Foto', start=200)
        names = [f'Foto/resim {n:02}.png' for n in range(20)]
        for n, p in enumerate(names):
            im.write(p, samples.png(8, n), start=300)
        self.assertGreater(len(im.chain(200)), 2)
        for p in names:
            im.delete(p)
        im.delete('Foto')
        s = self.scan(im)
        found = [i for i in s.items.values() if i.state == OK]
        self.assertGreaterEqual(len(found), 5)  # its first cluster at least; the rest was not stored next to it
        self.assertTrue(all(i.folder == 'stick.img\\Foto' for i in found))

    def test_folder_filter(self):
        im = self.stick(clusters=3000)
        for d in ('Scans', 'Scans/Alt', 'Scans2', 'ISTANBUL'):
            im.mkdir(d)
        for n, p in enumerate(('kok.png', 'Scans/bir.png', 'Scans/Alt/iki.png', 'Scans2/uc.png', 'ISTANBUL/dort.png')):
            im.write(p, samples.png(10, n))
            im.delete(p)
        self.assertEqual(self.names(self.scan(im, 'scans')), {'bir.png', 'iki.png'})
        self.assertEqual(self.names(self.scan(im, 'SCANS\\alt')), {'iki.png'})
        im.delete('ISTANBUL')  # its first letter is erased with the entry
        self.assertEqual(self.names(self.scan(im, 'Istanbul')), {'dort.png'})
        s = self.scan(im, 'Yok')
        self.assertFalse(s.items)
        self.assertIn('No folder called "Yok"', s.notes[-1])

    def test_type_filter(self):
        im = self.stick(clusters=3000)
        for p, d in (('a.png', samples.png(9)), ('b.pdf', samples.pdf()), ('c.docx', samples.docx())):
            im.write(p, d)
            im.delete(p)
        self.assertEqual(self.names(self.scan(im, groups=['pictures', 'word'])), {'a.png', 'c.docx'})

    def test_renamed_file_is_not_a_loss(self):
        im = self.stick(clusters=3000)
        im.write('Eski ad.pdf', samples.pdf())
        im.rename_away('Eski ad.pdf')
        s = self.scan(im)
        self.assertFalse(s.items)
        self.assertIn('1 old name was left out', s.notes[0])

    def test_whole_disk_image(self):
        im, data = self.stick(clusters=3000), samples.pdf()
        im.write('IMAGE.PDF', data)
        im.delete('IMAGE.PDF')
        im.f.flush()
        with open(im.path, 'rb') as f:
            inner = f.read()
        mbr = bytearray(512)
        mbr[446 + 4], mbr[510:512] = 0x0C, b'\x55\xaa'
        mbr[446 + 8:446 + 12] = (2048).to_bytes(4, 'little')
        path = self.path('disk.img')
        with open(path, 'wb') as f:
            f.write(mbr.ljust(2048 * 512, b'\0') + inner)
        s = self.scan(path)
        self.assertRecovers(s, self.one(s, '_MAGE.PDF'), data)


if __name__ == '__main__':
    unittest.main()
