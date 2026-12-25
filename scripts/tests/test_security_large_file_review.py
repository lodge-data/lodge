import importlib.util
import json
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

SCRIPTS = Path(__file__).parents[1]
sys.path.insert(0, str(SCRIPTS / "security"))
spec = importlib.util.spec_from_file_location(
    "large_review", SCRIPTS / "security/security-large-file-review.py"
)
review = importlib.util.module_from_spec(spec)
spec.loader.exec_module(review)
formats = importlib.import_module("security_large_file_formats")
digest, media_structure, tensor_structure = (
    formats.digest,
    formats.media_structure,
    formats.tensor_structure,
)


def tensor(path, records, payload=b"1234"):
    header = json.dumps(records).encode()
    path.write_bytes(len(header).to_bytes(8, "little") + header + payload)


class Formats(unittest.TestCase):
    def setUp(self):
        self.work = tempfile.TemporaryDirectory()
        self.addCleanup(self.work.cleanup)
        self.root = Path(self.work.name)
        self.path = self.root / "input"

    def test_tensor_exact_body_and_shape(self):
        tensor(self.path, {"x": {"dtype": "F32", "shape": [1], "data_offsets": [0, 4]}})
        self.assertEqual(tensor_structure(self.path)["payload_bytes"], 4)
        self.path.write_bytes(self.path.read_bytes() + b"extra")
        with self.assertRaises(ValueError):
            tensor_structure(self.path)

    def test_tensor_rejects_duplicate_keys(self):
        header = b'{"x":{},"x":{}}'
        self.path.write_bytes(len(header).to_bytes(8, "little") + header)
        with self.assertRaises(ValueError):
            tensor_structure(self.path)

    def test_tensor_rejects_overlap_gap_wrong_shape_and_boolean_offsets(self):
        for offsets, shape in [([1, 4], [1]), ([0, 5], [1]), ([0, 4], [2]), ([False, 4], [1])]:
            with self.subTest(offsets=offsets, shape=shape):
                tensor(self.path, {"x": {"dtype": "F32", "shape": shape, "data_offsets": offsets}})
                with self.assertRaises(ValueError):
                    tensor_structure(self.path)
        tensor(
            self.path,
            {
                "x": {"dtype": "F32", "shape": [1], "data_offsets": [0, 4]},
                "y": {"dtype": "F32", "shape": [1], "data_offsets": [0, 4]},
            },
        )
        with self.assertRaises(ValueError):
            tensor_structure(self.path)

    def test_tensor_metadata_cannot_carry_objects_or_extreme_dimensions(self):
        for record in [
            {"__metadata__": {"object": {}}},
            {"x": {"dtype": "F32", "shape": [2**200], "data_offsets": [0, 4]}},
            {"x": {"dtype": "pickle", "shape": [1], "data_offsets": [0, 4]}},
        ]:
            tensor(self.path, record)
            with self.assertRaises(ValueError):
                tensor_structure(self.path)

    def test_media_accounts_extended_box_and_rejects_trailing_or_unknown_bytes(self):
        valid = struct.pack(">I4sQ", 1, b"mdat", 20) + b"data" + struct.pack(">I4s", 8, b"moov")
        self.path.write_bytes(valid)
        self.assertEqual(media_structure(self.path)["accounted_bytes"], len(valid))
        for invalid in [
            valid + b"tail",
            struct.pack(">I4s", 8, b"evil") + valid,
            struct.pack(">I4s", 4, b"moov"),
            struct.pack(">I4s", 0, b"mdat"),
        ]:
            self.path.write_bytes(invalid)
            with self.assertRaises(ValueError):
                media_structure(self.path)

    def test_digest_rejects_symlink_and_accounts_complete_bytes(self):
        self.path.write_bytes(b"complete")
        link = self.root / "symlink"
        link.symlink_to(self.path)
        with self.assertRaises(OSError):
            digest(link)
        self.assertEqual(digest(self.path)[1], 8)


class CallSite(unittest.TestCase):
    def setUp(self):
        self.work = tempfile.TemporaryDirectory()
        self.addCleanup(self.work.cleanup)
        self.root = Path(self.work.name)
        self.rules = self.root / "rules"
        self.rules.write_text("compiled")
        self.input = self.root / "input"
        self.input.write_bytes(b"MZ" + b"program")
        self.runner = review.Review(self.rules, self.root, self.root)

    def fake_command(self, args, name, timeout=3600):
        if name.endswith("-yara"):
            return self.matches
        return "Infected files: 0\n"

    def test_yara_exit_zero_with_matches_cannot_become_a_clean_result(self):
        self.matches = "Lodge_Control_EICAR input\n"
        with patch.object(self.runner, "command", self.fake_command):
            with self.assertRaisesRegex(ValueError, "Signature matches"):
                self.runner.file(self.input, "small", "test")
        self.assertFalse(self.runner.cache)

    def test_windows_heuristic_is_not_exempt_on_pe_or_unknown_input(self):
        self.matches = "Windows_Trojan_Generic_9997489c input\n"
        with patch.object(self.runner, "command", self.fake_command):
            with self.assertRaisesRegex(ValueError, "Signature matches"):
                self.runner.file(self.input, "small", "test")

    def test_heuristic_requires_validated_format_and_keeps_raw_finding(self):
        self.matches = "Windows_Trojan_Generic_9997489c input\n"
        with patch.object(self.runner, "command", self.fake_command):
            with self.assertRaises(ValueError):
                self.runner.file(self.input, "safetensors", "test")
            tensor(self.input, {"x": {"dtype": "F32", "shape": [1], "data_offsets": [0, 4]}})
            result = self.runner.file(self.input, "safetensors", "test")
        self.assertEqual(
            result["signature_check"]["matching_rules"], ["Windows_Trojan_Generic_9997489c"]
        )
        self.assertIn("heuristic_disposition", result["signature_check"])
        self.assertFalse(result["clamav_whole_file"])

    def test_other_match_still_blocks_valid_tensor(self):
        self.matches = "Confirmed_Trojan input\nWindows_Trojan_Generic_9997489c input\n"
        tensor(self.input, {"x": {"dtype": "F32", "shape": [1], "data_offsets": [0, 4]}})
        with patch.object(self.runner, "command", self.fake_command):
            with self.assertRaisesRegex(ValueError, "Signature matches"):
                self.runner.file(self.input, "safetensors", "test")

    def test_identical_content_reuse_requires_new_full_digest_and_same_kind(self):
        self.matches = ""
        with patch.object(self.runner, "command", self.fake_command):
            original = self.runner.file(self.input, "small", "first")
            duplicate = self.root / "duplicate"
            duplicate.write_bytes(self.input.read_bytes())
            result = self.runner.file(duplicate, "small", "second")
            self.assertEqual(result["reused_identical_content"], original["evidence_id"])
            duplicate.write_bytes(b"changed")
            result = self.runner.file(duplicate, "small", "third")
            self.assertNotIn("reused_identical_content", result)

    def test_clam_errors_and_scanner_timeout_cannot_become_complete(self):
        def fail(args, name, timeout=3600):
            if name.endswith("-yara"):
                return ""
            raise RuntimeError("scanner failed")

        with patch.object(self.runner, "command", fail):
            with self.assertRaises(RuntimeError):
                self.runner.file(self.input, "small", "test")
        self.assertFalse(self.runner.cache)

    def test_timeout_preserves_partial_tool_evidence(self):
        failure = subprocess.TimeoutExpired("yara", 1, output=b"partial", stderr=b"error")
        with patch.object(review.subprocess, "run", side_effect=failure):
            with self.assertRaises(subprocess.TimeoutExpired):
                self.runner.command(["yara"], "timeout", timeout=1)
        self.assertEqual((self.root / "timeout.stdout").read_bytes(), b"partial")
        self.assertEqual((self.root / "timeout.stderr").read_bytes(), b"error")

    def test_changed_source_cannot_reuse_identical_content_result(self):
        self.matches = ""
        with patch.object(self.runner, "command", self.fake_command):
            self.runner.file(self.input, "small", "first")
            original_digest = review.digest

            def change_after_digest(path):
                value = original_digest(path)
                path.write_bytes(b"changed-after-digest")
                return value

            with patch.object(review, "digest", side_effect=change_after_digest):
                with self.assertRaisesRegex(ValueError, "Source changed"):
                    self.runner.file(self.input, "small", "second")

    def test_read_access_time_change_does_not_refuse_unchanged_content_reuse(self):
        self.matches = ""
        with patch.object(self.runner, "command", self.fake_command):
            self.runner.file(self.input, "small", "first")
        metadata = self.input.stat()
        fields = {
            name: getattr(metadata, name)
            for name in ["st_dev", "st_ino", "st_size", "st_mtime_ns", "st_ctime_ns"]
        }
        before = SimpleNamespace(**fields, st_atime_ns=1)
        after = SimpleNamespace(**fields, st_atime_ns=2)
        with patch.object(Path, "stat", side_effect=[before, after]):
            result = self.runner.file(self.input, "small", "second")
        self.assertEqual(result["reused_identical_content"], "first")

    def test_clam_uses_private_writable_temp_directory_and_retains_limit_alerts(self):
        self.matches = ""
        recorded = []

        def command(args, name, timeout=3600):
            recorded.append(args)
            return self.fake_command(args, name, timeout)

        with patch.object(self.runner, "command", command):
            self.runner.file(self.input, "small", "test")
        args = recorded[-1]
        self.assertIn("--tempdir=" + str(self.root), args)
        self.assertIn("--alert-exceeds-max=yes", args)
        self.assertIn("--alert-encrypted=yes", args)
        self.assertIn("--max-files=100000", args)


if __name__ == "__main__":
    unittest.main()
