import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

spec = importlib.util.spec_from_file_location(
    'opencode_uninstall', Path(__file__).resolve().parents[1] / 'opencode-system/uninstall.py')
rollback = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rollback)


class RollbackTests(unittest.TestCase):
    def test_restores_original_relative_symlink_and_preserves_its_binary(self):
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            original = directory / 'original'
            original.write_bytes(b'original binary')
            original.chmod(0o755)
            backup = directory / 'opencode.before-system-20260101'
            backup.symlink_to('original')
            path = directory / 'opencode'
            shared = directory / 'shared'
            path.symlink_to(shared)
            # Detection still works when the shared target has disappeared.
            self.assertTrue(rollback.is_shared_link(path, shared))
            self.assertEqual(rollback.original_backup(path, shared), backup)
            rollback.restore_binary(path, backup)
            self.assertEqual(os.readlink(path), 'original')
            self.assertEqual(path.read_bytes(), b'original binary')
            self.assertEqual(path.stat().st_mode & 0o777, 0o755)

    def test_skips_newer_backups_of_shared_wrapper(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'opencode'
            original = Path(str(path) + '.before-system-20260101')
            original.write_bytes(b'original binary')
            wrapper = Path(str(path) + '.before-system-20260102')
            wrapper.write_text('source /etc/opencode-system/client.env\n')
            self.assertEqual(rollback.original_backup(path), original)

    def test_installed_in3_patch_removes_only_shared_acl_integration(self):
        source = '''def configure_shared_opencode_access(target):
    print(target)

def add(target):
    target.chmod(0o700)
    configure_shared_opencode_access(target)
    print("keep user config")
'''
        patched = rollback.strip_shared_access(source)
        self.assertNotIn('configure_shared_opencode_access', patched)
        self.assertIn('target.chmod(0o700)', patched)
        self.assertIn('print("keep user config")', patched)
        self.assertEqual(rollback.strip_shared_access(patched), patched)

    @unittest.skipUnless(shutil.which('setfacl') and shutil.which('getfacl'), 'Requires POSIX ACL tools')
    def test_acl_removal_preserves_other_entries_and_is_repeatable(self):
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp)
            file = home / 'project.txt'
            file.write_text('project')
            plain = home / 'plain'
            plain.mkdir()
            # Use numeric IDs so no second Unix login or root access is needed.
            subprocess.run(['setfacl', '-m', 'u:65534:rwx,u:65533:r-x,d:u:65534:rwx,d:u:65533:r-x', home], check=True)
            subprocess.run(['setfacl', '-m', 'u:65534:rw-,u:65533:r--', file], check=True)
            rollback.remove_backend_acl(home, 65534)
            rollback.remove_backend_acl(home, 65534)
            for path in (home, file):
                acl = subprocess.run(['getfacl', '-n', str(path)], capture_output=True, text=True, check=True).stdout
                self.assertNotIn('user:65534:', acl)
                self.assertIn('user:65533:', acl)
            self.assertEqual(file.read_text(), 'project')
