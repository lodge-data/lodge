from __future__ import annotations

import uuid

from sqlmodel import Session

import backend.modules.ontology.identity_resolution as ir
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_resolution_decisions import EntityResolutionDecision
from backend.models.knowledge.identity_resolution import (
    IDENTIFIER_CLAIM_VALID,
    RESOLUTION_CANDIDATE_REVIEW,
    RESOLUTION_RUN_COMPLETED,
    EntityIdentifierClaim,
    EntityResolutionCandidate,
    EntityResolutionContract,
    EntityResolutionRun,
)
from backend.models.projects.projects import Project


def test_accuracy_audit_flags_unsafe_accepted_non_contract_person_like_decisions(
    db_session: Session,
    project: Project,
) -> None:
    author_a = _entity(project, entity_type="author", name="Jane Doe")
    author_b = _entity(project, entity_type="author", name="Jane Doe")
    paper_a = _entity(project, entity_type="publication", name="GLP-1 Review")
    paper_b = _entity(project, entity_type="publication", name="GLP-1 Review")
    db_session.add_all(
        [
            author_a,
            author_b,
            paper_a,
            paper_b,
            _contract(project, entity_type="author", namespace="orcid"),
            _contract(project, entity_type="publication", namespace="doi"),
        ]
    )
    db_session.flush()
    db_session.add_all(
        [
            _decision(
                project,
                left=author_a,
                right=author_b,
                entity_type="author",
                evidence_value="same-name author merge should not be accepted",
            ),
            _decision(
                project,
                left=paper_a,
                right=paper_b,
                entity_type="publication",
                evidence_value="review-backed publication title match",
            ),
        ]
    )
    db_session.commit()

    payload = ir.collect_identity_resolution_accuracy_audit(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_names=["author", "publication"],
        sample_size=2,
    )

    rows = {row["entity_type"]: row for row in payload["entity_types"]}
    assert rows["publication"]["decision_quality"]["accepted_review_backed"] == 1
    assert rows["publication"]["decision_quality"]["unsafe_accepted_non_contract"] == 0
    assert rows["author"]["decision_quality"]["accepted_person_like_non_contract"] == 1
    assert rows["author"]["decision_quality"]["unsafe_accepted_samples"][0][
        "same_normalized_name"
    ] is True
    assert payload["summary"]["accepted_non_contract_decisions"] == 2
    assert payload["summary"]["accepted_review_backed_decisions"] == 2
    assert payload["summary"]["unsafe_accepted_non_contract_decisions"] == 1
    assert payload["gate_status"] == "fail"
    assert any(
        item["code"] == "identity_resolution_unsafe_accepted_decisions"
        and item["entity_type"] == "author"
        for item in payload["findings"]
    )


def test_accuracy_audit_counts_linked_review_decisions_as_contract_backed(
    db_session: Session,
    project: Project,
) -> None:
    paper_a = _entity(project, entity_type="publication", name="GLP-1 Review")
    paper_b = _entity(project, entity_type="publication", name="GLP-1 Review")
    contract = _contract(project, entity_type="publication", namespace="doi")
    db_session.add_all([paper_a, paper_b, contract])
    db_session.flush()
    decision = _decision(
        project,
        left=paper_a,
        right=paper_b,
        entity_type="publication",
        evidence_value="review-backed publication title match",
    )
    run = EntityResolutionRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
        contract_version=contract.version,
        entity_type_name="publication",
        status=RESOLUTION_RUN_COMPLETED,
        engine="manual_review_backfill",
    )
    db_session.add_all([decision, run])
    db_session.flush()
    decision.resolution_run_id = run.id
    db_session.add(
        EntityResolutionCandidate(
            tenant_id=project.tenant_id,
            project_id=project.id,
            run_id=run.id,
            contract_id=contract.id,
            contract_version=contract.version,
            entity_type_name="publication",
            pair_key=decision.pair_key,
            source_entity_id=paper_a.id,
            candidate_entity_id=paper_b.id,
            source_kind="manual_review_backfill",
            score=1.0,
            action=RESOLUTION_CANDIDATE_REVIEW,
            explanation="review-backed publication title match",
            decision_id=decision.id,
        )
    )
    db_session.commit()

    payload = ir.collect_identity_resolution_accuracy_audit(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_names=["publication"],
        sample_size=2,
    )

    quality = payload["entity_types"][0]["decision_quality"]
    assert quality["accepted_contract_backed"] == 1
    assert quality["accepted_non_contract"] == 0
    assert payload["summary"]["accepted_contract_backed_decisions"] == 1
    assert payload["summary"]["accepted_non_contract_decisions"] == 0


def test_accuracy_audit_flags_stale_hard_identifier_decision_evidence(
    db_session: Session,
    project: Project,
) -> None:
    namespaces = {
        row.name: row
        for row in ir.seed_identity_namespaces(db_session, tenant_id=project.tenant_id)
    }
    namespace = namespaces["doi"]
    paper_a = _entity(project, entity_type="publication", name="GLP-1 Review A")
    paper_b = _entity(project, entity_type="publication", name="GLP-1 Review B")
    contract = _contract(project, entity_type="publication", namespace="doi")
    db_session.add_all([paper_a, paper_b, contract])
    db_session.flush()
    db_session.add_all(
        [
            _identifier_claim(project, paper_a, namespace_id=namespace.id, value="10.1000/a"),
            _identifier_claim(project, paper_b, namespace_id=namespace.id, value="10.1000/b"),
            _decision(
                project,
                left=paper_a,
                right=paper_b,
                entity_type="publication",
                evidence_value="10.1000/a",
                source_kind="hard_identifier",
                evidence_label="doi",
            ),
        ]
    )
    db_session.commit()

    payload = ir.collect_identity_resolution_accuracy_audit(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_names=["publication"],
        sample_size=2,
    )

    quality = payload["entity_types"][0]["decision_quality"]
    assert quality["accepted_contract_backed"] == 1
    assert quality["stale_contract_backed_decisions"] == 1
    assert quality["stale_source_hard_identifier_decisions"] == 0
    assert quality["stale_candidate_hard_identifier_decisions"] == 1
    assert quality["stale_contract_backed_samples"] == [
        {
            "decision_id": quality["stale_contract_backed_samples"][0]["decision_id"],
            "evidence_label": "doi",
            "evidence_value": "10.1000/a",
            "source_name": "GLP-1 Review A",
            "candidate_name": "GLP-1 Review B",
            "source_supported": True,
            "candidate_supported": False,
        }
    ]
    assert payload["summary"]["stale_contract_backed_decisions"] == 1
    assert payload["summary"]["types_with_stale_contract_backed_decisions"] == 1
    assert payload["gate_status"] == "fail"
    assert any(
        item["code"] == "identity_resolution_stale_contract_backed_decisions"
        and item["entity_type"] == "publication"
        for item in payload["findings"]
    )


def test_accuracy_audit_flags_wildcard_stamped_unsafe_decision_for_concrete_type(
    db_session: Session,
    project: Project,
) -> None:
    """Wildcard-contract decisions are stamped entity_type_name '*'; the audit
    slice for the concrete type must still see them or the unsafe-decision
    gate stays silently green."""

    author_a = _entity(project, entity_type="author", name="Jane Doe")
    author_b = _entity(project, entity_type="author", name="Jane Doe")
    wildcard_contract = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="*",
        version=1,
        enabled=True,
        strategy="probabilistic_auto",
        activation_gate_config={"enabled": True},
    )
    db_session.add_all([author_a, author_b, wildcard_contract])
    db_session.flush()
    run = EntityResolutionRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=wildcard_contract.id,
        contract_version=wildcard_contract.version,
        entity_type_name="*",
        status=RESOLUTION_RUN_COMPLETED,
    )
    db_session.add_all(
        [
            run,
            _decision(
                project,
                left=author_a,
                right=author_b,
                entity_type="*",
                evidence_value="same-name author merge should not be accepted",
            ),
        ]
    )
    db_session.commit()

    payload = ir.collect_identity_resolution_accuracy_audit(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_names=["author"],
        sample_size=2,
    )

    row = payload["entity_types"][0]
    assert row["entity_type"] == "author"
    # The wildcard contract governs the concrete type and its '*' run counts
    # as the type's latest run.
    assert row["contract"] is not None
    assert row["latest_run"] is not None
    quality = row["decision_quality"]
    assert quality["accepted_person_like_non_contract"] == 1
    assert quality["unsafe_accepted_non_contract"] == 1
    assert quality["unsafe_accepted_samples"][0]["same_normalized_name"] is True
    assert payload["gate_status"] == "fail"
    assert any(
        item["code"] == "identity_resolution_unsafe_accepted_decisions"
        and item["entity_type"] == "author"
        for item in payload["findings"]
    )


def _entity(project: Project, *, entity_type: str, name: str) -> Entity:
    return Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type=entity_type,
        canonical_name=name,
        aliases=[],
        properties={},
        mention_count=1,
    )


def _identifier_claim(
    project: Project,
    entity: Entity,
    *,
    namespace_id: uuid.UUID,
    value: str,
) -> EntityIdentifierClaim:
    return EntityIdentifierClaim(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_id=entity.id,
        entity_type_name=entity.entity_type,
        namespace_id=namespace_id,
        namespace_name="doi",
        raw_value=value,
        normalized_value=value,
        validation_status=IDENTIFIER_CLAIM_VALID,
    )


def _contract(project: Project, *, entity_type: str, namespace: str) -> EntityResolutionContract:
    return EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name=entity_type,
        version=1,
        enabled=True,
        strategy="deterministic_only",
        identifier_role_config={
            "namespaces": [{"namespace": namespace, "role": "entity_unique"}],
        },
    )


def _decision(
    project: Project,
    *,
    left: Entity,
    right: Entity,
    entity_type: str,
    evidence_value: str,
    source_kind: str = "agent_candidate",
    evidence_label: str = "name_candidate",
) -> EntityResolutionDecision:
    return EntityResolutionDecision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name=entity_type,
        pair_key=ir.pair_key(left.id, right.id),
        source_entity_id=left.id,
        candidate_entity_id=right.id,
        source_entity_snapshot={"id": str(left.id), "canonical_name": left.canonical_name},
        candidate_entity_snapshot={"id": str(right.id), "canonical_name": right.canonical_name},
        source_kind=source_kind,
        evidence_label=evidence_label,
        evidence_value=evidence_value,
        status="accepted",
        protected=True,
    )
