"""The read policies on graph tables are the ones lodge_project_has_graph_restrictions covers.

``lodge_project_has_graph_restrictions`` (migration 0862) releases a project's shared
packed graph to anonymous viewers when it finds no restriction. It is complete only
while every SELECT policy on the tables a packed graph reads hides rows through a
source it probes. A new or changed policy there could hide rows through a source it
does not probe and leak them through the shared bytes.
"""

from __future__ import annotations

import hashlib

from sqlalchemy import text
from sqlalchemy.engine import Engine

GRAPH_READ_TABLES = (
    "entities",
    "entity_profiles",
    "entity_relationships",
    "network_graph_projection_edges",
    "network_graph_projection_nodes",
    "network_graph_projections",
    "ontology_property_values",
    "tabular_relationship_bundles",
)
# 0959 scopes values and placements to hidden fields. Both sources of
# access_field_sources (property_rule_contributions and field-level
# access_requirement_contributions) are covered by the 0862 probe.
PINNED_SHA256 = "06678c6389d85c0b8abc8da7810f3484b421223e0845128bcfe50fa6e15a025b"

_READ_POLICIES = text(
    "SELECT polrelid::regclass::text, polname, polcmd::text, polpermissive, "
    "coalesce(pg_get_expr(polqual, polrelid), '') FROM pg_catalog.pg_policy "
    "WHERE polrelid::regclass::text = ANY(:tables) AND polcmd IN ('r', '*') "
    "ORDER BY 1, 2"
)


def test_graph_read_policies_match_the_public_graph_probe(owner_engine: Engine) -> None:
    with owner_engine.connect() as connection:
        rows = connection.execute(_READ_POLICIES, {"tables": list(GRAPH_READ_TABLES)}).all()
    canonical = "\n".join(
        f"{table}|{name}|{command}|{permissive}|{' '.join(qual.split())}"
        for table, name, command, permissive, qual in rows
    )
    digest = hashlib.sha256(canonical.encode()).hexdigest()
    assert digest == PINNED_SHA256, (
        "The SELECT policies on the tables a packed graph reads changed. Check that "
        "lodge_project_has_graph_restrictions (backend/migrations/sql/"
        "0862_graph_record_restrictions.sql) still finds every restriction they "
        "apply; if a policy hides rows through a new source, probe it in a new "
        "migration. Then re-pin the hash here. "
        f"Found sha256 {digest} over:\n{canonical}"
    )
