"""Tests for Google Drive source class contracts."""

from __future__ import annotations

import pytest

from backend.core.connectors.sources.google_drive import GoogleDriveSource

pytestmark = pytest.mark.unit


class TestGoogleDriveSourceClassContract:
    """The stream-level tests cover record-yielding behavior exhaustively.

    These tests pin the class-level contract that future edits should not break
    silently.
    """

    def test_connector_type_is_google_drive(self):
        assert GoogleDriveSource.connector_type == "google_drive"

    def test_repr_does_not_leak_credentials(self):
        """Source.__repr__ must exclude the credentials dict to prevent
        accidental logging of secrets. Uses the fake stream class
        directly so we don't import googleapiclient."""
        from backend.core.connectors.sources.base import ConfigSpec, Source, Stream

        class _FakeSource(Source):
            connector_type = "_fake"

            def check_connection(self):
                return True, None

            def streams(self) -> list[Stream]:
                return []

            @classmethod
            def spec(cls) -> ConfigSpec:
                return ConfigSpec(
                    connector_type=cls.connector_type,
                    display_name="Fake",
                    config_schema={"type": "object", "properties": {}},
                    credentials_schema={"type": "object", "properties": {}},
                )

        # Sentinel string: shaped like an ordinary test value, not a
        # credential, so secret-scanning tools don't flag this file.
        sentinel_value = "sentinel-string-should-not-appear-in-repr"
        src = _FakeSource(
            credentials={"refresh_token": sentinel_value},
            config={"folder_id": "root"},
        )
        repr_str = repr(src)
        assert sentinel_value not in repr_str
        assert "_FakeSource" in repr_str
        assert "_fake" in repr_str
