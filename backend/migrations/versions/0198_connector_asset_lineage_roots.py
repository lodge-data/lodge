"""backfill connector lineage roots

Revision ID: 0198
Revises: 0197
Create Date: 2026-05-18 09:00:00.000000

Connectors are lineage roots but not gallery assets. This backfills
``connector -> datatable`` and ``connector -> document`` edges for
assets that already carry ``connector_config_id`` before the runtime
emitters existed.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0198"
down_revision: Union[str, None] = "0197"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        sa.text(
            """
            INSERT INTO asset_edges (
                id,
                tenant_id,
                upstream_kind,
                upstream_id,
                downstream_kind,
                downstream_id,
                edge_type,
                edge_metadata,
                locator,
                downstream_locator,
                emitter_kind,
                model_id,
                conversation_id,
                created_by,
                created_at,
                updated_at
            )
            SELECT
                gen_random_uuid(),
                cc.tenant_id,
                'connector',
                cc.id,
                'datatable',
                dt.id,
                'produces',
                jsonb_strip_nulls(jsonb_build_object(
                    'source', 'connector_sync_backfill',
                    'connector_type', cc.connector_type,
                    'source_path', dt.source_path,
                    'source_filename', dt.source_filename,
                    'provenance_envelope', jsonb_strip_nulls(jsonb_build_object(
                        'schema', 'lodge.provenance.envelope.v1',
                        'occurred_at', now(),
                        'status', 'succeeded',
                        'input_assets', jsonb_build_array(jsonb_build_object(
                            'kind', 'connector',
                            'id', cc.id::text
                        )),
                        'output_assets', jsonb_build_array(jsonb_build_object(
                            'kind', 'datatable',
                            'id', dt.id::text
                        )),
                        'emitter', jsonb_build_object('kind', 'system'),
                        'tenant_id', cc.tenant_id::text,
                        'project_id', cc.project_id::text
                    ))
                )),
                NULL,
                NULL,
                'system',
                NULL,
                NULL,
                NULL,
                now(),
                now()
            FROM data_tables dt
            JOIN connector_configs cc ON cc.id = dt.connector_config_id
            WHERE dt.connector_config_id IS NOT NULL
              AND dt.project_id = cc.project_id
            ON CONFLICT ON CONSTRAINT uq_asset_edge_endpoints_type DO NOTHING
            """
        )
    )
    op.execute(
        sa.text(
            """
            INSERT INTO asset_edges (
                id,
                tenant_id,
                upstream_kind,
                upstream_id,
                downstream_kind,
                downstream_id,
                edge_type,
                edge_metadata,
                locator,
                downstream_locator,
                emitter_kind,
                model_id,
                conversation_id,
                created_by,
                created_at,
                updated_at
            )
            SELECT
                gen_random_uuid(),
                cc.tenant_id,
                'connector',
                cc.id,
                'document',
                d.id,
                'produces',
                jsonb_strip_nulls(jsonb_build_object(
                    'source', 'connector_sync_backfill',
                    'connector_type', cc.connector_type,
                    'source_path', d.source_path,
                    'source_filename', d.title,
                    'provenance_envelope', jsonb_strip_nulls(jsonb_build_object(
                        'schema', 'lodge.provenance.envelope.v1',
                        'occurred_at', now(),
                        'status', 'succeeded',
                        'input_assets', jsonb_build_array(jsonb_build_object(
                            'kind', 'connector',
                            'id', cc.id::text
                        )),
                        'output_assets', jsonb_build_array(jsonb_build_object(
                            'kind', 'document',
                            'id', d.id::text
                        )),
                        'emitter', jsonb_build_object('kind', 'system'),
                        'tenant_id', cc.tenant_id::text,
                        'project_id', cc.project_id::text
                    ))
                )),
                NULL,
                NULL,
                'system',
                NULL,
                NULL,
                NULL,
                now(),
                now()
            FROM documents d
            JOIN connector_configs cc ON cc.id = d.connector_config_id
            WHERE d.connector_config_id IS NOT NULL
              AND d.project_id = cc.project_id
            ON CONFLICT ON CONSTRAINT uq_asset_edge_endpoints_type DO NOTHING
            """
        )
    )


def downgrade() -> None:
    op.execute(
        sa.text(
            """
            DELETE FROM asset_edges
            WHERE upstream_kind = 'connector'
              AND edge_type = 'produces'
              AND edge_metadata ->> 'source' = 'connector_sync_backfill'
            """
        )
    )
