from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.entity_resolution_decisions import (
    RESOLUTION_DECISION_ACCEPTED,
    RESOLUTION_DECISION_REJECTED,
    EntityMergeHistory,
    EntityResolutionDecision,
)
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.knowledge.identity_resolution import (
    IDENTIFIER_CLAIM_VALID,
    RESOLUTION_RUN_COMPLETED,
    EntityGraphRevision,
    EntityGraphRevisionMembership,
    EntityIdentifierClaim,
    EntityResolutionContract,
    EntityResolutionRun,
)
from backend.models.knowledge.relationship_type_definitions import (
    CARDINALITY_MANY_TO_MANY,
    ENTITY_TYPE_WILDCARD,
    RelationshipTypeDefinition,
)
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution import (
    activate_entity_graph_revision,
    create_entity_graph_revision,
    ensure_baseline_entity_graph_revision,
    seed_identity_namespaces,
)
from backend.modules.ontology.identity_resolution.common import _entity_snapshot
from backend.modules.ontology.identity_resolution.runs.run_dispatch import (
    execute_queued_resolution_run,
)
from backend.modules.ontology.identity_resolution.types import IdentityResolutionError
from backend.modules.ontology.read_models.revision import canonical_entity_id_for_member
from backend.modules.ontology.resolution import (
    InvalidResolutionDecisionError,
)
from backend.modules.ontology.resolution.decision_repair import (
    create_queued_repair_run,
    create_queued_restore_run,
    repair_accepted_decision,
    restore_repaired_decision,
)

pytestmark = pytest.mark.usefixtures("acting_admin")


def test_repair_splits_only_the_corrected_revision_edge(
    db_session: Session,
    project: Project,
) -> None:
    left = _entity(db_session, project, "Saint Mary")
    middle = _entity(db_session, project, "St. Mary")
    right = _entity(db_session, project, "Saint Martha")
    related = _entity(db_session, project, "Diocese")
    db_session.add(
        RelationshipTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="related_to",
            display_name="Related to",
            from_entity_type=ENTITY_TYPE_WILDCARD,
            to_entity_type=ENTITY_TYPE_WILDCARD,
            cardinality=CARDINALITY_MANY_TO_MANY,
        )
    )
    db_session.add(
        EntityRelationship(
            tenant_id=project.tenant_id,
            project_id=project.id,
            from_entity_id=right.id,
            to_entity_id=related.id,
            relationship_type="related_to",
            source_asset_kind="test",
            source_asset_id=uuid.uuid4(),
            source_locator={"fixture": "repair"},
            projector_id="test",
        )
    )
    db_session.flush()
    source_run = _source_run(db_session, project)
    keep_merge = _accepted_decision(db_session, project, left, middle, source_run)
    bad_merge = _accepted_decision(db_session, project, middle, right, source_run)
    ensure_baseline_entity_graph_revision(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
    )
    merged_revision = create_entity_graph_revision(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_kind="test",
        source_decision_ids=[keep_merge.id, bad_merge.id],
    )
    activate_entity_graph_revision(
        db_session,
        revision_id=merged_revision.id,
        tenant_id=project.tenant_id,
    )
    # Candidate-backed revisions can predate persisted winner/retired endpoints.
    # Repair replay must retain those edges from their original pair endpoints.
    keep_merge.winner_entity_id = None
    keep_merge.retired_entity_id = None
    db_session.add(keep_merge)
    db_session.flush()

    repair_run = create_queued_repair_run(
        db_session,
        decision_id=bad_merge.id,
        tenant_id=project.tenant_id,
        actor_id=None,
        note="Different parishes.",
    )
    duplicate_request = create_queued_repair_run(
        db_session,
        decision_id=bad_merge.id,
        tenant_id=project.tenant_id,
        actor_id=None,
        note="Different parishes.",
    )
    assert duplicate_request.id == repair_run.id
    db_session.commit()
    execute_queued_resolution_run(db_session, run_id=repair_run.id)

    db_session.refresh(repair_run)
    db_session.refresh(bad_merge)
    db_session.refresh(right)
    assert repair_run.status == RESOLUTION_RUN_COMPLETED
    assert repair_run.counts == {"decisions_repaired": 1, "retained_decisions": 1}
    repair_revision_id = repair_run.metadata_json["repair"]["revision_id"]
    assert bad_merge.status == RESOLUTION_DECISION_REJECTED
    assert bad_merge.protected is True
    assert bad_merge.resolved_outcome == "distinct"
    assert bad_merge.resolution_disposition == "corrected"
    assert right.archived_at is None
    left_canonical = canonical_entity_id_for_member(
        db_session,
        active_revision_id=repair_revision_id,
        entity_id=left.id,
    )
    middle_canonical = canonical_entity_id_for_member(
        db_session,
        active_revision_id=repair_revision_id,
        entity_id=middle.id,
    )
    right_canonical = canonical_entity_id_for_member(
        db_session,
        active_revision_id=repair_revision_id,
        entity_id=right.id,
    )
    assert left_canonical == middle_canonical
    assert right_canonical == right.id

    restore_run = create_queued_restore_run(
        db_session,
        decision_id=bad_merge.id,
        tenant_id=project.tenant_id,
        actor_id=None,
        note="Repair was mistaken.",
    )
    db_session.commit()
    execute_queued_resolution_run(db_session, run_id=restore_run.id)
    db_session.refresh(restore_run)
    db_session.refresh(bad_merge)
    assert restore_run.status == RESOLUTION_RUN_COMPLETED
    assert restore_run.counts["decisions_restored"] == 1
    assert bad_merge.status == RESOLUTION_DECISION_ACCEPTED
    assert bad_merge.resolved_outcome == "same_entity"
    assert bad_merge.resolution_disposition == "confirmed"
    restored_revision_id = restore_run.metadata_json["restore"]["revision_id"]
    assert canonical_entity_id_for_member(
        db_session,
        active_revision_id=restored_revision_id,
        entity_id=middle.id,
    ) == canonical_entity_id_for_member(
        db_session,
        active_revision_id=restored_revision_id,
        entity_id=right.id,
    )


def test_branch_repair_keeps_the_main_merges_the_branch_inherits(
    db_session: Session,
    project: Project,
) -> None:
    """A branch's graph is Main's merges plus its own. Splitting one
    wrong branch merge failed activation with orphaned edges: the
    replay read only the branch's own decisions and dropped every Main merge."""

    main_keeper = _entity(db_session, project, "Saint Mary")
    main_duplicate = _entity(db_session, project, "St. Mary")
    diocese = _entity(db_session, project, "Diocese")
    db_session.add(
        RelationshipTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="related_to",
            display_name="Related to",
            from_entity_type=ENTITY_TYPE_WILDCARD,
            to_entity_type=ENTITY_TYPE_WILDCARD,
            cardinality=CARDINALITY_MANY_TO_MANY,
        )
    )
    db_session.add(
        EntityRelationship(
            tenant_id=project.tenant_id,
            project_id=project.id,
            from_entity_id=diocese.id,
            to_entity_id=main_duplicate.id,
            relationship_type="related_to",
            source_asset_kind="test",
            source_asset_id=uuid.uuid4(),
            source_locator={"fixture": "branch-repair"},
            projector_id="test",
        )
    )
    db_session.flush()
    main_merge = _accepted_decision(
        db_session, project, main_keeper, main_duplicate, _source_run(db_session, project)
    )
    ensure_baseline_entity_graph_revision(
        db_session, tenant_id=project.tenant_id, project_id=project.id
    )
    main_revision = create_entity_graph_revision(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_kind="test",
        source_decision_ids=[main_merge.id],
    )
    activate_entity_graph_revision(
        db_session, revision_id=main_revision.id, tenant_id=project.tenant_id
    )
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=f"school-identity-{uuid.uuid4()}",
        created_by=project.owner_id,
    )
    db_session.add(branch)
    db_session.flush()

    with selected_branch_scope(branch.id):
        merridee = _entity(db_session, project, "Merridee Community College")
        merrideo = _entity(db_session, project, "Merrideo Community College")
        bad_merge = _accepted_decision(
            db_session, project, merridee, merrideo, _source_run(db_session, project)
        )
        branch_revision = create_entity_graph_revision(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            source_kind="test",
            source_decision_ids=[bad_merge.id],
        )
        activate_entity_graph_revision(
            db_session, revision_id=branch_revision.id, tenant_id=project.tenant_id
        )
        db_session.commit()

        repaired = repair_accepted_decision(
            db_session,
            decision_id=bad_merge.id,
            project_id=project.id,
            tenant_id=project.tenant_id,
            actor_id=None,
            note="Different schools.",
        )
        db_session.commit()
        repaired_id = repaired.revision.id
        assert repaired.revision.project_branch_id == branch.id
        assert repaired.retained_decision_count == 1
        assert _canonical(db_session, repaired_id, main_duplicate) == _canonical(
            db_session, repaired_id, main_keeper
        )
        assert _canonical(db_session, repaired_id, merrideo) == merrideo.id
        assert _canonical(db_session, repaired_id, merridee) == merridee.id
        integrity = repaired.revision.metadata_json["relationship_integrity"]
        assert integrity["passed"] is True

        restored = restore_repaired_decision(
            db_session,
            decision_id=bad_merge.id,
            project_id=project.id,
            tenant_id=project.tenant_id,
            actor_id=None,
            note="Repair was mistaken.",
        )
        db_session.commit()
        restored_id = restored.revision.id
        assert _canonical(db_session, restored_id, main_duplicate) == _canonical(
            db_session, restored_id, main_keeper
        )
        assert _canonical(db_session, restored_id, merrideo) == _canonical(
            db_session, restored_id, merridee
        )
        assert restored.revision.metadata_json["relationship_integrity"]["passed"] is True


def _restorable_world(
    db_session: Session, project: Project
) -> tuple[list[Entity], Entity, Entity, Entity, EntityResolutionDecision, EntityResolutionRun]:
    """A graph holding a three-record merge, a new school name merged with its
    alias, and the old-name rename repaired apart, ready to restore."""

    held = [
        _entity(db_session, project, "Northwestern Okla. Rangers"),
        _entity(db_session, project, "Northwestern Oklahoma State"),
        _entity(db_session, project, "NWOSU"),
    ]
    old_name = _entity(db_session, project, "Dixie State")
    new_name = _entity(db_session, project, "Utah Tech")
    alias = _entity(db_session, project, "Utah Tech Trailblazers")
    source_run = _source_run(db_session, project)
    first = _accepted_decision(db_session, project, held[1], held[0], source_run)
    second = _accepted_decision(db_session, project, held[1], held[2], source_run)
    alias_merge = _accepted_decision(db_session, project, new_name, alias, source_run)
    rename = _accepted_decision(db_session, project, new_name, old_name, source_run)
    ensure_baseline_entity_graph_revision(
        db_session, tenant_id=project.tenant_id, project_id=project.id
    )
    revision = create_entity_graph_revision(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_kind="test",
        source_decision_ids=[first.id, second.id, alias_merge.id, rename.id],
    )
    activate_entity_graph_revision(db_session, revision_id=revision.id, tenant_id=project.tenant_id)
    repair_accepted_decision(
        db_session,
        decision_id=rename.id,
        project_id=project.id,
        tenant_id=project.tenant_id,
        actor_id=None,
        note="Looked like different schools.",
    )
    db_session.commit()
    return held, old_name, new_name, alias, rename, source_run


def _cannot_link(
    session: Session,
    project: Project,
    left: Entity,
    right: Entity,
    source_run: EntityResolutionRun,
) -> EntityResolutionDecision:
    decision = _accepted_decision(session, project, left, right, source_run)
    decision.status = RESOLUTION_DECISION_REJECTED
    decision.resolved_outcome = "distinct"
    decision.resolution_disposition = "corrected"
    decision.winner_entity_id = None
    decision.retired_entity_id = None
    session.add(decision)
    session.flush()
    return decision


def test_restore_keeps_a_held_merge_a_later_cannot_link_forbids(
    db_session: Session,
    project: Project,
) -> None:
    # The graph holds a merge that a cannot-link recorded afterwards forbids.
    # Restoring an unrelated pair must not re-run that merge through today's
    # cannot-links and drop it: the restore only adds.
    held, old_name, new_name, _, rename, source_run = _restorable_world(db_session, project)
    active = _active_revision_id(db_session, project)
    assert len({_canonical(db_session, active, entity) for entity in held}) == 1
    _cannot_link(db_session, project, held[0], held[2], source_run)
    db_session.commit()

    restored = restore_repaired_decision(
        db_session,
        decision_id=rename.id,
        project_id=project.id,
        tenant_id=project.tenant_id,
        actor_id=None,
        note="Same program, renamed.",
    )
    db_session.commit()

    revision = restored.revision
    assert len({_canonical(db_session, revision.id, entity) for entity in held}) == 1
    assert _canonical(db_session, revision.id, old_name) == _canonical(
        db_session, revision.id, new_name
    )
    assert revision.parent_revision_id == active
    assert restored.retained_decision_count == 1
    assert revision.metadata_json["relationship_integrity"]["passed"] is True


def test_restore_refuses_a_pair_a_protected_decision_rules_distinct(
    db_session: Session,
    project: Project,
) -> None:
    _, old_name, _, alias, rename, source_run = _restorable_world(db_session, project)
    active = _active_revision_id(db_session, project)
    # Restoring the rename would join Dixie State with Utah Tech's alias, which
    # a protected decision rules distinct from it.
    _cannot_link(db_session, project, old_name, alias, source_run)
    db_session.commit()

    with pytest.raises(InvalidResolutionDecisionError, match="ruled distinct"):
        restore_repaired_decision(
            db_session,
            decision_id=rename.id,
            project_id=project.id,
            tenant_id=project.tenant_id,
            actor_id=None,
            note="Same program, renamed.",
        )
    db_session.rollback()
    assert _active_revision_id(db_session, project) == active


def _active_revision_id(session: Session, project: Project) -> uuid.UUID:
    revision = session.exec(
        select(EntityGraphRevision)
        .where(EntityGraphRevision.project_id == project.id)
        .where(EntityGraphRevision.status == "active")
    ).one()
    return revision.id


def _canonical(session: Session, revision_id: uuid.UUID, entity: Entity) -> uuid.UUID:
    return canonical_entity_id_for_member(
        session, active_revision_id=revision_id, entity_id=entity.id
    )


def test_repair_never_applies_an_accepted_decision_the_graph_does_not_hold(
    db_session: Session,
    project: Project,
) -> None:
    """A project can hold accepted decisions no active revision applied.
    Repairing one merge replayed them all and orphaned their edges."""

    keeper = _entity(db_session, project, "Merridee Community College")
    wrong = _entity(db_session, project, "Merrideo")
    unapplied_left = _entity(db_session, project, "Player 2019")
    unapplied_right = _entity(db_session, project, "Player 2020")
    source_run = _source_run(db_session, project)
    bad_merge = _accepted_decision(db_session, project, keeper, wrong, source_run)
    unapplied = _accepted_decision(db_session, project, unapplied_left, unapplied_right, source_run)
    ensure_baseline_entity_graph_revision(
        db_session, tenant_id=project.tenant_id, project_id=project.id
    )
    revision = create_entity_graph_revision(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_kind="test",
        source_decision_ids=[bad_merge.id],
    )
    activate_entity_graph_revision(db_session, revision_id=revision.id, tenant_id=project.tenant_id)
    db_session.commit()

    repaired = repair_accepted_decision(
        db_session,
        decision_id=bad_merge.id,
        project_id=project.id,
        tenant_id=project.tenant_id,
        actor_id=None,
        note="Different schools.",
    )
    db_session.commit()
    repaired_id = repaired.revision.id
    db_session.refresh(unapplied)
    assert repaired.retained_decision_count == 0
    assert unapplied.status == RESOLUTION_DECISION_ACCEPTED
    assert _canonical(db_session, repaired_id, unapplied_right) == unapplied_right.id
    assert _canonical(db_session, repaired_id, unapplied_left) == unapplied_left.id
    assert _canonical(db_session, repaired_id, wrong) == wrong.id


def test_repair_refuses_a_physical_merge(
    db_session: Session,
    project: Project,
) -> None:
    left = _entity(db_session, project, "Keeper")
    right = _entity(db_session, project, "Retired")
    decision = _accepted_decision(
        db_session,
        project,
        left,
        right,
        _source_run(db_session, project),
    )
    now = datetime.now(timezone.utc)
    db_session.add(
        EntityMergeHistory(
            tenant_id=project.tenant_id,
            project_id=project.id,
            decision_id=decision.id,
            entity_type_name="organization",
            keeper_entity_id=left.id,
            retired_entity_id=right.id,
            merged_at=now,
        )
    )
    db_session.flush()

    with pytest.raises(InvalidResolutionDecisionError, match="physical merge"):
        repair_accepted_decision(
            db_session,
            decision_id=decision.id,
            project_id=project.id,
            tenant_id=project.tenant_id,
            actor_id=None,
        )


def test_repair_does_not_reconnect_corrected_pair_through_an_alternate_edge(
    db_session: Session,
    project: Project,
) -> None:
    left = _entity(db_session, project, "Left")
    middle = _entity(db_session, project, "Middle")
    right = _entity(db_session, project, "Right")
    source_run = _source_run(db_session, project)
    left_middle = _accepted_decision(db_session, project, left, middle, source_run)
    middle_right = _accepted_decision(db_session, project, middle, right, source_run)
    left_right = _accepted_decision(db_session, project, left, right, source_run)
    left_middle.predicted_confidence = 0.99
    middle_right.predicted_confidence = 0.98
    left_right.predicted_confidence = 0.97
    db_session.add_all([left_middle, middle_right, left_right])
    ensure_baseline_entity_graph_revision(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
    )
    merged_revision = create_entity_graph_revision(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_kind="test",
        source_decision_ids=[left_middle.id, middle_right.id, left_right.id],
    )
    activate_entity_graph_revision(
        db_session,
        revision_id=merged_revision.id,
        tenant_id=project.tenant_id,
    )

    repair_run = create_queued_repair_run(
        db_session,
        decision_id=middle_right.id,
        tenant_id=project.tenant_id,
        actor_id=None,
        note="Middle and right are distinct.",
    )
    db_session.commit()
    execute_queued_resolution_run(db_session, run_id=repair_run.id)

    db_session.refresh(repair_run)
    revision_id = repair_run.metadata_json["repair"]["revision_id"]
    assert canonical_entity_id_for_member(
        db_session, active_revision_id=revision_id, entity_id=left.id
    ) == canonical_entity_id_for_member(
        db_session, active_revision_id=revision_id, entity_id=middle.id
    )
    assert (
        canonical_entity_id_for_member(
            db_session, active_revision_id=revision_id, entity_id=right.id
        )
        == right.id
    )
    repair_revision = db_session.get(EntityGraphRevision, uuid.UUID(revision_id))
    assert repair_revision is not None
    assert repair_revision.metadata_json["protected_cannot_link_blocked_decision_ids"] == [
        str(left_right.id)
    ]


def test_repair_leaves_an_accepted_decision_the_partial_graph_missed(
    db_session: Session,
    project: Project,
) -> None:
    """Repair changes only the pair it corrects. An accepted decision the
    active graph never applied stays unapplied; a resolution run applies it."""

    left = _entity(db_session, project, "Left")
    middle = _entity(db_session, project, "Middle")
    right = _entity(db_session, project, "Right")
    wrong_left = _entity(db_session, project, "Wrong left")
    wrong_right = _entity(db_session, project, "Wrong right")
    source_run = _source_run(db_session, project)
    left_middle = _accepted_decision(db_session, project, left, middle, source_run)
    _accepted_decision(db_session, project, middle, right, source_run)
    bad = _accepted_decision(db_session, project, wrong_left, wrong_right, source_run)
    ensure_baseline_entity_graph_revision(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
    )
    partial_revision = create_entity_graph_revision(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_kind="test",
        source_decision_ids=[left_middle.id, bad.id],
    )
    activate_entity_graph_revision(
        db_session,
        revision_id=partial_revision.id,
        tenant_id=project.tenant_id,
    )

    repaired = repair_accepted_decision(
        db_session,
        decision_id=bad.id,
        project_id=project.id,
        tenant_id=project.tenant_id,
        actor_id=None,
        note="Wrong pair.",
    )

    assert repaired.retained_decision_count == 1
    repaired_id = repaired.revision.id
    assert _canonical(db_session, repaired_id, left) == _canonical(db_session, repaired_id, middle)
    assert _canonical(db_session, repaired_id, right) == right.id
    assert _canonical(db_session, repaired_id, wrong_right) == wrong_right.id


def test_repair_ranks_archived_component_members_by_type_depth(
    db_session: Session,
    project: Project,
) -> None:
    db_session.add_all(
        [
            EntityTypeDefinition(
                tenant_id=project.tenant_id,
                project_id=project.id,
                name="facility",
                display_name="Facility",
            ),
            EntityTypeDefinition(
                tenant_id=project.tenant_id,
                project_id=project.id,
                name="food_facility",
                display_name="Food Facility",
                parent_type="facility",
            ),
        ]
    )
    generic = _typed_entity(db_session, project, uuid.UUID(int=1), "facility", "Plant")
    specific_id = uuid.UUID(int=(1 << 128) - 1)
    specific = _typed_entity(
        db_session, project, specific_id, "food_facility", "Plant food facility"
    )
    current_canonical = _typed_entity(
        db_session,
        project,
        uuid.UUID(int=2),
        "food_facility",
        "Plant canonical",
        mention_count=10,
    )
    source_run = _source_run(db_session, project)
    retained = _accepted_decision(db_session, project, generic, specific, source_run)
    corrected = _accepted_decision(db_session, project, specific, current_canonical, source_run)
    # No recorded keeper: the ranking, not an earlier choice, elects each survivor.
    for decision in (retained, corrected):
        decision.winner_entity_id = None
        decision.retired_entity_id = None
        db_session.add(decision)
    db_session.flush()
    ensure_baseline_entity_graph_revision(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
    )
    merged_revision = create_entity_graph_revision(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_kind="test",
        source_decision_ids=[retained.id, corrected.id],
    )
    activate_entity_graph_revision(
        db_session, revision_id=merged_revision.id, tenant_id=project.tenant_id
    )
    db_session.refresh(generic)
    db_session.refresh(specific)
    assert generic.archived_at is not None
    assert specific.archived_at is not None

    repaired = repair_accepted_decision(
        db_session,
        decision_id=corrected.id,
        project_id=project.id,
        tenant_id=project.tenant_id,
        actor_id=None,
        note="Split the incorrectly merged canonical.",
    )

    assert (
        canonical_entity_id_for_member(
            db_session,
            active_revision_id=repaired.revision.id,
            entity_id=generic.id,
        )
        == specific.id
    )


def _accepted_decision(
    session: Session,
    project: Project,
    left: Entity,
    right: Entity,
    source_run: EntityResolutionRun,
) -> EntityResolutionDecision:
    decision = EntityResolutionDecision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="organization",
        pair_key=":".join(sorted((str(left.id), str(right.id)))),
        source_entity_id=left.id,
        candidate_entity_id=right.id,
        source_entity_snapshot={"id": str(left.id), "canonical_name": left.canonical_name},
        candidate_entity_snapshot={"id": str(right.id), "canonical_name": right.canonical_name},
        source_kind="learned_cross_encoder",
        evidence_label="same_entity",
        evidence_value="0.99",
        status=RESOLUTION_DECISION_ACCEPTED,
        resolution_run_id=source_run.id,
        protected=True,
        winner_entity_id=left.id,
        retired_entity_id=right.id,
        predicted_outcome="same_entity",
        predicted_confidence=0.99,
        resolved_outcome="same_entity",
        resolution_disposition="auto_applied",
        decided_at=datetime.now(timezone.utc),
    )
    session.add(decision)
    session.flush()
    return decision


def _source_run(session: Session, project: Project) -> EntityResolutionRun:
    contract = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="organization",
        version=1,
        enabled=True,
        strategy="deterministic_only",
        hard_identifier_namespaces=["source_id"],
    )
    session.add(contract)
    session.flush()
    run = EntityResolutionRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
        contract_version=contract.version,
        entity_type_name=contract.entity_type_name,
        status=RESOLUTION_RUN_COMPLETED,
        engine="learned_cross_encoder",
    )
    session.add(run)
    session.flush()
    return run


def _entity(session: Session, project: Project, name: str) -> Entity:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="organization",
        canonical_name=name,
        aliases=[name],
        properties={},
        mention_count=1,
    )
    session.add(entity)
    session.flush()
    return entity


def _typed_entity(
    session: Session,
    project: Project,
    entity_id: uuid.UUID,
    entity_type: str,
    name: str,
    *,
    mention_count: int = 1,
) -> Entity:
    entity = Entity(
        id=entity_id,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type=entity_type,
        canonical_name=name,
        aliases=[name],
        properties={},
        mention_count=mention_count,
    )
    session.add(entity)
    session.flush()
    return entity


def test_repair_keeps_a_held_hard_identifier_merge_whose_claim_moved_on(
    db_session: Session,
    project: Project,
) -> None:
    """A hard-identifier team merge whose winner was later absorbed.

    The claim lives on the new survivor, not the old winner. Splitting an
    unrelated pair must keep such merges, not refuse them as stale evidence.
    """

    keeper = _entity(db_session, project, "Merridee Community College")
    wrong = _entity(db_session, project, "Merrideo")
    team = _entity(db_session, project, "Merrideo Knights 2019")
    team_twin = _entity(db_session, project, "Merrideo Knights 2019 copy")
    survivor = _entity(db_session, project, "Merrideo Knights")
    source_run = _source_run(db_session, project)
    claim = _team_claim(db_session, project, team, "105858")
    _team_claim(db_session, project, team_twin, "105858")
    bad_merge = _accepted_decision(db_session, project, keeper, wrong, source_run)
    held_merge = _hard_identifier_decision(
        db_session, project, team, team_twin, source_run, "105858"
    )
    ensure_baseline_entity_graph_revision(
        db_session, tenant_id=project.tenant_id, project_id=project.id
    )
    revision = create_entity_graph_revision(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_kind="test",
        source_decision_ids=[bad_merge.id, held_merge.id],
    )
    activate_entity_graph_revision(db_session, revision_id=revision.id, tenant_id=project.tenant_id)
    claim.entity_id = survivor.id
    db_session.add(claim)
    db_session.commit()

    repaired = repair_accepted_decision(
        db_session,
        decision_id=bad_merge.id,
        project_id=project.id,
        tenant_id=project.tenant_id,
        actor_id=None,
        note="Different schools.",
    )
    db_session.commit()

    assert repaired.revision.status == "active"
    assert _canonical(db_session, repaired.revision.id, wrong) == wrong.id
    assert _canonical(db_session, repaired.revision.id, team_twin) == team.id


def test_restore_refuses_a_hard_identifier_merge_whose_claim_was_revoked(
    db_session: Session,
    project: Project,
) -> None:
    team = _entity(db_session, project, "Rowan Profs")
    team_twin = _entity(db_session, project, "Rowan Profs copy")
    source_run = _source_run(db_session, project)
    claim = _team_claim(db_session, project, team, "104961")
    _team_claim(db_session, project, team_twin, "104961")
    merge = _hard_identifier_decision(db_session, project, team, team_twin, source_run, "104961")
    ensure_baseline_entity_graph_revision(
        db_session, tenant_id=project.tenant_id, project_id=project.id
    )
    revision = create_entity_graph_revision(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_kind="test",
        source_decision_ids=[merge.id],
    )
    activate_entity_graph_revision(db_session, revision_id=revision.id, tenant_id=project.tenant_id)
    db_session.commit()
    repair_accepted_decision(
        db_session,
        decision_id=merge.id,
        project_id=project.id,
        tenant_id=project.tenant_id,
        actor_id=None,
        note="Different teams.",
    )
    claim.revoked_at = datetime.now(timezone.utc)
    db_session.add(claim)
    db_session.commit()

    with pytest.raises(IdentityResolutionError, match="stale hard-identifier"):
        restore_repaired_decision(
            db_session,
            decision_id=merge.id,
            project_id=project.id,
            tenant_id=project.tenant_id,
            actor_id=None,
        )


def _team_claim(
    session: Session, project: Project, entity: Entity, value: str
) -> EntityIdentifierClaim:
    namespace = {
        row.name: row for row in seed_identity_namespaces(session, tenant_id=project.tenant_id)
    }["nct_id"]
    claim = EntityIdentifierClaim(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_id=entity.id,
        entity_type_name=entity.entity_type,
        namespace_id=namespace.id,
        namespace_name=namespace.name,
        raw_value=value,
        normalized_value=value,
        validation_status=IDENTIFIER_CLAIM_VALID,
    )
    session.add(claim)
    session.flush()
    return claim


def _hard_identifier_decision(
    session: Session,
    project: Project,
    winner: Entity,
    retired: Entity,
    source_run: EntityResolutionRun,
    value: str,
) -> EntityResolutionDecision:
    decision = _accepted_decision(session, project, winner, retired, source_run)
    decision.source_kind = "hard_identifier"
    decision.evidence_label = "nct_id"
    decision.evidence_value = value
    session.add(decision)
    session.flush()
    return decision


def test_repair_writes_each_merged_member_its_entity_snapshot(
    db_session: Session,
    project: Project,
) -> None:
    """The component path writes snapshots from the entity rows in SQL instead
    of holding every entity body in memory; the stored snapshot is unchanged."""

    keeper = _entity(db_session, project, "Merridee Community College")
    wrong = _entity(db_session, project, "Merrideo")
    team = _entity(db_session, project, "Merrideo Knights")
    twin = _entity(db_session, project, "Merrideo Knights (2019)")
    twin.aliases = ["Knights", "Merrideo Knights"]
    twin.properties = {"conference": "SUNYAC", "division": "III"}
    twin.source_documents = ["doc-2019", "doc-2020"]
    twin.mention_count = 7
    db_session.add(twin)
    source_run = _source_run(db_session, project)
    bad_merge = _accepted_decision(db_session, project, keeper, wrong, source_run)
    held_merge = _accepted_decision(db_session, project, team, twin, source_run)
    ensure_baseline_entity_graph_revision(
        db_session, tenant_id=project.tenant_id, project_id=project.id
    )
    revision = create_entity_graph_revision(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_kind="test",
        source_decision_ids=[bad_merge.id, held_merge.id],
    )
    activate_entity_graph_revision(db_session, revision_id=revision.id, tenant_id=project.tenant_id)
    db_session.commit()

    repaired = repair_accepted_decision(
        db_session,
        decision_id=bad_merge.id,
        project_id=project.id,
        tenant_id=project.tenant_id,
        actor_id=None,
        note="Different schools.",
    )
    db_session.commit()

    membership = db_session.exec(
        select(EntityGraphRevisionMembership).where(
            col(EntityGraphRevisionMembership.revision_id) == repaired.revision.id,
            col(EntityGraphRevisionMembership.member_entity_id) == twin.id,
        )
    ).one()
    assert membership.canonical_entity_id == team.id
    assert membership.entity_snapshot == {
        "id": str(twin.id),
        "entity_type": "organization",
        "canonical_name": "Merrideo Knights (2019)",
        "aliases": ["Knights", "Merrideo Knights"],
        "properties": {"conference": "SUNYAC", "division": "III"},
        "mention_count": 7,
        "source_documents": ["doc-2019", "doc-2020"],
    }
    # The SQL-built snapshot keeps the shape every Python path writes.
    assert membership.entity_snapshot == _entity_snapshot(twin)
