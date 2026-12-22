#!/usr/bin/env python3
"""Configure separate rootless Docker services for registered context users (Fedora and Ubuntu)."""
import argparse
import json
import os
import platform
from pathlib import Path
import pwd
import shutil
import subprocess
import sys

CONTEXTS = Path('/etc/in3ception')
STORAGE_TOOL = Path('/usr/local/bin/in3-docker-storage')
PACKAGES = ('shadow-utils', 'slirp4netns', 'fuse-overlayfs', 'iptables')


def validate_subids(account, path):
    entries = [line.split(':') for line in path.read_text().splitlines() if line.strip()]
    if not any(len(entry) == 3 and entry[0] in (account.pw_name, str(account.pw_uid))
               and int(entry[2]) >= 65536 for entry in entries):
        raise ValueError(f'{account.pw_name}: missing 65536 subordinate IDs in {path}. '
                         'Assign a non-overlapping range first.')


def apply_user():
    if os.geteuid() == 0:
        raise ValueError('The rootless helper cannot run as root.')
    prepare_storage()
    # --force only allows coexistence with the host daemon; it does not stop it.
    subprocess.run(['dockerd-rootless-setuptool.sh', 'install', '--force'], check=True)
    subprocess.run(['systemctl', '--user', 'enable', '--now', 'docker.service'], check=True)
    subprocess.run(['docker', 'context', 'use', 'rootless'], check=True)
    runtime = os.environ['XDG_RUNTIME_DIR']
    endpoint = f'unix://{runtime}/docker.sock'
    result = subprocess.run(['docker', '--host', endpoint, 'info', '--format', '{{json .SecurityOptions}}'],
                            check=True, capture_output=True, text=True)
    if not any(option.split('=')[0] == 'name' and option.split('=')[-1] == 'rootless'
               for option in json.loads(result.stdout)):
        raise ValueError('Daemon did not confirm rootless mode. Shell unchanged.')
    home = Path(os.environ['HOME'])
    shell = Path(os.environ.get('SHELL', '/bin/bash')).name
    if shell == 'fish':
        config = home / '.config/fish/config.fish'
        commands = (f'set -gx DOCKER_HOST {endpoint}', 'set -gx DOCKER_CONTEXT rootless')
    else:
        config = home / ('.zshrc' if shell == 'zsh' else '.bashrc' if shell == 'bash' else '.profile')
        commands = (f'export DOCKER_HOST={endpoint}', 'export DOCKER_CONTEXT=rootless')
    content = config.read_text() if config.exists() else ''
    missing = [command for command in commands if command not in content.splitlines()]
    if missing:
        config.parent.mkdir(parents=True, exist_ok=True)
        with config.open('a') as output:
            output.write('\n# Per-user rootless Docker (in3ception)\n' + '\n'.join(missing) + '\n')
    print(f'Rootless Docker {os.environ["USER"]}: {endpoint}')


def prepare_storage():
    # Homes may have restrictive default ACLs. They must not propagate into
    # container root filesystems, where non-root processes need / to be 0755.
    # Keep the data root private; remove only its default (inheritable) ACL.
    data = Path(os.environ['HOME']) / '.local/share/docker'
    data.mkdir(parents=True, exist_ok=True, mode=0o700)
    data.chmod(0o700)
    subprocess.run(['setfacl', '-k', str(data)], check=True)


def configure_account(account, linger=False):
    subprocess.run(['loginctl', 'enable-linger' if linger else 'disable-linger', account.pw_name], check=True)
    subprocess.run(['systemctl', 'start', f'user@{account.pw_uid}.service'], check=True)
    runtime = f'/run/user/{account.pw_uid}'
    subprocess.run(['runuser', '-u', account.pw_name, '--', 'env', '-i',
                    'PATH=/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin',
                    f'HOME={account.pw_dir}', f'USER={account.pw_name}', f'LOGNAME={account.pw_name}',
                    f'SHELL={account.pw_shell}', f'XDG_RUNTIME_DIR={runtime}',
                    f'DBUS_SESSION_BUS_ADDRESS=unix:path={runtime}/bus',
                    f'XDG_CONFIG_HOME={account.pw_dir}/.config', 'LANG=C.UTF-8',
                    '/usr/bin/python3', '-I', '-', '--apply-user'],
                    input=Path(__file__).read_text(), text=True, check=True, cwd=account.pw_dir)


def install_storage_tool():
    source = Path(__file__).with_name('storage.py').read_text()
    temporary = STORAGE_TOOL.with_name(STORAGE_TOOL.name + '.new')
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o755)
    try:
        with os.fdopen(fd, 'w') as output:
            output.write(source)
        temporary.chmod(0o755)
        temporary.replace(STORAGE_TOOL)
    finally:
        temporary.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('users', nargs='*', help='Defaults to all registered contexts')
    parser.add_argument('--apply-user', action='store_true', help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.apply_user:
        apply_user()
        return
    if os.geteuid() != 0:
        parser.error('Run bash docker-rootless/install.sh from the host.')
    registered = {}
    for config in CONTEXTS.glob('*/contexts/*.json'):
        context = json.loads(config.read_text())
        linger = context.get('linger', False)
        if type(linger) is not bool:
            raise ValueError(f'{config}: linger must be a boolean.')
        registered[context['user']] = linger
    users = set(args.users) or set(registered)
    accounts = [pwd.getpwnam(user) for user in sorted(users)]
    for account in accounts:
        if account.pw_uid < 1000 or account.pw_uid == 65534 or not Path(account.pw_dir).is_dir():
            raise ValueError(f'Invalid target user: {account.pw_name}')
        validate_subids(account, Path('/etc/subuid'))
        validate_subids(account, Path('/etc/subgid'))
    if not accounts:
        print('No registered contexts.')
        return
    if not shutil.which('dockerd-rootless-setuptool.sh') or not shutil.which('docker'):
        raise ValueError('Install Docker CE and docker-ce-rootless-extras from the official Docker repository first.')
    if not all(shutil.which(tool) for tool in ('setfacl', 'getfacl')):
        raise ValueError('Install the acl package first.')
    install_storage_tool()
    if platform.freedesktop_os_release()['ID'] == 'ubuntu':
        subprocess.run(['apt-get', 'install', '-y', 'uidmap', 'slirp4netns',
                        'fuse-overlayfs', 'iptables', 'dbus-user-session'], check=True)
    else:
        missing = [package for package in PACKAGES
                   if subprocess.run(['rpm', '-q', package], capture_output=True).returncode]
        if missing:
            subprocess.run(['dnf', 'install', '-y', *missing], check=True)
    for account in accounts:
        configure_account(account, linger=registered.get(account.pw_name, False))
    print('Rootless Docker ready. Open new terminals in your contexts and run docker info.')
    print('Check existing storage by running in3-docker-storage inside the context without sudo.')


if __name__ == '__main__':
    try:
        main()
    except (ValueError, KeyError, OSError, subprocess.SubprocessError) as error:
        print(f'docker-rootless: {error}', file=sys.stderr)
        sys.exit(1)
