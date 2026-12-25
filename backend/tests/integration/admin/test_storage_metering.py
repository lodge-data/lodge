"""Integration tests for the storage_bytes gauge sampler."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

import pytest
from sqlmodel import Session, select

from backend.config import settings
from backend.models.usage.events import UsageEvent
from backend.modules.metering import METRIC_STORAGE_BYTES
from backend.modules.metering.storage_sampler import sample_storage_bytes
from backend.modules.object_storage.base import (
    ObjectStorageBackend,
    ObjectStorageHealth,
    StorageUsage,
    StoredObject,
)

pytestmark = pytest.mark.integration


@contextmanager
def _metering_on() -> Iterator[None]:
    prior = settings.metering_enabled
    settings.metering_enabled = True
    try:
        yield
    finally:
        settings.metering_enabled = prior


class _FakeBackend(ObjectStorageBackend):
    """Minimal ObjectStorageBackend implementation for sampler tests.

    Only ``usage()`` matters for the sampler — every other ABC method
    raises so a future regression that calls them through the
    sampler surfaces immediately.
    """

    def __init__(self, *, usage: StorageUsage) -> None:
        self._usage = usage

    def usage(self, *, complete: bool = False) -> StorageUsage:
        return self._usage

    def put(self, *args: object, **kwargs: object) -> StoredObject:  # type: ignore[override]
        raise NotImplementedError

    def get(self, *args: object, **kwargs: object) -> bytes:  # type: ignore[override]
        raise NotImplementedError

    def stored_size(self, *args: object, **kwargs: object) -> int:  # type: ignore[override]
        raise NotImplementedError

    def delete(self, *args: object, **kwargs: object) -> None:  # type: ignore[override]
        raise NotImplementedError

    def exists(self, *args: object, **kwargs: object) -> bool:  # type: ignore[override]
        raise NotImplementedError

    def list(self, *args: object, **kwargs: object) -> Iterator[str]:  # type: ignore[override]
        raise NotImplementedError

    def health_check(self) -> ObjectStorageHealth:  # type: ignore[override]
        raise NotImplementedError

    def generate_download_url(self, *args: object, **kwargs: object) -> str:  # type: ignore[override]
        raise NotImplementedError


class _RaisingBackend(ObjectStorageBackend):
    """Backend whose ``usage()`` raises — exercises the
    fail-safe skip path."""

    def usage(self, *, complete: bool = False) -> StorageUsage:
        raise RuntimeError("simulated storage probe failure")

    def put(self, *args: object, **kwargs: object) -> StoredObject:  # type: ignore[override]
        raise NotImplementedError

    def get(self, *args: object, **kwargs: object) -> bytes:  # type: ignore[override]
        raise NotImplementedError

    def stored_size(self, *args: object, **kwargs: object) -> int:  # type: ignore[override]
        raise NotImplementedError

    def delete(self, *args: object, **kwargs: object) -> None:  # type: ignore[override]
        raise NotImplementedError

    def exists(self, *args: object, **kwargs: object) -> bool:  # type: ignore[override]
        raise NotImplementedError

    def list(self, *args: object, **kwargs: object) -> Iterator[str]:  # type: ignore[override]
        raise NotImplementedError

    def health_check(self) -> ObjectStorageHealth:  # type: ignore[override]
        raise NotImplementedError

    def generate_download_url(self, *args: object, **kwargs: object) -> str:  # type: ignore[override]
        raise NotImplementedError


@pytest.fixture(autouse=True)
def _snapshot_usage_events(db_session: Session) -> None:
    db_session.info["prior_usage_event_ids"] = set(db_session.scalars(select(UsageEvent.id)))


def _all_events(session: Session) -> list[UsageEvent]:
    prior = session.info["prior_usage_event_ids"]
    return [event for event in session.scalars(select(UsageEvent)) if event.id not in prior]


class TestRecordsGaugeSample:
    def test_writes_event_with_total_bytes_as_quantity(self, db_session: Session) -> None:
        backend = _FakeBackend(
            usage=StorageUsage(
                backend_type="local",
                total_bytes=12_345,
                object_count=42,
                reserved_keys_excluded=2,
                truncated=False,
            )
        )
        with _metering_on():
            recorded = sample_storage_bytes(db_session, backend=backend)
        assert recorded == 12_345
        events = _all_events(db_session)
        assert len(events) == 1
        ev = events[0]
        assert ev.metric == METRIC_STORAGE_BYTES
        assert ev.quantity == 12_345
        # Instance-level gauge — tenant_id None before per-tenant gauge scoping.
        assert ev.tenant_id is None

    def test_backend_type_capped_at_64_chars(self, db_session: Session) -> None:
        # Defense-in-depth: a future composite backend wrapper
        # returning a 200-char chained label can't bloat the JSONB
        # row. Today's backends return short literals; this guard
        # is for a future regression.
        long_label = "x" * 200
        backend = _FakeBackend(
            usage=StorageUsage(
                backend_type=long_label,
                total_bytes=1,
                object_count=1,
            )
        )
        with _metering_on():
            sample_storage_bytes(db_session, backend=backend)
        events = _all_events(db_session)
        assert len(events) == 1
        details = events[0].details
        assert details is not None
        assert len(details["backend_type"]) == 64

    def test_details_carry_backend_metadata(self, db_session: Session) -> None:
        backend = _FakeBackend(
            usage=StorageUsage(
                backend_type="s3",
                total_bytes=999,
                object_count=10,
                reserved_keys_excluded=1,
                truncated=False,
            )
        )
        with _metering_on():
            sample_storage_bytes(db_session, backend=backend)
        events = _all_events(db_session)
        assert len(events) == 1
        details = events[0].details
        assert details is not None
        assert details["backend_type"] == "s3"
        assert details["object_count"] == 10
        assert details["reserved_keys_excluded"] == 1
        assert details["truncated"] is False

    def test_incomplete_sample_keeps_the_last_complete_gauge(self, db_session: Session) -> None:
        with _metering_on():
            sample_storage_bytes(
                db_session,
                backend=_FakeBackend(
                    usage=StorageUsage(
                        backend_type="s3",
                        total_bytes=999,
                        object_count=10,
                    )
                ),
            )
            result = sample_storage_bytes(
                db_session,
                backend=_FakeBackend(
                    usage=StorageUsage(
                        backend_type="s3",
                        total_bytes=5,
                        object_count=1,
                        truncated=True,
                    )
                ),
            )
        assert result is None
        events = _all_events(db_session)
        assert len(events) == 1
        assert events[0].quantity == 999

    def test_zero_bytes_recorded(self, db_session: Session) -> None:
        # An empty backend records a zero-quantity gauge — that's a
        # valid sample, not an absence-of-signal. Distinct from
        # COUNTER metrics where zero is skipped: a gauge dipping to
        # zero is meaningful (e.g. tenant evacuation cleared all
        # objects).
        backend = _FakeBackend(
            usage=StorageUsage(
                backend_type="local",
                total_bytes=0,
                object_count=0,
            )
        )
        with _metering_on():
            sample_storage_bytes(db_session, backend=backend)
        events = _all_events(db_session)
        assert len(events) == 1
        assert events[0].quantity == 0


class TestDisabledByDefault:
    def test_no_event_when_metering_disabled(self, db_session: Session) -> None:
        # Default settings has metering_enabled=False; sampler
        # short-circuits.
        backend = _FakeBackend(
            usage=StorageUsage(
                backend_type="local",
                total_bytes=42,
                object_count=1,
            )
        )
        recorded = sample_storage_bytes(db_session, backend=backend)
        assert recorded is None
        assert _all_events(db_session) == []


class TestFailureIsolation:
    def test_backend_usage_raise_skips_event(self, db_session: Session) -> None:
        # A flaky storage probe must NEVER raise out of the
        # sampler. The next tick will retry; missing one sample
        # is preferable to crashing the scheduler.
        backend = _RaisingBackend()
        with _metering_on():
            recorded = sample_storage_bytes(db_session, backend=backend)
        assert recorded is None
        assert _all_events(db_session) == []

    def test_negative_bytes_refused(self, db_session: Session) -> None:
        # Defensive: backends should never report negative sizes.
        # If one ever did (corrupt FS metadata or SDK bug), we
        # log + skip so a billing-poisoning row never lands.
        backend = _FakeBackend(
            usage=StorageUsage(
                backend_type="local",
                total_bytes=-1,
                object_count=0,
            )
        )
        with _metering_on():
            recorded = sample_storage_bytes(db_session, backend=backend)
        assert recorded is None
        assert _all_events(db_session) == []


class TestFactoryFallback:
    def test_unconfigured_factory_does_not_raise(
        self, db_session: Session, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # If the sampler is invoked without an injected backend AND
        # the configured factory raises (mid-deployment, missing
        # creds, MinIO not reachable), the sampler must skip
        # cleanly rather than crash the scheduler.
        import backend.modules.metering.storage_sampler as storage_sampler

        def boom() -> ObjectStorageBackend:
            raise RuntimeError("simulated factory failure")

        monkeypatch.setattr(storage_sampler, "get_object_storage", boom)

        with _metering_on():
            recorded = sample_storage_bytes(db_session)
        assert recorded is None
        assert _all_events(db_session) == []
