"""Exercise the real process supervisor without external services."""

import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import capture_limits


class CaptureLimitsTest(unittest.TestCase):
    def test_success_receives_complete_payload(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "input"
            code = "import sys,pathlib;pathlib.Path(sys.argv[1]).write_text(sys.stdin.read())"
            capture_limits.run_capture([sys.executable, "-c", code, str(output)], "full input\n")
            self.assertEqual(output.read_text(), "full input\n")

    def test_nonzero_exit_reported(self):
        with self.assertRaisesRegex(RuntimeError, "status 7"):
            capture_limits.run_capture([sys.executable, "-c", "raise SystemExit(7)"], "{}")

    def test_timeout_kills_browser_descendant(self):
        with tempfile.TemporaryDirectory() as directory:
            marker = Path(directory) / "survived"
            child = "import time,pathlib,sys;time.sleep(1);pathlib.Path(sys.argv[1]).touch()"
            parent = (
                'import subprocess,sys,time;'
                'subprocess.Popen([sys.executable,"-c",sys.argv[1],sys.argv[2]]);'
                'time.sleep(10)'
            )
            with patch.object(capture_limits, "CAPTURE_TIMEOUT_SECONDS", 0.5):
                with self.assertRaisesRegex(TimeoutError, "deadline"):
                    capture_limits.run_capture(
                        [sys.executable, "-c", parent, child, str(marker)], "{}"
                    )
            time.sleep(1)
            self.assertFalse(marker.exists(), "browser descendant escaped timeout cleanup")

    def test_memory_stalls_abort_capture_before_deadline(self):
        with patch.object(capture_limits, "memory_stall_seconds", side_effect=[10, 14]):
            with self.assertRaisesRegex(TimeoutError, "stall budget"):
                capture_limits.run_capture(
                    [sys.executable, "-c", "import time;time.sleep(20)"], "{}"
                )

    def test_pressure_counter_is_full_not_some(self):
        with (
            patch.object(Path, "exists", return_value=True),
            patch.object(
                Path,
                "read_text",
                return_value="some avg10=0 total=9000000\nfull avg10=0 total=1500000\n",
            ),
        ):
            self.assertEqual(capture_limits.memory_stall_seconds(), 1.5)


if __name__ == "__main__":
    unittest.main()
