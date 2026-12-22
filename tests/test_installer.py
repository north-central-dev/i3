import importlib.util
import io
import json
from pathlib import Path
import shutil
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]


def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / (name + '.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


in3 = load('in3ception')
installer = load('installer')


def options(**kwargs):
    defaults = dict(configure_i3=None, template=None, import_assets=None, customize=None)
    return SimpleNamespace(**{**defaults, **kwargs})


class DesktopChoices(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.home = self.base / 'home'
        self.home.mkdir()
        self.host = SimpleNamespace(pw_uid=1000, pw_name='host', pw_dir=str(self.home))
        self.enterContext(patch.object(in3, 'ETC', self.base / 'etc'))
        self.enterContext(patch.object(in3, 'RESOURCES', self.base / 'resources'))
        self.directory = in3.ETC / '1000'
        self.directory.mkdir(parents=True)

    def install(self, args):
        in3.configure_desktop(self.host, ROOT / 'in3ception.py', args, *in3.desktop_options(args))

    def test_enter_keeps_host_untouched_on_install_and_update(self):
        args = options()
        with patch('builtins.input', return_value=''), patch('sys.stdout', io.StringIO()):
            installer.choose_desktop(args, in3)
        with patch.object(in3, 'run') as run, patch.object(in3, 'current_i3') as config:
            self.install(args)
            self.assertEqual(list(self.home.iterdir()), [])
            template = self.directory / 'template.json'
            self.assertEqual(json.loads(template.read_text()), in3.minimal_template())
            self.assertEqual(template.stat().st_mode & 0o777, 0o600)
            for path in (template, self.directory / 'host.conf'):
                path.write_text('kept')
            self.install(options())
            self.assertEqual(template.read_text(), 'kept')
            self.assertEqual((self.directory / 'host.conf').read_text(), 'kept')
            run.assert_not_called()
            config.assert_not_called()

    def test_redshift_only_does_not_enable_shortcuts_or_replace_modifier(self):
        args = options()
        with patch('builtins.input', side_effect=['n', '', 'redshift']), patch('sys.stdout', io.StringIO()):
            installer.choose_desktop(args, in3)
        with patch.object(in3, 'integrate_i3') as integrate:
            self.install(args)
            integrate.assert_called_once_with(self.host, False, ['redshift'])
        original = 'set $mod Mod4\nbindsym $mod+Return exec xterm\n'
        changed = in3.prepare_host_config(original, 1000, False, ['redshift'])
        self.assertTrue(changed.startswith(original))
        self.assertIn('exec --no-startup-id redshift', changed)
        for setting in ('host.conf', 'Mod1', 'gsettings', 'kitty', 'setxkbmap', 'polkit'):
            self.assertNotIn(setting, changed)
        self.assertEqual(changed, in3.prepare_host_config(changed, 1000, False, ['redshift']))
        self.assertEqual(original, in3.prepare_host_config(changed, 1000, False, []))

    def test_navigation_only_appends_include_even_without_mod_variable(self):
        for original in ('set $mod Mod4\n', 'font pango:monospace 10\n'):
            changed = in3.prepare_host_config(original, 1000)
            self.assertEqual(changed, original + 'include /etc/in3ception/1000/host.conf\n')
        self.assertIn('set $mod Mod1', in3.prepare_host_config('set $mod Mod4\n', 1000, False, ['alt']))

    def test_conflicts_and_typos_are_rejected_before_installation(self):
        for args in (options(customize='redshit'), options(template='host', import_assets='everything'),
                     options(configure_i3=False, customize='redshift'), options(import_assets='kitty')):
            with self.assertRaises(ValueError):
                self.install(args)
        self.assertEqual(list(self.directory.iterdir()), [])

    def test_import_only_reads_selected_assets(self):
        i3 = self.home / '.config/i3'
        i3.mkdir(parents=True)
        (i3 / 'config').write_text('set $mod Mod4\n')
        (i3 / 'private.sh').write_text('private')
        (self.home / '.Xresources').write_text('Xft.dpi: 120')
        (i3 / 'linked.sh').symlink_to(self.home / '.Xresources')
        with patch.object(in3.pwd, 'getpwuid', return_value=self.host):
            for chosen, expected in [('', {}), ('xresources', {'.Xresources': 'Xft.dpi: 120'}),
                                     ('scripts', {'.config/i3/private.sh': 'private'})]:
                with patch('sys.stdout', io.StringIO()) as output:
                    in3.snapshot(options(import_assets=chosen))
                    self.assertEqual(json.loads(output.getvalue())['assets'], expected)

    def test_kitty_keeps_existing_config(self):
        path = self.home / '.config/kitty/kitty.conf'
        path.parent.mkdir(parents=True)
        path.write_text('custom')
        payload = dict(assets={'.config/kitty/kitty.conf': 'new'}, overwrite=False)
        with patch.object(in3.pwd, 'getpwuid', return_value=self.host), \
                patch('sys.stdin', io.StringIO(json.dumps(payload))):
            in3.install_assets(None)
        self.assertEqual(path.read_text(), 'custom')

    def test_status_respects_legacy_file_without_touching_i3(self):
        (self.home / '.i3status.conf').write_text('custom')
        with patch.object(in3, 'run') as run:
            self.install(options(configure_i3=False, customize='status'))
            run.assert_not_called()

    def test_menu_reloads_when_navigation_is_active(self):
        with patch.object(in3, 'run', return_value=SimpleNamespace(stdout='["default","in3-session"]')), \
                patch.object(in3, 'i3_message') as message:
            in3.reload_navigation()
            message.assert_called_once_with('reload')

    @unittest.skipUnless(shutil.which('i3'), 'Requires i3')
    def test_real_i3_parses_templates_and_extras(self):
        path = self.base / 'config'
        ctx = dict(name='WORK', color='#123456', browser='none')
        for choice in ('minimal', 'bundled'):
            self.install(options(template=choice))
            template = json.loads((self.directory / 'template.json').read_text())
            path.write_text(in3.adapted_inner_config(ctx, template))
            in3.validate_i3_config(path)
        path.write_text(in3.prepare_host_config('set $mod Mod4\nfont pango:monospace 10\n',
                                               1000, False, list(in3.CUSTOMIZATIONS)))
        in3.validate_i3_config(path)
