from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session, select

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.base import utcnow
from backend.models.knowledge.entities import (
    ARCHIVE_REASON_MERGE,
    ARCHIVE_REASON_USER,
    Entity,
    EntityRelationship,
)
from backend.models.knowledge.entity_resolution_decisions import (
    RESOLUTION_DECISION_ACCEPTED,
    RESOLUTION_DECISION_REJECTED,
    EntityResolutionDecision,
)
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.knowledge.identity_resolution import (
    GRAPH_REVISION_ACTIVE,
    GRAPH_REVISION_INACTIVE,
    EntityGraphRevision,
    EntityGraphRevisionMembership,
)
from backend.models.knowledge.relationship_type_definitions import (
    CARDINALITY_MANY_TO_MANY,
    ENTITY_TYPE_WILDCARD,
    RelationshipTypeDefinition,
)
from backend.models.project_branches import ProjectBranch, ProjectBranchChange
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.revisions.revisions import (
    activate_entity_graph_revision,
)
from backend.modules.ontology.identity_resolution.types import IdentityResolutionError
from backend.tests.unit.ontology.resolution_terminal_decision_helpers import make_contract, make_run


def test_revision_activation_holds_back_merge_that_would_self_loop(
    db_session: Session,
    project: Project,
) -> None:
    """The contradicted merge is dropped; the revision still activates.

    A merge that would collapse an accepted relationship into a self-loop is
    contradicted by its own evidence, but that is a reason to drop the pair --
    not to discard every other merge in the run, which is what failing the
    activation gate used to do.
    """

    source, target = _seed_related_entities(db_session, project)
    run = make_run(db_session, project, make_contract(db_session, project))
    decision = EntityResolutionDecision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="organization",
        pair_key=f"{min(str(source.id), str(target.id))}:{max(str(source.id), str(target.id))}",
        source_entity_id=source.id,
        candidate_entity_id=target.id,
        source_kind="test",
        evidence_label="test",
        evidence_value="test",
        status=RESOLUTION_DECISION_ACCEPTED,
        resolution_run_id=run.id,
    )
    db_session.add(decision)
    db_session.flush()
    active = _revision(db_session, project, revision_number=1, status=GRAPH_REVISION_ACTIVE)
    candidate = _revision(
        db_session,
        project,
        revision_number=2,
        status=GRAPH_REVISION_INACTIVE,
        parent_revision_id=active.id,
        source_run_id=run.id,
    )
    db_session.add(
        EntityGraphRevisionMembership(
            tenant_id=project.tenant_id,
            project_id=project.id,
            revision_id=candidate.id,
            canonical_entity_id=source.id,
            member_entity_id=target.id,
            membership_status="merged",
            source_decision_id=decision.id,
        )
    )
    project.active_entity_graph_revision_id = active.id
    db_session.add(project)
    db_session.commit()

    activated = activate_entity_graph_revision(
        db_session,
        revision_id=candidate.id,
        tenant_id=project.tenant_id,
    )
    db_session.commit()

    assert activated.metadata_json["relationship_integrity"]["passed"] is True
    holdback = activated.metadata_json["self_loop_merge_holdback"]
    assert holdback["retracted_edges"] == 1
    assert holdback["left_for_gate_edges"] == 0
    assert holdback["memberships_reverted"] == 1
    assert holdback["decisions_rejected"] == 1

    # The merge is gone, so both entities survive as distinct and the
    # relationship between them is untouched.
    assert (
        db_session.exec(
            select(EntityGraphRevisionMembership).where(
                EntityGraphRevisionMembership.revision_id == candidate.id
            )
        ).all()
        == []
    )
    db_session.refresh(target)
    assert target.archived_at is None
    relationship = db_session.exec(
        select(EntityRelationship).where(EntityRelationship.project_id == project.id)
    ).one()
    assert relationship.review_status == "accepted"

    # Terminal enough to stop the loop, but recorded as an automated rejection
    # rather than an operator's promise -- a protected rejection with any other
    # disposition would make the pair permanently unmergeable.
    db_session.refresh(decision)
    assert decision.status == RESOLUTION_DECISION_REJECTED
    assert decision.protected is True
    assert decision.resolution_disposition == "auto_applied"
    # Visible to the flywheel, and timestamped.
    assert decision.resolved_outcome == "distinct"
    assert decision.decided_at is not None


def test_revision_activation_never_overturns_an_operator_merge(
    db_session: Session,
    project: Project,
) -> None:
    """A human said these are one thing. An activation pass does not undo that.

    The merge is left standing and the gate fails as it always did, because a
    contradicted operator promise needs a person, not a silent revert.
    """

    source, target = _seed_related_entities(db_session, project)
    decision = EntityResolutionDecision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="organization",
        pair_key=f"{min(str(source.id), str(target.id))}:{max(str(source.id), str(target.id))}",
        source_entity_id=source.id,
        candidate_entity_id=target.id,
        source_kind="test",
        evidence_label="test",
        evidence_value="test",
        status=RESOLUTION_DECISION_ACCEPTED,
        decided_by=None,
        protected=True,
        resolution_disposition="operator_review",
    )
    db_session.add(decision)
    db_session.flush()
    candidate = _revision(
        db_session,
        project,
        revision_number=1,
        status=GRAPH_REVISION_INACTIVE,
    )
    db_session.add(
        EntityGraphRevisionMembership(
            tenant_id=project.tenant_id,
            project_id=project.id,
            revision_id=candidate.id,
            canonical_entity_id=source.id,
            member_entity_id=target.id,
            membership_status="merged",
            source_decision_id=decision.id,
        )
    )
    db_session.commit()

    with pytest.raises(
        IdentityResolutionError,
        match="invalid canonical relationships: canonical_self_loop_edges=1",
    ):
        activate_entity_graph_revision(
            db_session,
            revision_id=candidate.id,
            tenant_id=project.tenant_id,
        )
    db_session.rollback()

    db_session.refresh(decision)
    assert decision.status == RESOLUTION_DECISION_ACCEPTED
    assert decision.resolution_disposition == "operator_review"


def test_revision_activation_leaves_an_already_published_merge_to_the_gate(
    db_session: Session,
    project: Project,
) -> None:
    """A merge already live in the active revision is settled history.

    Retracting it would un-publish a merge the graph already serves, which is
    what ``reject_decision`` forbids when it refuses to reject an accepted
    decision. Only merges this revision would newly introduce are withdrawable,
    so the gate fails here instead.
    """

    source, target = _seed_related_entities(db_session, project)
    run = make_run(db_session, project, make_contract(db_session, project))
    decision = EntityResolutionDecision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="organization",
        pair_key=f"{min(str(source.id), str(target.id))}:{max(str(source.id), str(target.id))}",
        source_entity_id=source.id,
        candidate_entity_id=target.id,
        source_kind="test",
        evidence_label="test",
        evidence_value="test",
        status=RESOLUTION_DECISION_ACCEPTED,
        resolution_run_id=run.id,
    )
    db_session.add(decision)
    db_session.flush()
    active = _revision(db_session, project, revision_number=1, status=GRAPH_REVISION_ACTIVE)
    candidate = _revision(
        db_session,
        project,
        revision_number=2,
        status=GRAPH_REVISION_INACTIVE,
        parent_revision_id=active.id,
        source_run_id=run.id,
    )
    # The same merge in both: already published, and carried forward.
    for revision_id in (active.id, candidate.id):
        db_session.add(
            EntityGraphRevisionMembership(
                tenant_id=project.tenant_id,
                project_id=project.id,
                revision_id=revision_id,
                canonical_entity_id=source.id,
                member_entity_id=target.id,
                membership_status="merged",
                source_decision_id=decision.id,
            )
        )
    project.active_entity_graph_revision_id = active.id
    db_session.add(project)
    db_session.commit()

    with pytest.raises(
        IdentityResolutionError,
        match="invalid canonical relationships: canonical_self_loop_edges=1",
    ):
        activate_entity_graph_revision(
            db_session,
            revision_id=candidate.id,
            tenant_id=project.tenant_id,
        )
    db_session.rollback()

    db_session.refresh(decision)
    assert decision.status == RESOLUTION_DECISION_ACCEPTED


def test_revision_activation_still_rejects_self_loops_no_merge_caused(
    db_session: Session,
    project: Project,
) -> None:
    """An edge that was already X -> X is a source defect, not a bad merge.

    Nothing can be reverted to fix it, so the gate must still refuse it --
    otherwise the hold-back would have quietly widened into "ignore all
    self-loops".
    """

    source, _ = _seed_related_entities(db_session, project)
    db_session.add(
        EntityRelationship(
            tenant_id=project.tenant_id,
            project_id=project.id,
            from_entity_id=source.id,
            to_entity_id=source.id,
            relationship_type="related_to",
            source_asset_kind="test",
            source_asset_id=uuid.uuid4(),
            source_locator={"fixture": "self-loop"},
            projector_id="test",
        )
    )
    candidate = _revision(
        db_session,
        project,
        revision_number=1,
        status=GRAPH_REVISION_INACTIVE,
    )
    db_session.commit()

    with pytest.raises(
        IdentityResolutionError,
        match="invalid canonical relationships: canonical_self_loop_edges=1",
    ):
        activate_entity_graph_revision(
            db_session,
            revision_id=candidate.id,
            tenant_id=project.tenant_id,
        )
    db_session.rollback()


def test_revision_activation_suppresses_canonical_specialization_self_loops(
    db_session: Session,
    project: Project,
) -> None:
    source, target = _seed_specialization_entities(db_session, project)
    active = _revision(db_session, project, revision_number=1, status=GRAPH_REVISION_ACTIVE)
    candidate = _revision(
        db_session,
        project,
        revision_number=2,
        status=GRAPH_REVISION_INACTIVE,
        parent_revision_id=active.id,
    )
    db_session.add(
        EntityGraphRevisionMembership(
            tenant_id=project.tenant_id,
            project_id=project.id,
            revision_id=candidate.id,
            canonical_entity_id=source.id,
            member_entity_id=target.id,
            membership_status="merged",
        )
    )
    project.active_entity_graph_revision_id = active.id
    db_session.add(project)
    db_session.commit()

    activated = activate_entity_graph_revision(
        db_session,
        revision_id=candidate.id,
        tenant_id=project.tenant_id,
    )
    db_session.commit()

    db_session.refresh(source)
    relationship = db_session.exec(
        select(EntityRelationship).where(
            EntityRelationship.project_id == project.id,
            EntityRelationship.relationship_type == "specialization_of",
        )
    ).one()
    assert relationship.review_status == "suppressed"
    assert relationship.properties["identity_resolution_suppression"]["reason"] == (
        "canonical_specialization_self_loop"
    )
    assert activated.metadata_json["relationship_integrity"]["passed"] is True
    assert activated.metadata_json["suppressed_specialization_self_loop_relationships"] == 1


def test_revision_activation_remaps_branch_replaced_relationship_endpoints(
    db_session: Session,
    project: Project,
) -> None:
    """Main relationship endpoints hidden by a branch copy stay valid.

    Team merges once failed activation because coaches_team edges still
    named the Main team id after the branch replaced that entity. The live
    branch copy is the endpoint the overlay can see.
    """

    source, target = _seed_related_entities(db_session, project)
    branch = _branch(db_session, project)
    with selected_branch_scope(branch.id):
        branch_target = Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            project_branch_id=branch.id,
            entity_type=target.entity_type,
            canonical_name=target.canonical_name,
        )
        db_session.add(branch_target)
        db_session.flush()
        change = db_session.exec(
            select(ProjectBranchChange).where(
                ProjectBranchChange.branch_id == branch.id,
                ProjectBranchChange.resource_id == branch_target.id,
            )
        ).one()
        change.logical_resource_id = target.id
        change.change_type = "updated"
        db_session.add(change)
        active = _revision(db_session, project, revision_number=1, status=GRAPH_REVISION_ACTIVE)
        candidate = _revision(
            db_session,
            project,
            revision_number=2,
            status=GRAPH_REVISION_INACTIVE,
            parent_revision_id=active.id,
        )
        active.project_branch_id = branch.id
        candidate.project_branch_id = branch.id
        project.active_entity_graph_revision_id = active.id
        db_session.add_all([active, candidate, project])
        db_session.commit()
        activated = activate_entity_graph_revision(
            db_session,
            revision_id=candidate.id,
            tenant_id=project.tenant_id,
        )
        integrity = dict(activated.metadata_json["relationship_integrity"])
        db_session.commit()
        assert integrity["passed"] is True
        assert integrity["counts"]["missing_endpoint_edges"] == 0


def test_revision_activation_remaps_membership_canonical_off_hidden_main(
    db_session: Session,
    project: Project,
) -> None:
    """A branch copy merged onto hidden Main stays a valid relationship endpoint."""

    source, target = _seed_related_entities(db_session, project)
    branch = _branch(db_session, project)
    with selected_branch_scope(branch.id):
        branch_target = Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            project_branch_id=branch.id,
            entity_type=target.entity_type,
            canonical_name=target.canonical_name,
        )
        db_session.add(branch_target)
        db_session.flush()
        change = db_session.exec(
            select(ProjectBranchChange).where(
                ProjectBranchChange.branch_id == branch.id,
                ProjectBranchChange.resource_id == branch_target.id,
            )
        ).one()
        change.logical_resource_id = target.id
        change.change_type = "updated"
        db_session.add(change)
        db_session.add(
            EntityRelationship(
                tenant_id=project.tenant_id,
                project_id=project.id,
                project_branch_id=branch.id,
                from_entity_id=source.id,
                to_entity_id=branch_target.id,
                relationship_type="related_to",
                source_asset_kind="test",
                source_asset_id=uuid.uuid4(),
                source_locator={"fixture": "branch-copy"},
                projector_id="test",
            )
        )
        active = _revision(db_session, project, revision_number=1, status=GRAPH_REVISION_ACTIVE)
        candidate = _revision(
            db_session,
            project,
            revision_number=2,
            status=GRAPH_REVISION_INACTIVE,
            parent_revision_id=active.id,
        )
        active.project_branch_id = branch.id
        candidate.project_branch_id = branch.id
        db_session.add(
            EntityGraphRevisionMembership(
                tenant_id=project.tenant_id,
                project_id=project.id,
                project_branch_id=branch.id,
                revision_id=candidate.id,
                canonical_entity_id=target.id,
                member_entity_id=branch_target.id,
                membership_status="merged",
            )
        )
        project.active_entity_graph_revision_id = active.id
        db_session.add_all([active, candidate, project])
        db_session.commit()
        activated = activate_entity_graph_revision(
            db_session,
            revision_id=candidate.id,
            tenant_id=project.tenant_id,
        )
        integrity = dict(activated.metadata_json["relationship_integrity"])
        db_session.commit()
        assert integrity["passed"] is True
        assert integrity["counts"]["missing_endpoint_edges"] == 0


@pytest.mark.parametrize("rebuilt_elects_winner", [True, False], ids=["canonical", "released"])
def test_revision_activation_audits_branch_copy_it_unarchives(
    db_session: Session,
    project: Project,
    rebuilt_elects_winner: bool,
) -> None:
    """A branch-created entity the rewrite unarchives is not an archived endpoint.

    A rebuilt branch revision can make an archived merged member canonical
    again, or release it. The rewrite unarchives it either way, so the
    preflight must not keep its raw archival just because the branch owns it.
    """

    source, _target = _seed_related_entities(db_session, project)
    branch = _branch(db_session, project)
    with selected_branch_scope(branch.id):
        winner = Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            project_branch_id=branch.id,
            entity_type="organization",
            canonical_name="University of California - Riverside",
            archived_at=utcnow(),
            archived_reason="merge",
        )
        twin = Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            project_branch_id=branch.id,
            entity_type="organization",
            canonical_name="University of California - Riverside",
        )
        db_session.add_all([winner, twin])
        db_session.flush()
        db_session.add(
            EntityRelationship(
                tenant_id=project.tenant_id,
                project_id=project.id,
                project_branch_id=branch.id,
                from_entity_id=source.id,
                to_entity_id=winner.id,
                relationship_type="related_to",
                source_asset_kind="test",
                source_asset_id=uuid.uuid4(),
                source_locator={"fixture": "branch-created"},
                projector_id="test",
            )
        )
        active = _revision(db_session, project, revision_number=1, status=GRAPH_REVISION_ACTIVE)
        rebuilt = _revision(db_session, project, revision_number=2, status=GRAPH_REVISION_INACTIVE)
        active.project_branch_id = branch.id
        rebuilt.project_branch_id = branch.id
        db_session.add(
            EntityGraphRevisionMembership(
                tenant_id=project.tenant_id,
                project_id=project.id,
                project_branch_id=branch.id,
                revision_id=active.id,
                canonical_entity_id=twin.id,
                member_entity_id=winner.id,
                membership_status="merged",
            )
        )
        if rebuilt_elects_winner:
            db_session.add(
                EntityGraphRevisionMembership(
                    tenant_id=project.tenant_id,
                    project_id=project.id,
                    project_branch_id=branch.id,
                    revision_id=rebuilt.id,
                    canonical_entity_id=winner.id,
                    member_entity_id=twin.id,
                    membership_status="merged",
                )
            )
        project.active_entity_graph_revision_id = active.id
        db_session.add_all([active, rebuilt, project])
        db_session.commit()
        activated = activate_entity_graph_revision(
            db_session,
            revision_id=rebuilt.id,
            tenant_id=project.tenant_id,
        )
        integrity = dict(activated.metadata_json["relationship_integrity"])
        db_session.commit()
        db_session.refresh(winner)
        db_session.refresh(twin)
        assert integrity["passed"] is True
        assert integrity["counts"]["archived_endpoint_edges"] == 0
        assert winner.archived_at is None
        assert (twin.archived_at is not None) is rebuilt_elects_winner


@pytest.mark.parametrize(
    "archived_reason",
    [ARCHIVE_REASON_USER, None],
    ids=["removed", "unattributed"],
)
def test_revision_activation_keeps_relationships_of_an_entity_archived_without_merge(
    db_session: Session,
    project: Project,
    archived_reason: str | None,
) -> None:
    """An entity archived by anything but a merge does not block later revisions.

    Removal (or a source removal, or a purge) keeps the entity's relationships
    so restore brings them back. No merge left them behind, so no revision can
    be refused for them.
    """

    _source, target = _seed_related_entities(db_session, project)
    target.archived_at = utcnow()
    target.archived_reason = archived_reason
    db_session.add(target)
    candidate = _revision(
        db_session,
        project,
        revision_number=1,
        status=GRAPH_REVISION_INACTIVE,
    )
    db_session.commit()

    activated = activate_entity_graph_revision(
        db_session,
        revision_id=candidate.id,
        tenant_id=project.tenant_id,
    )
    integrity = dict(activated.metadata_json["relationship_integrity"])
    db_session.commit()

    assert integrity["passed"] is True
    assert integrity["counts"]["archived_endpoint_edges"] == 0


def test_revision_activation_refusal_names_archived_endpoint_relationships(
    db_session: Session,
    project: Project,
) -> None:
    """An archived-endpoint refusal says which relationship and which entity.

    A bare count tells an operator the revision is wrong but not where to look,
    and the refused revision's staged memberships are rolled back with it.
    """

    source, target = _seed_related_entities(db_session, project)
    target.archived_at = utcnow()
    target.archived_reason = ARCHIVE_REASON_MERGE
    db_session.add(target)
    relationship = db_session.exec(
        select(EntityRelationship).where(EntityRelationship.to_entity_id == target.id)
    ).one()
    candidate = _revision(
        db_session,
        project,
        revision_number=1,
        status=GRAPH_REVISION_INACTIVE,
    )
    db_session.commit()

    with pytest.raises(IdentityResolutionError) as refusal:
        activate_entity_graph_revision(
            db_session,
            revision_id=candidate.id,
            tenant_id=project.tenant_id,
        )
    db_session.rollback()

    message = str(refusal.value)
    assert "archived_endpoint_edges=1" in message
    assert (
        f"related_to {relationship.id}: {source.id}->{source.id} to "
        f"{target.id}->{target.id} (archived)"
    ) in message


def test_revision_activation_records_relationship_integrity_metadata(
    db_session: Session,
    project: Project,
) -> None:
    _seed_related_entities(db_session, project)
    active = _revision(db_session, project, revision_number=1, status=GRAPH_REVISION_ACTIVE)
    candidate = _revision(
        db_session,
        project,
        revision_number=2,
        status=GRAPH_REVISION_INACTIVE,
        parent_revision_id=active.id,
    )
    project.active_entity_graph_revision_id = active.id
    db_session.add(project)
    db_session.commit()

    activated = activate_entity_graph_revision(
        db_session,
        revision_id=candidate.id,
        tenant_id=project.tenant_id,
    )
    db_session.commit()

    relationship_integrity = activated.metadata_json["relationship_integrity"]
    assert relationship_integrity["passed"] is True
    assert relationship_integrity["counts"] == {
        "missing_endpoint_edges": 0,
        "cross_scope_endpoint_edges": 0,
        "archived_endpoint_edges": 0,
        "undefined_relationship_type_edges": 0,
        "endpoint_type_mismatch_edges": 0,
        "canonical_self_loop_edges": 0,
        "duplicate_canonical_relationship_groups": 0,
        "duplicate_canonical_relationship_edges": 0,
        "foreign_link_edges": 0,
        "foreign_missing_target_edges": 0,
        "foreign_archived_target_edges": 0,
        "foreign_tombstoned_target_edges": 0,
    }
    assert (
        activated.metadata_json["activation_stage_timings_sec"]["relationship_integrity_preflight"]
        >= 0
    )


@pytest.mark.parametrize(
    ("target_entity_type", "should_activate"),
    [("legal_entity", True), ("product", False)],
)
def test_revision_activation_validates_relationship_endpoint_subtypes(
    db_session: Session,
    project: Project,
    target_entity_type: str,
    should_activate: bool,
) -> None:
    db_session.add_all(
        [
            EntityTypeDefinition(
                tenant_id=project.tenant_id,
                project_id=project.id,
                name="organization",
                display_name="Organization",
            ),
            EntityTypeDefinition(
                tenant_id=project.tenant_id,
                project_id=project.id,
                name="legal_entity",
                display_name="Legal entity",
                parent_type="organization",
            ),
            EntityTypeDefinition(
                tenant_id=project.tenant_id,
                project_id=project.id,
                name="product",
                display_name="Product",
            ),
        ]
    )
    source = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="legal_entity",
        canonical_name="Source legal entity",
    )
    target = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type=target_entity_type,
        canonical_name="Target entity",
    )
    db_session.add_all([source, target])
    db_session.flush()
    db_session.add(
        RelationshipTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="owns_organization",
            display_name="Owns organization",
            from_entity_type="organization",
            to_entity_type="organization",
            cardinality=CARDINALITY_MANY_TO_MANY,
        )
    )
    db_session.add(
        EntityRelationship(
            tenant_id=project.tenant_id,
            project_id=project.id,
            from_entity_id=source.id,
            to_entity_id=target.id,
            relationship_type="owns_organization",
            source_asset_kind="test",
            source_asset_id=uuid.uuid4(),
            source_locator={"fixture": "relationship"},
            projector_id="test",
        )
    )
    candidate = _revision(
        db_session,
        project,
        revision_number=1,
        status=GRAPH_REVISION_INACTIVE,
    )
    db_session.commit()

    if should_activate:
        activated = activate_entity_graph_revision(
            db_session,
            revision_id=candidate.id,
            tenant_id=project.tenant_id,
        )
        db_session.commit()
        assert activated.metadata_json["relationship_integrity"]["passed"] is True
        assert (
            activated.metadata_json["relationship_integrity"]["counts"][
                "endpoint_type_mismatch_edges"
            ]
            == 0
        )
    else:
        with pytest.raises(
            IdentityResolutionError,
            match="endpoint_type_mismatch_edges=1",
        ):
            activate_entity_graph_revision(
                db_session,
                revision_id=candidate.id,
                tenant_id=project.tenant_id,
            )


def _seed_related_entities(
    db_session: Session,
    project: Project,
) -> tuple[Entity, Entity]:
    source = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="organization",
        canonical_name=f"Source {uuid.uuid4()}",
    )
    target = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="organization",
        canonical_name=f"Target {uuid.uuid4()}",
    )
    db_session.add_all([source, target])
    db_session.flush()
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
            from_entity_id=source.id,
            to_entity_id=target.id,
            relationship_type="related_to",
            source_asset_kind="test",
            source_asset_id=uuid.uuid4(),
            source_locator={"fixture": "relationship"},
            projector_id="test",
        )
    )
    db_session.flush()
    return source, target


def _seed_specialization_entities(
    db_session: Session,
    project: Project,
) -> tuple[Entity, Entity]:
    source = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="organization",
        canonical_name=f"Source {uuid.uuid4()}",
    )
    target = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="organization",
        canonical_name=f"Target {uuid.uuid4()}",
    )
    db_session.add_all([source, target])
    db_session.flush()
    db_session.add(
        RelationshipTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="specialization_of",
            display_name="Specialization of",
            from_entity_type=ENTITY_TYPE_WILDCARD,
            to_entity_type=ENTITY_TYPE_WILDCARD,
            cardinality=CARDINALITY_MANY_TO_MANY,
        )
    )
    db_session.add(
        EntityRelationship(
            tenant_id=project.tenant_id,
            project_id=project.id,
            from_entity_id=source.id,
            to_entity_id=target.id,
            relationship_type="specialization_of",
            source_asset_kind="test",
            source_asset_id=uuid.uuid4(),
            source_locator={"fixture": "relationship"},
            projector_id="test",
        )
    )
    db_session.flush()
    return source, target


def _branch(db_session: Session, project: Project) -> ProjectBranch:
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=f"acme-{uuid.uuid4()}",
        created_by=project.owner_id,
    )
    db_session.add(branch)
    db_session.flush()
    return branch


def _revision(
    db_session: Session,
    project: Project,
    *,
    revision_number: int,
    status: str,
    parent_revision_id: uuid.UUID | None = None,
    source_run_id: uuid.UUID | None = None,
) -> EntityGraphRevision:
    revision = EntityGraphRevision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        revision_number=revision_number,
        status=status,
        parent_revision_id=parent_revision_id,
        source_run_id=source_run_id,
        source_kind="test",
        metadata_json={},
    )
    db_session.add(revision)
    db_session.flush()
    return revision
