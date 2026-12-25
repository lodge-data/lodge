"""fix stale Cesium Ion asset id for OSM Buildings tilesets.

Revision ID: 0180
Revises: 0179
Create Date: 2026-05-09 22:30:00.000000

Cesium migrated their hosted "OSM Buildings" 3D Tileset from Ion
asset ``57587`` to ``96188``; the old id 404s on every tenant token
because the asset record itself is gone, not just access-controlled.
New workspace writes use the replacement asset id; existing
``geographic_workspaces`` rows whose ``settings_json.tilesets``
already names the dead id still fail on every 3D mode entry until
they are rewritten.

This migration walks each row whose ``settings_json.tilesets``
contains an entry with ``ion_asset_id == 57587`` AND a name that
looks like the OSM Buildings asset (``osm`` and ``build`` both
present, case-insensitive), and rewrites that entry's id to
``96188``. The shape check is intentionally narrow -- the upstream
asset id swap is a public, named change and we don't want to
silently rewrite a custom asset that happens to share the integer.

Idempotent: rows without 57587 are untouched. Re-running is a
no-op. No backfill required.
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op

revision: str = "0180"
down_revision: Union[str, None] = "0179"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


OLD_ASSET_ID = 57587
NEW_ASSET_ID = 96188

# Exposed at module scope so the integration test can run the same
# statement against the test DB without re-invoking alembic.
SWAP_OSM_BUILDINGS_ASSET_ID_SQL = f"""
    UPDATE geographic_workspaces
    SET settings_json = jsonb_set(
        settings_json,
        '{{tilesets}}',
        (
            SELECT jsonb_agg(
                CASE
                    WHEN (entry->>'ion_asset_id')::int = {OLD_ASSET_ID}
                         AND lower(entry->>'name') LIKE '%osm%'
                         AND lower(entry->>'name') LIKE '%build%'
                    THEN jsonb_set(
                        entry,
                        '{{ion_asset_id}}',
                        to_jsonb({NEW_ASSET_ID}::int)
                    )
                    ELSE entry
                END
            )
            FROM jsonb_array_elements(settings_json -> 'tilesets') AS entry
        )
    )
    WHERE settings_json -> 'tilesets' @> '[{{"ion_asset_id": {OLD_ASSET_ID}}}]'::jsonb
"""


def upgrade() -> None:
    op.execute(SWAP_OSM_BUILDINGS_ASSET_ID_SQL)


def downgrade() -> None:
    # Migrating *back* would re-introduce the broken asset id.
    # Intentionally a no-op so a downgrade doesn't reactivate the bug.
    pass
