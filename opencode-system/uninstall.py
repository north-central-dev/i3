#!/usr/bin/env python3
"""Retire the shared backend and restore the original per-user executables."""
import argparse
import ast
import json
import os
from pathlib import Path
import pwd
import shutil
import subprocess
import time

LAUNCHER = Path('/usr/local/bin/opencode')
UNIT = Path('/etc/systemd/system/opencode-system.service')
RELATIVE_BINARIES = ('.opencode/bin/opencode', '.npm-global/bin/opencode',
                     '.local/bin/opencode', 'bin/opencode')


def is_shared_link(path, launcher=LAUNCHER):
    # Compare lexical targets, even if the shared launcher is already missing.
    return path.is_symlink() and Path(os.path.abspath(path.parent / os.readlink(path))) == launcher


def original_backup(path, launcher=LAUNCHER):
    for backup in sorted(path.parent.glob(path.name + '.before-system-*'), reverse=True):
        if not is_shared_link(backup, launcher) and backup.is_file():
            # A subsequent reinstall may have backed up the shared shell launcher.
            with backup.open('rb') as file:
                prefix = file.read(4096)
            if b'/etc/opencode-system/client.env' not in prefix:
                return backup
    return None


def restore_binary(path, backup):
    if not backup.is_file():
        raise RuntimeError(f'Backup unavailable: {backup}')
    # Rename preserves ownership, mode, and relative symlink semantics.
    path.unlink(missing_ok=True)
    backup.rename(path)


def strip_shared_access(text):
    """Patch only the old ACL integration in the installed in3 executable."""
    tree = ast.parse(text)
    ranges = []
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == 'configure_shared_opencode_access':
            ranges.append((node.lineno, node.end_lineno))
        elif (isinstance(node, ast.Expr) and isinstance(node.value, ast.Call)
              and isinstance(node.value.func, ast.Name)
              and node.value.func.id == 'configure_shared_opencode_access'):
            ranges.append((node.lineno, node.end_lineno))
    lines = text.splitlines(keepends=True)
    result = ''.join(line for index, line in enumerate(lines, 1)
                     if not any(start <= index <= end for start, end in ranges))
    ast.parse(result)
    return result


def remove_backend_acl(home, uid):
    # Remove just the named entries introduced for the shared backend, keeping
    # all unrelated access/default ACL entries intact. -P skips symlink targets.
    subprocess.run(['setfacl', '-R', '-P', '-x', f'u:{uid}', str(home)], check=True)
    for directory, children, _ in os.walk(home, followlinks=False):
        children[:] = [name for name in children if not (Path(directory) / name).is_symlink()]
        subprocess.run(['setfacl', '-x', f'd:u:{uid}', directory], check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dry-run', action='store_true', help='Show what will be restored')
    parser.add_argument('--backend-user', help='Previous user if the unit has already been removed')
    args = parser.parse_args()
    if os.geteuid() != 0:
        parser.error('Run sudo python3 opencode-system/uninstall.py')

    backend_user = args.backend_user
    if UNIT.exists():
        for line in UNIT.read_text().splitlines():
            if line.startswith('User='):
                backend_user = line.split('=', 1)[1].strip()
    restore = []
    for account in pwd.getpwall():
        if account.pw_uid < 1000 or account.pw_uid == 65534:
            continue
        for relative in RELATIVE_BINARIES:
            path = Path(account.pw_dir) / relative
            if is_shared_link(path):
                backup = original_backup(path)
                if backup is None:
                    raise RuntimeError(f'Original binary for {path} missing. Service unchanged.')
                restore.append((path, backup))

    homes = set()
    backend_uid = pwd.getpwnam(backend_user).pw_uid if backend_user else None
    for config in Path('/etc/in3ception').glob('*/contexts/*.json'):
        account = pwd.getpwnam(json.loads(config.read_text())['user'])
        if backend_uid is not None and account.pw_uid != backend_uid:
            homes.add(Path(account.pw_dir))
    for path, backup in restore:
        print(f'Restore {path} from {backup}', flush=True)
    for home in sorted(homes):
        print(f'Remove shared access for {backend_user}: {home}', flush=True)
    if args.dry_run:
        return

    archive = Path('/var/backups') / ('opencode-system-' + str(time.time_ns()))
    archive.mkdir(parents=True, mode=0o700)
    installed_in3 = Path('/usr/local/bin/in3')
    if installed_in3.is_file():
        original = installed_in3.read_text()
        changed = strip_shared_access(original)
        if changed != original:
            shutil.copy2(installed_in3, archive / 'in3')
            installed_in3.write_text(changed)

    for path, backup in restore:
        restore_binary(path, backup)
    for home in sorted(homes):
        remove_backend_acl(home, backend_uid)

    # This stops the shared server and its tools, including attached sessions.
    print('Stopping shared backend…', flush=True)
    if UNIT.exists():
        subprocess.run(['systemctl', 'disable', '--now', 'opencode-system.service'], check=True)
        shutil.move(str(UNIT), archive / UNIT.name)
    if LAUNCHER.is_file():
        with LAUNCHER.open('rb') as file:
            shared = b'/etc/opencode-system/client.env' in file.read(4096)
        if shared:
            backup = original_backup(LAUNCHER)
            shutil.move(str(LAUNCHER), archive / 'shared-launcher')
            if backup is not None:
                restore_binary(LAUNCHER, backup)
    for path in (Path('/etc/opencode-system'), Path('/usr/local/libexec/opencode-system')):
        if path.exists():
            shutil.move(str(path), archive / path.name if path.parent == Path('/etc')
                        else archive / 'libexec')
    subprocess.run(['systemctl', 'daemon-reload'], check=True)
    subprocess.run(['systemctl', 'reset-failed', 'opencode-system.service'],
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    print(f'Removal complete. Service files archived in {archive}.')
    print('Open a new terminal as each user and run opencode. Data and credentials preserved.')


if __name__ == '__main__':
    main()
