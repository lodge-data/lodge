"""Run-scoped scratch ledgers for the tabular materialization row loop.

The row loop used to keep every cross-batch accumulator as a Python
container that grew with the whole table: the row keys it had seen, the
entities it had materialized, every relationship key and edge id, the
interval-stamped edge keys, and the self-referential edges deferred to the
post-pass. At production scale that was hundreds of megabytes of resident
Python for a run that otherwise streams its rows.

These three unlogged tables hold the same facts one write window at a time. They
are written inside the same fenced transaction as the batch they describe
(``MaterializedRowBatchWriter.drain``), so they are exactly as durable as
the outputs, and every later stage (dedup, stale cleanup, finalization)
queries them in bounded windows instead of holding the run in memory.

Rows live for the run: preserved when a killed attempt resumes from its
fenced cursor, cleared when no valid cursor can be resumed, reclaimed in
bounded commits after terminal publication, and CASCADE with the run row.
PostgreSQL truncates unlogged tables after a database crash; resume treats a
cursor without its scratch prefix as invalid and performs a safe full rerun.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    Float,
    ForeignKey,
    Index,
    Integer,
    SmallInteger,
    Text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from backend.models.base import TimestampMixin, utcnow


def _run_fk() -> ForeignKey:
    # One ForeignKey object per column: SQLAlchemy binds each to its parent.
    return ForeignKey("tabular_ontology_materialization_runs.id", ondelete="CASCADE")


class TabularMaterializationRunEntity(SQLModel, table=True):
    """One row per entity the run materialized, in row-loop order.

    ``ordinal`` preserves the order ``materialized_entity_ids`` used to carry
    (profiles, ignition, and the typed index all consume it in that order).
    ``row_key`` resolves self-referential targets and the aggregate
    relationship pass's source entity; the last ordinal for a key wins, the
    way the former dict did.
    """

    __tablename__ = "tabular_materialization_run_entities"
    __table_args__ = (
        Index(
            "ix_tabular_materialization_run_entities_row_key",
            "run_id",
            "generation",
            "row_key",
        ),
        Index(
            "ix_tabular_materialization_run_entities_entity",
            "run_id",
            "generation",
            "entity_id",
        ),
        {"prefixes": ["UNLOGGED"]},
    )

    run_id: uuid.UUID = Field(sa_column=Column(_run_fk(), primary_key=True, nullable=False))
    generation: uuid.UUID = Field(primary_key=True)
    ordinal: int = Field(sa_column=Column(BigInteger, primary_key=True, nullable=False))
    row_key: str = Field(sa_column=Column(Text, nullable=False))
    entity_id: uuid.UUID = Field(nullable=False)
    contribution_id: uuid.UUID = Field(nullable=False)
    #: Exact source identity filter used by time-series references. Keeping it
    #: in the durable run ledger lets finalization fan out all properties once
    #: after the row pass, including after a worker restart.
    identity_filter_key: str | None = Field(default=None, max_length=512)
    identity_filter: dict[str, Any] | None = Field(
        default=None,
        sa_column=Column(JSONB, nullable=True),
    )
    #: Created by this run (the typed-sidecar blind-insert lane).
    is_new: bool = Field(sa_column=Column(Boolean, nullable=False, server_default="false"))
    #: A compiled prior entity, updated set-based rather than through the ORM.
    compiled_existing: bool = Field(
        sa_column=Column(Boolean, nullable=False, server_default="false")
    )
    #: The set-based update actually changed the stored row.
    changed: bool = Field(sa_column=Column(Boolean, nullable=False, server_default="false"))
    #: Stale-property purge rewrote ``properties`` after the row loop.
    property_purged: bool = Field(sa_column=Column(Boolean, nullable=False, server_default="false"))


class TabularMaterializationRunKey(SQLModel, table=True):
    """Set membership the run must remember across write windows.

    ``kind`` names the set (see ``run_scratch.KEY_KINDS``); ``key`` is the
    member's text form. ``is_new`` marks a relationship id this run created.
    """

    __tablename__ = "tabular_materialization_run_keys"
    __table_args__ = {"prefixes": ["UNLOGGED"]}

    run_id: uuid.UUID = Field(sa_column=Column(_run_fk(), primary_key=True, nullable=False))
    generation: uuid.UUID = Field(primary_key=True)
    kind: str = Field(sa_column=Column(Text, primary_key=True, nullable=False))
    key: str = Field(sa_column=Column(Text, primary_key=True, nullable=False))
    is_new: bool = Field(sa_column=Column(Boolean, nullable=False, server_default="false"))


class TabularMaterializationRunDeferredEdge(SQLModel, table=True):
    """A self-referential edge whose target row had not materialized yet.

    Replayed by the post-pass in ``ordinal`` order once every entity of the
    run exists. ``mapping_ordinal`` indexes the run's resolved relationship
    mappings; ``payload`` carries the row-derived inputs the edge write needs.
    """

    __tablename__ = "tabular_materialization_run_deferred_edges"
    __table_args__ = {"prefixes": ["UNLOGGED"]}

    run_id: uuid.UUID = Field(sa_column=Column(_run_fk(), primary_key=True, nullable=False))
    generation: uuid.UUID = Field(primary_key=True)
    ordinal: int = Field(sa_column=Column(BigInteger, primary_key=True, nullable=False))
    mapping_ordinal: int = Field(sa_column=Column(Integer, nullable=False))
    target_row_key: str = Field(sa_column=Column(Text, nullable=False))
    payload: dict[str, Any] = Field(sa_column=Column(JSONB, nullable=False))


class TabularMaterializationPreparedRow(SQLModel, table=True):
    """One durable prepared output row.

    New preparations always store the complete selected or aggregated payload,
    so replay never performs positional source rescans. ``source_position`` is
    retained only to recognize incomplete ledgers written by older workers.
    Exactly one representation is populated per row.
    """

    __tablename__ = "tabular_materialization_prepared_rows"
    __table_args__ = (
        CheckConstraint(
            "(source_position IS NULL) <> (payload IS NULL)",
            name="ck_tabular_materialization_prepared_row_representation",
        ),
        {"prefixes": ["UNLOGGED"]},
    )

    run_id: uuid.UUID = Field(sa_column=Column(_run_fk(), primary_key=True, nullable=False))
    generation: uuid.UUID = Field(primary_key=True)
    ordinal: int = Field(sa_column=Column(BigInteger, primary_key=True, nullable=False))
    source_position: int | None = Field(default=None, sa_column=Column(BigInteger))
    payload: dict[str, Any] | None = Field(default=None, sa_column=Column(JSONB))


class TabularMaterializationJoinPreparationCursor(TimestampMixin, SQLModel, table=True):
    """Complete-only publication marker for durable pre-hydration join matches."""

    __tablename__ = "tabular_materialization_join_preparation_cursors"

    run_id: uuid.UUID = Field(sa_column=Column(_run_fk(), primary_key=True, nullable=False))
    generation: uuid.UUID = Field(default_factory=uuid.uuid4)
    context_fingerprint: str = Field(max_length=64)
    relationship_count: int = Field(default=0)
    match_count: int = Field(sa_column=Column(BigInteger, nullable=False, server_default="0"))
    match_digest: str = Field(default="", max_length=64)
    preparation_complete: bool = Field(
        sa_column=Column(Boolean, nullable=False, server_default="false")
    )


class TabularMaterializationPreparedJoinMatch(SQLModel, table=True):
    """One exact ordered join match, before mutable target endpoint hydration."""

    __tablename__ = "tabular_materialization_prepared_join_matches"
    __table_args__ = {"prefixes": ["UNLOGGED"]}

    run_id: uuid.UUID = Field(sa_column=Column(_run_fk(), primary_key=True, nullable=False))
    generation: uuid.UUID = Field(primary_key=True)
    relationship_ordinal: int = Field(sa_column=Column(Integer, primary_key=True, nullable=False))
    source_ordinal: int = Field(sa_column=Column(BigInteger, primary_key=True, nullable=False))
    first_join_ordinal: int = Field(sa_column=Column(BigInteger, primary_key=True, nullable=False))
    identity_hash: str = Field(sa_column=Column(Text, nullable=False))
    identity_json: dict[str, Any] = Field(sa_column=Column(JSONB, nullable=False))
    valid_from_us: int | None = Field(default=None, sa_column=Column(BigInteger))
    valid_to_us: int | None = Field(default=None, sa_column=Column(BigInteger))


class TabularMaterializationRunRelationshipObservation(SQLModel, table=True):
    """One normalized relationship observation retained until bundle publication."""

    __tablename__ = "tabular_materialization_run_relationship_observations"
    __table_args__ = (
        Index(
            "ix_tabular_materialization_run_relationship_observations_bundle",
            "run_id",
            "generation",
            "mapping_id",
            "row_key",
        ),
        {"prefixes": ["UNLOGGED"]},
    )

    run_id: uuid.UUID = Field(sa_column=Column(_run_fk(), primary_key=True, nullable=False))
    generation: uuid.UUID = Field(primary_key=True)
    mapping_id: uuid.UUID = Field(primary_key=True)
    row_key: str = Field(sa_column=Column(Text, primary_key=True, nullable=False))
    relationship_id: uuid.UUID = Field(primary_key=True)
    branch_scope_id: uuid.UUID = Field(nullable=False)
    bundle_id: uuid.UUID = Field(nullable=False)
    created_at: datetime = Field(nullable=False)
    updated_at: datetime = Field(nullable=False)
    tenant_id: uuid.UUID | None = Field(default=None)
    project_id: uuid.UUID = Field(nullable=False)
    project_branch_id: uuid.UUID | None = Field(default=None)
    projection_run_id: uuid.UUID | None = Field(default=None)
    relationship_projection_run_id: uuid.UUID | None = Field(default=None)
    source_entity_id: uuid.UUID = Field(nullable=False)
    target_entity_id: uuid.UUID = Field(primary_key=True, nullable=False)
    evidence_id: uuid.UUID = Field(primary_key=True, nullable=False)
    mapping_ordinal: int = Field(sa_column=Column(SmallInteger, primary_key=True, nullable=False))
    valid_from: datetime | None = Field(default=None)
    valid_to: datetime | None = Field(default=None)


class MaterializationScratchTelemetry(SQLModel, table=True):
    """DB-backed worker telemetry exported by the API metrics collector."""

    __tablename__ = "tabular_materialization_scratch_telemetry"

    table_kind: str = Field(sa_column=Column(Text, primary_key=True))
    reaper_calls: int = Field(sa_column=Column(BigInteger, nullable=False, server_default="0"))
    rows_reclaimed: int = Field(sa_column=Column(BigInteger, nullable=False, server_default="0"))
    wall_seconds: float = Field(sa_column=Column(Float, nullable=False, server_default="0"))
    cpu_seconds: float = Field(sa_column=Column(Float, nullable=False, server_default="0"))
    errors: int = Field(sa_column=Column(BigInteger, nullable=False, server_default="0"))
    rows_written: int = Field(sa_column=Column(BigInteger, nullable=False, server_default="0"))
    backlog_estimate: int = Field(sa_column=Column(BigInteger, nullable=False, server_default="0"))
    updated_at: datetime = Field(default_factory=utcnow)


__all__ = [
    "TabularMaterializationRunDeferredEdge",
    "TabularMaterializationRunEntity",
    "TabularMaterializationJoinPreparationCursor",
    "TabularMaterializationRunKey",
    "TabularMaterializationRunRelationshipObservation",
    "TabularMaterializationPreparedJoinMatch",
    "TabularMaterializationPreparedRow",
    "MaterializationScratchTelemetry",
]
