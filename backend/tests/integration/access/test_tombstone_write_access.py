"""Tombstone mutations obey the same principal and record scope as reads."""

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.projects.projects import Project
from backend.modules.ontology.entity_tombstones import TombstoneReason, tombstone_entities
from backend.tests.support.database_roles import owner_role
from backend.tests.support.guest_access import define_dimension, restrict_entity
from backend.tests.support.merged_entities import make_entities

pytestmark = pytest.mark.integration


def test_tombstone_insert_requires_a_principal(db_session: Session, project: Project) -> None:
    entity_id = uuid.uuid4()
    params = {"entity": entity_id, "project": project.id, "tenant": project.tenant_id}
    insert = text("""INSERT INTO entity_tombstones (entity_id, project_id, tenant_id, reason)
                     VALUES (:entity, :project, :tenant, 'branch_purged')""")
    with tenant_scope(project.tenant_id), principal_scope(None), pytest.raises(DBAPIError):
        with db_session.begin_nested():
            db_session.execute(insert, params)
    with (
        tenant_scope(project.tenant_id),
        principal_scope(AccessPrincipal("user", str(project.owner_id))),
    ):
        db_session.execute(insert, params)
        db_session.flush()
    with tenant_scope(project.tenant_id), principal_scope(None):
        assert (
            db_session.execute(
                text(
                    "UPDATE entity_tombstones SET reason='branch_change_discarded' "
                    "WHERE entity_id=:e"
                ),
                {"e": entity_id},
            ).rowcount
            == 0
        )
        assert (
            db_session.execute(
                text("DELETE FROM entity_tombstones WHERE entity_id=:e"), {"e": entity_id}
            ).rowcount
            == 0
        )
    with owner_role(db_session):
        assert (
            db_session.execute(
                text("SELECT reason FROM entity_tombstones WHERE entity_id=:e"), {"e": entity_id}
            ).scalar_one()
            == "branch_purged"
        )


def test_a_hidden_tombstone_cannot_be_changed(db_session: Session, project: Project) -> None:
    entity = make_entities(db_session, project, 1)[0]
    entity_id = entity.id
    defined = define_dimension(db_session, project, "tombstone_test", ["private"])
    restrict_entity(db_session, defined, entity_id, "private")
    with owner_role(db_session):
        assert (
            tombstone_entities(db_session, [entity_id], reason=TombstoneReason.BRANCH_PURGED) == 1
        )
    db_session.commit()
    with tenant_scope(project.tenant_id), principal_scope(AccessPrincipal("guest", "test")):
        assert (
            db_session.execute(
                text(
                    "UPDATE entity_tombstones SET reason='branch_change_discarded' "
                    "WHERE entity_id=:e"
                ),
                {"e": entity_id},
            ).rowcount
            == 0
        )
        assert (
            db_session.execute(
                text("DELETE FROM entity_tombstones WHERE entity_id=:e"), {"e": entity_id}
            ).rowcount
            == 0
        )
    with owner_role(db_session):
        assert (
            db_session.execute(
                text("SELECT reason FROM entity_tombstones WHERE entity_id=:e"), {"e": entity_id}
            ).scalar_one()
            == "branch_purged"
        )
