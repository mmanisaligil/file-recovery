"""Unsaved Office files: AutoRecover copies, unsaved drafts and leftover temporary files."""
import os

from .checks import ext_of
from .private import is_private
from .recyclebin import walk

OFFICE = set('asd wbk doc docx docm rtf xls xlsx xlsm xlsb xar xlk ppt pptx pptm'.split())
# Settings and templates that live in the same folders but are not documents.
NOT_DOCUMENTS = {'startup', 'xlstart', 'addins', 'templates'}
SETTINGS = [('Word', ('AUTOSAVE-PATH', 'AutoRecoverPath')), ('Excel', ('AutoRecoverPath',)),
            ('PowerPoint', ('PathToAutoRecoveryInfo',))]
TEMP = 'Temporary files'


def configured_folders():
    """AutoRecover folders set in Office itself or by policy. Reads the registry only."""
    import winreg
    out = []
    for base in (r'Software\Microsoft\Office', r'Software\Policies\Microsoft\Office'):
        for version in ('16.0', '15.0', '14.0', '12.0'):
            for app, values in SETTINGS:
                try:
                    key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, rf'{base}\{version}\{app}\Options')
                except OSError:
                    continue
                with key:
                    for v in values:
                        try:
                            path = winreg.QueryValueEx(key, v)[0]
                        except OSError:
                            continue
                        if isinstance(path, str) and path.strip():
                            out.append((app, os.path.expandvars(path.strip())))
    return out


def default_folders():
    local, roaming = os.environ.get('LOCALAPPDATA', ''), os.environ.get('APPDATA', '')
    out = []
    if local:
        out.append(('Unsaved drafts', os.path.join(local, r'Microsoft\Office\UnsavedFiles')))
    if roaming:
        out += [(app, os.path.join(roaming, 'Microsoft', app)) for app in ('Word', 'Excel', 'PowerPoint')]
    if local:
        out.append((TEMP, os.path.join(local, 'Temp')))
    return out


def is_temp(name):
    """Names Office gives its working copies: ~WRL0001.tmp, ppt1A2B.tmp, 8 hex digits, or .asd and the like."""
    low = name.lower()
    if low.endswith(('.asd', '.wbk', '.xar', '.xlk')):
        return True
    if not low.endswith('.tmp'):
        return False
    stem = low[:-4]
    return stem.startswith(('~wr', 'ppt', '~df')) or (len(stem) == 8 and all(c in '0123456789abcdef' for c in stem))


def find(folders, private, stopped=lambda: False, extra=None):
    """Yield (path, where it came from). `extra` is a folder to search for leftover temporary files only."""
    seen = set()

    def skip(p):
        return is_private(p, private)

    todo = [(app, folder, 0 if app == TEMP else 3) for app, folder in folders]
    if extra:
        todo.append(('Next to your documents', extra, 64))
    for app, folder, depth in todo:
        folder = os.path.normpath(folder)
        if skip(folder) or not os.path.isdir(folder):
            continue
        only_temp = app == TEMP or folder == extra or depth == 64
        for path, parts in walk(folder, stopped, depth, skip):
            key = os.path.normcase(path)
            if key in seen or parts[-1].startswith('~$') or NOT_DOCUMENTS & {p.lower() for p in parts[:-1]}:
                continue
            if is_temp(parts[-1]) or (not only_temp and ext_of(path) in OFFICE):
                seen.add(key)
                yield path, app
