import hashlib
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parents[1] / 'deploy'))
import deployment


class DeploymentTest(unittest.TestCase):
    def test_unchanged_install_and_atomic_executable_replacement(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source, target = root / 'source', root / 'target'
            source.write_bytes(b'first')
            with patch.object(deployment.shutil, 'chown'):
                self.assertTrue(deployment.install(source, target, 0o755))
                with target.open('rb') as running:
                    self.assertFalse(deployment.install(source, target, 0o755))
                    source.write_bytes(b'second')
                    self.assertTrue(deployment.install(source, target, 0o755))
                    self.assertEqual(running.read(), b'first')
            self.assertEqual(target.read_bytes(), b'second')
            self.assertEqual(target.stat().st_mode & 0o777, 0o755)

    def test_download_rejects_bad_checksum(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            def fetch(*args):
                (root / 'artifact').write_bytes(b'release')
            with patch.object(deployment, 'run', side_effect=fetch):
                with self.assertRaisesRegex(ValueError, 'checksum mismatch'):
                    deployment.download('https://example/release', '0' * 64, root)

    def test_checksum_selects_artifact_from_multi_file_manifest(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            expected = hashlib.sha256(b'release').hexdigest()
            def fetch(*args):
                destination = Path(args[-1])
                destination.write_bytes(b'release' if destination.name == 'artifact' else
                    (('0' * 64) + '  other\n' + expected + ' *release\n').encode())
            with patch.object(deployment, 'run', side_effect=fetch):
                result = deployment.download('https://example/release', 'https://example/sums', root)
            self.assertEqual(result.read_bytes(), b'release')

    def test_matching_artifact_is_reused_without_download(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            existing = root / 'installed'
            existing.write_bytes(b'release')
            checksum = hashlib.sha256(b'release').hexdigest()
            with patch.object(deployment, 'run') as run:
                result = deployment.download('https://example/release', checksum, root, existing)
            self.assertEqual(result, existing)
            run.assert_not_called()

    def test_failed_restart_is_retried_even_when_files_are_unchanged(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / 'binary'
            source.write_bytes(b'release')
            original_path = Path
            def paths(value):
                if value == '/var/lib/deployment-reconciler/applied':
                    return root / 'applied'
                return original_path(value)
            with patch.object(deployment, 'Path', side_effect=paths), patch.object(deployment, 'run') as run:
                run.side_effect = [None, subprocess.CalledProcessError(1, 'restart')]
                with self.assertRaises(subprocess.CalledProcessError):
                    deployment.service('app.service', False, [source])
                run.side_effect = None
                run.reset_mock()
                deployment.service('app.service', False, [source])
                run.assert_any_call('systemctl', 'restart', 'app.service')
                run.reset_mock()
                deployment.service('app.service', False, [source])
                run.assert_any_call('systemctl', 'start', 'app.service')
                self.assertNotIn(unittest.mock.call('systemctl', 'restart', 'app.service'), run.call_args_list)


if __name__ == '__main__':
    unittest.main()
