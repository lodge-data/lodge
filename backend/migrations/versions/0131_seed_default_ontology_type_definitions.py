"""Seed default ontology type definitions.

Revision ID: 0131
Revises: 0130
Create Date: 2026-04-30

The runtime ontology schema has always exposed default entity and
relationship types when a project has no custom schema. The enterprise
admin library tables were introduced later and started empty, which made
the Entity Types and Relationship Types tabs look blank even though
extraction was already using the defaults.

Seed those defaults as real library rows so admins can fully control
them through the existing CRUD/deprecate/delete surfaces.
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op

revision: str = "0131"
down_revision: Union[str, None] = "0130"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        """
        WITH tenant_scope AS (
            SELECT NULL::uuid AS tenant_id
            UNION ALL
            SELECT id AS tenant_id FROM tenants
        ),
        defaults(name, display_name, properties) AS (
            VALUES
                (
                    'person',
                    'Person',
                    '[{"name":"role","type":"string"},{"name":"title","type":"string"},{"name":"affiliation","type":"string"},{"name":"department","type":"string"}]'::jsonb
                ),
                (
                    'organization',
                    'Organization',
                    '[{"name":"type","type":"string"},{"name":"location","type":"string"},{"name":"sector","type":"string"}]'::jsonb
                ),
                (
                    'place',
                    'Place',
                    '[{"name":"type","type":"string"},{"name":"region","type":"string"},{"name":"address","type":"string"}]'::jsonb
                ),
                (
                    'event',
                    'Event',
                    '[{"name":"date","type":"date"},{"name":"type","type":"string"},{"name":"participants","type":"string"}]'::jsonb
                ),
                (
                    'theme',
                    'Theme',
                    '[{"name":"description","type":"string"},{"name":"domain","type":"string"}]'::jsonb
                )
        )
        INSERT INTO entity_type_definitions (
            id,
            tenant_id,
            name,
            display_name,
            description,
            properties,
            icon,
            color,
            deprecated_at,
            created_at,
            updated_at,
            created_by
        )
        SELECT
            gen_random_uuid(),
            tenant_scope.tenant_id,
            defaults.name,
            defaults.display_name,
            'Default ontology entity type',
            defaults.properties,
            NULL,
            NULL,
            NULL,
            now(),
            now(),
            NULL
        FROM tenant_scope
        CROSS JOIN defaults
        WHERE NOT EXISTS (
            SELECT 1
            FROM entity_type_definitions existing
            WHERE existing.name = defaults.name
              AND existing.tenant_id IS NOT DISTINCT FROM tenant_scope.tenant_id
        )
        """
    )

    op.execute(
        """
        WITH tenant_scope AS (
            SELECT NULL::uuid AS tenant_id
            UNION ALL
            SELECT id AS tenant_id FROM tenants
        ),
        defaults(name, display_name, from_entity_type, to_entity_type) AS (
            VALUES
                ('works_at', 'Works At', 'person', 'organization'),
                ('located_in', 'Located In', 'organization', 'place'),
                ('participated_in', 'Participated In', 'person', 'event'),
                ('affiliated_with', 'Affiliated With', 'person', 'organization'),
                ('related_to', 'Related To', '*', '*')
        )
        INSERT INTO relationship_type_definitions (
            id,
            tenant_id,
            name,
            display_name,
            description,
            from_entity_type,
            to_entity_type,
            cardinality,
            properties,
            deprecated_at,
            created_at,
            updated_at,
            created_by
        )
        SELECT
            gen_random_uuid(),
            tenant_scope.tenant_id,
            defaults.name,
            defaults.display_name,
            'Default ontology relationship type',
            defaults.from_entity_type,
            defaults.to_entity_type,
            'many_to_many',
            '[]'::jsonb,
            NULL,
            now(),
            now(),
            NULL
        FROM tenant_scope
        CROSS JOIN defaults
        WHERE NOT EXISTS (
            SELECT 1
            FROM relationship_type_definitions existing
            WHERE existing.name = defaults.name
              AND existing.tenant_id IS NOT DISTINCT FROM tenant_scope.tenant_id
        )
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DELETE FROM relationship_type_definitions
        WHERE description = 'Default ontology relationship type'
          AND created_by IS NULL
          AND name IN (
              'works_at',
              'located_in',
              'participated_in',
              'affiliated_with',
              'related_to'
          )
        """
    )
    op.execute(
        """
        DELETE FROM entity_type_definitions
        WHERE description = 'Default ontology entity type'
          AND created_by IS NULL
          AND name IN (
              'person',
              'organization',
              'place',
              'event',
              'theme'
          )
        """
    )
