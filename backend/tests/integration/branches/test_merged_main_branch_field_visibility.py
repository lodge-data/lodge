"""A merged-Main branch copy preserves field visibility for real principals."""

import uuid

import pytest
from sqlmodel import Session

from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.modules.assets.types import AssetKind
from backend.modules.permissions.data_access.property_values import (
    readable_values,
    set_rule_properties,
)
from backend.modules.permissions.data_access.store import replace_principal_grants
from backend.modules.permissions.data_access.tuples import AccessRequirements
from backend.modules.project_branches.copy_on_write import ensure_working_copy
from backend.tests.support.main_membership import create_branch, join_main
from backend.tests.support.data_access import access_fixture as access_fixture

pytestmark = pytest.mark.integration


def test_merged_main_copy_keeps_restricted_field_inaccessible_without_marking(
    owner_engine, engine, access_fixture
):
    f = access_fixture
    with Session(owner_engine, expire_on_commit=False) as session:
        project = session.get(Project, f.project)
        merged = create_branch(session, project, "Merged")
        review = create_branch(session, project, "Review")
        with selected_branch_scope(merged.id):
            source = Entity(
                project_id=f.project,
                tenant_id=f.tenant,
                project_branch_id=merged.id,
                entity_type="person",
                canonical_name="Record",
                properties={"secret": "protected", "public": "visible"},
            )
            session.add(source)
            session.flush()
        join_main(session, project, merged)
        set_rule_properties(
            session,
            f.project,
            AssetKind.ENTITY,
            source.id,
            uuid.uuid4(),
            {"secret": AccessRequirements(markings=frozenset({f.marking}))},
        )
        with selected_branch_scope(review.id):
            copied = ensure_working_copy(
                session, source, resource_kind="entity", display_name="Review copy"
            )
            session.flush()
            copied_id, branch_id = copied.id, review.id
        session.commit()
    with tenant_scope(f.tenant), principal_scope(f.principal), selected_branch_scope(branch_id):
        with Session(engine) as session:
            assert readable_values(session, AssetKind.ENTITY, [copied_id]) == {}
    with Session(owner_engine) as session:
        replace_principal_grants(
            session,
            f.project,
            f.principal,
            source_kind="direct",
            source_id=uuid.UUID(f.principal.principal_id),
            key_ids=[f.marking],
        )
        session.commit()
    with tenant_scope(f.tenant), principal_scope(f.principal), selected_branch_scope(branch_id):
        with Session(engine) as session:
            assert readable_values(session, AssetKind.ENTITY, [copied_id])[copied_id] == {
                "secret": "protected"
            }
