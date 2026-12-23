"""Recycle Bin: each deleted item is a pair, $I... (original path, size, date) and $R... (the contents)."""
import os
import stat
import struct
from datetime import datetime, timedelta, timezone

from .private import is_private

REPARSE = getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0x400)


def parse_info(b):
    """(original path, size, deletion time) from a $I record, or None."""
    if len(b) < 28:
        return None
    version, size, ft = struct.unpack_from('<QQQ', b)
    if version == 1:
        raw = b[24:24 + 520]
    elif version == 2:
        raw = b[28:28 + struct.unpack_from('<I', b, 24)[0] * 2]
    else:
        return None
    path = raw[:len(raw) // 2 * 2].decode('utf-16le', 'replace').split('\0')[0]
    if not path:
        return None
    try:
        when = datetime(1601, 1, 1, tzinfo=timezone.utc) + timedelta(microseconds=ft // 10)
        when = when.astimezone().strftime('%Y-%m-%d %H:%M')
    except (OverflowError, OSError, ValueError):
        when = ''
    return path, size, when


def is_link(entry):
    try:
        return entry.is_symlink() or bool(entry.stat(follow_symlinks=False).st_file_attributes & REPARSE)
    except OSError:
        return True


def walk(root, stopped=lambda: False, depth=64, skip=lambda p: False):
    """Files under `root`, never following links. Yields (path, parts below root)."""
    todo = [(root, [])]
    while todo and not stopped():
        folder, parts = todo.pop()
        if skip(folder):
            continue
        try:
            with os.scandir(folder) as it:
                entries = list(it)
        except OSError:
            continue
        for e in entries:
            if is_link(e):
                continue
            if e.is_dir(follow_symlinks=False):
                if len(parts) < depth:
                    todo.append((e.path, parts + [e.name]))
            else:
                yield e.path, parts + [e.name]


def find(root, private, stopped=lambda: False):
    """Yield a dict for every deleted file in the Recycle Bin folder `root`, then 'denied' if some was closed to us."""
    denied = False
    try:
        with os.scandir(root) as it:
            bins = [e.path for e in it if e.is_dir(follow_symlinks=False) and not is_link(e)]
    except FileNotFoundError:
        return
    except OSError:
        yield 'denied'
        return
    for folder in bins:
        try:
            with os.scandir(folder) as it:
                entries = {e.name.upper(): e for e in it}
        except OSError:
            denied = True
            continue
        for name, e in entries.items():
            if stopped():
                return
            if not name.startswith('$I'):
                continue
            try:
                with open(e.path, 'rb') as f:
                    info = parse_info(f.read(70000))
            except OSError:
                info = None
            if not info:
                continue
            original, size, when = info
            # The private check comes before anything else is opened.
            if is_private(original, private):
                continue
            twin = entries.get('$R' + name[2:])
            if twin is None:
                yield dict(original=original, size=size, deleted=when, path=None)
            elif is_link(twin):
                continue
            elif twin.is_dir(follow_symlinks=False):
                for path, parts in walk(twin.path, stopped):
                    inner = original.rstrip('\\') + '\\' + '\\'.join(parts)
                    if not is_private(inner, private):
                        yield dict(original=inner, size=None, deleted=when, path=path)
            else:
                yield dict(original=original, size=size, deleted=when, path=twin.path)
    if denied:
        yield 'denied'
