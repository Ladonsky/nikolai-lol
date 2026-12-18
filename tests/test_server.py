import json, os, socket, subprocess, sys, tempfile, time, unittest, urllib.request, urllib.error
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

class ServerIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        sock = socket.socket(); sock.bind(('127.0.0.1', 0)); cls.port = sock.getsockname()[1]; sock.close()
        env = os.environ.copy(); env.update({
            'PORT': str(cls.port), 'APP_SECRET': 'test-secret-' + 'x'*40,
            'ADMIN_PASSWORD': 'test-admin-password',
            'DATABASE_PATH': str(Path(cls.tmp.name) / 'test.sqlite3')
        })
        cls.proc = subprocess.Popen([sys.executable, str(ROOT/'server.py')], cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        base = f'http://127.0.0.1:{cls.port}'
        for _ in range(80):
            try:
                urllib.request.urlopen(base+'/api/health', timeout=.2).read(); break
            except Exception: time.sleep(.05)
        else:
            raise RuntimeError('server did not start: '+str(cls.proc.stderr.read()))
        cls.base = base
        cls.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(__import__('http.cookiejar').cookiejar.CookieJar()))

    @classmethod
    def tearDownClass(cls):
        cls.proc.terminate(); cls.proc.wait(timeout=3); cls.tmp.cleanup()

    def request(self, path, method='GET', payload=None):
        data = None if payload is None else json.dumps(payload).encode()
        req = urllib.request.Request(self.base+path, data=data, method=method, headers={'Content-Type':'application/json'} if data else {})
        try:
            with self.opener.open(req, timeout=3) as r: return r.status, r.headers, r.read()
        except urllib.error.HTTPError as e: return e.code, e.headers, e.read()

    def test_static_page_and_assets(self):
        for path, marker in [('/', b'\xd0\x9d\xd0\xb8\xd0\xba\xd0\xbe\xd0\xbb\xd0\xb0\xd0\xb9'), ('/app.js', b'/api/register'), ('/style.css', b'--pink')]:
            status, _, body = self.request(path)
            self.assertEqual(status, 200); self.assertIn(marker, body)

    def test_register_login_vote_comment(self):
        status, _, body = self.request('/api/register', 'POST', {'email':'voter@example.com','username':'Tester','password':'long-password-123'})
        self.assertEqual(status, 201)
        status, _, body = self.request('/api/me')
        self.assertEqual(json.loads(body)['user']['username'], 'Tester')
        status, _, _ = self.request('/api/logout', 'POST', {})
        self.assertEqual(status, 200)
        status, _, _ = self.request('/api/login', 'POST', {'email':'voter@example.com','password':'long-password-123'})
        self.assertEqual(status, 200)
        status, _, body = self.request('/api/jokes')
        joke_id = json.loads(body)['items'][0]['id']
        status, _, body = self.request(f'/api/jokes/{joke_id}/vote', 'POST', {'score':9})
        self.assertEqual(status, 201)
        status, _, _ = self.request(f'/api/jokes/{joke_id}/vote', 'POST', {'score':8})
        self.assertEqual(status, 409)
        status, _, _ = self.request(f'/api/jokes/{joke_id}/comments', 'POST', {'text':'Смешно!'})
        self.assertEqual(status, 201)

    def test_health_and_duplicate_email(self):
        status, _, body = self.request('/api/health')
        self.assertEqual(status, 200); self.assertTrue(json.loads(body)['ok'])
        status, _, _ = self.request('/api/register', 'POST', {'email':'duplicate@example.com','username':'Tester2','password':'long-password-123'})
        self.assertEqual(status, 201)
        status, _, _ = self.request('/api/register', 'POST', {'email':'duplicate@example.com','username':'Tester3','password':'long-password-123'})
        self.assertEqual(status, 409)

if __name__ == '__main__': unittest.main()
