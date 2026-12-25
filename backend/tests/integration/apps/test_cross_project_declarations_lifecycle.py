"""Relationship types and mappings that name another project hold it like links do.

The database refuses a relationship type that names a project of another
tenant, whoever writes it. A project named by another project's relationship
type or active mapping cannot be deleted, and a project whose types or mappings
name another project cannot move to another tenant, even before any link exists.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.models.tenants.tenants import Tenant
from backend.modules.ontology.foreign_inbound import (
    ForeignLinksError,
    require_no_cross_project_links,
    require_no_inbound_links,
)
from backend.modules.projects.tenant_reassignment import (
    ProjectReassignmentError,
    reassign_project_tenant,
)
from backend.tests.integration.tabular.tabular_ontology_materialization_helpers import (
    _columns,
    _datatable,
)
from backend.tests.support.cross_project_world import TYPE_NAME, add_project, add_type, build_world

pytestmark = pytest.mark.integration


def _other_tenant(session: Session) -> Tenant:
    suffix = uuid.uuid4().hex[:6]
    tenant = Tenant(name=f"Other {suffix}", slug=f"other-{suffix}", status="active")
    session.add(tenant)
    session.commit()
    return tenant


def _drop_declared_type(session: Session, world) -> None:
    session.execute(
        text("DELETE FROM relationship_type_definitions WHERE project_id = :project"),
        {"project": world.home.id},
    )
    session.commit()


def _mapping_into_owner(session: Session, world) -> None:
    table = _datatable(
        session, world.home, name="Players", columns=_columns("player_id", "team_id")
    )
    session.add(
        TabularOntologyMapping(
            tenant_id=world.home.tenant_id,
            project_id=world.home.id,
            datatable_id=table.id,
            name="Players",
            schema_fingerprint="players",
            status="active",
            mapping_config={
                "entity_type": "person",
                "relationship_mappings": [
                    {"relationship_type": TYPE_NAME, "target_project_id": str(world.owner.id)}
                ],
            },
        )
    )
    session.commit()


def test_the_database_refuses_a_type_naming_another_tenants_project(
    db_session: Session, project, admin_user
) -> None:
    world = build_world(db_session, project, admin_user.id)
    tenant = _other_tenant(db_session)
    outsider = add_project(db_session, admin_user.id, "Outsider", tenant_id=tenant.id)
    db_session.commit()

    with pytest.raises(DBAPIError, match="another organization"):
        with db_session.begin_nested():
            add_type(db_session, world.home, name="scouts", to_project=outsider)
    db_session.rollback()

    with pytest.raises(DBAPIError, match="another organization"):
        with db_session.begin_nested():
            db_session.execute(
                text(
                    "UPDATE relationship_type_definitions SET to_type_project_id = :outsider "
                    "WHERE project_id = :project AND name = :name"
                ),
                {"outsider": outsider.id, "project": world.home.id, "name": TYPE_NAME},
            )
    db_session.rollback()


def test_a_project_another_projects_type_names_cannot_be_deleted(
    db_session: Session, project, admin_user
) -> None:
    world = build_world(db_session, project, admin_user.id)

    with pytest.raises(ForeignLinksError, match="relationship types or mappings") as refused:
        require_no_inbound_links(db_session, world.owner, action="deleted")

    [named_by] = refused.value.links
    assert (named_by.project_id, named_by.links, named_by.relationship_types) == (
        world.home.id,
        0,
        1,
    )


def test_a_project_another_projects_active_mapping_targets_cannot_be_deleted(
    db_session: Session, project, admin_user
) -> None:
    world = build_world(db_session, project, admin_user.id)
    _drop_declared_type(db_session, world)
    require_no_inbound_links(db_session, world.owner, action="deleted")
    _mapping_into_owner(db_session, world)

    with pytest.raises(ForeignLinksError) as refused:
        require_no_inbound_links(db_session, world.owner, action="deleted")

    [named_by] = refused.value.links
    assert (named_by.project_id, named_by.relationship_types, named_by.mappings) == (
        world.home.id,
        0,
        1,
    )


def test_a_project_whose_type_names_another_project_cannot_move_tenant(
    db_session: Session, project, admin_user
) -> None:
    world = build_world(db_session, project, admin_user.id)
    tenant = _other_tenant(db_session)

    with pytest.raises(ForeignLinksError, match="Relationship types that name another project: 1"):
        require_no_cross_project_links(db_session, world.home)
    with pytest.raises(ProjectReassignmentError, match="relationship types"):
        reassign_project_tenant(db_session, project_id=world.home.id, target_tenant_id=tenant.id)
    db_session.rollback()


def test_a_project_whose_active_mapping_targets_another_project_cannot_move_tenant(
    db_session: Session, project, admin_user
) -> None:
    world = build_world(db_session, project, admin_user.id)
    _drop_declared_type(db_session, world)
    _mapping_into_owner(db_session, world)

    with pytest.raises(ForeignLinksError, match="Active mappings that target another project: 1"):
        require_no_cross_project_links(db_session, world.home)
