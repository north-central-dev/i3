#!/usr/bin/python3 -I
"""Repeatable component selection, without disabling existing installations."""
import argparse
import importlib.util
import os
from pathlib import Path
import subprocess
import sys

BASE = Path(__file__).resolve().parent
COMPONENTS = ('in3g', 'in3t', 'docker', 'opencode', 'remote')


def select():
    print('in3 — install or update components. Skipped components stay installed.')
    chosen = []
    for name in COMPONENTS:
        default = name in ('in3g', 'in3t')
        answer = input(f'Install {name}? [{"Y/n" if default else "y/N"}]: ').strip().lower()
        if answer in ('y', 'yes') or (not answer and default):
            chosen.append(name)
    return chosen


def choose_desktop(args, in3):
    print('\nDesktop settings are optional. Enter keeps your existing desktop unchanged.')
    if args.configure_i3 is None:
        answer = input('Add the in3 shortcuts and watcher to host i3 (keep $mod)? [y/N]: ')
        if answer.strip().lower() in ('y', 'yes'):
            args.configure_i3 = True
    if args.template is None:
        print('New contexts: minimal (no host files), bundled (in3 layout), host (copy your i3 config).')
        args.template = input('Context template [keep current, initially minimal]: ').strip().lower() or None
    if args.template == 'host' and not args.import_assets:
        print('Copied files can contain private data. Review them before sharing with context users.')
        args.import_assets = input('Also import any of xresources,status,kitty,scripts,rofi? [none]: ').strip()
    if args.customize is None:
        print('\nOptional host changes (independent of in3 shortcuts):')
        for key, description in in3.CUSTOMIZATIONS.items():
            if args.configure_i3 is False and key not in in3.PERSONAL_DEFAULTS:
                continue
            print(f'  {key:12} {description}')
        if args.configure_i3 is not False:
            print('Except kitty and status, these edit host i3. Startup and key options replace the previous extras block.')
        args.customize = input('Comma-separated names [keep current, initially none]: ').strip() or None


def main():
    parser = argparse.ArgumentParser(description='Install in3g, in3t and integrations')
    parser.add_argument('--components', help='Choose from in3g,in3t,docker,opencode,remote; omit for interactive selection')
    parser.add_argument('--host-user')
    parser.add_argument('--skip-packages', action='store_true')
    spec = importlib.util.spec_from_file_location('in3', BASE / 'in3ception.py')
    in3 = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(in3)
    in3.desktop_arguments(parser)
    args = parser.parse_args()
    selected = args.components.split(',') if args.components else select()
    if not set(selected) <= set(COMPONENTS):
        parser.error('Invalid components')
    if os.geteuid() != 0:
        parser.error('Run via ./install.sh')
    host = in3.root_host(args)
    if 'in3g' in selected:
        if args.components is None:
            choose_desktop(args, in3)
        in3.install(args)
        in3.write('/usr/local/bin/in3g', '#!/bin/sh\nif [ "$#" -eq 0 ]; then set -- menu; fi\nexec /usr/local/bin/in3 "$@"\n', 0o755)
    if 'in3t' in selected:
        if not args.skip_packages:
            in3.install_packages(['tmux', 'neovim', 'sudo', 'util-linux'])
        import shutil
        if not shutil.which('tmux'):
            raise ValueError('Install tmux or omit --skip-packages')
        if not shutil.which('nvim'):
            raise ValueError('Install Neovim or omit --skip-packages')
        directory = in3.ETC / str(host.pw_uid)
        (directory / 'contexts').mkdir(parents=True, exist_ok=True)
        # Core registrations and administration remain compatible with in3g.
        in3.write(in3.COMMAND, (BASE / 'in3ception.py').read_text(), 0o755)
        in3.write('/usr/local/bin/in3t', (BASE / 'in3t.py').read_text(), 0o755)
        in3.write('/usr/local/share/in3/terminal.lua', (BASE / 'desktop/terminal.lua').read_text())
        in3.write('/usr/local/libexec/in3/terminal',
                  '#!/bin/sh\nexec /usr/bin/python3 -I /usr/local/bin/in3t _terminal "$@"\n', 0o755)
        in3.refresh_sudoers(host)
        print('in3t installed. Esc Esc: navigate; Space ?: help; F10: detach.')
    for name, directory in [('docker', 'docker-rootless'), ('opencode', 'opencode-system')]:
        if name in selected:
            # Existing installers target registered context users by default.
            in3.run(['/usr/bin/python3', '-I', BASE / directory / 'install.py'])
    if 'remote' in selected:
        command = ['/usr/bin/python3', '-I', BASE / 'remote-access/remote.py', 'prepare', '--host-user', host.pw_name]
        if args.skip_packages:
            command.append('--skip-packages')
        in3.run(command)
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (ValueError, OSError, subprocess.SubprocessError) as error:
        print(f'in3 install: {error}', file=sys.stderr)
        sys.exit(1)
