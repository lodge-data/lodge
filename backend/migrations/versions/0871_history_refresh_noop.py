"""Avoid rewriting saved graph history when its requirements are unchanged."""

from alembic import op
from sqlalchemy import text

from backend.migrations.tenant_access_patches import Edit, apply

revision = "0871_history_refresh_noop"
down_revision = "0870_governing_tuple_index"
branch_labels = None
depends_on = None

_REFRESH = "lodge_private.refresh_history_graph_inputs(text,uuid,uuid[],uuid,boolean)"
_CAPTURE = "lodge_private.capture_history_graph_inputs(uuid,boolean)"
_WHERE = (
    "WHERE i.source_kind=p_kind AND i.access_source_id=ANY(source_ids) AND i.project_id=p_project"
)
_CHANGED = """
        AND (i.source_tuple_id IS DISTINCT FROM
            public.lodge_combine_access_tuples(i.project_id, ARRAY[i.source_tuple_id] || p_extra ||
                CASE WHEN source.project_id=i.project_id THEN ARRAY[source.payload_requirement]
                ELSE ARRAY[]::uuid[] END)
            OR i.source_resolved IS DISTINCT FROM (i.source_resolved AND NOT p_unavailable
                AND (NOT source_found OR source.project_id=i.project_id)))"""
_CONTENT = "' UNION ALL SELECT %I AS id, access_tuple_id FROM public.%I WHERE %I=ANY($1)'"
_RESTRICTED = (
    "' UNION ALL SELECT DISTINCT %I AS id, access_tuple_id FROM public.%I WHERE %I=ANY($1) "
    "AND access_tuple_id IS NOT NULL'"
)


def _rewrite(*, forward: bool) -> None:
    connection = op.get_bind()
    for signature, old, new in (
        (_REFRESH, _WHERE, _WHERE + _CHANGED),
        (_CAPTURE, _CONTENT, _RESTRICTED),
    ):
        definition = connection.scalar(
            text("SELECT pg_get_functiondef(CAST(:signature AS regprocedure))"),
            {"signature": signature},
        )
        if forward and definition.count(new) == 1:
            continue  # A previous attempt committed the functions before index creation.
        edit = Edit(old, new) if forward else Edit(new, old)
        connection.execute(text(apply(signature, definition, (edit,))))


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    _rewrite(forward=True)
    # Commit the function repair before concurrent indexes can wait on old snapshots.
    # Most audit rows have no additional requirements. History needs the distinct
    # restrictions, not every repeated audit entry on the same source.
    with op.get_context().autocommit_block():
        for column in ("entity_id", "relationship_id"):
            name = "ix_property_provenance_restricted_" + column
            valid = op.get_bind().scalar(
                text("SELECT indisvalid FROM pg_index WHERE indexrelid=to_regclass(:name)"),
                {"name": "public." + name},
            )
            if valid is False:
                op.drop_index(
                    name, table_name="ontology_property_provenance", postgresql_concurrently=True
                )
            op.create_index(
                name,
                "ontology_property_provenance",
                [column, "access_tuple_id"],
                postgresql_where=text("access_tuple_id IS NOT NULL"),
                postgresql_concurrently=True,
                if_not_exists=True,
            )


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    _rewrite(forward=False)
    with op.get_context().autocommit_block():
        for column in ("entity_id", "relationship_id"):
            op.drop_index(
                "ix_property_provenance_restricted_" + column,
                table_name="ontology_property_provenance",
                postgresql_concurrently=True,
                if_exists=True,
            )
