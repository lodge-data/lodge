"""Unit tests for PITR WAL archive retention checks."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from backend.core.ops.pitr import archive_retention

pytestmark = pytest.mark.unit


def _client_error(code: str) -> Exception:
    err = Exception(f"fake {code}")
    err.response = {"Error": {"Code": code}}  # type: ignore[attr-defined]
    return err


class TestS3ArchiveLocation:
    def test_parses_bucket_and_normalized_prefix(self):
        location = archive_retention._parse_s3_archive_location("s3://bucket/wal")
        assert location == archive_retention.S3ArchiveLocation(
            bucket="bucket",
            prefix="wal/",
        )

    def test_bucket_only_prefix_is_empty(self):
        location = archive_retention._parse_s3_archive_location("s3://bucket")
        assert location == archive_retention.S3ArchiveLocation(bucket="bucket", prefix="")

    def test_rejects_non_s3_uri(self):
        assert archive_retention._parse_s3_archive_location("gs://bucket/wal") is None


class TestLifecycleRuleMatching:
    def test_empty_filter_covers_archive_prefix(self):
        rule = {"Status": "Enabled", "Filter": {}}
        assert archive_retention._rule_covers_prefix(rule, "wal/")

    def test_filter_prefix_covers_child_archive_prefix(self):
        rule = {"Status": "Enabled", "Filter": {"Prefix": "wal"}}
        assert archive_retention._rule_covers_prefix(rule, "wal/tenant-a/")

    def test_child_rule_prefix_does_not_cover_parent_archive_prefix(self):
        rule = {"Status": "Enabled", "Filter": {"Prefix": "wal/basebackups"}}
        assert not archive_retention._rule_covers_prefix(rule, "wal/")

    def test_unrelated_prefix_does_not_cover_archive(self):
        rule = {"Status": "Enabled", "Filter": {"Prefix": "objects/"}}
        assert not archive_retention._rule_covers_prefix(rule, "wal/")


class TestS3RetentionEvaluation:
    def test_no_lifecycle_is_warning(self):
        client = MagicMock()
        client.get_bucket_lifecycle_configuration.side_effect = _client_error(
            "NoSuchLifecycleConfiguration"
        )

        with patch.dict("sys.modules", {"boto3": SimpleNamespace(client=lambda *_: client)}):
            report = archive_retention._evaluate_s3_archive_retention(
                archive_retention.S3ArchiveLocation(bucket="b", prefix="wal/")
            )

        assert report.status == archive_retention.STATUS_WARNING
        assert report.value == "not configured"

    def test_matching_current_and_noncurrent_expiration_is_ok(self):
        client = MagicMock()
        client.get_bucket_lifecycle_configuration.return_value = {
            "Rules": [
                {
                    "ID": "expire-wal",
                    "Status": "Enabled",
                    "Filter": {"Prefix": "wal/"},
                    "Expiration": {"Days": 7},
                    "NoncurrentVersionExpiration": {"NoncurrentDays": 7},
                }
            ]
        }

        with patch.dict("sys.modules", {"boto3": SimpleNamespace(client=lambda *_: client)}):
            report = archive_retention._evaluate_s3_archive_retention(
                archive_retention.S3ArchiveLocation(bucket="b", prefix="wal/")
            )

        assert report.status == archive_retention.STATUS_OK

    def test_missing_noncurrent_expiration_is_warning(self):
        client = MagicMock()
        client.get_bucket_lifecycle_configuration.return_value = {
            "Rules": [
                {
                    "ID": "expire-wal-current",
                    "Status": "Enabled",
                    "Filter": {"Prefix": "wal/"},
                    "Expiration": {"Days": 7},
                }
            ]
        }

        with patch.dict("sys.modules", {"boto3": SimpleNamespace(client=lambda *_: client)}):
            report = archive_retention._evaluate_s3_archive_retention(
                archive_retention.S3ArchiveLocation(bucket="b", prefix="wal/")
            )

        assert report.status == archive_retention.STATUS_WARNING
        assert "NoncurrentVersionExpiration" in (report.value or "")

    def test_unrelated_rule_is_warning(self):
        client = MagicMock()
        client.get_bucket_lifecycle_configuration.return_value = {
            "Rules": [
                {
                    "ID": "expire-objects",
                    "Status": "Enabled",
                    "Filter": {"Prefix": "objects/"},
                    "Expiration": {"Days": 30},
                    "NoncurrentVersionExpiration": {"NoncurrentDays": 30},
                }
            ]
        }

        with patch.dict("sys.modules", {"boto3": SimpleNamespace(client=lambda *_: client)}):
            report = archive_retention._evaluate_s3_archive_retention(
                archive_retention.S3ArchiveLocation(bucket="b", prefix="wal/")
            )

        assert report.status == archive_retention.STATUS_WARNING
        assert report.value == "no matching rule"


class TestArchiveRetentionEvaluation:
    def test_invalid_s3_prefix_is_failed(self):
        with patch.dict("os.environ", {"WALG_S3_PREFIX": "not-s3"}, clear=True):
            report = archive_retention.evaluate_archive_retention()

        assert report.status == archive_retention.STATUS_FAILED

    def test_non_s3_destination_is_warning(self):
        with patch.dict("os.environ", {"WALG_FILE_PREFIX": "/archives/wal"}, clear=True):
            report = archive_retention.evaluate_archive_retention()

        assert report.status == archive_retention.STATUS_WARNING
        assert report.value == "not checked"
