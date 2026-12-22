#!/usr/bin/python3 -I
"""Audit/clear inherited Docker default ACLs inside the owner's user namespace."""
import argparse
import os
from pathlib import Path
import pwd
import shutil
import subprocess
import sys
import tempfile


def owner_uid():
    if os.getuid() != 0:
        return os.getuid()
    mapping = Path('/proc/self/uid_map').read_text().splitlines()
    first = mapping[0].split() if mapping else []
    if len(first) != 3 or first[0] != '0' or int(first[1]) < 1000:
        raise ValueError('The helper requires the rootless user namespace.')
    return int(first[1])


def user_environment():
    environment = dict(os.environ)
    runtime = f'/run/user/{owner_uid()}'
    environment.update(XDG_RUNTIME_DIR=runtime,
                       DBUS_SESSION_BUS_ADDRESS=f'unix:path={runtime}/bus', LC_ALL='C')
    return environment


def require_stopped():
    result = subprocess.run(['systemctl', '--user', 'show', 'docker.service', 'docker.socket',
                             '--property=ActiveState', '--value'],
                            env=user_environment(), check=True, capture_output=True, text=True)
    states = result.stdout.split()
    if len(states) != 2 or any(state not in ('inactive', 'failed') for state in states):
        raise ValueError('Stop docker.service and docker.socket before repairing ACLs.')
    # Also reject a daemon launched outside systemd.
    daemon = subprocess.run(['pgrep', '-u', str(os.getuid()), '-x', 'dockerd'],
                            capture_output=True)
    if daemon.returncode == 0:
        raise ValueError('This user still has a running dockerd.')
    if daemon.returncode != 1:
        raise ValueError('Could not check for a running dockerd.')


def default_acl_paths(stream):
    paths = []
    current = None
    found = False
    for line in stream:
        if line.startswith('# file: '):
            current = line[len('# file: '):].rstrip('\n')
            found = False
        elif line.startswith('default:') and not found:
            if current is None:
                raise ValueError('Invalid getfacl output.')
            paths.append(current)
            found = True
    return paths


def inspect_storage(data, repair=False):
    if data.is_symlink() or data.resolve() != data:
        raise ValueError('Docker storage path must not contain symlinks.')
    if not data.is_dir():
        raise ValueError('Missing Docker storage: ' + str(data))
    backup = None
    if repair:
        require_stopped()
        # The outer launcher passes a fixed storage path in the owner's home.
        directory = data.parents[2] / '.local/state/in3ception/docker-acl'
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        directory.chmod(0o700)
        fd, name = tempfile.mkstemp(prefix='acl-', suffix='.backup', dir=directory)
        backup = Path(name)
        snapshot = os.fdopen(fd, 'w+')
        print('ACL backup (namespace UID/GID): ' + str(backup), flush=True)
    else:
        snapshot = tempfile.TemporaryFile(mode='w+')
    with snapshot:
        # Physical traversal skips symlinks; no guessing/changing access modes.
        subprocess.run(['getfacl', '-R', '-P', '-p', '-n', str(data)],
                       check=True, stdout=snapshot)
        snapshot.seek(0)
        paths = default_acl_paths(snapshot)
        print(f'Directories with default ACLs: {len(paths)}')
        for path in paths[:20]:
            print('  ' + path)
        if repair and paths:
            require_stopped()
            subprocess.run(['setfacl', '-R', '-P', '-k', str(data)], check=True)
            print('Default ACLs removed. Access permissions and volumes preserved.')
        if paths:
            print('The -k option does not repair inherited access permissions. '
                  'You may need to recreate affected containers while preserving volumes.')
    return paths


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repair-default-acls', action='store_true',
                        help='Back up and remove default ACLs only, with Docker stopped')
    parser.add_argument('--namespace', type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.namespace:
        if os.geteuid() != 0:
            raise ValueError('The helper requires the rootless user namespace.')
        owner_uid()
        inspect_storage(args.namespace, args.repair_default_acls)
        return
    if os.geteuid() == 0 or os.getuid() < 1000:
        raise ValueError('Run inside the context without sudo.')
    for executable in ('rootlesskit', 'getfacl', 'setfacl', 'systemctl', 'pgrep'):
        if not shutil.which(executable):
            raise ValueError('Missing dependency: ' + executable)
    account = pwd.getpwuid(os.getuid())
    data = Path(account.pw_dir) / '.local/share/docker'
    if args.repair_default_acls:
        require_stopped()
    command = ['rootlesskit', '--net=none', '/usr/bin/python3', '-I', '-', '--namespace', str(data)]
    if args.repair_default_acls:
        command.append('--repair-default-acls')
    subprocess.run(command, input=Path(__file__).read_text(), text=True,
                   env=user_environment(), check=True, cwd=account.pw_dir)


if __name__ == '__main__':
    try:
        main()
    except (ValueError, OSError, subprocess.SubprocessError) as error:
        print(f'docker-storage: {error}', file=sys.stderr)
        sys.exit(1)
