"""Every persisted relationship child must have a reviewed read boundary."""

from sqlalchemy import text
from sqlalchemy.engine import Engine


def test_relationship_child_tables_have_read_policies(owner_engine: Engine) -> None:
    with owner_engine.connect() as connection:
        rows = connection.execute(
            text(
                "SELECT c.relname, c.relrowsecurity, "
                "array_remove(array_agg(p.polname), NULL) AS policies "
                "FROM pg_catalog.pg_class c "
                "JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace "
                "JOIN pg_catalog.pg_attribute a ON a.attrelid=c.oid "
                "LEFT JOIN pg_catalog.pg_policy p ON p.polrelid=c.oid "
                "WHERE n.nspname='public' AND c.relkind IN ('r','p') "
                "AND a.attname='relationship_id' AND NOT a.attisdropped "
                "GROUP BY c.relname,c.relrowsecurity"
            )
        ).all()

    # Restricted values keep their own value policy and also follow the parent edge
    # and its endpoints of other projects.
    special = {
        "entity_restricted_properties": {"lodge_property_read", "lodge_relationship_parent_read"},
        "network_graph_projection_edges": {"lodge_relationship_endpoint_read"},
    }
    # Row security stays off here, so no project pays a probe per row; every module that
    # reads it is reviewed in test_relationship_assertion_reads_contract instead.
    unpoliced = {"tabular_relationship_assertions"}
    assert rows
    for table, enabled, policies in rows:
        if table in unpoliced:
            assert not enabled, f"{table} gained row security; revisit its reviewed readers"
            continue
        assert enabled, f"{table} has relationship data without row security"
        required = special.get(table, {"lodge_relationship_parent_read"})
        assert required <= set(policies), table
