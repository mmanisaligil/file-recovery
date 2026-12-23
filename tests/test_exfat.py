import unittest

from recovery.checks import CHECK, DAMAGED, GONE, OK
from recovery.exfat import set_checksum

from . import images, samples
from .base import Case


class ExFatTest(Case):
    def stick(self, **kw):
        return self.image(images.ExFat, **kw)

    def test_checksum_against_a_known_record(self):
        """Worked by hand from the specification: rotate right by one, add the byte, skip bytes 2 and 3."""
        self.assertEqual(set_checksum(b'\x85\x02\xff\xff\x01'), ((0x85 >> 1 | 0x8000) + 2 >> 1) + 1)

    def test_contiguous_file(self):
        im, data = self.stick(), samples.pdf()
        im.write('IMAGE.PDF', data)
        im.write('kalan.txt', b'still here' * 100)
        im.delete('IMAGE.PDF')
        s = self.scan(im)
        self.assertEqual(self.names(s), {'IMAGE.PDF'})  # the whole name survives, unlike on FAT32
        i = self.one(s, 'IMAGE.PDF')
        self.assertEqual((i.state, i.modified, i.notes), (OK, '2026-12-20 14:30', []))
        self.assertRecovers(s, i, data)

    def test_start_above_65535(self):
        im, data = self.stick(clusters=72000, spc_shift=0), samples.pdf(1, 5000)
        im.write('Uzak.pdf', data, start=70000)
        im.delete('Uzak.pdf')
        s = self.scan(im)
        self.assertRecovers(s, self.one(s, 'Uzak.pdf'), data)

    def test_fragmented_file_with_its_old_chain(self):
        im, data = self.stick(), samples.docx(pad=40000)
        n = im.need(len(data))
        im.write('Teklif.docx', data, clusters=[100, 101, 300, 301, 302] + list(range(200, 195 + n)))
        im.delete('Teklif.docx')
        s = self.scan(im)
        i = self.one(s, 'Teklif.docx')
        self.assertEqual((i.state, i.facts['pieces']), (OK, 3))
        self.assertRecovers(s, i, data)

    def test_fragmented_file_without_its_chain(self):
        im, data = self.stick(), samples.docx(pad=40000)
        n = im.need(len(data))
        cl = [100, 101, 300, 301, 302] + list(range(200, 195 + n))
        im.write('Teklif.docx', data, clusters=cl)
        im.delete('Teklif.docx')
        for c in cl:
            im.set(c, 0)
        self.assertEqual(self.one(self.scan(im), 'Teklif.docx').state, DAMAGED)

    def test_overwritten(self):
        im = self.stick()
        a, b = im.write('yarim.pdf', samples.pdf()), im.write('tam.pdf', samples.pdf(seed=8))
        im.delete('yarim.pdf')
        im.delete('tam.pdf')
        im.write('yeni.bin', samples.noise(im.cluster * 2), clusters=a[2:4])
        im.write('yeni2.bin', samples.noise(im.cluster * len(b)), clusters=b)
        s = self.scan(im)
        self.assertEqual(self.one(s, 'yarim.pdf').state, DAMAGED)
        self.assertEqual(self.one(s, 'tam.pdf').state, GONE)

    def test_long_turkish_names_and_deleted_subfolder(self):
        im, data = self.stick(), samples.png(60)
        name = 'Şantiye fotoğrafları – ığdır çalışması ' * 4 + 'İÇ.png'
        im.mkdir('Proje')
        im.mkdir('Proje/İmalat')
        im.write('Proje/İmalat/' + name, data)
        for p in ('Proje/İmalat/' + name, 'Proje/İmalat', 'Proje'):
            im.delete(p)
        s = self.scan(im, 'proje')
        i = self.one(s, name)
        self.assertEqual(i.folder, 'stick.img\\Proje\\İmalat')
        self.assertRecovers(s, i, data)
        self.assertFalse(self.scan(im, 'Başka').items)

    def test_never_written_tail_reads_as_zeros(self):
        """Space past the written length still holds old data. It must not leak into the recovered file."""
        im = self.stick()
        im.write('veri.dat', b'\xaa' * 10000, valid=5000)
        im.delete('veri.dat')
        s = self.scan(im)
        i = self.one(s, 'veri.dat')
        self.assertEqual(i.state, CHECK)
        self.assertEqual(self.saved(self.recover(s, [i])[0]), b'\xaa' * 5000 + bytes(5000))

    def test_damaged_record_is_not_trusted(self):
        im = self.stick()
        im.write('IMAGE.PDF', samples.pdf())
        o = next(im.sets(im.root))[0]
        im.delete('IMAGE.PDF')
        im.put(o + 52, b'\x55')
        self.assertFalse(self.scan(im).items)


if __name__ == '__main__':
    unittest.main()
