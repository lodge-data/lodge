"""Eligibility rules for the Main-only, whole-project facet cache.

See ``backend.modules.ontology.property_values.facet_summary`` for why these
are the whole rule: a branch never reflects Main's cache, a public read must
also honour ``embed`` (which the shared rows were not counted under), and only
a caller cleared for every access tuple of the project sees the population the
shared rows count. ``lodge_project_unrestricted_access`` needs the database, so
this is an integration test -- see
``backend/tests/api/ontology/test_entity_facets_bounded_and_cache.py`` for the fuller
cleared-vs-uncleared proof through the actual read path.
"""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session

from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.modules.ontology.property_values.facet_summary import cache_eligible
from backend.modules.permissions.disclosure import public_disclosure
from backend.tests.support.guest_access import (
    define_dimension,
    grant_principal,
    restrict_entity,
    restrict_operation,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def _entity(db_session: Session, project: Project) -> Entity:
    entity = Entity(
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_type="school",
        canonical_name=f"School {uuid.uuid4().hex[:6]}",
    )
    db_session.add(entity)
    db_session.flush()
    return entity


def _eligible(db_session: Session, project: Project, principal: AccessPrincipal) -> bool:
    with tenant_scope(project.tenant_id), principal_scope(principal):
        return cache_eligible(db_session, project.id, current_project_branch_id=None)


def test_main_without_access_tuples_is_eligible_for_every_caller(
    db_session: Session, project: Project, normal_user: User
) -> None:
    _entity(db_session, project)
    assert _eligible(db_session, project, AccessPrincipal("user", str(normal_user.id)))
    assert _eligible(db_session, project, AccessPrincipal("guest", str(uuid.uuid4())))


def test_a_branch_is_never_eligible(
    db_session: Session, project: Project, normal_user: User
) -> None:
    with (
        tenant_scope(project.tenant_id),
        principal_scope(AccessPrincipal("user", str(normal_user.id))),
    ):
        assert (
            cache_eligible(db_session, project.id, current_project_branch_id=uuid.uuid4()) is False
        )


def test_a_caller_without_a_principal_is_never_eligible(
    db_session: Session, project: Project
) -> None:
    with tenant_scope(project.tenant_id), principal_scope(None):
        assert cache_eligible(db_session, project.id, current_project_branch_id=None) is False


def test_a_restricted_record_makes_the_cache_ineligible_until_the_caller_is_cleared(
    db_session: Session, project: Project, normal_user: User
) -> None:
    restricted = _entity(db_session, project)
    defined = define_dimension(db_session, project, "team", ["staff"])
    restrict_entity(db_session, defined, restricted.id, "staff")
    reader = AccessPrincipal("user", str(normal_user.id))

    assert _eligible(db_session, project, reader) is False
    grant_principal(db_session, defined, reader, "staff")
    assert _eligible(db_session, project, reader) is True


def test_an_aggregate_only_restriction_makes_the_cache_ineligible_for_uncleared_callers(
    db_session: Session, project: Project, normal_user: User
) -> None:
    restricted = _entity(db_session, project)
    defined = define_dimension(db_session, project, "team", ["analyst"])
    restrict_operation(db_session, defined, "entity", restricted.id, "aggregate", "analyst")
    reader = AccessPrincipal("user", str(normal_user.id))

    assert _eligible(db_session, project, reader) is False
    grant_principal(db_session, defined, reader, "analyst")
    assert _eligible(db_session, project, reader) is True


def test_a_public_read_is_never_eligible(
    db_session: Session, project: Project, normal_user: User
) -> None:
    _entity(db_session, project)
    reader = AccessPrincipal("user", str(normal_user.id))
    with tenant_scope(project.tenant_id), principal_scope(reader), public_disclosure():
        assert cache_eligible(db_session, project.id, current_project_branch_id=None) is False
