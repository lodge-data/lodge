"""The bounded visibility probe honors the selected project branch."""

import pytest

from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.knowledge.entities import Entity
from backend.models.project_branches import ProjectBranch
from backend.modules.ontology.entity_ordering import parse_entity_order
from backend.modules.ontology.entity_visibility import entity_visibility

pytestmark = pytest.mark.integration


def test_has_any_respects_branch_visibility(db_session, project):
    branch = ProjectBranch(tenant_id=project.tenant_id, project_id=project.id, name="Other view")
    db_session.add(branch)
    db_session.commit()
    principal = AccessPrincipal("user", str(project.owner_id))
    with (
        tenant_scope(project.tenant_id),
        principal_scope(principal),
        selected_branch_scope(branch.id),
    ):
        db_session.add(
            Entity(
                tenant_id=project.tenant_id,
                project_id=project.id,
                project_branch_id=branch.id,
                entity_type="branch_person",
                canonical_name="Branch person",
                aliases=[],
                properties={},
                mention_count=1,
                source_documents=[],
            )
        )
        db_session.commit()
        visible = entity_visibility(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            entity_type="branch_person",
            operation="aggregate",
        )
        assert visible.page(order=parse_entity_order("name", definitions_by_name={}), limit=1)
        assert visible.has_any()

    with tenant_scope(project.tenant_id), principal_scope(principal), selected_branch_scope(None):
        hidden = entity_visibility(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            entity_type="branch_person",
            operation="aggregate",
        )
        assert not hidden.has_any()
