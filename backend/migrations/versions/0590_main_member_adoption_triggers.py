"""Main inserts land on a merged branch's row instead of duplicating it.

A membership merge leaves merge-in-place rows labelled with the merged branch
while they count as Main. Their unique keys include the label, so a later Main
insert with the same natural key would otherwise create a second, NULL-labelled
Main row beside it. This BEFORE INSERT trigger gives such an insert the member's
label, so it conflicts with the member row: ``ON CONFLICT`` upserts update that
row in place (it stays Main), and a plain insert fails exactly as a duplicate
Main insert always has. Rewriting the member row instead is not possible:
Postgres refuses to let ON CONFLICT touch a row the same command already
modified. Branch inserts are untouched, and the member probe is one lookup in a
table that is empty until a membership merge runs.

Revision ID: 0590
Revises: 0589
"""

from alembic import op

revision = "0590"
down_revision = "0589"
branch_labels = None
depends_on = None

_MEMBERS = "ARRAY(SELECT branch_id FROM project_main_members WHERE state = 'member')"

# Snapshot of MERGE_IN_PLACE_TABLES unique keys at this revision:
# (table, label column, keys, derived namespace column). The first column of
# each key must be present for the key to apply (the property value keys are
# partial unique indexes on a non-NULL target).
_SPECS = (
    (
        "ontology_property_values",
        "project_branch_id",
        (("entity_id", "property_name"), ("relationship_id", "property_name")),
        None,
    ),
    (
        "entity_timeseries_property_refs",
        "project_branch_id",
        (("entity_id", "property_name", "mapping_id", "identity_filter_key"),),
        None,
    ),
    (
        "tabular_relationship_bundles",
        "branch_scope_id",
        (("mapping_id", "row_key", "chunk_ordinal"),),
        "branch_scope_id",
    ),
)


def _function_name(table: str) -> str:
    return f"lodge_adopt_main_member_{table}"


def _adoption_sql(table: str, keys: tuple[tuple[str, ...], ...], namespace: str | None) -> str:
    member_label = namespace or "project_branch_id"
    assignments = "NEW.project_branch_id := member;"
    if namespace is not None:
        assignments += f" NEW.{namespace} := member;"
    statements = []
    for key in keys:
        first, *rest = key
        matches = " AND ".join(
            [f"target.{first} = NEW.{first}"]
            + [f"target.{column} IS NOT DISTINCT FROM NEW.{column}" for column in rest]
        )
        statements.append(
            f"""
        IF NEW.{first} IS NOT NULL THEN
            SELECT target.{member_label} INTO member FROM {table} AS target
             WHERE {matches}
               AND target.{member_label} = ANY({_MEMBERS})
             LIMIT 1;
            IF FOUND THEN
                {assignments}
                RETURN NEW;
            END IF;
        END IF;"""
        )
    return "".join(statements)


def adoption_trigger_statements() -> list[str]:
    """DDL for every adoption trigger; tests replay it on a create_all schema."""

    statements = []
    for table, _label, keys, namespace in _SPECS:
        function = _function_name(table)
        statements += [
            f"""
            CREATE OR REPLACE FUNCTION {function}() RETURNS trigger
            LANGUAGE plpgsql AS $$
            DECLARE
                member uuid;
            BEGIN
                IF NEW.project_branch_id IS NULL
                   AND EXISTS (SELECT 1 FROM project_main_members WHERE state = 'member') THEN
                    {_adoption_sql(table, keys, namespace)}
                END IF;
                RETURN NEW;
            END;
            $$;
            """,
            f"DROP TRIGGER IF EXISTS trg_{function} ON {table}",
            f"CREATE TRIGGER trg_{function} BEFORE INSERT ON {table} "
            f"FOR EACH ROW EXECUTE FUNCTION {function}()",
        ]
    return statements


def upgrade() -> None:
    for statement in adoption_trigger_statements():
        op.execute(statement)


def downgrade() -> None:
    for table, _label, _keys, _namespace in _SPECS:
        function = _function_name(table)
        op.execute(f"DROP TRIGGER IF EXISTS trg_{function} ON {table}")
        op.execute(f"DROP FUNCTION IF EXISTS {function}()")
