"""Canonical restrictions survive branch copies and identity resolution."""

from __future__ import annotations

import pytest
from sqlmodel import Session

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.modules.ontology.entity_survivors import survivor_ids
from backend.modules.ontology.operations.object_state import ensure_branch_entity
from backend.modules.ontology.record_rendering import render_entity
from backend.modules.ontology.resolution.manual_merge_batch import merge_entity_batch
from backend.tests.integration.access.test_operation_runs_access import _as, _protect_property
from backend.tests.integration.access.test_operation_runs_access import member as member
from backend.tests.support.guest_access import define_dimension, grant_principal, restrict_entity
from backend.tests.unit.access.test_marking_write_protection import _entity

pytestmark = pytest.mark.unit


@pytest.mark.parametrize("property_only", [False, True])
def test_a_branch_working_copy_retains_record_and_property_restrictions(
    db_session: Session, project: Project, admin_user: User, member: User, property_only: bool
) -> None:
    entity = _entity(db_session, project, ssn="123-45-6789", city="Madison")
    main_id = entity.id
    keys = define_dimension(db_session, project, "branch", ["staff"])
    if property_only:
        _protect_property(db_session, keys, entity, "ssn", "staff")
    else:
        restrict_entity(db_session, keys, entity.id, "staff")
    branch = ProjectBranch(tenant_id=project.tenant_id, project_id=project.id, name="investigation")
    db_session.add(branch)
    db_session.flush()
    with _as(project, admin_user) as principal:
        grant_principal(db_session, keys, principal, "staff")
        with selected_branch_scope(branch.id):
            working = ensure_branch_entity(db_session, entity)
            working_id = working.id
            assert working_id != main_id
            assert render_entity(db_session, working)["properties"]["ssn"] == "123-45-6789"
    db_session.expire_all()
    with _as(project, member), selected_branch_scope(branch.id):
        visible = db_session.get(Entity, working_id)
        if property_only:
            assert visible is not None
            assert render_entity(db_session, visible)["properties"] == {"city": "Madison"}
        else:
            assert visible is None


def test_merging_duplicate_source_requirements_preserves_the_record_restriction(
    db_session: Session, project: Project, admin_user: User, member: User
) -> None:
    keeper = _entity(db_session, project, city="Madison")
    victim = _entity(db_session, project, ssn="123-45-6789")
    keeper_id, victim_id = keeper.id, victim.id
    keys = define_dimension(db_session, project, "merge", ["staff"])
    for entity in (keeper, victim):
        restrict_entity(db_session, keys, entity.id, "staff")
    with _as(project, admin_user) as principal:
        grant_principal(db_session, keys, principal, "staff")
        merge_entity_batch(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            keeper_entity_id=keeper_id,
            duplicate_entity_ids=[victim_id],
            actor_id=None,
            canonical_name=None,
            note="same person",
        )
        db_session.expire_all()
        # The duplicate stays, archived behind the keeper, and the keeper's
        # read path shows the value the duplicate carried to a cleared reader.
        retired = db_session.get(Entity, victim_id)
        assert retired is not None and retired.archived_at is not None
        assert survivor_ids(db_session, project_id=project.id, entity_ids=[victim_id]) == {
            victim_id: keeper_id
        }
        survivor = db_session.get(Entity, keeper_id)
        assert survivor is not None
        assert render_entity(db_session, survivor)["properties"]["ssn"] == "123-45-6789"
    db_session.expire_all()
    with _as(project, member):
        assert db_session.get(Entity, keeper_id) is None
        assert db_session.get(Entity, victim_id) is None
