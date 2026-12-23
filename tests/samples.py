"""Small, valid files of each type, made with the standard library. Pictures that need an encoder are in fixtures/."""
import io
import os
import random
import struct
import zipfile
import zlib

HERE = os.path.join(os.path.dirname(__file__), 'fixtures')


def fixture(name):
    with open(os.path.join(HERE, name), 'rb') as f:
        return f.read()


def noise(n, seed=1):
    return random.Random(seed).randbytes(n)


def png(side=80, seed=1):
    def chunk(t, d):
        return struct.pack('>I', len(d)) + t + d + struct.pack('>I', zlib.crc32(t + d))
    rnd = random.Random(seed)
    rows = b''.join(b'\0' + rnd.randbytes(side * 3) for _ in range(side))
    return b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', side, side, 8, 2, 0, 0, 0)) + \
        chunk(b'IDAT', zlib.compress(rows)) + chunk(b'IEND', b'')


def bmp(side=40):
    row = noise(side * 3).ljust(-(-side * 3 // 4) * 4, b'\0')
    return b'BM' + struct.pack('<IIIIiiHHIIiiII', 54 + len(row) * side, 0, 54, 40, side, side, 1, 24, 0,
                               len(row) * side, 2835, 2835, 0, 0) + row * side


def heic(n=9000):
    def box(t, d):
        return struct.pack('>I', len(d) + 8) + t + d
    return box(b'ftyp', b'heic\0\0\0\0mif1heic') + box(b'meta', bytes(4) + noise(200)) + box(b'mdat', noise(n))


def _zip(parts, seed, pad):
    out = io.BytesIO()
    parts = {'[Content_Types].xml': '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>',
             **parts, 'docProps/thumbnail.bin': noise(pad, seed)}
    with zipfile.ZipFile(out, 'w') as z:
        for name, text in parts.items():  # a fixed date keeps the bytes the same every time
            z.writestr(zipfile.ZipInfo(name, (2026, 12, 20, 14, 30, 0)), text, zipfile.ZIP_DEFLATED)
    return out.getvalue()


W = 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'
S = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'
A = 'http://schemas.openxmlformats.org/drawingml/2006/main'


def docx(text='Merhaba dünya', pad=9000, seed=2):
    return _zip({'word/document.xml': f'<w:document xmlns:w="{W}"><w:body><w:p><w:r><w:t>{text}</w:t></w:r></w:p>'
                                      '</w:body></w:document>'}, seed, pad)


def xlsx(text='Toplam', pad=9000, seed=3):
    return _zip({'xl/workbook.xml': f'<workbook xmlns="{S}"/>',
                 'xl/sharedStrings.xml': f'<sst xmlns="{S}"><si><t>{text}</t></si></sst>',
                 'xl/worksheets/sheet1.xml': f'<worksheet xmlns="{S}"><sheetData><row r="1"><c r="A1" t="s"><v>0</v></c>'
                                             '<c r="B1"><v>42</v></c></row></sheetData></worksheet>'}, seed, pad)


def pptx(text='Sunum', pad=9000, seed=4):
    return _zip({'ppt/presentation.xml': '<p/>',
                 'ppt/slides/slide1.xml': f'<s xmlns:a="{A}"><a:p><a:r><a:t>{text}</a:t></a:r></a:p></s>'}, seed, pad)


def pdf(pages=2, pad=20000, seed=5, picture=b''):
    """A real PDF with a cross-reference table; `pad` bytes of incompressible page data make it span clusters."""
    objs = [b'<</Type/Catalog/Pages 2 0 R>>',
            b'<</Type/Pages/Count %d/Kids[%s]>>' % (pages, b' '.join(b'%d 0 R' % (4 + i * 2) for i in range(pages))),
            b'<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>']
    for i in range(pages):
        body = zlib.compress(b'BT /F1 24 Tf 72 700 Td (Page %d) Tj ET\n%%' % (i + 1) + noise(pad, seed + i).hex().encode())
        objs += [b'<</Type/Page/Parent 2 0 R/MediaBox[0 0 612 792]/Resources<</Font<</F1 3 0 R>>>>/Contents %d 0 R>>'
                 % (5 + i * 2), b'<</Filter/FlateDecode/Length %d>>\nstream\n' % len(body) + body + b'\nendstream']
    if picture:
        objs.append(b'<</Type/XObject/Subtype/Image/Filter/DCTDecode/Length %d>>\nstream\n' % len(picture) + picture
                    + b'\nendstream')
    out, where = bytearray(b'%PDF-1.4\n%\xe2\xe3\xcf\xd3\n'), []
    for i, o in enumerate(objs, 1):
        where.append(len(out))
        out += b'%d 0 obj\n' % i + o + b'\nendobj\n'
    x = len(out)
    out += b'xref\n0 %d\n0000000000 65535 f \n' % (len(objs) + 1) + b''.join(b'%010d 00000 n \n' % w for w in where)
    out += b'trailer\n<</Size %d/Root 1 0 R>>\nstartxref\n%d\n%%%%EOF\n' % (len(objs) + 1, x)
    return bytes(out)


def ole(stream='WordDocument', n=9000, seed=6):
    """A minimal old Office container holding one stream of n bytes."""
    data = noise(n, seed)
    k = -(-n // 512)
    fat = [0xFFFFFFFD, 0xFFFFFFFE] + [i + 3 for i in range(k)]
    fat[-1] = 0xFFFFFFFE
    fat += [0xFFFFFFFF] * (128 - len(fat))

    def rec(name, typ, start, size):
        u = (name + '\0').encode('utf-16le')
        return u.ljust(64, b'\0') + struct.pack('<HBBIII', len(u), typ, 1, 0xFFFFFFFF, 0xFFFFFFFF,
                                                1 if typ == 5 else 0xFFFFFFFF) + bytes(36) + struct.pack('<IQ', start, size)
    head = b'\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1' + bytes(16) + struct.pack('<HHHHH', 0x3E, 3, 0xFFFE, 9, 6) + bytes(10)
    head += struct.pack('<IIIIIIII', 1, 1, 0, 4096, 0xFFFFFFFE, 0, 0xFFFFFFFE, 0) + struct.pack('<I', 0)
    head = head.ljust(512, b'\xff')
    folder = rec('Root Entry', 5, 0xFFFFFFFE, 0) + rec(stream, 2, 2, n) + bytes(256)
    return head + struct.pack('<128I', *fat) + folder + data.ljust(k * 512, b'\0')


def recycle_info(original, size, when=134107450000000000, version=2):
    u = (original + '\0').encode('utf-16le')
    if version == 1:
        return struct.pack('<QQQ', 1, size, when) + u.ljust(520, b'\0')
    return struct.pack('<QQQI', 2, size, when, len(u) // 2) + u
