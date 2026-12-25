"""The storage factory memoizes backends per configuration.

SDK clients carry credential token caches and pooled TLS connections;
rebuilding one per call made every blob read pay a fresh credential probe +
handshake (the dominant constant measured in avatar serving latency).
"""

from __future__ import annotations

import pytest

from backend.config import Settings
from backend.modules.object_storage import factory


@pytest.fixture(autouse=True)
def _clean_cache():
    factory.reset_object_storage_cache_for_tests()
    yield
    factory.reset_object_storage_cache_for_tests()


def _local_settings(tmp_path, **overrides) -> Settings:
    values = {
        "object_storage_backend": "local",
        "object_storage_local_root": str(tmp_path),
        "secret_key": "test-secret-key-for-signing-12345678",
    }
    values.update(overrides)
    return Settings(**values)


def test_same_configuration_returns_the_same_backend(tmp_path) -> None:
    settings = _local_settings(tmp_path)
    first = factory.get_object_storage(settings)
    second = factory.get_object_storage(settings)
    assert first is second


def test_changed_configuration_builds_a_fresh_backend(tmp_path) -> None:
    first = factory.get_object_storage(_local_settings(tmp_path))
    other_root = tmp_path / "elsewhere"
    other_root.mkdir()
    second = factory.get_object_storage(_local_settings(other_root))
    assert first is not second


def test_mutating_a_settings_object_invalidates_the_cache(tmp_path) -> None:
    settings = _local_settings(tmp_path)
    first = factory.get_object_storage(settings)
    other_root = tmp_path / "moved"
    other_root.mkdir()
    settings.object_storage_local_root = str(other_root)
    second = factory.get_object_storage(settings)
    assert first is not second
