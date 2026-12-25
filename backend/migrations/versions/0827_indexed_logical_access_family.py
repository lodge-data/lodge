"""Walk a record's logical access family through indexed probes.

``register_logical_asset_access`` runs from the BEFORE UPDATE OF properties
trigger on every entity row write. Its family walk joined the recursion to
every copy link the project's branch ledger holds, on an OR of two columns,
so each call read the project's complete ``project_branch_changes`` slice,
once per updated entity. The walk now
probes the four link directions one id at a time through the existing
``resource_id``, ``logical_resource_id``, ``asset_id`` and
``logical_asset_id`` indexes. The family it returns is unchanged.

Revision ID: 0827
Revises: 0826
"""

from __future__ import annotations

from pathlib import Path

from alembic import op

revision = "0827"
down_revision = "0826"
branch_labels = None
depends_on = None

_SOURCE = Path(__file__).parents[1] / "sql" / "0688_logical_asset_access.sql"
_HEADER = "CREATE FUNCTION lodge_private.register_logical_asset_access("

_PROJECT_WIDE_WALK = """    WITH RECURSIVE links AS NOT MATERIALIZED (
        SELECT resource_id AS physical_id, logical_resource_id AS logical_id
        FROM public.project_branch_changes
        WHERE project_id = p_project AND resource_kind = p_kind AND resource_id <> logical_resource_id
        UNION ALL
        SELECT asset_id, logical_asset_id FROM lodge_private.asset_access_instances
        WHERE project_id = p_project AND asset_kind = p_kind AND asset_id <> logical_asset_id
    ), family(asset_id) AS (
        SELECT p_asset
        UNION
        SELECT CASE WHEN link.physical_id = parent.asset_id THEN link.logical_id ELSE link.physical_id END
        FROM family parent JOIN links link
            ON link.physical_id = parent.asset_id OR link.logical_id = parent.asset_id
    )
"""  # noqa: E501 (verbatim 0688 text)

# Each arm follows one link direction from one known member, so every
# iteration is four index probes keyed by that member's id. A link whose
# physical end is the member contributes its logical end, and the reverse,
# exactly as the CASE in the project-wide join did.
#
# The ``OFFSET 0`` fences keep each ledger probe keyed by the member's id
# alone. Without them a cached generic plan, which sizes every project as an
# average one, may serve the project or link condition from
# ``ix_project_branch_changes_project_id`` or ``..._working_copies`` and read
# a large project's whole ledger again.
_INDEXED_WALK = """    WITH RECURSIVE family(asset_id) AS (
        SELECT p_asset
        UNION
        SELECT linked.asset_id
        FROM family parent
        CROSS JOIN LATERAL (
            SELECT c.logical_resource_id
            FROM (
                SELECT project_id, resource_kind, resource_id, logical_resource_id
                FROM public.project_branch_changes WHERE resource_id = parent.asset_id OFFSET 0
            ) c
            WHERE c.project_id = p_project AND c.resource_kind = p_kind
                AND c.resource_id <> c.logical_resource_id
            UNION ALL
            SELECT c.resource_id
            FROM (
                SELECT project_id, resource_kind, resource_id, logical_resource_id
                FROM public.project_branch_changes
                WHERE logical_resource_id = parent.asset_id OFFSET 0
            ) c
            WHERE c.project_id = p_project AND c.resource_kind = p_kind
                AND c.resource_id <> c.logical_resource_id
            UNION ALL
            SELECT i.logical_asset_id FROM lodge_private.asset_access_instances i
            WHERE i.asset_kind = p_kind AND i.asset_id = parent.asset_id
                AND i.project_id = p_project AND i.asset_id <> i.logical_asset_id
            UNION ALL
            SELECT i.asset_id FROM lodge_private.asset_access_instances i
            WHERE i.project_id = p_project AND i.asset_kind = p_kind
                AND i.logical_asset_id = parent.asset_id AND i.asset_id <> i.logical_asset_id
        ) AS linked(asset_id)
    )
"""


def _original_definition() -> str:
    sql = _SOURCE.read_text()
    start = sql.index(_HEADER)
    end = sql.index("$fn$;", start) + len("$fn$;")
    definition = sql[start:end]
    if definition.count(_PROJECT_WIDE_WALK) != 1:
        raise RuntimeError("Unexpected register_logical_asset_access definition")
    return definition.replace("CREATE FUNCTION", "CREATE OR REPLACE FUNCTION", 1)


def _apply(definition: str) -> None:
    # Replacing a function body takes no table lock, but never queue behind a
    # long writer that holds this function's catalog row.
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute(definition)


def upgrade() -> None:
    _apply(_original_definition().replace(_PROJECT_WIDE_WALK, _INDEXED_WALK))


def downgrade() -> None:
    _apply(_original_definition())
