"""Add the ``no_location_history`` placement reason.

A type that keeps its coordinates as dated observations now places each
entity at its latest known location. An entity of such a type with no
observation yet is not "missing a property": the binding is right and the
data has not arrived. The reason set is a CHECK constraint, so the new
reason has to be admitted here.

Revision ID: 0512
Revises: 0511
"""

from __future__ import annotations

from alembic import op

revision = "0512"
down_revision = "0511"
branch_labels = None
depends_on = None

_TABLE = "entity_geo_positions"
_CONSTRAINT = "ck_entity_geo_position_reason"
_PREVIOUS_REASONS = (
    "missing_property",
    "non_numeric",
    "latitude_range",
    "longitude_range",
    "geometry_unparsed",
    "geometry_empty",
)
_REASONS = (*_PREVIOUS_REASONS, "no_location_history")


def _check(reasons: tuple[str, ...]) -> str:
    quoted = ",".join(f"'{reason}'" for reason in reasons)
    return f"placement_reason IS NULL OR placement_reason IN ({quoted})"


def upgrade() -> None:
    op.drop_constraint(_CONSTRAINT, _TABLE, type_="check")
    op.create_check_constraint(_CONSTRAINT, _TABLE, _check(_REASONS))


def downgrade() -> None:
    op.execute(
        f"UPDATE {_TABLE} SET placement_reason = 'missing_property' "
        "WHERE placement_reason = 'no_location_history'"
    )
    op.drop_constraint(_CONSTRAINT, _TABLE, type_="check")
    op.create_check_constraint(_CONSTRAINT, _TABLE, _check(_PREVIOUS_REASONS))
