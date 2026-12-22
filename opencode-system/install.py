#!/usr/bin/env python3
"""Install missing per-user OpenCode clients and configure distinct service ports."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import pwd
import shutil
import shlex
import socket
import subprocess
import sys

STATE = Path('/var/lib/opencode-ports')
CONTEXTS = Path('/etc/in3ception')
INSTALL_URL = 'https://opencode.ai/v2/install'


def install_client():
    if os.geteuid() == 0:
        raise ValueError('Install OpenCode as the target user without sudo.')
    print(f'Installing OpenCode for {os.environ.get("USER")}.', flush=True)
    # Download separately so a failed curl cannot be hidden by a successful bash.
    script = subprocess.run(['curl', '-fsSL', INSTALL_URL],
                            check=True, capture_output=True, text=True)
    subprocess.run(['/bin/bash', '-s', '--', '--no-modify-path'],
                   input=script.stdout, text=True, check=True)
    executable = shutil.which('opencode')
    if executable is None:
        raise ValueError('Installer finished but could not find the OpenCode executable.')
    return executable


def configure_path(directory):
    home = Path(os.environ['HOME'])
    shell = Path(os.environ.get('SHELL', '/bin/bash')).name
    quoted = shlex.quote(str(directory))
    if shell == 'fish':
        config = home / '.config/fish/config.fish'
        command = f'fish_add_path {quoted}'
    else:
        filename = '.zshrc' if shell == 'zsh' else '.bashrc' if shell == 'bash' else '.profile'
        config = home / filename
        command = f'export PATH={quoted}:"$PATH"'
    content = config.read_text() if config.exists() else ''
    if command not in content.splitlines():
        config.parent.mkdir(parents=True, exist_ok=True)
        with config.open('a') as output:
            output.write(f'\n# Per-user OpenCode (in3ception)\n{command}\n')


def port_available(port):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        try:
            listener.bind(('127.0.0.1', port))
        except OSError:
            return False
    return True


def reserve_port(ports, user):
    if (not isinstance(ports, dict) or
            any(not isinstance(name, str) or type(port) is not int or
                not 49400 <= port <= 65535 for name, port in ports.items()) or
            len(set(ports.values())) != len(ports)):
        raise ValueError('Invalid OpenCode port registry.')
    if user not in ports:
        port = next((candidate for candidate in range(49400, 65536)
                     if candidate not in ports.values() and port_available(candidate)), None)
        if port is None:
            raise ValueError('No free ports for OpenCode.')
        ports[user] = port
    return ports[user]


def apply_port(port):
    if not 49400 <= port <= 65535:
        raise ValueError('Port outside reserved range (49400–65535).')
    executable = shutil.which('opencode')
    if executable is None:
        executable = install_client()
    with open(executable, 'rb') as file:
        if b'/etc/opencode-system/client.env' in file.read(4096):
            raise ValueError('Remove the shared backend first with opencode-system/uninstall.py.')
    configure_path(Path(executable).parent)
    result = subprocess.run([executable, 'service', 'get', 'port'],
                            check=True, capture_output=True, text=True)
    if result.stdout.strip() == str(port):
        print(f'OpenCode {os.environ.get("USER")}: port {port} unchanged.')
        return
    print(f'OpenCode {os.environ.get("USER")}: configuring port {port} '
          '(stops the backend if active).', flush=True)
    subprocess.run([executable, 'service', 'set', 'port', str(port)], check=True)


def configure_account(account, port):
    home = account.pw_dir
    # Pass the helper over stdin: context users cannot traverse the host's home.
    # User-owned executables always run under that user's UID and a clean env.
    subprocess.run(['runuser', '-u', account.pw_name, '--', 'env', '-i',
                    f'PATH={home}/.opencode/bin:{home}/.npm-global/bin:{home}/.local/bin:'
                    f'{home}/bin:/usr/local/bin:/usr/bin:/bin',
                    f'HOME={home}', f'USER={account.pw_name}', f'LOGNAME={account.pw_name}',
                    f'SHELL={account.pw_shell}',
                    f'XDG_CONFIG_HOME={home}/.config', 'LANG=C.UTF-8',
                    '/usr/bin/python3', '-I', '-', '--apply-port', str(port)],
                   input=Path(__file__).read_text(), text=True, check=True, cwd=home)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('users', nargs='*', help='Target users; defaults to registered contexts')
    parser.add_argument('--apply-port', type=int, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.apply_port is not None:
        apply_port(args.apply_port)
        return
    if os.geteuid() != 0:
        parser.error('Run bash opencode-system/install.sh from a host terminal.')
    users = set(args.users)
    if not users:
        users = {json.loads(config.read_text())['user']
                 for config in CONTEXTS.glob('*/contexts/*.json')}
    accounts = [pwd.getpwnam(user) for user in sorted(users)]
    for account in accounts:
        if account.pw_uid < 1000 or account.pw_uid == 65534 or not Path(account.pw_dir).is_dir():
            raise ValueError(f'Invalid target user: {account.pw_name}')
    if not accounts:
        print('No registered contexts. You can pass usernames as arguments.')
        return
    print('Installing OpenCode if missing and assigning per-user ports. '
          'Backends with reassigned ports will stop.', flush=True)
    STATE.mkdir(parents=True, mode=0o700, exist_ok=True)
    with (STATE / 'lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        registry = STATE / 'ports.json'
        ports = json.loads(registry.read_text()) if registry.exists() else {}
        for account in accounts:
            port = reserve_port(ports, account.pw_name)
            temporary = STATE / 'ports.json.new'
            with temporary.open('w') as output:
                json.dump(ports, output, indent=2)
                output.write('\n')
            temporary.chmod(0o600)
            temporary.replace(registry)
            configure_account(account, port)
    print('OpenCode configured. Open a new terminal as each user and run opencode.')


if __name__ == '__main__':
    try:
        main()
    except (ValueError, KeyError, OSError, subprocess.SubprocessError) as error:
        print(f'opencode-system: {error}', file=sys.stderr)
        sys.exit(1)
