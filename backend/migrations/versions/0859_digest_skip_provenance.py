"""Network source digest ignores provenance and blocked contract projection runs.

``lodge_network_graph_source_digest`` (0737) counted every ontology projection
run of the project, so each provenance run a property writeback recorded and
each blocked contract run made the graph look changed and forced a full
rebuild with no graph input changed. The digest now skips those two projector
kinds (``property_writeback:*`` and ``ontology_contract``) and counts every
other run as before, so it costs what 0737 cost and a new projector kind still
invalidates. Security definer, search path and grants are unchanged.

Revision ID: 0859_digest_skip_provenance
Revises: 0858_sharing_open_derived
"""

import importlib
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from alembic import op
from sqlalchemy import Connection

from backend.core.ontology.branch_visibility import main_owned_sql, same_scope_sql

revision = "0859_digest_skip_provenance"
down_revision = "0858_sharing_open_derived"
branch_labels = None
depends_on = None

#: Tables the generic per-table counter reads, each with its Main predicate.
_SOURCES = (
    "entities",
    "entity_relationships",
    "tabular_relationship_bundles",
    "entity_tabular_contributions",
    "ontology_entity_contributions",
    "entity_document_contributions",
    "ontology_relationship_contributions",
    "ontology_schemas",
    "entity_identifier_claims",
    "entity_resolution_contracts",
    "entity_resolution_decisions",
    "entity_type_definitions",
    "entity_geo_positions",
    "ontology_projection_runs",
)


def _definition() -> str:
    source = (Path(__file__).parents[1] / "sql" / "0859_digest_skip_provenance.sql").read_text()
    main = (
        "CASE source_name "
        + " ".join(
            "WHEN '"
            + table
            + "' THEN '"
            + main_owned_sql(None, table=table).replace("'", "''")
            + "'"
            for table in _SOURCES
        )
        + " ELSE 'branch_id IS NULL' END"
    )
    source = source.replace("__MAIN_PREDICATES__", main)
    source = source.replace(
        "__COMPACT_MAIN__", main_owned_sql("source_row", table="entity_tabular_contributions")
    )
    return source.replace(
        "__COMPACT_SAME_SCOPE__",
        same_scope_sql(
            "source_row.project_branch_id",
            "compact.project_branch_id",
            left_table="entity_tabular_contributions",
            right_table="tabular_relationship_assertions",
        ),
    )


@contextmanager
def _parameter_mode(no_parameters: bool) -> Iterator[Connection]:
    """Run with ``no_parameters`` set as asked, then restore the caller's mode.

    ``Connection.execution_options`` changes the shared migration connection in
    place, so an earlier migration in the same run can leave it set. The
    function body is full of ``%`` (``format('public.%I', ...)``), which reaches
    PostgreSQL intact only when the mode is known.
    """
    bind = op.get_bind()
    previous = bool(bind.get_execution_options().get("no_parameters", False))
    bind.execution_options(no_parameters=no_parameters)
    try:
        yield bind
    finally:
        bind.execution_options(no_parameters=previous)


def upgrade() -> None:
    with _parameter_mode(True) as bind:
        bind.exec_driver_sql(_definition())


def downgrade() -> None:
    op.execute("DROP FUNCTION public.lodge_network_graph_source_digest(uuid,uuid,text)")
    # 0737 sends its body through ``op.execute``, which escapes ``%`` for a
    # parameterised driver call.
    with _parameter_mode(False):
        importlib.import_module(
            "backend.migrations.versions.0737_network_graph_source_digest"
        ).upgrade()
