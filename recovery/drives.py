"""Drive information from Windows, and the settings that tests replace with fixture folders."""
import ctypes
import os

from . import office
from .private import load

MISSING, REMOVABLE, FIXED, NETWORK = (0, 1), 2, 3, 4


def volume_info(letter):
    """{'fs', 'label', 'type', 'size'} for a drive such as 'D:'. fs is '' when it can't be read."""
    k = ctypes.windll.kernel32
    old = k.SetErrorMode(1)  # no "insert a disk" pop-ups
    try:
        root = letter + '\\'
        label, fs = ctypes.create_unicode_buffer(261), ctypes.create_unicode_buffer(261)
        ok = k.GetVolumeInformationW(root, label, 261, None, None, None, fs, 261)
        total = ctypes.c_ulonglong(0)
        k.GetDiskFreeSpaceExW(root, None, ctypes.byref(total), None)
        return dict(letter=letter, fs=fs.value if ok else '', label=label.value if ok else '',
                    type=k.GetDriveTypeW(root), size=total.value)
    finally:
        k.SetErrorMode(old)


class Computer:
    """What the tool may look at. Tests and the demo replace this so no real folder is touched."""

    def __init__(self):
        self.private = load()
        self.system = (os.environ.get('SystemDrive') or 'C:').upper()

    def drives(self):
        mask = ctypes.windll.kernel32.GetLogicalDrives()
        out = []
        for i in range(26):
            if mask >> i & 1:
                d = self.info(chr(65 + i) + ':')
                if d['type'] in (REMOVABLE, FIXED) and (d['fs'] or d['type'] == REMOVABLE):
                    out.append(d)
        return out

    def info(self, letter):
        return volume_info(letter)

    def recycle_bin(self, letter):
        return letter + '\\$Recycle.Bin'

    def office_folders(self):
        return office.configured_folders() + office.default_folders()

    def output_default(self):
        return os.path.join(os.path.expanduser('~'), 'Recovered files')
