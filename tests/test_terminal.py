import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
import pty
import select
import time
import threading
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('in3t', ROOT / 'in3t.py')
t = importlib.util.module_from_spec(spec)
spec.loader.exec_module(t)


class TerminalTests(unittest.TestCase):
    def test_sidebar_shows_identity_state_and_visible_help(self):
        choices = [dict(id='HOST', name='HOST', user='alex'),
                   dict(id='a', name='CLIENT', user='ctx-a')]
        rows = t.sidebar_rows(choices, 1, 'a', {'HOST': 1, 'a': 2}, 30, 30)
        text = '\n'.join(row[1] for row in rows)
        self.assertIn('* CLIENT', text)
        self.assertIn('ctx-a', text)
        self.assertIn('2 terminals', text)
        self.assertIn('Enter', text)
        self.assertIn('help', text)
        self.assertTrue(any(role == 'selected' and 'CLIENT' in value for _, value, role in rows))

    def test_sidebar_fits_small_consoles_and_scrolls_selection(self):
        choices = [dict(id=str(i), name='VERY LONG CONTEXT ' + str(i), user='ctx-' + str(i))
                   for i in range(20)]
        for height, width in ((8, 12), (24, 30), (40, 30)):
            rows = t.sidebar_rows(choices, 19, '19', {}, height, width)
            self.assertTrue(all(0 <= y < height - 1 and len(text) < width for y, text, _ in rows))
            self.assertTrue(any(role == 'selected' for _, _, role in rows) or height < 12)

    def test_sidebar_help_explains_prefix_and_persistence(self):
        rows = t.sidebar_rows([], 0, 'HOST', {}, 30, 30, True)
        text = '\n'.join(row[1] for row in rows)
        self.assertIn('Ctrl+w', text)
        self.assertIn('detach safely', text)
        self.assertIn('keep running', text)

    def test_context_command_uses_restricted_helper(self):
        with patch.object(t, 'registered', return_value=[dict(id='work')]):
            self.assertEqual(t.shell_command('work'), 'sudo -n /usr/local/libexec/in3/terminal work')
            for value in ('other', 'work; id', '../root'):
                with self.assertRaises(ValueError):
                    t.shell_command(value)

    def test_helper_requires_sudo(self):
        with patch.object(t.os, 'geteuid', return_value=1000):
            with self.assertRaises(ValueError):
                t.terminal('work')

    def test_helper_rejects_unregistered_identity(self):
        with patch.object(t.os, 'geteuid', return_value=0), \
                patch.dict(os.environ, {'SUDO_UID': '1000'}), \
                patch.object(t, 'registered', return_value=[]):
            with self.assertRaises(ValueError):
                t.terminal('root')

    def test_helper_drops_host_environment_and_executes_as_context_user(self):
        user = SimpleNamespace(pw_uid=1234, pw_name='ctx-a', pw_dir='/home/ctx-a', pw_shell='/bin/bash')
        with patch.object(t.os, 'geteuid', return_value=0), \
                patch.dict(os.environ, {'SUDO_UID': '1000', 'DISPLAY': ':0', 'SECRET': 'host-secret'}), \
                patch.object(t, 'registered', return_value=[dict(id='a', user='ctx-a')]), \
                patch.object(t.pwd, 'getpwnam', return_value=user), \
                patch.object(t.os, 'chdir') as cd, patch.object(t.os, 'execvp') as execute:
            t.terminal('a')
            cd.assert_called_once_with('/home/ctx-a')
            argv = execute.call_args.args[1]
            self.assertEqual(argv[:6], ['runuser', '-u', 'ctx-a', '--', 'env', '-i'])
            self.assertIn('HOME=/home/ctx-a', argv)
            self.assertIn('IN3_CONTEXT=a', argv)
            self.assertNotIn('DISPLAY=:0', argv)
            self.assertNotIn('SECRET=host-secret', argv)

    def test_helper_cannot_open_root_or_host(self):
        for uid in (0, 1000):
            with patch.object(t.os, 'geteuid', return_value=0), \
                    patch.dict(os.environ, {'SUDO_UID': '1000'}), \
                    patch.object(t, 'registered', return_value=[dict(id='a', user='wrong')]), \
                    patch.object(t.pwd, 'getpwnam', return_value=SimpleNamespace(pw_uid=uid)):
                with self.assertRaises(ValueError):
                    t.terminal('a')

    def test_split_inherits_context_not_host(self):
        def fake(*args, **kwargs):
            return subprocess.CompletedProcess(args, 0, 'in3t\n' if 'display-message' in args else 'work\n')
        with patch.dict(os.environ, {'TMUX': 'test', 'TMUX_PANE': '%3'}), \
                patch.object(t, 'call', side_effect=fake) as call, \
                patch.object(t, 'registered', return_value=[dict(id='work')]):
            t.split(True)
            self.assertEqual(call.call_args.args, ('tmux', 'split-window', '-t', '%3', '-h',
                                                  'sudo -n /usr/local/libexec/in3/terminal work'))

    @unittest.skipUnless(shutil.which('tmux'), 'Requires tmux')
    def test_real_tmux_session_has_private_bindings_and_persistent_panels(self):
        # Isolated server: never touch the user's actual tmux sessions.
        with tempfile.TemporaryDirectory() as directory:
            socket = str(Path(directory) / 'tmux.sock')
            def call(*args, capture=False, check=True):
                return subprocess.run(['tmux', '-S', socket, *args[1:]], check=check,
                                      text=True, capture_output=capture)
            try:
                with patch.object(t, 'call', side_effect=call):
                    t.ensure_session()
                    t.ensure_session()
                    self.assertEqual(call('tmux', 'list-windows', '-t', 'in3t', '-F', '#{window_name}',
                                          capture=True).stdout.strip(), 'HOST')
                    table = call('tmux', 'show-option', '-v', '-t', 'in3t', 'key-table', capture=True)
                    self.assertEqual(table.stdout.strip(), 'in3t')
                    pane = call('tmux', 'display-message', '-p', '-t', 'in3t:HOST', '#{pane_id}',
                                capture=True).stdout.strip()
                    with patch.dict(os.environ, {'TMUX': socket, 'TMUX_PANE': pane}):
                        t.split(True)
                    self.assertEqual(call('tmux', 'display-message', '-p', '-t', 'in3t:HOST',
                                          '#{window_panes}', capture=True).stdout.strip(), '2')
                    t.enter('HOST', attach=False)
                    style = call('tmux', 'show-option', '-v', '-t', 'in3t', 'status-style', capture=True).stdout
                    self.assertIn('bg=black', style)
                    self.assertNotIn('green', style)
                    self.assertEqual(call('tmux', 'display-message', '-p', '-t', 'in3t:HOST',
                                          '#{window_panes}', capture=True).stdout.strip(), '3')
                    self.assertEqual(sum(len(row) > 1 and row[1] == '1'
                                         for row in t.panes('in3t:HOST')), 1)
                    # A real client on a pseudo-TTY with the Linux console TERM,
                    # no DISPLAY and no existing tmux client. Do not use X11.
                    master, slave = pty.openpty()
                    env = dict(os.environ, TERM='linux')
                    env.pop('DISPLAY', None)
                    env.pop('TMUX', None)
                    client = subprocess.Popen(['tmux', '-S', socket, 'attach-session', '-t', 'in3t'],
                                              stdin=slave, stdout=slave, stderr=slave, env=env)
                    os.close(slave)
                    try:
                        self.assertTrue(select.select([master], [], [], 5)[0])
                        output = os.read(master, 65536)
                        self.assertTrue(output)
                        def drain():
                            try:
                                while os.read(master, 65536):
                                    pass
                            except OSError:
                                pass
                        reader = threading.Thread(target=drain, daemon=True)
                        reader.start()
                        # Older tmux clients can process the next byte before
                        # switch-client finishes changing the key table.
                        os.write(master, b'\x17')
                        deadline = time.monotonic() + 5
                        while time.monotonic() < deadline:
                            table = call('tmux', 'list-clients', '-F', '#{client_key_table}',
                                         capture=True).stdout.strip()
                            if table == 'in3t-prefix':
                                break
                            time.sleep(.02)
                        self.assertEqual(table, 'in3t-prefix')
                        os.write(master, b'c')
                        def wait_for_sidebar(expected):
                            deadline = time.monotonic() + 5
                            while time.monotonic() < deadline:
                                active = call('tmux', 'display-message', '-p', '-t', 'in3t:HOST',
                                              '#{@in3_sidebar}', capture=True).stdout.strip()
                                if (active == '1') == expected:
                                    return True
                                time.sleep(.02)
                            return False
                        self.assertTrue(wait_for_sidebar(True))
                        os.write(master, b'\r')  # Enter returns to HOST's shell.
                        self.assertTrue(wait_for_sidebar(False))
                        sidebar = next(row[0] for row in t.panes('in3t:HOST')
                                       if len(row) > 1 and row[1] == '1')
                        view = call('tmux', 'capture-pane', '-p', '-t', sidebar, capture=True).stdout
                        self.assertIn('Terminal desktops', view)
                        self.assertIn('HOST', view)
                        self.assertIn('Enter', view)
                        terminals = [row[0] for row in t.panes('in3t:HOST') if len(row) == 1]
                        call('tmux', 'set-option', '-p', '-t', sidebar, '@in3_ui_revision', 'old')
                        t.ensure_sidebar('in3t:HOST')
                        self.assertEqual(terminals, [row[0] for row in t.panes('in3t:HOST') if len(row) == 1])
                        os.write(master, b'\x17d')  # Ctrl+w, d
                        self.assertEqual(client.wait(timeout=5), 0)
                        self.assertEqual(call('tmux', 'has-session', '-t', 'in3t',
                                              check=False, capture=True).returncode, 0)
                    finally:
                        if client.poll() is None:
                            client.kill()
                            client.wait(timeout=5)
                        os.close(master)
            finally:
                call('tmux', 'kill-server', check=False, capture=True)


if __name__ == '__main__':
    unittest.main()
