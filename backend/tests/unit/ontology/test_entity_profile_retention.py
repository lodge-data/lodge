"""Tests for contract-aware entity profile retention."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, select

from backend.core.middleware.principal_context import principal_scope
from backend.core.ontology.branch_scope import project_branch_scope
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_profiles import EntityProfile
from backend.models.knowledge.identity_resolution import (
    RESOLUTION_STRATEGY_DETERMINISTIC_ONLY,
    RESOLUTION_STRATEGY_DISABLED,
    EntityResolutionContract,
)
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.modules.ontology.entity_profiles.retention import (
    prune_profiles_for_disabled_resolution_contracts,
)
from backend.modules.ontology.entity_profiles.shared import PROFILE_STALE
from backend.modules.ontology.operations.object_state import ensure_branch_entity
from backend.tests.support.guest_access import owner_role


def test_prunes_profiles_for_disabled_resolution_contracts(
    db_session: Session,
    project: Project,
) -> None:
    disabled_entity = _entity(db_session, project, entity_type="evidence_record")
    retained_entity = _entity(db_session, project, entity_type="organization")
    _contract(db_session, project, "evidence_record", strategy=RESOLUTION_STRATEGY_DISABLED)
    _contract(db_session, project, "organization", strategy=RESOLUTION_STRATEGY_DETERMINISTIC_ONLY)
    disabled_profile = _profile(db_session, project, disabled_entity)
    retained_profile = _profile(db_session, project, retained_entity)
    disabled_profile_id = disabled_profile.id
    retained_profile_id = retained_profile.id
    db_session.commit()

    result = prune_profiles_for_disabled_resolution_contracts(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
    )
    db_session.commit()

    assert result.candidate_profiles == 1
    assert result.profiles_pruned == 1
    assert result.profiles_preserved_by_user_override == 0
    assert db_session.get(EntityProfile, disabled_profile_id) is None
    assert db_session.get(EntityProfile, retained_profile_id) is not None


def test_preserves_user_overridden_profiles_by_default(
    db_session: Session,
    project: Project,
) -> None:
    entity = _entity(db_session, project, entity_type="evidence_record")
    _contract(db_session, project, "evidence_record", strategy=RESOLUTION_STRATEGY_DISABLED)
    profile = _profile(
        db_session,
        project,
        entity,
        user_overrides={"summary": "curated"},
        user_override_fields=["summary"],
        last_user_edit_at=datetime.now(UTC),
    )
    db_session.commit()

    result = prune_profiles_for_disabled_resolution_contracts(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
    )
    db_session.commit()

    assert result.candidate_profiles == 1
    assert result.profiles_pruned == 0
    assert result.profiles_preserved_by_user_override == 1
    assert db_session.get(EntityProfile, profile.id) is not None


def test_dry_run_counts_without_deleting_profiles(
    db_session: Session,
    project: Project,
) -> None:
    entity = _entity(db_session, project, entity_type="evidence_record")
    _contract(db_session, project, "evidence_record", strategy=RESOLUTION_STRATEGY_DISABLED)
    profile = _profile(db_session, project, entity)
    db_session.commit()

    result = prune_profiles_for_disabled_resolution_contracts(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        dry_run=True,
    )
    db_session.commit()

    assert result.candidate_profiles == 1
    assert result.profiles_pruned == 0
    assert result.dry_run is True
    assert db_session.get(EntityProfile, profile.id) is not None


def test_uses_latest_enabled_contract_version(
    db_session: Session,
    project: Project,
) -> None:
    entity = _entity(db_session, project, entity_type="evidence_record")
    _contract(
        db_session,
        project,
        "evidence_record",
        strategy=RESOLUTION_STRATEGY_DISABLED,
        version=1,
    )
    _contract(
        db_session,
        project,
        "evidence_record",
        strategy=RESOLUTION_STRATEGY_DETERMINISTIC_ONLY,
        version=2,
    )
    profile = _profile(db_session, project, entity)
    db_session.commit()

    result = prune_profiles_for_disabled_resolution_contracts(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
    )
    db_session.commit()

    assert result.candidate_profiles == 0
    assert result.profiles_pruned == 0
    assert db_session.get(EntityProfile, profile.id) is not None


def test_can_delete_user_overridden_profiles_when_requested(
    db_session: Session,
    project: Project,
) -> None:
    entity = _entity(db_session, project, entity_type="evidence_record")
    _contract(db_session, project, "evidence_record", strategy=RESOLUTION_STRATEGY_DISABLED)
    profile = _profile(
        db_session,
        project,
        entity,
        user_overrides={"summary": "curated"},
        user_override_fields=["summary"],
    )
    profile_id = profile.id
    db_session.commit()

    result = prune_profiles_for_disabled_resolution_contracts(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        preserve_user_overrides=False,
    )
    db_session.commit()

    assert result.candidate_profiles == 1
    assert result.profiles_pruned == 1
    assert result.profiles_preserved_by_user_override == 0
    assert db_session.get(EntityProfile, profile_id) is None


def _fold(
    db_session: Session, project: Project, survivor_id: uuid.UUID, member_ids: list[uuid.UUID]
) -> int:
    # The resolution worker folds edits as the system.
    with principal_scope(None), owner_role(db_session):
        return db_session.execute(
            text(
                "SELECT lodge_fold_entity_profile_edits("
                ":project, :survivor, CAST(:members AS uuid[]))"
            ),
            {"project": project.id, "survivor": survivor_id, "members": member_ids},
        ).scalar_one()


def test_profile_fold_ignores_members_from_another_project(
    db_session: Session,
    project: Project,
) -> None:
    other_project = Project(
        tenant_id=project.tenant_id,
        name="Other Project",
        owner_id=project.owner_id,
    )
    db_session.add(other_project)
    db_session.flush()
    keeper = _entity(db_session, project, entity_type="account")
    keeper_profile = _profile(db_session, project, keeper)
    retired = _entity(db_session, other_project, entity_type="account")
    retired_profile = _profile(
        db_session, other_project, retired, user_overrides={"properties": {"other": True}}
    )
    db_session.commit()

    assert _fold(db_session, project, keeper.id, [retired.id]) == 0

    db_session.expire_all()
    assert db_session.get(EntityProfile, keeper_profile.id).user_overrides == {}
    assert db_session.get(EntityProfile, retired_profile.id).user_overrides == {
        "properties": {"other": True}
    }


def test_a_profile_cannot_belong_to_another_tenant_than_its_project(
    db_session: Session,
    project: Project,
) -> None:
    retired = _entity(db_session, project, entity_type="account")
    retired_profile = _profile(db_session, project, retired)
    retired_profile.tenant_id = uuid.uuid4()

    with pytest.raises(IntegrityError, match="another tenant"):
        db_session.flush()


def test_branch_profile_fold_preserves_main_and_ignores_sibling_profiles(
    db_session: Session,
    project: Project,
) -> None:
    keeper = _entity(db_session, project, entity_type="account")
    retired = _entity(db_session, project, entity_type="account")
    keeper_profile = _profile(
        db_session,
        project,
        keeper,
        user_overrides={"summary": "keeper", "properties": {"keeper": True}},
        user_override_fields=["summary", "properties.keeper"],
    )
    retired_profile = _profile(
        db_session,
        project,
        retired,
        user_overrides={"properties": {"retired": True}},
        user_override_fields=["properties.retired"],
    )
    sibling = _branch(db_session, project, "sibling")
    with project_branch_scope(sibling.id):
        sibling_profile = _profile(
            db_session,
            project,
            retired,
            user_overrides={"properties": {"sibling": True}},
            user_override_fields=["properties.sibling"],
            project_branch_id=sibling.id,
        )
    sibling_profile_id = sibling_profile.id
    branch = _branch(db_session, project, "active")
    db_session.commit()

    with project_branch_scope(branch.id):
        working_keeper = ensure_branch_entity(db_session, keeper)
        working_keeper_id = working_keeper.id
        folded = _fold(db_session, project, working_keeper.id, [retired.id])
        db_session.commit()

    assert folded == 1
    db_session.expire_all()
    assert db_session.get(EntityProfile, keeper_profile.id).user_overrides == {
        "summary": "keeper",
        "properties": {"keeper": True},
    }
    assert db_session.get(EntityProfile, retired_profile.id).user_overrides == {
        "properties": {"retired": True},
    }
    sibling_after = db_session.scalars(
        select(EntityProfile)
        .where(EntityProfile.id == sibling_profile_id)
        .execution_options(include_all_project_branches=True)
    ).one()
    assert sibling_after.user_overrides == {
        "properties": {"sibling": True},
    }
    working_profile = db_session.scalars(
        select(EntityProfile)
        .where(EntityProfile.entity_id == working_keeper_id)
        .where(EntityProfile.project_branch_id == branch.id)
        .execution_options(include_all_project_branches=True)
    ).one()
    assert working_profile.user_overrides == {
        "summary": "keeper",
        "properties": {"keeper": True, "retired": True},
    }
    assert working_profile.freshness_status == PROFILE_STALE


def test_profile_fold_resolves_conflicting_members_in_id_order(
    db_session: Session,
    project: Project,
) -> None:
    keeper = _entity(db_session, project, entity_type="account")
    first = _entity(db_session, project, entity_type="account")
    second = _entity(db_session, project, entity_type="account")
    keeper_profile = _profile(db_session, project, keeper)
    for member in (first, second):
        _profile(
            db_session,
            project,
            member,
            user_overrides={"properties": {"source": str(member.id)}},
        )
    keeper_profile_id = keeper_profile.id
    db_session.commit()

    _fold(db_session, project, keeper.id, [second.id, first.id])
    db_session.commit()

    merged_profile = db_session.get(EntityProfile, keeper_profile_id)
    assert merged_profile is not None
    # Members fill gaps in id order, whatever order the caller lists them in,
    # so replaying the same merge always elects the same value.
    assert merged_profile.user_overrides["properties"]["source"] == str(
        min(first.id, second.id, key=str)
    )


def test_profile_fold_leaves_the_llm_summary_to_the_worker(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import backend.modules.ontology.entity_profiles.service as profile_service
    import backend.modules.ontology.entity_profiles.summary as profile_summary
    from backend.modules.ontology.entity_profiles.summary_refresh import refresh_profile_summary

    calls: list[uuid.UUID] = []

    def fake_llm_summary(session, entity, properties, sources):
        calls.append(entity.id)
        return "llm summary"

    monkeypatch.setattr(profile_summary, "profile_summary_llm_enabled", lambda: True)
    monkeypatch.setattr(profile_summary, "llm_generated_summary", fake_llm_summary)
    keeper = _entity(db_session, project, entity_type="account")
    retired = _entity(db_session, project, entity_type="account")
    _profile(db_session, project, retired, user_overrides={"properties": {"retired": True}})
    db_session.commit()

    _fold(db_session, project, keeper.id, [retired.id])
    db_session.commit()

    assert calls == []
    profile = profile_service.ensure_entity_profile(db_session, keeper)
    assert calls == []
    assert profile.user_overrides["properties"] == {"retired": True}

    assert refresh_profile_summary(db_session, keeper.id)
    assert calls == [keeper.id]
    assert profile_service.ensure_entity_profile(db_session, keeper).summary == "llm summary"


def _entity(db_session: Session, project: Project, *, entity_type: str) -> Entity:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type=entity_type,
        canonical_name=f"{entity_type} entity",
        aliases=[entity_type],
        properties={},
        source_documents=[],
    )
    db_session.add(entity)
    db_session.flush()
    return entity


def _branch(db_session: Session, project: Project, name: str) -> ProjectBranch:
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=f"{name}-{uuid.uuid4().hex[:8]}",
        clock_at=datetime.now(UTC),
    )
    db_session.add(branch)
    db_session.commit()
    db_session.refresh(branch)
    return branch


def _profile(
    db_session: Session,
    project: Project,
    entity: Entity,
    *,
    user_overrides: dict | None = None,
    user_override_fields: list[str] | None = None,
    last_user_edit_at: datetime | None = None,
    project_branch_id: uuid.UUID | None = None,
) -> EntityProfile:
    profile = EntityProfile(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_id=entity.id,
        project_branch_id=project_branch_id,
        display_name=entity.canonical_name,
        summary="cached profile",
        profile_properties={},
        claim_groups=[{"property_name": "name", "evidence_count": 1}],
        conflicts=[],
        provenance_summary={},
        source_counts={},
        generated_fields={},
        user_overrides=user_overrides or {},
        user_override_fields=user_override_fields or [],
        source_fingerprint=f"fingerprint:{entity.id}",
        last_user_edit_at=last_user_edit_at,
    )
    db_session.add(profile)
    db_session.flush()
    return profile


def _contract(
    db_session: Session,
    project: Project,
    entity_type: str,
    *,
    strategy: str,
    version: int = 1,
    enabled: bool = True,
) -> EntityResolutionContract:
    existing = db_session.scalar(
        select(EntityResolutionContract).where(
            EntityResolutionContract.project_id == project.id,
            EntityResolutionContract.entity_type_name == entity_type,
            EntityResolutionContract.version == version,
        )
    )
    assert existing is None
    contract = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name=entity_type,
        version=version,
        enabled=enabled,
        strategy=strategy,
        hard_identifier_namespaces=[],
        weak_identifier_namespaces=[],
    )
    db_session.add(contract)
    db_session.flush()
    return contract
