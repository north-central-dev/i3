import importlib.util
import json
from pathlib import Path
import threading
import socket
import time
import tempfile
import subprocess
import os
import unittest
import urllib.request
import urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('gateway', ROOT / 'remote-access/gateway.py')
g = importlib.util.module_from_spec(spec)
spec.loader.exec_module(g)


class GatewayTests(unittest.TestCase):
    def setUp(self):
        self.servers = []
        entries = []
        for name in ('host', 'work'):
            def handler(identity):
                class Backend(BaseHTTPRequestHandler):
                    def log_message(self, *args):
                        pass
                    def do_GET(self):
                        if self.path == '/socket' and self.headers.get('Upgrade') == 'websocket':
                            self.send_response(101)
                            self.send_header('Upgrade', 'websocket')
                            self.send_header('Connection', 'Upgrade')
                            self.end_headers()
                            payload = self.rfile.read(4)
                            self.wfile.write(payload)
                            self.wfile.flush()
                            self.close_connection = True
                            return
                        if self.path == '/events':
                            self.send_response(200)
                            self.send_header('Content-Type', 'text/event-stream')
                            self.send_header('Connection', 'close')
                            self.end_headers()
                            self.wfile.write(b'data: first\n\n')
                            self.wfile.flush()
                            time.sleep(.3)
                            self.wfile.write(b'data: second\n\n')
                            self.wfile.flush()
                            self.close_connection = True
                            return
                        if self.path == '/':
                            data = b'<html><head><script src="/_assets/index-test.js"></script></head><body>app</body></html>'
                            self.send_response(200)
                        elif self.path == '/_assets/index-test.js':
                            data = b'function origin(){return location.origin}'
                            self.send_response(200)
                        elif self.path == '/auth/connect/test':
                            data = b''
                            self.send_response(302)
                            self.send_header('Location', '/?auth_token=test')
                            self.send_header('Set-Cookie', 'test=1; Path=/; HttpOnly')
                        elif self.headers.get('Authorization') == g.basic_auth('test-' + identity):
                            data = json.dumps(dict(identity=identity, path=self.path)).encode()
                            self.send_response(200)
                        else:
                            data = b'Unauthorized'
                            self.send_response(401)
                        self.send_header('Content-Length', str(len(data)))
                        self.end_headers()
                        self.wfile.write(data)
                return Backend
            backend = ThreadingHTTPServer(('127.0.0.1', 0), handler(name))
            self.start(backend)
            entries.append(dict(id=name, name=name, user='ctx-' + name, port=backend.server_port))
        self.state = dict(domain='example.com', host='owner', contexts=entries)
        self.gateway = g.server(self.state, port=0)
        self.start(self.gateway)
        self.base = 'http://127.0.0.1:' + str(self.gateway.server_port)

    def start(self, server):
        self.servers.append(server)
        threading.Thread(target=server.serve_forever, daemon=True).start()

    def tearDown(self):
        for server in self.servers:
            server.shutdown()
            server.server_close()

    def test_selector_and_frontend(self):
        with urllib.request.urlopen(self.base) as response:
            self.assertIn('in3_context=work', response.read().decode())
        with urllib.request.urlopen(self.base + '/?in3_context=work') as response:
            page = response.read().decode()
        self.assertIn('/backend/work/_assets/index-test.js', page)
        self.assertIn('sessionStorage', page)
        with urllib.request.urlopen(self.base + '/backend/work/_assets/index-test.js') as response:
            self.assertIn('window.__IN3_SERVER_PATH', response.read().decode())

    def test_backend_auth_is_not_shared_between_contexts(self):
        g.configure_auth(self.state, {'host': 'test-host', 'work': 'test-work'})
        for name in ('host', 'work'):
            req = urllib.request.Request(self.base + '/backend/' + name + '/api/info',
                                         headers={'Authorization': 'Bearer browser'})
            with urllib.request.urlopen(req) as response:
                self.assertEqual(json.load(response)['identity'], name)
        # Without its own credentials the proxy must still strip browser credentials.
        g.configure_auth(self.state, {'host': 'test-host'})
        req = urllib.request.Request(self.base + '/backend/work/api/info',
                                     headers={'Authorization': g.basic_auth('test-work')})
        with self.assertRaises(urllib.error.HTTPError) as err:
            urllib.request.urlopen(req)
        self.assertEqual(err.exception.code, 401)
        err.exception.close()

    def test_redeemed_pairing_selects_correct_context(self):
        class NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, *args):
                return None
        try:
            urllib.request.build_opener(NoRedirect).open(self.base + '/backend/work/auth/connect/test')
        except urllib.error.HTTPError as response:
            self.assertEqual(response.code, 302)
            self.assertEqual(response.headers['Location'], '/?in3_context=work&auth_token=test')
            self.assertIn('Path=/backend/work/', response.headers['Set-Cookie'])
            response.close()

    def test_rejects_other_origins_and_contexts(self):
        for path, headers, status in [('/backend/unknown/api/info', {}, 404),
                                      ('/backend/host/api/info', {'Origin': 'https://evil.example'}, 403)]:
            with self.assertRaises(urllib.error.HTTPError) as error:
                urllib.request.urlopen(urllib.request.Request(self.base + path, headers=headers))
            self.assertEqual(error.exception.code, status)
            error.exception.close()

    def test_adapter_fails_closed_on_unknown_bundle(self):
        with self.assertRaises(ValueError):
            g.adapt_script(b'unknown version')

    def test_phone_setup_is_downloadable_without_backend_credentials(self):
        with urllib.request.urlopen(self.base + '/setup/ssh') as response:
            self.assertIn('/setup/termux.sh', response.read().decode())
        with urllib.request.urlopen(self.base + '/setup/termux.sh') as response:
            script = response.read().decode()
            self.assertIn('ssh.example.com', script)
            self.assertIn('User owner', script)
            self.assertNotIn('auth/connect', script)

    def test_termux_script_preserves_keys_and_config_and_is_repeatable(self):
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp)
            directory = home / '.ssh'
            directory.mkdir()
            key = directory / 'id_ed25519_in3'
            subprocess.run(['ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-f', str(key)], check=True)
            original = key.read_bytes()
            (directory / 'id_ed25519').write_text('old private key unchanged')
            original_config = 'Host work\n    HostName work.example.com\n'
            (directory / 'config').write_text(original_config)
            binary = home / 'bin'
            binary.mkdir()
            pkg = binary / 'pkg'
            pkg.write_text('#!/bin/sh\nexit 0\n')
            pkg.chmod(0o755)
            script = home / 'setup.sh'
            script.write_bytes(g.termux_setup(dict(domain='example.com', host='owner')))
            env = dict(os.environ, HOME=str(home), PATH=str(binary) + ':' + os.environ['PATH'])
            for _ in range(2):
                output = subprocess.run(['bash', str(script)], env=env, capture_output=True, text=True, check=True).stdout
                self.assertNotIn('BEGIN OPENSSH PRIVATE KEY', output)
                self.assertIn('in3-remote ssh-authorize', output)
            self.assertEqual(key.read_bytes(), original)
            self.assertEqual((directory / 'id_ed25519').read_text(), 'old private key unchanged')
            self.assertEqual((directory / 'config').read_text(), 'Include ~/.ssh/in3.conf\n' + original_config)
            self.assertEqual((directory / 'config.before-in3').read_text(), original_config)
            self.assertIn('IdentityFile ~/.ssh/id_ed25519_in3', (directory / 'in3.conf').read_text())

    def test_termux_setup_rejects_untrusted_domain(self):
        with self.assertRaises(ValueError):
            g.termux_setup(dict(domain='example.com;bad', host='owner'))

    def test_sse_delivers_before_backend_closes(self):
        with urllib.request.urlopen(self.base + '/backend/host/events', timeout=2) as response:
            started = time.monotonic()
            self.assertEqual(response.readline(), b'data: first\n')
            self.assertLess(time.monotonic() - started, .25)
            self.assertIn(b'data: second', response.read())

    def test_websocket_upgrade_and_bidirectional_tunnel(self):
        with socket.create_connection(('127.0.0.1', self.gateway.server_port), timeout=2) as client:
            client.sendall((f'GET /backend/work/socket HTTP/1.1\r\nHost: 127.0.0.1:{self.gateway.server_port}\r\n'
                            'Connection: Upgrade\r\nUpgrade: websocket\r\n\r\n').encode())
            headers = b''
            while not headers.endswith(b'\r\n\r\n'):
                headers += client.recv(1)
            self.assertIn(b'101', headers)
            client.sendall(b'ping')
            self.assertEqual(client.recv(4), b'ping')


if __name__ == '__main__':
    unittest.main()
