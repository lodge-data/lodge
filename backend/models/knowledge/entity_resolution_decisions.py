"""Reviewed entity-resolution decisions and merge history."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

import sqlalchemy as sa
from sqlalchemy import DDL, Boolean, CheckConstraint, Column, Float, ForeignKey, Index, Text, event
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from backend.models.base import TenantMixin, TimestampMixin, UUIDMixin

RESOLUTION_DECISION_PROPOSED = "proposed"
RESOLUTION_DECISION_ACCEPTED = "accepted"
RESOLUTION_DECISION_REJECTED = "rejected"
RESOLUTION_DECISION_SUPERSEDED = "superseded"
RESOLUTION_DECISION_STATUSES: tuple[str, ...] = (
    RESOLUTION_DECISION_PROPOSED,
    RESOLUTION_DECISION_ACCEPTED,
    RESOLUTION_DECISION_REJECTED,
    RESOLUTION_DECISION_SUPERSEDED,
)
#: Written by every automated path (runs, integrity holdbacks), even when it
#: sets ``protected``; a person's accept or reject records how it compared with
#: the scorer instead ("manual", "confirmed", "corrected").
AUTO_APPLIED_DISPOSITION = "auto_applied"


def human_decision_sql(alias: str | None = None) -> str:
    """A person's merge or cannot-link: changed only by another person's decision."""

    prefix = f"{alias}." if alias else ""
    return (
        f"(({prefix}status = '{RESOLUTION_DECISION_ACCEPTED}' OR "
        f"{prefix}status = '{RESOLUTION_DECISION_REJECTED}') AND {prefix}protected IS TRUE "
        f"AND {prefix}resolution_disposition IS DISTINCT FROM '{AUTO_APPLIED_DISPOSITION}')"
    )


def governs_keyspace_sql(alias: str, entity_type_name: str) -> str:
    """``alias`` governs keyspace ``entity_type_name``: its own, or any as a person's decision."""

    return f"({alias}.entity_type_name = {entity_type_name} OR {human_decision_sql(alias)})"


HUMAN_PAIR_GUARD = "guard_entity_resolution_human_pair"
#: The columns that decide which pair a row governs and whether it is a
#: person's decision. An update that changes none of them (a snapshot, a run
#: link, ``decided_by`` cleared by a user deletion) is not re-checked, so a
#: legacy twin written before the guard existed stays writable.
_GUARDED_COLUMNS = (
    "tenant_id",
    "project_id",
    "project_branch_id",
    "pair_key",
    "status",
    "protected",
    "resolution_disposition",
)


def _human_twin_sql(written: str) -> str:
    """Another row of ``written``'s scope holding its pair as a person's decision."""

    return f"""human.project_id = {written}.project_id
           AND human.pair_key = {written}.pair_key
           AND human.tenant_id IS NOT DISTINCT FROM {written}.tenant_id
           AND human.project_branch_id IS NOT DISTINCT FROM {written}.project_branch_id
           AND human.id <> {written}.id
           AND {human_decision_sql("human")}"""


#: A person's decision governs its pair in every keyspace (``entity_type_name``):
#: no other row of the same scope may be written for a pair one already holds.
#: Inserts are checked once per statement, so a run's bulk upsert pays one join.
#: Updates are checked per row, and only when a guarded column changed:
#: Postgres cannot limit a transition-table trigger to columns, and copying
#: every updated row (snapshots included) to find the few that matter costs
#: more than probing the small human-pair index for those few.
HUMAN_PAIR_GUARD_FUNCTION_SQL = f"""
CREATE OR REPLACE FUNCTION {HUMAN_PAIR_GUARD}()
RETURNS trigger
LANGUAGE plpgsql
AS $$
DECLARE
    clash record;
BEGIN
    IF TG_LEVEL = 'STATEMENT' THEN
        SELECT written.pair_key, human.id AS human_id
        INTO clash
        FROM written_decisions written
        JOIN entity_resolution_decisions human ON {_human_twin_sql("written")}
        LIMIT 1;
    ELSE
        SELECT NEW.pair_key, human.id AS human_id
        INTO clash
        FROM entity_resolution_decisions human
        WHERE {_human_twin_sql("NEW")}
        LIMIT 1;
    END IF;
    IF FOUND THEN
        RAISE EXCEPTION USING
            ERRCODE = 'unique_violation',
            CONSTRAINT = '{HUMAN_PAIR_GUARD}',
            MESSAGE = format('entity pair %s is governed by human resolution decision %s; '
                || 'only another human decision may change it', clash.pair_key, clash.human_id);
    END IF;
    RETURN NULL;
END;
$$
"""
_GUARDED_OLD = ", ".join(f"OLD.{column}" for column in _GUARDED_COLUMNS)
_GUARDED_NEW = ", ".join(f"NEW.{column}" for column in _GUARDED_COLUMNS)
HUMAN_PAIR_GUARD_TRIGGER_SQL = (
    f"CREATE OR REPLACE TRIGGER {HUMAN_PAIR_GUARD}_insert AFTER INSERT "
    "ON entity_resolution_decisions REFERENCING NEW TABLE AS written_decisions "
    f"FOR EACH STATEMENT EXECUTE FUNCTION {HUMAN_PAIR_GUARD}()",
    f"CREATE OR REPLACE TRIGGER {HUMAN_PAIR_GUARD}_update "
    f"AFTER UPDATE OF {', '.join(_GUARDED_COLUMNS)} ON entity_resolution_decisions "
    f"FOR EACH ROW WHEN (({_GUARDED_OLD}) IS DISTINCT FROM ({_GUARDED_NEW})) "
    f"EXECUTE FUNCTION {HUMAN_PAIR_GUARD}()",
)


def is_human_decision(decision: "EntityResolutionDecision") -> bool:
    """Python twin of :func:`human_decision_sql`."""

    return (
        decision.status in (RESOLUTION_DECISION_ACCEPTED, RESOLUTION_DECISION_REJECTED)
        and decision.protected
        and decision.resolution_disposition != AUTO_APPLIED_DISPOSITION
    )


def is_human_cannot_link(decision: "EntityResolutionDecision") -> bool:
    return decision.status == RESOLUTION_DECISION_REJECTED and is_human_decision(decision)


class EntityResolutionDecision(UUIDMixin, TimestampMixin, TenantMixin, SQLModel, table=True):
    """One reviewed decision for a duplicate entity pair.

    ``pair_key`` is the stable, sorted entity-id pair captured when the
    candidate is proposed. Source/candidate FKs are nullable because accepted
    merges delete the retired entity, while snapshots preserve the audit trail.
    """

    __tablename__ = "entity_resolution_decisions"
    __table_args__ = (
        Index(
            "uq_entity_resolution_decision_pair",
            "tenant_id",
            "project_id",
            "project_branch_id",
            "entity_type_name",
            "pair_key",
            unique=True,
            postgresql_nulls_not_distinct=True,
        ),
        Index(
            "ix_entity_resolution_decision_status",
            "tenant_id",
            "project_id",
            "project_branch_id",
            "status",
        ),
        Index(
            "ix_entity_resolution_decision_project_pair",
            "project_id",
            "pair_key",
            "tenant_id",
        ),
        Index("ix_entity_resolution_decision_resolution_run", "resolution_run_id"),
        Index("ix_entity_resolution_decision_source_kind", "source_kind"),
        Index("ix_entity_resolution_decision_run_node", "proposed_by_run_node_id"),
        Index("ix_entity_resolution_decision_source_entity", "source_entity_id"),
        Index("ix_entity_resolution_decision_candidate_entity", "candidate_entity_id"),
        Index("ix_entity_resolution_decision_winner_entity", "winner_entity_id"),
        Index(
            "ix_entity_resolution_decision_protected_reject_pair",
            "project_id",
            "tenant_id",
            "entity_type_name",
            "pair_key",
            postgresql_where=sa.text("status = 'rejected' AND protected IS TRUE"),
        ),
        # The probe of the human-pair guard: small, since only people write it.
        Index(
            "ix_entity_resolution_decision_human_pair",
            "project_id",
            "pair_key",
            postgresql_where=sa.text(human_decision_sql()),
        ),
        CheckConstraint(
            "status IN ('proposed','accepted','rejected','superseded')",
            name="ck_entity_resolution_decision_status",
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
    entity_type_name: str = Field(max_length=64)
    pair_key: str = Field(max_length=160)
    source_entity_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("entities.id", ondelete="SET NULL"), nullable=True),
    )
    candidate_entity_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("entities.id", ondelete="SET NULL"), nullable=True),
    )
    source_entity_snapshot: dict = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    candidate_entity_snapshot: dict = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    source_kind: str = Field(max_length=64)
    evidence_label: str = Field(max_length=128)
    evidence_value: str = Field(max_length=2048)
    status: str = Field(default=RESOLUTION_DECISION_PROPOSED, max_length=32)
    protected: bool = Field(default=False, sa_column=Column(Boolean, nullable=False))
    resolution_run_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("entity_resolution_runs.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    proposed_by_run_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("managed_pipeline_runs.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    proposed_by_run_node_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("managed_pipeline_run_nodes.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    winner_entity_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("entities.id", ondelete="SET NULL"), nullable=True),
    )
    retired_entity_id: Optional[uuid.UUID] = Field(default=None)
    decided_by: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
    )
    decided_at: Optional[datetime] = Field(default=None)
    # The API key name ("MCP: Claude") when an agent decided for ``decided_by``;
    # NULL when that person decided in their own session.
    decided_via: Optional[str] = Field(default=None, max_length=160)
    decision_note: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    predicted_outcome: Optional[str] = Field(default=None, max_length=64)
    predicted_confidence: Optional[float] = Field(
        default=None,
        sa_column=Column(Float, nullable=True),
    )
    prediction_metadata: dict = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    resolved_outcome: Optional[str] = Field(default=None, max_length=64)
    resolution_disposition: Optional[str] = Field(default=None, max_length=32)


class EntityMergeHistory(UUIDMixin, TimestampMixin, TenantMixin, SQLModel, table=True):
    """Audit record for an accepted entity-resolution merge."""

    __tablename__ = "entity_merge_history"
    __table_args__ = (
        Index(
            "ix_entity_merge_history_project",
            "tenant_id",
            "project_id",
            "project_branch_id",
            "merged_at",
        ),
        Index("ix_entity_merge_history_decision", "decision_id"),
        Index("ix_entity_merge_history_keeper", "keeper_entity_id"),
        Index("ix_entity_merge_history_retired", "retired_entity_id"),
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
    decision_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("entity_resolution_decisions.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    entity_type_name: str = Field(max_length=64)
    keeper_entity_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("entities.id", ondelete="SET NULL"), nullable=True),
    )
    retired_entity_id: uuid.UUID
    keeper_entity_snapshot_before: dict = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    retired_entity_snapshot_before: dict = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    keeper_entity_snapshot_after: dict = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    relationship_rebase_summary: dict = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    profile_rebase_summary: dict = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    merged_by: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
    )
    merged_at: datetime


# Schema built from metadata (tests, fresh installs) carries the same guard the
# migration installs.
event.listen(
    SQLModel.metadata.tables["entity_resolution_decisions"],
    "after_create",
    DDL(HUMAN_PAIR_GUARD_FUNCTION_SQL),
)
for _trigger_sql in HUMAN_PAIR_GUARD_TRIGGER_SQL:
    event.listen(
        SQLModel.metadata.tables["entity_resolution_decisions"], "after_create", DDL(_trigger_sql)
    )


__all__ = [
    "AUTO_APPLIED_DISPOSITION",
    "HUMAN_PAIR_GUARD",
    "HUMAN_PAIR_GUARD_FUNCTION_SQL",
    "HUMAN_PAIR_GUARD_TRIGGER_SQL",
    "EntityMergeHistory",
    "EntityResolutionDecision",
    "RESOLUTION_DECISION_ACCEPTED",
    "RESOLUTION_DECISION_PROPOSED",
    "RESOLUTION_DECISION_REJECTED",
    "RESOLUTION_DECISION_STATUSES",
    "RESOLUTION_DECISION_SUPERSEDED",
    "human_decision_sql",
    "is_human_cannot_link",
    "is_human_decision",
]
