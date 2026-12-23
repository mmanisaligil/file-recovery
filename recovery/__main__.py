"""python -m recovery: start the server and open the page."""
import argparse
import json
import os
import sys
import threading
import urllib.request
import webbrowser

from .private import SettingError
from .server import APP, serve


def already_running(url):
    try:
        with urllib.request.urlopen(url + '/api/ping', timeout=2) as r:
            return json.load(r).get('app') == APP
    except (OSError, ValueError):
        return False


def run_for_window(pc=None):
    """Serve the app window: any free port, told on the first line of output, until the window goes away."""
    try:
        server = serve(0, pc)
    except SettingError as e:
        print('ERROR', e, flush=True)
        return 1
    threading.Thread(target=server.serve_forever, daemon=True).start()
    print('READY', server.server_address[1], flush=True)
    # Windows closes this pipe when the window's process ends, also when it crashes.
    sys.stdin.buffer.read()
    server.app.close()
    return 0


def main(pc=None):
    ap = argparse.ArgumentParser(prog='recovery', description='File recovery on http://127.0.0.1:3960')
    ap.add_argument('--port', type=int, default=3960)
    ap.add_argument('--no-browser', action='store_true')
    ap.add_argument('--window', action='store_true', help=argparse.SUPPRESS)  # used by the installed app
    a = ap.parse_args()
    if a.window:
        sys.stdout.reconfigure(encoding='utf-8')
        return run_for_window(pc)
    url = f'http://127.0.0.1:{a.port}'
    try:
        server = serve(a.port, pc)
    except SettingError as e:
        print(e)
        return 1
    except OSError:
        if already_running(url):
            print('File recovery is already running. Opening it.')
            if not a.no_browser:
                webbrowser.open(url)
            return 0
        print(f'Port {a.port} is used by another program. Close it, or start with: start.cmd --port 3961')
        return 1
    print(f'File recovery is running at {url}\nKeep this window open. Close it, or press Ctrl+C, to stop.')
    if not a.no_browser:
        threading.Timer(0.3, webbrowser.open, [url]).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        server.app.close()
    return 0


if __name__ == '__main__':
    code = main()
    sys.stdout.flush()
    os._exit(code)  # a drive that no longer answers must not keep the program alive
