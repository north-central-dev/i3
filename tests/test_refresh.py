import importlib.util
import json
import os
from pathlib import Path
import shutil
import secrets
import re
import signal
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location('in3_refresh', ROOT / 'in3ception.py')
in3 = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(in3)
CONTEXT = dict(id='a', user='ctx-a', name='A', display=101, workspace=90,
               geometry='auto', color='#285577', key='2', browser='none', autostart=False,
               backend='weston', gpu='auto')
RANDR = '''Screen 0: current 4480 x 1600
eDP connected primary 2560x1600+0+0
   2560x1600 240.00*+ 60.00
HDMI connected 1920x1080+2560+0
   1920x1080 60.00*+ 144.00
DP disconnected
'''


class RefreshTests(unittest.TestCase):
    def test_refresh_validation(self):
        for value in ('auto', 10, 60, 144, 240, 600):
            in3.validate(dict(CONTEXT, refresh=value))
        for value in (0, 9, 601, True, False, 240.0, '240', None):
            with self.subTest(value=value), self.assertRaises(ValueError):
                in3.validate(dict(CONTEXT, refresh=value))
        self.assertEqual(in3.parse_refresh('240'), 240)
        self.assertEqual(in3.parse_refresh('auto'), 'auto')

    def test_auto_uses_workspace_monitor_not_primary_monitor(self):
        for output, expected in (('eDP', 240000), ('HDMI', 60000)):
            workspace = dict(name='90: A', output=output, focused=True)
            with self.subTest(output=output), \
                    patch.object(in3, 'host_workspaces', return_value=[workspace]), \
                    patch.object(in3, 'run', return_value=SimpleNamespace(stdout=RANDR)):
                self.assertEqual(in3.initial_refresh(CONTEXT), expected)

    def test_manual_refresh_cannot_exceed_active_host_rate(self):
        workspace = dict(name='90: A', output='HDMI', focused=True)
        with patch.object(in3, 'host_workspaces', return_value=[workspace]), \
                patch.object(in3, 'run', return_value=SimpleNamespace(stdout=RANDR)):
            with self.assertRaisesRegex(ValueError, 'host monitor runs at 60'):
                in3.initial_refresh(dict(CONTEXT, refresh=240))
            self.assertEqual(in3.initial_refresh(dict(CONTEXT, refresh=30)), 30000)

    def test_background_new_workspace_uses_focused_monitor(self):
        with patch.object(in3, 'host_workspaces', return_value=[
                dict(name='1: HOST', output='HDMI', focused=True)]), \
                patch.object(in3, 'run', return_value=SimpleNamespace(stdout=RANDR)):
            self.assertEqual(in3.initial_refresh(CONTEXT), 60000)

    def test_live_manual_clock_is_capped_on_battery(self):
        with patch.object(in3, 'host_workspaces', return_value=[
                dict(name='90: A', output='HDMI', focused=True)]), \
                patch.object(in3, 'run', return_value=SimpleNamespace(stdout=RANDR)):
            self.assertEqual(in3.initial_refresh(dict(CONTEXT, refresh=240), live=True), 60000)

    def test_hidden_context_drops_to_the_module_floor(self):
        workspace = dict(name='90: A', output='eDP', visible=False, focused=False)
        with patch.object(in3, 'host_workspaces', return_value=[workspace]), \
                patch.object(in3, 'run', return_value=SimpleNamespace(stdout=RANDR)):
            self.assertEqual(in3.initial_refresh(CONTEXT, live=True), in3.HIDDEN_REFRESH_MHZ)
            self.assertEqual(in3.initial_refresh(dict(CONTEXT, refresh=240), live=True),
                             in3.HIDDEN_REFRESH_MHZ)

    def test_visible_context_keeps_auto_and_manual_clock(self):
        workspace = dict(name='90: A', output='eDP', visible=True, focused=True)
        with patch.object(in3, 'host_workspaces', return_value=[workspace]), \
                patch.object(in3, 'run', return_value=SimpleNamespace(stdout=RANDR)):
            self.assertEqual(in3.initial_refresh(CONTEXT, live=True), 240000)
            self.assertEqual(in3.initial_refresh(dict(CONTEXT, refresh=30), live=True), 30000)

    def test_hidden_context_requests_the_floor_from_the_compositor(self):
        workspace = dict(name='90: A', output='eDP', visible=False, focused=False)
        with tempfile.TemporaryDirectory() as temp, \
                patch.object(in3, 'host_workspaces', return_value=[workspace]), \
                patch.object(in3, 'run', return_value=SimpleNamespace(stdout=RANDR)):
            directory = Path(temp)
            (directory / 'refresh-mhz').write_text('240000\n')
            (directory / 'refresh-applied').write_text('240000\n')
            (directory / 'xephyr.json').write_text(json.dumps(dict(pid=123, refresh_mhz=240000)))
            in3.sync_gpu_refresh(CONTEXT, directory)
            self.assertEqual((directory / 'refresh-mhz').read_text(),
                             f'{in3.HIDDEN_REFRESH_MHZ}\n')

    def test_startup_ignores_visibility_so_the_initial_mode_is_kept(self):
        workspace = dict(name='90: A', output='eDP', visible=False, focused=False)
        with patch.object(in3, 'host_workspaces', return_value=[workspace]), \
                patch.object(in3, 'run', return_value=SimpleNamespace(stdout=RANDR)):
            self.assertEqual(in3.initial_refresh(CONTEXT), 240000)
            self.assertEqual(in3.initial_refresh(dict(CONTEXT, refresh=60)), 60000)

    def test_graphics_suspend_resume_waits_for_ack_and_preserves_process_metadata(self):
        workspace = dict(name='90: A', output='eDP', visible=False, focused=False)
        with tempfile.TemporaryDirectory() as temp, \
                patch.object(in3, 'host_workspaces', return_value=[workspace]), \
                patch.object(in3, 'run', return_value=SimpleNamespace(stdout=RANDR)):
            directory = Path(temp)
            (directory / 'refresh-mhz').write_text('10000\n')
            (directory / 'refresh-applied').write_text('10000\n')
            (directory / 'render-state').write_text('1\n')
            (directory / 'render-applied').write_text('1\n')
            state = directory / 'xephyr.json'
            state.write_text(json.dumps(dict(pid=123, refresh_mhz=10000)))
            in3.sync_gpu_refresh(CONTEXT, directory)
            self.assertEqual((directory / 'render-state').read_text(), '0\n')
            self.assertFalse(json.loads(state.read_text())['graphics_suspended'])
            (directory / 'render-applied').write_text('0\n')
            in3.sync_gpu_refresh(CONTEXT, directory)
            self.assertTrue(json.loads(state.read_text())['graphics_suspended'])
            # Visible on a second monitor, without focus: resume anyway.
            workspace['visible'] = True
            in3.sync_gpu_refresh(CONTEXT, directory)
            self.assertEqual((directory / 'render-state').read_text(), '1\n')
            self.assertTrue(json.loads(state.read_text())['graphics_suspended'])
            (directory / 'render-applied').write_text('1\n')
            in3.sync_gpu_refresh(CONTEXT, directory)
            self.assertFalse(json.loads(state.read_text())['graphics_suspended'])
            self.assertEqual(json.loads(state.read_text())['pid'], 123)

    def test_unknown_workspace_does_not_suspend_graphics(self):
        with tempfile.TemporaryDirectory() as temp, \
                patch.object(in3, 'host_workspaces', return_value=[]), \
                patch.object(in3, 'initial_refresh', return_value=60000):
            directory = Path(temp)
            (directory / 'refresh-mhz').write_text('60000\n')
            (directory / 'refresh-applied').write_text('60000\n')
            (directory / 'render-state').write_text('0\n')
            in3.sync_gpu_refresh(CONTEXT, directory)
            self.assertEqual((directory / 'render-state').read_text(), '1\n')

    def test_clock_metadata_waits_for_compositor_ack(self):
        with tempfile.TemporaryDirectory() as temp, \
                patch.object(in3, 'initial_refresh', return_value=60000):
            directory = Path(temp)
            (directory / 'refresh-mhz').write_text('240000\n')
            (directory / 'refresh-applied').write_text('240000\n')
            state = directory / 'xephyr.json'
            state.write_text(json.dumps(dict(pid=123, refresh_mhz=240000)))
            in3.sync_gpu_refresh(CONTEXT, directory)
            self.assertEqual((directory / 'refresh-mhz').read_text(), '60000\n')
            self.assertEqual(json.loads(state.read_text())['refresh_mhz'], 240000)
            (directory / 'refresh-applied').write_text('60000\n')
            in3.sync_gpu_refresh(CONTEXT, directory)
            self.assertEqual(json.loads(state.read_text()), dict(pid=123, refresh_mhz=60000))

    def test_same_resolution_at_wrong_hz_is_not_considered_synchronized(self):
        with tempfile.TemporaryDirectory() as temp, \
                patch.object(in3, 'runtime', return_value=Path(temp)), \
                patch.object(in3.subprocess, 'run', return_value=SimpleNamespace(
                    returncode=0, stdout='XWAYLAND0 connected 1280x800+0+0\n   1280x800 59.99*\n',
                    stderr='')) as run:
            directory = Path(temp) / 'a'
            directory.mkdir()
            (directory / 'Xauthority').touch()
            (directory / 'xephyr.json').write_text(json.dumps(dict(refresh_mhz=240000)))
            in3.sync_context_monitor(CONTEXT, dict(window_rect=dict(width=1280, height=800)))
            commands = [call.args[0] for call in run.call_args_list]
            self.assertIn(['xrandr', '--output', 'XWAYLAND0', '--mode', 'in3-a-1280x800-240000'], commands)

    def test_module_is_pinned_to_weston_version(self):
        with tempfile.TemporaryDirectory() as temp, \
                patch.object(in3, 'RESOURCES', Path(temp)), \
                patch.object(in3, 'weston_version', return_value='15.0.1'):
            module = Path(temp) / 'weston-refresh-15.so'
            module.touch()
            metadata = module.with_suffix('.version')
            metadata.write_text('15.0.1\n')
            self.assertEqual(in3.refresh_module(), module)
            metadata.write_text('15.0.0\n')
            with self.assertRaisesRegex(ValueError, 'run ./install.sh again'):
                in3.refresh_module()
            self.assertIsNone(in3.refresh_module(required=False))

    def test_installer_builds_private_tools_and_records_abi(self):
        def run(command, **kwargs):
            if command[:2] == ['weston', '--version']:
                return SimpleNamespace(stdout='weston 15.0.1\n')
            if command[:2] == ['pkg-config', '--modversion']:
                return SimpleNamespace(stdout='15.0.1\n')
            if command[0] == 'pkg-config':
                return SimpleNamespace(stdout='-I/sdk -lweston-15\n')
            if command[0] == 'cc':
                Path(command[command.index('-o') + 1]).write_bytes(b'compiled tool')
                return SimpleNamespace(returncode=0)
            self.fail('Unexpected command: ' + str(command))
        with tempfile.TemporaryDirectory() as temp, \
                patch.object(in3, 'RESOURCES', Path(temp)), \
                patch.object(in3, 'run', side_effect=run) as commands:
            in3.install_native_tools(ROOT / 'in3ception.py')
            module = Path(temp) / 'weston-refresh-15.so'
            self.assertTrue(module.is_file())
            self.assertEqual(module.with_suffix('.version').read_text(), '15.0.1\n')
            self.assertTrue((Path(temp) / 'present-rate').is_file())
            self.assertEqual(module.stat().st_mode & 0o777, 0o755)
            self.assertFalse(list(Path(temp).glob('native-build-*')))
            self.assertTrue(any(call.args[0] == ['pkg-config', '--cflags', '--libs',
                                                 'xcb-present', 'xcb']
                                for call in commands.call_args_list))

    @unittest.skipUnless(shutil.which('cc') and shutil.which('pkg-config')
                         and shutil.which('weston'), 'Requires native toolchain')
    def test_real_installer_native_compilation(self):
        version = in3.weston_version()
        library = 'libweston-' + version.split('.')[0]
        dependencies = subprocess.run(['pkg-config', '--exists', library, 'xcb-present', 'xcb'])
        if dependencies.returncode:
            self.skipTest('Requires installed libweston and xcb SDKs')
        with tempfile.TemporaryDirectory() as temp, \
                patch.object(in3, 'RESOURCES', Path(temp)):
            in3.install_native_tools(ROOT / 'in3ception.py')
            self.assertTrue(in3.refresh_module().is_file())
            self.assertTrue(in3.root_shell_module().is_file())
            self.assertEqual(subprocess.run([str(Path(temp) / 'present-rate')]).returncode, 2)

    def test_installer_rejects_mismatched_headers(self):
        with patch.object(in3, 'weston_version', return_value='15.0.1'), \
                patch.object(in3, 'run', return_value=SimpleNamespace(stdout='15.0.0\n')):
            with self.assertRaisesRegex(ValueError, 'do not match'):
                in3.install_native_tools(ROOT / 'in3ception.py')

    def test_gpu_resize_uses_selected_clock(self):
        with tempfile.TemporaryDirectory() as temp, \
                patch.object(in3, 'runtime', return_value=Path(temp)), \
                patch.object(in3.subprocess, 'run', return_value=SimpleNamespace(
                    returncode=0, stdout='XWAYLAND0 connected 1280x800+0+0\n   1280x800 240.00*\n',
                    stderr='')) as run:
            directory = Path(temp) / 'a'
            directory.mkdir()
            (directory / 'Xauthority').touch()
            (directory / 'xephyr.json').write_text(json.dumps(dict(refresh_mhz=240000)))
            in3.sync_context_monitor(CONTEXT, dict(window_rect=dict(width=1100, height=700)))
            newmode = next(call.args[0] for call in run.call_args_list if '--newmode' in call.args[0])
        self.assertAlmostEqual(float(newmode[3]), 1132 * 712 * 240 / 1000000, places=5)

    @patch.object(in3, 'UBUNTU', False)
    def test_graphical_form_saves_refresh_option(self):
        actions = iter(['GPU refresh rate (Hz)', 'Save'])
        def dialog(label, choices=None, **kwargs):
            if label == 'GPU refresh rate (Hz)':
                return '240'
            selected = next(actions)
            return next(index for index, row in enumerate(choices) if row.startswith(selected))
        with patch.object(in3, 'contexts', return_value=[CONTEXT]), \
                patch.object(in3, 'dialog', side_effect=dialog):
            payload = in3.graph_form(CONTEXT)
        self.assertEqual(payload['context']['refresh'], 240)

    def test_cli_accepts_auto_and_numeric_refresh(self):
        for value, expected in (('auto', 'auto'), ('240', 240)):
            with patch.object(in3.sys, 'argv', ['in3', 'add', 'gaming', '--backend', 'weston',
                                               '--refresh', value]), \
                    patch.object(in3, 'add') as add:
                self.assertEqual(in3.main(), 0)
            self.assertEqual(add.call_args.args[0].refresh, expected)

    def test_fps_reports_present_completions(self):
        tree = dict(window=123, window_properties={'class': 'In3GPU', 'instance': 'in3-a'})
        measurement = dict(present_fps=239.05, host_hz=239.55, msc_per_frame=1.002, skipped=0)
        with tempfile.TemporaryDirectory() as temp, \
                patch.object(in3, 'RESOURCES', Path(temp)), \
                patch.object(in3, 'context_for', return_value=CONTEXT), \
                patch.object(in3, 'host_tree', return_value=tree), \
                patch.object(in3, 'run', return_value=SimpleNamespace(stdout=json.dumps(measurement))) as run:
            (Path(temp) / 'present-rate').touch()
            in3.fps(SimpleNamespace(context='a', seconds=10))
        self.assertEqual(run.call_args.args[0][1:], ['123', '10'])

    @unittest.skipUnless(shutil.which('cc') and Path('/usr/include/xcb/present.h').exists(),
                         'Requires compiler and xcb headers')
    def test_present_observer_compiles_and_validates_arguments(self):
        with tempfile.TemporaryDirectory() as temp:
            program = Path(temp) / 'present-rate'
            subprocess.run(['cc', '-Wall', '-Wextra', '-Werror',
                            str(ROOT / 'desktop/present-rate.c'), '-o', str(program),
                            '-lxcb-present', '-lxcb'], check=True)
            for args in ([], ['0', '10'], ['123', '0'], ['123', '61'], ['123', 'abc']):
                self.assertEqual(subprocess.run([str(program), *args]).returncode, 2)

    @unittest.skipUnless(os.environ.get('IN3_GPU_PERF_TEST') == '1',
                         'Opt-in live high-refresh integration test')
    def test_native_module_drives_real_xorg_presentations(self):
        # Optional developer override lets us test downloaded, extracted SDK
        # headers without installing packages or changing the system Weston.
        headers = os.environ.get('IN3_WESTON_TEST_HEADERS')
        version = in3.weston_version()
        major = version.split('.')[0]
        if headers:
            include = Path(headers) / 'usr/include'
            cflags = [f'-I{include}', f'-I{include / ("libweston-" + major)}',
                      f'-I{include / "pixman-1"}']
        else:
            import shlex
            flags = subprocess.run(['pkg-config', '--cflags', 'libweston-' + major],
                                   capture_output=True, text=True)
            if flags.returncode:
                self.skipTest('Requires libweston SDK headers')
            cflags = shlex.split(flags.stdout)
        with tempfile.TemporaryDirectory(dir=os.environ['XDG_RUNTIME_DIR']) as temp:
            base = Path(temp)
            module = base / ('weston-refresh-' + major + '.so')
            subprocess.run(['cc', '-O2', '-Wall', '-Wextra', '-shared', '-fPIC',
                            *cflags, str(ROOT / 'desktop/weston-refresh.c'), '-o', str(module)], check=True)
            module.with_suffix('.version').write_text(version + '\n')
            shell = base / ('weston-root-' + major + '-shell.so')
            subprocess.run(['cc', '-O2', '-Wall', '-Wextra', '-shared', '-fPIC',
                            *cflags, str(ROOT / 'desktop/weston-root-shell.c'), '-o', str(shell)], check=True)
            shell.with_suffix('.version').write_text(version + '\n')
            observer = base / 'present-rate'
            subprocess.run(['cc', '-O2', str(ROOT / 'desktop/present-rate.c'),
                            '-o', str(observer), '-lxcb-present', '-lxcb'], check=True)
            display = next(number for number in range(59900, 59800, -1)
                           if not Path(f'/tmp/.X11-unix/X{number}').exists()
                           and not Path(f'/tmp/.X{number}-lock').exists())
            ctx = dict(CONTEXT, id='hz-test', name='HZ TEST', geometry='1280x800', display=display)
            directory = base / 'in3ception' / ctx['id']
            directory.mkdir(parents=True)
            (base / 'desired-hz').write_text('240000')
            auth = directory / 'Xauthority'
            auth.touch(mode=0o600)
            subprocess.run(['xauth', '-f', str(auth), 'add', f':{display}', '.',
                            secrets.token_hex(16)], check=True)
            script = '''import importlib.util, json, sys
from pathlib import Path
from types import SimpleNamespace
spec = importlib.util.spec_from_file_location('in3', sys.argv[1])
m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
ctx = json.loads(sys.argv[2]); m.RESOURCES = Path(sys.argv[3])
m.context_for = lambda uid, name: ctx
m.initial_refresh = lambda ctx, live=False: int((m.RESOURCES / 'desired-hz').read_text())
m.service_active = lambda uid, name: False
m.helper = lambda *args: None
m.gpu_server(SimpleNamespace(context=ctx['id'], geometry=ctx['geometry'], refresh_mhz=240000))
'''
            processes = []
            previous_workspace = next(ws['name'] for ws in in3.host_workspaces() if ws['focused'])
            with (base / 'supervisor.log').open('w') as log:
                try:
                    server = subprocess.Popen(['/usr/bin/python3', '-I', '-c', script,
                                               str(ROOT / 'in3ception.py'), json.dumps(ctx), temp],
                                              env=dict(os.environ, XDG_RUNTIME_DIR=temp),
                                              stdout=log, stderr=log, start_new_session=True)
                    processes.append(server)
                    env = dict(os.environ, DISPLAY=f':{display}', XAUTHORITY=str(auth),
                               __NV_PRIME_RENDER_OFFLOAD='1', __GLX_VENDOR_LIBRARY_NAME='nvidia')
                    self.assertTrue(in3.wait_for_probe(['xdpyinfo'], env,
                                                      lambda: server.poll() is None,
                                                      'High-refresh backend failed', timeout=20))
                    text = (directory / 'weston.log').read_text()
                    self.assertIn('scheduler and mode set to 240.000 Hz', text)
                    xid = re.search(r'window id (\d+)', text)[1]
                    workspace = f'in3-perf-test-{display}'
                    subprocess.run(['i3-msg', f'[id={xid}] move container to workspace "{workspace}"; '
                                    f'workspace --no-auto-back-and-forth "{workspace}"'],
                                   check=True, capture_output=True)
                    # Benchmark at an explicit, matching resolution. Fullscreen
                    # host mapping can override 1280x800 with the whole panel;
                    # cross-GPU copies at native resolution are a separate load.
                    subprocess.run(['i3-msg', f'[id={xid}] fullscreen disable, floating enable, '
                                    'border pixel 0, resize set 1280 px 800 px, focus'],
                                   check=True, capture_output=True)
                    (directory / 'xephyr.json').write_text(json.dumps(dict(refresh_mhz=240000)))
                    with patch.object(in3, 'runtime', return_value=base / 'in3ception'):
                        in3.sync_context_monitor(ctx, dict(window_rect=dict(width=1280, height=800)))
                    self.assertTrue(in3.wait_for_probe(
                        ['xrandr', '--current'], env, lambda: server.poll() is None,
                        'Matching benchmark geometry failed', timeout=5,
                        ready_output=lambda output: 'current 1280 x 800' in output))
                    gears = subprocess.Popen(['glxgears'], env=env, stdout=log, stderr=log,
                                             start_new_session=True)
                    processes.append(gears)
                    measurement = subprocess.run([str(observer), xid, '4'],
                                                 capture_output=True, text=True, check=True, timeout=10)
                    result = json.loads(measurement.stdout)
                    print('Live NVIDIA 1280x800 high-refresh Present measurement:', result)
                    self.assertGreater(result['present_fps'], 200)
                    self.assertLess(result['msc_per_frame'], 1.2)
                    import time
                    (base / 'desired-hz').write_text('60000')
                    deadline = time.monotonic() + 5
                    while time.monotonic() < deadline:
                        if (directory / 'refresh-applied').read_text().strip() == '60000':
                            break
                        time.sleep(.1)
                    self.assertEqual((directory / 'refresh-applied').read_text().strip(), '60000')
                    measurement = subprocess.run([str(observer), xid, '4'],
                                                 capture_output=True, text=True, check=True, timeout=10)
                    result = json.loads(measurement.stdout)
                    print('Live NVIDIA 60 Hz Present measurement:', result)
                    self.assertGreater(result['present_fps'], 45)
                    self.assertLess(result['present_fps'], 75)
                except Exception:
                    print((base / 'supervisor.log').read_text())
                    for filename in ('weston.log', 'xwayland.log'):
                        if (directory / filename).exists():
                            print((directory / filename).read_text())
                    raise
                finally:
                    for process in reversed(processes):
                        if process.poll() is None:
                            os.killpg(process.pid, signal.SIGTERM)
                        try:
                            process.wait(timeout=10)
                        except subprocess.TimeoutExpired:
                            os.killpg(process.pid, signal.SIGKILL)
                            process.wait()
                    in3.i3_message('workspace --no-auto-back-and-forth ' + in3.quoted(previous_workspace))


if __name__ == '__main__':
    unittest.main()
