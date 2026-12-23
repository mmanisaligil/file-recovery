"""The local web server. Listens on 127.0.0.1 only and answers only its own page."""
import json
import os
import re
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import preview
from .drives import Computer
from .save import Recovery
from .scan import ALL_GROUPS, Problem, Scan, content_of, explain, parse_target, plan, reopen
from .source import SourceError

WEB = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'web')
FILES = {'/': ('index.html', 'text/html; charset=utf-8'), '/app.js': ('app.js', 'text/javascript; charset=utf-8'),
         '/app.css': ('app.css', 'text/css; charset=utf-8'), '/icon.svg': ('icon.svg', 'image/svg+xml')}
PAGE_POLICY = ("default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; frame-src 'self'; "
               "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
APP = 'file-recovery'


class App:
    """Everything the tool remembers. It is gone when the window is closed."""

    def __init__(self, pc=None):
        self.pc = pc or Computer()
        self.scan = self.recovery = None
        self.lock = threading.Lock()
        self.picking = threading.Lock()

    def busy(self):
        return (self.scan and self.scan.status == 'running') or (self.recovery and self.recovery.status == 'running')

    def close(self, wait=10):
        """Stop what is running. A copy that is half written gets the time to be removed."""
        for job in (self.scan, self.recovery):
            if job:
                job.stop.set()
        if self.recovery:
            self.recovery.thread.join(wait)

    # --- requests from the page ---

    def get_drives(self, q):
        return dict(drives=self.pc.drives(), system=self.pc.system, output=self.pc.output_default(), groups=ALL_GROUPS)

    def get_state(self, q):
        scan, rec = self.scan, self.recovery
        return dict(scan=scan and scan.snapshot(int(q.get('since', 0))), scan_id=scan.number if scan else 0,
                    recovery=rec and rec.snapshot())

    def post_plan(self, d):
        t = parse_target(d.get('path'), self.pc)
        p = plan(t, self.pc)
        return dict(title=p['title'], notes=p['notes'], raw=p['raw'], folder=bool(t.folder), lost_name=t.lost_name)

    def post_scan(self, d):
        groups = [g for g in d.get('groups') or [] if g in ALL_GROUPS]
        if not groups:
            raise Problem('groups', 'Choose at least one kind of file.')
        target = parse_target(d.get('path'), self.pc)
        with self.lock:
            if self.busy():
                raise Problem('busy', 'A scan or recovery is still running.')
            self.scan = Scan(target, groups, d.get('deep'), self.pc).start()
            self.recovery = None
        return {}

    def post_cancel(self, d):
        for job in (self.scan, self.recovery):
            if job and job.status == 'running':
                job.stop.set()
        return {}

    def post_recover(self, d):
        with self.lock:
            if not self.scan:
                raise Problem('selection', 'There are no results to recover from. Scan first.')
            if self.busy():
                raise Problem('busy', 'Wait until the scan has finished, or stop it.')
            self.recovery = Recovery(self.scan, [i for i in d.get('ids') or [] if isinstance(i, int)],
                                     d.get('folder'), self.pc).start()
        return {}

    def post_pick(self, d):
        if not self.picking.acquire(blocking=False):
            raise Problem('busy', 'The folder window is already open. Look for it behind this one.')
        try:
            r = subprocess.run([sys.executable, '-B', '-m', 'recovery.pick', str(d.get('title') or 'Choose a folder')[:80]],
                               cwd=os.path.dirname(os.path.dirname(WEB)), stdin=subprocess.DEVNULL,
                               capture_output=True, timeout=600)
            if r.returncode:
                raise Problem('pick', 'The folder window could not be opened. Type the folder instead.')
            return dict(path=r.stdout.decode('utf-8').strip().replace('/', '\\'))
        except subprocess.TimeoutExpired:
            return dict(path='')
        finally:
            self.picking.release()

    def post_open(self, d):
        if self.recovery and os.path.isdir(self.recovery.folder):
            os.startfile(self.recovery.folder)
            return {}
        raise Problem('folder', 'The folder is no longer there.')

    def item(self, n):
        scan = self.scan
        item = scan and scan.items.get(n)
        if not item or not item.can_recover:
            raise Problem('selection', 'This file is no longer in the results.')
        return scan, item


def make_handler(app):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = 'HTTP/1.1'
        server_version, sys_version = 'FileRecovery', ''

        def log_message(self, *a):
            """Nothing is logged: addresses and errors could contain file names."""

        def trusted(self):
            """Only this page, opened through a local address, may talk to the server."""
            port = self.server.server_address[1]
            hosts = {f'127.0.0.1:{port}', f'localhost:{port}'}
            if self.headers.get('Host') not in hosts:
                return False
            origin = self.headers.get('Origin')
            if origin is not None and origin not in {'http://' + h for h in hosts}:
                return False
            return self.headers.get('Sec-Fetch-Site', 'none') in ('same-origin', 'none')

        def reply(self, status, body, mime='application/json; charset=utf-8', policy="default-src 'none'"):
            if not isinstance(body, bytes):
                body = json.dumps(body).encode()
            self.head(status, len(body), mime, policy)
            self.wfile.write(body)

        def head(self, status, size, mime, policy):
            self.send_response(status)
            self.send_header('Content-Type', mime)
            self.send_header('Content-Length', str(size))
            self.send_header('Content-Security-Policy', policy)
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('Cross-Origin-Resource-Policy', 'same-origin')
            self.send_header('Referrer-Policy', 'no-referrer')
            self.send_header('Cache-Control', 'no-store')
            self.end_headers()

        def do_GET(self):
            self.answer(self._get)

        def do_POST(self):
            self.answer(self._post)

        def answer(self, work):
            if not self.trusted():
                self.close_connection = True
                return self.reply(403, dict(code='refused', error='This request did not come from the tool\'s own page.'))
            try:
                work()
            except Problem as e:
                self.reply(400, dict(code=e.code, error=str(e)))
            except SourceError as e:
                self.reply(400, dict(code=e.code, error=explain(e)))
            except (ConnectionError, TimeoutError):
                self.close_connection = True
            except Exception as e:
                self.close_connection = True
                try:
                    self.reply(500, dict(code='error', error=f'The tool ran into a fault ({type(e).__name__}).'))
                except OSError:
                    pass

        def _get(self):
            path, _, query = self.path.partition('?')
            if path in FILES:
                name, mime = FILES[path]
                with open(os.path.join(WEB, name), 'rb') as f:
                    return self.reply(200, f.read(), mime, PAGE_POLICY)
            if path == '/api/ping':
                return self.reply(200, dict(app=APP))
            m = re.fullmatch(r'/api/items/(\d{1,12})/(preview|content)', path)
            if m:
                return self._file(int(m[1]), m[2])
            work = getattr(app, 'get_' + path.removeprefix('/api/'), None) if path.startswith('/api/') else None
            if not work:
                return self.reply(404, dict(code='missing', error='Not found.'))
            self.reply(200, work(dict(re.findall(r'(\w+)=(\d+)', query))))

        def _file(self, n, what):
            scan, item = app.item(n)
            try:
                src = None if item.path else reopen(scan)
                try:
                    content = content_of(item, src)
                    if what == 'preview':
                        return self.reply(200, preview.describe(content))
                    mime, _ = preview.media(content)
                    if not mime:
                        return self.reply(404, dict(code='missing', error='This type has no preview.'))
                    # The PDF viewer does not start under a restrictive policy, so PDFs only get the framing rule.
                    policy = "frame-ancestors 'self'" if mime == 'application/pdf' else "default-src 'none'; sandbox"
                    body = content.read(0, content.size)
                finally:
                    if src:
                        src.close()
            except OSError:
                raise Problem('gone', 'The original can no longer be opened.')
            self.reply(200, body, mime, policy)

        def _post(self):
            size = int(self.headers.get('Content-Length') or 0)
            if self.headers.get('Content-Type', '').split(';')[0] != 'application/json' or size > 5 << 20:
                self.close_connection = True
                return self.reply(415, dict(code='refused', error='Unexpected request.'))
            data = json.loads(self.rfile.read(size) or b'{}')
            work = getattr(app, 'post_' + self.path.removeprefix('/api/'), None) if self.path.startswith('/api/') else None
            if not work or not isinstance(data, dict):
                return self.reply(404, dict(code='missing', error='Not found.'))
            self.reply(200, work(data))

    return Handler


class Server(ThreadingHTTPServer):
    daemon_threads = True
    app = None
    allow_reuse_address = False  # on Windows, reuse would let two copies share the port


def serve(port=3960, pc=None):
    app = App(pc)
    server = Server(('127.0.0.1', port), make_handler(app))
    server.app = app
    return server
