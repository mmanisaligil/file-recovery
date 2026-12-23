"""Folders that every source must leave alone. Each person lists their own in a file outside this project."""
import os
import re

SETTING = os.path.join(os.path.expanduser('~'), '.file-recovery', 'private-folders.txt')


class SettingError(Exception):
    """The list exists but can't be followed. The tool must not start, or it could show what was meant to stay hidden."""


def load(path=None):
    """The folders in the list, one per line. No file means no private folders."""
    path = path or SETTING
    try:
        with open(path, encoding='utf-8-sig') as f:
            lines = [line.strip().strip('"') for line in f]
    except FileNotFoundError:
        return []
    except (OSError, ValueError):
        raise SettingError(f'The list of private folders can\'t be read: {path}') from None
    folders = [line for line in lines if line and not line.startswith('#')]
    for n, line in enumerate(lines, 1):
        if line in folders and not re.match(r'[A-Za-z]:[\\/]+[^\\/]', line):
            raise SettingError(f'Line {n} of {path} is not a full folder path such as D:\\Private.')
    return folders


def _norm(p):
    p = p.replace('/', '\\')
    for lead in ('\\\\?\\', '\\\\.\\'):
        if p.startswith(lead):
            p = p[4:]
    # Windows ignores trailing dots and spaces in names, so 'Folder.' is 'Folder'.
    p = '\\'.join(part.rstrip('. ') if part.strip('. ') else part for part in p.split('\\'))
    return os.path.normcase(os.path.normpath(p)).rstrip('\\')


def is_private(path, private):
    """True for a private folder and everything in it, also when reached through a link or a short name."""
    roots = [_norm(r) for r in private]
    if not roots:
        return False

    def inside(p):
        return any(p == r or p.startswith(r + '\\') for r in roots)

    # The written path is tested first, so a private path is never looked up on disk.
    if inside(_norm(path)):
        return True
    try:
        return inside(_norm(os.path.realpath(path)))
    except (OSError, ValueError):
        return False
