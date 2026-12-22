import importlib.util
import tempfile
import json
import os
import secrets
import shutil
import subprocess
import struct
from types import SimpleNamespace
from pathlib import Path
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location('in3_parity', ROOT / 'in3ception.py')
in3 = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(in3)


class DesktopParityTests(unittest.TestCase):
    @unittest.skipUnless(os.environ.get('DISPLAY') and all(shutil.which(tool) for tool in
                         ('Xephyr', 'flameshot', 'xauth', 'xdpyinfo', 'dbus-run-session')),
                         'Requires X11 screenshot tools')
    def test_real_flameshot_14_captures_private_display_without_portal(self):
        version = subprocess.run(['flameshot', '--version'], capture_output=True, text=True,
                                 env=dict(os.environ, QT_QPA_PLATFORM='offscreen'), check=True).stdout
        if 'Flameshot v14.' not in version:
            self.skipTest('Regression test for Flameshot 14 portal default')
        display = next(n for n in range(59799, 59700, -1)
                       if not Path(f'/tmp/.X11-unix/X{n}').exists() and
                       not Path(f'/tmp/.X{n}-lock').exists())
        with tempfile.TemporaryDirectory(dir=os.environ.get('XDG_RUNTIME_DIR')) as temp:
            base = Path(temp)
            auth = base / 'Xauthority'
            auth.touch(mode=0o600)
            subprocess.run(['xauth', '-f', str(auth), 'add', f':{display}', '.',
                            secrets.token_hex(16)], check=True)
            with (base / 'xephyr.log').open('w') as log:
                server = subprocess.Popen(['Xephyr', f':{display}', '-auth', str(auth),
                                           '-screen', '320x240', '-nolisten', 'tcp',
                                           '-noreset', '-no-host-grab'], stdout=log, stderr=log)
                try:
                    env = dict(os.environ, DISPLAY=f':{display}', XAUTHORITY=str(auth),
                               XDG_SESSION_TYPE='x11', XDG_CURRENT_DESKTOP='i3',
                               XDG_CONFIG_HOME=str(base / 'config'), QT_QPA_PLATFORM='xcb')
                    env.pop('WAYLAND_DISPLAY', None)
                    env.pop('WAYLAND_SOCKET', None)
                    self.assertTrue(in3.wait_for_probe(['xdpyinfo'], env, lambda: server.poll() is None,
                                                      'Private screenshot display failed', timeout=10))
                    config = base / 'config/flameshot/flameshot.ini'
                    config.parent.mkdir(parents=True)
                    config.write_text(in3.legacy_capture_config(''))
                    # Private D-Bus and a synthetic empty X display: never
                    # capture the user's host desktop or alter the clipboard.
                    capture = subprocess.run(['dbus-run-session', '--', 'flameshot', 'full', '--raw'],
                                             env=env, capture_output=True, timeout=20)
                    self.assertEqual(capture.returncode, 0, capture.stderr.decode(errors='replace'))
                    self.assertTrue(capture.stdout.startswith(b'\x89PNG\r\n\x1a\n'))
                    self.assertEqual(struct.unpack('>II', capture.stdout[16:24]), (320, 240))
                finally:
                    server.terminate()
                    server.wait(timeout=10)

    def test_flameshot_legacy_x11_preserves_preferences(self):
        original = ('; custom config\n[General]\nuiColor=#123456\n'
                    'useX11LegacyScreenshot=false\n[Shortcuts]\nTYPE_COPY=Ctrl+c\n')
        changed = in3.legacy_capture_config(original)
        self.assertIn('useX11LegacyScreenshot=true', changed)
        self.assertNotIn('useX11LegacyScreenshot=false', changed)
        self.assertIn('; custom config', changed)
        self.assertIn('uiColor=#123456', changed)
        self.assertIn('[Shortcuts]\nTYPE_COPY=Ctrl+c', changed)
        self.assertEqual(in3.legacy_capture_config(changed), changed)

    def test_flameshot_legacy_key_is_in_general_section(self):
        for original in ('', '[Shortcuts]\nTYPE_COPY=Ctrl+c', '[General]\nuiColor=#123456'):
            changed = in3.legacy_capture_config(original)
            import configparser
            config = configparser.ConfigParser()
            config.read_string(changed)
            self.assertTrue(config.getboolean('General', 'useX11LegacyScreenshot'))

    def test_flameshot_14_configuration_and_old_version_compatibility(self):
        for version in (12, 14):
            with tempfile.TemporaryDirectory() as temp, \
                    patch.dict(os.environ, {'XDG_CONFIG_HOME': temp}), \
                    patch.object(in3.os, 'geteuid', return_value=1002), \
                    patch.object(in3.shutil, 'which', return_value='/usr/bin/flameshot'), \
                    patch.object(in3, 'run', return_value=SimpleNamespace(stdout=f'Flameshot v{version}.0.0\n')) as run:
                in3.configure_flameshot(None)
                path = Path(temp) / 'flameshot/flameshot.ini'
                self.assertEqual(path.exists(), version >= 14)
                self.assertEqual(run.call_args.kwargs['env']['QT_QPA_PLATFORM'], 'offscreen')
                if path.exists():
                    self.assertIn('useX11LegacyScreenshot=true', path.read_text())

    def test_wallpaper_validation(self):
        ctx = dict(id='a', user='ctx-a', name='A', display=101, workspace=90,
                   geometry='auto', color='#285577', key='2', browser='none', autostart=False)
        for path in ('', '/home/host/Pictures/my wallpaper.png'):
            in3.validate(dict(ctx, wallpaper=path))
        for path in ('relative.png', '/tmp/bad\nname', False, None):
            with self.subTest(path=path), self.assertRaises(ValueError):
                in3.validate(dict(ctx, wallpaper=path))

    def test_wallpaper_copies_as_host_not_privileged_reader(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(in3, 'ETC', Path(temp)), \
                patch.object(in3, 'run', return_value=SimpleNamespace(stdout=b'image')) as run:
            host = SimpleNamespace(pw_uid=1000, pw_name='host', pw_dir='/home/host')
            in3.store_wallpaper(host, dict(id='a', user='ctx-a', wallpaper='/home/host/image.png'))
            self.assertEqual(run.call_args_list[0].args[0][:4], ['runuser', '-u', 'host', '--'])
            self.assertEqual(run.call_args.args[0][:3], ['setfacl', '-m', 'u:ctx-a:r--'])
            destination = Path(temp) / '1000/wallpapers/a.image'
            self.assertEqual(destination.read_bytes(), b'image')
            self.assertEqual(destination.stat().st_mode & 0o777, 0o600)
            in3.store_wallpaper(host, dict(id='a', wallpaper=''))
            self.assertFalse(destination.exists())

    def test_live_wallpaper_does_not_close_or_regenerate_i3(self):
        ctx = dict(id='a', user='ctx-a', name='A', display=101, workspace=90,
                   geometry='auto', color='#285577', key='2', browser='none', autostart=False)
        with tempfile.TemporaryDirectory() as temp, patch.object(in3, 'ETC', Path(temp)), \
                patch.object(in3, 'store_wallpaper'), patch.object(in3, 'service_active', return_value=True), \
                patch.object(in3.pwd, 'getpwnam', return_value=SimpleNamespace(pw_name='ctx-a')), \
                patch.object(in3, 'apply_wallpaper') as apply, patch.object(in3, 'configure_inner') as configure:
            host = SimpleNamespace(pw_uid=1000)
            in3.change_wallpaper(host, ctx, '/home/host/bg.png')
            saved = json.loads((Path(temp) / '1000/contexts/a.json').read_text())
            self.assertEqual(saved['wallpaper'], '/home/host/bg.png')
            self.assertEqual(apply.call_args.args[1], saved)
            configure.assert_not_called()

    def test_host_does_not_intercept_context_captures(self):
        source = ('bindsym Ctrl+Print exec flameshot full --clipboard\n'
                  'bindsym Ctrl+Shift+Print exec flameshot gui --clipboard\n'
                  'bindsym Ctrl+$mod+Print exec bash ~/.config/i3/flameshot-window.sh\n'
                  'bindsym XF86AudioMute exec pactl set-sink-mute 0 toggle\n')
        self.assertEqual(list(in3.host_hardware_bindings(source)),
                         ['bindsym XF86AudioMute exec pactl set-sink-mute 0 toggle'])

    def test_capture_migration_preserves_custom_bindings_and_window_capture(self):
        source = ('bindsym --release $mod+Print exec flameshot full --clipboard\n'
                  'bindsym --release $mod+Shift+Print exec flameshot gui --clipboard\n'
                  'bindsym Ctrl+$mod+Print exec bash ~/.config/i3/flameshot-window.sh\n'
                  'bindsym $mod+Print exec my-custom-tool\n')
        changed = in3.restore_capture_bindings(source)
        self.assertIn('Ctrl+Print exec flameshot full', changed)
        self.assertIn('Ctrl+Shift+Print exec flameshot gui', changed)
        self.assertIn('Ctrl+$mod+Print exec bash', changed)
        self.assertIn('$mod+Print exec my-custom-tool', changed)
        self.assertEqual(in3.restore_capture_bindings(changed), changed)

    def test_new_graphical_context_uses_platform_default_even_with_existing_contexts(self):
        actions = iter(['new', 'Save'])
        def dialog(label, choices=None, **kwargs):
            selected = next(actions)
            if choices is None:
                return selected
            return next(i for i, row in enumerate(choices) if row.startswith(selected))
        with patch.object(in3, 'contexts', return_value=[dict(id='old', display=100, workspace=89, key='2')]), \
                patch.object(in3, 'dialog', side_effect=dialog):
            ctx = in3.graph_form()['context']
            self.assertEqual(ctx['backend'], 'xephyr' if in3.UBUNTU else 'weston')
            self.assertFalse(ctx['clipboard'])

    def test_pointer_rebase_only_for_focused_gpu_window(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(in3, 'RESOURCES', Path(temp)), \
                patch.object(in3, 'run') as run:
            (Path(temp) / 'pointer-sync').touch()
            in3.sync_context_pointer(dict(backend='weston'), dict(window=123, focused=False))
            in3.sync_context_pointer(dict(backend='xephyr'), dict(window=123, focused=True))
            run.assert_not_called()
            in3.sync_context_pointer(dict(backend='weston'), dict(window=123, focused=True))
            self.assertEqual(run.call_args.args[0], [Path(temp) / 'pointer-sync', '123'])
