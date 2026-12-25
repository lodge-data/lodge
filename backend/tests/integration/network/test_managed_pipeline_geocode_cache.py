from __future__ import annotations

import uuid
from collections.abc import Sequence

import pytest
from sqlmodel import Session, col, select

from backend.models.pipelines.provider_caches import ManagedProviderCache
from backend.models.tenants.tenants import Tenant
from backend.models.usage.events import UsageEvent
from backend.modules.managed_pipelines.enrichment_providers import (
    EnrichmentProviderError,
    GeocodeOutcome,
    GeocodeResult,
)
from backend.modules.managed_pipelines.geocoding import resolve_geocoding_queries
from backend.modules.metering import METRIC_EXTERNAL_PROVIDER_REQUESTS

pytestmark = pytest.mark.integration


class _Geocoder:
    provider_name = "test_maps"
    batch_size = 100

    def __init__(
        self,
        results: dict[str, GeocodeOutcome],
        *,
        cache_version: str = "v1",
    ) -> None:
        self.results = results
        self.cache_version = cache_version
        self.calls: list[list[str]] = []

    @property
    def cache_contract(self) -> dict[str, str]:
        return {"version": self.cache_version}

    def geocode_batch(self, queries: Sequence[str]) -> dict[str, GeocodeOutcome]:
        self.calls.append(list(queries))
        return {query: self.results.get(query) for query in queries}


def test_geocode_results_and_misses_are_cached_and_metered(db_session: Session) -> None:
    tenant_id = uuid.uuid4()
    db_session.add(Tenant(id=tenant_id, name=f"Geocode {tenant_id}", slug=str(tenant_id)))
    db_session.flush()
    geocoder = _Geocoder(
        {
            "School A Taipei": GeocodeResult(25.0, 121.5, "School A"),
            "School B Taipei": None,
        }
    )

    first = resolve_geocoding_queries(
        db_session,
        tenant_id=tenant_id,
        project_id=None,
        queries=["School A  Taipei", "School B Taipei", "School A Taipei"],
        geocoder=geocoder,
    )
    second = resolve_geocoding_queries(
        db_session,
        tenant_id=tenant_id,
        project_id=None,
        queries=["School A Taipei", "School B Taipei"],
        geocoder=geocoder,
    )

    assert geocoder.calls == [["School A Taipei", "School B Taipei"]]
    assert first.provider_requests == 2
    assert first.cache_hits == 0
    assert second.provider_requests == 0
    assert second.cache_hits == 2
    assert second.outcomes["School A Taipei"] == GeocodeResult(25.0, 121.5, "School A")
    assert second.outcomes["School B Taipei"] is None
    caches = db_session.scalars(
        select(ManagedProviderCache).where(col(ManagedProviderCache.tenant_id).is_(None))
    ).all()
    assert {row.status for row in caches} == {"ok", "not_found"}
    events = db_session.scalars(
        select(UsageEvent).where(col(UsageEvent.tenant_id) == tenant_id)
    ).all()
    assert [(event.metric, event.quantity) for event in events] == [
        (METRIC_EXTERNAL_PROVIDER_REQUESTS, 2)
    ]
    assert events[0].details == {
        "provider": "test_maps",
        "operation": "geocode",
        "cache_hits": 0,
    }


def test_cache_is_shared_across_tenants_but_usage_stays_attributed(
    db_session: Session,
) -> None:
    first_tenant = uuid.uuid4()
    second_tenant = uuid.uuid4()
    for tenant_id in (first_tenant, second_tenant):
        db_session.add(Tenant(id=tenant_id, name=f"Geocode {tenant_id}", slug=str(tenant_id)))
    db_session.flush()
    geocoder = _Geocoder({"Taipei": GeocodeResult(25.0, 121.5, "Taipei")})

    resolve_geocoding_queries(
        db_session,
        tenant_id=first_tenant,
        project_id=None,
        queries=["Taipei"],
        geocoder=geocoder,
    )
    result = resolve_geocoding_queries(
        db_session,
        tenant_id=second_tenant,
        project_id=None,
        queries=["Taipei"],
        geocoder=geocoder,
    )

    assert geocoder.calls == [["Taipei"]]
    assert result.cache_hits == 1
    assert result.provider_requests == 0
    events = db_session.scalars(select(UsageEvent)).all()
    assert [(event.tenant_id, event.quantity) for event in events] == [(first_tenant, 1)]


def test_cache_is_separated_by_provider_contract(db_session: Session) -> None:
    tenant_id = uuid.uuid4()
    db_session.add(Tenant(id=tenant_id, name=f"Geocode {tenant_id}", slug=str(tenant_id)))
    db_session.flush()
    first = _Geocoder({"Taipei": GeocodeResult(25.0, 121.5, "Taipei v1")}, cache_version="v1")
    second = _Geocoder({"Taipei": GeocodeResult(25.1, 121.6, "Taipei v2")}, cache_version="v2")

    resolve_geocoding_queries(
        db_session,
        tenant_id=tenant_id,
        project_id=None,
        queries=["Taipei"],
        geocoder=first,
    )
    result = resolve_geocoding_queries(
        db_session,
        tenant_id=tenant_id,
        project_id=None,
        queries=["Taipei"],
        geocoder=second,
    )

    assert first.calls == [["Taipei"]]
    assert second.calls == [["Taipei"]]
    assert result.provider_requests == 1
    assert result.outcomes["Taipei"] == GeocodeResult(25.1, 121.6, "Taipei v2")


def test_provider_errors_are_not_cached(db_session: Session) -> None:
    tenant_id = uuid.uuid4()
    db_session.add(Tenant(id=tenant_id, name=f"Geocode {tenant_id}", slug=str(tenant_id)))
    db_session.flush()
    geocoder = _Geocoder({"bad": EnrichmentProviderError("temporary failure")})

    resolve_geocoding_queries(
        db_session,
        tenant_id=tenant_id,
        project_id=None,
        queries=["bad"],
        geocoder=geocoder,
    )
    resolve_geocoding_queries(
        db_session,
        tenant_id=tenant_id,
        project_id=None,
        queries=["bad"],
        geocoder=geocoder,
    )

    assert geocoder.calls == [["bad"], ["bad"]]
    assert (
        db_session.scalar(
            select(ManagedProviderCache).where(col(ManagedProviderCache.tenant_id).is_(None))
        )
        is None
    )
