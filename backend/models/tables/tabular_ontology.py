"""Governed DataTable-to-ontology mapping models."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Optional

from sqlalchemy import (
    Column,
    ForeignKey,
    Index,
    Text,
    UniqueConstraint,
    desc,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from backend.core.runtime.contract import (
    RunLeaseMixin,
    RunStatusVocabulary,
    active_status_predicate,
    run_dispatch_activity_index,
    run_lease_activity_index,
)
from backend.models.base import TenantMixin, TimestampMixin, UUIDMixin, utcnow
from backend.models.tables.entity_timeseries_cache import (
    EntityTimeSeriesCache,
    EntityTimeSeriesSourceCache,
)
from backend.models.tables.tabular_ontology_design import (
    TabularOntologyProfile,
    TabularOntologyProposal,
)
from backend.models.tables.tabular_ontology_schemas import (
    TabularOntologyMappingRead,
    TabularOntologyMaterializationRunRead,
    TabularOntologyProfileRead,
    TabularOntologyProjectMaterializationRunRead,
    TabularOntologyProjectorLastRunRead,
    TabularOntologyProjectorStatusRead,
    TabularOntologyProposalRead,
    TabularOntologyRelationshipProjectorStatusRead,
)


class TabularOntologyMapping(UUIDMixin, TimestampMixin, TenantMixin, SQLModel, table=True):
    """Approved, versioned DataTable-to-ontology mapping."""

    __tablename__ = "tabular_ontology_mappings"
    __table_args__ = (
        Index(
            "ix_tabular_mapping_graph_freshness",
            "project_id",
            "tenant_id",
            "updated_at",
            "project_branch_id",
        ),
        UniqueConstraint(
            "tenant_id",
            "datatable_id",
            "project_branch_id",
            "version",
            name="uq_tabular_ontology_mapping_table_version",
            postgresql_nulls_not_distinct=True,
        ),
        Index("ix_tabular_ontology_mappings_project", "project_id"),
        Index("ix_tabular_ontology_mappings_datatable", "datatable_id"),
        Index("ix_tabular_ontology_mappings_status", "status"),
    )

    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
    )
    project_branch_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("project_branches.id", ondelete="CASCADE"),
            nullable=True,
            index=True,
        ),
    )
    datatable_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("data_tables.id", ondelete="CASCADE"), nullable=False),
    )
    proposal_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("tabular_ontology_proposals.id", ondelete="SET NULL")),
    )
    version: int = Field(default=1)
    status: str = Field(default="active", max_length=32)
    name: str = Field(max_length=256)
    schema_fingerprint: str = Field(max_length=64, index=True)
    mapping_config: dict = Field(default_factory=dict, sa_column=Column(JSONB, nullable=False))
    approved_by: Optional[uuid.UUID] = Field(default=None, foreign_key="users.id")
    approved_at: datetime = Field(default_factory=utcnow, index=True)
    #: Set while an operator has paused automatic re-runs (the freshness sweep,
    #: source-sync triggers, pipeline steps and automatic repairs). A manual
    #: materialization still runs. Cleared only by resuming. Deleting the user
    #: who paused it keeps the pause and forgets who set it.
    automatic_refresh_paused_at: Optional[datetime] = Field(default=None)
    automatic_refresh_paused_by: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
    )
    #: How Lodge edits of this mapping's values are written back to their
    #: source rows (``modules/ontology/source_writeback/settings.py``). Edited in
    #: place like the pause: it changes no output, so it needs no re-approval.
    source_writeback: dict = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default=text("'{}'::jsonb")),
    )


#: The run lifecycle's view of this table's status literals. Lives here, next
#: to the table, because the partial indexes below are built from it and the
#: run kind that drives the shared sweep imports it: a literal added in one
#: place and forgotten in the other is exactly how a ``stalled`` run stops
#: blocking enqueue and two materializations of one mapping run at once.
MATERIALIZATION_RUN_STATUSES = RunStatusVocabulary(
    queued=("queued",),
    running="running",
    stalled="stalled",
    failed="failed",
    terminal=("completed", "completed_with_errors", "failed", "cancelled"),
)

_MATERIALIZATION_RUN_TABLE = "tabular_ontology_materialization_runs"
# The checkpoint a bounded recovery run pins; indexed for scratch reclamation.
RECOVERY_CHECKPOINT_RUN_ID_SQL = "(execution_options -> 'bounded_recovery' ->> 'checkpoint_run_id')"
# A superseded graph refresh names the run that superseded it; property index
# work cleanup follows these links recursively. Only superseded runs carry one.
GRAPH_REFRESH_SUPERSEDED_BY_SQL = (
    "(execution_options -> 'graph_refresh_after_property_index' ->> 'superseded_by')"
)
GRAPH_REFRESH_SUPERSEDED_SQL = (
    "(execution_options -> 'graph_refresh_after_property_index' ->> 'state') = 'superseded'"
)


class TabularOntologyMaterializationRun(
    UUIDMixin, TimestampMixin, TenantMixin, RunLeaseMixin, SQLModel, table=True
):  # noqa: E501
    """Append-only record for one approved mapping materialization."""

    __tablename__ = _MATERIALIZATION_RUN_TABLE
    __table_args__ = (
        Index("ix_tabular_ontology_runs_mapping", "mapping_id", "started_at"),
        Index("ix_tabular_ontology_runs_datatable", "datatable_id", "started_at"),
        Index("ix_tabular_ontology_runs_project", "project_id"),
        # Fair turn-taking asks when each project last held the worker on
        # every delivery and every queued-run read: one probe per project.
        Index(
            "ix_tabular_ontology_runs_project_last_claim",
            "project_id",
            text("first_claimed_at DESC"),
            postgresql_where=text("first_claimed_at IS NOT NULL"),
        ),
        # Recovery pins name the checkpoint run they protect. Scratch
        # reclamation probes them by that id for every candidate pair; without
        # this the probe filters every run of the mapping (hundreds) per pair.
        Index(
            "ix_tabular_ontology_runs_recovery_checkpoint",
            text(RECOVERY_CHECKPOINT_RUN_ID_SQL),
            postgresql_where=text(f"{RECOVERY_CHECKPOINT_RUN_ID_SQL} IS NOT NULL"),
        ),
        # Each step of the supersession walk looks its predecessor up by id.
        # Without this every step filters all runs of the mapping, and the walk
        # starts from thousands of runs.
        Index(
            "ix_tabular_ontology_runs_graph_refresh_superseded_by",
            text(GRAPH_REFRESH_SUPERSEDED_BY_SQL),
            postgresql_where=text(GRAPH_REFRESH_SUPERSEDED_SQL),
        ),
        run_lease_activity_index(_MATERIALIZATION_RUN_TABLE, MATERIALIZATION_RUN_STATUSES),
        run_dispatch_activity_index(_MATERIALIZATION_RUN_TABLE, MATERIALIZATION_RUN_STATUSES),
        Index(
            "uq_tabular_ontology_runs_active_mapping",
            "mapping_id",
            "project_branch_id",
            unique=True,
            postgresql_nulls_not_distinct=True,
            postgresql_where=text(active_status_predicate("status", MATERIALIZATION_RUN_STATUSES)),
        ),
    )

    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
    )
    project_branch_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("project_branches.id", ondelete="CASCADE"),
            nullable=True,
            index=True,
        ),
    )
    datatable_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("data_tables.id", ondelete="CASCADE"), nullable=False),
    )
    mapping_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("tabular_ontology_mappings.id", ondelete="CASCADE"),
            nullable=False,
        ),
    )
    source_transaction_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("data_table_transactions.id", ondelete="SET NULL")),
    )
    schema_fingerprint: str = Field(max_length=64)
    status: str = Field(default="running", max_length=32, index=True)
    started_at: datetime = Field(default_factory=utcnow, index=True)
    completed_at: Optional[datetime] = Field(default=None, index=True)

    actor_id: Optional[uuid.UUID] = Field(default=None, foreign_key="users.id")
    row_count: int = Field(default=0)
    entity_count: int = Field(default=0)
    relationship_count: int = Field(default=0)
    failed_row_count: int = Field(default=0)
    #: Source-row references whose named relationship target does not exist.
    #: Those rows produce no edge; the count keeps that from reading as clean.
    unresolved_target_count: int = Field(
        default=0, sa_column_kwargs={"nullable": False, "server_default": text("0")}
    )
    failures: list[dict] = Field(
        default_factory=list,
        sa_column=Column(JSONB, nullable=False, server_default="[]"),
    )
    # Async execution. A materialization of a large table runs for minutes,
    # so it is queued to the worker instead of held open inside an HTTP
    # request that a proxy will cut long before it finishes.
    #
    # ``queued`` -> ``running`` -> ``completed`` / ``completed_with_errors``
    # / ``failed``, plus ``stalled`` for a run whose lease is live and whose
    # work has stopped moving. The lease, deadline, attempt count and
    # progress clock all come from ``RunLeaseMixin`` -- this table used to
    # carry its own ``lease_token`` / ``lease_expires_at`` pair and nothing
    # else, which is why a run could sit at zero rows for minutes
    # and read as healthy.
    #
    # Stage-local progress for the UI: which stage, and how far through that
    # stage's rows. Written from short side-transactions so a long run
    # reports progress without holding its work transaction open. The
    # run-level, monotonic counterpart is ``work_units_done``, which does not
    # jump back to zero at each stage boundary.
    stage: Optional[str] = Field(default=None, max_length=64)
    active_stage_started_at: Optional[datetime] = Field(default=None)
    active_stage_heartbeat_at: Optional[datetime] = Field(default=None)
    phase_progress: dict = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    rows_processed: int = Field(default=0)
    rows_total: int = Field(default=0)
    error: Optional[str] = Field(default=None, sa_column=Column(Text))
    cancel_requested_at: Optional[datetime] = Field(default=None, index=True)
    execution_options: dict = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    # Bounded retry after the project's access-input fence stayed held
    # (``backend.workers.materialization_input_retry``): how many times this
    # run handed itself back for it, and the earliest moment recovery offers
    # it again.
    contention_deferrals: int = Field(default=0, sa_column_kwargs={"server_default": "0"})
    dispatch_not_before: Optional[datetime] = Field(default=None)

    @property
    def health(self) -> Any:
        """This run's lifecycle state, for the API read model to serialize.

        A property rather than a column: every value it reports is derived
        from columns already on the row, and deriving it in one place is what
        stops "stalled" from being a question an operator has to know to ask.
        Imported lazily because the run kind that owns the timings imports
        this module.
        """

        from backend.modules.ontology.projection.async_runs import (
            materialization_run_health,
        )

        return materialization_run_health(self)


class TabularMaterializationRunCursor(TimestampMixin, SQLModel, table=True):
    """Durable row-loop cursor committed with each fenced output batch.

    Recovery may skip the committed prefix only when its stream, order, and
    projection fingerprints still match. Completion deletes the cursor.
    """

    __tablename__ = "tabular_materialization_run_cursors"

    run_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("tabular_ontology_materialization_runs.id", ondelete="CASCADE"),
            primary_key=True,
            nullable=False,
        ),
    )
    #: Source rows fed to the row loop whose outputs the last phase commit made
    #: durable (failed rows included -- they consumed stream positions too).
    rows_committed: int = Field(default=0)
    #: Monotonic per-attempt drain counter, for observability only.
    batch_seq: int = Field(default=0)
    #: Counters already committed with the skipped prefix.
    failure_count: int = Field(default=0)
    identifier_claim_count: int = Field(default=0)
    restart_cleanup_pending: bool = Field(default=False)
    scratch_generation: uuid.UUID = Field(default_factory=uuid.uuid4)
    failure_samples: list[dict[str, Any]] = Field(
        default_factory=list,
        sa_column=Column(JSONB, nullable=False, server_default=text("'[]'::jsonb")),
    )
    #: sha256 over the stream's content-defining inputs.
    stream_fingerprint: str = Field(max_length=64)
    #: sha256 over initial row keys, preventing reordered-prefix skips.
    head_row_keys_checksum: str = Field(max_length=64)
    #: The attempt that last advanced this cursor. Verified against the run's
    #: own projection runs before resuming; SET NULL (projection run purged)
    #: fails that check and forces the safe full restart.
    projection_run_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("ontology_projection_runs.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )


class TabularMaterializationPreparationCursor(TimestampMixin, SQLModel, table=True):
    """Completed, guarded preparation reused by a later worker attempt."""

    __tablename__ = "tabular_materialization_preparation_cursors"

    run_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("tabular_ontology_materialization_runs.id", ondelete="CASCADE"),
            primary_key=True,
            nullable=False,
        )
    )
    generation: uuid.UUID = Field(default_factory=uuid.uuid4)
    aggregation: str = Field(max_length=64)
    prepared_row_count: int = Field(default=0)
    preparation_complete: bool = Field(default=False)
    stream_fingerprint: str = Field(max_length=64)
    head_row_keys_checksum: str = Field(max_length=64)


class EntityTabularContribution(UUIDMixin, TimestampMixin, TenantMixin, SQLModel, table=True):
    """Row-level provenance from a DataTable mapping into the entity graph."""

    __tablename__ = "entity_tabular_contributions"
    __table_args__ = (
        Index(
            "ix_entity_tabular_contrib_row",
            "tenant_id",
            "mapping_id",
            "row_key",
            "id",
            postgresql_include=["project_id", "project_branch_id", "entity_id", "relationship_id"],
        ),
        Index("ix_entity_tabular_contrib_entity", "entity_id"),
        Index("ix_entity_tabular_contrib_relationship", "relationship_id"),
        Index(
            "ix_entity_tabular_contrib_legacy_row",
            "tenant_id",
            "mapping_id",
            "row_key",
            "id",
            postgresql_where=text("relationship_id IS NOT NULL"),
        ),
        # ix_entity_tabular_contrib_datatable (datatable_id) was dropped
        # (0617): the latest-row index leads with datatable_id and serves the
        # datatable reads and the data_tables FK cascade.
        Index(
            "ix_entity_tabular_contrib_latest_row",
            "datatable_id",
            "tenant_id",
            "row_key",
            desc("updated_at"),
            postgresql_include=["entity_id"],
        ),
        # Also serves the materialization-run FK cascade; the single-column
        # ix_entity_tabular_contributions_materialization_run_id was dropped
        # (0617) as its key prefix.
        Index(
            "ix_entity_tabular_contrib_materialization_entity",
            "materialization_run_id",
            "entity_id",
        ),
        # Mapping reads without a tenant and the mappings FK cascade.
        Index("ix_entity_tabular_contributions_mapping_id", "mapping_id"),
        Index("ix_entity_tabular_contributions_source_transaction_id", "source_transaction_id"),
        Index("ix_entity_tabular_contrib_branch", "project_branch_id"),
        # Quarantine audits of inactive mappings (0242).
        Index(
            "ix_entity_tabular_contrib_project_entity_mapping",
            "project_id",
            "entity_id",
            "mapping_id",
            postgresql_where=text("entity_id IS NOT NULL"),
        ),
        Index(
            "ix_entity_tabular_contrib_project_relationship_mapping",
            "project_id",
            "relationship_id",
            "mapping_id",
            postgresql_where=text("relationship_id IS NOT NULL"),
        ),
        # ix_entity_tabular_contrib_project_tenant was dropped (0498): an
        # exact-key duplicate of the audit cover index below (same keys plus
        # INCLUDE payload) — everything it answered, the cover answers.
        # ``id`` is INCLUDEd for the network source digest (0863), which joins
        # compact relationship assertions to their contribution by id.
        Index(
            "ix_entity_tabular_contrib_project_tenant_audit_cover",
            "project_id",
            "tenant_id",
            postgresql_include=[
                "entity_id",
                "relationship_id",
                "error",
                "project_branch_id",
                "updated_at",
                "id",
            ],
        ),
    )

    tenant_id: Optional[uuid.UUID] = Field(default=None)
    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
    )
    project_branch_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("project_branches.id", ondelete="CASCADE"),
            nullable=True,
        ),
    )
    datatable_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("data_tables.id", ondelete="CASCADE"), nullable=False),
    )
    mapping_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("tabular_ontology_mappings.id", ondelete="CASCADE"),
            nullable=False,
        ),
    )
    materialization_run_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("tabular_ontology_materialization_runs.id", ondelete="CASCADE"),
            nullable=False,
        ),
    )
    entity_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("entities.id", ondelete="CASCADE")),
    )
    relationship_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("entity_relationships.id", ondelete="CASCADE")),
    )
    source_transaction_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("data_table_transactions.id", ondelete="SET NULL")),
    )
    row_key: str = Field(max_length=128)
    relationship_key: Optional[str] = Field(default=None, max_length=128)
    source_columns: dict = Field(default_factory=dict, sa_column=Column(JSONB, nullable=False))
    identity_values: dict = Field(default_factory=dict, sa_column=Column(JSONB, nullable=False))
    error: Optional[str] = Field(default=None, sa_column=Column(Text))
    projection_run_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("ontology_projection_runs.id", ondelete="SET NULL"),
            index=True,
        ),
    )
    source_asset_kind: Optional[str] = Field(default=None, max_length=64)
    source_asset_id: Optional[uuid.UUID] = Field(default=None)
    source_materialization_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("asset_materializations.id", ondelete="SET NULL"),
            # Indexed because the FK is enforced on delete: without it, removing
            # one materialization sequentially scans this table. Six such FKs
            # turned a 2,000-row purge into a 45-minute one (migration 0403).
            index=True,
        ),
    )
    source_locator: Optional[dict] = Field(default=None, sa_column=Column(JSONB))
    output_locator: Optional[dict] = Field(default=None, sa_column=Column(JSONB))
    projector_id: Optional[str] = Field(default=None, max_length=160)
    write_scope: Optional[str] = Field(default=None, max_length=256)
    confidence: Optional[float] = Field(default=None)
    review_status: str = Field(default="accepted", max_length=32)


TIME_SERIES_VALUE_TYPES: frozenset[str] = frozenset({"number", "string", "boolean", "datetime"})
#: How a time-series property is summarized into the scalar shadow stored on
#: the entity beside the full series. ``latest`` keeps the value at the newest
#: timestamp; the numeric reductions fold every observation.
TIME_SERIES_SHADOWS: frozenset[str] = frozenset(
    {"latest", "first", "mean", "sum", "min", "max", "count"}
)
NUMERIC_TIME_SERIES_SHADOWS: frozenset[str] = frozenset({"mean", "sum", "min", "max"})


class EntityTimeSeriesPropertyRef(UUIDMixin, TimestampMixin, TenantMixin, SQLModel, table=True):
    """Legacy per-property pointer retained for backward-compatible reads.

    A coin's price history doesn't need to live in the entity layer.
    The entity stores a *pointer* to (datatable_id, timestamp_column,
    value_column, identity_filter); the value resolves at query time
    via DuckDB-on-Parquet against the source DataTable. One Entity
    per coin instead of N rows per coin -- the dataset stays the
    dataset.

    New tabular materializations use the normalized source-ref contract in
    ``tabular_timeseries_sources``; this table remains readable for mappings
    that have not published normalized coverage. Its storage shape mirrors
    Foundry's "object property backed by
    dataset" model. Operators see one Entity for "Bitcoin" with a
    ``price_history`` property that, when queried, hits the
    ``coingecko_market_chart`` DataTable filtered to
    ``coin_id='bitcoin'`` -- no entity-row explosion, no JSONB blob
    of millions of points.
    """

    __tablename__ = "entity_timeseries_property_refs"
    __table_args__ = (
        # Unique on (entity_id, property_name) ONLY -- not (tenant_id,
        # entity_id, property_name). Postgres treats NULL as distinct
        # in unique indexes by default, so a leading nullable
        # tenant_id would silently let duplicate (entity, property)
        # rows accumulate for sysadmin / non-tenant-scoped rows. The read
        # path's ``.one_or_none()`` would then raise. entity_id is
        # already tenant-scoped via its FK, so the smaller key is
        # both safer and a tighter b-tree.
        # Uniqueness is (entity, property, SOURCE), not (entity, property).
        # A merged entity legitimately carries one ref per contributing
        # source key: merging two source_unique_ids for the same person
        # must keep BOTH stints' timelines, unioned on read. The old
        # two-column unique index made that impossible to represent, so a
        # merge silently truncated the person's history to one source.
        # mapping_id + identity_filter identify the source bucket; the
        # generated text column keeps the JSONB out of the index key.
        # A rebuild reads one mapping's refs a few properties at a time. The
        # unique key below leads with entity_id and mapping_id alone is not
        # selective -- one mapping can own a large share of the rows -- so without this
        # that read is a sequential scan of the whole table.
        Index(
            "ix_entity_ts_refs_mapping_branch_property_id",
            "mapping_id",
            "project_branch_id",
            "property_name",
            "id",
        ),
        Index(
            "ix_entity_ts_refs_entity_property_source",
            "entity_id",
            "property_name",
            "mapping_id",
            "project_branch_id",
            "identity_filter_key",
            unique=True,
            postgresql_nulls_not_distinct=True,
        ),
        # ix_entity_ts_refs_mapping (mapping_id) was dropped (0617): every
        # mapping lookup, re-point and the mappings FK cascade read
        # ix_entity_ts_refs_mapping_branch_property_id, which leads with it.
        # Used by re-materialization to drop stale refs when a
        # DataTable is archived.
        Index("ix_entity_ts_refs_datatable", "datatable_id"),
        # Project deletes cascade by project_id; without this they scan the table.
        Index("ix_entity_ts_refs_project", "project_id"),
        Index("ix_entity_ts_refs_branch", "project_branch_id"),
        # The materialization-run FK cascades on delete (0403).
        Index(
            "ix_entity_timeseries_property_refs_materialization_run_id",
            "materialization_run_id",
        ),
    )

    tenant_id: Optional[uuid.UUID] = Field(default=None)
    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
    )
    project_branch_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("project_branches.id", ondelete="CASCADE"),
            nullable=True,
        ),
    )
    entity_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("entities.id", ondelete="CASCADE"), nullable=False),
    )
    mapping_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("tabular_ontology_mappings.id", ondelete="CASCADE"),
            nullable=False,
        ),
    )
    materialization_run_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("tabular_ontology_materialization_runs.id", ondelete="CASCADE"),
            nullable=False,
        ),
    )
    datatable_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("data_tables.id", ondelete="CASCADE"), nullable=False),
    )
    property_name: str = Field(max_length=128)
    timestamp_column: str = Field(max_length=128)
    value_column: str = Field(max_length=128)
    # One of TIME_SERIES_VALUE_TYPES. The query endpoint uses this to
    # coerce the cell value before serializing -- a numeric column
    # read as a Python Decimal would otherwise round-trip wrong
    # through the JSON encoder.
    value_type: str = Field(max_length=32)
    # Static SQL WHERE-clause filter applied to the underlying
    # DataTable so the read returns only rows for THIS entity. Built
    # from the entity's identity tuple at materialize time, e.g.
    # ``{"coin_id": "bitcoin"}`` for the Bitcoin entity. The query
    # endpoint composes this with the operator-supplied time range.
    # Stable text rendering of identity_filter for the uniqueness key:
    # JSONB has no default btree opclass and its key order is not stable
    # across writers, so the index needs a canonical scalar.
    identity_filter_key: str = Field(default="", max_length=512)
    identity_filter: dict = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )


__all__ = [
    "EntityTabularContribution",
    "EntityTimeSeriesCache",
    "EntityTimeSeriesSourceCache",
    "EntityTimeSeriesPropertyRef",
    "NUMERIC_TIME_SERIES_SHADOWS",
    "TIME_SERIES_SHADOWS",
    "TIME_SERIES_VALUE_TYPES",
    "TabularOntologyMapping",
    "TabularOntologyMappingRead",
    "TabularMaterializationPreparationCursor",
    "TabularMaterializationRunCursor",
    "TabularOntologyMaterializationRun",
    "TabularOntologyMaterializationRunRead",
    "TabularOntologyProjectMaterializationRunRead",
    "TabularOntologyProjectorLastRunRead",
    "TabularOntologyRelationshipProjectorStatusRead",
    "TabularOntologyProjectorStatusRead",
    "TabularOntologyProfile",
    "TabularOntologyProfileRead",
    "TabularOntologyProposal",
    "TabularOntologyProposalRead",
]
