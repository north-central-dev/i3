import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch


SPEC = importlib.util.spec_from_file_location(
    'steam_gpu_test', Path(__file__).resolve().parents[1] / 'desktop/steam-gpu-test.py')
gpu_test = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(gpu_test)


class SteamGpuTest(unittest.TestCase):
    def test_client_leaves_private_host_directory(self):
        user = SimpleNamespace(pw_name='ctx-steam', pw_dir='/home/ctx-steam')
        with patch.object(gpu_test.pwd, 'getpwuid', return_value=user), \
                patch.object(gpu_test.os, 'chdir') as chdir, \
                patch.object(gpu_test.json, 'load', side_effect=RuntimeError('stop')):
            with self.assertRaisesRegex(RuntimeError, 'stop'):
                gpu_test.client()
        chdir.assert_called_once_with('/home/ctx-steam')

    @unittest.skipUnless(os.environ.get('DISPLAY') and os.environ.get('XDG_RUNTIME_DIR')
                         and all(shutil.which(tool) for tool in ('weston', 'Xwayland',
                                                                'glxinfo', 'xauth')),
                         'Requires an X11 desktop and Weston/Xwayland')
    def test_host_backend_opengl(self):
        """Exercise real backend startup/cleanup without sudo or changing users."""
        real_run = subprocess.run
        probes = []

        def run(args, **kwargs):
            if args == ['sudo', '-v']:
                return subprocess.CompletedProcess(args, 0)
            if args[:3] == ['sudo', '-u', 'ctx-steam']:
                settings = json.loads(kwargs['input'])
                with tempfile.TemporaryDirectory() as directory:
                    auth = Path(directory) / 'Xauthority'
                    auth.touch(mode=0o600)
                    real_run(['xauth', '-f', str(auth), 'add', settings['display'], '.',
                              settings['cookie']], check=True)
                    env = dict(os.environ, DISPLAY=settings['display'],
                               XAUTHORITY=str(auth))
                    result = real_run(['glxinfo', '-B'], env=env, capture_output=True,
                                      text=True, check=True, timeout=20)
                    self.assertIn('OpenGL renderer string:', result.stdout)
                    probes.append(settings['display'])
                return subprocess.CompletedProcess(args, 0)
            return real_run(args, **kwargs)

        with patch.object(gpu_test.subprocess, 'run', side_effect=run):
            gpu_test.host()
        self.assertEqual(len(probes), 1)
        self.assertFalse(Path('/tmp/.X11-unix/X' + probes[0][1:]).exists())


if __name__ == '__main__':
    unittest.main()
