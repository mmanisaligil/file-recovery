"""Recycle Bin, unsaved Office files, the private folder and the rules for saving. Fixture folders only."""
import os
import unittest

from recovery import office
from recovery.checks import CHECK, GONE, OK
from recovery.private import SettingError, is_private, load
from recovery.save import Recovery, check_folder, safe_name
from recovery.scan import Problem, parse_target, plan

from . import fakes, images, samples
from .base import Case, sha
from .fakes import PRIVATE


class PcTest(Case):
    def setUp(self):
        super().setUp()
        fakes.fill_bin(self.tmp)
        fakes.fill_office(self.tmp)

    def test_recycle_bin(self):
        s = self.scan('C:\\')
        found = {i.name: i for i in s.items.values() if i.source == 'recycle'}
        self.assertEqual(set(found), {'Teklif şartnamesi.docx', 'tatil.jpg', 'kayip.xlsx', 'çizim.dwg', 'liste.xlsx'})
        i = found['Teklif şartnamesi.docx']
        self.assertEqual((i.state, i.folder), (OK, r'C:\Users\Test\Documents'))
        self.assertRegex(i.deleted, r'^202\d-\d\d-\d\d \d\d:\d\d$')
        self.assertEqual(found['tatil.jpg'].state, OK)
        self.assertEqual((found['kayip.xlsx'].state, found['kayip.xlsx'].can_recover), (GONE, False))
        self.assertEqual(found['çizim.dwg'].state, CHECK)
        self.assertEqual(found['liste.xlsx'].folder, r'C:\Users\Test\Documents\Eski proje\alt')
        self.assertRecovers(s, i, samples.docx('Teklif şartnamesi'), 'Teklif şartnamesi.docx')

    def test_private_item_is_hidden(self):
        s = self.scan('C:\\')
        shown = str(s.snapshot())
        self.assertNotIn('secret', shown)
        self.assertNotIn(PRIVATE[0].lower(), shown.lower())

    def test_folder_filter_on_the_bin(self):
        s = self.scan(r'C:\users\test\pictures', groups=['pictures'])
        self.assertEqual(self.names(s), {'tatil.jpg'})

    def test_office(self):
        s = self.scan('C:\\')
        found = {i.name: i for i in s.items.values() if i.source == 'office'}
        self.assertEqual(set(found), {'AutoRecovery save of Rapor.asd', 'Bütçe((Autosaved-31)).xlsx', '~WRL0003.tmp'})
        i = found['AutoRecovery save of Rapor.asd']
        self.assertEqual((i.state, i.save_as), (OK, 'AutoRecovery save of Rapor.docx'))
        self.assertRecovers(s, i, samples.docx('Kaydedilmemiş rapor'), 'AutoRecovery save of Rapor.docx')

    def test_missing_folders_are_normal(self):
        self.pc.root = self.path('nothing here')
        s = self.scan('C:\\')
        self.assertFalse(s.items)
        self.assertFalse(s.notes)

    def test_office_leftovers_in_the_typed_folder(self):
        fakes.put(self.path('docs', 'eski', '~WRL1234.tmp'), samples.docx('Yarım'))
        fakes.put(self.path('docs', 'normal.docx'), samples.docx('Duran belge'))
        found = list(office.find([], self.pc.private, extra=self.path('docs')))
        self.assertEqual([os.path.basename(p) for p, _ in found], ['~WRL1234.tmp'])

    def test_office_folder_inside_the_private_folder_is_skipped(self):
        self.assertEqual(list(office.find([('Word', self.path('Word'))], [self.tmp])), [])


class PrivateTest(Case):
    def test_spellings(self):
        p = PRIVATE[0]
        for v in (p, p.lower(), p + '\\', p + r'\a\b.pdf', p.replace('\\', '/'), '\\\\?\\' + p, p + '.', p + r'\..' + p[2:],
                  r'C:\Work\..' + p[2:]):
            self.assertTrue(is_private(v, PRIVATE), v)
        for v in ('C:\\', p + ' other', p + '2\\a', r'C:\Work'):
            self.assertFalse(is_private(v, PRIVATE), v)

    def test_list_of_private_folders(self):
        p = self.path('private-folders.txt')
        self.assertEqual(load(p), [])
        fakes.put(p, '\ufeff# mine\r\n\r\n"D:\\Özel evrak"\r\n  E:/Papers  \r\n'.encode())
        self.assertEqual(load(p), ['D:\\Özel evrak', 'E:/Papers'])
        self.assertTrue(is_private(r'e:\papers\a.pdf', load(p)))
        for bad in (b'Papers', b'D:\\', b'\xff\xfe\x00'):  # better not to start than to show what should be hidden
            fakes.put(p, bad)
            with self.assertRaises(SettingError, msg=bad):
                load(p)

    def test_can_not_be_scanned_or_saved_to(self):
        for v in (PRIVATE[0], PRIVATE[0] + r'\Scans'):
            with self.assertRaises(Problem) as e:
                parse_target(v, self.pc)
            self.assertEqual(e.exception.code, 'private')
        s = self.scan('C:\\')
        with self.assertRaises(Problem):
            check_folder(PRIVATE[0] + r'\out', s, self.pc)


class TargetTest(Case):
    def test_what_can_be_typed(self):
        self.pc.disks = {'U:': ('', 'FAT32', 'STICK'), 'V:': ('', 'NTFS', 'Data'), 'W:': ('', '', '')}
        for typed, shown in (('u', 'U:\\'), ('U:', 'U:\\'), ('"U:/Scans/"', 'U:\\Scans'), (' u:\\a\\..\\b ', 'U:\\b')):
            self.assertEqual(parse_target(typed, self.pc).shown, shown)
        t = parse_target(r'U:\Scans\IMAGE.PDF', self.pc)
        self.assertEqual((t.shown, t.lost_name), (r'U:\Scans', 'IMAGE.PDF'))
        for bad in ('', 'Scans', r'\\server\share', '\\\\.\\C:', 'U:Scans'):
            with self.assertRaises(Problem, msg=bad):
                parse_target(bad, self.pc)

    def test_plan_says_what_works(self):
        self.pc.disks = {'U:': ('', 'FAT32', 'STICK'), 'V:': ('', 'NTFS', 'Data'), 'W:': ('', '', '')}
        c = plan(parse_target('C:', self.pc), self.pc)
        self.assertEqual((c['raw'], c['office']), (False, True))
        self.assertIn('by this version', ' '.join(c['notes']))
        self.assertTrue(plan(parse_target('U:', self.pc), self.pc)['raw'])
        self.assertFalse(plan(parse_target('V:', self.pc), self.pc)['raw'])
        for v in 'WX':
            with self.assertRaises(Problem):
                plan(parse_target(v, self.pc), self.pc)


class SavingTest(Case):
    def deleted(self, name='IMAGE.PDF', data=None):
        im = self.image(images.Fat32, clusters=3000)
        im.write(name, data or samples.pdf())
        im.delete(name)
        im.f.flush()
        return im

    def test_source_volume_is_refused(self):
        """The scanned drive is reported as the one the test folder is on, so every folder here is refused."""
        im = self.deleted()
        letter = self.tmp[:2].upper()
        self.pc.disks = {'U:': (im.path, 'FAT32', 'STICK')}
        with self.pc.plug_in():
            s = self.scan('U:\\')
            i = self.one(s, '_MAGE.PDF')
            with self.assertRaises(Problem) as e:
                Recovery(s, [i.id], 'U:\\out', self.pc)
            self.assertIn('the drive you are recovering from', str(e.exception))
            s.target.volume = letter
            with self.assertRaises(Problem):
                Recovery(s, [i.id], self.path('out'), self.pc)
            s.target.volume = 'U:'
            self.assertRecovers(s, i, samples.pdf())

    def test_link_to_the_source_volume_is_refused(self):
        """A folder with another letter that is really on the source drive, judged by the volume, not the letter."""
        from unittest import mock
        from recovery import save
        with mock.patch.object(save.os.path, 'realpath', return_value='U:\\real'):
            self.assertTrue(save.same_volume(self.tmp, 'U:'))

    def test_existing_file_is_left_alone(self):
        s = self.scan(self.deleted())
        fakes.put(self.path('out', '_MAGE.PDF'), b'mine')
        for want in ('_MAGE (2).PDF', '_MAGE (3).PDF'):
            self.assertRecovers(s, self.one(s, '_MAGE.PDF'), samples.pdf(), want)
        with open(self.path('out', '_MAGE.PDF'), 'rb') as f:
            self.assertEqual(f.read(), b'mine')

    def test_another_stick_plugged_in(self):
        im = self.deleted()
        other = self.image(images.Fat32, name='other.img', clusters=5000)
        other.f.flush()
        self.pc.disks = {'U:': (im.path, 'FAT32', 'STICK')}
        with self.pc.plug_in():
            s = self.scan('U:\\')
            self.pc.disks['U:'] = (other.path, 'FAT32', 'STICK')
            r = Recovery(s, [i.id for i in s.items.values()], self.path('out'), self.pc)
            r.start().thread.join(30)
        self.assertEqual(r.status, 'failed')
        self.assertIn('different drive', r.problem)
        self.assertFalse(os.path.exists(self.path('out')))

    def test_space_reused_after_the_scan(self):
        im = self.deleted()
        s = self.scan(im)
        self.hashes.clear()
        im.write('NEW.BIN', samples.noise(4000), start=self.one(s, '_MAGE.PDF').facts['first_cluster'])
        im.f.flush()
        row = self.recover(s, list(s.items.values()))[0]
        self.assertEqual(row['state'], 'damaged')
        self.assertIn('after the scan', row['reason'])

    def test_drive_pulled_during_the_scan(self):
        self.pc.disks = {'U:': (self.deleted().path, 'FAT32', 'STICK')}
        from recovery.scan import Scan
        s = Scan(parse_target('U:\\', self.pc), [], False, self.pc)
        self.pc.disks = {}
        with self.pc.plug_in():
            s.start().thread.join(30)
        self.assertEqual((s.status, s.problem['code']), ('failed', 'removed'))

    def test_last_file_on_a_real_volume(self):
        """A raw volume only takes whole-sector reads and fails past its end, unlike an image file."""
        from unittest import mock
        from recovery.source import Source
        im, data = self.image(images.Fat32, clusters=3001), samples.png(40)
        size = os.path.getsize(im.path)
        self.assertNotEqual(size % 4096, 0)
        im.write('SON.PNG', data, start=im.count + 2 - im.need(len(data)))
        im.delete('SON.PNG')
        im.f.flush()
        real = Source._raw

        def strict(src, off, n):
            self.assertEqual((off % 512, n % 512), (0, 0))
            if off + n > size:
                raise OSError(5, 'past the end')
            return real(src, off, n)
        self.pc.disks = {'U:': (im.path, 'FAT32', 'STICK')}
        # The first read comes before the size is known, as on a real drive, and lies well inside it.
        with self.pc.plug_in(), mock.patch.object(Source, '_raw', strict):
            for deep in (False, True):
                s = self.scan('U:\\', deep=deep)
                self.assertRecovers(s, self.one(s, '_ON.PNG'), data)

    def test_access_denied(self):
        from recovery.scan import Scan
        self.pc.disks = {'U:': ('denied', 'FAT32', 'STICK')}
        with self.pc.plug_in():
            s = Scan(parse_target('U:\\', self.pc), [], False, self.pc)
            s.start().thread.join(30)
        self.assertEqual((s.status, s.problem['code']), ('failed', 'denied'))
        self.assertIn('Run as administrator', s.problem['text'])

    def test_unreadable_blocks(self):
        """A bad spot on the stick: the rest is recovered and the file is not called good."""
        from unittest import mock
        from recovery.source import Source
        im, data = self.image(images.Fat32, clusters=3000), samples.pdf()
        cl = im.write('Rapor.pdf', data)
        im.delete('Rapor.pdf')
        spot = im.off(cl[20]) // 4096 * 4096
        real = Source._raw

        def raw(src, off, n):
            if off < spot + 4096 and spot < off + n:
                raise OSError(5, 'read error')
            return real(src, off, n)
        with mock.patch.object(Source, '_raw', raw):
            s = self.scan(im)
            i = self.one(s, 'Rapor.pdf')
            self.assertEqual((i.state, i.reason), ('damaged', 'The drive could not read part of it.'))
            row = self.recover(s, [i])[0]
        got = self.saved(row)
        self.assertEqual((row['state'], len(got)), ('damaged', len(data)))
        self.assertEqual(sum(a != b for a, b in zip(got, data)) > 0, True)
        self.assertLessEqual(sum(a != b for a, b in zip(got, data)), 4096)

    def test_safe_names(self):
        for bad, good in (('a:b?.pdf', 'a_b_.pdf'), ('..\\x.pdf', '.._x.pdf'), ('CON.pdf', '_CON.pdf'), ('a. ', 'a'),
                          ('\ud800.pdf', '_.pdf'), ('Ölçü ğış.docx', 'Ölçü ğış.docx')):
            self.assertEqual(safe_name(bad), good)
        self.assertLess(len(safe_name('ü' * 255 + '.pdf')), 181)
        self.assertTrue(safe_name('ü' * 255 + '.pdf').endswith('.pdf'))


if __name__ == '__main__':
    unittest.main()
