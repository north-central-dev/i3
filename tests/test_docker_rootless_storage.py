import importlib.util
import io
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

spec = importlib.util.spec_from_file_location(
    'docker_rootless_storage', Path(__file__).resolve().parents[1] / 'docker-rootless/storage.py')
storage = importlib.util.module_from_spec(spec)
spec.loader.exec_module(storage)


class StorageTests(unittest.TestCase):
    def test_namespace_environment_uses_owner_bus_not_root_bus(self):
        with patch.object(storage.os, 'getuid', return_value=0), \
                patch.object(storage.Path, 'read_text', return_value='0 1003 1\n1 200000 65536\n'):
            environment = storage.user_environment()
        self.assertEqual(environment['XDG_RUNTIME_DIR'], '/run/user/1003')
        self.assertEqual(environment['DBUS_SESSION_BUS_ADDRESS'], 'unix:path=/run/user/1003/bus')

    def test_namespace_helper_rejects_host_root(self):
        with patch.object(storage.os, 'getuid', return_value=0), \
                patch.object(storage.Path, 'read_text', return_value='0 0 4294967295\n'):
            with self.assertRaises(ValueError):
                storage.owner_uid()

    def test_repair_rejects_running_service_or_socket_and_unknown_state(self):
        for states in ('active\ninactive\n', 'inactive\nactive\n', '', 'activating\ninactive\n'):
            with self.subTest(states=states), patch.object(storage.subprocess, 'run',
                    return_value=SimpleNamespace(stdout=states)) as run:
                with self.assertRaises(ValueError):
                    storage.require_stopped()
                self.assertEqual(run.call_count, 1)

    def test_repair_rejects_daemon_started_outside_systemd(self):
        for code in (0, 2):
            with self.subTest(code=code), patch.object(storage.subprocess, 'run', side_effect=[
                    SimpleNamespace(stdout='inactive\ninactive\n'), SimpleNamespace(returncode=code)]):
                with self.assertRaises(ValueError):
                    storage.require_stopped()

    def test_acl_parser_counts_directories_not_entries(self):
        text = '# file: /docker\ndefault:user::rwx\ndefault:group::---\n\n'
        text += '# file: /docker/child\nuser::rwx\n\n'
        self.assertEqual(storage.default_acl_paths(io.StringIO(text)), ['/docker'])

    @unittest.skipUnless(shutil.which('getfacl') and shutil.which('setfacl'), 'Requires ACL tools')
    def test_check_and_repair_preserve_access_modes_volumes_and_symlink_targets(self):
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp)
            data = home / '.local/share/docker'
            data.mkdir(parents=True, mode=0o700)
            subprocess.run(['setfacl', '-m', 'd:u::rwx,d:g::---,d:o::---', str(data)], check=True)
            volume = data / 'volumes'
            volume.mkdir()
            contents = volume / 'secret'
            contents.write_text('keep volume contents')
            contents.chmod(0o600)
            external = home / 'external'
            external.mkdir()
            subprocess.run(['setfacl', '-m', 'd:u::rwx,d:g::---,d:o::---', str(external)], check=True)
            (data / 'link').symlink_to(external, target_is_directory=True)
            before = subprocess.run(['getfacl', '-cp', str(external)],
                                    check=True, capture_output=True, text=True).stdout
            with patch.object(storage, 'require_stopped') as stopped:
                self.assertEqual(len(storage.inspect_storage(data)), 2)
                stopped.assert_not_called()
                self.assertEqual(len(storage.inspect_storage(data, repair=True)), 2)
                self.assertEqual(stopped.call_count, 2)
                self.assertEqual(storage.inspect_storage(data), [])
            self.assertEqual(contents.read_text(), 'keep volume contents')
            self.assertEqual(contents.stat().st_mode & 0o777, 0o600)
            self.assertEqual(volume.stat().st_mode & 0o777, 0o700)
            self.assertEqual(data.stat().st_mode & 0o777, 0o700)
            after = subprocess.run(['getfacl', '-cp', str(external)],
                                   check=True, capture_output=True, text=True).stdout
            self.assertEqual(before, after)
            backups = list((home / '.local/state/in3ception/docker-acl').glob('*.backup'))
            self.assertEqual(len(backups), 1)
            self.assertEqual(backups[0].stat().st_mode & 0o777, 0o600)
            self.assertIn('default:user::rwx', backups[0].read_text())

    def test_storage_rejects_symlink_in_data_path(self):
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp)
            real = home / 'elsewhere'
            real.mkdir()
            data = home / 'docker'
            data.symlink_to(real, target_is_directory=True)
            with patch.object(storage.subprocess, 'run') as run:
                with self.assertRaises(ValueError):
                    storage.inspect_storage(data, repair=True)
                run.assert_not_called()

    def test_launcher_uses_rootless_namespace_without_sudo(self):
        account = SimpleNamespace(pw_dir='/home/ctx-a')
        with patch.object(storage.os, 'geteuid', return_value=1003), \
                patch.object(storage.os, 'getuid', return_value=1003), \
                patch.object(storage.pwd, 'getpwuid', return_value=account), \
                patch.object(storage.shutil, 'which', return_value='/usr/bin/tool'), \
                patch.object(storage.sys, 'argv', ['storage.py']), \
                patch.object(storage.subprocess, 'run') as run:
            storage.main()
        command = run.call_args.args[0]
        self.assertEqual(command[:2], ['rootlesskit', '--net=none'])
        self.assertIn('/home/ctx-a/.local/share/docker', command)
        self.assertNotIn('sudo', command)
        self.assertIn('def inspect_storage', run.call_args.kwargs['input'])


if __name__ == '__main__':
    unittest.main()
