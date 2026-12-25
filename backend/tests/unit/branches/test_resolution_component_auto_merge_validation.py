from __future__ import annotations

from collections import Counter

import pytest
from sqlmodel import Session

from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.entity_resolution_decisions import EntityResolutionDecision
from backend.models.knowledge.identity_resolution import (
    RESOLUTION_CANDIDATE_AUTO_MERGE,
    RESOLUTION_CANDIDATE_CANNOT_LINK,
    RESOLUTION_CANDIDATE_REVIEW,
    EntityResolutionCandidate,
    EntityResolutionContract,
    EntityResolutionRun,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.active_revision_access import active_entity_graph_revision_id
from backend.modules.ontology.identity_resolution.candidates.component_graph_constraints import (
    canonical_relationship_adjacency,
)
from backend.modules.ontology.identity_resolution.candidates.component_validation import (
    RELATIONSHIP_COLLAPSE_BLOCK_REASON,
    apply_component_validation_stats,
    hold_relationship_collapsing_auto_merges,
)
from backend.modules.ontology.identity_resolution.revisions.revisions import (
    activate_entity_graph_revision,
    create_entity_graph_revision,
    ensure_baseline_entity_graph_revision,
)
from backend.modules.ontology.read_models.revision import canonical_entity_id_for_member

pytestmark = pytest.mark.unit


def _candidate(
    *,
    run: EntityResolutionRun,
    contract: EntityResolutionContract,
    left: Entity,
    right: Entity,
    score: float,
) -> EntityResolutionCandidate:
    pair_key = ":".join(sorted((str(left.id), str(right.id))))
    return EntityResolutionCandidate(
        tenant_id=run.tenant_id,
        project_id=run.project_id,
        run_id=run.id,
        contract_id=contract.id,
        contract_version=contract.version,
        entity_type_name="*",
        pair_key=pair_key,
        source_entity_id=left.id,
        candidate_entity_id=right.id,
        source_kind="learned_auto",
        score=score,
        action=RESOLUTION_CANDIDATE_AUTO_MERGE,
        evidence={"outcome": "same_entity", "auto_merge_blocked_reasons": []},
    )


def test_relationship_collapsing_edge_is_held_before_acceptance(
    db_session: Session,
    project: Project,
) -> None:
    entities = [
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="organization",
            canonical_name=name,
        )
        for name in ("Alpha", "Alpha Inc.", "Alpha Chapter")
    ]
    db_session.add_all(entities)
    db_session.flush()
    db_session.add(
        EntityRelationship(
            tenant_id=project.tenant_id,
            project_id=project.id,
            from_entity_id=entities[0].id,
            to_entity_id=entities[2].id,
            relationship_type="part_of",
        )
    )
    contract = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="*",
        version=1,
    )
    db_session.add(contract)
    db_session.flush()
    run = EntityResolutionRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
        contract_version=contract.version,
        entity_type_name="*",
        status="running",
        engine="learned_cross_encoder",
    )
    db_session.add(run)
    db_session.flush()
    ensure_baseline_entity_graph_revision(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
    )
    db_session.flush()

    candidates = [
        _candidate(
            run=run,
            contract=contract,
            left=entities[0],
            right=entities[1],
            score=0.99,
        ),
        _candidate(
            run=run,
            contract=contract,
            left=entities[1],
            right=entities[2],
            score=0.98,
        ),
    ]
    validation = hold_relationship_collapsing_auto_merges(
        db_session,
        run=run,
        contract=contract,
        candidates=candidates,
    )

    assert candidates[0].action == RESOLUTION_CANDIDATE_AUTO_MERGE
    assert candidates[1].action == RESOLUTION_CANDIDATE_REVIEW
    assert validation.held_for_review == 1
    assert candidates[1].evidence["auto_merge_blocked_reasons"] == ["would_collapse_relationship"]

    counts = Counter({RESOLUTION_CANDIDATE_AUTO_MERGE: 2})
    stats: dict[str, object] = {
        "probabilistic": {
            "auto_merge": 2,
            "review_total": 0,
            "auto_merge_blocked_reasons": {},
        }
    }
    apply_component_validation_stats(
        action_counts=counts,
        run_stats=stats,
        validation=validation,
    )
    assert counts[RESOLUTION_CANDIDATE_AUTO_MERGE] == 1
    assert counts[RESOLUTION_CANDIDATE_REVIEW] == 1
    assert stats["probabilistic"]["auto_merge"] == 1  # type: ignore[index]


def test_auto_apply_all_m3_policy_preserves_component_guards(
    db_session: Session,
    project: Project,
) -> None:
    left, bridge, right = [
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="food_facility",
            canonical_name=name,
            properties={"plant_id": plant_id},
        )
        for name, plant_id in (
            ("Plant", "A"),
            ("Plant duplicate", None),
            ("Plant division", "B"),
        )
    ]
    db_session.add_all([left, bridge, right])
    db_session.flush()
    db_session.add(
        EntityRelationship(
            tenant_id=project.tenant_id,
            project_id=project.id,
            from_entity_id=left.id,
            to_entity_id=right.id,
            relationship_type="part_of",
        )
    )
    contract = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="food_facility",
        version=1,
        cannot_link_rules=[
            {"kind": "conflicting_property", "path": "plant_id", "normalization": "identifier"}
        ],
        metadata_json={"application_policy": "auto_apply_all_schema_valid_m3_decisions"},
    )
    db_session.add(contract)
    db_session.flush()
    run = EntityResolutionRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
        contract_version=contract.version,
        entity_type_name="food_facility",
        status="running",
        engine="learned_cross_encoder",
    )
    db_session.add(run)
    db_session.flush()
    ensure_baseline_entity_graph_revision(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
    )

    candidates = [
        _candidate(run=run, contract=contract, left=left, right=bridge, score=0.99),
        _candidate(run=run, contract=contract, left=bridge, right=right, score=0.98),
    ]
    candidates[0].source_kind = "exact_identifier"
    validation = hold_relationship_collapsing_auto_merges(
        db_session,
        run=run,
        contract=contract,
        candidates=candidates,
    )

    assert [candidate.action for candidate in candidates] == [
        RESOLUTION_CANDIDATE_AUTO_MERGE,
        RESOLUTION_CANDIDATE_REVIEW,
    ]
    assert validation.held_for_review == 1
    assert validation.blocked_as_cannot_link == 0
    assert validation.blocked_reasons == {RELATIONSHIP_COLLAPSE_BLOCK_REASON: 1}


def test_property_conflict_across_prospective_component_is_held(
    db_session: Session,
    project: Project,
) -> None:
    left = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="food_facility",
        canonical_name="Fernmoor BTU M",
        properties={"city": "Greenwood", "fda_ims_plant_btu_number": "304-M"},
    )
    bridge = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="food_facility",
        canonical_name="Fernmoor Dairy Products",
        properties={"city": "Greenwood"},
    )
    right = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="food_facility",
        canonical_name="Fernmoor BTU SE",
        properties={"city": "Greenwood", "fda_ims_plant_btu_number": "304-SE"},
    )
    db_session.add_all([left, bridge, right])
    db_session.flush()
    contract = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="food_facility",
        version=1,
        cannot_link_rules=[
            {
                "kind": "conflicting_property",
                "path": ["fda_ims_plant_btu_number"],
                "normalization": "identifier",
            }
        ],
    )
    db_session.add(contract)
    db_session.flush()
    run = EntityResolutionRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
        contract_version=contract.version,
        entity_type_name="food_facility",
        status="running",
        engine="learned_cross_encoder",
    )
    db_session.add(run)
    db_session.flush()
    ensure_baseline_entity_graph_revision(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
    )
    db_session.flush()
    candidates = [
        _candidate(run=run, contract=contract, left=left, right=bridge, score=0.99),
        _candidate(run=run, contract=contract, left=bridge, right=right, score=0.98),
    ]

    validation = hold_relationship_collapsing_auto_merges(
        db_session,
        run=run,
        contract=contract,
        candidates=candidates,
    )

    assert candidates[0].action == RESOLUTION_CANDIDATE_AUTO_MERGE
    assert candidates[1].action == RESOLUTION_CANDIDATE_CANNOT_LINK
    assert validation.blocked_reasons == {"would_combine_conflicting_properties": 1}
    counts = Counter({RESOLUTION_CANDIDATE_AUTO_MERGE: 2})
    stats: dict[str, object] = {
        "probabilistic": {"auto_merge": 2, "review_total": 0, "cannot_link": 0}
    }
    apply_component_validation_stats(
        action_counts=counts,
        run_stats=stats,
        validation=validation,
    )
    assert counts[RESOLUTION_CANDIDATE_AUTO_MERGE] == 1
    assert counts[RESOLUTION_CANDIDATE_CANNOT_LINK] == 1
    assert stats["probabilistic"]["cannot_link"] == 1  # type: ignore[index]


def test_operator_cannot_link_blocks_transitive_reconnection(
    db_session: Session,
    project: Project,
) -> None:
    left, bridge, right = [
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="organization",
            canonical_name=name,
        )
        for name in ("Host", "Host duplicate", "Onsite operator")
    ]
    db_session.add_all([left, bridge, right])
    db_session.flush()
    contract = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="*",
        version=1,
    )
    db_session.add(contract)
    db_session.flush()
    run = EntityResolutionRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
        contract_version=contract.version,
        entity_type_name="*",
        status="running",
        engine="learned_cross_encoder",
    )
    db_session.add(run)
    db_session.add(
        EntityResolutionDecision(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type_name="*",
            pair_key=":".join(sorted((str(left.id), str(right.id)))),
            source_entity_id=left.id,
            candidate_entity_id=right.id,
            source_entity_snapshot={"id": str(left.id)},
            candidate_entity_snapshot={"id": str(right.id)},
            source_kind="operator_repair",
            evidence_label="distinct",
            evidence_value="operator correction",
            status="rejected",
            protected=True,
            resolved_outcome="distinct",
            resolution_disposition="corrected",
        )
    )
    db_session.flush()
    ensure_baseline_entity_graph_revision(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
    )
    candidates = [
        _candidate(run=run, contract=contract, left=left, right=bridge, score=0.99),
        _candidate(run=run, contract=contract, left=bridge, right=right, score=0.98),
    ]

    validation = hold_relationship_collapsing_auto_merges(
        db_session,
        run=run,
        contract=contract,
        candidates=candidates,
    )

    assert candidates[0].action == RESOLUTION_CANDIDATE_AUTO_MERGE
    assert candidates[1].action == RESOLUTION_CANDIDATE_CANNOT_LINK
    assert candidates[1].evidence["auto_merge_blocked_reasons"] == [
        "would_violate_protected_cannot_link"
    ]
    assert validation.blocked_as_cannot_link == 1


def test_operator_cannot_link_between_members_blocks_canonical_components(
    db_session: Session,
    project: Project,
) -> None:
    left, left_duplicate, right, right_duplicate = [
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="organization",
            canonical_name=name,
        )
        for name in ("Host", "Host duplicate", "Operator", "Operator duplicate")
    ]
    db_session.add_all([left, left_duplicate, right, right_duplicate])
    db_session.flush()
    contract = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="*",
        version=1,
    )
    db_session.add(contract)
    db_session.flush()
    source_run = EntityResolutionRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
        contract_version=contract.version,
        entity_type_name="*",
        status="completed",
        engine="learned_cross_encoder",
    )
    db_session.add(source_run)
    db_session.flush()

    accepted_decisions = []
    for winner, duplicate in ((left, left_duplicate), (right, right_duplicate)):
        decision = EntityResolutionDecision(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type_name="*",
            pair_key=":".join(sorted((str(winner.id), str(duplicate.id)))),
            source_entity_id=winner.id,
            candidate_entity_id=duplicate.id,
            source_entity_snapshot={"id": str(winner.id)},
            candidate_entity_snapshot={"id": str(duplicate.id)},
            source_kind="learned_cross_encoder",
            evidence_label="same_entity",
            evidence_value="0.99",
            status="accepted",
            resolution_run_id=source_run.id,
            winner_entity_id=winner.id,
            retired_entity_id=duplicate.id,
            resolved_outcome="same_entity",
            resolution_disposition="auto_applied",
        )
        db_session.add(decision)
        db_session.flush()
        accepted_decisions.append(decision)

    ensure_baseline_entity_graph_revision(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
    )
    revision = create_entity_graph_revision(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_kind="test",
        source_decision_ids=[decision.id for decision in accepted_decisions],
    )
    activate_entity_graph_revision(
        db_session,
        revision_id=revision.id,
        tenant_id=project.tenant_id,
    )
    db_session.add(
        EntityResolutionDecision(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type_name="*",
            pair_key=":".join(sorted((str(left_duplicate.id), str(right_duplicate.id)))),
            source_entity_id=left_duplicate.id,
            candidate_entity_id=right_duplicate.id,
            source_entity_snapshot={"id": str(left_duplicate.id)},
            candidate_entity_snapshot={"id": str(right_duplicate.id)},
            source_kind="operator_repair",
            evidence_label="distinct",
            evidence_value="operator correction",
            status="rejected",
            protected=True,
            resolved_outcome="distinct",
            resolution_disposition="corrected",
        )
    )
    db_session.flush()

    left_canonical_id = canonical_entity_id_for_member(
        db_session,
        active_revision_id=revision.id,
        entity_id=left_duplicate.id,
    )
    right_canonical_id = canonical_entity_id_for_member(
        db_session,
        active_revision_id=revision.id,
        entity_id=right_duplicate.id,
    )
    entities_by_id = {
        entity.id: entity for entity in (left, left_duplicate, right, right_duplicate)
    }
    candidate_run = EntityResolutionRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
        contract_version=contract.version,
        entity_type_name="*",
        status="running",
        engine="learned_cross_encoder",
    )
    db_session.add(candidate_run)
    db_session.flush()
    candidate = _candidate(
        run=candidate_run,
        contract=contract,
        left=entities_by_id[left_canonical_id],
        right=entities_by_id[right_canonical_id],
        score=0.99,
    )

    validation = hold_relationship_collapsing_auto_merges(
        db_session,
        run=candidate_run,
        contract=contract,
        candidates=[candidate],
    )

    assert candidate.action == RESOLUTION_CANDIDATE_CANNOT_LINK
    assert candidate.evidence["auto_merge_blocked_reasons"] == [
        "would_violate_protected_cannot_link"
    ]
    assert validation.blocked_as_cannot_link == 1


def test_relationship_adjacency_reads_only_edges_between_candidates(
    db_session: Session,
    project: Project,
) -> None:
    alpha, beta, gamma, delta = (
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="organization",
            canonical_name=name,
        )
        for name in ("Alpha", "Beta", "Gamma", "Delta")
    )
    db_session.add_all([alpha, beta, gamma, delta])
    db_session.flush()
    for left, right in ((alpha, beta), (alpha, gamma), (gamma, delta)):
        db_session.add(
            EntityRelationship(
                tenant_id=project.tenant_id,
                project_id=project.id,
                from_entity_id=left.id,
                to_entity_id=right.id,
                relationship_type="part_of",
            )
        )
    ensure_baseline_entity_graph_revision(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
    )
    db_session.flush()
    revision_id = active_entity_graph_revision_id(db_session, project_id=project.id)
    assert revision_id is not None

    adjacency = canonical_relationship_adjacency(
        db_session,
        revision_id=revision_id,
        project_id=project.id,
        tenant_id=project.tenant_id,
        canonical_entity_ids={alpha.id, beta.id},
    )

    assert dict(adjacency) == {alpha.id: {beta.id}, beta.id: {alpha.id}}
    assert (
        canonical_relationship_adjacency(
            db_session,
            revision_id=revision_id,
            project_id=project.id,
            tenant_id=project.tenant_id,
            canonical_entity_ids=set(),
        )
        == {}
    )
