"""A merge keeps every fact on the entity that carried it and shows it on the survivor.

Merges are revision memberships: the merged-away entity stays, archived
behind its survivor. These tests pin, per kind of fact, that what a person
or a source attached to the duplicate is still there and reaches readers of
the survivor who may read it.
"""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session, col, select

from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_profiles import EntityProfile
from backend.models.knowledge.ontology_graph_fact_proposals import GRAPH_FACT_KIND_PROFILE_FACT
from backend.models.projects.projects import Project
from backend.modules.assets.types import AssetKind
from backend.modules.ontology.entity_profiles.shared import PROFILE_STALE
from backend.modules.ontology.graph_facts.service import (
    accept_graph_fact_proposal,
    list_graph_fact_proposals,
    upsert_graph_fact_proposal,
)
from backend.modules.ontology.record_rendering import render_entity
from backend.modules.ontology.resolution.manual_merge_batch import merge_entity_batch
from backend.modules.permissions.data_access.property_values import (
    set_rule_properties,
    withdraw_rule_properties,
)
from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
from backend.tests.integration.access.test_operation_runs_access import _as, _protect_property
from backend.tests.integration.access.test_operation_runs_access import member as member  # noqa: F401
from backend.tests.support.guest_access import (
    define_dimension,
    grant_principal,
    owner_role,
    restrict_entity,
)
from backend.tests.unit.ontology.test_entity_profile_retention import _profile

pytestmark = pytest.mark.integration


def _person(session: Session, project: Project, name: str) -> Entity:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name=name,
        aliases=[name],
        properties={},
        mention_count=1,
        source_documents=[],
        context_summary=name,
    )
    session.add(entity)
    session.flush()
    return entity


def _merge(session: Session, project: Project, keeper: Entity, duplicate: Entity) -> None:
    # The resolution worker applies merges as the system.
    with principal_scope(None), owner_role(session):
        merge_entity_batch(
            session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            keeper_entity_id=keeper.id,
            duplicate_entity_ids=[duplicate.id],
            actor_id=None,
            canonical_name=None,
            note="same person",
        )
    session.flush()
    session.expire_all()


def _profile_of(session: Session, entity_id: uuid.UUID) -> EntityProfile:
    return session.scalars(
        select(EntityProfile).where(col(EntityProfile.entity_id) == entity_id)
    ).one()


def test_duplicate_profile_edits_fill_the_keeper_and_stay_on_the_duplicate(
    db_session: Session, project: Project
) -> None:
    keeper = _person(db_session, project, "Ada Keeper")
    duplicate = _person(db_session, project, "Ada Duplicate")
    _profile(
        db_session,
        project,
        keeper,
        user_overrides={"properties": {"title": "Keeper title"}},
    )
    _profile(
        db_session,
        project,
        duplicate,
        user_overrides={"properties": {"title": "Duplicate title", "nickname": "Ace"}},
    )
    duplicate_profile = _profile_of(db_session, duplicate.id)
    duplicate_profile.action_writeback = {
        "properties": {"status": "contacted"},
        "provenance": {"status": {"operation_run_id": None}},
    }
    db_session.add(duplicate_profile)
    db_session.flush()

    _merge(db_session, project, keeper, duplicate)

    keeper_profile = _profile_of(db_session, keeper.id)
    assert keeper_profile.user_overrides["properties"] == {
        "title": "Keeper title",
        "nickname": "Ace",
    }
    assert keeper_profile.action_writeback["properties"] == {"status": "contacted"}
    kept = _profile_of(db_session, duplicate.id)
    assert kept.user_overrides["properties"]["title"] == "Duplicate title"


def test_restricted_duplicate_profile_edits_stay_off_an_open_keeper(
    db_session: Session, project: Project
) -> None:
    keeper = _person(db_session, project, "Bo Keeper")
    duplicate = _person(db_session, project, "Bo Restricted")
    _profile(db_session, project, keeper, user_overrides={"properties": {"team": "Open"}})
    _profile(
        db_session,
        project,
        duplicate,
        user_overrides={"properties": {"diagnosis": "Restricted"}},
    )
    keys = define_dimension(db_session, project, "merge_profile_access", ["staff"])
    restrict_entity(db_session, keys, duplicate.id, "staff")
    keeper_id, duplicate_id = keeper.id, duplicate.id

    _merge(db_session, project, keeper, duplicate)

    keeper_profile = _profile_of(db_session, keeper_id)
    assert "diagnosis" not in keeper_profile.user_overrides["properties"]
    with owner_role(db_session):
        assert _profile_of(db_session, duplicate_id).user_overrides["properties"] == {
            "diagnosis": "Restricted"
        }


def _no_llm_summary(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "backend.modules.ontology.entity_profiles.service._llm_generated_summary",
        lambda *args, **kwargs: None,
    )


def _propose_title(session: Session, project: Project, target: Entity, title: str):
    return upsert_graph_fact_proposal(
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        fact_kind=GRAPH_FACT_KIND_PROFILE_FACT,
        title=f"Set title to {title}",
        target_entity_id=target.id,
        property_name="title",
        proposed_value=title,
    ).proposal


def test_proposals_about_the_duplicate_show_on_and_apply_to_the_keeper(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    _no_llm_summary(monkeypatch)
    keeper = _person(db_session, project, "Cy Keeper")
    duplicate = _person(db_session, project, "Cy Duplicate")
    proposal = _propose_title(db_session, project, duplicate, "Head coach")
    keeper_id, proposal_id = keeper.id, proposal.id

    _merge(db_session, project, keeper, duplicate)

    listed = list_graph_fact_proposals(
        db_session, tenant_id=project.tenant_id, project_id=project.id, entity_id=keeper_id
    )
    assert [row.id for row in listed] == [proposal_id]
    accept_graph_fact_proposal(
        db_session,
        proposal_id,
        tenant_id=project.tenant_id,
        project_id=project.id,
        actor_id=None,
    )
    db_session.flush()
    assert _profile_of(db_session, keeper_id).user_overrides["properties"]["title"] == (
        "Head coach"
    )


def test_proposals_about_a_restricted_duplicate_stay_off_an_open_keeper(
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _no_llm_summary(monkeypatch)
    keeper = _person(db_session, project, "Di Keeper")
    duplicate = _person(db_session, project, "Di Restricted")
    proposal = _propose_title(db_session, project, duplicate, "Injured")
    keys = define_dimension(db_session, project, "merge_proposal_access", ["staff"])
    restrict_entity(db_session, keys, duplicate.id, "staff")
    grant_principal(db_session, keys, AccessPrincipal("user", str(admin_user.id)), "staff")
    keeper_id, duplicate_id, proposal_id = keeper.id, duplicate.id, proposal.id

    _merge(db_session, project, keeper, duplicate)

    # Even a reviewer cleared for the duplicate does not see its proposals on
    # the open keeper, and accepting one writes the duplicate, not the keeper.
    with _as(project, admin_user):
        listed = list_graph_fact_proposals(
            db_session, tenant_id=project.tenant_id, project_id=project.id, entity_id=keeper_id
        )
        assert listed == []
        accept_graph_fact_proposal(
            db_session,
            proposal_id,
            tenant_id=project.tenant_id,
            project_id=project.id,
            actor_id=admin_user.id,
        )
        db_session.flush()
    keeper_profile = db_session.scalars(
        select(EntityProfile).where(col(EntityProfile.entity_id) == keeper_id)
    ).one_or_none()
    assert keeper_profile is None or "title" not in keeper_profile.user_overrides.get(
        "properties", {}
    )
    with owner_role(db_session):
        assert _profile_of(db_session, duplicate_id).user_overrides["properties"]["title"] == (
            "Injured"
        )


def test_a_reviewer_without_every_input_still_folds_edits_and_leaves_the_profile_stale(
    db_session: Session, project: Project, member: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    _no_llm_summary(monkeypatch)
    keeper = _person(db_session, project, "Eve Keeper")
    duplicate = _person(db_session, project, "Eve Duplicate")
    duplicate.properties = {"injury": "Wrist"}
    db_session.add(duplicate)
    db_session.flush()
    _profile(
        db_session,
        project,
        duplicate,
        user_overrides={"properties": {"nickname": "Evie"}},
    )
    keys = define_dimension(db_session, project, "merge_reviewer_access", ["staff"])
    _protect_property(db_session, keys, duplicate, "injury", "staff")
    keeper_id = keeper.id

    with _as(project, member):
        merge_entity_batch(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            keeper_entity_id=keeper.id,
            duplicate_entity_ids=[duplicate.id],
            actor_id=member.id,
            canonical_name=None,
            note="same person",
        )
        db_session.flush()

    with owner_role(db_session):
        keeper_profile = _profile_of(db_session, keeper_id)
        assert keeper_profile.user_overrides["properties"]["nickname"] == "Evie"
        assert keeper_profile.freshness_status == PROFILE_STALE


def _protect_with_rule(
    session: Session, project: Project, entity: Entity, name: str, dimension: str
) -> uuid.UUID:
    keys = define_dimension(session, project, dimension, ["staff"])
    rule_id = uuid.uuid4()
    requirement = AccessRequirements(
        frozenset({ScopeRequirement(keys.dimension, frozenset({keys.keys["staff"]}))})
    )
    with owner_role(session):
        set_rule_properties(
            session, project.id, AssetKind.ENTITY, entity.id, rule_id, {name: requirement}
        )
    session.expire_all()
    return rule_id


def _properties_seen_by(
    session: Session, project: Project, reader: User, entity_id: uuid.UUID
) -> dict:
    session.expire_all()
    with _as(project, reader):
        entity = session.get(Entity, entity_id)
        assert entity is not None
        rendered = render_entity(session, entity)
    assert rendered is not None
    return rendered["properties"]


def test_a_value_released_after_the_merge_reaches_the_keeper(
    db_session: Session, project: Project, member: User
) -> None:
    keeper = _person(db_session, project, "Fay Keeper")
    duplicate = _person(db_session, project, "Fay Duplicate")
    duplicate.properties = {"injury": "Knee"}
    db_session.add(duplicate)
    db_session.flush()
    rule_id = _protect_with_rule(db_session, project, duplicate, "injury", "merge_release")
    keeper_id = keeper.id

    _merge(db_session, project, keeper, duplicate)
    assert "injury" not in _properties_seen_by(db_session, project, member, keeper_id)

    with owner_role(db_session):
        withdraw_rule_properties(db_session, project.id, rule_id)

    assert _properties_seen_by(db_session, project, member, keeper_id)["injury"] == "Knee"


def test_a_released_value_never_overwrites_the_keepers_own(
    db_session: Session, project: Project, member: User
) -> None:
    keeper = _person(db_session, project, "Gil Keeper")
    keeper.properties = {"injury": "None"}
    duplicate = _person(db_session, project, "Gil Duplicate")
    duplicate.properties = {"injury": "Knee"}
    db_session.add_all([keeper, duplicate])
    db_session.flush()
    rule_id = _protect_with_rule(db_session, project, duplicate, "injury", "merge_release_own")
    keeper_id = keeper.id

    _merge(db_session, project, keeper, duplicate)
    with owner_role(db_session):
        withdraw_rule_properties(db_session, project.id, rule_id)

    assert _properties_seen_by(db_session, project, member, keeper_id)["injury"] == "None"


def test_a_value_released_on_a_restricted_duplicate_stays_off_an_open_keeper(
    db_session: Session, project: Project, member: User
) -> None:
    keeper = _person(db_session, project, "Hal Keeper")
    duplicate = _person(db_session, project, "Hal Restricted")
    duplicate.properties = {"injury": "Knee"}
    db_session.add(duplicate)
    db_session.flush()
    rule_id = _protect_with_rule(db_session, project, duplicate, "injury", "merge_release_record")
    keys = define_dimension(db_session, project, "merge_release_record_access", ["staff"])
    restrict_entity(db_session, keys, duplicate.id, "staff")
    keeper_id, duplicate_id = keeper.id, duplicate.id

    _merge(db_session, project, keeper, duplicate)
    with owner_role(db_session):
        withdraw_rule_properties(db_session, project.id, rule_id)
        db_session.expire_all()
        kept = db_session.get(Entity, keeper_id)
        assert kept is not None and "injury" not in (kept.properties or {})
        released = db_session.get(Entity, duplicate_id)
        assert released is not None and released.properties["injury"] == "Knee"


def test_a_protected_property_override_on_the_duplicate_stays_off_the_keepers_profile(
    db_session: Session, project: Project, member: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    _no_llm_summary(monkeypatch)
    keeper = _person(db_session, project, "Ida Keeper")
    duplicate = _person(db_session, project, "Ida Duplicate")
    duplicate.properties = {"injury": "Knee"}
    db_session.add(duplicate)
    db_session.flush()
    _profile(
        db_session,
        project,
        duplicate,
        user_overrides={"properties": {"injury": "Ankle", "nickname": "Idy"}},
    )
    _protect_with_rule(db_session, project, duplicate, "injury", "merge_override_field")
    keeper_id = keeper.id

    _merge(db_session, project, keeper, duplicate)

    with owner_role(db_session):
        folded = _profile_of(db_session, keeper_id).user_overrides["properties"]
    # The open edit folds. The protected one stays on the duplicate, whose
    # profile only its cleared readers can open.
    assert folded == {"nickname": "Idy"}
    db_session.expire_all()
    with _as(project, member):
        seen = db_session.scalars(
            select(EntityProfile).where(col(EntityProfile.entity_id) == keeper_id)
        ).one_or_none()
        assert seen is None or "injury" not in seen.user_overrides.get("properties", {})
