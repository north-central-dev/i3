import copy
import importlib.util
import io
import json
import os
import pwd
import shutil
from pathlib import Path
import subprocess
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

spec = importlib.util.spec_from_file_location('in3ception', Path(__file__).resolve().parents[1] / 'in3ception.py')
in3 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(in3)

CONTEXT = dict(id='a', user='ctx-a', name='CLIENT-A', display=101, workspace=90,
               geometry='1920x1080', color='#285577', key='1', browser='none', autostart=False)
BASE = '''set $mod Mod1
workspace_layout tabbed
set $ws1 "1: DEV"
bindsym $mod+Return exec kitty
bindsym $mod+1 workspace number $ws1
bindsym $mod+minus scratchpad show
bindsym $mod+m exec i3-input -F 'mark %s' -l 1 -P 'Mark: '
set $power_profile ~/.config/i3/power-profile.sh
bindsym $mod+Control+1 exec bash $power_profile power-saver
bindsym XF86AudioMute exec pactl set-sink-mute 0 toggle
bindsym $mod+Control+q mode "$mode_shutdown"
set $mode_shutdown shutdown
mode "$mode_shutdown" {
    bindsym s exec systemctl suspend
    bindsym Escape mode "default"
}
mode "resize" {
    bindsym h resize shrink width 10 px
    bindsym Escape mode "default"
}
bindsym $mod+r mode "resize"
bindsym Ctrl+Print exec flameshot full --clipboard
bindsym Ctrl+Shift+Print exec flameshot gui --clipboard
bindsym Ctrl+$mod+Print exec bash ~/.config/i3/flameshot-window.sh
exec_always --no-startup-id bash ~/.config/i3/desktop-settings.sh
exec --no-startup-id nm-applet
exec --no-startup-id xautolock -time 10 -locker 'bash -c " \\
  i3lock \\
"'
include /etc/in3ception/1000/host.conf
bar {
    status_command i3status --config ~/.config/i3status/config
}
'''
TEMPLATE = dict(config=BASE, source='/home/host/.config/i3/config', home='/home/host', assets={})


class ContextTests(unittest.TestCase):
    def test_bundled_host_config_preserves_personal_defaults_without_fixed_uid(self):
        bundled = Path(in3.__file__).parent / 'desktop/host/.config/i3/config'
        text = bundled.read_text()
        self.assertIn('set $mod Mod1', text)
        self.assertIn('workspace_layout tabbed', text)
        self.assertIn('font pango:monospace 13', text)
        self.assertIn('set $ws1 "1: DEV"', text)
        self.assertIn('set $ws10 "10: MUSIC"', text)
        self.assertIn('bindsym $mod+d exec --no-startup-id rofi -show drun -show-icons', text)
        self.assertNotIn('include /etc/in3ception/', text)

    def test_fresh_host_defaults_preserve_existing_auxiliary_files(self):
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp)
            resources = home / '.Xresources'
            resources.write_text('my existing DPI\n')
            payload = dict(config=BASE, assets={'.Xresources': 'new DPI\n',
                                               '.config/i3/desktop-settings.sh': '#!/bin/sh\n'})
            with patch.object(in3.pwd, 'getpwuid', return_value=SimpleNamespace(pw_dir=temp)), \
                    patch.object(in3.os, 'geteuid', return_value=1000), \
                    patch.object(in3.sys, 'stdin', io.StringIO(json.dumps(payload))), \
                    patch.object(in3, 'validate_i3_config') as validate:
                in3.install_host_defaults(SimpleNamespace())
            self.assertEqual((home / '.config/i3/config').read_text(), BASE)
            self.assertEqual(resources.read_text(), 'my existing DPI\n')
            self.assertEqual((home / '.config/i3/desktop-settings.sh').stat().st_mode & 0o777, 0o700)
            validate.assert_called_once()
            self.assertFalse(list((home / '.config/i3').glob('*.candidate')))

    def test_reinstall_never_overwrites_existing_modern_or_legacy_dotfile(self):
        for relative in ('.config/i3/config', '.i3/config'):
            with self.subTest(relative=relative), tempfile.TemporaryDirectory() as temp:
                config = Path(temp) / relative
                config.parent.mkdir(parents=True)
                config.write_text('my custom dotfile\n')
                payload = dict(config=BASE, assets={'.Xresources': 'new DPI\n'})
                host = SimpleNamespace(pw_dir=temp, pw_name='host')
                with patch.object(in3.pwd, 'getpwuid', return_value=host), \
                        patch.object(in3.os, 'geteuid', return_value=1000), \
                        patch.object(in3.sys, 'stdin', io.StringIO(json.dumps(payload))), \
                        patch.object(in3, 'run') as run:
                    in3.install_host_defaults(SimpleNamespace())
                    in3.ensure_host_defaults(host, Path(in3.__file__))
                self.assertEqual(config.read_text(), 'my custom dotfile\n')
                self.assertFalse((Path(temp) / '.Xresources').exists())
                run.assert_not_called()

    def test_bundled_host_defaults_parse_with_generated_navigation(self):
        if not shutil.which('i3'):
            self.skipTest('Requires i3')
        with tempfile.TemporaryDirectory() as temp, patch.object(in3, 'ETC', Path(temp)):
            host_include = Path(temp) / '1000/host.conf'
            host_include.parent.mkdir()
            bundled = Path(in3.__file__).parent / 'desktop/host/.config/i3/config'
            (host_include.parent / 'template.json').write_text(json.dumps(dict(config=bundled.read_text())))
            host_include.write_text(in3.host_config(1000))
            text = in3.prepare_host_config(bundled.read_text(), 1000).replace(
                '/etc/in3ception/1000/host.conf', str(host_include))
            config = Path(temp) / 'host.conf'
            config.write_text(text)
            in3.validate_i3_config(config)

    def test_startup_probe_retries_a_slow_x_handshake(self):
        results = [subprocess.TimeoutExpired(['xdpyinfo'], 2),
                   subprocess.CompletedProcess(['xdpyinfo'], 0)]
        with patch.object(in3.subprocess, 'run', side_effect=results) as run, \
                patch.object(in3.time, 'sleep'):
            self.assertTrue(in3.wait_for_probe(['xdpyinfo'], {}, lambda: True, 'server died'))
            self.assertEqual(run.call_count, 2)

    def test_startup_probe_has_an_overall_deadline(self):
        with patch.object(in3.time, 'monotonic', side_effect=[0, 0, 31]), \
                patch.object(in3.time, 'sleep'), \
                patch.object(in3.subprocess, 'run', side_effect=subprocess.TimeoutExpired(['xdpyinfo'], 2)):
            self.assertFalse(in3.wait_for_probe(['xdpyinfo'], {}, lambda: True, 'server died'))

    def test_startup_probe_does_not_wait_for_a_dead_server(self):
        with patch.object(in3.subprocess, 'run') as run:
            with self.assertRaisesRegex(ValueError, 'server died'):
                in3.wait_for_probe(['xdpyinfo'], {}, lambda: False, 'server died')
            run.assert_not_called()

    def test_wm_probe_waits_for_a_property_without_opening_other_uid_ipc(self):
        command = ['xprop', '-root', '_NET_SUPPORTING_WM_CHECK']
        results = [subprocess.CompletedProcess(command, 0, stdout='_NET_SUPPORTING_WM_CHECK: not found.'),
                   subprocess.CompletedProcess(command, 0,
                       stdout='_NET_SUPPORTING_WM_CHECK(WINDOW): window id # 0x200064')]
        with patch.object(in3.subprocess, 'run', side_effect=results) as run, \
                patch.object(in3.time, 'sleep'):
            self.assertTrue(in3.wait_for_probe(command, {}, lambda: True, 'server died',
                                               ready_output=in3.wm_present))
            self.assertEqual(run.call_count, 2)
        self.assertFalse(in3.wm_present('_NET_SUPPORTING_WM_CHECK(WINDOW): window id # 0x0'))

    @unittest.skipUnless(shutil.which('git'), 'git is not installed')
    def test_git_identity_uses_target_home_without_inheriting_host_config(self):
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp) / 'context'
            home.mkdir()
            host_config = Path(temp) / 'host.gitconfig'
            host_config.write_text('[user]\n\tname = Host Identity\n')
            target = SimpleNamespace(pw_name='ctx-test', pw_dir=str(home))
            # Replace only the UID switch, keeping the real env and Git subprocesses.
            def as_current_user(command, **kwargs):
                return subprocess.run(command[4:], check=True, **kwargs)
            with patch.dict(os.environ, {'GIT_CONFIG_GLOBAL': str(host_config),
                                         'XDG_CONFIG_HOME': '/root/.config', 'HOME': '/root'}), \
                    patch.object(in3, 'run', side_effect=as_current_user):
                in3.configure_git(target, 'git_name', 'Client Identity')
            self.assertIn('Client Identity', (home / '.gitconfig').read_text())
            self.assertEqual(host_config.read_text(), '[user]\n\tname = Host Identity\n')

    def test_menu_creation_error_can_be_recovered_after_dialog_is_closed(self):
        with tempfile.TemporaryDirectory() as temp, \
                patch.object(in3, 'error_log_path', return_value=Path(temp) / 'private/last-error.log'), \
                patch.object(in3, 'contexts', return_value=[]), \
                patch.object(in3, 'dialog', return_value=0), \
                patch.object(in3, 'graph_form', return_value={'action': 'save'}), \
                patch.object(in3, 'admin_request', side_effect=ValueError('Git configuration failed')), \
                patch.object(in3, 'message') as message:
            in3.menu(None)
            path = Path(temp) / 'private/last-error.log'
            self.assertIn('Git configuration failed', path.read_text())
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            self.assertIn('Last error', message.call_args.args[0])
            with patch.object(in3, 'dialog', return_value=4):
                in3.menu(None)
            self.assertIn('Git configuration failed', message.call_args.args[0])

    @unittest.skipUnless(shutil.which('i3'), 'i3 is not installed')
    def test_i3_validation_ignores_inherited_root_runtime_and_socket(self):
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, {
                'XDG_RUNTIME_DIR': '/run/user/0', 'I3SOCK': '/invalid/root.sock',
                'HOME': '/root', 'TMPDIR': '/run/user/0'}):
            config = Path(temp) / 'config'
            config.write_text(BASE.replace('include /etc/in3ception/1000/host.conf', ''))
            in3.validate_i3_config(config)

    def test_host_config_is_preserved_and_candidate_removed_when_validation_fails(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(in3.sys, 'stdin') as stdin, \
                patch.object(in3, 'validate_i3_config', side_effect=ValueError('bad config')):
            config = Path(temp) / 'config'
            config.write_text('original config')
            backup = Path(temp) / 'backup'
            stdin.read.return_value = 'invalid config'
            with self.assertRaises(ValueError):
                in3.apply_host_config(SimpleNamespace(config=str(config), backup=str(backup)))
            self.assertEqual(config.read_text(), 'original config')
            self.assertFalse(backup.exists())
            self.assertFalse(config.with_name('config.in3-candidate').exists())

    @unittest.skipUnless(shutil.which('i3'), 'i3 is not installed')
    def test_generated_i3_configs_parse_with_real_i3(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(in3, 'ETC', Path(temp)):
            directory = Path(temp) / '1000/contexts'
            directory.mkdir(parents=True)
            (directory / 'a.json').write_text(json.dumps(CONTEXT))
            for name, text in [('inner', in3.adapted_inner_config(CONTEXT, TEMPLATE)),
                               ('host', in3.host_config(1000))]:
                config = Path(temp) / f'{name}.conf'
                config.write_text(text)
                result = subprocess.run(['i3', '-C', '-c', str(config)], capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_adaptation_preserves_desktop_without_duplicate_host_actions(self):
        config = in3.adapted_inner_config(CONTEXT, TEMPLATE)
        for expected in ['set $mod Mod1', 'exec kitty', 'workspace_layout tabbed',
                         '"1: DEV"', 'scratchpad show', 'mark %s', 'mode "resize"',
                          'desktop-settings.sh', 'i3status --config', 'Ctrl+Print',
                          'Ctrl+Shift+Print', 'Ctrl+$mod+Print']:
            self.assertIn(expected, config)
        for removed in ['power_profile', 'XF86AudioMute', 'mode_shutdown',
                        'systemctl suspend', 'nm-applet', 'xautolock', 'i3lock',
                         'include /etc/in3ception']:
            self.assertNotIn(removed, config)

    @unittest.skipUnless(shutil.which('i3'), 'i3 is not installed')
    def test_actual_host_configuration_can_be_adapted_and_combined(self):
        config = in3.current_i3(pwd.getpwuid(os.getuid()).pw_dir)
        if not config.exists():
            self.skipTest('No current i3 config')
        template = dict(config=config.read_text(), source=str(config), home=pwd.getpwuid(os.getuid()).pw_dir)
        with tempfile.TemporaryDirectory() as temp, patch.object(in3, 'ETC', Path(temp)):
            directory = Path(temp) / '1000/contexts'
            directory.mkdir(parents=True)
            (directory / 'a.json').write_text(json.dumps(CONTEXT))
            host_include = Path(temp) / 'host.conf'
            (Path(temp) / '1000/template.json').write_text(json.dumps(template))
            host_include.write_text(in3.host_config(1000))
            host = '\n'.join(line for line in config.read_text().splitlines()
                             if not (line.strip().startswith('include ') and 'in3ception' in line))
            host = in3.prepare_host_config(host, 1000).replace(
                'include /etc/in3ception/1000/host.conf', 'include ' + str(host_include))
            for name, content in [('inner', in3.adapted_inner_config(CONTEXT, template)), ('host', host)]:
                candidate = Path(temp) / f'{name}.conf'
                candidate.write_text(content)
                result = subprocess.run(['i3', '-C', '-c', str(candidate)], capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_menu_allows_creation_without_any_existing_context(self):
        with patch.object(in3, 'contexts', return_value=[]), \
                patch.object(in3, 'dialog', return_value=0), \
                patch.object(in3, 'graph_form', return_value={'action': 'save'}) as form, \
                patch.object(in3, 'admin_request') as admin, \
                patch.object(in3, 'run', return_value=SimpleNamespace(stdout='["default"]')), \
                patch.object(in3, 'i3_message') as i3, patch.object(in3, 'message'):
            in3.menu(None)
            form.assert_called_once_with()
            admin.assert_called_once_with({'action': 'save'})
            i3.assert_not_called()

    def test_cancelling_menu_never_requests_administrative_privileges(self):
        with patch.object(in3, 'contexts', return_value=[]), \
                patch.object(in3, 'dialog', side_effect=in3.Cancelled), \
                patch.object(in3, 'admin_request') as admin:
            in3.menu(None)
            admin.assert_not_called()

    def test_graph_form_keeps_current_values_when_saving(self):
        with patch.object(in3, 'contexts', return_value=[CONTEXT]), \
                patch.object(in3, 'dialog', return_value=0):
            payload = in3.graph_form(CONTEXT)
            self.assertTrue(payload['update'])
            self.assertFalse(payload['reset_i3'])
            self.assertEqual(payload['context']['user'], CONTEXT['user'])
            self.assertEqual(payload['context']['geometry'], CONTEXT['geometry'])
            self.assertFalse(payload['context']['linger'])

    def test_linger_form_can_enable_and_preserve_setting(self):
        def choose(label, choices=None, **kwargs):
            if label.startswith('Configure'):
                if not getattr(choose, 'edited', False):
                    choose.edited = True
                    return next(i for i, row in enumerate(choices) if row.startswith('Linger'))
                return 0
            self.assertEqual(kwargs['selected'], 0)
            self.assertIn('systemd', kwargs['help_text'])
            return 1

        with patch.object(in3, 'contexts', return_value=[CONTEXT]), \
                patch.object(in3, 'dialog', side_effect=choose):
            payload = in3.graph_form(CONTEXT)
        self.assertTrue(payload['context']['linger'])
        with patch.object(in3, 'contexts', return_value=[CONTEXT]), \
                patch.object(in3, 'dialog', return_value=0):
            self.assertTrue(in3.graph_form(payload['context'])['context']['linger'])

    def test_linger_must_be_boolean(self):
        for value in ('false', 0, None):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, 'linger'):
                in3.validate(dict(CONTEXT, linger=value))

    def test_gui_password_is_sent_over_stdin_not_command_arguments(self):
        result = subprocess.CompletedProcess([], 0, stdout='', stderr='')
        payload = dict(action='password', id='a', password='secret-password')
        with patch.object(in3.subprocess, 'run', return_value=result) as run:
            in3.admin_request(payload)
            self.assertNotIn('secret-password', ' '.join(run.call_args.args[0]))
            self.assertEqual(json.loads(run.call_args.kwargs['input']), payload)

    def test_admin_password_rejects_chpasswd_record_injection(self):
        host = pwd.getpwuid(os.getuid())
        payload = dict(action='password', id='a', password='newpass\nroot:hacked')
        with patch.object(in3.os, 'geteuid', return_value=0), \
                patch.dict(os.environ, {'PKEXEC_UID': str(host.pw_uid)}), \
                patch.object(in3, 'root_host', return_value=host), \
                patch.object(in3, 'context_for', return_value=CONTEXT), \
                patch.object(in3.sys, 'stdin') as stdin, patch.object(in3, 'run') as run:
            stdin.read.return_value = json.dumps(payload)
            with self.assertRaises(ValueError):
                in3.graphical_admin(None)
            run.assert_not_called()

    def test_asset_allowlist_excludes_credentials_and_path_traversal(self):
        for path in ['.aws/credentials', '.ssh/id_ed25519', '../config',
                     '.config/rofi/../../.aws/credentials.rasi']:
            self.assertFalse(in3.asset_allowed(path), path)
        for path in ['.config/i3/desktop-settings.sh', '.config/kitty/kitty.conf',
                     '.config/i3status/config', '.config/rofi/themes/dark.rasi', '.Xresources']:
            self.assertTrue(in3.asset_allowed(path), path)

    def test_ubuntu_uses_apt_and_only_adds_polkit_agent_when_requested(self):
        with patch.object(in3, 'UBUNTU', True), patch.object(in3, 'run') as run:
            in3.install_packages(in3.UBUNTU_PACKAGES)
            self.assertEqual(run.call_args_list[0].args[0], ['apt-get', 'update'])
            command = run.call_args.args[0]
            self.assertEqual(command[:3], ['apt-get', 'install', '-y'])
            self.assertIn('xserver-xephyr', command)
            self.assertNotIn('weston-devel', command)
            self.assertNotIn(in3.UBUNTU_AGENT, in3.prepare_host_config(BASE, 1000))
            first = in3.prepare_host_config(BASE, 1000, extras=['polkit'])
            self.assertEqual(first.count(in3.UBUNTU_AGENT), 1)
            self.assertEqual(in3.prepare_host_config(first, 1000), first)

    def test_bundled_desktop_has_no_fixed_location_or_vpn(self):
        config = Path(in3.__file__).parent / 'desktop/host/.config/i3/config'
        self.assertNotRegex(config.read_text(), r'-l\s+[-+]?\d+(?:\.\d+)?:[-+]?\d')
        self.assertNotIn('.ovpn', config.read_text())

    def test_optional_kitty_defaults_are_low_gpu(self):
        bundled = Path(in3.__file__).parent / 'desktop/kitty.conf'
        text = bundled.read_text()
        for option in ('repaint_delay 50', 'input_delay 5', 'sync_to_monitor yes',
                       'cursor_blink_interval 0', 'cursor_trail 0',
                       'background_opacity 1.0', 'wayland_enable_ime no'):
            self.assertIn(option, text, option)

    def test_session_uses_clean_environment_and_target_runtime(self):
        with tempfile.TemporaryDirectory() as temp, \
                patch.object(in3, 'start_user_manager', return_value=Path('/run/user/1003')) as manager, \
                patch.object(in3, 'start_audio', return_value=['PULSE_SERVER=unix:/bridge/native',
                                                            'PULSE_CLIENTCONFIG=/private/client.conf',
                                                            'SDL_AUDIODRIVER=pulseaudio',
                                                            'SDL_AUDIO_DRIVER=pulseaudio']), \
                patch.object(in3, 'service_active', return_value=False), \
                patch.object(in3, 'run') as run, patch.object(in3.os, 'chown'), \
                patch.object(in3.sys, 'stdin') as stdin:
            stdin.readline.return_value = 'a' * 32 + '\n'
            target = pwd.getpwuid(os.getuid())
            directory = Path(temp) / 'a'
            in3.session_locked(type('Args', (), {'action': 'start'})(), 1000,
                               CONTEXT, target, directory)
            command = run.call_args_list[-1].args[0]
            self.assertIn('-i', command)
            self.assertIn('KillMode=control-group', command)
            self.assertIn('SupplementaryGroups=video', command)
            self.assertIn('PULSE_SERVER=unix:/bridge/native', command)
            self.assertIn('PULSE_CLIENTCONFIG=/private/client.conf', command)
            self.assertIn('SDL_AUDIODRIVER=pulseaudio', command)
            self.assertIn('SDL_AUDIO_DRIVER=pulseaudio', command)
            self.assertIn('XDG_RUNTIME_DIR=/run/user/1003', command)
            self.assertIn('DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/1003/bus', command)
            self.assertNotIn(f'XDG_RUNTIME_DIR={directory}', command)
            self.assertNotIn('dbus-run-session', command)
            manager.assert_called_once_with(target)
            self.assertIn('ssh-agent', command)
            self.assertEqual((directory / 'Xauthority').stat().st_mode & 0o777, 0o600)
            self.assertEqual(directory.stat().st_mode & 0o777, 0o700)

            activation = run.call_args_list[-2].args[0]
            self.assertIn('dbus-update-activation-environment', activation)
            self.assertIn('--systemd', activation)
            self.assertIn('DISPLAY=:101', activation)
            self.assertIn('DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/1003/bus', activation)
            self.assertNotIn('--all', activation)
            for key in ('PULSE_SERVER', 'PULSE_CLIENTCONFIG', 'SDL_AUDIODRIVER', 'SDL_AUDIO_DRIVER'):
                self.assertIn(key, activation)

    def test_user_manager_runtime_must_belong_to_context_user(self):
        target = SimpleNamespace(pw_name='ctx-a', pw_uid=1003)
        with patch.object(in3, 'run') as run, \
                patch.object(in3.Path, 'is_dir', return_value=True), \
                patch.object(in3.Path, 'stat', return_value=SimpleNamespace(st_uid=1000)), \
                patch.object(in3.Path, 'is_socket', return_value=True):
            with self.assertRaisesRegex(ValueError, 'runtime/bus'):
                in3.start_user_manager(target)
        run.assert_called_once_with(['systemctl', 'start', 'user@1003.service'])

    def test_user_manager_requires_bus_and_uses_context_uid(self):
        target = SimpleNamespace(pw_name='ctx-a', pw_uid=1003)
        for available in (False, True):
            with self.subTest(available=available), patch.object(in3, 'run'), \
                    patch.object(in3.time, 'sleep'), \
                    patch.object(in3.Path, 'is_dir', return_value=True), \
                    patch.object(in3.Path, 'stat', return_value=SimpleNamespace(st_uid=1003)), \
                    patch.object(in3.Path, 'is_socket', return_value=available):
                if available:
                    self.assertEqual(in3.start_user_manager(target), Path('/run/user/1003'))
                else:
                    with self.assertRaisesRegex(ValueError, 'runtime/bus'):
                        in3.start_user_manager(target)

    def test_user_manager_waits_for_bus_socket_activation(self):
        target = SimpleNamespace(pw_name='ctx-a', pw_uid=1003)
        with patch.object(in3, 'run'), patch.object(in3.time, 'sleep') as sleep, \
                patch.object(in3.Path, 'is_dir', return_value=True), \
                patch.object(in3.Path, 'stat', return_value=SimpleNamespace(st_uid=1003)), \
                patch.object(in3.Path, 'is_socket', side_effect=[False, True]):
            self.assertEqual(in3.start_user_manager(target), Path('/run/user/1003'))
            sleep.assert_called_once_with(.05)

    def test_rejects_path_and_i3_injection(self):
        for field, value in [('id', '../a'), ('user', 'root;id'),
                             ('name', 'a";exec id'), ('key', '1;exec id'),
                             ('geometry', '1920x1080;id'), ('display', ':101'),
                             ('display', True), ('workspace', 0),
                             ('color', '#fff'), ('browser', 'sh -c id')]:
            with self.subTest(field=field, value=value):
                ctx = copy.copy(CONTEXT)
                ctx[field] = value
                with self.assertRaises(ValueError):
                    in3.validate(ctx)

    def test_context_lookup_and_window_assignment(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(in3, 'ETC', Path(temp)):
            directory = Path(temp) / '1000/contexts'
            directory.mkdir(parents=True)
            (directory / 'a.json').write_text(json.dumps(CONTEXT))
            self.assertEqual(in3.context_for(1000, 'a'), CONTEXT)
            with self.assertRaises(ValueError):
                in3.context_for(1000, '../a')
            with self.assertRaises(ValueError):
                in3.context_for(1000, 'b')
            config = in3.host_config(1000)
            self.assertIn('class="^Xephyr$" instance="^in3-a$"', config)
            self.assertIn('→ "90: CLIENT-A"', config)
            self.assertNotIn('Mod4+1 exec --no-startup-id in3 start a', config)
            self.assertIn('bindsym Mod4+Escape exec --no-startup-id in3 host', config)
            self.assertIn('bindsym Mod4+Control+1 exec --no-startup-id in3 host', config)
            self.assertIn('bindsym Mod4+Tab exec --no-startup-id in3 switch --held', config)
            self.assertIn('bindsym --release Mod4+Control+space exec --no-startup-id in3 menu', config)

    def test_attach_moves_only_its_window_and_never_toggles_to_previous_workspace(self):
        workspace = dict(num=90, name='90', rect=dict(width=2560, height=1561))
        renamed = dict(workspace, name='90: CLIENT-A')
        with patch.object(in3, 'host_workspaces', side_effect=[[workspace], [renamed]]), \
                patch.object(in3, 'host_tree', return_value={}), \
                patch.object(in3, 'i3_message') as message:
            in3.attach_context(CONTEXT)
            commands = [call.args[0] for call in message.call_args_list]
            self.assertIn('rename workspace "90" to "90: CLIENT-A"', commands)
            self.assertIn('[class="^Xephyr$" instance="^in3-a$"] move --no-auto-back-and-forth container to workspace "90: CLIENT-A"', commands)
            switches = [c for c in commands if c.startswith('workspace ')]
            self.assertEqual(switches, ['workspace --no-auto-back-and-forth "90: CLIENT-A"'] * 2)
            self.assertIn('[class="^Xephyr$" instance="^in3-a$"] fullscreen enable', commands)

    def test_auto_geometry_uses_full_output_for_fullscreen(self):
        ctx = dict(CONTEXT, geometry='auto')
        in3.validate(ctx)
        workspaces = [dict(name='90: CLIENT-A', output='eDP', rect=dict(width=2560, height=1561))]
        outputs = [dict(name='eDP', rect=dict(width=2560, height=1600))]
        with patch.object(in3, 'host_workspaces', return_value=workspaces), \
                patch.object(in3, 'run', return_value=subprocess.CompletedProcess([], 0, stdout=json.dumps(outputs))):
            self.assertEqual(in3.initial_geometry(ctx), '2560x1600')
        with patch.object(in3, 'host_workspaces', return_value=[]):
            with self.assertRaises(ValueError):
                in3.initial_geometry(ctx)
        self.assertEqual(in3.initial_geometry(CONTEXT), '1920x1080')

    def test_preload_does_not_focus_or_switch_workspace(self):
        with patch.object(in3, 'host_tree', return_value={}), \
                patch.object(in3, 'context_workspace') as workspace, \
                patch.object(in3, 'i3_message') as message:
            in3.attach_context(CONTEXT, background=True)
            workspace.assert_not_called()
            commands = [call.args[0] for call in message.call_args_list]
            self.assertFalse(any(command.endswith(' focus') for command in commands))
            self.assertTrue(any('move --no-auto-back-and-forth container' in command for command in commands))
        with tempfile.TemporaryDirectory() as temp, patch.object(in3, 'ETC', Path(temp)), \
                patch.object(in3, 'contexts', return_value=[dict(CONTEXT, autostart=True)]):
            config = in3.host_config(1000)
            self.assertIn('exec --no-startup-id in3 start a --background', config)
            self.assertIn('no_focus [class="^Xephyr$" instance="^in3-.*$"]', config)

    def test_preload_auto_geometry_without_creating_a_workspace(self):
        workspaces = [dict(name='1: DEV', focused=True, output='eDP', rect=dict(width=2560, height=1561))]
        outputs = [dict(name='eDP', rect=dict(width=2560, height=1600))]
        with patch.object(in3, 'host_workspaces', return_value=workspaces), \
                patch.object(in3, 'run', return_value=subprocess.CompletedProcess([], 0, stdout=json.dumps(outputs))):
            self.assertEqual(in3.initial_geometry(dict(CONTEXT, geometry='auto'), background=True), '2560x1600')

    def test_audio_proxy_can_query_real_host_server_without_shared_memory(self):
        upstream = Path(f'/run/user/{os.getuid()}/pulse/native')
        if not upstream.is_socket() or not shutil.which('pactl'):
            self.skipTest('Requires a running host PulseAudio/PipeWire server and pactl')
        with tempfile.TemporaryDirectory(prefix='in3-audio-test-') as temp:
            endpoint = Path(temp) / 'native'
            config = Path(temp) / 'client.conf'
            config.write_text('autospawn = no\nenable-shm = no\nenable-memfd = no\n')
            proxy = subprocess.Popen(['/usr/bin/python3', '-I', str(Path(in3.__file__)),
                                      '_audio', str(upstream), str(endpoint)], stderr=subprocess.PIPE)
            try:
                deadline = time.monotonic() + 5
                while not endpoint.is_socket() and proxy.poll() is None and time.monotonic() < deadline:
                    time.sleep(.02)
                self.assertTrue(endpoint.is_socket())
                env = dict(os.environ, PULSE_SERVER=f'unix:{endpoint}', PULSE_CLIENTCONFIG=str(config))
                for command in [('info',), ('list', 'short', 'sources')]:
                    result = subprocess.run(['pactl', *command], env=env, capture_output=True, text=True, timeout=5)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertTrue(result.stdout.strip())
            finally:
                proxy.terminate()
                proxy.communicate(timeout=5)

    def test_missing_host_audio_does_not_spawn_a_competing_server(self):
        with tempfile.TemporaryDirectory() as temp, \
                patch.object(in3, 'stop_audio'), patch.object(in3.os, 'chown'), \
                patch.object(Path, 'is_socket', return_value=False), \
                patch.object(in3, 'run') as run, patch.object(in3.sys, 'stderr'):
            directory = Path(temp)
            target = pwd.getpwuid(os.getuid())
            env = in3.start_audio(target.pw_uid, CONTEXT, target, directory)
            config = directory / 'pulse-client.conf'
            self.assertIn('autospawn = no', config.read_text())
            self.assertIn(f'PULSE_CLIENTCONFIG={config}', env)
            self.assertIn('SDL_AUDIODRIVER=pulseaudio', env)
            self.assertIn('SDL_AUDIO_DRIVER=pulseaudio', env)
            self.assertEqual(config.stat().st_mode & 0o777, 0o600)
            run.assert_not_called()

    def test_navigation_include_preserves_comments_and_other_tools(self):
        text = BASE.replace('bindsym $mod+1 workspace number $ws1',
                            '# in3 navigation replaces: bindsym $mod+1 workspace number $ws1')
        text += '\nbindsym $mod+Shift+1 move container to workspace number $ws1\n'
        changed = in3.prepare_host_config(text, 1000)
        active = [line for line in changed.splitlines() if not line.lstrip().startswith('#')]
        self.assertIn('set $mod Mod1', active)
        self.assertNotIn('bindsym $mod+1 workspace number $ws1', active)
        self.assertTrue(changed.startswith(text))
        self.assertIn('bindsym $mod+Return exec kitty', active)
        self.assertIn('bindsym $mod+Shift+1 move container to workspace number $ws1', active)
        hardware = list(in3.host_hardware_bindings(BASE))
        self.assertIn('bindsym XF86AudioMute exec pactl set-sink-mute 0 toggle', hardware)
        self.assertFalse(any(line.startswith('bindsym s ') for line in hardware))
        self.assertEqual(in3.prepare_host_config(changed, 1000), changed)
        self.assertEqual(list(in3.host_workspace_bindings(text)), ['bindsym $mod+1 workspace number $ws1'])

    def test_session_mode_separates_context_shortcuts_from_workspace_shortcuts(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(in3, 'ETC', Path(temp)):
            directory = Path(temp) / '1000/contexts'
            directory.mkdir(parents=True)
            (directory / 'a.json').write_text(json.dumps(CONTEXT))
            template = dict(TEMPLATE, config=BASE.replace('bindsym $mod+1 workspace number $ws1',
                               '# in3 navigation replaces: bindsym $mod+1 workspace number $ws1'))
            (Path(temp) / '1000/template.json').write_text(json.dumps(template))
            config = in3.host_config(1000)
            self.assertNotIn('    bindsym $mod+1 workspace number $ws1', config)
            self.assertNotIn('    bindsym Mod4+f fullscreen toggle', config)
            self.assertNotIn('    bindsym $mod+Return', config)
            self.assertNotIn('    bindsym $mod+d', config)
            self.assertNotIn('bindsym Mod4+1 exec', config)
            self.assertNotIn('bindsym Mod4+0 exec', config)
            self.assertIn('bindsym Mod4+Control+1 exec --no-startup-id in3 host', config)
            self.assertIn('bindsym $mod+Control+F1 exec bash $power_profile power-saver', config)
            self.assertNotIn('bindsym $mod+Control+1 exec bash $power_profile', config)

    def test_navigation_never_remaps_existing_power_shortcuts(self):
        changed = in3.prepare_host_config(BASE, 1000)
        self.assertIn('bindsym $mod+Control+1 exec bash $power_profile power-saver', changed)
        self.assertIn('bindsym $mod+1 workspace number $ws1', changed)
        self.assertEqual(in3.prepare_host_config(changed, 1000), changed)

    def test_context_keys_are_assigned_without_overwriting_explicit_no_shortcut(self):
        entries = [CONTEXT, dict(CONTEXT, id='b', user='ctx-b', workspace=91, key=''),
                   dict(CONTEXT, id='c', user='ctx-c', workspace=92, key='', key_configured=True),
                   dict(CONTEXT, id='d', user='ctx-d', workspace=93, key='1')]
        with tempfile.TemporaryDirectory() as temp, patch.object(in3, 'ETC', Path(temp)):
            directory = Path(temp) / '1000/contexts'
            directory.mkdir(parents=True)
            for ctx in entries:
                (directory / f'{ctx["id"]}.json').write_text(json.dumps(ctx))
            in3.migrate_context_keys(SimpleNamespace(pw_uid=1000))
            self.assertEqual({ctx['id']: ctx['key'] for ctx in in3.contexts(1000)},
                              {'a': '2', 'b': '3', 'c': '', 'd': '4'})
            in3.migrate_context_keys(SimpleNamespace(pw_uid=1000))
            self.assertEqual(in3.context_for(1000, 'c')['key'], '')
            self.assertEqual({ctx['id']: ctx['key'] for ctx in in3.contexts(1000)},
                             {'a': '2', 'b': '3', 'c': '', 'd': '4'})
            config = in3.host_config(1000)
            self.assertIn('bindsym Mod4+Control+1 exec --no-startup-id in3 host', config)
            self.assertIn('bindsym Mod4+Control+2 exec --no-startup-id in3 start a', config)

    def test_host_shortcut_restores_last_host_workspace(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(in3, 'runtime', return_value=Path(temp)), \
                patch.object(in3, 'remember_host_workspace'), \
                patch.object(in3, 'host_workspaces', return_value=[dict(name='4: CODE')]), \
                patch.object(in3, 'i3_message') as message:
            (Path(temp) / 'host-workspace.txt').write_text('4: CODE')
            in3.go_host(None)
            message.assert_any_call('workspace --no-auto-back-and-forth "4: CODE"')
            message.assert_any_call('mode "default"')

    def test_escape_cancels_a_choice_dialog_instead_of_forcing_selection(self):
        result = subprocess.CompletedProcess([], 1, stdout='', stderr='')
        with patch.object(in3.subprocess, 'run', return_value=result) as run:
            with self.assertRaises(in3.Cancelled):
                in3.dialog('Settings', ['Create', 'Edit'])
            command = run.call_args.args[0]
            self.assertIn('-no-custom', command)
            self.assertNotIn('-only-match', command)

    def test_escape_dismisses_messages_without_becoming_an_error(self):
        with patch.object(in3.subprocess, 'run', return_value=subprocess.CompletedProcess([], 1, stderr='')):
            in3.message('Help')

    def test_quick_super_tab_release_does_not_leave_a_popup_waiting_for_enter(self):
        with patch.object(in3, 'SuperState') as keyboard, patch.object(in3.subprocess, 'Popen') as process:
            keyboard.return_value.down.return_value = False
            self.assertEqual(in3.switch_popup(['HOST', 'A'], 1, held=True), 1)
            process.assert_not_called()
            keyboard.return_value.close.assert_called_once()

    def test_release_selection_targets_only_the_popup_window(self):
        results = [subprocess.CompletedProcess([], 0, stdout='123\n'), subprocess.CompletedProcess([], 0)]
        with patch.object(in3.subprocess, 'run', side_effect=results) as run:
            self.assertTrue(in3.release_switch_popup(999))
            self.assertEqual(run.call_args.args[0], ['xdotool', 'key', '--window', '123', 'F13'])

    def test_quick_release_on_inactive_session_waits_for_enter(self):
        popup = MagicMock(returncode=0)
        popup.poll.return_value = 0
        popup.communicate.return_value = ('1\n', '')
        with patch.object(in3, 'SuperState') as keyboard, \
                patch.object(in3.subprocess, 'Popen', return_value=popup) as spawn:
            keyboard.return_value.down.return_value = False
            self.assertEqual(in3.switch_popup(['HOST', 'A'], 1, held=True,
                                             auto_accept=[True, False]), 1)
            spawn.assert_called_once()
            command = spawn.call_args.args[0]
            self.assertEqual(command[command.index('-kb-custom-1') + 1], '')
            keyboard.return_value.close.assert_called_once()

    def test_release_on_inactive_session_preserves_selection_until_enter_or_escape(self):
        for confirmation in (0, 1):
            with self.subTest(confirmation=confirmation):
                held_popup = MagicMock(returncode=10, pid=999)
                held_popup.poll.side_effect = [None, 10, 10]
                held_popup.communicate.return_value = ('2\n', '')
                waiting_popup = MagicMock(returncode=confirmation)
                waiting_popup.poll.return_value = confirmation
                waiting_popup.communicate.return_value = ('2\n', '')
                with patch.object(in3, 'SuperState') as keyboard, \
                        patch.object(in3.subprocess, 'Popen', side_effect=[held_popup, waiting_popup]) as spawn, \
                        patch.object(in3, 'release_switch_popup', return_value=True) as release, \
                        patch.object(in3.time, 'sleep'):
                    keyboard.return_value.down.side_effect = [True, False]
                    if confirmation == 0:
                        self.assertEqual(in3.switch_popup(['HOST', 'A', 'B'], 1, held=True,
                                                         auto_accept=[True, True, False]), 2)
                    else:
                        with self.assertRaises(in3.Cancelled):
                            in3.switch_popup(['HOST', 'A', 'B'], 1, held=True,
                                             auto_accept=[True, True, False])
                    release.assert_called_once_with(999)
                    self.assertEqual(spawn.call_count, 2)
                    command = spawn.call_args.args[0]
                    self.assertEqual(command[command.index('-selected-row') + 1], '2')
                    self.assertEqual(command[command.index('-kb-custom-1') + 1], '')
                    keyboard.return_value.close.assert_called_once()

    def test_release_on_open_session_and_explicit_enter_do_not_require_another_confirmation(self):
        for exit_code, active in ((10, True), (0, False)):
            with self.subTest(exit_code=exit_code, active=active):
                popup = MagicMock(returncode=exit_code, pid=999)
                popup.poll.side_effect = [None, exit_code, exit_code]
                popup.communicate.return_value = ('1\n', '')
                with patch.object(in3, 'SuperState') as keyboard, \
                        patch.object(in3.subprocess, 'Popen', return_value=popup) as spawn, \
                        patch.object(in3, 'release_switch_popup', return_value=True), \
                        patch.object(in3.time, 'sleep'):
                    keyboard.return_value.down.side_effect = [True, False]
                    self.assertEqual(in3.switch_popup(['HOST', 'A'], 1, held=True,
                                                     auto_accept=[True, active]), 1)
                    spawn.assert_called_once()

    def test_observer_refresh_never_matches_terminals_or_other_in3_commands(self):
        self.assertTrue(in3.watch_process_argv(['/usr/bin/python3', '-I', in3.COMMAND, 'watch']))
        self.assertFalse(in3.watch_process_argv(['kitty', '-e', in3.COMMAND, 'watch']))
        self.assertFalse(in3.watch_process_argv(['/usr/bin/python3', '-I', in3.COMMAND, 'start', 'a']))
        self.assertFalse(in3.watch_process_argv(['/usr/bin/python3', '-I', '/other/script.py', 'watch']))

    def test_switcher_shows_all_session_states_and_commits_selected_context(self):
        entries = [CONTEXT, dict(CONTEXT, id='b', name='CLIENT-B', workspace=91, key='2'),
                   dict(CONTEXT, id='c', name='CLIENT-C', workspace=92, key='3')]
        tree = dict(nodes=[dict(focused=True, window_properties={'class': 'Xephyr', 'instance': 'in3-a'})])
        with tempfile.TemporaryDirectory() as temp, patch.object(in3, 'runtime', return_value=Path(temp)), \
                patch.object(in3, 'contexts', return_value=entries), \
                patch.object(in3, 'remember_host_workspace'), \
                patch.object(in3, 'xephyr_alive', side_effect=lambda path: path.name == 'a'), \
                patch.object(in3, 'service_active', side_effect=lambda uid, name: name != 'c'), \
                patch.object(in3, 'host_tree', return_value=tree), \
                patch.object(in3, 'switch_popup', return_value=2) as popup, patch.object(in3, 'start') as start:
            in3.switch_sessions(SimpleNamespace(held=True, reverse=False))
            popup.assert_called_once_with(['CLIENT-A · open', 'HOST · open',
                                           'CLIENT-B · partial (restart)', 'CLIENT-C · closed (start)'],
                                          1, held=True, auto_accept=[True, True, False, False])
            self.assertEqual(start.call_args.args[0].context, 'b')
            popup.return_value = 3
            start.reset_mock()
            in3.switch_sessions(SimpleNamespace(held=True, reverse=False))
            self.assertEqual(start.call_args.args[0].context, 'c')
            popup.side_effect = in3.Cancelled()
            start.reset_mock()
            in3.switch_sessions(SimpleNamespace(held=True, reverse=False))
            start.assert_not_called()

    def test_switcher_can_start_a_context_when_all_sessions_are_closed(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(in3, 'runtime', return_value=Path(temp)), \
                patch.object(in3, 'contexts', return_value=[CONTEXT]), \
                patch.object(in3, 'remember_host_workspace'), \
                patch.object(in3, 'xephyr_alive', return_value=False), \
                patch.object(in3, 'service_active', return_value=False), \
                patch.object(in3, 'host_tree', return_value={}), \
                patch.object(in3, 'switch_popup', return_value=1) as popup, patch.object(in3, 'start') as start:
            in3.switch_sessions(SimpleNamespace(held=True, reverse=True))
            popup.assert_called_once_with(['HOST · open', 'CLIENT-A · closed (start)'],
                                          1, held=True, auto_accept=[True, False])
            self.assertEqual(start.call_args.args[0].context, 'a')

    def test_switcher_groups_open_sessions_before_recent_inactive_sessions(self):
        entries = [CONTEXT, dict(CONTEXT, id='b', name='CLIENT-B', workspace=91),
                   dict(CONTEXT, id='c', name='CLIENT-C', workspace=92)]
        with tempfile.TemporaryDirectory() as temp, patch.object(in3, 'runtime', return_value=Path(temp)), \
                patch.object(in3, 'contexts', return_value=entries), \
                patch.object(in3, 'remember_host_workspace'), \
                patch.object(in3, 'xephyr_alive', side_effect=lambda path: path.name != 'a'), \
                patch.object(in3, 'service_active', side_effect=lambda uid, name: name == 'b'), \
                patch.object(in3, 'host_tree', return_value={}), \
                patch.object(in3, 'switch_popup', side_effect=in3.Cancelled()) as popup:
            (Path(temp) / 'session-history.json').write_text(json.dumps(['host', 'c', 'a', 'b']))
            in3.switch_sessions(SimpleNamespace(held=True, reverse=False))
            popup.assert_called_once_with(['HOST · open', 'CLIENT-B · open',
                                           'CLIENT-C · partial (restart)', 'CLIENT-A · closed (start)'],
                                          1, held=True, auto_accept=[True, True, False, False])

    def test_single_super_tab_returns_to_previous_session_even_after_direct_entry(self):
        entries = [CONTEXT, dict(CONTEXT, id='b', name='CLIENT-B', workspace=91)]
        host = dict(nodes=[dict(focused=True, window_properties={'class': 'kitty'})])
        nested = dict(nodes=[dict(focused=True, window_properties={'class': 'Xephyr', 'instance': 'in3-b'})])
        with tempfile.TemporaryDirectory() as temp, patch.object(in3, 'runtime', return_value=Path(temp)), \
                patch.object(in3, 'contexts', return_value=entries), \
                patch.object(in3, 'host_workspaces', return_value=[dict(focused=True, num=1, name='1: DEV')]), \
                patch.object(in3, 'host_tree', return_value=nested), \
                patch.object(in3, 'xephyr_alive', return_value=True), \
                patch.object(in3, 'service_active', return_value=True), \
                patch.object(in3, 'switch_popup', return_value=1) as popup, \
                patch.object(in3, 'i3_message') as message:
            in3.remember_host_workspace(host)
            in3.remember_host_workspace(nested)
            in3.switch_sessions(SimpleNamespace(held=True, reverse=False))
            self.assertEqual(popup.call_args.args[0][:2], ['CLIENT-B · open', 'HOST · open'])
            self.assertEqual(popup.call_args.args[1], 1)
            message.assert_any_call('workspace --no-auto-back-and-forth "1: DEV"')

    def test_clipboard_bidirectional_updates_do_not_echo_and_disabled_context_is_excluded(self):
        bridge = in3.ClipboardBridge()
        envs = {'host': {'DISPLAY': ':0'}, 'a': {'DISPLAY': ':101'}}
        first = ('UTF8_STRING', b'host text')
        image = ('image/png', b'\x89PNG\x00binary')
        with patch.object(bridge, 'environments', return_value=envs), \
                patch.object(bridge, 'read', side_effect=[first, None, first, first, first, image]), \
                patch.object(bridge, 'publish') as publish:
            bridge.sync()
            publish.assert_called_once_with('a', envs['a'], first)
            bridge.last_poll = 0
            publish.reset_mock()
            bridge.sync()
            publish.assert_not_called()
            bridge.last_poll = 0
            bridge.sync()
            publish.assert_called_once_with('host', envs['host'], image)
        with tempfile.TemporaryDirectory() as temp, patch.object(in3, 'runtime', return_value=Path(temp)), \
                patch.object(in3, 'contexts', return_value=[dict(CONTEXT, clipboard=False)]), \
                patch.object(in3, 'xephyr_alive', return_value=True):
            self.assertEqual(set(bridge.environments()), {'host'})
        with self.assertRaises(ValueError):
            in3.validate(dict(CONTEXT, clipboard='yes'))

    @unittest.skipUnless(os.environ.get('DISPLAY') and shutil.which('Xephyr') and shutil.which('xclip'),
                         'Requires X11, Xephyr and xclip')
    def test_clipboard_text_and_binary_roundtrip_on_isolated_x_server(self):
        readfd, writefd = os.pipe()
        server = subprocess.Popen(['Xephyr', '-displayfd', str(writefd), '-screen', '160x160',
                                   '-nolisten', 'tcp', '-noreset', '-no-host-grab'],
                                  pass_fds=(writefd,), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        os.close(writefd)
        bridge = in3.ClipboardBridge()
        try:
            import select
            self.assertTrue(select.select([readfd], [], [], 5)[0], 'Xephyr did not start')
            display = os.read(readfd, 100).decode().strip()
            self.assertTrue(display.isdigit())
            env = dict(os.environ, DISPLAY=':' + display)
            for value in [('UTF8_STRING', 'text áé\nsecond line'.encode()),
                          ('image/png', b'\x89PNG\r\n\x1a\n\x00\xffbinary')]:
                bridge.publish('test', env, value)
                deadline = time.monotonic() + 3
                while bridge.read(env) != value and time.monotonic() < deadline:
                    time.sleep(.03)
                self.assertEqual(bridge.read(env), value)
        finally:
            os.close(readfd)
            bridge.close()
            server.terminate()
            server.wait(timeout=5)

    def test_context_mode_follows_focus_but_respects_explicit_modes(self):
        tree = dict(nodes=[dict(focused=True, window_properties=dict(class_='Xephyr'))])
        tree['nodes'][0]['window_properties'] = {'class': 'Xephyr', 'instance': 'in3-a'}
        with patch.object(in3, 'contexts', return_value=[CONTEXT]), \
                patch.object(in3, 'run', return_value=subprocess.CompletedProcess([], 0, stdout='{"name":"default"}')), \
                patch.object(in3, 'i3_message') as message:
            in3.sync_host_mode(tree)
            message.assert_called_once_with('mode "in3-session"')
        with patch.object(in3, 'contexts', return_value=[CONTEXT]), \
                patch.object(in3, 'run', return_value=subprocess.CompletedProcess([], 0, stdout='{"name":"resize"}')), \
                patch.object(in3, 'i3_message') as message:
            in3.sync_host_mode(tree)
            message.assert_not_called()

    def test_monitor_resize_replaces_only_its_own_monitor(self):
        monitors = 'Monitors: 2\n 0: in3-a 2560/677x1600/423+0+0 default\n 1: other 200/50x200/50+0+0 none\n'
        results = [subprocess.CompletedProcess([], 0, stdout=monitors),
                   subprocess.CompletedProcess([], 0, stdout=''),
                   subprocess.CompletedProcess([], 0, stdout='')]
        with tempfile.TemporaryDirectory() as temp, patch.object(in3, 'runtime', return_value=Path(temp)), \
                patch.object(in3.subprocess, 'run', side_effect=results) as run:
            auth = Path(temp) / 'a/Xauthority'
            auth.parent.mkdir()
            auth.write_text('')
            self.assertTrue(in3.sync_context_monitor(CONTEXT, dict(window_rect=dict(width=2560, height=1561))))
            self.assertEqual([call.args[0] for call in run.call_args_list], [
                ['xrandr', '--listmonitors'], ['xrandr', '--delmonitor', 'in3-a'],
                ['xrandr', '--setmonitor', 'in3-a', '2560/677x1561/413+0+0', 'default']])

    def test_matching_monitor_is_not_recreated(self):
        result = subprocess.CompletedProcess([], 0, stdout='Monitors: 1\n 0: in3-a 2560/677x1561/413+0+0 default\n')
        with tempfile.TemporaryDirectory() as temp, patch.object(in3, 'runtime', return_value=Path(temp)), \
                patch.object(in3.subprocess, 'run', return_value=result) as run:
            auth = Path(temp) / 'a/Xauthority'
            auth.parent.mkdir()
            auth.write_text('')
            self.assertTrue(in3.sync_context_monitor(CONTEXT, dict(window_rect=dict(width=2560, height=1561))))
            run.assert_called_once()

    def test_existing_inner_modifier_migration_preserves_custom_config(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(in3, 'ETC', Path(temp)), \
                patch.object(in3, 'contexts', return_value=[CONTEXT]), \
                patch.object(in3, 'service_active', return_value=False), patch.object(in3, 'run'):
            config = Path(temp) / '1000/i3/a.conf'
            config.parent.mkdir(parents=True)
            original = 'set $mod Mod4\n# my custom configuration\nbindsym $mod+x exec my-editor\n'
            config.write_text(original)
            in3.migrate_inner_modifiers(SimpleNamespace(pw_uid=1000, pw_name='host', pw_dir=temp))
            self.assertEqual(config.read_text(), original.replace('Mod4', 'Mod1'))
            backups = list(config.parent.glob('a.conf.backup-*'))
            self.assertEqual(len(backups), 1)
            self.assertEqual(backups[0].read_text(), original)

    def test_reused_pid_is_never_killed(self):
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            (directory / 'xephyr.json').write_text(json.dumps(
                dict(pid=os.getpid(), starttime='incorrect-starttime')))
            self.assertFalse(in3.xephyr_alive(directory))
            (directory / 'xephyr.json').write_text(json.dumps(
                dict(pid=os.getpid(), starttime=in3.proc_identity(os.getpid()))))
            self.assertTrue(in3.xephyr_alive(directory))

    def test_stop_cleans_cgroup_before_xephyr(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(in3, 'helper') as helper, \
                patch.object(in3, 'xephyr_alive', return_value=False), patch.object(in3.os, 'kill') as kill:
            directory = Path(temp)
            (directory / 'Xauthority').write_text('cookie')
            in3.stop_locked(CONTEXT, directory)
            helper.assert_called_once_with('stop', 'a')
            kill.assert_not_called()
            self.assertFalse((directory / 'Xauthority').exists())

    def test_i3_rejection_is_not_reported_as_success(self):
        result = subprocess.CompletedProcess([], 0, stdout='[{"success": false}]')
        with patch.object(in3, 'run', return_value=result):
            with self.assertRaises(ValueError):
                in3.i3_message('workspace number 90')

    def test_privileged_session_rejects_invalid_cookie_before_writes(self):
        with patch.object(in3.sys, 'stdin') as stdin, patch.object(in3, 'service_active', return_value=False):
            stdin.readline.return_value = 'bad-cookie\n'
            with self.assertRaises(ValueError):
                in3.session_locked(type('Args', (), {'action': 'start'})(), 1000,
                                   CONTEXT, None, Path('/not-accessed'))

    def test_watcher_restarts_through_the_host_i3_socket(self):
        # An upgrade stops the observer, and i3 does not re-run exec_always on a
        # plain reload. The installation must start it again, or the host stays
        # out of its session binding mode and Alt shortcuts never reach a context.
        host = SimpleNamespace(pw_uid=1000, pw_name='host')
        result = subprocess.CompletedProcess([], 0, stdout='[{"success": true}]')
        with patch.object(in3.os, 'geteuid', return_value=0), \
                patch.object(in3, 'recovery_socket', return_value=Path('/run/user/1000/i3/ipc-socket.7')) as socket, \
                patch.object(in3.subprocess, 'run', return_value=result) as run:
            self.assertTrue(in3.start_host_watcher(host))
        socket.assert_called_once_with(1000)
        command = run.call_args.args[0]
        self.assertEqual(command[:5], ['runuser', '-u', 'host', '--', '/usr/bin/env'])
        self.assertIn('I3SOCK=/run/user/1000/i3/ipc-socket.7', command)
        self.assertEqual(command[-3:], ['i3-msg', 'exec', 'in3 watch'])

    def test_watcher_restart_without_a_running_host_session_is_skipped(self):
        host = SimpleNamespace(pw_uid=1000, pw_name='host')
        with patch.object(in3.os, 'geteuid', return_value=0), \
                patch.object(in3, 'recovery_socket', side_effect=ValueError("No running host session")), \
                patch.object(in3.subprocess, 'run') as run:
            self.assertFalse(in3.start_host_watcher(host))
        run.assert_not_called()

    def test_watcher_restart_as_the_host_user_uses_i3_msg(self):
        host = SimpleNamespace(pw_uid=1000, pw_name='host')
        result = subprocess.CompletedProcess([], 0, stdout='[{"success": true}]')
        with patch.object(in3.os, 'geteuid', return_value=1000), \
                patch.object(in3.subprocess, 'run', return_value=result) as run:
            self.assertTrue(in3.start_host_watcher(host))
        self.assertEqual(run.call_args.args[0], ['i3-msg', 'exec', 'in3 watch'])


if __name__ == '__main__':
    unittest.main()
