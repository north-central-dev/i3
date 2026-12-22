#!/usr/bin/python3
"""Disposable Weston/rootful Xwayland experiment; does not modify in3 sessions."""
import argparse
import json
import os
from pathlib import Path
import pwd
import secrets
import select
import signal
import subprocess
import sys
import tempfile
import time


def stop(process):
    if process.poll() is None:
        os.killpg(process.pid, signal.SIGTERM)
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGKILL)
            process.wait()


def client():
    user = pwd.getpwuid(os.getuid())
    if user.pw_name != 'ctx-steam':
        raise RuntimeError('Run the client as ctx-steam.')
    # sudo -H changes HOME, not cwd; i3 must not inherit the private host home.
    os.chdir(user.pw_dir)
    settings = json.load(sys.stdin)
    runtime = Path(f'/run/user/{os.getuid()}')
    with tempfile.TemporaryDirectory(prefix='in3-gpu-test-', dir=runtime) as directory:
        directory = Path(directory)
        auth = directory / 'Xauthority'
        auth.touch(mode=0o600)
        subprocess.run(['xauth', '-q', '-f', str(auth)],
                       input=f'add {settings["display"]} . {settings["cookie"]}\n', text=True, check=True)
        env = dict(os.environ, DISPLAY=settings['display'], XAUTHORITY=str(auth),
                   XDG_RUNTIME_DIR=str(runtime),
                   __NV_PRIME_RENDER_OFFLOAD='1', __GLX_VENDOR_LIBRARY_NAME='nvidia',
                   __VK_LAYER_NV_optimus='NVIDIA_only')
        for name in ('I3SOCK', 'SWAYSOCK', 'WAYLAND_DISPLAY', 'WAYLAND_SOCKET',
                     'DBUS_SESSION_BUS_ADDRESS', 'SESSION_MANAGER'):
            env.pop(name, None)
        result = subprocess.run(['glxinfo', '-B'], env=env, check=True,
                                capture_output=True, text=True, timeout=20)
        print(result.stdout, flush=True)
        if 'OpenGL renderer string: NVIDIA' not in result.stdout:
            raise RuntimeError('OpenGL did not select NVIDIA. Session cancelled.')
        subprocess.run(['vulkaninfo', '--summary'], env=env, check=True, timeout=30)
        config = directory / 'i3.config'
        config.write_text('''font pango:monospace 12
set $mod Mod1
bindsym $mod+Return exec xterm
bindsym $mod+Shift+q kill
bindsym $mod+f fullscreen toggle
bindsym $mod+1 workspace 1
bindsym $mod+2 workspace 2
bindsym $mod+Shift+e exit
exec --no-startup-id xterm -title "STEAM GPU TEST — NVIDIA"
''')
        print('Experimental session ready. Ctrl+C in the launcher closes only this test.',
              flush=True)
        process = subprocess.Popen(['dbus-run-session', '--', 'i3', '-c', str(config)],
                                   env=env, start_new_session=True)
        try:
            process.wait()
        finally:
            stop(process)


def host():
    if os.getuid() == 0:
        raise RuntimeError('Run from a host terminal without sudo.')
    # Authenticate before starting any windows. sudo prompts on the host terminal.
    subprocess.run(['sudo', '-v'], check=True)
    runtime = Path(os.environ['XDG_RUNTIME_DIR'])
    processes = []
    readfd = None
    with tempfile.TemporaryDirectory(prefix='in3-steam-gpu-', dir=runtime) as directory:
        directory = Path(directory)
        print(f'Logs temporales: {directory}', flush=True)
        socket_name = f'in3-steam-gpu-{os.getpid()}'
        cookie = secrets.token_hex(16)
        auth = directory / 'Xauthority'
        auth.touch(mode=0o600)
        # The server reads the cookie before -displayfd chooses a free display.
        subprocess.run(['xauth', '-q', '-f', str(auth)], input=f'add :199 . {cookie}\n',
                       text=True, check=True)
        env = os.environ.copy()
        for name in ('WAYLAND_DISPLAY', 'WAYLAND_SOCKET', 'I3SOCK', 'SWAYSOCK',
                     '__NV_PRIME_RENDER_OFFLOAD', '__GLX_VENDOR_LIBRARY_NAME',
                     '__VK_LAYER_NV_optimus'):
            env.pop(name, None)
        with (directory / 'weston.stdout').open('w') as weston_log, \
                (directory / 'xwayland.log').open('w') as xwayland_log:
            try:
                weston = subprocess.Popen([
                    'weston', '--backend=x11', '--renderer=gl', '--no-config',
                    '--shell=kiosk', f'--socket={socket_name}', '--width=1280',
                    '--height=800', '--idle-time=0',
                    f'--log={directory / "weston.log"}'],
                    env=env, stdout=weston_log, stderr=weston_log,
                    start_new_session=True)
                processes.append(weston)
                deadline = time.monotonic() + 15
                while not (runtime / socket_name).exists():
                    if weston.poll() is not None or time.monotonic() > deadline:
                        raise RuntimeError('Weston failed to start.')
                    time.sleep(0.1)
                readfd, writefd = os.pipe()
                try:
                    xwayland = subprocess.Popen([
                        'Xwayland', '-displayfd', str(writefd), '-auth', str(auth),
                        '-nolisten', 'tcp', '-geometry', '1280x800', '-noreset'],
                        env=dict(env, WAYLAND_DISPLAY=socket_name),
                        pass_fds=(writefd,), stdout=xwayland_log,
                        stderr=xwayland_log, start_new_session=True)
                    processes.append(xwayland)
                finally:
                    os.close(writefd)
                if not select.select([readfd], [], [], 15)[0]:
                    raise RuntimeError('Xwayland failed to start.')
                number = os.read(readfd, 32).decode().strip()
                if not number.isdigit():
                    raise RuntimeError('Xwayland returned an invalid display.')
                display = ':' + number
                print(f'Experimental display: {display}; current STEAM session unchanged.', flush=True)
                # Only this nested display cookie reaches ctx-steam, never host auth.
                subprocess.run([
                    'sudo', '-u', 'ctx-steam', '-H', '/usr/bin/python3', '-I',
                    '-c', Path(__file__).read_text(), '--client'],
                    input=json.dumps(dict(display=display, cookie=cookie)),
                    text=True, check=True)
            except Exception:
                for name in ('weston.log', 'weston.stdout', 'xwayland.log'):
                    path = directory / name
                    if path.exists():
                        print(f'\n{name}:\n{path.read_text()}', flush=True)
                raise
            finally:
                for process in reversed(processes):
                    stop(process)
                if readfd is not None:
                    os.close(readfd)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--client', action='store_true', help=argparse.SUPPRESS)
    args = parser.parse_args()
    try:
        client() if args.client else host()
    except KeyboardInterrupt:
        pass
