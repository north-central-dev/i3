import importlib.util
import io
import json
import os
from pathlib import Path
import pwd
import re
import secrets
import shutil
import signal
import subprocess
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch


SOURCE = Path(__file__).resolve().parents[1] / 'in3ception.py'
SPEC = importlib.util.spec_from_file_location('in3_gpu', SOURCE)
in3 = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(in3)
CONTEXT = dict(id='gpu-test', user='ctx-gpu-test', name='GPU TEST', display=59998,
               workspace=98, geometry='1280x800', color='#285577', key='2',
               browser='none', autostart=False)


class GpuBackendTests(unittest.TestCase):
    def test_locked_pointer_survives_host_absolute_enter(self):
        import shlex
        if not all(shutil.which(tool) for tool in ('cc', 'pkg-config', 'weston')):
            self.skipTest('Requires compiler and native Weston headers')
        version = in3.weston_version()
        flags = subprocess.run(['pkg-config', '--cflags', '--libs',
                                'libweston-' + version.split('.')[0], 'xcb', 'xcb-xinput', 'wayland-server'],
                               capture_output=True, text=True)
        if flags.returncode:
            self.skipTest('Requires native Weston headers')
        with tempfile.TemporaryDirectory() as temp:
            binary = Path(temp) / 'pointer-state-test'
            subprocess.run(['cc', str(SOURCE.parent / 'tests/fixtures/pointer-capture-state.c'),
                            '-o', str(binary), '-ldl', *shlex.split(flags.stdout)], check=True)
            subprocess.run([str(binary), str(Path(temp) / 'grab-state')], check=True)

    def test_legacy_context_keeps_xephyr(self):
        self.assertEqual(in3.validate(CONTEXT), CONTEXT)
        self.assertIn('^Xephyr$', in3.window_criteria(CONTEXT))
        self.assertEqual(in3.gpu_environment(CONTEXT)['__NV_PRIME_RENDER_OFFLOAD'], '')

    def test_invalid_backend_and_gpu_are_rejected(self):
        for options in (dict(backend='bad'), dict(gpu='bad'), dict(gpu='nvidia'),
                        dict(backend=False), dict(gpu=['nvidia'])):
            with self.subTest(options=options), self.assertRaises(ValueError):
                in3.validate(dict(CONTEXT, **options))

    def test_gpu_environment_and_window_identity(self):
        ctx = dict(CONTEXT, backend='weston', gpu='nvidia')
        in3.validate(ctx)
        self.assertEqual(in3.gpu_environment(ctx)['__GLX_VENDOR_LIBRARY_NAME'], 'nvidia')
        self.assertEqual(in3.gpu_environment(ctx)['__VK_LAYER_NV_optimus'], 'NVIDIA_only')
        self.assertIn('^In3GPU$', in3.window_criteria(ctx))
        self.assertTrue(in3.nested_window({'class': 'In3GPU'}))
        self.assertFalse(in3.nested_window({'class': 'Weston Compositor'}))
        self.assertFalse(in3.sync_context_monitor(ctx, {}))

    def test_gpu_resize_uses_rootful_modes_not_xephyr_monitors(self):
        with tempfile.TemporaryDirectory() as temp, \
                patch.object(in3, 'runtime', return_value=Path(temp)), \
                patch.object(in3.subprocess, 'run', return_value=SimpleNamespace(
                    returncode=0, stdout='XWAYLAND0 connected 1280x800+0+0\n   1280x800 60.00*\n',
                    stderr='')) as run:
            auth = Path(temp) / CONTEXT['id'] / 'Xauthority'
            auth.parent.mkdir()
            auth.touch()
            self.assertTrue(in3.sync_context_monitor(
                dict(CONTEXT, backend='weston'), dict(window_rect=dict(width=1100, height=700))))
            commands = [call.args[0] for call in run.call_args_list]
        self.assertTrue(any('--newmode' in command for command in commands))
        self.assertIn(['xrandr', '--output', 'XWAYLAND0', '--mode', 'in3-gpu-test-1100x700-60000'], commands)
        self.assertFalse(any('--setmonitor' in command for command in commands))

    def test_gpu_window_enters_host_passthrough_mode(self):
        ctx = dict(CONTEXT, backend='weston')
        tree = dict(focused=True, window_properties=dict(
            instance='in3-gpu-test', **{'class': 'In3GPU'}))
        with patch.object(in3, 'contexts', return_value=[ctx]), \
                patch.object(in3, 'run', return_value=SimpleNamespace(stdout='{"name":"default"}')), \
                patch.object(in3, 'i3_message') as message:
            in3.sync_host_mode(tree)
        message.assert_called_once_with('mode "in3-session"')

    @patch.object(in3, 'UBUNTU', False)
    def test_graphical_form_can_select_gpu_nvidia(self):
        # Locate choices by label, not field position, so new form fields stay safe.
        choices = iter(['Application GPU', 'Save'])

        def dialog(label, rows, **kwargs):
            if label == 'Application GPU':
                return 1
            selected = next(choices)
            return next(index for index, row in enumerate(rows) if row.startswith(selected))

        with patch.object(in3, 'contexts', return_value=[CONTEXT]), \
                patch.object(in3, 'dialog', side_effect=dialog):
            result = in3.graph_form(CONTEXT)
        self.assertEqual(result['context']['backend'], 'weston')
        self.assertEqual(result['context']['gpu'], 'nvidia')
        self.assertFalse(result['reset_i3'])

    def test_installer_includes_gpu_dependencies(self):
        for package in ('weston', 'xorg-x11-server-Xwayland', 'glx-utils', 'vulkan-tools'):
            self.assertIn(package, in3.PACKAGES)

    def test_cli_accepts_backend_and_gpu_options(self):
        with patch.object(in3.sys, 'argv', ['in3', 'add', 'gaming', '--backend', 'weston',
                                           '--gpu', 'nvidia']), \
                patch.object(in3, 'add') as add:
            self.assertEqual(in3.main(), 0)
        self.assertEqual(add.call_args.args[0].backend, 'weston')
        self.assertEqual(add.call_args.args[0].gpu, 'nvidia')

    def test_graphical_admin_passes_backend_and_gpu(self):
        host = pwd.getpwuid(os.getuid())
        payload = dict(action='save', context=dict(CONTEXT, backend='weston', gpu='nvidia'),
                       update=True, use_existing_user=False, reset_i3=False)
        with patch.object(in3.os, 'geteuid', return_value=0), \
                patch.dict(os.environ, {'PKEXEC_UID': str(host.pw_uid)}), \
                patch.object(in3, 'root_host', return_value=host), \
                patch.object(in3.sys, 'stdin', io.StringIO(json.dumps(payload))), \
                patch.object(in3, 'add') as add:
            in3.graphical_admin(None)
        self.assertEqual(add.call_args.args[0].backend, 'weston')
        self.assertEqual(add.call_args.args[0].gpu, 'nvidia')

    @patch.object(in3, 'UBUNTU', False)
    def test_gpu_update_preserves_custom_i3(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            etc = base / 'etc'
            config = etc / '1000' / 'i3' / (CONTEXT['id'] + '.conf')
            config.parent.mkdir(parents=True)
            config.write_text('custom i3 config\n')
            (config.parent.parent / 'contexts').mkdir()
            home = base / 'home'
            home.mkdir()
            host = SimpleNamespace(pw_uid=1000, pw_name='host')
            target = SimpleNamespace(pw_uid=1004, pw_gid=1004,
                                     pw_name=CONTEXT['user'], pw_dir=str(home))
            options = dict(context=CONTEXT['id'], update=True, backend='weston', gpu='nvidia',
                           autostart=None, password=False, reset_i3=False,
                           configure_i3=False, use_existing_user=False,
                           **{field: None for field in ('name', 'user', 'display', 'workspace',
                               'geometry', 'color', 'key', 'browser', 'git_name', 'git_email')})
            with patch.object(in3, 'ETC', etc), \
                    patch.object(in3, 'root_host', return_value=host), \
                    patch.object(in3, 'contexts', return_value=[CONTEXT]), \
                    patch.object(in3.pwd, 'getpwnam', return_value=target), \
                    patch.object(in3, 'service_active', return_value=False), \
                    patch.object(in3, 'run'), patch.object(in3, 'refresh_sudoers'), \
                    patch.object(in3, 'configure_inner') as inner:
                in3.add(SimpleNamespace(**options))
            ctx = json.loads((config.parent.parent / 'contexts' / (CONTEXT['id'] + '.json')).read_text())
            self.assertEqual(ctx['backend'], 'weston')
            self.assertEqual(ctx['gpu'], 'nvidia')
            self.assertEqual(config.read_text(), 'custom i3 config\n')
            inner.assert_not_called()

    def test_gpu_session_checks_target_opengl_and_imports_gpu_environment(self):
        ctx = dict(CONTEXT, backend='weston', gpu='nvidia')
        with tempfile.TemporaryDirectory() as temp, \
                patch.object(in3, 'start_user_manager', return_value=Path('/run/user/1004')), \
                patch.object(in3, 'start_audio', return_value=[]), \
                patch.object(in3, 'service_active', return_value=False), \
                patch.object(in3.os, 'chown'), \
                patch.object(in3.sys, 'stdin', io.StringIO('a' * 32 + '\n')), \
                patch.object(in3, 'run', return_value=SimpleNamespace(
                    stdout='OpenGL renderer string: NVIDIA GeForce GPU\n')) as run:
            target = pwd.getpwuid(os.getuid())
            in3.session_locked(SimpleNamespace(action='start'), 1000, ctx,
                               target, Path(temp) / ctx['id'])
            calls = [call.args[0] for call in run.call_args_list]
        probe = next(command for command in calls if 'glxinfo' in command)
        self.assertEqual(probe[probe.index('-u') + 1], target.pw_name)
        self.assertIn('__GLX_VENDOR_LIBRARY_NAME=nvidia', probe)
        self.assertIn('SupplementaryGroups=video render', calls[-1])
        self.assertIn('__GLX_VENDOR_LIBRARY_NAME', calls[-2])
        self.assertIn('__GLX_VENDOR_LIBRARY_NAME=nvidia', calls[-1])

    def test_software_renderer_aborts_gpu_session(self):
        with tempfile.TemporaryDirectory() as temp, \
                patch.object(in3, 'start_user_manager', return_value=Path('/run/user/1004')), \
                patch.object(in3, 'start_audio', return_value=[]), \
                patch.object(in3, 'stop_audio') as stop_audio, \
                patch.object(in3, 'service_active', return_value=False), \
                patch.object(in3.os, 'chown'), \
                patch.object(in3.sys, 'stdin', io.StringIO('a' * 32 + '\n')), \
                patch.object(in3, 'run', return_value=SimpleNamespace(
                    stdout='OpenGL renderer string: llvmpipe\n')) as run:
            directory = Path(temp) / CONTEXT['id']
            with self.assertRaisesRegex(ValueError, 'accelerated OpenGL'):
                in3.session_locked(SimpleNamespace(action='start'), 1000,
                                   dict(CONTEXT, backend='weston'),
                                   pwd.getpwuid(os.getuid()), directory)
            self.assertFalse(directory.exists())
            self.assertFalse(any(call.args[0][0] == 'systemd-run' for call in run.call_args_list))
            stop_audio.assert_called_once()

    @unittest.skipUnless(os.environ.get('DISPLAY') and os.environ.get('XDG_RUNTIME_DIR')
                         and all(shutil.which(tool) for tool in (
                             'weston', 'Xwayland', 'xdotool', 'glxinfo', 'xauth', 'xdpyinfo')),
                         'Requires X11 and GPU backend tools')
    def test_real_gpu_supervisor_window_display_and_cleanup(self):
        # No root operations or changes to real registered contexts.
        display_number = next((number for number in range(59998, 59900, -1)
                               if not Path(f'/tmp/.X11-unix/X{number}').exists()
                               and not Path(f'/tmp/.X{number}-lock').exists()), None)
        self.assertIsNotNone(display_number)
        ctx = dict(CONTEXT, backend='weston', display=display_number)
        with tempfile.TemporaryDirectory(dir=os.environ['XDG_RUNTIME_DIR']) as temp:
            base = Path(temp)
            resources = base / 'native'
            with patch.object(in3, 'RESOURCES', resources):
                in3.install_native_tools(SOURCE)
            (base / 'desired-hz').write_text('240000')
            (base / 'desired-visible').write_text('1')
            ctxdir = base / 'in3ception' / ctx['id']
            ctxdir.mkdir(parents=True)
            auth = ctxdir / 'Xauthority'
            auth.touch(mode=0o600)
            (ctxdir / 'weston.log').write_text('x11 output 1280x800, window id 1\n')
            subprocess.run(['xauth', '-f', str(auth), 'add', f':{display_number}', '.',
                            secrets.token_hex(16)], check=True)
            script = '''import importlib.util, json, sys
from pathlib import Path
from types import SimpleNamespace
spec = importlib.util.spec_from_file_location('in3', sys.argv[1])
m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
ctx = json.loads(sys.argv[2])
m.context_for = lambda uid, name: ctx
m.RESOURCES = Path(sys.argv[3]).parent / 'native'
m.initial_refresh = lambda ctx, live=False: int((Path(sys.argv[3]).parent / 'desired-hz').read_text())
m.host_workspaces = lambda: [dict(name=m.workspace_label(ctx), visible=(Path(sys.argv[3]).parent / 'desired-visible').read_text() == '1')]
m.service_active = lambda uid, name: False
m.helper = lambda *args: Path(sys.argv[3]).write_text(json.dumps(args))
m.gpu_server(SimpleNamespace(context=ctx['id'], geometry=ctx['geometry'], refresh_mhz=240000))
'''
            with (base / 'supervisor.log').open('w') as log:
                process = subprocess.Popen(['/usr/bin/python3', '-I', '-c', script,
                                            str(SOURCE), json.dumps(ctx), str(base / 'stopped.json')],
                                           env=dict(os.environ, XDG_RUNTIME_DIR=temp),
                                           stdout=log, stderr=log, start_new_session=True)
                try:
                    env = dict(os.environ, DISPLAY=f':{display_number}', XAUTHORITY=str(auth))
                    ready = in3.wait_for_probe(['xdpyinfo'], env,
                                              lambda: process.poll() is None,
                                              'GPU supervisor failed', timeout=20)
                    self.assertTrue(ready)
                    result = subprocess.run(['glxinfo', '-B'], env=env, capture_output=True,
                                            text=True, check=True, timeout=20)
                    self.assertIn('OpenGL renderer string:', result.stdout)
                    text = (ctxdir / 'weston.log').read_text()
                    self.assertIn('in3 pointer: X11 relative capture adapter ready', text)
                    self.assertNotIn('window id 1\n', text)
                    xid = re.search(r'window id (\d+)', text)[1]
                    props = subprocess.run(['xprop', '-id', xid, 'WM_CLASS'],
                                           capture_output=True, text=True, check=True).stdout
                    self.assertIn('"In3GPU"', props)
                    self.assertIn('"in3-gpu-test"', props)
                    # Change only the private compositor's clock, not the host
                    # monitor or power source. Xwayland must survive both changes.
                    for hz in (60000, 240000):
                        (base / 'desired-hz').write_text(str(hz))
                        deadline = time.monotonic() + 5
                        while time.monotonic() < deadline:
                            if (ctxdir / 'refresh-applied').read_text().strip() == str(hz):
                                break
                            time.sleep(.1)
                        self.assertEqual((ctxdir / 'refresh-applied').read_text().strip(), str(hz))
                        self.assertIsNone(process.poll())
                    self.check_graphics_suspension(base, ctxdir, env, xid, process)
                    if shutil.which('i3-msg') and shutil.which('xrandr'):
                        subprocess.run(['i3-msg', f'[id={xid}] floating enable'],
                                       check=True, capture_output=True)
                        subprocess.run(['xdotool', 'windowsize', xid, '1100', '700'], check=True)
                        with patch.object(in3, 'runtime', return_value=base / 'in3ception'):
                            self.assertTrue(in3.sync_context_monitor(
                                ctx, dict(window_rect=dict(width=1100, height=700))))
                        self.assertTrue(in3.wait_for_probe(
                            ['xrandr', '--current'], env, lambda: process.poll() is None,
                            'GPU supervisor died on resize', timeout=5,
                            ready_output=lambda output: 'current 1100 x 700' in output))
                    # Run the raw-only case first: it must work with no lingering
                    # Wayland constraint from the warp-emulation test.
                    self.check_relative_pointer(base, ctxdir, env, xid, raw_only=True)
                    self.check_relative_pointer(base, ctxdir, env, xid)
                except Exception:
                    print((base / 'supervisor.log').read_text())
                    for name in ('weston.log', 'xwayland.log'):
                        if (ctxdir / name).exists():
                            print((ctxdir / name).read_text())
                    raise
                finally:
                    if process.poll() is None:
                        process.terminate()
                    try:
                        process.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        os.killpg(process.pid, signal.SIGKILL)
                        process.wait()
            self.assertFalse(Path(f'/tmp/.X11-unix/X{display_number}').exists())
            self.assertEqual(json.loads((base / 'stopped.json').read_text()), ['stop', ctx['id']])

    def check_desktop_pointer(self, base, ctxdir, env, xid, client):
        (ctxdir / 'pointer-gain').write_text('1 1\n')
        path = base / 'desktop-pointer.log'
        with path.open('w') as log:
            subprocess.run(['xdotool', 'windowactivate', '--sync', xid], check=True)
            subprocess.run(['xdotool', 'mousemove', '--window', xid, '500', '325'], check=True)
            process = subprocess.Popen([str(client), '--desktop'], env=env, stdout=log, stderr=log)
            try:
                deadline = time.monotonic() + 5
                while 'READY' not in path.read_text() and time.monotonic() < deadline:
                    time.sleep(.05)
                self.assertIn('READY', path.read_text())
                for step in range(1, 4):
                    subprocess.run(['xdotool', 'click', '5'], check=True)
                    deadline = time.monotonic() + 3
                    while (path.read_text().count('BUTTON 5 down') < step
                           and time.monotonic() < deadline):
                        time.sleep(.05)
                    self.assertEqual(path.read_text().count('BUTTON 5 down'), step)
                    self.assertEqual(path.read_text().count('BUTTON 5 up'), step)
                subprocess.run(['xdotool', 'mousemove_relative', '--', '10', '0'], check=True)
                time.sleep(.2)
                self.assertIn('DESKTOP ', path.read_text())
                subprocess.run(['xdotool', 'mousedown', '1'], check=True)
                try:
                    for _ in range(10):
                        subprocess.run(['xdotool', 'mousemove_relative', '--', '10', '0'], check=True)
                        time.sleep(.03)
                finally:
                    subprocess.run(['xdotool', 'mouseup', '1'], check=True)
                time.sleep(.2)
                desktop_events = path.read_text()
                self.assertIn('BUTTON 1 down', desktop_events)
                self.assertIn('BUTTON 1 up', desktop_events)
                dragging = desktop_events.split('BUTTON 1 down', 1)[1].split('BUTTON 1 up', 1)[0]
                drag_positions = [(x, y) for x, y, state in
                                  re.findall(r'DESKTOP (\d+) (\d+) (\d+)', dragging)
                                  if int(state) & 256]
                self.assertGreaterEqual(len(drag_positions), 5,
                                        'Held-button drag motion was lost in the GPU desktop:\n' + dragging)
                self.assertGreater(int(drag_positions[-1][0]), int(drag_positions[0][0]))
                self.assertNotIn('captured host pointer', (ctxdir / 'weston.log').read_text())
            finally:
                process.terminate()
                process.wait(timeout=5)

    def check_graphics_suspension(self, base, ctxdir, env, xid, supervisor):
        # Exercise the real module, including presentation stop/resume, without
        # changing any registered context or the user's current workspace.
        gears = None
        if shutil.which('glxgears'):
            gears = subprocess.Popen(['glxgears'], env=env, stdout=subprocess.DEVNULL,
                                     stderr=subprocess.DEVNULL)
        try:
            for visible in ('0', '1', '0', '1'):
                (base / 'desired-visible').write_text(visible)
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline:
                    if (ctxdir / 'render-applied').read_text().strip() == visible:
                        break
                    time.sleep(.1)
                self.assertEqual((ctxdir / 'render-applied').read_text().strip(), visible)
                self.assertIsNone(supervisor.poll())
                # The X server is responsive even while rendering is suspended.
                subprocess.run(['xprop', '-root'], env=env, check=True,
                               capture_output=True, timeout=5)
                if gears is not None:
                    self.assertIsNone(gears.poll())
                    # Allow a previously submitted frame to drain.
                    time.sleep(.3)
                    measurement = subprocess.run([str(base / 'native' / 'present-rate'), xid, '2'],
                                                 capture_output=True, text=True,
                                                 check=True, timeout=5)
                    presented = json.loads(measurement.stdout)['presented']
                    print('Graphics suspension:', visible, 'presented:', presented)
                    if visible == '0':
                        self.assertEqual(presented, 0)
                    else:
                        self.assertGreater(presented, 0)
        finally:
            if gears is not None:
                gears.terminate()
                gears.wait(timeout=5)

    def check_relative_pointer(self, base, ctxdir, env, xid, raw_only=False):
        # Sensitivity is live-tunable; pin it so magnitude checks are exact.
        gain = ctxdir / 'pointer-gain'
        self.assertTrue(gain.is_file())
        gain.write_text('1 1\n')
        flags = subprocess.run(['pkg-config', '--cflags', '--libs', 'x11'],
                               capture_output=True, text=True)
        if flags.returncode:
            return  # Optional test-client headers, not runtime dependencies.
        import shlex
        client = base / 'pointer-lock'
        subprocess.run(['cc', str(SOURCE.parent / 'tests/fixtures/pointer-lock-x11.c'),
                        '-o', str(client), '-ldl', *shlex.split(flags.stdout)], check=True)
        if raw_only:
            self.check_desktop_pointer(base, ctxdir, env, xid, client)
        with (base / 'pointer-client.log').open('w') as log:
            game = None
            before_captures = (ctxdir / 'weston.log').read_text().count('captured host pointer')
            before_releases = (ctxdir / 'weston.log').read_text().count('released host capture')
            try:
                subprocess.run(['xdotool', 'windowactivate', '--sync', xid], check=True)
                subprocess.run(['xdotool', 'mousemove', '--window', xid, '500', '325'], check=True)
                # Rebase initial host enter before the test client requests lock.
                subprocess.run([str(base / 'native/pointer-sync'), xid], check=True)
                game = subprocess.Popen([str(client), *(['--raw-only'] if raw_only else [])],
                                        env=env, stdout=log, stderr=log)
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline:
                    if (ctxdir / 'weston.log').read_text().count('captured host pointer') > before_captures:
                        break
                    self.assertIsNone(game.poll(), (base / 'pointer-client.log').read_text())
                    time.sleep(.05)
                self.assertGreater((ctxdir / 'weston.log').read_text().count(
                    'captured host pointer'), before_captures)
                self.assertIn('XI2 unaccelerated game input enabled; desktop motion unchanged',
                              (ctxdir / 'weston.log').read_text())
                subprocess.run(['xdotool', 'keydown', 'w', 'a', 's', 'd'], check=True)
                # Many same-direction movements, far beyond a single screen's
                # width. Warps must not cancel their deltas or spin the camera.
                for _ in range(40):
                    subprocess.run(['xdotool', 'mousemove_relative', '--', '100', '0'], check=True)
                    time.sleep(.03)
                subprocess.run(['xdotool', 'keyup', 'w', 'a', 's', 'd'], check=True)
                time.sleep(.1)
                motions = re.findall(r'MOTION ([\d.-]+)', (base / 'pointer-client.log').read_text())
                self.assertTrue(motions)
                self.assertIn(' down', (base / 'pointer-client.log').read_text())
                self.assertIn(' up', (base / 'pointer-client.log').read_text())
                # Xwayland may scale raw deltas after the earlier resize. Verify
                # sustained input across multiple screen widths, not DPI units.
                self.assertGreater(float(motions[-1]), 3000)
                # Generous cap: brief capture hand-offs can add accelerated core
                # samples, but sustained double delivery would exceed it.
                self.assertLess(float(motions[-1]), 10000)
                values = [float(value) for value in motions]
                # A recentering warp cancels hundreds of accumulated pixels at
                # once; sub-step jitter from source scaling is not a warp.
                drops = [round(b - a, 3) for a, b in zip(values, values[1:]) if b < a]
                self.assertTrue(all(drop > -50 for drop in drops),
                                f'A recentering warp leaked into raw game input: {drops} {values}')
                subprocess.run(['xdotool', 'click', '1'], check=True)
                time.sleep(.1)
                self.assertEqual((ctxdir / 'weston.log').read_text().count(
                    'released host capture'), before_releases)
                # Focus another temporary host window, without stopping the game
                # or changing any registered context/workspace configuration.
                with (base / 'host-window.log').open('w') as control_log:
                    control = subprocess.Popen([str(client), '--host-window'],
                                               stdout=control_log, stderr=control_log)
                    try:
                        deadline = time.monotonic() + 3
                        while time.monotonic() < deadline:
                            control_id = (base / 'host-window.log').read_text().strip()
                            if control_id.isdigit():
                                break
                            time.sleep(.05)
                        self.assertTrue(control_id.isdigit())
                        subprocess.run(['xdotool', 'windowfocus', '--sync', control_id], check=True)
                        deadline = time.monotonic() + 3
                        while time.monotonic() < deadline:
                            if (ctxdir / 'weston.log').read_text().count('released host capture') > before_releases:
                                break
                            time.sleep(.05)
                        self.assertGreater((ctxdir / 'weston.log').read_text().count(
                            'released host capture'), before_releases)
                        subprocess.run(['xdotool', 'windowfocus', '--sync', xid], check=True)
                        subprocess.run(['xdotool', 'mousemove', '--window', xid, '500', '325'], check=True)
                        deadline = time.monotonic() + 3
                        while time.monotonic() < deadline:
                            if (ctxdir / 'weston.log').read_text().count('captured host pointer') >= before_captures + 2:
                                break
                            time.sleep(.05)
                        self.assertGreaterEqual((ctxdir / 'weston.log').read_text().count(
                            'captured host pointer'), before_captures + 2)
                        # Wait for motion to resume instead of sampling a fixed
                        # delay: raw delivery can lag the focus/constraint return.
                        resumed = len(re.findall(r'MOTION ([\d.-]+)',
                            (base / 'pointer-client.log').read_text()))
                        deadline = time.monotonic() + 3
                        while time.monotonic() < deadline:
                            subprocess.run(['xdotool', 'mousemove_relative', '--', '100', '0'], check=True)
                            time.sleep(.05)
                            if len(re.findall(r'MOTION ([\d.-]+)',
                                    (base / 'pointer-client.log').read_text())) > resumed:
                                break
                        time.sleep(.1)
                        before = float(re.findall(r'MOTION ([\d.-]+)',
                            (base / 'pointer-client.log').read_text())[-1])
                        for _ in range(10):
                            subprocess.run(['xdotool', 'mousemove_relative', '--', '100', '0'], check=True)
                            time.sleep(.03)
                        time.sleep(.1)
                        after = float(re.findall(r'MOTION ([\d.-]+)',
                            (base / 'pointer-client.log').read_text())[-1])
                        self.assertGreater(after - before, 600)
                        self.assertLess(after - before, 1200)
                    finally:
                        control.terminate()
                        control.wait(timeout=5)
            finally:
                subprocess.run(['xdotool', 'keyup', 'w', 'a', 's', 'd'], check=True)
                if game is not None:
                    game.terminate()
                    game.wait(timeout=5)
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline:
                if (ctxdir / 'weston.log').read_text().count('released host capture') >= before_releases + 2:
                    break
                time.sleep(.05)
            self.assertGreaterEqual((ctxdir / 'weston.log').read_text().count(
                'released host capture'), before_releases + 2)


if __name__ == '__main__':
    unittest.main()
