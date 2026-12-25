from __future__ import annotations

from sqlmodel import Session

import backend.modules.ontology.identity_resolution as ir
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_resolution_decisions import (
    RESOLUTION_DECISION_ACCEPTED,
    EntityResolutionDecision,
)
from backend.models.knowledge.identity_resolution import (
    RESOLUTION_CANDIDATE_REVIEW,
    RESOLUTION_RUN_COMPLETED,
    EntityResolutionCandidate,
    EntityResolutionContract,
    EntityResolutionRun,
)
from backend.models.projects.projects import Project


def test_accuracy_audit_does_not_count_resolved_review_candidates_as_review_debt(
    db_session: Session,
    project: Project,
) -> None:
    authors = [
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="author",
            canonical_name=name,
            aliases=[],
            properties={},
            mention_count=1,
        )
        for name in ("Jane Doe", "J. Doe")
    ]
    contract = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="author",
        version=1,
        enabled=True,
        strategy="deterministic_only",
        identifier_role_config={},
    )
    db_session.add_all([*authors, contract])
    db_session.flush()
    pair_key = ir.pair_key(authors[0].id, authors[1].id)
    run = EntityResolutionRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
        contract_version=contract.version,
        entity_type_name="author",
        status=RESOLUTION_RUN_COMPLETED,
        counts={"review_total": 1, "review": 1},
    )
    decision = EntityResolutionDecision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="author",
        pair_key=pair_key,
        source_entity_id=authors[0].id,
        candidate_entity_id=authors[1].id,
        source_kind="manual_review_backfill",
        evidence_label="review",
        evidence_value="review-backed author match",
        status=RESOLUTION_DECISION_ACCEPTED,
        protected=True,
    )
    db_session.add_all([run, decision])
    db_session.flush()
    decision.resolution_run_id = run.id
    db_session.add(
        EntityResolutionCandidate(
            tenant_id=project.tenant_id,
            project_id=project.id,
            run_id=run.id,
            contract_id=contract.id,
            contract_version=contract.version,
            entity_type_name="author",
            pair_key=pair_key,
            source_entity_id=authors[0].id,
            candidate_entity_id=authors[1].id,
            source_kind="manual_review_backfill",
            score=1.0,
            action=RESOLUTION_CANDIDATE_REVIEW,
            explanation="Backfilled accepted review decision.",
            decision_id=decision.id,
        )
    )
    db_session.commit()

    payload = ir.collect_identity_resolution_accuracy_audit(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_names=["author"],
    )

    row = payload["entity_types"][0]
    assert row["latest_run"]["unresolved_review_candidates"] == 0
    assert {"reason": "latest_run_review_candidates", "count": 1} not in row[
        "why_not_merged"
    ]
    assert not [
        item
        for item in payload["findings"]
        if item["code"] == "identity_resolution_review_candidates_unresolved"
    ]
