"""Runs the real interface on made-up drives: python -m tests.demo [folder] [--port N] [--no-browser]

U: is a FAT32 stick, V: an exFAT stick, W: a stick with nothing on it, X: refuses access, Y: has just been
pulled out, and C: is a folder of fixtures.
No real drive, Recycle Bin or Office folder is opened. A slow reader makes progress visible.
"""
import os
import sys
import tempfile
import time

from recovery.__main__ import main
from recovery.source import Source

from . import fakes, images, samples


def fill(im, big):
    for d in ('Scans', 'Scans/Invoices', 'Photos', 'Drawings'):
        im.mkdir(d)
    keep = im.write('Scans/still here.pdf', samples.pdf())
    files = {'IMAGE.PDF': samples.pdf(3, 300000 if big else 60000), 'Scans/Signed contract.pdf': samples.pdf(picture=samples.fixture('photo.jpg')),
             'Scans/Invoices/Invoice December 2026.pdf': samples.pdf(1, 5000, 11), 'Scans/Quotation.docx': samples.docx('Dear customer,\nPlease find our quotation below.'),
             'Scans/Price list.xlsx': samples.xlsx('Total'), 'Photos/Beach.jpg': samples.fixture('photo.jpg'),
             'Photos/Scan 04.tif': samples.fixture('scan.tif'), 'Photos/logo.png': samples.png(120), 'Presentation.pptx': samples.pptx('Year-end review'),
             'notes.txt': 'Call tomorrow: Zoë, Jürgen, Ayşe'.encode(), 'Old report.doc': samples.ole(),
             'Scans/Half overwritten.pdf': samples.pdf(1, 40000, 21), 'Scans/Overwritten.pdf': samples.pdf(1, 30000, 22),
             'Drawings/' + 'Door assembly drawing revision ' * 4 + 'final.dwg': samples.noise(40000)}
    at = {}
    for n, d in files.items():
        at[n] = im.write(n, d)
    for n in range(500 if big else 0):
        im.write(f'IMG_{n:04}.PNG' if n % 2 else f'D{n:07}.PNG', samples.png(12, n))
    for n in files:
        im.delete(n)
    for n in range(500 if big else 0):
        im.delete(f'IMG_{n:04}.PNG' if n % 2 else f'D{n:07}.PNG')
    a, b = at['Scans/Half overwritten.pdf'], at['Scans/Overwritten.pdf']
    im.write('Scans/new.bin', samples.noise(im.cluster * 3), clusters=a[4:7])
    im.write('Scans/new2.bin', samples.noise(im.cluster * len(b)), clusters=b)
    far = im.count - 600
    for d in (samples.pdf(2, 9000, 31), samples.fixture('progressive.jpg'), samples.xlsx('Untitled table'), samples.fixture('photo.jpg')[:50000]):
        im.store(list(range(far, far + im.need(len(d)))), d)  # contents only, listed in no folder
        far += im.need(len(d)) + 3
    im.f.flush()
    return keep


def build(root):
    fat = images.Fat32(os.path.join(root, 'stick.img'), clusters=140000, spc=2)
    fat.next = 66000
    fill(fat, True)
    ex = images.ExFat(os.path.join(root, 'exfat.img'), clusters=4000)
    fill(ex, False)
    empty = images.Fat32(os.path.join(root, 'empty.img'), clusters=3000)
    empty.f.flush()
    fakes.fill_bin(root)
    fakes.fill_office(root)
    return fakes.FakePC(root, {'U:': (fat.path, 'FAT32', 'USB STICK'), 'V:': (ex.path, 'exFAT', 'CAMERA'),
                               'W:': (empty.path, 'FAT32', 'EMPTY'), 'X:': ('denied', 'FAT32', 'LOCKED'),
                               'Y:': ('pulled out', 'FAT32', 'PULLED')})


if __name__ == '__main__':
    folder = sys.argv.pop(1) if len(sys.argv) > 1 and not sys.argv[1].startswith('-') else tempfile.mkdtemp(prefix='recovery-demo-')
    os.makedirs(folder, exist_ok=True)
    pc = build(folder)
    print('Demo files are in', folder)
    real = Source.read

    def slow(self, off, n):
        time.sleep(0.004)
        return real(self, off, n)
    Source.read = slow
    with pc.plug_in():
        sys.exit(main(pc))
