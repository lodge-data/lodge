import importlib.util
import io
from pathlib import Path
import socket
import tempfile
import unittest

MODULE = Path(__file__).parents[1] / 'security/security-host-file-scan.py'
spec = importlib.util.spec_from_file_location('host_file_scan', MODULE)
scan = importlib.util.module_from_spec(spec)
spec.loader.exec_module(scan)


class FileSelectionTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)

    def test_regular_files_without_socket_or_symlink_traversal(self):
        tmp_path = Path(self.directory.name)
        root = tmp_path / 'watched'
        root.mkdir()
        (root / 'document').write_text('clean')
        outside = tmp_path / 'outside'
        outside.mkdir()
        (outside / 'private').write_text('outside scope')
        (root / 'link').symlink_to(outside, target_is_directory=True)
        with socket.socket(socket.AF_UNIX) as sock:
            sock.bind(str(root / 'socket'))
            output = io.BytesIO()
            assert scan.enumerate_files([root], output) == {
                'regular': 1, 'excluded_nonregular': 2, 'errors': 0,
            }
            assert output.getvalue() == bytes(root / 'document') + b'\n'


    def test_missing_root_and_unrepresentable_filename_remain_errors(self):
        tmp_path = Path(self.directory.name)
        (tmp_path / 'line\nbreak').write_text('cannot encode in clamdscan file list')
        output = io.BytesIO()
        assert scan.enumerate_files([tmp_path, tmp_path / 'missing'], output)['errors'] == 2
        assert not output.getvalue()

if __name__ == '__main__':
    unittest.main()
