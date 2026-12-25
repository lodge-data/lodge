"""Batched admission of known identifiers, including public embed release."""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session

from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.modules.assets.types import AssetKind
from backend.modules.permissions import add_member
from backend.modules.permissions.data_access.public_embed import (
    filter_public_records,
    public_embed_hidden,
)
from backend.modules.permissions.data_access.record_admission import (
    UngovernedSession,
    hidden_ids,
    visible_ids,
    withheld_fields,
)
from backend.modules.permissions.disclosure import public_disclosure
from backend.tests.support.guest_access import (
    define_dimension,
    grant_principal,
    owner_role,
    restrict_entity,
    restrict_operation,
)

pytestmark = pytest.mark.integration


def _entity(session: Session, project: Project, name: str) -> Entity:
    entity = Entity(
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_type="Person",
        canonical_name=name,
        properties={"name": name, "salary": 10},
    )
    session.add(entity)
    session.flush()
    return entity


def _add_viewer(session: Session, project: Project, user: User) -> None:
    """Make ``user`` a viewer of ``project`` with no dimension grants.

    Row-level security admits a person to a project's records only when they can
    read the project, so admission is exercised on a member, not an outsider.
    """
    add_member(
        session, project_id=project.id, user_id=user.id, role="viewer", added_by=project.owner_id
    )


def test_hidden_ids_combines_read_visibility_and_operation_requirements(
    db_session: Session, project: Project, normal_user: User
) -> None:
    open_record = _entity(db_session, project, "Open")
    staff_only = _entity(db_session, project, "Staff only")
    agent_only = _entity(db_session, project, "Agent restricted")
    field_only = _entity(db_session, project, "Field restricted")
    defined = define_dimension(db_session, project, "team", ["staff", "other"])
    restrict_entity(db_session, defined, staff_only.id, "staff")
    restrict_operation(db_session, defined, "entity", agent_only.id, "agent", "other")
    restrict_operation(
        db_session, defined, "entity", field_only.id, "agent", "other", property_name="salary"
    )
    _add_viewer(db_session, project, normal_user)
    reader = AccessPrincipal("user", str(normal_user.id))
    ids = [open_record.id, staff_only.id, agent_only.id, field_only.id, uuid.uuid4()]

    with tenant_scope(project.tenant_id), principal_scope(reader):
        assert staff_only.id not in visible_ids(db_session, project.id, AssetKind.ENTITY, ids)
        read_hidden = hidden_ids(db_session, project.id, AssetKind.ENTITY, ids)
        agent_hidden = hidden_ids(db_session, project.id, AssetKind.ENTITY, ids, "agent")
        fields = withheld_fields(db_session, project.id, AssetKind.ENTITY, ids, "agent")
    assert read_hidden == {staff_only.id, ids[-1]}
    assert agent_hidden == {staff_only.id, agent_only.id, ids[-1]}
    assert fields == {field_only.id: frozenset({"salary"})}

    grant_principal(db_session, defined, reader, "staff", "other")
    with tenant_scope(project.tenant_id), principal_scope(reader):
        assert hidden_ids(db_session, project.id, AssetKind.ENTITY, ids, "agent") == {ids[-1]}
        assert withheld_fields(db_session, project.id, AssetKind.ENTITY, ids, "agent") == {}


def test_public_disclosure_also_requires_embed(
    db_session: Session, project: Project, normal_user: User
) -> None:
    open_record = _entity(db_session, project, "Open")
    not_public = _entity(db_session, project, "Not for release")
    defined = define_dimension(db_session, project, "release", ["public"])
    restrict_operation(db_session, defined, "entity", not_public.id, "embed", "public")
    _add_viewer(db_session, project, normal_user)
    reader = AccessPrincipal("user", str(normal_user.id))
    ids = [open_record.id, not_public.id]
    rows = [{"id": open_record.id}, {"id": not_public.id}]

    with tenant_scope(project.tenant_id), principal_scope(reader):
        assert hidden_ids(db_session, project.id, AssetKind.ENTITY, ids) == set()
        assert public_embed_hidden(db_session, project.id, AssetKind.ENTITY, ids) == set()
        assert (
            filter_public_records(
                db_session, project.id, AssetKind.ENTITY, rows, lambda row: row["id"]
            )
            == rows
        )
        with public_disclosure():
            assert hidden_ids(db_session, project.id, AssetKind.ENTITY, ids) == {not_public.id}
            assert public_embed_hidden(db_session, project.id, AssetKind.ENTITY, ids) == {
                not_public.id
            }
            assert filter_public_records(
                db_session, project.id, AssetKind.ENTITY, rows, lambda row: row["id"]
            ) == [rows[0]]


def test_admission_is_scoped_to_the_named_project(
    db_session: Session, project: Project, admin_user: User, normal_user: User
) -> None:
    other_project = Project(
        name="Other project", owner_id=admin_user.id, tenant_id=project.tenant_id
    )
    db_session.add(other_project)
    db_session.flush()
    here = _entity(db_session, project, "Here")
    elsewhere = _entity(db_session, other_project, "Elsewhere")
    _add_viewer(db_session, project, normal_user)
    reader = AccessPrincipal("user", str(normal_user.id))
    _add_viewer(db_session, other_project, normal_user)
    with tenant_scope(project.tenant_id), principal_scope(reader):
        assert visible_ids(db_session, other_project.id, AssetKind.ENTITY, [elsewhere.id]) == {
            elsewhere.id
        }
        assert hidden_ids(db_session, project.id, AssetKind.ENTITY, [here.id, elsewhere.id]) == {
            elsewhere.id
        }


def test_admission_refuses_ungoverned_connections(
    db_session: Session, project: Project, normal_user: User
) -> None:
    record = _entity(db_session, project, "Anyone")
    reader = AccessPrincipal("user", str(normal_user.id))
    with tenant_scope(project.tenant_id), principal_scope(reader), owner_role(db_session):
        with pytest.raises(UngovernedSession):
            hidden_ids(db_session, project.id, AssetKind.ENTITY, [record.id])
    with tenant_scope(project.tenant_id), principal_scope(None):
        with pytest.raises(UngovernedSession):
            visible_ids(db_session, project.id, AssetKind.ENTITY, [record.id])
