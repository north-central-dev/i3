import importlib.util
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location(
    'opencode_install', Path(__file__).resolve().parents[1] / 'opencode-system/install.py')
installer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(installer)


class InstallTests(unittest.TestCase):
    def setUp(self):
        path_patch = patch.object(installer, 'configure_path')
        self.configure_path = path_patch.start()
        self.addCleanup(path_patch.stop)

    def test_ports_are_distinct_stable_and_skip_busy_ports(self):
        ports = {}
        with patch.object(installer, 'port_available', side_effect=lambda port: port != 49400):
            self.assertEqual(installer.reserve_port(ports, 'ctx-a'), 49401)
            self.assertEqual(installer.reserve_port(ports, 'ctx-b'), 49402)
            self.assertEqual(installer.reserve_port(ports, 'ctx-a'), 49401)

    def test_invalid_registry_is_rejected(self):
        for ports in ([], {'a': True}, {'a': 49374}, {'a': 49400, 'b': 49400}):
            with self.assertRaises(ValueError):
                installer.reserve_port(ports, 'ctx-a')

    def test_reinstall_does_not_stop_correctly_configured_service(self):
        with tempfile.TemporaryDirectory() as temp:
            binary = Path(temp) / 'opencode'
            binary.write_bytes(b'original binary')
            with patch.object(installer.shutil, 'which', return_value=str(binary)), \
                    patch.object(installer.subprocess, 'run', return_value=SimpleNamespace(stdout='49401\n')) as run:
                installer.apply_port(49401)
                run.assert_called_once_with([str(binary), 'service', 'get', 'port'],
                                            check=True, capture_output=True, text=True)

    def test_port_is_set_through_cli(self):
        with tempfile.TemporaryDirectory() as temp:
            binary = Path(temp) / 'opencode'
            binary.write_bytes(b'original binary')
            with patch.object(installer.shutil, 'which', return_value=str(binary)), \
                    patch.object(installer.subprocess, 'run', return_value=SimpleNamespace(stdout='49374\n')) as run:
                installer.apply_port(49401)
                self.assertEqual(run.call_args.args[0], [str(binary), 'service', 'set', 'port', '49401'])

    def test_shared_wrapper_is_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            binary = Path(temp) / 'opencode'
            binary.write_text('source /etc/opencode-system/client.env\n')
            with patch.object(installer.shutil, 'which', return_value=str(binary)), \
                    patch.object(installer.subprocess, 'run') as run:
                with self.assertRaisesRegex(ValueError, 'Remove the shared backend'):
                    installer.apply_port(49401)
                run.assert_not_called()

    def test_missing_binary_is_installed_before_setting_port(self):
        with tempfile.TemporaryDirectory() as temp:
            binary = Path(temp) / 'opencode'
            binary.write_bytes(b'original binary')
            with patch.object(installer.shutil, 'which', return_value=None), \
                    patch.object(installer, 'install_client', return_value=str(binary)) as install, \
                    patch.object(installer.subprocess, 'run', return_value=SimpleNamespace(stdout='49374\n')) as run:
                installer.apply_port(49401)
                install.assert_called_once_with()
                self.configure_path.assert_called_once_with(binary.parent)
                self.assertEqual(run.call_args.args[0], [str(binary), 'service', 'set', 'port', '49401'])

    def test_installer_download_and_execution_run_without_root(self):
        with patch.object(installer.os, 'geteuid', return_value=1003), \
                patch.object(installer.shutil, 'which', return_value='/home/ctx-a/.opencode/bin/opencode'), \
                patch.object(installer.subprocess, 'run', return_value=SimpleNamespace(stdout='installer script')) as run:
            self.assertEqual(installer.install_client(), '/home/ctx-a/.opencode/bin/opencode')
            self.assertEqual(run.call_args_list[0].args[0], ['curl', '-fsSL', installer.INSTALL_URL])
            self.assertEqual(run.call_args.args[0], ['/bin/bash', '-s', '--', '--no-modify-path'])
            self.assertEqual(run.call_args.kwargs['input'], 'installer script')

    def test_installer_refuses_root(self):
        with patch.object(installer.os, 'geteuid', return_value=0), \
                patch.object(installer.subprocess, 'run') as run:
            with self.assertRaisesRegex(ValueError, 'without sudo'):
                installer.install_client()
            run.assert_not_called()

    def test_download_failure_does_not_execute_script(self):
        with patch.object(installer.os, 'geteuid', return_value=1003), \
                patch.object(installer.subprocess, 'run',
                             side_effect=installer.subprocess.CalledProcessError(1, 'curl')) as run:
            with self.assertRaises(installer.subprocess.CalledProcessError):
                installer.install_client()
            self.assertEqual(run.call_count, 1)

    def test_existing_binary_is_not_reinstalled(self):
        with tempfile.TemporaryDirectory() as temp:
            binary = Path(temp) / 'opencode'
            binary.write_bytes(b'original binary')
            with patch.object(installer.shutil, 'which', return_value=str(binary)), \
                    patch.object(installer, 'install_client') as install, \
                    patch.object(installer.subprocess, 'run', return_value=SimpleNamespace(stdout='49401\n')):
                installer.apply_port(49401)
                install.assert_not_called()

    def test_successful_install_must_produce_executable(self):
        with patch.object(installer.shutil, 'which', return_value=None), \
                patch.object(installer.os, 'geteuid', return_value=1003), \
                patch.object(installer.subprocess, 'run', return_value=SimpleNamespace(stdout='script')):
            with self.assertRaisesRegex(ValueError, 'could not find'):
                installer.install_client()

    def test_helper_runs_as_target_without_needing_access_to_host_home(self):
        account = SimpleNamespace(pw_name='ctx-a', pw_dir='/home/ctx-a', pw_shell='/bin/bash')
        with patch.object(installer.subprocess, 'run') as run:
            installer.configure_account(account, 49401)
            command = run.call_args.args[0]
            self.assertEqual(command[:4], ['runuser', '-u', 'ctx-a', '--'])
            self.assertIn('HOME=/home/ctx-a', command)
            self.assertIn('XDG_CONFIG_HOME=/home/ctx-a/.config', command)
            self.assertIn('SHELL=/bin/bash', command)
            self.assertEqual(command[-5:], ['/usr/bin/python3', '-I', '-', '--apply-port', '49401'])
            self.assertIn('def apply_port', run.call_args.kwargs['input'])

    def test_main_configures_registered_contexts_and_keeps_host_untouched(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            configs = base / 'contexts/1000/contexts'
            configs.mkdir(parents=True)
            (configs / 'a.json').write_text(json.dumps({'user': 'ctx-a'}))
            account = SimpleNamespace(pw_name='ctx-a', pw_dir=temp, pw_uid=1001)
            with patch.object(installer, 'STATE', base / 'state'), \
                    patch.object(installer, 'CONTEXTS', base / 'contexts'), \
                    patch.object(installer.os, 'geteuid', return_value=0), \
                    patch.object(installer.pwd, 'getpwnam', return_value=account) as lookup, \
                    patch.object(installer, 'port_available', return_value=True), \
                    patch.object(installer, 'configure_account') as configure, \
                    patch.object(installer.sys, 'argv', ['install.py']):
                installer.main()
                lookup.assert_called_once_with('ctx-a')
                configure.assert_called_once_with(account, 49400)
                registry = base / 'state/ports.json'
                self.assertEqual(json.loads(registry.read_text()), {'ctx-a': 49400})
                self.assertEqual(registry.stat().st_mode & 0o777, 0o600)


class PathTests(unittest.TestCase):
    def test_path_is_added_once_and_preserves_existing_shell_config(self):
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp)
            config = home / '.bashrc'
            config.write_text('# user settings\n')
            with patch.dict(installer.os.environ, HOME=temp, SHELL='/bin/bash'):
                installer.configure_path(home / '.opencode/bin')
                first = config.read_text()
                installer.configure_path(home / '.opencode/bin')
            self.assertEqual(config.read_text(), first)
            self.assertTrue(first.startswith('# user settings\n'))
            self.assertIn(f'export PATH={home}/.opencode/bin:"$PATH"', first)

    def test_missing_shell_config_is_created(self):
        for shell, filename in (('/bin/bash', '.bashrc'), ('/bin/zsh', '.zshrc'),
                                ('/usr/bin/fish', '.config/fish/config.fish')):
            with self.subTest(shell=shell), tempfile.TemporaryDirectory() as temp:
                with patch.dict(installer.os.environ, HOME=temp, SHELL=shell):
                    installer.configure_path(Path(temp) / '.opencode/bin')
                self.assertTrue((Path(temp) / filename).is_file())
