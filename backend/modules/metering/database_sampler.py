"""Physical PostgreSQL storage gauges for a shared multi-tenant database.

PostgreSQL does not expose physical bytes by tenant when tenants share tables.
This sampler attributes each tenant-scoped relation's complete physical size
(heap + indexes + TOAST) using PostgreSQL's ANALYZE frequency for ``tenant_id``.
That keeps the scheduled query proportional to the number of relations rather
than scanning every row in databases with tens of millions of ontology facts.

Bytes not represented by a most-common-value statistic remain deployment-only.
They include shared tables, catalog overhead, dead/empty relations, and rare
tenant values omitted from statistics. We never invent an allocation for them.
"""

from __future__ import annotations

import csv
import logging
import uuid
from dataclasses import dataclass

from sqlalchemy import text
from sqlmodel import Session, select

from backend.config import settings
from backend.models.tenants.tenants import Tenant
from backend.modules.metering import METRIC_DATABASE_BYTES, record_usage

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class DatabaseUsageSample:
    deployment_bytes: int
    tenant_bytes: dict[uuid.UUID, int]
    attributed_bytes: int
    relation_bytes: int
    relation_count: int

    @property
    def unattributed_bytes(self) -> int:
        return max(0, self.deployment_bytes - self.attributed_bytes)


_RELATION_STATS_SQL = text(
    """
    SELECT
        c.oid::bigint AS relation_oid,
        c.relname AS relation_name,
        pg_total_relation_size(c.oid)::bigint AS physical_bytes,
        s.most_common_vals::text AS tenant_values,
        s.most_common_freqs::text AS tenant_frequencies
    FROM pg_class AS c
    JOIN pg_namespace AS n ON n.oid = c.relnamespace
    JOIN pg_attribute AS a
      ON a.attrelid = c.oid
     AND a.attname = 'tenant_id'
     AND NOT a.attisdropped
    LEFT JOIN pg_stats AS s
      ON s.schemaname = n.nspname
     AND s.tablename = c.relname
     AND s.attname = 'tenant_id'
     AND s.inherited = false
    WHERE n.nspname = 'public'
      AND c.relkind IN ('r', 'm')
    ORDER BY c.oid
    """
)


def _parse_pg_array(value: str | None) -> list[str]:
    if value is None or value == "{}":
        return []
    if not value.startswith("{") or not value.endswith("}"):
        raise ValueError("PostgreSQL statistic array has an invalid representation")
    return next(csv.reader([value[1:-1]], escapechar="\\"))


def _relation_allocations(
    *,
    physical_bytes: int,
    tenant_values: str | None,
    tenant_frequencies: str | None,
    known_tenants: set[uuid.UUID],
) -> dict[uuid.UUID, int]:
    values = _parse_pg_array(tenant_values)
    frequencies = _parse_pg_array(tenant_frequencies)
    if len(values) != len(frequencies):
        raise ValueError("PostgreSQL tenant statistics have mismatched values and frequencies")
    allocations: dict[uuid.UUID, int] = {}
    for raw_tenant, raw_frequency in zip(values, frequencies, strict=True):
        try:
            tenant_id = uuid.UUID(raw_tenant)
            frequency = float(raw_frequency)
        except (ValueError, TypeError):
            logger.warning("Ignoring malformed tenant statistic %r=%r", raw_tenant, raw_frequency)
            continue
        if tenant_id not in known_tenants or not 0 < frequency <= 1:
            continue
        allocations[tenant_id] = max(0, round(physical_bytes * frequency))
    return allocations


def sample_database_bytes(session: Session) -> DatabaseUsageSample | None:
    """Record deployment and tenant-attributed PostgreSQL physical bytes.

    The database total is exact. Tenant figures are statistics-based physical
    allocations. Missing or malformed relation statistics are left
    unattributed instead of being charged to an arbitrary customer.
    """
    if not settings.metering_enabled:
        return None

    deployment_bytes = int(
        session.execute(text("SELECT pg_database_size(current_database())")).scalar_one()
    )
    tenant_ids = set(session.exec(select(Tenant.id)).all())
    tenant_bytes = {tenant_id: 0 for tenant_id in tenant_ids}
    attributed_bytes = 0
    relation_bytes = 0
    relation_count = 0

    for row in session.execute(_RELATION_STATS_SQL).mappings():
        physical_bytes = int(row["physical_bytes"] or 0)
        relation_bytes += physical_bytes
        relation_count += 1
        try:
            allocations = _relation_allocations(
                physical_bytes=physical_bytes,
                tenant_values=row["tenant_values"],
                tenant_frequencies=row["tenant_frequencies"],
                known_tenants=tenant_ids,
            )
        except ValueError:
            logger.exception("Could not attribute database relation %s", row["relation_name"])
            continue
        for tenant_id, quantity in allocations.items():
            tenant_bytes[tenant_id] += quantity
            attributed_bytes += quantity

    record_usage(
        session,
        tenant_id=None,
        metric=METRIC_DATABASE_BYTES,
        quantity=deployment_bytes,
        details={
            "source": "postgres_physical_sample",
            "relation_count": relation_count,
            "relation_bytes": relation_bytes,
            "attributed_bytes": attributed_bytes,
            "unattributed_bytes": max(0, deployment_bytes - attributed_bytes),
        },
    )
    for tenant_id, quantity in tenant_bytes.items():
        record_usage(
            session,
            tenant_id=tenant_id,
            metric=METRIC_DATABASE_BYTES,
            quantity=quantity,
            details={
                "source": "postgres_tenant_statistics",
                "includes": "heap_indexes_toast",
            },
        )
    session.commit()
    return DatabaseUsageSample(
        deployment_bytes=deployment_bytes,
        tenant_bytes=tenant_bytes,
        attributed_bytes=attributed_bytes,
        relation_bytes=relation_bytes,
        relation_count=relation_count,
    )


__all__ = ["DatabaseUsageSample", "sample_database_bytes"]
