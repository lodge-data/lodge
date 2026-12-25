"""A merge never shows a reader data from a record they could not read.

Activation folds a merged member's properties and aliases onto its survivor.
When the member is restricted and the survivor is not, the folded values
would reach everyone who can read the survivor.
"""

from __future__ import annotations

import pytest
from sqlmodel import Session

from backend.core.middleware.principal_context import AccessPrincipal
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_resolution_decisions import (
    RESOLUTION_DECISION_ACCEPTED,
    EntityResolutionDecision,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution import (
    activate_entity_graph_revision,
    create_entity_graph_revision,
)
from backend.modules.ontology.record_rendering import render_entity
from backend.tests.integration.access.test_operation_runs_access import _as, _protect_property
from backend.tests.integration.access.test_operation_runs_access import member as member  # noqa: F401
from backend.tests.support.guest_access import (
    define_dimension,
    grant_principal,
    owner_role,
    restrict_entity,
)

pytestmark = pytest.mark.integration


def _person(session: Session, project: Project, name: str, properties: dict) -> Entity:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name=name,
        aliases=[name],
        properties=properties,
        mention_count=1,
        source_documents=[],
        context_summary=name,
    )
    session.add(entity)
    session.flush()
    return entity


def _merge(session: Session, project: Project, keeper: Entity, retired: Entity) -> None:
    decision = EntityResolutionDecision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name=keeper.entity_type,
        pair_key=":".join(sorted((str(keeper.id), str(retired.id)))),
        source_entity_id=keeper.id,
        candidate_entity_id=retired.id,
        source_entity_snapshot={"id": str(keeper.id)},
        candidate_entity_snapshot={"id": str(retired.id)},
        source_kind="test",
        evidence_label="same_entity",
        evidence_value="1",
        status=RESOLUTION_DECISION_ACCEPTED,
        protected=True,
        winner_entity_id=keeper.id,
        retired_entity_id=retired.id,
        resolved_outcome="same_entity",
    )
    session.add(decision)
    session.flush()
    # The resolution worker applies merges with system authority.
    with owner_role(session):
        revision = create_entity_graph_revision(
            session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            source_kind="test",
            source_decision_ids=[decision.id],
        )
        activate_entity_graph_revision(
            session, revision_id=revision.id, tenant_id=project.tenant_id
        )
    session.flush()


def test_restricted_member_values_do_not_reach_an_open_survivor(
    db_session: Session, project: Project, member: User
) -> None:
    keeper = _person(db_session, project, "Open person", {"team": "Open team"})
    restricted = _person(
        db_session,
        project,
        "Restricted alias",
        {"medical_note": "Restricted detail"},
    )
    keys = define_dimension(db_session, project, "fold_access", ["staff"])
    restrict_entity(db_session, keys, restricted.id, "staff")

    _merge(db_session, project, keeper, restricted)

    db_session.expire_all()
    with _as(project, member):
        survivor = db_session.get(Entity, keeper.id)
        assert survivor is not None
        rendered = render_entity(db_session, survivor)
    assert rendered is not None
    assert "medical_note" not in rendered["properties"]
    assert "Restricted alias" not in rendered["aliases"]


def test_member_under_the_survivors_own_requirement_still_folds(
    db_session: Session, project: Project, member: User
) -> None:
    keeper = _person(db_session, project, "Staff person", {"team": "Staff team"})
    duplicate = _person(db_session, project, "Staff alias", {"office": "North"})
    keys = define_dimension(db_session, project, "fold_access_same", ["staff"])
    restrict_entity(db_session, keys, keeper.id, "staff")
    restrict_entity(db_session, keys, duplicate.id, "staff")

    _merge(db_session, project, keeper, duplicate)

    db_session.expire_all()
    with owner_role(db_session):
        survivor = db_session.get(Entity, keeper.id)
        assert survivor is not None
        assert survivor.properties["office"] == "North"
        assert "Staff alias" in survivor.aliases


def test_survivor_shows_a_members_protected_value_only_to_its_readers(
    db_session: Session, project: Project, member: User, admin_user: User
) -> None:
    keeper = _person(db_session, project, "Open keeper", {"team": "Open team"})
    duplicate = _person(db_session, project, "Open duplicate", {"injury": "Ankle"})
    keys = define_dimension(db_session, project, "fold_field_access", ["staff"])
    _protect_property(db_session, keys, duplicate, "injury", "staff")
    grant_principal(db_session, keys, AccessPrincipal("user", str(admin_user.id)), "staff")

    _merge(db_session, project, keeper, duplicate)

    db_session.expire_all()
    with _as(project, admin_user):
        survivor = db_session.get(Entity, keeper.id)
        assert survivor is not None
        cleared = render_entity(db_session, survivor)
    with _as(project, member):
        survivor = db_session.get(Entity, keeper.id)
        assert survivor is not None
        uncleared = render_entity(db_session, survivor)
    assert cleared is not None and cleared["properties"]["injury"] == "Ankle"
    assert uncleared is not None and "injury" not in uncleared["properties"]


def test_restricted_members_protected_value_stays_off_an_open_survivor(
    db_session: Session, project: Project, admin_user: User
) -> None:
    keeper = _person(db_session, project, "Public keeper", {"team": "Open team"})
    duplicate = _person(db_session, project, "Restricted duplicate", {"injury": "Knee"})
    keys = define_dimension(db_session, project, "fold_record_access", ["staff"])
    _protect_property(db_session, keys, duplicate, "injury", "staff")
    restrict_entity(db_session, keys, duplicate.id, "staff")
    grant_principal(db_session, keys, AccessPrincipal("user", str(admin_user.id)), "staff")

    _merge(db_session, project, keeper, duplicate)

    db_session.expire_all()
    # Even a reader cleared for the member does not see its values on a
    # survivor everyone else can read: the survivor would carry them.
    with _as(project, admin_user):
        survivor = db_session.get(Entity, keeper.id)
        assert survivor is not None
        rendered = render_entity(db_session, survivor)
    assert rendered is not None and "injury" not in rendered["properties"]
