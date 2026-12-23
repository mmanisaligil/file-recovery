"""A stand-in for the PC: fixture folders and image files instead of real drives, bins and Office folders."""
import os
from unittest import mock

from recovery import source
from recovery.drives import Computer

PRIVATE = [r'C:\Private papers']

from . import samples


class FakePC(Computer):
    """`disks` maps a drive letter that does not exist here to (image path, format, label)."""

    private = PRIVATE

    def __init__(self, root, disks=None):
        self.root, self.disks, self.system = str(root), disks or {}, 'C:'

    def info(self, letter):
        if letter == 'C:':
            return dict(letter='C:', fs='NTFS', label='Windows', type=3, size=512 * 10**9)
        if letter in self.disks:
            path, fs, label = self.disks[letter]
            return dict(letter=letter, fs=fs, label=label, type=2, size=os.path.getsize(path) if os.path.exists(path) else 0)
        return dict(letter=letter, fs='', label='', type=1, size=0)

    def drives(self):
        return [self.info(d) for d in ['C:', *self.disks]]

    def recycle_bin(self, letter):
        return os.path.join(self.root, 'bin' if letter == 'C:' else 'no-bin')

    def office_folders(self):
        return [('Unsaved drafts', os.path.join(self.root, 'UnsavedFiles')), ('Word', os.path.join(self.root, 'Word')),
                ('Excel', os.path.join(self.root, 'Excel')), ('Temporary files', os.path.join(self.root, 'Temp'))]

    def output_default(self):
        return os.path.join(self.root, 'Recovered files')

    def plug_in(self):
        """Opening one of the fake letters opens its image, by the same path a real drive takes."""
        def fake(path, *a, **k):
            if isinstance(path, str) and path.startswith('\\\\.\\'):
                letter = path[4:6]
                if letter not in self.disks:
                    raise FileNotFoundError(path)
                path = self.disks[letter][0]
                if path == 'denied':
                    raise PermissionError(path)
            return open(path, *a, **k)
        return mock.patch.object(source, 'open', fake, create=True)


def put(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'wb') as f:
        f.write(data)


def fill_bin(root):
    """A Recycle Bin with plain files, a deleted folder, a private item and a leftover record."""
    b = os.path.join(root, 'bin', 'S-1-5-21-1')

    def pair(code, original, data, version=2):
        ext = os.path.splitext(original)[1]
        put(os.path.join(b, f'$I{code}{ext}'), samples.recycle_info(original, len(data or b''), version=version))
        if data is not None:
            put(os.path.join(b, f'$R{code}{ext}'), data)
    pair('AAAAAA', r'C:\Users\Test\Documents\Teklif şartnamesi.docx', samples.docx('Teklif şartnamesi'))
    pair('BBBBBB', r'C:\Users\Test\Pictures\tatil.jpg', samples.fixture('photo.jpg'), 1)
    pair('CCCCCC', PRIVATE[0] + r'\secret.pdf', samples.pdf())
    pair('DDDDDD', r'C:\Users\Test\Documents\kayip.xlsx', None)
    pair('FFFFFF', r'C:\Users\Test\Documents\çizim.dwg', samples.noise(5000))
    put(os.path.join(b, '$IEEEEEE'), samples.recycle_info(r'C:\Users\Test\Documents\Eski proje', 0))
    put(os.path.join(b, '$REEEEEE', 'alt', 'liste.xlsx'), samples.xlsx('Liste'))
    put(os.path.join(b, 'desktop.ini'), b'[.ShellClassInfo]')


def fill_office(root):
    put(os.path.join(root, 'Word', 'AutoRecovery save of Rapor.asd'), samples.docx('Kaydedilmemiş rapor'))
    put(os.path.join(root, 'Word', 'STARTUP', 'addin.docm'), samples.docx('eklenti'))
    put(os.path.join(root, 'Word', '~$Rapor.docx'), b'\x04Test' + bytes(157))
    put(os.path.join(root, 'Excel', 'Bütçe123', 'Bütçe((Autosaved-31)).xlsx'), samples.xlsx('Bütçe'))
    put(os.path.join(root, 'Temp', '~WRL0003.tmp'), samples.docx('Geçici'))
    put(os.path.join(root, 'Temp', '~WRS0004.tmp'), bytes(1536))
    put(os.path.join(root, 'Temp', 'unrelated.docx'), samples.docx('başka'))
