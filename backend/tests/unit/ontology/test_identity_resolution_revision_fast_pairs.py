from datetime import datetime, timezone
from uuid import UUID, uuid4

from sqlmodel import Session, col, select

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_resolution_decisions import (
    RESOLUTION_DECISION_ACCEPTED,
    EntityResolutionDecision,
)
from backend.models.knowledge.identity_resolution import (
    GRAPH_REVISION_INACTIVE,
    RESOLUTION_RUN_COMPLETED,
    EntityGraphRevision,
    EntityGraphRevisionMembership,
    EntityResolutionContract,
    EntityResolutionRun,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.revisions.revision_fast_pairs import (
    apply_decision_pair_memberships_if_possible,
)
from backend.modules.ontology.identity_resolution.revisions.revisions import (
    create_entity_graph_revision,
)


def test_decision_pair_fast_path_accepts_disjoint_pairs(
    db_session: Session,
    project: Project,
) -> None:
    entities = _create_entities(
        db_session,
        project,
        ["Winner A", "Retired A", "Winner B", "Retired B"],
    )
    run = _create_run(db_session, project)
    _add_decision(db_session, project, run, entities[0].id, entities[1].id, "alpha")
    _add_decision(db_session, project, run, entities[2].id, entities[3].id, "beta")
    revision = _create_revision(db_session, project, run)
    db_session.commit()

    applied = apply_decision_pair_memberships_if_possible(
        db_session,
        revision=revision,
        source_run_ids=[run.id],
        timestamp=datetime.now(timezone.utc),
    )

    assert applied is True
    memberships = db_session.exec(
        select(EntityGraphRevisionMembership).where(
            col(EntityGraphRevisionMembership.revision_id) == revision.id
        )
    ).all()
    assert {(row.canonical_entity_id, row.member_entity_id) for row in memberships} == {
        (entities[0].id, entities[1].id),
        (entities[2].id, entities[3].id),
    }


def test_decision_pair_fast_path_rejects_duplicate_retired_entities(
    db_session: Session,
    project: Project,
) -> None:
    entities = _create_entities(db_session, project, ["Winner A", "Winner B", "Retired"])
    run = _create_run(db_session, project)
    _add_decision(db_session, project, run, entities[0].id, entities[2].id, "alpha")
    _add_decision(db_session, project, run, entities[1].id, entities[2].id, "beta")
    revision = _create_revision(db_session, project, run)
    db_session.commit()

    applied = apply_decision_pair_memberships_if_possible(
        db_session,
        revision=revision,
        source_run_ids=[run.id],
        timestamp=datetime.now(timezone.utc),
    )

    assert applied is False
    assert _membership_count(db_session, revision.id) == 0


def test_decision_pair_fast_path_rejects_retired_entities_that_also_win(
    db_session: Session,
    project: Project,
) -> None:
    entities = _create_entities(db_session, project, ["Winner", "Middle", "Retired"])
    run = _create_run(db_session, project)
    _add_decision(db_session, project, run, entities[0].id, entities[1].id, "alpha")
    _add_decision(db_session, project, run, entities[1].id, entities[2].id, "beta")
    revision = _create_revision(db_session, project, run)
    db_session.commit()

    applied = apply_decision_pair_memberships_if_possible(
        db_session,
        revision=revision,
        source_run_ids=[run.id],
        timestamp=datetime.now(timezone.utc),
    )

    assert applied is False
    assert _membership_count(db_session, revision.id) == 0


def test_decision_pair_fast_path_rejects_non_empty_revision(
    db_session: Session,
    project: Project,
) -> None:
    entities = _create_entities(
        db_session,
        project,
        ["Existing Winner", "Existing Retired", "Winner", "Retired"],
    )
    run = _create_run(db_session, project)
    _add_decision(db_session, project, run, entities[2].id, entities[3].id, "new")
    revision = _create_revision(db_session, project, run)
    db_session.add(
        EntityGraphRevisionMembership(
            tenant_id=project.tenant_id,
            project_id=project.id,
            revision_id=revision.id,
            canonical_entity_id=entities[0].id,
            member_entity_id=entities[1].id,
            membership_status="merged",
            entity_snapshot={},
        )
    )
    db_session.commit()

    applied = apply_decision_pair_memberships_if_possible(
        db_session,
        revision=revision,
        source_run_ids=[run.id],
        timestamp=datetime.now(timezone.utc),
    )

    assert applied is False
    assert _membership_count(db_session, revision.id) == 1


def test_revision_compile_can_scope_to_explicit_decision_ids(
    db_session: Session,
    project: Project,
) -> None:
    entities = _create_entities(
        db_session,
        project,
        ["Winner A", "Retired A", "Winner B", "Retired B"],
    )
    run = _create_run(db_session, project)
    selected = _add_decision(
        db_session,
        project,
        run,
        entities[0].id,
        entities[1].id,
        "alpha",
    )
    _add_decision(db_session, project, run, entities[2].id, entities[3].id, "beta")
    db_session.commit()

    revision = create_entity_graph_revision(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_kind="explicit_decision_test",
        source_decision_ids=[selected.id],
    )

    memberships = db_session.exec(
        select(EntityGraphRevisionMembership).where(
            col(EntityGraphRevisionMembership.revision_id) == revision.id
        )
    ).all()
    assert {frozenset({row.canonical_entity_id, row.member_entity_id}) for row in memberships} == {
        frozenset({entities[0].id, entities[1].id}),
    }
    assert revision.metadata_json["source_decision_ids"] == [str(selected.id)]


def test_revision_compile_allows_deleted_retired_endpoint(
    db_session: Session,
    project: Project,
) -> None:
    """Accepting a merge hard-deletes the victim, so a missing retired row is
    the EXPECTED state of an accepted decision - the compile must not reject
    it (regression: every single-accept 500'd on its own post-merge compile)."""
    entities = _create_entities(db_session, project, ["Winner"])
    run = _create_run(db_session, project)
    decision = EntityResolutionDecision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name=run.entity_type_name,
        pair_key="deleted-retired",
        source_kind="test",
        evidence_label="test",
        evidence_value="deleted-retired",
        status=RESOLUTION_DECISION_ACCEPTED,
        resolution_run_id=run.id,
        winner_entity_id=entities[0].id,
        retired_entity_id=uuid4(),  # victim row hard-deleted by the merge
        source_entity_id=entities[0].id,
        candidate_entity_id=None,
        decided_at=datetime.now(timezone.utc),
    )
    db_session.add(decision)
    db_session.commit()

    revision = create_entity_graph_revision(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_kind="explicit_decision_test",
        source_decision_ids=[decision.id],
    )
    assert revision is not None


def _create_entities(
    db_session: Session,
    project: Project,
    names: list[str],
) -> list[Entity]:
    entities = [
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="clinical_trial",
            canonical_name=name,
            aliases=[],
            properties={},
            mention_count=index + 1,
            source_documents=[],
        )
        for index, name in enumerate(names)
    ]
    db_session.add_all(entities)
    db_session.flush()
    return entities


def _create_run(db_session: Session, project: Project) -> EntityResolutionRun:
    contract = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="clinical_trial",
        version=1,
        enabled=True,
        strategy="deterministic_only",
        hard_identifier_namespaces=["nct_id"],
        weak_identifier_namespaces=[],
    )
    db_session.add(contract)
    db_session.flush()
    run = EntityResolutionRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
        contract_version=contract.version,
        entity_type_name=contract.entity_type_name,
        status=RESOLUTION_RUN_COMPLETED,
        counts={},
    )
    db_session.add(run)
    db_session.flush()
    return run


def _add_decision(
    db_session: Session,
    project: Project,
    run: EntityResolutionRun,
    winner_id: UUID,
    retired_id: UUID,
    pair_label: str,
) -> EntityResolutionDecision:
    decision = EntityResolutionDecision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name=run.entity_type_name,
        pair_key=pair_label,
        source_kind="test",
        evidence_label="test",
        evidence_value=pair_label,
        status=RESOLUTION_DECISION_ACCEPTED,
        resolution_run_id=run.id,
        winner_entity_id=winner_id,
        retired_entity_id=retired_id,
        source_entity_id=winner_id,
        candidate_entity_id=retired_id,
        decided_at=datetime.now(timezone.utc),
    )
    db_session.add(decision)
    db_session.flush()
    return decision


def _create_revision(
    db_session: Session,
    project: Project,
    run: EntityResolutionRun,
) -> EntityGraphRevision:
    revision = EntityGraphRevision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        revision_number=1,
        status=GRAPH_REVISION_INACTIVE,
        source_kind="resolution_run",
        source_run_id=run.id,
    )
    db_session.add(revision)
    db_session.flush()
    return revision


def _membership_count(db_session: Session, revision_id: UUID) -> int:
    return len(
        db_session.exec(
            select(EntityGraphRevisionMembership).where(
                col(EntityGraphRevisionMembership.revision_id) == revision_id
            )
        ).all()
    )
