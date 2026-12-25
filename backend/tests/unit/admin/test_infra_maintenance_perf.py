"""Unit tests for maintenance throughput, storage usage bounds, and chunked health commits."""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from unittest.mock import MagicMock

from backend.api.admin.operations import health as admin_health
from backend.config.scheduler import SchedulerSettings
from backend.core.ops.tasks.system import health as system_health
from backend.modules.object_storage import azure as azure_storage
from backend.modules.object_storage import s3 as s3_storage
from backend.modules.object_storage.base import StorageUsage


def test_audit_chain_verify_default_cron_runs_every_six_hours() -> None:
    assert SchedulerSettings().scheduled_audit_chain_verify_cron == "0 */6 * * *"


def test_azure_interactive_usage_stops_at_wall_clock_deadline_while_complete_walks_all(
    monkeypatch,
) -> None:
    backend = azure_storage.AzureBlobBackend.__new__(azure_storage.AzureBlobBackend)
    blobs = [SimpleNamespace(name=f"k/{i}", size=10) for i in range(5)]
    backend._container = SimpleNamespace(list_blobs=lambda **_kw: iter(blobs))
    backend._container_name = "test-container"

    ticks = iter([0.0, 1.0, 9.0, 10.0])
    monkeypatch.setattr(azure_storage.time, "monotonic", lambda: next(ticks))
    monkeypatch.setattr(azure_storage, "_USAGE_INTERACTIVE_MAX_SECONDS", 8.0)

    interactive = backend.usage_for_prefix("")
    assert interactive.truncated is True
    assert interactive.object_count == 2
    assert interactive.total_bytes == 20

    complete = backend.usage_for_prefix("", complete=True)
    assert complete.truncated is False
    assert complete.object_count == 5
    assert complete.total_bytes == 50


def test_s3_interactive_usage_stops_at_wall_clock_deadline_while_complete_walks_all(
    monkeypatch,
) -> None:
    backend = s3_storage.S3Backend.__new__(s3_storage.S3Backend)
    pages = [{"Contents": [{"Key": f"k/{i}", "Size": 10} for i in range(5)]}]
    paginator = SimpleNamespace(paginate=lambda **_kw: iter(pages))
    backend._client = SimpleNamespace(get_paginator=lambda _name: paginator)
    backend._bucket = "test-bucket"
    backend._client_error_cls = RuntimeError

    ticks = iter([0.0, 1.0, 9.0, 10.0])
    monkeypatch.setattr(s3_storage.time, "monotonic", lambda: next(ticks))
    monkeypatch.setattr(s3_storage, "_USAGE_INTERACTIVE_MAX_SECONDS", 8.0)

    interactive = backend.usage_for_prefix("")
    assert interactive.truncated is True
    assert interactive.object_count == 2
    assert interactive.total_bytes == 20

    complete = backend.usage_for_prefix("", complete=True)
    assert complete.truncated is False
    assert complete.object_count == 5
    assert complete.total_bytes == 50


def test_admin_object_storage_usage_caches_healthy_response_within_ttl(monkeypatch) -> None:
    admin_health._clear_object_storage_usage_cache()
    calls = 0

    class FakeBackend:
        def usage(self) -> StorageUsage:
            nonlocal calls
            calls += 1
            return StorageUsage("azure", total_bytes=42, object_count=3)

    fake = FakeBackend()
    monkeypatch.setattr("backend.modules.object_storage.get_object_storage", lambda: fake)
    first = admin_health.object_storage_usage(_admin=MagicMock())
    second = admin_health.object_storage_usage(_admin=MagicMock())
    assert first == second
    assert first.total_bytes == 42
    assert calls == 1
    admin_health._clear_object_storage_usage_cache()


def test_scheduled_health_compute_commits_in_bounded_chunks(monkeypatch) -> None:
    assert system_health._MAX_ASSETS_PER_RUN == 500
    session = MagicMock()
    assets = [(SimpleNamespace(tenant_id=uuid.uuid4()), None) for _ in range(55)]
    monkeypatch.setattr(system_health, "compute_asset_health", lambda *_a, **_kw: 2)

    metrics, failed, processed = system_health._compute_batch(
        session,
        assets,
        commit_every=25,
    )
    assert metrics == 110
    assert failed == 0
    assert processed == 55
    assert session.commit.call_count == 2
