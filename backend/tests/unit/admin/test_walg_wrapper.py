"""Unit tests for the WAL-G wrapper.

Subprocess is mocked so these tests run without wal-g installed —
the binary itself is exercised in operator-side smoke tests, not
here. The contract under test is the wrapper's interpretation of
the WAL-G CLI: stdout parsing, stderr redaction, exit-code
handling, and timeout fallthrough.
"""

from __future__ import annotations

import os
import subprocess
from unittest.mock import patch

import pytest

import backend.core.ops.wal_g as wal_g

pytestmark = pytest.mark.unit


def _mock_run(returncode: int = 0, stdout: str = "", stderr: str = ""):
    return subprocess.CompletedProcess(
        args=["wal-g"],
        returncode=returncode,
        stdout=stdout,
        stderr=stderr,
    )


class TestRedactStderr:
    def test_aws_access_key_redacted(self):
        s = "error: invalid creds AKIAIOSFODNN7EXAMPLE blah"
        out = wal_g._redact_stderr(s)
        assert "AKIA[REDACTED]" in out
        assert "AKIAIOSFODNN7EXAMPLE" not in out

    def test_temporary_credentials_redacted(self):
        # ASIA temporary creds: prefix + 16 alnum chars.
        s = "error: invalid creds ASIATEST1234567890ABC blah"
        out = wal_g._redact_stderr(s)
        assert "AKIA[REDACTED]" in out
        assert "ASIATEST1234567890" not in out

    def test_pg_uri_password_redacted(self):
        s = "could not connect: postgres://lodge:supersecret@db:5432/lodge timeout"
        out = wal_g._redact_stderr(s)
        assert "supersecret" not in out
        assert "[REDACTED]" in out

    def test_postgresql_with_driver_password_redacted(self):
        # SQLAlchemy-style URLs include the +driver suffix.
        s = "auth failed for postgresql+asyncpg://lodge:hunter2@db/lodge"
        out = wal_g._redact_stderr(s)
        assert "hunter2" not in out

    def test_truncated_to_max(self):
        big = "x" * 100_000
        out = wal_g._redact_stderr(big)
        assert len(out) <= wal_g._MAX_ERROR_TEXT

    def test_empty_input(self):
        assert wal_g._redact_stderr("") == ""

    def test_aws_secret_access_key_via_env_redacted(self):
        # AWS_SECRET_ACCESS_KEY values don't have a fixed prefix —
        # the env-name-based scrub catches them.
        secret = "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY"
        with patch.dict(os.environ, {"AWS_SECRET_ACCESS_KEY": secret}, clear=False):
            stderr = f"signing failed: secret={secret} bucket=mine"
            out = wal_g._redact_stderr(stderr)
        assert secret not in out
        assert "[REDACTED:AWS_SECRET_ACCESS_KEY]" in out

    def test_azure_storage_key_via_env_redacted(self):
        # 88-char base64 (typical Azure shape).
        secret = "abcdefgh" * 11
        with patch.dict(os.environ, {"AZURE_STORAGE_ACCESS_KEY": secret}, clear=False):
            out = wal_g._redact_stderr(f"failed: key={secret} container=mine")
        assert secret not in out
        assert "[REDACTED:AZURE_STORAGE_ACCESS_KEY]" in out

    def test_pgpassword_bare_value_redacted(self):
        # Even when WAL-G prints PGPASSWORD without the URI envelope.
        with patch.dict(os.environ, {"PGPASSWORD": "supersecretpassword"}, clear=False):
            out = wal_g._redact_stderr("FATAL: bad password 'supersecretpassword'")
        assert "supersecretpassword" not in out

    def test_walg_libsodium_key_redacted(self):
        secret = "0123456789abcdef" * 4  # 64-char hex
        with patch.dict(os.environ, {"WALG_LIBSODIUM_KEY": secret}, clear=False):
            out = wal_g._redact_stderr(f"decrypt failed: {secret}")
        assert secret not in out

    def test_short_env_value_not_substring_replaced(self):
        # Short values are a substring-match foot-gun — "key" appearing
        # in stderr would otherwise be redacted on every line. Skip
        # values shorter than 8 chars.
        with patch.dict(os.environ, {"AWS_SECRET_KEY": "abc"}, clear=False):
            out = wal_g._redact_stderr("error: abc xyz")
        assert "abc" in out  # not replaced

    def test_non_secret_env_value_not_redacted(self):
        # USER, HOSTNAME, PATH-style names should not trigger the scrub
        # even if their values look secret-shaped.
        with patch.dict(os.environ, {"USER": "very-long-username-here"}, clear=False):
            out = wal_g._redact_stderr("error: very-long-username-here")
        assert "very-long-username-here" in out


class TestWalgEnv:
    def test_only_passthrough_prefixes_kept(self):
        with patch.dict(
            os.environ,
            {
                "WALG_S3_PREFIX": "s3://b",
                "AWS_REGION": "us-east-1",
                "PGPASSWORD": "hunter2",
                "LODGE_SECRET_KEY": "must-not-leak-into-walg",
                "JWT_SIGNING_SECRET": "must-not-leak-into-walg",
            },
            clear=True,
        ):
            env = wal_g._walg_env()
        assert "WALG_S3_PREFIX" in env
        assert "AWS_REGION" in env
        assert "PGPASSWORD" in env
        # Unrelated Lodge secrets must NOT pass through.
        assert "LODGE_SECRET_KEY" not in env
        assert "JWT_SIGNING_SECRET" not in env

    def test_path_and_home_kept(self):
        with patch.dict(os.environ, {"PATH": "/usr/bin", "HOME": "/root"}, clear=True):
            env = wal_g._walg_env()
        assert env.get("PATH") == "/usr/bin"
        assert env.get("HOME") == "/root"


class TestParsePushOutput:
    def test_extracts_backup_name_and_size(self):
        stdout = (
            "INFO Walking ...\n"
            "Wrote backup with name base_000000010000000000000003\n"
            "INFO Stopped ...\n"
            "COMPLETED: Total uploaded: 1234567 bytes\n"
        )
        name, size = wal_g._parse_push_output(stdout)
        assert name == "base_000000010000000000000003"
        assert size == 1234567

    def test_missing_size_returns_none_for_size(self):
        name, size = wal_g._parse_push_output("Wrote backup with name base_X\n")
        assert name == "base_X"
        assert size is None

    def test_extracts_from_combined_stderr_output(self):
        output = "\n".join(
            [
                "INFO backup from stream",
                "Wrote backup with name base_000000010000000000000004",
                "COMPLETED: Total uploaded: 7654321 bytes",
            ]
        )
        name, size = wal_g._parse_push_output(output)
        assert name == "base_000000010000000000000004"
        assert size == 7654321

    def test_no_match_returns_none(self):
        name, size = wal_g._parse_push_output("nothing useful here")
        assert name is None
        assert size is None

    def test_empty_output(self):
        assert wal_g._parse_push_output("") == (None, None)


class TestGetStatus:
    def test_binary_missing_reports_actionable_error(self):
        with patch("backend.core.ops.wal_g.subprocess.run", side_effect=FileNotFoundError()):
            with patch.dict(os.environ, {}, clear=True):
                s = wal_g.get_status()
        assert s.installed is False
        assert s.version is None
        # Operator-actionable: must mention the env var override.
        assert "LODGE_WALG_BIN" in (s.error or "")

    def test_timeout_reports_installed_false(self):
        with patch(
            "backend.core.ops.wal_g.subprocess.run",
            side_effect=subprocess.TimeoutExpired(cmd="wal-g", timeout=10),
        ):
            with patch.dict(os.environ, {}, clear=True):
                s = wal_g.get_status()
        assert s.installed is False
        assert "timed out" in (s.error or "")

    def test_non_zero_exit_redacts_stderr(self):
        leaky = "error: AKIAIOSFODNN7EXAMPLE bad creds"
        with patch(
            "backend.core.ops.wal_g.subprocess.run",
            return_value=_mock_run(returncode=1, stderr=leaky),
        ):
            with patch.dict(os.environ, {}, clear=True):
                s = wal_g.get_status()
        assert s.installed is False
        assert "AKIAIOSFODNN7EXAMPLE" not in (s.error or "")

    def test_success_returns_first_line_of_version(self):
        with patch(
            "backend.core.ops.wal_g.subprocess.run",
            return_value=_mock_run(
                stdout="wal-g version v3.0.0 abc123\nbuild metadata: linux/amd64\n",
            ),
        ):
            with patch.dict(os.environ, {"WALG_S3_PREFIX": "s3://b/wal"}, clear=True):
                s = wal_g.get_status()
        assert s.installed is True
        assert s.version == "wal-g version v3.0.0 abc123"
        # Mirrors the PITR readiness gate's destination detection.
        assert s.archive_destination == "walg:s3"

    def test_custom_binary_path_via_env(self):
        with patch.dict(os.environ, {"LODGE_WALG_BIN": "/opt/wal-g/wal-g"}, clear=False):
            with patch(
                "backend.core.ops.wal_g.subprocess.run",
                return_value=_mock_run(stdout="wal-g version v3.0.0\n"),
            ) as run_mock:
                s = wal_g.get_status()
        assert s.binary_path == "/opt/wal-g/wal-g"
        # argv must use the configured path, not the default.
        argv = run_mock.call_args.args[0]
        assert argv[0] == "/opt/wal-g/wal-g"


class TestListBaseBackupsRemote:
    def test_missing_binary_returns_empty(self):
        with patch("backend.core.ops.wal_g.subprocess.run", side_effect=FileNotFoundError()):
            listing = wal_g.list_base_backups_remote()
        assert listing.backups == []

    def test_non_zero_exit_returns_empty(self):
        with patch(
            "backend.core.ops.wal_g.subprocess.run",
            return_value=_mock_run(returncode=2, stderr="error"),
        ):
            listing = wal_g.list_base_backups_remote()
        assert listing.backups == []

    def test_parses_wal_g_json(self):
        sample = (
            '[{"backup_name":"base_X","time":"2026-05-02T05:00:00Z","wal_file_name":"00000001"}]'
        )
        with patch(
            "backend.core.ops.wal_g.subprocess.run",
            return_value=_mock_run(stdout=sample),
        ):
            listing = wal_g.list_base_backups_remote()
        assert len(listing.backups) == 1
        assert listing.backups[0]["backup_name"] == "base_X"

    def test_unparseable_json_returns_empty(self):
        with patch(
            "backend.core.ops.wal_g.subprocess.run",
            return_value=_mock_run(stdout="not json"),
        ):
            listing = wal_g.list_base_backups_remote()
        assert listing.backups == []

    def test_non_array_returns_empty(self):
        # WAL-G has occasionally been observed printing an object on
        # error paths (a single error record). Treat that as no
        # backups visible.
        with patch(
            "backend.core.ops.wal_g.subprocess.run",
            return_value=_mock_run(stdout='{"error": "no creds"}'),
        ):
            listing = wal_g.list_base_backups_remote()
        assert listing.backups == []
