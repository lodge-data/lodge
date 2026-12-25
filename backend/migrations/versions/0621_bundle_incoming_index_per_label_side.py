"""Split the incoming bundle index by label so Main reads only Main's bundles.

Relationship reads find the bundles that point at an entity through the GIN
index ``ix_tabular_relationship_bundle_incoming`` on ``target_entity_ids``. It
holds every branch's bundles, so a Main read of an entity also read each active
branch's bundles that target it and filtered them out afterwards.

Main now reads bundles per owner (``visible_rows_sql``): the base arm
(``project_branch_id IS NULL``) reads ``ix_tabular_relationship_bundle_incoming_base``
and the member and branch arms read ``ix_tabular_relationship_bundle_incoming_branch``
(``IS NOT NULL``). Every row is in exactly one of the two, so each bundle write
maintains one GIN index, as before. The other reader of the index, the merge's
remap of a branch's bundles, filters on its branch label and reads the branch
side.

Revision ID: 0621
Revises: 0620
"""

import sqlalchemy as sa
from alembic import op

from backend.migrations.concurrent_indexes import (
    LONG_BUILD_LOCK_TIMEOUT_MS,
    drop_index_concurrently,
    ensure_index_concurrently,
)

revision = "0621"
down_revision = "0620"
branch_labels = None
depends_on = None

_TABLE = "tabular_relationship_bundles"
_REPLACED = "ix_tabular_relationship_bundle_incoming"
_SIDES = {
    "ix_tabular_relationship_bundle_incoming_base": "project_branch_id IS NULL",
    "ix_tabular_relationship_bundle_incoming_branch": "project_branch_id IS NOT NULL",
}
#: Minutes of short lock waits: long enough to find a gap between
#: materialization transactions without holding writes behind a long wait.
_DROP_ATTEMPTS = 48


def upgrade() -> None:
    for name, where in _SIDES.items():
        ensure_index_concurrently(
            op,
            index_name=name,
            build_lock_timeout_ms=LONG_BUILD_LOCK_TIMEOUT_MS,
            table_name=_TABLE,
            columns=["target_entity_ids"],
            using="gin",
            where=sa.text(where),
            expected_fragments=("using gin (target_entity_ids)", where.lower()),
        )
    drop_index_concurrently(op, _REPLACED, attempts=_DROP_ATTEMPTS)


def downgrade() -> None:
    ensure_index_concurrently(
        op,
        index_name=_REPLACED,
        build_lock_timeout_ms=LONG_BUILD_LOCK_TIMEOUT_MS,
        table_name=_TABLE,
        columns=["target_entity_ids"],
        using="gin",
        expected_fragments=("using gin (target_entity_ids)",),
        unexpected_fragments=("where",),
    )
    for name in _SIDES:
        drop_index_concurrently(op, name, attempts=_DROP_ATTEMPTS)
