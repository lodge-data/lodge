"""Who is inside which fence, and since when.

Fence rules need MEMORY. Containment is a pure function of the current
placements, so a sweep that only asked "who is inside right now" would answer
"the truck is in the yard" on every tick forever, and "a truck entered the
yard" would fire every thirty seconds for as long as it stayed parked. An
occupancy row is the difference between a state and an event: the sweep
compares what it sees against what is already open, and only the difference is
news.

One row per stay, not per fence-entity pair. ``entered_at`` is when this stay
began and never moves; ``last_seen_at`` moves every sweep the entity is still
inside; ``exited_at`` is NULL for exactly as long as the entity is in the zone,
and stamping it closes the stay. Leaving and coming back opens a NEW row with a
new ``entered_at``, which is what makes "entered again" a genuinely new
occurrence while a re-sweep of the same stay is not.

``entered_at`` is also the dwell index. "A container has sat in quarantine for
three days" is ``now() - entered_at >= threshold`` over the open rows, which is
an index range scan, not a walk of a history table.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import Column, DateTime, ForeignKey, Index, text
from sqlmodel import Field, SQLModel

from backend.models.base import ProjectBranchMixin, TenantMixin, TimestampMixin, UUIDMixin


class GeofenceOccupancy(
    UUIDMixin, TimestampMixin, TenantMixin, ProjectBranchMixin, SQLModel, table=True
):
    """One entity's stay inside one geofence."""

    __tablename__ = "geofence_occupancies"
    __table_args__ = (
        # THE most dangerous line in this table, and it is dangerous by
        # omission rather than by commission.
        #
        # The index is PARTIAL on ``exited_at IS NULL``, so it constrains what
        # it is supposed to: an entity may have many closed stays in a fence
        # and at most one open one. It is the ``project_branch_id`` column that
        # needs NULLS NOT DISTINCT. Main writes that column as NULL, and under
        # Postgres's default (nulls distinct) every Main row is distinct from
        # every other Main row no matter what the other two columns say -- so
        # the constraint would silently constrain NOTHING on Main. The sweep's
        # upsert would find no conflict target to match, open a brand new
        # occupancy on every single tick, and ``entered_at`` would forever be
        # thirty seconds ago: no entry would ever be a repeat, and no dwell
        # would ever reach its threshold.
        #
        # This repo has an incident of exactly this shape in the other
        # direction (migration 0393 collapsed contribution provenance by
        # applying the flag where rows were legitimately distinct). The test
        # that pins it is
        # ``backend/tests/unit/network/test_geofence_occupancy_constraints.py``, which
        # opens the same (geofence, entity) stay twice on Main and asserts the
        # second raises IntegrityError. Without the flag that test passes
        # silently, which is the whole reason it asserts a raise rather than a
        # count.
        Index(
            "uq_geofence_occupancy_open",
            "geofence_entity_id",
            "entity_id",
            "project_branch_id",
            unique=True,
            postgresql_where=text("exited_at IS NULL"),
            postgresql_nulls_not_distinct=True,
        ),
        # The sweep's own read: every open stay in one fence, in one scope.
        # ``entered_at`` is a key column rather than an INCLUDE because the
        # dwell sweep ranges on it.
        Index(
            "ix_geofence_occupancies_open",
            "project_id",
            "tenant_id",
            "geofence_entity_id",
            "entered_at",
            "project_branch_id",
            postgresql_where=text("exited_at IS NULL"),
        ),
        # "Where has this entity been" -- the occupant-side read, used when an
        # operator opens a truck rather than a yard.
        Index(
            "ix_geofence_occupancies_entity",
            "entity_id",
            "entered_at",
        ),
    )

    project_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        )
    )
    #: The fence. An entity of the ``geofence`` type, not a row in a bespoke
    #: table, so deleting the fence takes its occupancies with it.
    geofence_entity_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("entities.id", ondelete="CASCADE"),
            nullable=False,
        )
    )
    #: The occupant.
    entity_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("entities.id", ondelete="CASCADE"),
            nullable=False,
        )
    )
    # ``server_default`` on BOTH the migration and the model kwargs, or a COPY
    # writer that does not list the column hits NotNullViolation. That trap has
    # been hit twice in this repo (see entity_type_definitions.geo_track_binding
    # and migration notes on 0393); the ORM-only default is not enough because
    # a Core INSERT and a COPY never run the mapper hooks.
    entered_at: datetime = Field(
        sa_column=Column(
            DateTime(timezone=True),
            nullable=False,
            server_default=text("now()"),
        )
    )
    #: NULL means still inside. Stamping it closes the stay.
    exited_at: Optional[datetime] = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )
    #: Advanced every sweep the entity is still inside. Distinct from
    #: ``updated_at``, which any write moves: this one says when containment
    #: was last actually CONFIRMED, so a stale sweep is visible rather than
    #: looking like a live occupancy.
    last_seen_at: datetime = Field(
        sa_column=Column(
            DateTime(timezone=True),
            nullable=False,
            server_default=text("now()"),
        )
    )


__all__ = ["GeofenceOccupancy"]
