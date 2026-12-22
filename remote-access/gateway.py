#!/usr/bin/python3 -I
"""Single-origin OpenCode gateway; separate API paths and credentials per user."""
import base64
import html
import http.client
import json
import os
import re
import select
import socket
import shlex
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlsplit, urlunsplit

HOP = {'connection', 'keep-alive', 'proxy-authenticate', 'proxy-authorization',
       'te', 'trailer', 'transfer-encoding', 'upgrade'}

AUTH_BY_PORT = {}
PASSWORDS = {}


def basic_auth(password):
    return 'Basic ' + base64.b64encode(('opencode:' + password).encode()).decode()


def load_passwords():
    directory = os.environ.get('CREDENTIALS_DIRECTORY')
    if not directory:
        return {}
    data = None
    for name in ('context-passwords', 'context-passwords.json'):
        try:
            data = json.loads((Path(directory) / name).read_text())
            break
        except (OSError, ValueError):
            continue
    if not isinstance(data, dict):
        return {}
    return {key: value for key, value in data.items()
            if isinstance(key, str) and isinstance(value, str) and value}


def configure_auth(state, passwords=None):
    global AUTH_BY_PORT, PASSWORDS
    PASSWORDS = dict(passwords if passwords is not None else load_passwords())
    AUTH_BY_PORT = {}
    for entry in state['contexts']:
        port = entry.get('port')
        password = PASSWORDS.get(entry['id'])
        if port and password:
            AUTH_BY_PORT[port] = basic_auth(password)
    return AUTH_BY_PORT


ORIGIN_FUNCTION = re.compile(r'(function\s+[\w$]+\(\)\{return )location\.origin(\})')


def termux_setup(state):
    domain, user = state['domain'], state['host']
    if not re.fullmatch(r'[a-z0-9]+(?:[.-][a-z0-9]+)*\.[a-z]{2,}', domain) or not re.fullmatch(r'[a-z_][a-z0-9_-]*', user):
        raise ValueError('Invalid domain or username')
    config = ('# Managed by in3 remote\nHost in3\n    HostName ssh.' + domain +
              '\n    User ' + user + '\n    IdentityFile ~/.ssh/id_ed25519_in3\n'
              '    IdentitiesOnly yes\n    ProxyCommand cloudflared access ssh --hostname %h\n')
    return (r'''#!/data/data/com.termux/files/usr/bin/bash
set -euo pipefail
command -v pkg >/dev/null || { echo 'Run this script in Termux on your phone.'; exit 1; }
echo 'Setting up SSH on this phone. The host will stay unchanged.'
pkg install -y openssh cloudflared python
python3 - <<'PY'
from pathlib import Path
import os
p = Path.home() / '.ssh'
if p.is_symlink():
    raise SystemExit('Refusing to modify ~/.ssh: symbolic link.')
p.mkdir(mode=0o700, exist_ok=True)
if p.stat().st_uid != os.getuid():
    raise SystemExit('Another user owns ~/.ssh.')
p.chmod(0o700)
for name in ('id_ed25519_in3', 'id_ed25519_in3.pub', 'in3.conf', 'config'):
    if (p / name).is_symlink():
        raise SystemExit('Refusing to modify SSH symbolic link: ' + name)
PY
key="$HOME/.ssh/id_ed25519_in3"
if [[ ! -f "$key" ]]; then
    echo 'Create a dedicated in3 key. You can protect it with a passphrase.'
    ssh-keygen -t ed25519 -f "$key" -C in3-termux
fi
if [[ ! -f "$key.pub" ]]; then
    ssh-keygen -y -f "$key" > "$key.pub"
fi
chmod 600 "$key"
IN3_CONFIG=''' + shlex.quote(config) + r''' python3 - <<'PY'
from pathlib import Path
import os, re
p = Path.home() / '.ssh'
dedicated = p / 'in3.conf'
if dedicated.exists() and not dedicated.read_text().startswith('# Managed by in3 remote\n'):
    raise SystemExit('Existing ~/.ssh/in3.conf is unmanaged. Refusing to replace it.')
config = p / 'config'
text = config.read_text() if config.exists() else ''
for line in text.splitlines():
    fields = line.split()
    if fields and fields[0].lower() == 'host' and 'in3' in fields[1:]:
        raise SystemExit('Existing Host in3 block in ~/.ssh/config. Review it first.')
dedicated.write_text(os.environ['IN3_CONFIG'])
dedicated.chmod(0o600)
include = 'Include ~/.ssh/in3.conf'
if not any(line.strip() == include for line in text.splitlines()):
    if config.exists():
        backup = p / 'config.before-in3'
        if backup.exists() or backup.is_symlink():
            raise SystemExit('Backup config.before-in3 already exists. Refusing to overwrite it.')
        backup.write_text(text)
        backup.chmod(0o600)
    config.write_text(include + '\n' + text)
    config.chmod(0o600)
PY
echo
echo 'Phone ready. Copy this single public key line:'
cat "$key.pub"
echo
ssh-keygen -lf "$key.pub"
echo 'ON THE HOST: run in3-remote ssh-authorize and paste the public key above.'
echo 'THEN ON THIS PHONE: ssh in3'
echo 'After connecting to the host: in3t'
''').encode()


def adapt_script(data):
    text = data.decode()
    matches = list(ORIGIN_FUNCTION.finditer(text))
    if len(matches) != 1:
        raise ValueError('Incompatible web version: cannot identify server origin')
    # The native frontend already keys credentials by server URL. Set its
    # canonical URL to this user's API prefix rather than sharing origin-wide auth.
    return ORIGIN_FUNCTION.sub(r'\1location.origin+window.__IN3_SERVER_PATH\2', text).encode()


def bootstrap(ids):
    return ('<script>const ids=' + json.dumps(ids) + ';'
            'let ctx=new URLSearchParams(location.search).get("in3_context")||sessionStorage.getItem("in3.context");'
            'if(!ids.includes(ctx)){location.replace("/");throw Error("Choose context")} '
            'sessionStorage.setItem("in3.context",ctx);window.__IN3_SERVER_PATH="/backend/"+ctx;'
            'localStorage.setItem("opencode.settings.dat:defaultServerUrl",location.origin+window.__IN3_SERVER_PATH);'
            '</script>')


def frontend(data, context, ids):
    text = data.decode()
    main = re.findall(r'<script[^>]*src="([^"?]+)"', text)
    if len(main) != 1 or not main[0].startswith('/_assets/index-'):
        raise ValueError('Incompatible web version: unknown frontend entry point')
    # Relative module imports now resolve within the same context's asset path.
    text = re.sub(r'((?:src|href)=")/(?!/)', r'\1/backend/' + context + '/', text)
    text = text.replace('<head>', '<head>' + bootstrap(ids), 1)
    return text.encode(), main[0]


def fetch(port, path):
    connection = http.client.HTTPConnection('127.0.0.1', port, timeout=10)
    try:
        headers = {'Accept-Encoding': 'identity'}
        auth = AUTH_BY_PORT.get(port)
        if auth:
            headers['Authorization'] = auth
        connection.request('GET', path, headers=headers)
        response = connection.getresponse()
        if response.status != 200:
            raise ValueError('Backend unavailable for interface validation')
        data = response.read(8 * 1024 * 1024 + 1)
        if len(data) > 8 * 1024 * 1024:
            raise ValueError('Recurso web demasiado grande')
        return data
    finally:
        connection.close()


def check_backend(port):
    raw = fetch(port, '/')
    page, main = frontend(raw, 'host', ['host'])
    adapt_script(fetch(port, main))
    helpers = re.findall(rb'href="(/_assets/preload-helper-[^"]+\.js)"', raw)
    if len(helpers) != 1 or fetch(port, helpers[0].decode()).count(b'return`/`+') != 1:
        raise ValueError('Incompatible web version: unknown preloader')
    return True


def selector(entries):
    cards = []
    for entry in entries:
        if entry.get('port') and not entry.get('error'):
            link = '/?in3_context=' + quote(entry['id'])
            action = '<a href="' + link + '">Open OpenCode →</a>'
        else:
            action = '<span>Unavailable</span>'
        cards.append('<article><h2>' + html.escape(entry['name']) + '</h2><p>' +
                     html.escape(entry['user']) + '</p>' + action + '</article>')
    return ('<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width">'
            '<title>in3 · OpenCode</title><style>body{background:#171717;color:#ccc;font:16px system-ui;max-width:1000px;margin:40px auto;padding:20px}'
            'main{display:grid;grid-template-columns:repeat(auto-fit,minmax(240px,1fr));gap:20px}article{border:1px solid #444;border-radius:10px;padding:24px}'
            'a{display:inline-block;color:#ddd;border:1px solid #666;border-radius:6px;padding:10px;text-decoration:none}a:hover{background:#303030}</style>'
            '<h1>OpenCode</h1><p>Choose a context to open its sessions.</p>'
            '<main>' + ''.join(cards) + '</main><p>You can use different contexts in separate tabs. '
            'The gateway authenticates to configured backends.</p></html>').encode()


def server(state, port=None):
    configure_auth(state)
    if AUTH_BY_PORT:
        print(f'in3 gateway: automatic authentication for {len(AUTH_BY_PORT)} context(s)', flush=True)
    else:
        print('in3 gateway: no context credentials; pairing required', flush=True)
    entries = {entry['id']: entry for entry in state['contexts']}
    for key, entry in entries.items():
        if not re.fullmatch(r'[a-z][a-z0-9_-]*', key):
            raise ValueError('Invalid context')
        if entry.get('port') and (type(entry['port']) is not int or not 1024 <= entry['port'] <= 65535):
            raise ValueError('Invalid port')
    allowed = {'localhost', '127.0.0.1', 'code.' + state['domain']}
    class Handler(BaseHTTPRequestHandler):
        protocol_version = 'HTTP/1.1'

        def log_message(self, *args):
            pass  # Pairing URLs and authorization headers must never reach logs.

        def send_data(self, data, mime, status=200):
            self.send_response(status)
            self.send_header('Content-Type', mime)
            self.send_header('Content-Length', str(len(data)))
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('Referrer-Policy', 'no-referrer')
            self.end_headers()
            if self.command != 'HEAD':
                self.wfile.write(data)

        def dispatch(self):
            if self.headers.get('Host', '').split(':')[0] not in allowed:
                self.send_error(400)
                return
            parsed = urlsplit(self.path)
            origin = self.headers.get('Origin')
            if origin and urlsplit(origin).netloc != self.headers.get('Host'):
                self.send_error(403)
                return
            if parsed.scheme or parsed.netloc:
                self.send_error(400)
                return
            path = parsed.path
            if path == '/setup/termux.sh' and self.command in ('GET', 'HEAD'):
                self.send_data(termux_setup(state), 'text/plain; charset=utf-8')
                return
            if path == '/setup/ssh' and self.command in ('GET', 'HEAD'):
                page = ('<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width">'
                        '<title>Set up SSH · in3</title><h1>SSH from your phone</h1>'
                        '<p>1. On your phone, <a href="/setup/termux.sh" download="in3-ssh-setup.sh">download the Termux setup script</a>.</p>'
                        '<p>2. In Termux, run <code>termux-setup-storage</code> and grant file access. Then run:</p>'
                        '<pre>bash ~/storage/downloads/in3-ssh-setup.sh</pre>'
                        '<p>3. On the host, run <code>in3-remote ssh-authorize</code> and paste the public key from Termux.</p>'
                        '<p>Connect in Termux with <code>ssh in3</code>, then run <code>in3t</code> on the host.</p>'
                        '<p>The script preserves existing keys. Never share your private key.</p>')
                self.send_data(page.encode(), 'text/html; charset=utf-8')
                return
            if path == '/health':
                self.send_data(b'{"proxy_ready":true}', 'application/json')
                return
            if path == '/' and 'in3_context' not in parse_qs(parsed.query):
                self.send_data(selector(state['contexts']), 'text/html; charset=utf-8')
                return
            match = re.fullmatch(r'/backend/([a-z][a-z0-9_-]*)(/.*)?', path)
            if match:
                context = match[1]
                entry = entries.get(context)
                if not entry or not entry.get('port') or entry.get('error'):
                    self.send_error(404)
                    return
                upstream = (match[2] or '/') + ('?' + parsed.query if parsed.query else '')
                self.proxy(context, entry['port'], upstream)
                return
            # SPA navigation is context-independent; each tab's sessionStorage
            # selects its API URL. The initial context query chooses its assets.
            if self.command not in ('GET', 'HEAD'):
                self.send_error(404)
                return
            context = parse_qs(parsed.query).get('in3_context', ['host'])[0]
            entry = entries.get(context)
            if not entry or not entry.get('port') or entry.get('error'):
                self.send_error(404)
                return
            try:
                data, main = frontend(fetch(entry['port'], '/'), context, list(entries))
                adapt_script(fetch(entry['port'], main))
                self.send_data(data, 'text/html; charset=utf-8')
            except (ValueError, OSError, http.client.HTTPException):
                self.send_data(b'Backend unavailable or unsupported web version', 'text/plain', 502)

        def proxy(self, context, port, path):
            connection = http.client.HTTPConnection('127.0.0.1', port, timeout=60)
            try:
                headers = {k: v for k, v in self.headers.items() if k.lower() not in HOP | {'host', 'cf-access-jwt-assertion', 'authorization'}}
                headers['Host'] = f'127.0.0.1:{port}'
                auth = AUTH_BY_PORT.get(port)
                if auth:
                    headers['Authorization'] = auth
                if 'Origin' in headers:
                    headers['Origin'] = f'http://127.0.0.1:{port}'
                if path.startswith('/_assets/index-') and path.split('?')[0].endswith('.js'):
                    self.send_data(adapt_script(fetch(port, path)), 'text/javascript; charset=utf-8')
                    return
                if path.startswith('/_assets/preload-helper-') and path.split('?')[0].endswith('.js'):
                    data = fetch(port, path)
                    if data.count(b'return`/`+') != 1:
                        raise ValueError('Incompatible preloader')
                    self.send_data(data.replace(b'return`/`+', ('return`/backend/' + context + '/`+').encode()),
                                   'text/javascript; charset=utf-8')
                    return
                if self.headers.get('Upgrade', '').lower() == 'websocket':
                    self.websocket(port, path)
                    return
                if self.headers.get('Transfer-Encoding'):
                    self.send_error(411)
                    return
                size = int(self.headers.get('Content-Length', '0'))
                if size < 0 or size > 64 * 1024 * 1024:
                    self.send_error(413)
                    return
                body = self.rfile.read(size) if size else None
                connection.request(self.command, path, body, headers)
                response = connection.getresponse()
                self.send_response(response.status)
                for key, value in response.getheaders():
                    if key.lower() in HOP:
                        continue
                    if key.lower() == 'location':
                        url = urlsplit(value)
                        if url.path == '/':
                            value = '/?in3_context=' + context + ('&' + url.query if url.query else '')
                        elif not url.netloc and url.path.startswith('/'):
                            value = '/backend/' + context + value
                    if key.lower() == 'set-cookie':
                        value = re.sub(r'(?i)(;\s*path=)/', r'\1/backend/' + context + '/', value)
                    self.send_header(key, value)
                self.send_header('Connection', 'close')
                self.send_header('Cache-Control', 'no-store')
                self.send_header('Referrer-Policy', 'no-referrer')
                self.end_headers()
                self.close_connection = True
                if self.command != 'HEAD':
                    while True:
                        data = response.read1(65536)
                        if not data:
                            break
                        self.wfile.write(data)
                        self.wfile.flush()
            except (ValueError, OSError, http.client.HTTPException):
                self.close_connection = True
            finally:
                connection.close()

        def websocket(self, port, path):
            # Tunnel raw frames; preserve backend authentication and origin checks.
            with socket.create_connection(('127.0.0.1', port), timeout=10) as upstream:
                headers = [f'GET {path} HTTP/1.1', f'Host: 127.0.0.1:{port}']
                headers += [f'{k}: {v}' for k, v in self.headers.items() if k.lower() not in ('host', 'origin', 'cf-access-jwt-assertion', 'authorization')]
                auth = AUTH_BY_PORT.get(port)
                if auth:
                    headers.append(f'Authorization: {auth}')
                if self.headers.get('Origin'):
                    headers.append(f'Origin: http://127.0.0.1:{port}')
                upstream.sendall(('\r\n'.join(headers) + '\r\n\r\n').encode())
                upstream.settimeout(None)
                self.close_connection = True
                while True:
                    ready, _, _ = select.select([upstream, self.connection], [], [], 300)
                    if not ready:
                        break
                    for source in ready:
                        data = source.recv(65536)
                        if not data:
                            return
                        (self.connection if source is upstream else upstream).sendall(data)

        do_GET = do_HEAD = do_POST = do_PUT = do_PATCH = do_DELETE = do_OPTIONS = dispatch
    return ThreadingHTTPServer(('127.0.0.1', state['portal_port'] if port is None else port), Handler)
