"""Exercise the real Neovim terminal UI through a Linux-console PTY."""
import fcntl
import json
import os
from pathlib import Path
import pty
import select
import shutil
import struct
import subprocess
import tempfile
import termios
import threading
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(shutil.which('nvim') and shutil.which('tmux'), 'Requires Neovim and tmux')
class NativeTerminalTests(unittest.TestCase):
    def test_real_console_ui_navigation_splits_contexts_and_detach(self):
        self.exercise_console(100, 32)

    def test_small_console_ui_navigation_splits_contexts_and_detach(self):
        self.exercise_console(80, 24)

    def exercise_console(self, columns, rows):
        with tempfile.TemporaryDirectory(prefix='in3t-native-') as temp:
            base = Path(temp)
            socket, remote = str(base / 'tmux'), str(base / 'nvim')
            # Synthetic shells: this tests UI, not sudo authorization or real accounts.
            payload = dict(home=temp, contexts=[dict(id=name, name=name, user='test-' + name.lower(),
                           command=f'env IN3_CONTEXT={name} /bin/bash --noprofile --norc')
                           for name in ('HOST', 'DEMO')])
            def tmux(*args, check=True):
                return subprocess.run(['tmux', '-S', socket, *args], capture_output=True,
                                      text=True, check=check)
            env = dict(os.environ, TERM='linux', IN3_TUI=json.dumps(payload))
            env.pop('DISPLAY', None)
            env.pop('TMUX', None)
            import shlex
            command = shlex.join(['env', 'IN3_TUI=' + json.dumps(payload), 'nvim', '--clean', '-n',
                                  '-u', 'NONE', '-i', 'NONE', '--listen', remote, '-c',
                                  'lua dofile(' + json.dumps(str(ROOT / 'desktop/terminal.lua')) + ')'])
            subprocess.run(['tmux', '-S', socket, 'new-session', '-d', '-x', str(columns), '-y', str(rows),
                            '-s', 'test', command], env=env, check=True, capture_output=True)
            tmux('set-option', '-t', 'test', 'status', 'off')
            tmux('set-option', '-t', 'test', 'window-size', 'smallest')
            # Match the production transport too, not just the Lua UI.
            tmux('set-option', '-t', 'test', 'key-table', 'in3t-native')
            tmux('bind-key', '-T', 'in3t-native', 'C-b', 'switch-client', '-T', 'in3t-native-prefix')
            tmux('bind-key', '-T', 'in3t-native', 'F10', 'detach-client')
            tmux('bind-key', '-T', 'in3t-native-prefix', 'd', 'detach-client')
            tmux('bind-key', '-T', 'in3t-native-prefix', 'C-b', 'send-keys', 'C-b')
            master, slave = pty.openpty()
            fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack('HHHH', rows, columns, 0, 0))
            client = subprocess.Popen(['tmux', '-S', socket, 'attach', '-t', 'test'],
                                      stdin=slave, stdout=slave, stderr=slave, env=env)
            os.close(slave)
            def drain(fd):
                try:
                    while os.read(fd, 65536):
                        pass
                except OSError:
                    pass
            threading.Thread(target=drain, args=(master,), daemon=True).start()
            other = None
            other_master = None
            def query(lua):
                result = subprocess.run(['nvim', '--server', remote, '--remote-expr',
                                         'luaeval(' + json.dumps(lua) + ')'], capture_output=True, text=True, timeout=5)
                return result.stdout.strip() if result.returncode == 0 else ''
            def wait(lua, expected):
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline:
                    if query(lua) == expected:
                        return
                    time.sleep(.03)
                self.fail(f'{lua}: wanted {expected}, got {query(lua)}')
            count = '#vim.tbl_filter(function(w) return vim.bo[vim.api.nvim_win_get_buf(w)].buftype == "terminal" end, vim.api.nvim_tabpage_list_wins(0))'
            try:
                wait('vim.t.in3_context', 'HOST')
                wait(count, '1')
                wait('vim.bo.buftype', 'nofile')
                wait('vim.api.nvim_get_mode().mode', 'n')
                # No initial Escape needed: selector is immediately usable.
                os.write(master, b'\r')
                wait('vim.bo.buftype', 'terminal')
                wait('vim.api.nvim_get_mode().mode', 't')
                # Space must reach bash unchanged in TERMINAL mode.
                os.write(master, b'echo SPACE_IS_SAFE\r')
                wait('tostring(vim.tbl_contains(vim.api.nvim_buf_get_lines(0, 0, -1, false), "SPACE_IS_SAFE"))', 'true')
                os.write(master, b'\x1b\x1b')  # Esc Esc -> Normal -> Space v
                wait('vim.api.nvim_get_mode().mode:sub(1, 1)', 'n')
                os.write(master, b' v')
                wait(count, '2')
                original = query('vim.api.nvim_get_current_win()')
                os.write(master, b'\x1b\x1b')
                wait('vim.api.nvim_get_mode().mode:sub(1, 1)', 'n')
                os.write(master, b' s')
                wait(count, '3')
                wait('tostring(vim.api.nvim_win_get_position(' + original + ')[2] == vim.api.nvim_win_get_position(0)[2])', 'true')
                os.write(master, b'\x1b[[B')  # TERM=linux F2, no Ctrl chord.
                wait('vim.bo.buftype', 'nofile')
                # Mouse/native cursor movement must select the same item as j/k.
                query('vim.api.nvim_win_set_cursor(0, {9, 0})')
                wait('In3.selected()', '2')
                os.write(master, b'l')  # Vim-style open from the selector.
                wait('vim.t.in3_context', 'DEMO')
                wait(count, '1')
                os.write(master, b'\x1b\x1b')
                wait('vim.api.nvim_get_mode().mode:sub(1, 1)', 'n')
                os.write(master, b'h')  # Plain h in navigation, no leader.
                wait('vim.bo.buftype', 'nofile')
                os.write(master, b'h')  # Selector h returns to the terminal.
                wait('vim.bo.buftype', 'terminal')
                os.write(master, b' ?')
                wait('vim.api.nvim_win_get_config(0).relative', 'editor')
                os.write(master, b'q')
                wait('vim.api.nvim_win_get_config(0).relative', '')
                # Capture exactly what the terminal client draws, for review.
                capture = tmux('capture-pane', '-p', '-t', 'test').stdout
                self.assertIn('in3t', capture)
                self.assertIn('DEMO', capture)
                self.assertIn('NAVIGATION', capture)
                if os.environ.get('IN3_UI_CAPTURE'):
                    Path(os.environ['IN3_UI_CAPTURE']).write_text(capture)
                jobs = query('vim.json.encode(vim.tbl_map(function(b) return vim.b[b].terminal_job_id end, vim.tbl_filter(function(b) return vim.bo[b].buftype == "terminal" end, vim.api.nvim_list_bufs())))')
                query('dofile(' + json.dumps(str(ROOT / 'desktop/terminal.lua')) + ')')
                wait('vim.bo.buftype', 'nofile')
                self.assertEqual(jobs, query('vim.json.encode(vim.tbl_map(function(b) return vim.b[b].terminal_job_id end, vim.tbl_filter(function(b) return vim.bo[b].buftype == "terminal" end, vim.api.nvim_list_bufs())))'))
                wait(count, '1')
                # Reproduce a large emulator and a smaller physical console
                # attached concurrently: the editor must fit the smaller one.
                other_master, other_slave = pty.openpty()
                fcntl.ioctl(other_slave, termios.TIOCSWINSZ, struct.pack('HHHH', 24, 80, 0, 0))
                other = subprocess.Popen(['tmux', '-S', socket, 'attach', '-t', 'test'],
                                         stdin=other_slave, stdout=other_slave, stderr=other_slave, env=env)
                os.close(other_slave)
                threading.Thread(target=drain, args=(other_master,), daemon=True).start()
                wait('tostring(vim.o.columns)', '80')
                os.write(master, b'\x1b[21~')  # Linux F10, from navigation.
                self.assertEqual(client.wait(timeout=5), 0)
                self.assertIsNone(other.poll())  # Only the originating client detached.
                self.assertEqual(tmux('has-session', '-t', 'test', check=False).returncode, 0)
                wait('vim.t.in3_context', 'DEMO')  # editor and terminals survived.
            finally:
                tmux('kill-server', check=False)
                if client.poll() is None:
                    client.kill()
                client.wait(timeout=5)
                if other:
                    if other.poll() is None:
                        other.kill()
                    other.wait(timeout=5)
                if other_master is not None:
                    os.close(other_master)
                os.close(master)


if __name__ == '__main__':
    unittest.main()
