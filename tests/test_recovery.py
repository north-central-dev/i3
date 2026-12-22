import importlib.util
import io
import os
from pathlib import Path
import stat
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

spec = importlib.util.spec_from_file_location('in3', Path(__file__).resolve().parents[1] / 'in3ception.py')
in3 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(in3)


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.host = SimpleNamespace(pw_uid=1000, pw_name='host', pw_dir='/home/host')
        self.ctx = dict(user='ctx-a', id='a')

    def test_context_uses_only_bounded_sudo_helper(self):
        with patch.object(in3, 'recovery_host', return_value=self.host), \
                patch.object(in3.os, 'getuid', return_value=1001), \
                patch.object(in3, 'run') as run, patch.object(in3, 'reset_host') as reset:
            in3.reset_navigation(SimpleNamespace(host_user=None))
        run.assert_called_once_with(['sudo', '-n', in3.RECOVERY, '1000'])
        reset.assert_not_called()

    def test_host_resets_without_sudo(self):
        with patch.object(in3, 'recovery_host', return_value=self.host), \
                patch.object(in3.os, 'getuid', return_value=1000), \
                patch.object(in3, 'run') as run, patch.object(in3, 'reset_host') as reset:
            args = SimpleNamespace(host_user=None)
            in3.reset_navigation(args)
        reset.assert_called_once_with(args)
        run.assert_not_called()

    def test_root_delegates_with_clean_environment(self):
        with tempfile.TemporaryDirectory() as temp:
            etc = Path(temp)
            (etc / '1000').mkdir()
            (etc / '1000/host.conf').touch()
            with patch.object(in3, 'ETC', etc), \
                    patch.object(in3.os, 'geteuid', return_value=0), \
                    patch.object(in3.pwd, 'getpwuid', return_value=self.host), \
                    patch.object(in3, 'contexts', return_value=[self.ctx]), \
                    patch.dict(os.environ, {'SUDO_USER': 'ctx-a', 'I3SOCK': '/evil', 'DISPLAY': ':101'}), \
                    patch.object(in3, 'run') as run:
                in3.reset_root(SimpleNamespace(uid=1000))
            argv = run.call_args.args[0]
            self.assertIn('-i', argv)
            self.assertNotIn('/evil', argv)
            self.assertNotIn('DISPLAY=:101', argv)
            self.assertEqual(argv[-1], '_reset-host')

    def test_root_rejects_unrelated_user(self):
        with tempfile.TemporaryDirectory() as temp:
            etc = Path(temp)
            (etc / '1000').mkdir()
            (etc / '1000/host.conf').touch()
            with patch.object(in3, 'ETC', etc), \
                    patch.object(in3.os, 'geteuid', return_value=0), \
                    patch.object(in3.pwd, 'getpwuid', return_value=self.host), \
                    patch.object(in3, 'contexts', return_value=[self.ctx]), \
                    patch.dict(os.environ, {'SUDO_USER': 'other'}), \
                    patch.object(in3, 'run') as run:
                with self.assertRaisesRegex(ValueError, 'does not belong'):
                    in3.reset_root(SimpleNamespace(uid=1000))
                run.assert_not_called()

    def test_context_auto_detects_registered_host(self):
        with tempfile.TemporaryDirectory() as temp:
            (Path(temp) / '1000').mkdir()
            with patch.object(in3, 'ETC', Path(temp)), \
                    patch.object(in3.pwd, 'getpwuid', side_effect=[SimpleNamespace(pw_uid=1001, pw_name='ctx-a'), self.host]), \
                    patch.object(in3, 'contexts', return_value=[self.ctx]):
                self.assertEqual(in3.recovery_host(SimpleNamespace(host_user=None)), self.host)

    def test_sudoers_limits_context_to_exact_reset_command(self):
        with tempfile.TemporaryDirectory() as temp:
            with patch.object(in3, 'ETC', Path(temp)), \
                    patch.object(in3, 'contexts', return_value=[self.ctx]), \
                    patch.object(in3, 'write') as write, patch.object(in3, 'run'):
                in3.refresh_sudoers(self.host)
            text = write.call_args_list[0].args[1]
            self.assertIn(f'ctx-a, host ALL=(root) NOPASSWD: {in3.RECOVERY} 1000\n', text)
            self.assertNotIn('*', text)
            self.assertNotIn('ctx-a ALL=(root) NOPASSWD: ' + in3.HELPER, text)

    def test_reset_uses_host_socket_and_preserves_contexts(self):
        pid = os.getpid()
        path = Path(f'/run/user/{os.getuid()}/i3/ipc-socket.{pid}')
        host = SimpleNamespace(pw_uid=os.getuid(), pw_name='host', pw_dir='/home/host')
        with patch.object(in3.os, 'geteuid', return_value=1000), \
                patch.object(in3.pwd, 'getpwuid', return_value=host), \
                patch.object(in3, 'recovery_socket', return_value=path), \
                patch.dict(os.environ, {'I3SOCK': '/nested/socket', 'DISPLAY': ':101'}), \
                patch.object(in3, 'stop_installed_watchers') as watchers, \
                patch.object(in3, 'i3_message') as msg, \
                patch.object(in3, 'stop') as stop, \
                patch.object(in3.sys, 'stdout', io.StringIO()):
            in3.reset_host(SimpleNamespace())
            self.assertEqual(os.environ['I3SOCK'], str(path))
            self.assertNotEqual(os.environ.get('DISPLAY'), ':101')
        watchers.assert_called_once_with(host)
        self.assertEqual([c.args[0] for c in msg.call_args_list], [
            'mode "default"', 'workspace --no-auto-back-and-forth "0: HOST"',
            'reload', 'mode "default"'])
        stop.assert_not_called()

    def test_socket_discovery_ignores_stale_foreign_and_non_socket_paths(self):
        paths = []
        for uid, mode in [(1000, stat.S_IFSOCK), (1000, stat.S_IFSOCK),
                          (1001, stat.S_IFSOCK), (1000, stat.S_IFREG)]:
            path = MagicMock()
            path.lstat.return_value = SimpleNamespace(st_uid=uid, st_mode=mode)
            paths.append(path)
        directory = MagicMock()
        directory.__truediv__.return_value = directory
        directory.glob.return_value = paths
        with patch.object(in3, 'Path', return_value=directory), \
                patch.object(in3.subprocess, 'run', side_effect=[
                    SimpleNamespace(returncode=1), SimpleNamespace(returncode=0)]) as run:
            self.assertIs(in3.recovery_socket(1000), paths[1])
        self.assertEqual(run.call_count, 2)
        self.assertEqual(run.call_args.kwargs['timeout'], 2)

    def test_socket_discovery_refuses_ambiguous_host(self):
        directory = MagicMock()
        directory.__truediv__.return_value = directory
        paths = [MagicMock(), MagicMock()]
        for path in paths:
            path.lstat.return_value = SimpleNamespace(st_uid=1000, st_mode=stat.S_IFSOCK)
        directory.glob.return_value = paths
        with patch.object(in3, 'Path', return_value=directory), \
                patch.object(in3.subprocess, 'run', return_value=SimpleNamespace(returncode=0)):
            with self.assertRaisesRegex(ValueError, 'single active i3'):
                in3.recovery_socket(1000)


if __name__ == '__main__':
    unittest.main()
