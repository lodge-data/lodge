"""Materialization scratch table inventory and generation ownership."""

from sqlalchemy import text
from sqlmodel import Session

SCRATCH_TABLES = {
    "prepared_join_matches": "tabular_materialization_prepared_join_matches",
    "relationship_observations": "tabular_materialization_run_relationship_observations",
    "deferred_edges": "tabular_materialization_run_deferred_edges",
    "keys": "tabular_materialization_run_keys",
    "entities": "tabular_materialization_run_entities",
    "prepared_rows": "tabular_materialization_prepared_rows",
}
_NAMES = frozenset(SCRATCH_TABLES.values())


def scratch_table(table_name: str) -> str:
    if table_name not in _NAMES:
        raise ValueError(f"unsupported scratch table: {table_name}")
    return table_name


def cursor_scope(table_name: str) -> tuple[str, str]:
    if table_name == "tabular_materialization_prepared_rows":
        return "tabular_materialization_preparation_cursors", "generation"
    if table_name == "tabular_materialization_prepared_join_matches":
        return "tabular_materialization_join_preparation_cursors", "generation"
    return "tabular_materialization_run_cursors", "scratch_generation"


def scratch_physical_bytes(session: Session, table_names: tuple[str, ...]) -> int:
    return int(
        session.execute(
            text(
                "SELECT coalesce(sum(pg_total_relation_size(table_name::regclass)), 0) "
                "FROM unnest(CAST(:table_names AS text[])) AS names(table_name)"
            ),
            {"table_names": list(table_names)},
        ).scalar_one()
    )
