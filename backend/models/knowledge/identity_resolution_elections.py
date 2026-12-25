"""Recorded survivor elections for entity graph revisions (guarantee G6)."""

from __future__ import annotations

import uuid
from typing import Optional

from sqlalchemy import CheckConstraint, Column, ForeignKey, Index, UniqueConstraint
from sqlmodel import Field, SQLModel

from backend.models.base import TenantMixin, TimestampMixin, UUIDMixin

#: The survivor was already the cluster's survivor in the parent revision.
ELECTION_REASON_INHERITED = "inherited"
#: A person's decision named the survivor, creating the cluster or changing it.
ELECTION_REASON_HUMAN_DECISION = "human_decision"
#: Neither: the compiler chose it, from the decision's winner or the ranking.
ELECTION_REASON_RANKED = "ranked"
ELECTION_REASONS = (
    ELECTION_REASON_INHERITED,
    ELECTION_REASON_HUMAN_DECISION,
    ELECTION_REASON_RANKED,
)


class EntityGraphRevisionElection(UUIDMixin, TimestampMixin, TenantMixin, SQLModel, table=True):
    """The survivor of one cluster, as elected or carried by one revision.

    Like membership rows these are deltas: a revision records the clusters it
    touched, and a cluster it did not touch keeps the row of the nearest
    ancestor that did. A row names the cluster by its survivor, because a
    cluster's survivor is its id: a cluster whose survivor is merged into
    another no longer has a row that applies, and one that is split and formed
    again is elected afresh.

    ``elected_in_revision_id`` is the revision that actually made the
    election. It equals ``revision_id`` unless the row only carries an earlier
    election forward (reason ``inherited``, or a checkpoint copying the chain
    into one revision); it is NULL for survivors that predate recording.

    Not branch-scoped, like ``entity_graph_effective_memberships``: a revision
    already belongs to exactly one branch scope, and the rows follow it.
    """

    __tablename__ = "entity_graph_revision_elections"
    __table_args__ = (
        UniqueConstraint(
            "revision_id",
            "survivor_entity_id",
            name="uq_entity_graph_revision_election_survivor",
        ),
        CheckConstraint(
            "reason IN ('inherited', 'human_decision', 'ranked')",
            name="ck_entity_graph_revision_election_reason",
        ),
        # An election is looked up by survivor along a revision chain.
        Index("ix_entity_graph_revision_elections_survivor", "survivor_entity_id"),
        Index("ix_entity_graph_revision_elections_decision", "source_decision_id"),
        Index("ix_entity_graph_revision_elections_elected_in", "elected_in_revision_id"),
    )

    revision_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("entity_graph_revisions.id", ondelete="CASCADE"),
            nullable=False,
        ),
    )
    # A soft reference, like entity_graph_effective_memberships: an entity
    # delete must not cascade through every revision's record of its survivors.
    survivor_entity_id: uuid.UUID
    reason: str = Field(max_length=32)
    source_decision_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("entity_resolution_decisions.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    elected_in_revision_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("entity_graph_revisions.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
