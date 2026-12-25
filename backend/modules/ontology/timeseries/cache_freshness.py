"""Identical freshness rules for ORM and SQL timeline cache readers."""

from __future__ import annotations

import re
from typing import Any

from sqlalchemy import and_, exists, or_, select
from sqlmodel import col

from backend.models.tables.entity_timeseries_cache_reuse import EntityTimeSeriesCacheReuse


def cache_freshness_clause(cache: Any, source: Any):
    """Caller must also enforce tenant, entity, mapping and live-transaction scope."""
    proof = EntityTimeSeriesCacheReuse
    return or_(
        and_(
            cache.definition_fingerprint == source.definition_fingerprint,
            cache.updated_at >= source.updated_at,
        ),
        exists(
            select(col(proof.source_ref_id)).where(
                proof.source_ref_id == source.id,
                proof.cache_fingerprint == cache.definition_fingerprint,
                proof.definition_fingerprint == source.definition_fingerprint,
                proof.source_transaction_id == cache.source_transaction_id,
                proof.source_updated_at == source.updated_at,
                proof.identity_filter_key == source.identity_filter_key,
                cache.updated_at == proof.cache_updated_at,
            )
        ),
    )


def cache_freshness_sql(cache: str, source: str) -> str:
    """Render trusted SQL aliases; runtime values remain bound parameters."""
    if not all(re.fullmatch(r"[a-zA-Z_][a-zA-Z_0-9]*", alias) for alias in (cache, source)):
        raise ValueError("Cache freshness requires plain SQL aliases")
    return f"""(
        ({cache}.definition_fingerprint = {source}.definition_fingerprint
         AND {cache}.updated_at >= {source}.updated_at)
        OR EXISTS (
          SELECT 1 FROM entity_timeseries_cache_reuse reuse
          WHERE reuse.source_ref_id = {source}.id
            AND reuse.cache_fingerprint = {cache}.definition_fingerprint
            AND reuse.definition_fingerprint = {source}.definition_fingerprint
            AND reuse.source_transaction_id = {cache}.source_transaction_id
            AND reuse.source_updated_at = {source}.updated_at
            AND reuse.identity_filter_key = {source}.identity_filter_key
            AND {cache}.updated_at = reuse.cache_updated_at
        )
    )"""
