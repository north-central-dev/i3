import importlib.util
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location(
    'docker_rootless_install', Path(__file__).resolve().parents[1] / 'docker-rootless/install.py')
installer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(installer)


class RootlessTests(unittest.TestCase):
    def test_subids_require_large_range_for_target(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'subuid'
            account = SimpleNamespace(pw_name='ctx-a', pw_uid=1003)
            path.write_text('ctx-b:100000:65536\nctx-a:200000:65535\n')
            with self.assertRaisesRegex(ValueError, 'missing 65536'):
                installer.validate_subids(account, path)
            path.write_text('1003:200000:65536\n')
            installer.validate_subids(account, path)

    def test_user_setup_refuses_root(self):
        with patch.object(installer.os, 'geteuid', return_value=0), \
                patch.object(installer.subprocess, 'run') as run:
            with self.assertRaisesRegex(ValueError, 'root'):
                installer.apply_user()
            run.assert_not_called()

    def test_rootless_setup_preserves_config_and_is_repeatable(self):
        with tempfile.TemporaryDirectory() as temp:
            config = Path(temp) / '.bashrc'
            config.write_text('# existing user config\n')
            with patch.object(installer.os, 'geteuid', return_value=1003), \
                    patch.dict(installer.os.environ, HOME=temp, USER='ctx-a', SHELL='/bin/bash',
                               XDG_RUNTIME_DIR='/run/user/1003'), \
                    patch.object(installer.subprocess, 'run',
                                 return_value=SimpleNamespace(stdout='["name=seccomp,profile=builtin","name=rootless"]')) as run:
                installer.apply_user()
                first = config.read_text()
                installer.apply_user()
            self.assertEqual(first, config.read_text())
            self.assertTrue(first.startswith('# existing user config\n'))
            self.assertIn('export DOCKER_HOST=unix:///run/user/1003/docker.sock', first)
            self.assertIn('export DOCKER_CONTEXT=rootless', first)
            self.assertEqual(run.call_args_list[0].args[0],
                             ['setfacl', '-k', f'{temp}/.local/share/docker'])
            self.assertEqual(run.call_args_list[1].args[0],
                             ['dockerd-rootless-setuptool.sh', 'install', '--force'])
            self.assertEqual(run.call_args.args[0][:3],
                             ['docker', '--host', 'unix:///run/user/1003/docker.sock'])

    def test_non_rootless_daemon_is_rejected_before_shell_changes(self):
        with tempfile.TemporaryDirectory() as temp:
            with patch.object(installer.os, 'geteuid', return_value=1003), \
                    patch.dict(installer.os.environ, HOME=temp, XDG_RUNTIME_DIR='/run/user/1003'), \
                    patch.object(installer.subprocess, 'run', return_value=SimpleNamespace(stdout='["name=seccomp"]')):
                with self.assertRaisesRegex(ValueError, 'did not confirm'):
                    installer.apply_user()
            self.assertFalse((Path(temp) / '.bashrc').exists())

    def test_helper_uses_clean_target_environment_and_user_manager(self):
        account = SimpleNamespace(pw_name='ctx-a', pw_uid=1003, pw_dir='/home/ctx-a', pw_shell='/bin/bash')
        with patch.object(installer.subprocess, 'run') as run:
            installer.configure_account(account)
        self.assertEqual(run.call_args_list[0].args[0], ['loginctl', 'disable-linger', 'ctx-a'])
        self.assertEqual(run.call_args_list[1].args[0], ['systemctl', 'start', 'user@1003.service'])
        command = run.call_args.args[0]
        self.assertEqual(command[:6], ['runuser', '-u', 'ctx-a', '--', 'env', '-i'])
        self.assertIn('XDG_RUNTIME_DIR=/run/user/1003', command)
        self.assertIn('DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/1003/bus', command)
        self.assertNotIn('DOCKER_HOST=unix:///var/run/docker.sock', command)
        self.assertIn('def apply_user', run.call_args.kwargs['input'])

    def test_helper_enables_linger_only_when_requested(self):
        account = SimpleNamespace(pw_name='ctx-a', pw_uid=1003, pw_dir='/home/ctx-a', pw_shell='/bin/bash')
        with patch.object(installer.subprocess, 'run') as run:
            installer.configure_account(account, linger=True)
        self.assertEqual(run.call_args_list[0].args[0], ['loginctl', 'enable-linger', 'ctx-a'])


    def test_storage_tool_install_is_repeatable_and_executable(self):
        with tempfile.TemporaryDirectory() as temp, \
                patch.object(installer, 'STORAGE_TOOL', Path(temp) / 'in3-docker-storage'):
            installer.install_storage_tool()
            installer.install_storage_tool()
            self.assertIn('def inspect_storage', installer.STORAGE_TOOL.read_text())
            self.assertEqual(installer.STORAGE_TOOL.stat().st_mode & 0o777, 0o755)
            self.assertFalse(installer.STORAGE_TOOL.with_name('in3-docker-storage.new').exists())

    @unittest.skipUnless(installer.shutil.which('setfacl'), 'Requires POSIX ACL tools')
    def test_existing_storage_is_private_without_changing_child_access_modes(self):
        with tempfile.TemporaryDirectory() as temp, patch.dict(installer.os.environ, HOME=temp):
            data = Path(temp) / '.local/share/docker'
            data.mkdir(parents=True, mode=0o755)
            child = data / 'existing-file'
            child.write_text('volume data')
            child.chmod(0o600)
            installer.prepare_storage()
            self.assertEqual(data.stat().st_mode & 0o777, 0o700)
            self.assertEqual(child.stat().st_mode & 0o777, 0o600)
            self.assertEqual(child.read_text(), 'volume data')
    @unittest.skipUnless(installer.shutil.which('setfacl'), 'Requires POSIX ACL tools')
    def test_storage_does_not_propagate_restrictive_home_default_acl(self):
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp)
            installer.subprocess.run(['setfacl', '-m', 'd:u::rwx,d:g::---,d:o::---', temp], check=True)
            before = installer.subprocess.run(['getfacl', '-cp', temp],
                                              check=True, capture_output=True, text=True).stdout
            with patch.dict(installer.os.environ, HOME=temp):
                installer.prepare_storage()
            data = home / '.local/share/docker'
            child = data / 'new-rootfs'
            child.mkdir(mode=0o755)
            self.assertEqual(child.stat().st_mode & 0o777, 0o755)
            self.assertEqual(data.stat().st_mode & 0o777, 0o700)
            after = installer.subprocess.run(['getfacl', '-cp', temp],
                                             check=True, capture_output=True, text=True).stdout
            self.assertEqual(before, after)

    def test_default_targets_are_registered_contexts_only(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            configs = base / '1000/contexts'
            configs.mkdir(parents=True)
            (configs / 'a.json').write_text(json.dumps({'user': 'ctx-a'}))
            account = SimpleNamespace(pw_name='ctx-a', pw_uid=1003, pw_dir=temp)
            with patch.object(installer, 'CONTEXTS', base), \
                    patch.object(installer.os, 'geteuid', return_value=0), \
                    patch.object(installer.pwd, 'getpwnam', return_value=account) as lookup, \
                    patch.object(installer, 'validate_subids'), \
                    patch.object(installer.shutil, 'which', return_value='/usr/bin/tool'), \
                    patch.object(installer.subprocess, 'run', return_value=SimpleNamespace(returncode=0)), \
                    patch.object(installer, 'configure_account') as configure, \
                    patch.object(installer, 'install_storage_tool') as storage_tool, \
                    patch.object(installer.sys, 'argv', ['install.py']):
                installer.main()
            lookup.assert_called_once_with('ctx-a')
            configure.assert_called_once_with(account, linger=False)
            storage_tool.assert_called_once_with()
