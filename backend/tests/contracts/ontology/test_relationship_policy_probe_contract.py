"""Relationship windows use current record and endpoint access under tenant RLS."""

from sqlalchemy import text

from backend.core.middleware.tenant_context import tenant_scope
from backend.tests.integration.access.test_ontology_relationship_reads_access import (
    test_window_withholds_edges_to_unreadable_endpoints_and_restricted_edges as _window_contract,
)
from backend.tests.integration.access.test_ontology_relationship_reads_access import world as world


def test_relationship_windows_preserve_current_access_and_database_isolation(
    world, provisioned_tenant
):
    _window_contract(world)
    with world.as_reader(), tenant_scope(provisioned_tenant.id):
        assert (
            world.session.scalar(
                text("SELECT count(*) FROM entity_relationships WHERE project_id=:project"),
                {"project": world.project.id},
            )
            == 0
        )
