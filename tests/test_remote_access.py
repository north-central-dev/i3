import importlib.util
from pathlib import Path
from types import SimpleNamespace
import json
import base64
import io
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('remote', ROOT / 'remote-access/remote.py')
r = importlib.util.module_from_spec(spec)
spec.loader.exec_module(r)


class RemoteAccessTests(unittest.TestCase):
    def test_ssh_setup_qr_links_to_assistant_not_pairing(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(r, 'DIRECTORY', Path(temp)), \
                patch.object(r, 'qr_executable', return_value='/usr/bin/qrencode'), \
                patch.object(r, 'run') as run, patch.object(r.sys, 'stdout', new_callable=io.StringIO) as output:
            (Path(temp) / 'state.json').write_text(json.dumps(dict(domain='example.com', gateway_enabled=True)))
            r.ssh_setup()
            self.assertEqual(run.call_args.kwargs['input'], 'https://code.example.com/setup/ssh')
            self.assertIn('in3-remote ssh-authorize', output.getvalue())
            self.assertNotIn('one-time', output.getvalue())

    def test_gateway_source_does_not_duplicate_markers(self):
        with tempfile.TemporaryDirectory() as temp:
            file = Path(temp) / 'gateway.py'
            source = '# ' + r.MARKER + '\n'
            file.write_text(source * 2 + '#!/usr/bin/python3\n')
            self.assertEqual(r.gateway_source(SimpleNamespace(__file__=str(file))), source + '#!/usr/bin/python3\n')

    def test_update_installs_qr_and_refreshes_command_without_restarting_services(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(r, 'DIRECTORY', Path(temp)), \
                patch.object(r, 'qr_executable') as qr, patch.object(r, 'write') as write, \
                patch.object(r, 'run') as run, patch.object(r.sys, 'stdout', new_callable=io.StringIO):
            r.update_command()
            qr.assert_called_once_with(False)
            self.assertEqual(write.call_args.args[0], r.COMMAND)
            self.assertEqual(write.call_args.args[2], 0o755)
            self.assertIn('def show_pair', write.call_args.args[1])
            run.assert_not_called()

    def test_authorize_public_key_preserves_existing_keys_and_is_repeatable(self):
        key = 'ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA in3-test'
        with tempfile.TemporaryDirectory() as temp, patch.object(r.Path, 'home', return_value=Path(temp)):
            directory = Path(temp) / '.ssh'
            directory.mkdir()
            authorized = directory / 'authorized_keys'
            authorized.write_text('# existing keys stay')
            first = r.authorize_public_key(key)
            second = r.authorize_public_key(key)
            self.assertFalse(first['already_authorized'])
            self.assertTrue(second['already_authorized'])
            self.assertEqual(authorized.read_text(), '# existing keys stay\n' + key + '\n')
            self.assertEqual(authorized.stat().st_mode & 0o777, 0o600)
            self.assertEqual(directory.stat().st_mode & 0o777, 0o700)

    def test_authorize_refuses_symlinks_and_private_keys(self):
        key = 'ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA in3-test'
        with tempfile.TemporaryDirectory() as temp, patch.object(r.Path, 'home', return_value=Path(temp)):
            directory = Path(temp) / '.ssh'
            directory.mkdir()
            other = Path(temp) / 'other'
            other.write_text('untouched')
            (directory / 'authorized_keys').symlink_to(other)
            with self.assertRaises(OSError):
                r.authorize_public_key(key)
            self.assertEqual(other.read_text(), 'untouched')
            for invalid in ('-----BEGIN OPENSSH PRIVATE KEY-----', key + '\n' + key, 'command="bad" ' + key):
                with self.assertRaises(ValueError):
                    r.authorize_public_key(invalid)

    def test_pair_qr_uses_stdin_and_does_not_print_raw_credential(self):
        url = 'https://code.example.com/backend/work/auth/connect/private-onetime'
        with patch.object(r, 'run') as run, patch.object(r.sys, 'stdout', new_callable=io.StringIO) as output:
            r.show_pair(url, 'WORK', '/usr/bin/qrencode')
            self.assertEqual(run.call_args.kwargs['input'], url)
            self.assertNotIn(url, str(run.call_args.args))
            self.assertIn('ANSIUTF8', run.call_args.args[0])
            self.assertNotIn('private-onetime', output.getvalue())
            self.assertIn('ON YOUR PHONE', output.getvalue())

    def test_pair_link_is_explicit_fallback(self):
        with patch.object(r, 'run') as run, patch.object(r.sys, 'stdout', new_callable=io.StringIO) as output:
            r.show_pair('https://code.example.com/secret', 'HOST')
            self.assertEqual(output.getvalue().strip(), 'https://code.example.com/secret')
            run.assert_not_called()

    def test_missing_qr_dependency_respects_skip_packages(self):
        with patch.object(r.shutil, 'which', return_value=None), patch.object(r, 'run') as run:
            with self.assertRaisesRegex(ValueError, 'pair --link'):
                r.qr_executable(skip_packages=True)
            run.assert_not_called()

    def test_pair_installs_qr_dependency_when_missing(self):
        with patch.object(r.shutil, 'which', side_effect=[None, '/usr/bin/true']), \
                patch.object(r, 'run') as run, patch.object(r.sys, 'stdout', new_callable=io.StringIO):
            self.assertEqual(r.qr_executable(), '/usr/bin/true')
            run.assert_called_once_with(['apt-get' if r.UBUNTU else 'dnf', 'install', '-y', 'qrencode'])

    def test_cloudflare_forbidden_identifies_permission_without_secret(self):
        for path, permission in [('/accounts/account/access/apps', 'Access: Apps and Policies'),
                                 ('/accounts/account/cfd_tunnel/tunnel/configurations', 'Cloudflare Tunnel'),
                                 ('/zones/zone/dns_records?name=code.example.com', 'DNS')]:
            failure = urllib.error.HTTPError('https://api.cloudflare.com', 403, 'Forbidden', {}, None)
            with patch.object(r.urllib.request, 'urlopen', side_effect=failure):
                with self.assertRaises(ValueError) as error:
                    r.cloudflare_request('private-api-token', path, 'POST', {})
            self.assertIn(permission, str(error.exception))
            self.assertIn('POST', str(error.exception))
            self.assertNotIn('private-api-token', str(error.exception))

    def test_instructions_are_in_script_and_use_installed_state(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(r, 'DIRECTORY', Path(temp)), \
                patch.object(r.sys, 'stdout', new_callable=io.StringIO) as output:
            (Path(temp) / 'state.json').write_text(json.dumps(dict(domain='example.com', host='owner', gateway_enabled=True)))
            r.instructions()
            self.assertIn('ssh.example.com', output.getvalue())
            self.assertIn('https://code.example.com', output.getvalue())
            self.assertIn('User owner', output.getvalue())
            self.assertIn('No pairing or QR required', output.getvalue())
            self.assertIn('sudo in3-remote start --host-user owner', output.getvalue())
            self.assertIn('ON THE HOST', output.getvalue())
            self.assertIn('ON THE REMOTE DEVICE / BROWSER', output.getvalue())
            self.assertIn('ON YOUR PHONE / TERMUX', output.getvalue())
            self.assertIn('AFTER SSH LOGIN', output.getvalue())
            self.assertIn('OpenCode web works without SSH or Termux', output.getvalue())
            self.assertNotIn('Local gateway ready: True', output.getvalue())

    def test_publish_code_preserves_ssh_and_verifies_access_before_route(self):
        settings = dict(account_id='account', tunnel_id='tunnel', zone_id='zone',
                        access_app_id='ssh-app', allowed_email='owner@example.com')
        config = dict(ingress=[dict(hostname='ssh.example.com', service='ssh://127.0.0.1:2222'),
                              dict(service='http_status:404')], **{'warp-routing': {'enabled': False}})
        responses = [[], dict(allowed_idps=['otp']), dict(id='code-app'), [], dict(id='policy'),
                     [dict(decision='allow', include=[dict(email=dict(email='owner@example.com'))])],
                     dict(config=config), {}, [], {}]
        with tempfile.TemporaryDirectory() as temp, patch.object(r, 'DIRECTORY', Path(temp)), \
                patch.object(r, 'cloudflare_request', side_effect=responses) as request, \
                patch.object(r.urllib.request, 'urlopen') as health:
            health.return_value.__enter__.return_value = io.StringIO('{"proxy_ready":true}')
            (Path(temp) / 'state.json').write_text(json.dumps(dict(domain='example.com', portal_port=8787, gateway_enabled=True)))
            (Path(temp) / 'cloudflare.json').write_text(json.dumps(settings))
            r.publish_code('api-secret')
            route = request.call_args_list[7].args[3]['config']
            self.assertEqual(route['ingress'][0]['service'], 'ssh://127.0.0.1:2222')
            self.assertEqual(route['ingress'][1], dict(hostname='code.example.com', service='http://127.0.0.1:8787'))
            self.assertEqual(route['ingress'][-1]['service'], 'http_status:404')
            self.assertEqual(route['warp-routing'], {'enabled': False})
            self.assertTrue(request.call_args_list[5].args[1].endswith('/policies'))

    def test_publish_code_rejects_broad_access_before_changing_routes(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(r, 'DIRECTORY', Path(temp)), \
                patch.object(r.urllib.request, 'urlopen') as health, \
                patch.object(r, 'cloudflare_request', side_effect=[
                    [dict(id='code-app', domain='code.example.com', name='in3 OpenCode', type='self_hosted')],
                    [dict(decision='allow', include=[{'everyone': {}}])]]) as request:
            health.return_value.__enter__.return_value = io.StringIO('{"proxy_ready":true}')
            (Path(temp) / 'state.json').write_text(json.dumps(dict(domain='example.com', portal_port=8787, gateway_enabled=True)))
            (Path(temp) / 'cloudflare.json').write_text(json.dumps(dict(account_id='account', allowed_email='owner@example.com')))
            with self.assertRaises(ValueError):
                r.publish_code('secret')
            self.assertEqual(request.call_count, 2)

    def test_connect_api_fetches_tunnel_token_only_after_access_guards(self):
        settings = dict(account_id='a' * 32, tunnel_id='12345678-1234-1234-1234-123456789abc',
                        access_app_id='12345678-1234-1234-1234-123456789def', allowed_email='owner@example.com')
        token = base64.b64encode(json.dumps(dict(a=settings['account_id'], t=settings['tunnel_id'],
                                                s=base64.b64encode(b'secret').decode())).encode()).decode()
        responses = [dict(id=settings['tunnel_id'], remote_config=True),
                     dict(domain='ssh.example.com', type='self_hosted'),
                     [dict(decision='allow', include=[dict(email=dict(email='owner@example.com'))])],
                     dict(config=dict(ingress=[dict(hostname='ssh.example.com', service='ssh://127.0.0.1:2222')])), token]
        with tempfile.TemporaryDirectory() as temp, patch.object(r, 'DIRECTORY', Path(temp)), \
                patch.object(r, 'cloudflare_request', side_effect=responses) as request, \
                patch.object(r, 'install_connector') as install, patch.object(r, 'write') as write:
            (Path(temp) / 'state.json').write_text(json.dumps(dict(domain='example.com', ssh_port=2222)))
            r.connect_api(settings, 'api-secret')
            install.assert_called_once_with(token)
            self.assertTrue(request.call_args.args[1].endswith('/token'))
            self.assertNotIn('api-secret', str(write.call_args_list))

    def test_connect_api_refuses_broad_access_policy(self):
        settings = dict(account_id='a' * 32, tunnel_id='12345678-1234-1234-1234-123456789abc',
                        access_app_id='12345678-1234-1234-1234-123456789def', allowed_email='owner@example.com')
        with tempfile.TemporaryDirectory() as temp, patch.object(r, 'DIRECTORY', Path(temp)), \
                patch.object(r, 'cloudflare_request', side_effect=[dict(id=settings['tunnel_id'], remote_config=True),
                   dict(domain='ssh.example.com', type='self_hosted'), [dict(decision='allow', include=[{'everyone': {}}])]]) as request, \
                patch.object(r, 'install_connector') as install:
            (Path(temp) / 'state.json').write_text(json.dumps(dict(domain='example.com', ssh_port=2222)))
            with self.assertRaises(ValueError):
                r.connect_api(settings, 'api-secret')
            install.assert_not_called()
            self.assertEqual(request.call_count, 3)
    def test_tunnel_token_validation_never_echoes_the_secret(self):
        valid = base64.b64encode(json.dumps(dict(a='account', t='12345678-1234-1234-1234-123456789abc',
                                               s=base64.b64encode(b'private-test-secret').decode())).encode()).decode()
        r.validate_token(valid)
        for invalid in ('ssh', 'private-test-secret', 'cloudflared service install ' + valid,
                        base64.b64encode(b'{}').decode(), base64.b64encode(b'[]').decode()):
            with self.assertRaises(ValueError) as error:
                r.validate_token(invalid)
            self.assertNotIn(invalid, str(error.exception))
    def test_unset_opencode_port_uses_managed_default_without_starting(self):
        with patch.object(r.os, 'geteuid', return_value=1000), \
                patch.object(r.shutil, 'which', return_value='/bin/opencode'), \
                patch.object(r, 'run', return_value=SimpleNamespace(stdout='')) as run, \
                patch.object(r.sys, 'stdout', new_callable=io.StringIO) as output:
            r.local_user('inspect')
            self.assertEqual(json.loads(output.getvalue()), {'port': 49374})
            self.assertEqual(run.call_count, 1)
    def test_real_loopback_inventory_rejects_unknown_hosts(self):
        with tempfile.TemporaryDirectory() as temp:
            with socket.socket() as probe:
                probe.bind(('127.0.0.1', 0))
                port = probe.getsockname()[1]
            state = dict(domain='example.com', portal_port=port,
                         contexts=[dict(name='<script>', user='ctx-test', error='not installed')])
            (Path(temp) / 'state.json').write_text(json.dumps(state))
            code = ('import importlib.util,sys; from pathlib import Path; '
                    's=importlib.util.spec_from_file_location("r",sys.argv[1]); '
                    'm=importlib.util.module_from_spec(s); s.loader.exec_module(m); '
                    'm.DIRECTORY=Path(sys.argv[2]); m.serve_portal()')
            process = subprocess.Popen([sys.executable, '-I', '-c', code,
                                        str(ROOT / 'remote-access/remote.py'), temp],
                                       stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
            try:
                deadline = time.monotonic() + 5
                while True:
                    try:
                        with urllib.request.urlopen(f'http://127.0.0.1:{port}/health', timeout=1) as response:
                            health = json.load(response)
                        break
                    except urllib.error.URLError:
                        if time.monotonic() > deadline or process.poll() is not None:
                            self.fail('Inventory failed to start')
                        time.sleep(.03)
                self.assertFalse(health['proxy_ready'])
                with urllib.request.urlopen(f'http://127.0.0.1:{port}/') as response:
                    self.assertIn('&lt;script&gt;', response.read().decode())
                request = urllib.request.Request(f'http://127.0.0.1:{port}/', headers={'Host': 'evil.example'})
                with self.assertRaises(urllib.error.HTTPError) as error:
                    urllib.request.urlopen(request)
                self.assertEqual(error.exception.code, 404)
                error.exception.close()
            finally:
                process.terminate()
                process.communicate(timeout=5)

    def test_ssh_is_loopback_and_keys_only(self):
        config = r.ssh_config('alex', 2222)
        for text in ('ListenAddress 127.0.0.1', 'Port 2222', 'PasswordAuthentication no',
                     'PermitRootLogin no', 'AllowUsers alex', 'KbdInteractiveAuthentication no'):
            self.assertIn(text, config)
        for user in ('root\nAllowUsers *', 'a b', '../alex'):
            with self.assertRaises(ValueError):
                r.ssh_config(user, 2222)

    def test_start_rejects_port_collisions_before_starting(self):
        users = [dict(id='host', user='alex'), dict(id='a', user='ctx-a')]
        with patch.object(r, 'accounts', return_value=users), \
                patch.object(r, 'user_action', return_value={'port': 49400}) as action:
            with self.assertRaises(ValueError):
                r.inspect(None, start=True)
            self.assertEqual([call.args[1] for call in action.call_args_list], ['inspect', 'inspect'])

    def test_start_preserves_ports_and_uses_real_users(self):
        users = [dict(id='host', user='alex'), dict(id='a', user='ctx-a')]
        with patch.object(r, 'accounts', return_value=users), \
                patch.object(r, 'user_action', side_effect=lambda user, action: {'port': 49400 if user == 'alex' else 49401}) as action:
            r.inspect(None, start=True)
            self.assertEqual([call.args for call in action.call_args_list],
                             [('alex', 'inspect'), ('ctx-a', 'inspect'), ('alex', 'start'), ('ctx-a', 'start')])

    def test_inventory_is_explicitly_not_a_proxy_and_escapes_labels(self):
        state = dict(domain='example.com', contexts=[dict(name='<script>', user='ctx-a', port=49400)])
        with patch.object(r, 'connected', return_value=True):
            page = r.portal_page(state).decode()
        self.assertIn('&lt;script&gt;', page)
        self.assertIn('is not enabled yet', page)
        self.assertNotIn('<script>', page)
        self.assertNotIn('password', page)

    def test_connect_requires_access_confirmation_without_asking_token(self):
        with patch.object(r.getpass, 'getpass') as prompt:
            with self.assertRaises(ValueError):
                r.connect(SimpleNamespace(access_ready=False))
            prompt.assert_not_called()

    def test_run_can_query_inactive_units(self):
        with patch.object(r.subprocess, 'run') as run:
            r.run(['systemctl', 'status', 'missing'], check=False)
            self.assertFalse(run.call_args.kwargs['check'])

    def test_selinux_never_reassigns_another_service_port(self):
        with patch.object(r.shutil, 'which', return_value='/bin/tool'), \
                patch.object(r, 'run', side_effect=[SimpleNamespace(stdout='Enforcing'),
                                                   SimpleNamespace(stdout='http_port_t tcp 2222\n')]) as run:
            with self.assertRaises(ValueError):
                r.selinux_ssh_port(2222)
            self.assertEqual(run.call_count, 2)


if __name__ == '__main__':
    unittest.main()
