"""Fills src-tauri/runtime with what the installed app needs: Python, the recovery package and the licences.

Python is the unchanged embeddable package from python.org. The download is kept in build/ and must match the
checksum that python.org publishes on the release page.
"""
import hashlib
import json
import shutil
import subprocess
import urllib.request
import zipfile
from pathlib import Path

VERSION = '3.14.8'
SHA256 = 'a93abe456ab01bd96d7a085b3cdb6566b3063f4241360d114142fbdb07f0a310'
NAME = f'python-{VERSION}-embed-amd64.zip'
URL = f'https://www.python.org/ftp/python/{VERSION}/{NAME}'
TARGET = 'x86_64-pc-windows-msvc'

ROOT = Path(__file__).resolve().parent.parent
RUNTIME = ROOT / 'src-tauri' / 'runtime'


def python_zip():
    path = ROOT / 'build' / NAME
    if not path.exists():
        print('Downloading', URL)
        path.parent.mkdir(exist_ok=True)
        with urllib.request.urlopen(URL, timeout=120) as r:
            path.write_bytes(r.read())
    if hashlib.sha256(path.read_bytes()).hexdigest() != SHA256:
        raise SystemExit(f'{path} does not match the published checksum. Delete it and try again.')
    return path


def rust_licences():
    """The licence texts of every Rust package that ends up in the app window."""
    run = subprocess.run(['cargo', 'metadata', '--format-version', '1', '--locked', '--filter-platform', TARGET],
                         cwd=ROOT / 'src-tauri', capture_output=True, check=True)
    data = json.loads(run.stdout)
    nodes = {n['id']: n for n in data['resolve']['nodes']}
    used, todo = set(), [data['resolve']['root']]
    while todo:
        at = todo.pop()
        if at in used:
            continue
        used.add(at)
        # Build tools and tests are not part of the program.
        todo += [d['pkg'] for d in nodes[at]['deps'] if any(k['kind'] is None for k in d['dep_kinds'])]
    texts, packages = {}, []
    for p in sorted(data['packages'], key=lambda p: p['name']):
        if p['id'] not in used or p['source'] is None:
            continue
        packages.append(f"{p['name']} {p['version']}: {p['license'] or 'see its licence file'}, {p['repository'] or ''}")
        for f in sorted(Path(p['manifest_path']).parent.iterdir()):
            if f.is_file() and f.name.lower().startswith(('license', 'licence', 'copying', 'notice', 'unlicense')):
                texts.setdefault(f.read_text('utf-8', 'replace').strip(), []).append(p['name'])
    parts = ['The app window contains these Rust packages:\n', '\n'.join(packages)]
    parts += [f"{'=' * 80}\n{', '.join(sorted(set(names)))}\n\n{text}" for text, names in texts.items()]
    return '\n\n'.join(parts) + '\n'


def main():
    if RUNTIME.exists():
        shutil.rmtree(RUNTIME)
    RUNTIME.mkdir()
    with zipfile.ZipFile(python_zip()) as z:
        z.extractall(RUNTIME)
    (RUNTIME / 'LICENSE.txt').rename(RUNTIME / 'LICENSE-Python.txt')
    shutil.copytree(ROOT / 'recovery', RUNTIME / 'recovery', ignore=shutil.ignore_patterns('__pycache__'))
    shutil.copy(ROOT / 'LICENSE', RUNTIME / 'LICENSE-File-Recovery.txt')
    (RUNTIME / 'LICENSES-Rust-packages.txt').write_text(rust_licences(), 'utf-8')
    print('Ready:', RUNTIME)


if __name__ == '__main__':
    main()
