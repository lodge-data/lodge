"""Tests for the Source / Stream / SourceRegistry abstractions.

These classes are the foundation for a pluggable
connector system. The tests here lock the ABC shape and registry
contract so later sources that add OneDrive, Postgres, etc. have a
clear behavioral target.
"""

from __future__ import annotations

from typing import Any, AsyncIterator, Optional

import pytest

from backend.core.connectors.sources.base import (
    ConfigSpec,
    ConnectorError,
    Source,
    Stream,
    StreamRecord,
    SyncMode,
)
from backend.core.connectors.sources.registry import (
    SourceRegistryError,
    _SourceRegistry,
)

pytestmark = pytest.mark.unit


class _FakeStream(Stream):
    name = "fake"
    primary_key = "id"
    cursor_field = None
    state_mode = "external"

    def __init__(self, records: list[dict[str, Any]]) -> None:
        self._records = records

    async def read_records(
        self,
        sync_mode: SyncMode,
        stream_state: Optional[dict[str, Any]] = None,
    ) -> AsyncIterator[StreamRecord]:
        del sync_mode, stream_state
        for data in self._records:
            yield StreamRecord(data=data)


class _FakeSource(Source):
    connector_type = "fake"
    OUTPUT_KINDS = ("documents",)

    def check_connection(self) -> tuple[bool, Optional[str]]:
        return True, None

    def streams(self) -> list[Stream]:
        return [_FakeStream([{"id": 1}, {"id": 2}])]

    @classmethod
    def spec(cls) -> ConfigSpec:
        return ConfigSpec(
            connector_type=cls.connector_type,
            display_name="Fake",
            config_schema={"type": "object", "properties": {}},
            credentials_schema={"type": "object", "properties": {}},
        )


class TestSyncMode:
    def test_string_values(self):
        assert SyncMode.FULL_REFRESH.value == "full_refresh"
        assert SyncMode.INCREMENTAL.value == "incremental"


class TestStreamRecord:
    def test_defaults_file_info_to_none(self):
        record = StreamRecord(data={"hello": "world"})
        assert record.file_info is None
        assert record.data == {"hello": "world"}

    def test_emitted_at_is_auto_populated(self):
        record = StreamRecord(data={})
        assert record.emitted_at is not None


class TestStream:
    @pytest.mark.asyncio
    async def test_iterates_records(self):
        stream = _FakeStream([{"id": 1}, {"id": 2}])
        collected = [r async for r in stream.read_records(SyncMode.FULL_REFRESH)]
        assert len(collected) == 2
        assert collected[0].data == {"id": 1}

    def test_default_get_updated_state_passes_through(self):
        stream = _FakeStream([])
        assert stream.get_updated_state({"cursor": 5}, {"cursor": 10}) == {"cursor": 5}
        assert stream.get_updated_state(None, {}) == {}


class TestSource:
    def test_instantiation_captures_credentials_and_config(self):
        src = _FakeSource(credentials={"token": "abc"}, config={"scope": "test"})
        assert src.credentials == {"token": "abc"}
        assert src.config == {"scope": "test"}

    def test_streams_returns_list_of_streams(self):
        src = _FakeSource(credentials={}, config={})
        streams = src.streams()
        assert len(streams) == 1
        assert isinstance(streams[0], Stream)

    def test_default_categorize_error_returns_unknown(self):
        src = _FakeSource(credentials={}, config={})
        err = src.categorize_error(ValueError("boom"))
        assert isinstance(err, ConnectorError)
        assert err.kind == "unknown"
        assert err.is_terminal is False
        assert err.message is not None
        assert "boom" in err.message


class TestSourceRegistry:
    """Uses a fresh local registry per test to avoid touching the
    module-level singleton.
    """

    def test_register_and_get(self):
        registry = _SourceRegistry()
        registry.register(_FakeSource)
        assert registry.get("fake") is _FakeSource

    def test_list_types_is_sorted(self):
        registry = _SourceRegistry()

        class SrcA(_FakeSource):
            connector_type = "a_source"

        class SrcB(_FakeSource):
            connector_type = "b_source"

        registry.register(SrcB)
        registry.register(SrcA)
        assert registry.list_types() == ["a_source", "b_source"]

    def test_get_unknown_raises(self):
        registry = _SourceRegistry()
        with pytest.raises(SourceRegistryError) as exc_info:
            registry.get("does_not_exist")
        assert "does_not_exist" in str(exc_info.value)

    def test_register_missing_connector_type_raises(self):
        class BadSource(Source):
            connector_type = ""  # empty string is rejected

            def check_connection(self):
                return True, None

            def streams(self):
                return []

            @classmethod
            def spec(cls):
                return ConfigSpec(
                    connector_type=cls.connector_type,
                    display_name="Bad",
                    config_schema={"type": "object", "properties": {}},
                    credentials_schema={"type": "object", "properties": {}},
                )

        registry = _SourceRegistry()
        with pytest.raises(SourceRegistryError):
            registry.register(BadSource)

    def test_double_register_same_type_different_class_raises(self):
        registry = _SourceRegistry()

        class FirstSource(_FakeSource):
            connector_type = "dup"

        class SecondSource(_FakeSource):
            connector_type = "dup"

        registry.register(FirstSource)
        with pytest.raises(SourceRegistryError) as exc_info:
            registry.register(SecondSource)
        assert "already registered" in str(exc_info.value)

    def test_double_register_same_class_is_idempotent(self):
        """Re-importing a module shouldn't blow up the registry."""
        registry = _SourceRegistry()
        registry.register(_FakeSource)
        # Re-registering the SAME class must not raise.
        registry.register(_FakeSource)
        assert registry.get("fake") is _FakeSource
