"""Facet overlays must respect working copies and their access policy."""

import pytest
from sqlmodel import Session

from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.access.users import User
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.modules.ontology.property_values.facets import project_property_facets
from backend.modules.ontology.property_values.service import sync_entity_property_values
from backend.modules.permissions import add_member
from backend.modules.project_branches.copy_on_write import (
    ensure_working_copy,
    record_branch_deletion,
)
from backend.tests.api.ontology.test_ontology_entity_property_filters import _seed_schools
from backend.tests.support.guest_access import define_dimension, restrict_entity, restrict_operation
from backend.tests.support.protected_values import protect_property

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


@pytest.mark.parametrize(
    "case",
    [
        "edited",
        "unchanged",
        "removed",
        "deleted",
        "hidden",
        "restricted",
        "aggregate",
        "hidden_unchanged",
        "restricted_unchanged",
        "aggregate_unchanged",
    ],
)
def test_branch_facets_use_only_visible_working_values(
    db_session: Session, project: Project, normal_user: User, case: str
) -> None:
    original, _, _ = _seed_schools(db_session, project)
    normal_user.tenant_id = project.tenant_id
    db_session.add(normal_user)
    add_member(db_session, project_id=project.id, user_id=normal_user.id, role="viewer")
    branch = ProjectBranch(project_id=project.id, tenant_id=project.tenant_id, name="Working")
    db_session.add(branch)
    db_session.commit()
    with tenant_scope(project.tenant_id), selected_branch_scope(branch.id):
        copy = ensure_working_copy(
            db_session, original, resource_kind="entity", display_name="School"
        )
        if case == "deleted":
            record_branch_deletion(db_session, copy, resource_kind="entity", display_name="School")
        elif case == "removed":
            copy.properties = {k: v for k, v in copy.properties.items() if k != "state"}
            db_session.add(copy)
            sync_entity_property_values(db_session, copy)
        elif not case.endswith("unchanged"):
            copy.properties = {**copy.properties, "state": "MN"}
            db_session.add(copy)
            sync_entity_property_values(db_session, copy)
        db_session.commit()
        if case.startswith(("hidden", "restricted", "aggregate")):
            keys = define_dimension(db_session, project, "staff", ["staff"])
            if case.startswith("hidden"):
                protect_property(db_session, keys, copy.id, "state", "staff")
            elif case.startswith("restricted"):
                restrict_entity(db_session, keys, copy.id, "staff")
            else:
                restrict_operation(
                    db_session, keys, "entity", copy.id, "aggregate", "staff", property_name="state"
                )
            db_session.commit()
        with principal_scope(AccessPrincipal("user", str(normal_user.id))):
            result = project_property_facets(db_session, project.id, use_cache=False)
        rows = {row["key"]: row for row in result["filterable_properties"]}
        values = {item["value"] for item in rows["state"]["top_values"]}
        assert values == (
            {"IL", "WI"} if case == "unchanged" else {"IL", "MN"} if case == "edited" else {"IL"}
        )
