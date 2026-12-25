"""Physical and bundled own requirements both survive logical deduplication."""

import uuid

import pytest
from sqlalchemy import text

from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.logical_relationships import network_relationships_sql
from backend.modules.permissions.data_access.store import intern_requirements
from backend.tests.integration.network.network_bundled_fixtures import _seed
from backend.tests.support.guest_access import (
    _requirement,
    define_dimension,
    grant_principal,
    owner_role,
    restrict_record,
)

pytestmark = pytest.mark.integration


def test_physical_and_bundled_own_requirements_are_independent(db_session, project):
    source, target, _, overlap, *_ = _seed(db_session, project, None)
    source_id, target_id, relationship_id = source.id, target.id, overlap.id
    physical = define_dimension(db_session, project, "physical-own", ["staff"])
    bundled = define_dimension(db_session, project, "bundled-own", ["partner"])
    with owner_role(db_session):
        requirement = intern_requirements(
            db_session, project.id, _requirement(bundled, ("partner",))
        )
        db_session.execute(
            text("SELECT lodge_private.set_bundled_relationship_requirement(:p,:id,:t)"),
            {"p": project.id, "id": relationship_id, "t": requirement},
        )
        db_session.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
    restrict_record(db_session, physical, "entity_relationships", relationship_id, "staff")

    def visible():
        logical = db_session.execute(
            text(network_relationships_sql(bounded_ids=True)),
            {
                "project_id": project.id,
                "tenant_id": project.tenant_id,
                "current_project_branch_id": None,
                "relationship_ids": [relationship_id],
            },
        ).all()
        view = db_session.execute(
            text(
                "SELECT 1 FROM ontology_relationship_edges WHERE project_id=:p "
                "AND from_entity_id=:source AND to_entity_id=:target"
            ),
            {"p": project.id, "source": source_id, "target": target_id},
        ).all()
        assert bool(logical) == bool(view)
        return bool(logical)

    principal = AccessPrincipal("guest", str(uuid.uuid4()), viewer_project_id=project.id)
    with tenant_scope(project.tenant_id), principal_scope(principal):
        assert not visible()
        grant_principal(db_session, physical, principal, "staff")
        assert not visible()
        grant_principal(db_session, bundled, principal, "partner")
        assert visible()
        with owner_role(db_session):
            db_session.execute(
                text("UPDATE entity_relationships SET own_access_tuple_id=NULL WHERE id=:id"),
                {"id": relationship_id},
            )
        assert visible()
