from __future__ import annotations

import uuid
from contextlib import contextmanager
from types import SimpleNamespace

from sqlmodel import Session

from backend.api.admin_entity import resolution_corrections
from backend.api.admin_entity.resolution_corrections import (
    _decision_entities,
    _export_row,
    _export_specialization_correction,
)
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_resolution_decisions import EntityResolutionDecision
from backend.models.knowledge.ontology_graph_fact_proposals import OntologyGraphFactProposal
from backend.models.projects.projects import Project
from backend.modules.ontology.resolution import reject_decision


def test_export_enforces_project_content_policy(monkeypatch) -> None:
    project_id = uuid.uuid4()
    tenant_id = uuid.uuid4()
    calls: list[tuple] = []

    @contextmanager
    def fake_session():
        yield object()

    monkeypatch.setattr(resolution_corrections, "get_session", fake_session)
    monkeypatch.setattr(resolution_corrections, "verify_project_capability", lambda *args: None)
    monkeypatch.setattr(
        resolution_corrections,
        "verify_project_access",
        lambda session, requested_project_id, user: SimpleNamespace(tenant_id=tenant_id),
    )
    monkeypatch.setattr(
        resolution_corrections,
        "verify_project_export_controls",
        lambda *args, **kwargs: calls.append((*args, kwargs)),
    )
    monkeypatch.setattr(resolution_corrections, "get_tenant_id", lambda: tenant_id)
    # The pre-stream export probe pages the population; this project has none.
    monkeypatch.setattr(resolution_corrections, "_correction_pages", lambda **kwargs: iter(()))

    resolution_corrections.export_resolution_corrections(
        project_id=project_id,
        corrected_only=False,
        user=SimpleNamespace(),
    )

    assert len(calls) == 1
    assert calls[0][1] == project_id
    assert calls[0][-1]["operation"].value == "asset.read_content"


def test_operator_override_is_persisted_as_training_ready_correction(
    db_session: Session,
    project: Project,
) -> None:
    left = _entity(db_session, project, "Wide Moat ETF")
    right = _entity(db_session, project, "SMID Moat ETF")
    left.context_summary = "Large-cap equity fund with a wide-moat mandate."
    left.properties = {"ticker": "MOAT"}
    right.context_summary = "Small- and mid-cap equity fund with a distinct mandate."
    right.properties = {"ticker": "SMID"}
    decision = EntityResolutionDecision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="etf",
        pair_key=":".join(sorted((str(left.id), str(right.id)))),
        source_entity_id=left.id,
        candidate_entity_id=right.id,
        source_entity_snapshot={"id": str(left.id), "canonical_name": left.canonical_name},
        candidate_entity_snapshot={"id": str(right.id), "canonical_name": right.canonical_name},
        source_kind="learned_cross_encoder",
        evidence_label="same_entity",
        evidence_value="0.968",
        predicted_outcome="same_entity",
        predicted_confidence=0.968,
        prediction_metadata={"model": "m3-v154", "outcome": "same_entity"},
    )
    db_session.add(decision)
    db_session.flush()

    corrected = reject_decision(
        db_session,
        decision_id=decision.id,
        tenant_id=project.tenant_id,
        actor_id=None,
        note="Separate funds with different investment mandates.",
    )

    assert corrected.resolved_outcome == "distinct"
    assert corrected.resolution_disposition == "corrected"
    exported = _export_row(
        corrected,
        entities={left.id: left, right.id: right},
    )
    assert exported["corrected"] is True
    assert exported["predicted_outcome"] == "same_entity"
    assert exported["predicted_confidence"] == 0.968
    assert exported["resolved_outcome"] == "distinct"
    assert exported["outcome"] == "distinct"
    assert exported["label_source"] == "operator_repair"
    assert exported["provenance"]["decided_by_operator"] is False
    assert exported["left"]["canonical_name"] == "Wide Moat ETF"
    assert exported["right"]["canonical_name"] == "SMID Moat ETF"
    assert exported["left"]["context_summary"] == left.context_summary
    assert exported["left"]["properties"] == {"ticker": "MOAT"}
    assert exported["right"]["context_summary"] == right.context_summary
    assert exported["right"]["properties"] == {"ticker": "SMID"}


def test_matching_operator_action_is_confirmation(
    db_session: Session,
    project: Project,
) -> None:
    left = _entity(db_session, project, "Separate A")
    right = _entity(db_session, project, "Separate B")
    decision = EntityResolutionDecision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="organization",
        pair_key=":".join(sorted((str(left.id), str(right.id)))),
        source_entity_id=left.id,
        candidate_entity_id=right.id,
        source_entity_snapshot={"id": str(left.id)},
        candidate_entity_snapshot={"id": str(right.id)},
        source_kind="learned_cross_encoder",
        evidence_label="distinct",
        evidence_value="0.72",
        predicted_outcome="distinct",
        predicted_confidence=0.72,
    )
    db_session.add(decision)
    db_session.flush()

    confirmed = reject_decision(
        db_session,
        decision_id=decision.id,
        tenant_id=project.tenant_id,
        actor_id=None,
    )

    assert confirmed.resolved_outcome == "distinct"
    assert confirmed.resolution_disposition == "confirmed"


def test_repair_export_entity_enrichment_is_project_scoped(
    db_session: Session,
    project: Project,
) -> None:
    other_project = Project(
        tenant_id=project.tenant_id,
        name="Other project",
        owner_id=project.owner_id,
    )
    db_session.add(other_project)
    db_session.flush()
    local = _entity(db_session, project, "Local entity")
    foreign = _entity(db_session, other_project, "Foreign entity")
    decision = EntityResolutionDecision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="organization",
        pair_key=":".join(sorted((str(local.id), str(foreign.id)))),
        source_entity_id=local.id,
        candidate_entity_id=foreign.id,
        source_entity_snapshot={"id": str(local.id)},
        candidate_entity_snapshot={"id": str(foreign.id)},
    )

    entities = _decision_entities(
        db_session,
        rows=[decision],
        project_id=project.id,
        tenant_id=project.tenant_id,
    )

    assert set(entities) == {local.id}


def test_repaired_specialization_exports_directional_operator_gold(
    db_session: Session,
    project: Project,
) -> None:
    left = _entity(db_session, project, "Brand Site")
    right = _entity(db_session, project, "Brand")
    left.context_summary = "Official product site for the brand."
    right.context_summary = "Consumer brand profile."
    left, right = sorted((left, right), key=lambda entity: str(entity.id))
    proposal = OntologyGraphFactProposal(
        tenant_id=project.tenant_id,
        project_id=project.id,
        proposal_key="specialization-repair",
        fact_kind="relationship",
        status="rejected",
        title="Incorrect specialization",
        from_entity_id=right.id,
        to_entity_id=left.id,
        relationship_type="specialization_of",
        confidence=0.61,
        review_policy={
            "resolution_disposition": "corrected",
            "resolved_outcome": "distinct",
        },
        decision_note="Different facilities.",
    )

    exported = _export_specialization_correction(proposal, left=left, right=right)

    assert exported["predicted_outcome"] == "specialization_right_to_left"
    assert exported["resolved_outcome"] == "distinct"
    assert exported["resolution_disposition"] == "corrected"
    assert exported["label_source"] == "operator_repair"
    assert exported["provenance"]["decision_note"] == "Different facilities."
    assert exported["left"]["properties"] == {}
    assert exported["right"]["properties"] == {}
    assert exported["left"]["context_summary"]
    assert exported["right"]["context_summary"]


def _entity(db_session: Session, project: Project, name: str) -> Entity:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="organization",
        canonical_name=name,
        aliases=[name],
        properties={},
        mention_count=1,
    )
    db_session.add(entity)
    db_session.flush()
    return entity
