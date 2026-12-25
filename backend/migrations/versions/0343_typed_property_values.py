"""Typed property values + project-level canonical property definitions.

Two tables:

- ``ontology_property_definitions``: the project-level canonical property
  vocabulary (name, value_type, aliases, value_aliases). Cross-entity-set
  filtering ("state" on parish AND diocese AND school) needs project-level
  keys; per-type attachments stay inline on the type definitions and
  reference these by name.
- ``ontology_property_values``: the typed, indexed sidecar derived from the
  entities/edges ``properties`` JSONB - one row per (target, property), raw
  string verbatim plus the parsed value in one typed column, with partial
  covering indexes per typed column so equality/range filters are index
  scans at any corpus size.

Seeds: canonical definitions from every inline type-property entry that
exists, plus a starter set matching the er-v2 extraction prompt's generic
key guidance so most extracted fields are typed from day one.

Revision ID: 0343
Revises: 0342
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision = "0343"
down_revision = "0342"
branch_labels = None
depends_on = None

# Matches the er-v2 prompt's generic attribute-key guidance; extraction is
# never told this list - it only shapes what the fields BIND to.
STARTER_PROPERTY_DEFINITIONS = (
    ("address", "string"),
    ("city", "string"),
    ("state", "string"),
    ("postal_code", "string"),
    ("country", "string"),
    ("phone", "string"),
    ("email", "string"),
    ("website", "url"),
    ("founded_year", "number"),
    ("schedule", "string"),
    ("capacity", "number"),
    ("role_title", "string"),
)


def upgrade() -> None:
    op.create_table(
        "ontology_property_definitions",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("tenant_id", UUID(as_uuid=True), nullable=True),
        sa.Column(
            "project_id",
            UUID(as_uuid=True),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("name", sa.String(length=64), nullable=False),
        sa.Column("display_name", sa.String(length=128), nullable=True),
        sa.Column("value_type", sa.String(length=16), nullable=False, server_default="string"),
        sa.Column("enum_values", JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("aliases", JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column(
            "value_aliases", JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")
        ),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("deprecated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by", UUID(as_uuid=True), nullable=True),
        sa.UniqueConstraint(
            "tenant_id",
            "project_id",
            "name",
            name="uq_ontology_property_def_name",
            postgresql_nulls_not_distinct=True,
        ),
    )
    op.create_index(
        "ix_ontology_property_definitions_project_id",
        "ontology_property_definitions",
        ["project_id"],
    )

    op.create_table(
        "ontology_property_values",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("tenant_id", UUID(as_uuid=True), nullable=True),
        sa.Column(
            "project_id",
            UUID(as_uuid=True),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("target_kind", sa.String(length=16), nullable=False),
        sa.Column(
            "entity_id",
            UUID(as_uuid=True),
            sa.ForeignKey("entities.id", ondelete="CASCADE"),
            nullable=True,
        ),
        sa.Column(
            "relationship_id",
            UUID(as_uuid=True),
            sa.ForeignKey("entity_relationships.id", ondelete="CASCADE"),
            nullable=True,
        ),
        sa.Column("property_name", sa.String(length=128), nullable=False),
        sa.Column("value_type", sa.String(length=16), nullable=False, server_default="string"),
        sa.Column("raw_text", sa.Text(), nullable=False),
        sa.Column("value_text", sa.Text(), nullable=True),
        sa.Column("value_number", sa.Numeric(), nullable=True),
        sa.Column("value_boolean", sa.Boolean(), nullable=True),
        sa.Column("value_date", sa.Date(), nullable=True),
        sa.Column(
            "parse_status", sa.String(length=16), nullable=False, server_default="parsed"
        ),
    )
    op.create_index(
        "ix_ontology_property_values_project_id", "ontology_property_values", ["project_id"]
    )
    op.create_index(
        "ix_ontology_property_values_entity_id", "ontology_property_values", ["entity_id"]
    )
    op.create_index(
        "ix_ontology_property_values_relationship_id",
        "ontology_property_values",
        ["relationship_id"],
    )
    op.create_index(
        "ix_ontology_prop_values_entity_property",
        "ontology_property_values",
        ["entity_id", "property_name"],
        unique=True,
        postgresql_where=sa.text("entity_id IS NOT NULL"),
    )
    op.create_index(
        "ix_ontology_prop_values_relationship_property",
        "ontology_property_values",
        ["relationship_id", "property_name"],
        unique=True,
        postgresql_where=sa.text("relationship_id IS NOT NULL"),
    )
    for column in ("text", "number", "date", "boolean"):
        op.create_index(
            f"ix_ontology_prop_values_{column}",
            "ontology_property_values",
            ["project_id", "tenant_id", "property_name", f"value_{column}"],
            postgresql_include=["entity_id", "relationship_id"],
            postgresql_where=sa.text(f"value_{column} IS NOT NULL"),
        )

    # Seed canonical definitions: (a) every inline per-type property entry
    # across entity + relationship type definitions (deterministic tiebreak:
    # entity-type declarations win over relationship-type ones); (b) the
    # starter set for every project with entity type definitions (projects
    # doing extraction). Projects created AFTER this migration deliberately
    # get no starter set: their canonical vocabulary grows through type
    # creation and curation binds.
    op.execute(
        """
        INSERT INTO ontology_property_definitions
            (id, created_at, updated_at, tenant_id, project_id, name, value_type,
             enum_values, aliases, value_aliases)
        SELECT DISTINCT ON (t.tenant_id, t.project_id, p.entry->>'name')
            gen_random_uuid(), now(), now(), t.tenant_id, t.project_id,
            p.entry->>'name',
            COALESCE(NULLIF(p.entry->>'type', ''), 'string'),
            COALESCE(p.entry->'enum_values', '[]'::jsonb),
            '[]'::jsonb, '{}'::jsonb
        FROM (
            SELECT tenant_id, project_id, properties, 0 AS source_ordinal
            FROM entity_type_definitions
            UNION ALL
            SELECT tenant_id, project_id, properties, 1 AS source_ordinal
            FROM relationship_type_definitions
        ) t
        CROSS JOIN LATERAL jsonb_array_elements(COALESCE(t.properties, '[]'::jsonb)) AS p(entry)
        WHERE COALESCE(p.entry->>'name', '') <> ''
        ORDER BY t.tenant_id, t.project_id, p.entry->>'name', t.source_ordinal
        ON CONFLICT DO NOTHING
        """
    )
    starter_rows = ", ".join(
        f"('{name}', '{value_type}')" for name, value_type in STARTER_PROPERTY_DEFINITIONS
    )
    op.execute(
        f"""
        INSERT INTO ontology_property_definitions
            (id, created_at, updated_at, tenant_id, project_id, name, value_type,
             enum_values, aliases, value_aliases)
        SELECT gen_random_uuid(), now(), now(), pr.tenant_id, pr.id, starter.name,
               starter.value_type, '[]'::jsonb, '[]'::jsonb, '{{}}'::jsonb
        FROM projects pr
        CROSS JOIN (VALUES {starter_rows}) AS starter(name, value_type)
        WHERE EXISTS (
            SELECT 1 FROM entity_type_definitions d WHERE d.project_id = pr.id
        )
        ON CONFLICT DO NOTHING
        """
    )


def downgrade() -> None:
    op.drop_table("ontology_property_values")
    op.drop_table("ontology_property_definitions")
