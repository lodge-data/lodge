"""Durable, metered geocoding for managed-pipeline rows."""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import timedelta
from typing import cast

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlmodel import Session, col

from backend.config import settings
from backend.models.base import utcnow
from backend.models.pipelines.provider_caches import ManagedProviderCache
from backend.modules.managed_pipelines.enrichment_providers import (
    AzureMapsGeocoder,
    EnrichmentAuthError,
    EnrichmentProviderError,
    GeocodeOutcome,
    Geocoder,
    GeocodeResult,
    NominatimGeocoder,
)
from backend.modules.metering import (
    METRIC_EXTERNAL_PROVIDER_REQUESTS,
    record_usage,
)

_OPERATION_KIND = "geocode"
_CACHE_STATUS_OK = "ok"
_CACHE_STATUS_NOT_FOUND = "not_found"


class GeocodingCancelled(Exception):
    """Raised between provider batches after an operator cancellation."""


@dataclass(frozen=True)
class GeocodingResolution:
    provider: str
    outcomes: dict[str, GeocodeOutcome]
    cache_hits: int
    provider_requests: int


def build_geocoder() -> Geocoder:
    provider = settings.geocode_default_provider
    if provider == "azure_maps":
        return AzureMapsGeocoder(
            client_id=settings.azure_maps_client_id,
            api_version=settings.azure_maps_api_version,
        )
    if provider == "nominatim":
        return NominatimGeocoder()
    raise EnrichmentAuthError(f"unsupported geocoding provider {provider!r}")


def resolve_geocoding_queries(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID | None,
    queries: Iterable[str],
    should_cancel: Callable[[], bool] | None = None,
    geocoder: Geocoder | None = None,
) -> GeocodingResolution:
    """Resolve unique queries through the shared durable cache and provider.

    This helper owns commits for cache and usage rows. Provider usage remains
    attributed to the tenant and project that caused a cache miss even if later
    pipeline-output persistence fails, and no database transaction is held open
    during an external HTTP request.
    """

    provider = geocoder or build_geocoder()
    unique_queries = list(dict.fromkeys(normalize_geocode_query(query) for query in queries))
    unique_queries = [query for query in unique_queries if query]
    if not unique_queries:
        return GeocodingResolution(provider.provider_name, {}, 0, 0)

    config_hash = _stable_hash({"provider": provider.provider_name, **provider.cache_contract})
    query_by_hash = {_query_hash(query): query for query in unique_queries}
    cached = _load_cache(
        session,
        provider=provider.provider_name,
        config_hash=config_hash,
        query_hashes=set(query_by_hash),
    )
    # Release the connection before provider calls. The worker may otherwise
    # hold an idle managed-Postgres SSL connection throughout a slow batch.
    session.commit()

    outcomes: dict[str, GeocodeOutcome] = {}
    for query_hash, cache_row in cached.items():
        query = query_by_hash[query_hash]
        decoded = _decode_cache(cache_row)
        if decoded is not _INVALID_CACHE:
            outcomes[query] = cast(GeocodeOutcome, decoded)

    misses = [query for query in unique_queries if query not in outcomes]
    provider_requests = 0
    for batch in _chunks(misses, provider.batch_size):
        if should_cancel is not None and should_cancel():
            raise GeocodingCancelled
        provider_requests += len(batch)
        try:
            from backend.modules.metering.operation import resource_operation

            with resource_operation(
                metric="external_provider_requests",
                quantity=len(batch),
                operation=f"{provider.provider_name}.geocode",
                session=session,
                tenant_id=tenant_id,
                project_id=project_id,
            ):
                batch_outcomes = provider.geocode_batch(batch)
        except EnrichmentAuthError:
            raise
        except EnrichmentProviderError as exc:
            batch_outcomes = {query: exc for query in batch}
        for query in batch:
            outcomes[query] = batch_outcomes.get(
                query,
                EnrichmentProviderError("geocoding provider omitted a batch result"),
            )

    cacheable = {
        query: outcome
        for query, outcome in outcomes.items()
        if not isinstance(outcome, EnrichmentProviderError) and query in misses
    }
    if cacheable:
        _upsert_cache(
            session,
            provider=provider.provider_name,
            config_hash=config_hash,
            outcomes=cacheable,
        )
    if provider_requests:
        record_usage(
            session,
            tenant_id=tenant_id,
            project_id=project_id,
            metric=METRIC_EXTERNAL_PROVIDER_REQUESTS,
            quantity=provider_requests,
            details={
                "provider": provider.provider_name,
                "operation": _OPERATION_KIND,
                "cache_hits": len(unique_queries) - len(misses),
            },
        )
    if cacheable or provider_requests:
        session.commit()
    return GeocodingResolution(
        provider=provider.provider_name,
        outcomes=outcomes,
        cache_hits=len(unique_queries) - len(misses),
        provider_requests=provider_requests,
    )


def _load_cache(
    session: Session,
    *,
    provider: str,
    config_hash: str,
    query_hashes: set[str],
) -> dict[str, ManagedProviderCache]:
    if not query_hashes:
        return {}
    stmt = (
        select(ManagedProviderCache)
        .where(col(ManagedProviderCache.provider) == provider)
        .where(col(ManagedProviderCache.operation_kind) == _OPERATION_KIND)
        .where(col(ManagedProviderCache.config_hash) == config_hash)
        .where(col(ManagedProviderCache.query_hash).in_(query_hashes))
        .where(col(ManagedProviderCache.expires_at) > utcnow())
        .where(col(ManagedProviderCache.tenant_id).is_(None))
    )
    return {row.query_hash: row for row in session.scalars(stmt).all()}


_INVALID_CACHE = object()


def _decode_cache(cache_row: ManagedProviderCache) -> GeocodeResult | None | object:
    if cache_row.status == _CACHE_STATUS_NOT_FOUND:
        return None
    if cache_row.status != _CACHE_STATUS_OK:
        return _INVALID_CACHE
    try:
        latitude = float(cache_row.payload["latitude"])
        longitude = float(cache_row.payload["longitude"])
    except (KeyError, TypeError, ValueError):
        return _INVALID_CACHE
    if not (-90 <= latitude <= 90 and -180 <= longitude <= 180):
        return _INVALID_CACHE
    display_name = cache_row.payload.get("display_name")
    return GeocodeResult(
        latitude=latitude,
        longitude=longitude,
        display_name=display_name if isinstance(display_name, str) else None,
    )


def _upsert_cache(
    session: Session,
    *,
    provider: str,
    config_hash: str,
    outcomes: dict[str, GeocodeResult | None],
) -> None:
    now = utcnow()
    values = []
    for query, outcome in outcomes.items():
        ttl_days = (
            settings.geocode_cache_success_ttl_days
            if outcome is not None
            else settings.geocode_cache_not_found_ttl_days
        )
        if outcome is not None:
            payload = {
                "latitude": outcome.latitude,
                "longitude": outcome.longitude,
                "display_name": outcome.display_name,
            }
            status = _CACHE_STATUS_OK
        else:
            payload = {}
            status = _CACHE_STATUS_NOT_FOUND
        values.append(
            {
                "id": uuid.uuid4(),
                "tenant_id": None,
                "provider": provider,
                "operation_kind": _OPERATION_KIND,
                "query_hash": _query_hash(query),
                "config_hash": config_hash,
                "status": status,
                "payload": payload,
                "expires_at": now + timedelta(days=max(1, ttl_days)),
                "created_at": now,
                "updated_at": now,
            }
        )
    statement = pg_insert(ManagedProviderCache).values(values)
    session.execute(
        statement.on_conflict_do_update(
            constraint="uq_managed_provider_cache_key",
            set_={
                "status": statement.excluded.status,
                "payload": statement.excluded.payload,
                "expires_at": statement.excluded.expires_at,
                "updated_at": statement.excluded.updated_at,
            },
        )
    )


def normalize_geocode_query(query: str) -> str:
    return " ".join(query.split())


def _query_hash(query: str) -> str:
    return hashlib.sha256(query.encode("utf-8")).hexdigest()


def _stable_hash(value: dict[str, str]) -> str:
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()


def _chunks(values: list[str], size: int) -> Iterable[list[str]]:
    if size < 1:
        raise ValueError("geocoder batch size must be positive")
    for offset in range(0, len(values), size):
        yield values[offset : offset + size]


__all__ = [
    "GeocodingCancelled",
    "GeocodingResolution",
    "build_geocoder",
    "normalize_geocode_query",
    "resolve_geocoding_queries",
]
