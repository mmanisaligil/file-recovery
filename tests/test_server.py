"""The local server: who may talk to it, and one full trip from scan to saved file."""
import http.client
import json
import os
import subprocess
import sys
import threading
import time
import unittest

from recovery.save import Recovery
from recovery.server import serve

from . import fakes, images, samples
from .base import Case


class ServerTest(Case):
    def setUp(self):
        super().setUp()
        self.server = serve(0, self.pc)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def ask(self, method, path, body=None, **headers):
        c = http.client.HTTPConnection('127.0.0.1', self.port, timeout=20)
        h = {'Host': f'127.0.0.1:{self.port}', 'Content-Type': 'application/json',
             **{k.replace('_', '-'): v for k, v in headers.items()}}
        c.request(method, path, None if body is None else json.dumps(body), h)
        r = c.getresponse()
        data = r.read()
        c.close()
        return r, data

    def test_only_its_own_page(self):
        self.assertEqual(self.server.server_address[0], '127.0.0.1')
        self.assertEqual(self.ask('GET', '/')[0].status, 200)
        self.assertEqual(self.ask('GET', '/', Host='evil.example')[0].status, 403)
        self.assertEqual(self.ask('GET', '/', Host=f'evil.example:{self.port}')[0].status, 403)
        self.assertEqual(self.ask('POST', '/api/scan', {}, Origin='http://evil.example')[0].status, 403)
        self.assertEqual(self.ask('POST', '/api/scan', {}, Origin='null')[0].status, 403)
        self.assertEqual(self.ask('GET', '/api/state', Sec_Fetch_Site='cross-site')[0].status, 403)
        self.assertEqual(self.ask('POST', '/api/plan', {'path': 'C:'}, Origin=f'http://127.0.0.1:{self.port}')[0].status, 200)
        self.assertEqual(self.ask('POST', '/api/plan', {'path': 'C:'}, Content_Type='text/plain')[0].status, 415)
        for p in ('/../save.py', '/api/item', '/api/__init__', '/web/app.js'):
            self.assertEqual(self.ask('GET', p)[0].status, 404, p)

    def test_scan_preview_recover(self):
        im = self.image(images.Fat32, clusters=3000)
        files = {'Rapor.pdf': samples.pdf(), 'Foto.jpg': samples.fixture('photo.jpg'), 'Teklif.docx': samples.docx('Sayın yetkili'),
                 'Liste.xlsx': samples.xlsx('Adet'), 'Sunum.pptx': samples.pptx('Kapak'), 'evil.txt': b'<script>alert(1)</script>'}
        for n, d in files.items():
            im.write(n, d)
            im.delete(n)
        im.f.flush()
        r, body = self.ask('POST', '/api/scan', {'path': im.path, 'groups': ['pdf', 'pictures', 'word', 'excel', 'powerpoint', 'other']})
        self.assertEqual(r.status, 200, body)
        for _ in range(200):
            state = json.loads(self.ask('GET', '/api/state?since=0')[1])['scan']
            if state['status'] != 'running':
                break
            time.sleep(0.05)
        ids = {i['name']: i['id'] for i in state['items']}
        self.assertEqual(set(ids), set(files))

        def shown(n):
            return json.loads(self.ask('GET', f'/api/items/{ids[n]}/preview')[1])
        self.assertEqual(shown('Rapor.pdf')['show'], 'pdf')
        self.assertEqual(shown('Teklif.docx')['text'], 'Sayın yetkili')
        self.assertEqual(shown('Liste.xlsx')['rows'], [['Adet', '42']])
        self.assertIn('Kapak', shown('Sunum.pptx')['text'])
        self.assertEqual(shown('evil.txt')['text'], '<script>alert(1)</script>')
        r, body = self.ask('GET', f'/api/items/{ids["Foto.jpg"]}/content')
        self.assertEqual((r.status, r.headers['Content-Type'], r.headers['X-Content-Type-Options'], body),
                         (200, 'image/jpeg', 'nosniff', files['Foto.jpg']))
        self.assertEqual(self.ask('GET', f'/api/items/{ids["evil.txt"]}/content')[0].status, 404)

        r, body = self.ask('POST', '/api/recover', {'ids': [ids['Rapor.pdf']], 'folder': self.path('out')})
        self.assertEqual(r.status, 200, body)
        for _ in range(200):
            rec = json.loads(self.ask('GET', '/api/state?since=0')[1])['recovery']
            if rec['status'] != 'running':
                break
            time.sleep(0.05)
        self.assertEqual((rec['status'], rec['results'][0]['state']), ('done', 'ok'))
        with open(self.path('out', 'Rapor.pdf'), 'rb') as f:
            self.assertEqual(f.read(), files['Rapor.pdf'])

    def test_app_window_mode(self):
        """The installed app reads the port from the first line, and the server ends when its input closes."""
        p = subprocess.Popen([sys.executable, '-B', '-m', 'recovery', '--window'], stdin=subprocess.PIPE,
                             stdout=subprocess.PIPE, cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        self.addCleanup(p.stdout.close)
        self.addCleanup(p.kill)
        word, port = p.stdout.readline().split()
        self.assertEqual(word, b'READY')
        self.port = int(port)
        self.assertEqual(json.loads(self.ask('GET', '/api/ping')[1]), {'app': 'file-recovery'})
        p.stdin.close()
        self.assertEqual(p.wait(15), 0)

    def test_closing_waits_for_the_recovery_to_stop(self):
        im = self.image(images.Fat32, clusters=3000)
        im.write('a.bin', samples.noise(200000))
        im.delete('a.bin')
        s = self.scan(im)
        rec = Recovery(s, list(s.items), self.path('out'), self.pc)
        rec.stop.set()
        rec.start()
        self.server.app.recovery = rec
        self.server.app.close()
        self.assertFalse(rec.thread.is_alive())
        self.assertEqual(os.listdir(self.path('out')), [])

    def test_errors_are_said_plainly(self):
        for path, code in (('', 'path'), ('X:\\', 'removed')):
            r, body = self.ask('POST', '/api/scan', {'path': path, 'groups': ['pdf']})
            self.assertEqual((r.status, json.loads(body)['code']), (400, code))
        self.assertEqual(json.loads(self.ask('POST', '/api/scan', {'path': 'C:', 'groups': []})[1])['code'], 'groups')
        self.assertEqual(self.ask('POST', '/api/recover', {'ids': [1], 'folder': 'C:\\x'})[0].status, 400)


if __name__ == '__main__':
    unittest.main()
