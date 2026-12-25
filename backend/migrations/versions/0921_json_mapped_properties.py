"""Declare json the entity type properties a spreadsheet mapping loads as json.

A mapping column of type ``json`` materializes the decoded object (a route
plan, a stop list) into its property, but approval and installed starters
declared that property ``string``, the only type the library had for it. Once
writes were checked against declared types, every later write of the same
object through an operation effect or the API was refused: the operations
starter's "Reroute via El Paso" and "Restore original route" failed with 409.

The library now has a ``json`` type. This revision redeclares, on every type
row (Main and branch working copies), each ``string`` property that a mapping
of the same project and entity type loads as ``json``. A property declared
``temporal: true`` keeps its type: a json value cannot be dated, and redeclaring
it would leave a definition validation refuses. Stored values are not touched;
they are already the objects the mapping decoded.

It waits for runtime convergence because a runtime that predates the ``json``
type refuses to save a type declaring it.

Revision ID: 0921_json_mapped_properties
Revises: 0920_resume_item_404_stopped
"""

from alembic import op

revision = "0921_json_mapped_properties"
down_revision = "0920_resume_item_404_stopped"
branch_labels = None
depends_on = None
requires_runtime_convergence = True

_JSON_MAPPED = """
    SELECT m.tenant_id,
           m.project_id,
           m.mapping_config->>'entity_type' AS entity_type,
           array_agg(DISTINCT pm->>'property') AS names
    FROM tabular_ontology_mappings AS m
    CROSS JOIN LATERAL jsonb_array_elements(
        CASE WHEN jsonb_typeof(m.mapping_config->'property_mappings') = 'array'
             THEN m.mapping_config->'property_mappings'
             ELSE '[]'::jsonb END
    ) AS pm
    WHERE jsonb_typeof(pm) = 'object'
      AND pm->>'type' = 'json'
      AND pm->>'property' IS NOT NULL
    GROUP BY 1, 2, 3
"""


def _retype(*, condition: str, to_type: str, joined_from: str = "", join_on: str = "") -> str:
    """Set ``type`` to ``to_type`` on every property matching ``condition``.

    Rows whose properties hold no match are left alone, so their
    ``updated_at`` does not move; property order is kept.
    """

    return f"""
    UPDATE entity_type_definitions AS etd
    SET properties = (
            SELECT jsonb_agg(
                CASE WHEN {condition}
                     THEN jsonb_set(prop, '{{type}}', '"{to_type}"')
                     ELSE prop END
                ORDER BY position
            )
            FROM jsonb_array_elements(etd.properties) WITH ORDINALITY AS t(prop, position)
        ),
        updated_at = now()
    {joined_from}
    WHERE jsonb_typeof(etd.properties) = 'array'
      {join_on}
      AND EXISTS (
          SELECT 1 FROM jsonb_array_elements(etd.properties) AS prop
          WHERE {condition}
      )
"""


#: Redeclares json every string property a mapping loads as json.
UPGRADE_SQL = _retype(
    condition="""jsonb_typeof(prop) = 'object'
        AND prop->>'type' = 'string'
        AND prop->>'name' = ANY(mapped.names)
        AND (prop->>'temporal') IS DISTINCT FROM 'true'""",
    to_type="json",
    joined_from=f"FROM ({_JSON_MAPPED}) AS mapped",
    join_on="""AND etd.project_id = mapped.project_id
      AND etd.tenant_id IS NOT DISTINCT FROM mapped.tenant_id
      AND etd.name = mapped.entity_type""",
)

#: The runtime a downgrade returns to has no json type and refuses a type that
#: declares one, so every json property returns to string.
DOWNGRADE_SQL = _retype(
    condition="jsonb_typeof(prop) = 'object' AND prop->>'type' = 'json'",
    to_type="string",
)


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute(UPGRADE_SQL)


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute(DOWNGRADE_SQL)
