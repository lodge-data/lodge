"""external_lineage_events

Revision ID: 0109
Revises: 0108
Create Date: 2026-04-28 00:00:00.000000

Append-only landing table for OpenLineage RunEvents received
from external producers (Spark, dbt, Airflow, Databricks, etc).
Operators inspect what's flowing in via the admin viewer; the
internal Expiscor lineage primitives (asset_edges +
asset_materializations) stay flexible while we observe what
real-world producers emit.

Cross-system asset-id mapping (e.g. matching an OpenLineage
``s3://acme-warehouse/orders`` dataset to an Expiscor
``DataTable`` row) is plan-deferred — that needs per-tenant
namespace mapping config that's its own UX surface.

Idempotency: a producer that retries a delivery (Airflow's
default behavior on transient receiver failures) should not
create duplicate rows. Unique on (run_id, event_type) catches
that case — the spec says one event per run state transition,
so a duplicate must be a retry.

Note: ``event_time`` IS NOT part of the unique key. Some
producers stamp event_time at retry-send time rather than at
the original event-emit time, which would break the dedup if
we keyed on it.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0109"
down_revision: Union[str, None] = "0108"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_table(name: str) -> bool:
    return sa.inspect(op.get_bind()).has_table(name)


def upgrade() -> None:
    if _has_table("external_lineage_events"):
        return
    op.create_table(
        "external_lineage_events",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        # The canonical run id from the OpenLineage event. Spec
        # says it's a UUID; we accept any non-empty string ≤ 64
        # chars at the service layer in case a producer sends
        # malformed UUIDs (some lightweight producers do).
        sa.Column("run_id", sa.String(length=64), nullable=False),
        # START / COMPLETE / ABORT / FAIL — validated at the
        # service layer against the spec's closed set.
        sa.Column("event_type", sa.String(length=16), nullable=False),
        sa.Column("event_time", sa.DateTime(timezone=True), nullable=False),
        # Job namespace / name from the inbound payload. Useful
        # for the admin UI's "what producers have I received from
        # lately" filter.
        sa.Column("job_namespace", sa.String(length=512), nullable=False),
        sa.Column("job_name", sa.String(length=512), nullable=False),
        # The producer URL as declared by the sender. Helps the
        # operator distinguish "Airflow at acme.example.com" vs
        # "dbt-cloud" vs "Spark via OpenLineage Java SDK".
        sa.Column("producer", sa.String(length=512), nullable=False),
        # Full original event JSON for inspection. Not validated
        # against the OpenLineage schema beyond the required
        # fields — operators want to see exactly what came in.
        sa.Column(
            "raw_event",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    # Hot-path query: "show me events for this run". A single
    # run typically produces 2 events (START + COMPLETE), so
    # the lookup is small.
    op.create_index(
        "ix_external_lineage_run_id",
        "external_lineage_events",
        ["run_id"],
    )
    # Tenant-scope filter on the admin listing view.
    op.create_index(
        "ix_external_lineage_tenant_created",
        "external_lineage_events",
        ["tenant_id", "created_at"],
    )
    # Idempotency: the same producer emitting the same run
    # transition twice shouldn't double-record. NOT keyed on
    # event_time — see migration docstring.
    op.create_index(
        "uq_external_lineage_run_event",
        "external_lineage_events",
        ["tenant_id", "run_id", "event_type"],
        unique=True,
        postgresql_nulls_not_distinct=True,
    )


def downgrade() -> None:
    op.drop_index("uq_external_lineage_run_event", table_name="external_lineage_events")
    op.drop_index("ix_external_lineage_tenant_created", table_name="external_lineage_events")
    op.drop_index("ix_external_lineage_run_id", table_name="external_lineage_events")
    op.drop_table("external_lineage_events")
