"""What the page may show of a file. Pictures and PDFs go out as bytes, documents only as plain text."""
import io
import re
import zipfile
from xml.etree import ElementTree

from .checks import sniff

SHOWN = {'jpg': 'image/jpeg', 'png': 'image/png', 'gif': 'image/gif', 'bmp': 'image/bmp', 'webp': 'image/webp',
         'pdf': 'application/pdf'}
LIMIT = 200 << 20
PART = 32 << 20   # largest document part that is unpacked
TEXT = 20000


def media(content):
    """(content type or None, kind), judged by the contents alone."""
    head = content.read(0, 1024)
    kind = sniff(head) or ('pdf' if b'%PDF-' in head else '')
    return (SHOWN.get(kind) if content.size <= LIMIT else None), kind


def nothing(why):
    return dict(show='none', why=why)


def describe(content):
    mime, kind = media(content)
    if mime:
        return dict(show='pdf' if kind == 'pdf' else 'image')
    if content.size > LIMIT:
        return nothing('This file is too large to preview. Recover it to open it.')
    if kind == 'zip':
        try:
            return _office(content.read(0, content.size))
        except Exception:  # damaged archives fail in many ways, and none of them matter beyond this message
            return nothing('The text inside could not be read.')
    if not kind:
        head = content.read(0, TEXT)
        text = _text(head)
        if text is not None:
            return dict(show='text', text=text, cut=content.size > len(head))
    if kind in ('tiff', 'heic'):
        return nothing('Browsers can\'t show this picture format. Recover it and open it in Photos.')
    return nothing('There is no preview for this type. Recover it to open it.')


def _text(b):
    if b[:2] in (b'\xff\xfe', b'\xfe\xff'):
        return b[:len(b) // 2 * 2].decode('utf-16', 'replace')
    if any(c < 32 and c not in (9, 10, 12, 13) for c in b):
        return None
    try:
        return b.decode('utf-8')
    except UnicodeDecodeError as e:
        return b.decode('utf-8', 'ignore') if e.start > len(b) - 4 else b.decode('cp1254', 'replace')


def _tag(e):
    return e.tag.rsplit('}', 1)[-1]


def _part(z, name):
    with z.open(name) as f:
        b = f.read(PART + 1)
    if len(b) > PART:
        raise ValueError('too large')
    return ElementTree.fromstring(b)


def _numbered(names, pattern):
    return sorted((n for n in names if re.fullmatch(pattern, n)), key=lambda n: int(re.search(r'\d+', n)[0]))


def _office(b):
    with zipfile.ZipFile(io.BytesIO(b)) as z:
        names = z.namelist()
        if 'word/document.xml' in names:
            return _word(_part(z, 'word/document.xml'))
        slides = _numbered(names, r'ppt/slides/slide\d+\.xml')
        if slides:
            out = []
            for i, n in enumerate(slides[:50], 1):
                out.append(f'Slide {i}\n' + '\n'.join(t.text for t in _part(z, n).iter() if _tag(t) == 't' and t.text))
            return dict(show='text', text='\n\n'.join(out), cut=len(slides) > 50)
        sheets = _numbered(names, r'xl/worksheets/sheet\d+\.xml')
        if sheets:
            shared = []
            if 'xl/sharedStrings.xml' in names:
                shared = [''.join(t.text or '' for t in si.iter() if _tag(t) == 't')
                          for si in _part(z, 'xl/sharedStrings.xml') if _tag(si) == 'si']
            return _sheet(_part(z, sheets[0]), shared, len(sheets) > 1)
    return nothing('There is no preview for this type. Recover it to open it.')


def _word(root):
    lines, n = [], 0
    for p in root.iter():
        if _tag(p) == 'p':
            lines.append(''.join(t.text or '' if _tag(t) == 't' else '\t' if _tag(t) == 'tab' else '' for t in p.iter()))
            n += len(lines[-1])
            if n > TEXT:
                break
    return dict(show='text', text='\n'.join(lines).strip() or '(This document has no text.)', cut=n > TEXT)


def _sheet(root, shared, more):
    rows = []
    for row in root.iter():
        if _tag(row) != 'row':
            continue
        cells = {}
        for c in row:
            col = 0
            for ch in re.match(r'[A-Z]*', c.get('r', ''))[0]:
                col = col * 26 + ord(ch) - 64
            v = ''.join(t.text or '' for t in c.iter() if _tag(t) in ('v', 't'))
            if c.get('t') == 's' and v.isdigit() and int(v) < len(shared):
                v = shared[int(v)]
            cells[(col or len(cells) + 1) - 1] = v
        rows.append([cells.get(i, '') for i in range(min(max(cells, default=-1) + 1, 20))])
        if len(rows) >= 50:
            break
    return dict(show='table', rows=rows, cut=len(rows) >= 50 or more)
