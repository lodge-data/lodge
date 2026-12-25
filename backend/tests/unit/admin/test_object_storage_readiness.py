"""Unit tests for the object-storage readiness probe.

boto3 is patched at the module boundary so these tests run without
hitting real S3. The behavior under test is the gate evaluator's
interpretation of the AWS API response shapes — versioning enabled
vs suspended, replication rules with all-disabled status, lifecycle
not-configured vs configured, and the local-FS short-circuit.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

import backend.modules.object_storage.readiness as readiness
from backend.config import Settings

pytestmark = pytest.mark.unit


def _client_error(code: str) -> Exception:
    """Build a fake boto3 ClientError-shaped exception."""
    err = Exception(f"fake {code}")
    err.response = {"Error": {"Code": code}}  # type: ignore[attr-defined]
    return err


def _settings(backend: str = "s3", bucket: str = "test-bucket") -> Settings:
    # Keep the test isolated from process env: build a Settings
    # instance directly with the backend + bucket overridden.
    return Settings(
        secret_key="x" * 32,
        object_storage_backend=backend,
        object_storage_s3_bucket=bucket,
    )


class TestVersioningGate:
    def test_enabled_is_ok(self):
        client = MagicMock()
        client.get_bucket_versioning.return_value = {"Status": "Enabled"}
        gate = readiness._gate_versioning(client, "b")
        assert gate.status == readiness.STATUS_OK
        assert gate.value == "Enabled"

    def test_suspended_is_advisory(self):
        client = MagicMock()
        client.get_bucket_versioning.return_value = {"Status": "Suspended"}
        gate = readiness._gate_versioning(client, "b")
        assert gate.status == readiness.STATUS_ADVISORY
        assert "Suspended" in (gate.value or "")

    def test_unset_treated_as_advisory(self):
        # AWS returns {} when versioning was never configured.
        client = MagicMock()
        client.get_bucket_versioning.return_value = {}
        gate = readiness._gate_versioning(client, "b")
        assert gate.status == readiness.STATUS_ADVISORY

    def test_query_error_is_failed(self):
        client = MagicMock()
        client.get_bucket_versioning.side_effect = _client_error("AccessDenied")
        gate = readiness._gate_versioning(client, "b")
        assert gate.status == readiness.STATUS_FAILED


class TestReplicationGate:
    def test_no_rule_is_advisory(self):
        client = MagicMock()
        client.get_bucket_replication.side_effect = _client_error(
            "ReplicationConfigurationNotFoundError"
        )
        gate = readiness._gate_replication(client, "b")
        assert gate.status == readiness.STATUS_ADVISORY

    def test_other_error_is_failed(self):
        client = MagicMock()
        client.get_bucket_replication.side_effect = _client_error("AccessDenied")
        gate = readiness._gate_replication(client, "b")
        assert gate.status == readiness.STATUS_FAILED
        assert "AccessDenied" in (gate.message or "")

    def test_enabled_rule_is_ok(self):
        client = MagicMock()
        client.get_bucket_replication.return_value = {
            "ReplicationConfiguration": {
                "Rules": [
                    {"Status": "Enabled"},
                    {"Status": "Enabled"},
                ],
            },
        }
        gate = readiness._gate_replication(client, "b")
        assert gate.status == readiness.STATUS_OK
        assert "2" in (gate.value or "")

    def test_all_disabled_is_failed(self):
        # The dangerous case: rules exist but every one is Disabled.
        # Operator may believe they're protected when nothing is
        # actually being copied. Failed (not advisory) so the
        # dashboard surfaces it loudly.
        client = MagicMock()
        client.get_bucket_replication.return_value = {
            "ReplicationConfiguration": {
                "Rules": [{"Status": "Disabled"}],
            },
        }
        gate = readiness._gate_replication(client, "b")
        assert gate.status == readiness.STATUS_FAILED

    def test_empty_rules_is_advisory(self):
        client = MagicMock()
        client.get_bucket_replication.return_value = {
            "ReplicationConfiguration": {"Rules": []},
        }
        gate = readiness._gate_replication(client, "b")
        assert gate.status == readiness.STATUS_ADVISORY


class TestLifecycleGate:
    def test_no_config_is_advisory(self):
        client = MagicMock()
        client.get_bucket_lifecycle_configuration.side_effect = _client_error(
            "NoSuchLifecycleConfiguration"
        )
        gate = readiness._gate_lifecycle(client, "b")
        assert gate.status == readiness.STATUS_ADVISORY

    def test_rules_present_is_ok(self):
        client = MagicMock()
        client.get_bucket_lifecycle_configuration.return_value = {
            "Rules": [{"ID": "r1"}, {"ID": "r2"}],
        }
        gate = readiness._gate_lifecycle(client, "b")
        assert gate.status == readiness.STATUS_OK


class TestDefaultEncryptionGate:
    def test_no_config_is_advisory(self):
        client = MagicMock()
        client.get_bucket_encryption.side_effect = _client_error(
            "ServerSideEncryptionConfigurationNotFoundError"
        )
        gate = readiness._gate_default_encryption(client, "b")
        assert gate.status == readiness.STATUS_ADVISORY

    def test_aes256_is_ok(self):
        client = MagicMock()
        client.get_bucket_encryption.return_value = {
            "ServerSideEncryptionConfiguration": {
                "Rules": [{"ApplyServerSideEncryptionByDefault": {"SSEAlgorithm": "AES256"}}]
            },
        }
        gate = readiness._gate_default_encryption(client, "b")
        assert gate.status == readiness.STATUS_OK
        assert "AES256" in (gate.value or "")


class TestLocalBackend:
    def test_every_gate_is_not_applicable(self):
        report = readiness.evaluate_object_storage_readiness(_settings(backend="local"))
        assert report.backend_type == "local"
        assert report.ready is True  # not_applicable does not block
        assert {g.name for g in report.gates} == {
            "versioning",
            "replication",
            "lifecycle",
            "default_encryption",
        }
        for g in report.gates:
            assert g.status == readiness.STATUS_NOT_APPLICABLE


class TestS3Evaluation:
    def test_missing_bucket_returns_failed(self):
        # bucket="" is the operator footgun — backend is s3 but
        # nothing's configured. Must surface as failed.
        cfg = _settings(backend="s3", bucket="")
        report = readiness.evaluate_object_storage_readiness(cfg)
        assert report.ready is False
        assert any(
            g.name == "bucket_configured" and g.status == readiness.STATUS_FAILED
            for g in report.gates
        )

    def test_unknown_backend_returns_failed(self):
        cfg = _settings(backend="gcs")
        report = readiness.evaluate_object_storage_readiness(cfg)
        assert report.ready is False
        assert report.backend_type == "gcs"
        assert any(g.name == "backend_supported" for g in report.gates)

    def test_azure_missing_container_returns_failed(self):
        cfg = Settings(
            secret_key="x" * 32,
            object_storage_backend="azure",
            object_storage_azure_account_url="https://lodgetest.blob.core.windows.net",
            object_storage_azure_container="",
        )
        report = readiness.evaluate_object_storage_readiness(cfg)
        assert report.ready is False
        assert any(g.name == "container_configured" for g in report.gates)

    def test_azure_reachable_container_is_ready(self):
        cfg = Settings(
            secret_key="x" * 32,
            object_storage_backend="azure",
            object_storage_azure_account_url="https://lodgetest.blob.core.windows.net",
            object_storage_azure_container="objects",
        )
        backend = MagicMock()
        with patch(
            "backend.modules.object_storage.readiness_azure.AzureBlobBackend",
            return_value=backend,
        ):
            report = readiness.evaluate_object_storage_readiness(cfg)
        assert report.ready is True
        backend.check_read_access.assert_called_once_with()
        assert {gate.name: gate.status for gate in report.gates}["default_encryption"] == (
            readiness.STATUS_OK
        )

    def test_full_happy_path(self):
        # Mock boto3 + every gate's API response so the wrapper runs
        # end-to-end. ``ready`` should roll up to True.
        client = MagicMock()
        client.get_bucket_versioning.return_value = {"Status": "Enabled"}
        client.get_bucket_replication.return_value = {
            "ReplicationConfiguration": {"Rules": [{"Status": "Enabled"}]},
        }
        client.get_bucket_lifecycle_configuration.return_value = {
            "Rules": [{"ID": "r1"}],
        }
        client.get_bucket_encryption.return_value = {
            "ServerSideEncryptionConfiguration": {
                "Rules": [{"ApplyServerSideEncryptionByDefault": {"SSEAlgorithm": "AES256"}}]
            },
        }

        with patch.dict(
            "sys.modules",
            {"boto3": SimpleNamespace(client=lambda *a, **k: client)},
        ):
            report = readiness.evaluate_object_storage_readiness(_settings())

        assert report.backend_type == "s3"
        assert report.ready is True
        statuses = {g.name: g.status for g in report.gates}
        assert statuses["versioning"] == readiness.STATUS_OK
        assert statuses["replication"] == readiness.STATUS_OK
        assert statuses["lifecycle"] == readiness.STATUS_OK
        assert statuses["default_encryption"] == readiness.STATUS_OK

    def test_failed_gate_blocks_ready(self):
        client = MagicMock()
        # Replication rules all disabled — the dangerous false-
        # confidence shape that should fail the rollup.
        client.get_bucket_versioning.return_value = {"Status": "Enabled"}
        client.get_bucket_replication.return_value = {
            "ReplicationConfiguration": {"Rules": [{"Status": "Disabled"}]},
        }
        client.get_bucket_lifecycle_configuration.side_effect = _client_error(
            "NoSuchLifecycleConfiguration"
        )
        client.get_bucket_encryption.side_effect = _client_error(
            "ServerSideEncryptionConfigurationNotFoundError"
        )

        with patch.dict(
            "sys.modules",
            {"boto3": SimpleNamespace(client=lambda *a, **k: client)},
        ):
            report = readiness.evaluate_object_storage_readiness(_settings())

        assert report.ready is False  # replication failure blocks


class TestErrorCodeExtraction:
    def test_extracts_from_response(self):
        err = _client_error("AccessDenied")
        assert readiness._error_code(err) == "AccessDenied"

    def test_falls_back_to_type_name(self):
        err = ValueError("nope")
        assert readiness._error_code(err) == "ValueError"

    def test_handles_missing_response_attr(self):
        err = Exception("plain")
        assert readiness._error_code(err) == "Exception"


def test_package_imports_first_in_a_fresh_process() -> None:
    """``object_storage`` must be importable as the first Lodge module loaded.

    Its Azure and S3 backends need the asset-graph deadline, and that package's
    __init__ builds the graph runtime, which reaches back into
    ``backend.modules.assets`` -- which imports this package. Bound at module
    scope the edge closed into a cycle, and anything whose import order put
    ``object_storage`` first died on a partially initialised module. Building
    the scheduler registry in a fresh process was one such caller.

    A subprocess is the point: in-process any earlier test has already loaded
    the modules, and the assertion would pass on an import order that fails
    for real.
    """
    import os
    import subprocess
    import sys

    completed = subprocess.run(
        [sys.executable, "-c", "import backend.modules.object_storage as m; m.get_object_storage"],
        capture_output=True,
        text=True,
        env=os.environ.copy(),
        timeout=180,
    )
    assert completed.returncode == 0, completed.stderr
