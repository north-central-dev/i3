#!/usr/bin/python3 -I
# Managed by in3 remote
"""Prepare loopback-only SSH/OpenCode services without publishing them."""
import argparse
import base64
import binascii
import getpass
import html
import json
import platform
import os
from pathlib import Path
import pwd
import re
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import uuid
import urllib.error
import urllib.request
import urllib.parse
import time
import fcntl
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

DIRECTORY = Path('/etc/in3/remote')
UNITS = Path('/etc/systemd/system')
COMMAND = Path('/usr/local/bin/in3-remote')
CREDENTIALS_FILE = DIRECTORY / 'context-passwords.json'
MARKER = 'Managed by in3 remote'
UBUNTU = platform.freedesktop_os_release().get('ID') == 'ubuntu'


def run(args, **kwargs):
    kwargs.setdefault('check', True)
    return subprocess.run([str(a) for a in args], **kwargs)


def write(path, text, mode=0o644, secret=False):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.parent.stat().st_uid != 0 or path.parent.stat().st_mode & 0o022:
        raise ValueError('Untrusted directory: ' + str(path.parent))
    if path.is_symlink():
        raise ValueError('Refusing to replace symlink: ' + str(path))
    if path.exists() and (path.stat().st_uid != 0 or
                         (not secret and MARKER not in path.read_text()[:200])):
        raise ValueError('File not managed by this integration: ' + str(path))
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as output:
        temporary = Path(output.name)
        output.write(text.encode())
    try:
        temporary.chmod(mode)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def ssh_config(user, port):
    if not re.fullmatch(r'[a-z_][a-z0-9_-]*', user) or not 1024 <= port <= 65535:
        raise ValueError('Invalid SSH user or port')
    return f'''# {MARKER}
Port {port}
ListenAddress 127.0.0.1
HostKey /etc/ssh/ssh_host_ed25519_key
HostKey /etc/ssh/ssh_host_rsa_key
PidFile /run/in3-sshd.pid
AuthorizedKeysFile .ssh/authorized_keys
AllowUsers {user}
PermitRootLogin no
PubkeyAuthentication yes
PasswordAuthentication no
KbdInteractiveAuthentication no
UsePAM yes
X11Forwarding no
AllowTcpForwarding local
PermitTunnel no
ClientAliveInterval 60
ClientAliveCountMax 3
Subsystem sftp internal-sftp
'''


def unit(description, command, extra=''):
    return f'''# {MARKER}
[Unit]
Description={description}
After=network.target
[Service]
ExecStart={command}
Restart=on-failure
RestartSec=3
{extra}
[Install]
WantedBy=multi-user.target
'''


def accounts(host):
    result = [dict(id='host', name='HOST', user=host.pw_name)]
    for file in sorted((Path('/etc/in3ception') / str(host.pw_uid) / 'contexts').glob('*.json')):
        ctx = json.loads(file.read_text())
        if not re.fullmatch(r'[a-z][a-z0-9_-]*', ctx['id']):
            raise ValueError('Invalid context ID')
        account = pwd.getpwnam(ctx['user'])
        if account.pw_uid < 1000 or account.pw_uid == 65534:
            raise ValueError('Invalid context user')
        result.append(dict(id=ctx['id'], name=ctx['name'], user=account.pw_name))
    return result


def user_action(user, action, public_key=None):
    account = pwd.getpwnam(user)
    home = account.pw_dir
    command = ['runuser', '-u', user, '--', 'env', '-i',
                  f'HOME={home}', f'USER={user}', f'LOGNAME={user}', f'SHELL={account.pw_shell}',
                  f'PATH={home}/.opencode/bin:{home}/.npm-global/bin:{home}/.local/bin:{home}/bin:/usr/local/bin:/usr/bin:/bin',
                  f'XDG_CONFIG_HOME={home}/.config', 'LANG=C.UTF-8',
                  '/usr/bin/python3', '-I', '-', '_user', action]
    if public_key is not None:
        command += ['--public-key', public_key]
    result = run(command,
                 input=Path(__file__).read_text(), capture_output=True, text=True, cwd=home, timeout=45)
    return json.loads(result.stdout)


def local_user(action, public_key=None):
    if os.geteuid() == 0:
        raise ValueError('Do not run OpenCode as root')
    if action == 'authorize':
        print(json.dumps(authorize_public_key(public_key)))
        return
    executable = shutil.which('opencode')
    if not executable:
        print(json.dumps(dict(error='OpenCode is not installed')))
        return
    try:
        if action == 'pair':
            state = json.loads((DIRECTORY / 'state.json').read_text())
            output = run([executable, 'pair', '--url', 'https://code.' + state['domain']],
                         capture_output=True, text=True, timeout=30).stdout
            urls = re.findall(r'https?://[^\s]+', output)
            path = next((urllib.parse.urlsplit(url).path for url in urls
                         if urllib.parse.urlsplit(url).path.startswith('/auth/connect/')), None)
            if not path:
                raise ValueError('Unrecognized pairing response')
            print(json.dumps(dict(pair_path=path)))
            return
        if action == 'password':
            password = run([executable, 'service', 'get', 'password'],
                           capture_output=True, text=True, timeout=15).stdout.strip()
            if not password:
                raise ValueError('Password unavailable')
            print(json.dumps(dict(password=password)))
            return
        configured = run([executable, 'service', 'get', 'port'], capture_output=True, text=True, timeout=15).stdout.strip()
        # An unset service override prints nothing; V2's managed default is 49374.
        port = int(configured or '49374')
        if not 1024 <= port <= 65535:
            raise ValueError('Invalid port')
        if action == 'start':
            run([executable, 'service', 'start'], capture_output=True, timeout=30)
        print(json.dumps(dict(port=port)))
    except (ValueError, subprocess.SubprocessError):
        print(json.dumps(dict(error='Could not query or start OpenCode. Check it as this user.')))


def inspect(host, start=False):
    entries, used = accounts(host), {}
    for entry in entries:
        entry.update(user_action(entry['user'], 'inspect'))
        port = entry.get('port')
        if port is not None:
            if port in used and used[port] != entry['user']:
                raise ValueError(f'Port {port} shared by {used[port]} and {entry["user"]}. Configure OpenCode per user first.')
            used[port] = entry['user']
    if start:
        for entry in entries:
            if entry.get('port'):
                entry.update(user_action(entry['user'], 'start'))
    return entries


def selinux_ssh_port(port):
    if not shutil.which('getenforce') or run(['getenforce'], capture_output=True, text=True).stdout.strip() == 'Disabled':
        return
    if not shutil.which('semanage'):
        raise ValueError('Install policycoreutils-python-utils for semanage to authorize the SELinux SSH port')
    output = run(['semanage', 'port', '-l'], capture_output=True, text=True).stdout
    for row in output.splitlines():
        parts = row.split(None, 2)
        if len(parts) != 3 or parts[1] != 'tcp':
            continue
        for item in parts[2].split(','):
            bounds = item.strip().split('-')
            if not all(bound.isdigit() for bound in bounds):
                continue
            if int(bounds[0]) <= port <= int(bounds[-1]):
                if parts[0] == 'ssh_port_t':
                    return
                if parts[0] not in ('port_t', 'unreserved_port_t'):
                    raise ValueError(f'Port {port} belongs to SELinux type {parts[0]}. Refusing to reassign it.')
    run(['semanage', 'port', '-a', '-t', 'ssh_port_t', '-p', 'tcp', str(port)])


def collect_passwords(entries):
    passwords = {}
    for entry in entries:
        if not entry.get('port') or entry.get('error'):
            continue
        password = user_action(entry['user'], 'password').get('password')
        if password:
            passwords[entry['id']] = password
    return passwords


def write_credentials(entries):
    passwords = {}
    if CREDENTIALS_FILE.is_file():
        try:
            previous = json.loads(CREDENTIALS_FILE.read_text())
            if isinstance(previous, dict):
                passwords = {key: value for key, value in previous.items()
                             if isinstance(key, str) and isinstance(value, str)}
        except (OSError, ValueError):
            passwords = {}
    known = {entry['id'] for entry in entries}
    passwords = {key: value for key, value in passwords.items() if key in known}
    passwords.update(collect_passwords(entries))
    write(CREDENTIALS_FILE, json.dumps(passwords, indent=2) + '\n', 0o600, secret=True)
    return passwords


def write_portal_unit():
    write(UNITS / 'in3-remote-portal.service', unit('in3 OpenCode portal',
          f'/usr/bin/python3 -I {COMMAND} portal',
          f'LoadCredential=context-passwords:{CREDENTIALS_FILE}\n'
          'DynamicUser=yes\nNoNewPrivileges=yes\nProtectSystem=strict\nProtectHome=yes\nPrivateTmp=yes'))


def prepare(args, host):
    previous = None
    if (DIRECTORY / 'state.json').is_file():
        previous = json.loads((DIRECTORY / 'state.json').read_text())
        if previous['host'] != host.pw_name or previous['ssh_port'] != args.ssh_port:
            raise ValueError('Integration already belongs to another host or SSH port. Stop it before changing settings.')
    if not args.skip_packages:
        if UBUNTU:
            # Installing openssh-server on Ubuntu can activate the system SSH socket.
            # Require an explicit host decision before exposing any network listener.
            if not shutil.which('sshd'):
                raise ValueError('Install openssh-server first and review ssh.socket and ssh.service. '
                                 'Ubuntu may enable network SSH during installation.')
        else:
            run(['dnf', 'install', '-y', 'openssh-server', 'policycoreutils-python-utils'])
    if not shutil.which('sshd'):
        raise ValueError('Missing openssh-server')
    entries = inspect(host)
    for port, service in ((args.ssh_port, 'in3-remote-ssh.service'), (args.portal_port, 'in3-remote-portal.service')):
        active = run(['systemctl', 'is-active', service], capture_output=True, text=True, check=False).stdout.strip()
        if connected(port) and active != 'active':
            raise ValueError(f'Local port {port} is busy. Choose another port.')
        if any(entry.get('port') == port for entry in entries):
            raise ValueError(f'Port {port} reserved for an OpenCode backend')
    selinux_ssh_port(args.ssh_port)
    entries = inspect(host, start=True)  # Never changes ports or restarts existing backends.
    run(['ssh-keygen', '-A'])
    if UBUNTU:
        Path('/run/sshd').mkdir(mode=0o755, exist_ok=True)
    write(DIRECTORY / 'sshd_config', ssh_config(host.pw_name, args.ssh_port), 0o600)
    run(['/usr/sbin/sshd', '-t', '-f', DIRECTORY / 'sshd_config'])
    write(COMMAND, Path(__file__).read_text(), 0o755)
    state = dict(managed_by=MARKER, host=host.pw_name, domain=args.domain,
                 ssh_port=args.ssh_port, portal_port=args.portal_port, contexts=entries,
                 gateway_enabled=bool(previous and previous.get('gateway_enabled')))
    write(DIRECTORY / 'state.json', json.dumps(state, indent=2) + '\n')
    write_credentials(entries)
    write(UNITS / 'in3-remote-ssh.service', unit('in3 SSH (loopback, keys only)',
          f'/usr/sbin/sshd -D -e -f {DIRECTORY}/sshd_config'))
    write_portal_unit()
    run(['systemctl', 'daemon-reload'])
    run(['systemctl', 'enable', '--now', 'in3-remote-ssh.service', 'in3-remote-portal.service'])
    run(['systemctl', 'restart', 'in3-remote-portal.service'])
    for entry in entries:
        print(f'{entry["name"]}: ' + (entry.get('error') or f'Local OpenCode 127.0.0.1:{entry["port"]}'))
    print(f'SSH ready: ssh -p {args.ssh_port} {host.pw_name}@127.0.0.1')
    print(f'Local portal: http://127.0.0.1:{args.portal_port} — ' +
          ('gateway enabled' if state['gateway_enabled'] else 'inventory only; run gateway to enable'))
    if not (Path(host.pw_dir) / '.ssh/authorized_keys').is_file():
        print('WARNING: host ~/.ssh/authorized_keys missing. Authorize the Termux key before connecting.')
    print(f'Cloudflare SSH route: ssh.{args.domain} → ssh://127.0.0.1:{args.ssh_port}')
    print('Main sshd, firewall, OpenCode ports and DNS unchanged.')


def connected(port):
    try:
        with socket.create_connection(('127.0.0.1', port), timeout=.3):
            return True
    except OSError:
        return False


def portal_page(state):
    cards = []
    for entry in state['contexts']:
        port = entry.get('port')
        status = 'local port open' if port and connected(port) else 'unavailable'
        cards.append('<article><h2>' + html.escape(entry['name']) + '</h2><p>' +
                     html.escape(entry['user']) + '</p><p>' + status + '</p><code>' +
                     (f'127.0.0.1:{port}' if port else html.escape(entry.get('error', 'no port'))) + '</code></article>')
    return ('<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width">'
            '<title>in3 · OpenCode</title><style>body{font:16px system-ui;background:#171717;color:#ccc;max-width:900px;margin:40px auto;padding:20px}'
            'main{display:grid;grid-template-columns:repeat(auto-fit,minmax(230px,1fr));gap:16px}article{border:1px solid #444;padding:20px;border-radius:8px}'
            'aside{padding:16px;border:1px solid #666;margin-bottom:24px}h1,h2{color:#eee}</style>'
            '<h1>in3 · OpenCode by context</h1><aside>Local inventory ready. The gateway at code.' +
            html.escape(state['domain']) + ' is not enabled yet. Tokens and credentials are hidden.</aside><main>' +
            ''.join(cards) + '</main></html>').encode()


def serve_portal():
    state = json.loads((DIRECTORY / 'state.json').read_text())
    if state.get('gateway_enabled'):
        load_gateway().server(state).serve_forever()
        return
    allowed = {'127.0.0.1', 'localhost', 'code.' + state['domain']}
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            host = self.headers.get('Host', '').split(':')[0]
            if host not in allowed or self.path not in ('/', '/health'):
                self.send_error(404)
                return
            data = b'{"inventory":true,"proxy_ready":false}' if self.path == '/health' else portal_page(state)
            self.send_response(200)
            self.send_header('Content-Type', 'application/json' if self.path == '/health' else 'text/html; charset=utf-8')
            self.send_header('Content-Length', str(len(data)))
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('Content-Security-Policy', "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'")
            self.end_headers()
            self.wfile.write(data)
        def log_message(self, *args):
            pass
    ThreadingHTTPServer(('127.0.0.1', state['portal_port']), Handler).serve_forever()


def validate_token(token):
    try:
        data = json.loads(base64.b64decode(token, validate=True))
        if not isinstance(data, dict) or not all(isinstance(data.get(key), str) and data[key] for key in ('a', 't', 's')):
            raise ValueError()
        uuid.UUID(data['t'])
        if not base64.b64decode(data['s'], validate=True):
            raise ValueError()
    except (ValueError, TypeError, binascii.Error):
        raise ValueError('Invalid token. Copy just the tunnel token from the installation command.') from None


def connect(args):
    if not args.access_ready:
        raise ValueError('Configure Cloudflare Access first and confirm with --access-ready')
    if not (DIRECTORY / 'state.json').is_file():
        raise ValueError('Run prepare before connecting the tunnel')
    token = getpass.getpass('Tunnel token (hidden; keep private): ').strip()
    install_connector(token)


def install_connector(token):
    executable = shutil.which('cloudflared')
    if not executable or Path(executable).stat().st_uid != 0 or Path(executable).stat().st_mode & 0o022:
        raise ValueError('Install cloudflared as root in a trusted path')
    if not token or any(c.isspace() for c in token):
        raise ValueError('Invalid token')
    validate_token(token)
    write(DIRECTORY / 'tunnel-token', token + '\n', 0o600, secret=True)
    write(UNITS / 'in3-remote-tunnel.service', unit('in3 Cloudflare Tunnel',
          f'{executable} tunnel --no-autoupdate run --token-file %d/tunnel-token',
          f'LoadCredential=tunnel-token:{DIRECTORY}/tunnel-token\nDynamicUser=yes\nNoNewPrivileges=yes\nProtectSystem=strict\nProtectHome=yes\nPrivateTmp=yes'))
    run(['systemctl', 'daemon-reload'])
    run(['systemctl', 'enable', '--now', 'in3-remote-tunnel.service'])
    run(['systemctl', 'restart', 'in3-remote-tunnel.service'])
    print('Connector enabled. Manage routes and policies in Cloudflare. No DNS records created.')


def cloudflare_request(api_token, path, method='GET', body=None):
    request = urllib.request.Request('https://api.cloudflare.com/client/v4' + path,
                                     headers={'Authorization': 'Bearer ' + api_token, 'Content-Type': 'application/json'},
                                     method=method, data=json.dumps(body).encode() if body is not None else None)
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            data = json.load(response)
    except urllib.error.HTTPError as error:
        status = error.code
        error.close()
        if '/access/' in path:
            permission = 'Account → Access: Apps and Policies → Edit'
        elif '/cfd_tunnel/' in path:
            permission = 'Account → Cloudflare Tunnel → Edit'
        elif '/dns_records' in path:
            permission = 'Zone → DNS → Edit'
        else:
            permission = 'check API token permissions'
        endpoint = re.sub(r'[a-fA-F0-9-]{32,}', '<id>', path.split('?', 1)[0])
        raise ValueError(f'Cloudflare HTTP {status} for {method} {endpoint}: '
                         f'{permission}; also check the account and zone scope of the token') from None
    except urllib.error.URLError:
        raise ValueError('Could not connect to the Cloudflare API') from None
    if not data.get('success'):
        raise ValueError('Cloudflare rejected the request. Local credentials unchanged.')
    return data['result']


def load_gateway():
    import importlib.util
    path = Path(__file__).resolve().parent / 'gateway.py'
    if not path.is_file():
        path = Path('/usr/local/share/in3/remote/gateway.py')
    spec = importlib.util.spec_from_file_location('in3_gateway', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def gateway_source(gateway):
    source = Path(gateway.__file__).read_text()
    marker = '# ' + MARKER + '\n'
    while source.startswith(marker):
        source = source[len(marker):]
    return marker + source


def install_gateway():
    state = json.loads((DIRECTORY / 'state.json').read_text())
    gateway = load_gateway()
    passwords = write_credentials(state['contexts'])
    gateway.configure_auth(state, passwords)
    for entry in state['contexts']:
        if entry.get('port') and not entry.get('error'):
            gateway.check_backend(entry['port'])
    write('/usr/local/share/in3/remote/gateway.py', gateway_source(gateway))
    write(COMMAND, Path(__file__).read_text(), 0o755)
    state['gateway_enabled'] = True
    write(DIRECTORY / 'state.json', json.dumps(state, indent=2) + '\n')
    write_portal_unit()
    run(['systemctl', 'daemon-reload'])
    run(['systemctl', 'restart', 'in3-remote-portal.service'])
    deadline = time.monotonic() + 10
    while True:
        try:
            with urllib.request.urlopen(f'http://127.0.0.1:{state["portal_port"]}/health', timeout=1) as response:
                if json.load(response).get('proxy_ready'):
                    break
        except urllib.error.URLError:
            pass
        if time.monotonic() > deadline:
            raise ValueError('Gateway not ready. Publication cancelled.')
        time.sleep(.1)


def publish_code(api_token):
    state = json.loads((DIRECTORY / 'state.json').read_text())
    if not state.get('gateway_enabled'):
        raise ValueError('Install and test the local gateway before publishing')
    with urllib.request.urlopen(f'http://127.0.0.1:{state["portal_port"]}/health', timeout=5) as response:
        if not json.load(response).get('proxy_ready'):
            raise ValueError('Local gateway unavailable. Publication cancelled.')
    settings = json.loads((DIRECTORY / 'cloudflare.json').read_text())
    base = '/accounts/' + settings['account_id']
    hostname = 'code.' + state['domain']
    apps = cloudflare_request(api_token, base + '/access/apps')
    app = next((app for app in apps if app.get('domain') == hostname), None)
    if app and (app.get('name') != 'in3 OpenCode' or app.get('type') != 'self_hosted'):
        raise ValueError('Existing Access application is unmanaged. No changes made.')
    if not app:
        ssh = cloudflare_request(api_token, base + '/access/apps/' + settings['access_app_id'])
        app = cloudflare_request(api_token, base + '/access/apps', 'POST',
                                dict(name='in3 OpenCode', domain=hostname, type='self_hosted',
                                     allowed_idps=ssh['allowed_idps'], session_duration='12h'))
    policies_path = base + '/access/apps/' + app['id'] + '/policies'
    policies = cloudflare_request(api_token, policies_path)
    expected = [{'email': {'email': settings['allowed_email']}}]
    if not policies:
        cloudflare_request(api_token, policies_path, 'POST',
                           dict(name='in3 Access', decision='allow', precedence=1, include=expected))
        policies = cloudflare_request(api_token, policies_path)
    if len(policies) != 1 or policies[0].get('decision') != 'allow' or policies[0].get('include') != expected:
        raise ValueError('Unexpected Access policies. Publication cancelled.')
    path = base + '/cfd_tunnel/' + settings['tunnel_id'] + '/configurations'
    config = cloudflare_request(api_token, path)['config']
    service = f'http://127.0.0.1:{state["portal_port"]}'
    routes = [route for route in config['ingress'] if route.get('hostname') == hostname]
    if routes and (len(routes) != 1 or routes[0].get('service') != service):
        raise ValueError('Existing code route is unmanaged. No changes made.')
    if not routes:
        config['ingress'].insert(len(config['ingress']) - 1, dict(hostname=hostname, service=service))
        cloudflare_request(api_token, path, 'PUT', dict(config=config))
    dns_path = '/zones/' + settings['zone_id'] + '/dns_records'
    dns = cloudflare_request(api_token, dns_path + '?name=' + hostname)
    target = settings['tunnel_id'] + '.cfargotunnel.com'
    if dns and (len(dns) != 1 or dns[0]['type'] != 'CNAME' or dns[0]['content'] != target or not dns[0]['proxied']):
        raise ValueError('Existing code DNS record is unmanaged. Refusing to replace it.')
    if not dns:
        cloudflare_request(api_token, dns_path, 'POST', dict(type='CNAME', name=hostname, content=target, proxied=True))
    print('Gateway published with Access protection: https://' + hostname)


def instructions():
    state = json.loads((DIRECTORY / 'state.json').read_text())
    print(f'''REMOTE ACCESS

Host: {state['host']}. Local gateway: {'enabled' if state.get('gateway_enabled') else 'disabled'}.
This local status does not verify external access.

ON THE REMOTE DEVICE / BROWSER
OpenCode web works without SSH or Termux.
Open https://code.{state['domain']} and sign in with your authorized email.
Select a context. No pairing or QR required with automatic authentication.
If a context fails to load, run on the host:
    sudo in3-remote start --host-user {state['host']}

OPTIONAL SSH ACCESS
Download the setup script from https://code.{state['domain']}/setup/ssh

ON YOUR PHONE / TERMUX
    termux-setup-storage
Grant file access, then run:
    bash ~/storage/downloads/in3-ssh-setup.sh
The script creates a dedicated key and preserves existing keys.

ON THE HOST as {state['host']}
    in3-remote ssh-authorize
Paste the public key shown in Termux. Never paste the private key.

ON YOUR PHONE / TERMUX
    ssh in3
Complete Cloudflare Access sign-in when prompted.

AFTER SSH LOGIN
    in3t

For other clients, install OpenSSH and cloudflared, create a key and add:
Host in3
    HostName ssh.{state['domain']}
    User {state['host']}
    ProxyCommand cloudflared access ssh --hostname %h
Authorize the public key with in3-remote ssh-authorize on the host.
Run in3-remote instructions to show this guide again.
''')


def qr_executable(skip_packages=False):
    executable = shutil.which('qrencode')
    if not executable:
        if skip_packages:
            raise ValueError('Missing qrencode. Install the qrencode package '
                             'or use pair --link to display only the link')
        print('Installing qrencode to generate the QR code locally…', flush=True)
        run(['apt-get' if UBUNTU else 'dnf', 'install', '-y', 'qrencode'])
        executable = shutil.which('qrencode')
    if not executable or Path(executable).stat().st_uid != 0 or Path(executable).stat().st_mode & 0o022:
        raise ValueError('Install qrencode as root in a trusted path')
    return executable


def show_pair(url, context, executable=None):
    if executable is None:
        print(url)
        return
    print(f'ON YOUR PHONE: scan this QR code to connect OpenCode ({context}).', flush=True)
    # Pass the one-time credential through stdin, never command arguments.
    run([executable, '-t', 'ANSIUTF8', '-m', '2'], input=url, text=True)
    print('Open the link in your browser and verify your email with Cloudflare Access.')
    print('This one-time QR code is private. Never share screenshots. Use --link for a URL.')


def update_command(skip_packages=False):
    qr_executable(skip_packages)
    write(COMMAND, Path(__file__).read_text(), 0o755)
    state_path = DIRECTORY / 'state.json'
    if state_path.is_file():
        state = json.loads(state_path.read_text())
        if state.get('gateway_enabled'):
            passwords = write_credentials(state['contexts'])
            gateway = load_gateway()
            gateway.configure_auth(state, passwords)
            target = Path('/usr/local/share/in3/remote/gateway.py')
            source = gateway_source(gateway)
            write(target, source)
            write_portal_unit()
            run(['systemctl', 'daemon-reload'])
            run(['systemctl', 'restart', 'in3-remote-portal.service'])
            print('Portal updated. Web clients may reconnect. Backends unchanged.')
    print('in3-remote updated.')
    print('Cloudflare unchanged. SSH, tunnel and OpenCode services were not restarted.')
    domain = 'example.com'
    if state_path.is_file():
        domain = json.loads(state_path.read_text()).get('domain', domain)
    print('In a browser, open https://code.' + domain)
    print('No pairing required. The gateway authenticates to each backend.')
    print('To set up SSH on your phone: sudo in3-remote ssh-setup')


def ssh_setup(skip_packages=False):
    state = json.loads((DIRECTORY / 'state.json').read_text())
    if not state.get('gateway_enabled'):
        raise ValueError('Enable the gateway before downloading the phone setup script')
    executable = qr_executable(skip_packages)
    url = 'https://code.' + state['domain'] + '/setup/ssh'
    print('ON YOUR PHONE: scan the QR code, verify your email and download the setup script.', flush=True)
    run([executable, '-t', 'ANSIUTF8', '-m', '2'], input=url, text=True)
    print('You can also open:', url)
    print('IN TERMUX (once): termux-setup-storage; grant file access.')
    print('IN TERMUX: bash ~/storage/downloads/in3-ssh-setup.sh')
    print('Then ON THE HOST: in3-remote ssh-authorize; paste the public key from the setup script.')


def authorize_public_key(key):
    if os.geteuid() == 0:
        raise ValueError('Authorize as the host user without sudo')
    key = (key or '').strip()
    fields = key.split()
    if ('\n' in key or '\r' in key or len(key) > 16384 or len(fields) < 2 or
            fields[0] not in ('ssh-ed25519', 'ssh-rsa', 'ecdsa-sha2-nistp256', 'ecdsa-sha2-nistp384', 'ecdsa-sha2-nistp521')):
        raise ValueError('Paste a single public SSH key without authorized_keys options. Never paste private keys.')
    checked = run(['ssh-keygen', '-lf', '-'], input=key + '\n', capture_output=True, text=True, check=False)
    if checked.returncode:
        raise ValueError('Invalid SSH public key')
    directory = Path.home() / '.ssh'
    directory.mkdir(mode=0o700, exist_ok=True)
    descriptor = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        if os.fstat(descriptor).st_uid != os.geteuid():
            raise ValueError('SSH directory belongs to another user')
        os.fchmod(descriptor, 0o700)
        fd = os.open('authorized_keys', os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600, dir_fd=descriptor)
        with os.fdopen(fd, 'r+', encoding='utf-8') as output:
            metadata = os.fstat(output.fileno())
            if metadata.st_uid != os.geteuid() or not stat.S_ISREG(metadata.st_mode) or metadata.st_nlink != 1:
                raise ValueError('Unsafe authorized_keys file or ownership')
            fcntl.flock(output.fileno(), fcntl.LOCK_EX)
            os.fchmod(output.fileno(), 0o600)
            text = output.read()
            exists = any(line.split()[:2] == fields[:2] for line in text.splitlines())
            if not exists:
                output.seek(0, os.SEEK_END)
                output.write(('\n' if text and not text.endswith('\n') else '') + key + '\n')
            return dict(fingerprint=checked.stdout.strip(), already_authorized=exists)
    finally:
        os.close(descriptor)


def ssh_authorize():
    state = json.loads((DIRECTORY / 'state.json').read_text())
    host = pwd.getpwnam(state['host'])
    if os.geteuid() not in (0, host.pw_uid):
        raise ValueError('Run as ' + host.pw_name + ' on the host')
    print('ON THE HOST: paste the public key shown by the Termux setup script.')
    key = input('SSH public key: ')
    result = user_action(host.pw_name, 'authorize', key) if os.geteuid() == 0 else authorize_public_key(key)
    print('Already authorized.' if result['already_authorized'] else 'Phone authorized. Existing keys preserved.')
    print('Fingerprint:', result['fingerprint'])
    print('Compare fingerprints. In Termux run ssh in3, then run in3t on the host.')


def connect_api(settings, api_token):
    state = json.loads((DIRECTORY / 'state.json').read_text())
    account, tunnel_id, app_id = settings['account_id'], settings['tunnel_id'], settings['access_app_id']
    if not re.fullmatch(r'[a-f0-9]{32}', account):
        raise ValueError('Invalid account ID')
    uuid.UUID(tunnel_id)
    uuid.UUID(app_id)
    base = '/accounts/' + account
    tunnel = cloudflare_request(api_token, base + '/cfd_tunnel/' + tunnel_id)
    if tunnel.get('deleted_at') or not tunnel.get('remote_config') or tunnel.get('id') != tunnel_id:
        raise ValueError('Tunnel unavailable or not remotely managed')
    app = cloudflare_request(api_token, base + '/access/apps/' + app_id)
    if app.get('domain') != 'ssh.' + state['domain'] or app.get('type') != 'self_hosted':
        raise ValueError('Access application does not protect the expected SSH hostname')
    policies = cloudflare_request(api_token, base + '/access/apps/' + app_id + '/policies')
    expected = [{'email': {'email': settings['allowed_email']}}]
    if (len(policies) != 1 or policies[0].get('decision') != 'allow' or
            policies[0].get('include') != expected):
        raise ValueError('Access policy does not restrict access to the configured email')
    config = cloudflare_request(api_token, base + '/cfd_tunnel/' + tunnel_id + '/configurations')['config']
    routes = [route for route in config.get('ingress', []) if route.get('hostname') == app['domain']]
    if len(routes) != 1 or routes[0].get('service') != f'ssh://127.0.0.1:{state["ssh_port"]}':
        raise ValueError('Tunnel route does not match local SSH')
    token = cloudflare_request(api_token, base + '/cfd_tunnel/' + tunnel_id + '/token')
    validate_token(token)
    identity = json.loads(base64.b64decode(token))
    if identity['a'] != account or identity['t'] != tunnel_id:
        raise ValueError('Received credential belongs to another tunnel or account')
    install_connector(token)
    saved = dict(managed_by=MARKER)
    saved.update({key: settings[key] for key in ('account_id', 'zone_id', 'tunnel_id',
                                                'access_app_id', 'allowed_email') if key in settings})
    write(DIRECTORY / 'cloudflare.json', json.dumps(saved, indent=2) + '\n', 0o600)
    write(COMMAND, Path(__file__).read_text(), 0o755)
    print('API token used in memory only. Access and route verified.')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['prepare', 'start', 'status', 'connect', 'connect-api', 'gateway', 'instructions', 'pair', 'ssh-setup', 'ssh-authorize', 'update', 'portal', '_user'])
    parser.add_argument('user_action', nargs='?', choices=['inspect', 'start', 'pair', 'authorize', 'password'])
    parser.add_argument('--public-key', help=argparse.SUPPRESS)
    parser.add_argument('--context', default='host')
    parser.add_argument('--link', action='store_true', help='With pair, show the URL instead of the QR code')
    parser.add_argument('--host-user')
    parser.add_argument('--domain', help='Your domain for SSH and the portal')
    parser.add_argument('--ssh-port', type=int, default=2222)
    parser.add_argument('--portal-port', type=int, default=8787)
    parser.add_argument('--skip-packages', action='store_true')
    parser.add_argument('--access-ready', action='store_true')
    parser.add_argument('--cloudflare-config', type=Path)
    args = parser.parse_args()
    if args.action == '_user':
        local_user(args.user_action, args.public_key)
        return
    if args.action == 'portal':
        serve_portal()
        return
    if args.action == 'instructions':
        instructions()
        return
    if args.action == 'ssh-authorize':
        ssh_authorize()
        return
    if os.geteuid() != 0:
        parser.error('Run via bash remote-access/setup.sh or sudo in3-remote')
    if args.action == 'update':
        update_command(args.skip_packages)
        return
    if args.action == 'ssh-setup':
        ssh_setup(args.skip_packages)
        return
    if args.domain is None:
        state_path = DIRECTORY / 'state.json'
        args.domain = 'example.com'
        if args.action == 'prepare' and state_path.is_file():
            args.domain = json.loads(state_path.read_text())['domain']
    if not re.fullmatch(r'[a-z0-9]+(?:[.-][a-z0-9]+)*\.[a-z]{2,}', args.domain):
        parser.error('Invalid domain')
    if any(not 1024 <= port <= 65535 for port in (args.ssh_port, args.portal_port)) or args.ssh_port == args.portal_port:
        parser.error('Invalid ports')
    if args.action == 'connect':
        connect(args)
        return
    if args.action == 'connect-api':
        path = args.cloudflare_config or Path(__file__).resolve().parent / 'cloudflare.json'
        if not args.cloudflare_config and not path.is_file():
            path = DIRECTORY / 'cloudflare.json'
        if not path.is_file():
            parser.error('Missing cloudflare.json. Copy remote-access/cloudflare.example.json and fill in your settings.')
        settings = json.loads(path.read_text())
        api_token = getpass.getpass('Cloudflare API token (hidden): ').strip()
        if not api_token or any(c.isspace() for c in api_token):
            raise ValueError('API token is empty or contains whitespace')
        connect_api(settings, api_token)
        return
    if args.action == 'gateway':
        install_gateway()
        api_token = getpass.getpass('Cloudflare API token (hidden): ').strip()
        if not api_token or any(c.isspace() for c in api_token):
            raise ValueError('API token is empty or contains whitespace')
        publish_code(api_token)
        instructions()
        return
    name = args.host_user or os.environ.get('SUDO_USER')
    if not name:
        parser.error('Specify --host-user when running directly as root')
    host = pwd.getpwnam(name)
    if host.pw_uid < 1000 or host.pw_uid == 65534:
        parser.error('Invalid host user')
    if args.action == 'pair':
        entry = next((entry for entry in accounts(host) if entry['id'] == args.context), None)
        if not entry:
            raise ValueError('Unknown context')
        executable = None if args.link else qr_executable(args.skip_packages)
        result = user_action(entry['user'], 'pair')
        if not result.get('pair_path'):
            raise ValueError(result.get('error', 'Pairing unavailable'))
        state = json.loads((DIRECTORY / 'state.json').read_text())
        url = 'https://code.' + state['domain'] + '/backend/' + entry['id'] + result['pair_path']
        show_pair(url, entry['name'], executable)
        return
    if args.action == 'prepare':
        prepare(args, host)
    elif args.action == 'start':
        entries = inspect(host, start=True)
        state_path = DIRECTORY / 'state.json'
        state = json.loads(state_path.read_text())
        if state['host'] != host.pw_name:
            raise ValueError('Integration belongs to another host')
        state['contexts'] = entries
        write(state_path, json.dumps(state, indent=2) + '\n')
        write_credentials(entries)
        write_portal_unit()
        run(['systemctl', 'daemon-reload'])
        run(['systemctl', 'start', 'in3-remote-ssh.service', 'in3-remote-portal.service'])
        run(['systemctl', 'restart', 'in3-remote-portal.service'])
    else:
        for entry in inspect(host):
            port = entry.get('port')
            print(f'{entry["name"]}: ' + (entry.get('error') or f'127.0.0.1:{port} — ' + ('open' if connected(port) else 'closed')))
        run(['systemctl', '--no-pager', 'status', 'in3-remote-ssh.service', 'in3-remote-portal.service', 'in3-remote-tunnel.service'], check=False)


if __name__ == '__main__':
    try:
        main()
    except (ValueError, KeyError, OSError, subprocess.SubprocessError) as error:
        print(f'in3-remote: {error}', file=sys.stderr)
        sys.exit(1)
